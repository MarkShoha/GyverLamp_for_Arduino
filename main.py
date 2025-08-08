import json
import math
import os
import random
import sys
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Dict, List, Optional, Tuple, Callable, Any


# ==============================
# Core data structures & enums
# ==============================

class Alignment(Enum):
    GOOD = "Good"
    EVIL = "Evil"
    NEUTRAL = "Neutral"


@dataclass
class Stats:
    attack: int = 0
    defense: int = 0
    mana: int = 0
    agility: int = 0


@dataclass
class Unit:
    name: str
    base_damage: int
    max_hp: int
    hp: int
    is_ranged: bool = False
    range_distance: int = 1  # 1 = melee (adjacent), >1 = ranged
    healing_per_turn: int = 0
    crit_multiplier: float = 1.0
    alignment: Alignment = Alignment.NEUTRAL
    traits: List[str] = field(default_factory=list)
    is_hero: bool = False

    def is_alive(self) -> bool:
        return self.hp > 0

    def heal_tick(self) -> None:
        if self.healing_per_turn > 0 and self.is_alive():
            self.hp = min(self.max_hp, self.hp + self.healing_per_turn)


@dataclass
class Ability:
    name: str
    cooldown_max: int
    mana_cost: int
    effect: Callable[["Hero", "Battle", Optional[Unit]], None]
    description: str = ""
    cooldown_left: int = 0

    def ready(self) -> bool:
        return self.cooldown_left <= 0

    def use(self, hero: "Hero", battle: "Battle", target: Optional[Unit]) -> bool:
        if not self.ready():
            return False
        if hero.stats.mana < self.mana_cost:
            return False
        self.effect(hero, battle, target)
        hero.stats.mana -= self.mana_cost
        self.cooldown_left = self.cooldown_max
        return True

    def tick(self) -> None:
        if self.cooldown_left > 0:
            self.cooldown_left -= 1


@dataclass
class Hero(Unit):
    stats: Stats = field(default_factory=Stats)
    alignment: Alignment = Alignment.NEUTRAL
    abilities: List[Ability] = field(default_factory=list)
    inventory: Dict[str, int] = field(default_factory=lambda: {"medkit": 1})
    level: int = 1
    experience: int = 0
    is_hero: bool = True
    passive_flags: Dict[str, Any] = field(default_factory=dict)

    def gain_experience(self, amount: int) -> None:
        self.experience += amount
        while self.experience >= self._exp_to_next_level():
            self.experience -= self._exp_to_next_level()
            self.level += 1
            # Simple level-up: +1 to one random stat
            choice = random.choice(["attack", "defense", "mana"])  # agility omitted for simplicity
            if choice == "attack":
                self.stats.attack += 1
            elif choice == "defense":
                self.stats.defense += 1
            elif choice == "mana":
                self.stats.mana += 5

    def _exp_to_next_level(self) -> int:
        return 25 + (self.level - 1) * 25


@dataclass
class Faction:
    name: str
    alignment: Alignment
    resources: Dict[str, int]
    hero: Hero
    units: List[Unit]
    buildings: Dict[str, int] = field(default_factory=dict)
    story_flags: Dict[str, Any] = field(default_factory=dict)

    def apply_passives(self) -> None:
        # Apply passive effects that alter starting units/heroes
        if self.name == "Humans":
            # +15% HP to all units in army (including hero)
            for u in [self.hero] + self.units:
                bonus = math.ceil(u.max_hp * 0.15)
                u.max_hp += bonus
                u.hp += bonus
        # Elves: +1 movement in forests (out-of-scope for battle grid). We'll mark a flag.
        if self.name == "Elves":
            self.story_flags["forest_move_bonus"] = 1
        # Demons: +20% to damage when striking first in combat -> handled in battle via flag
        if self.name == "Demons":
            self.story_flags["first_strike_bonus_damage"] = 0.20
        # Draconids passive handled by damage calc vs demons and fire immunity flag
        if self.name == "Draconids":
            self.story_flags["vs_demons_damage_bonus"] = 0.50
            self.story_flags["fire_immunity"] = True


# ==============================
# Battle system
# ==============================

GRID_COLS = ["A", "B", "C"]
GRID_ROWS = ["1", "2", "3"]


def all_cells() -> List[str]:
    return [c + r for c in GRID_COLS for r in GRID_ROWS]


class Battle:
    def __init__(self, player_faction: Faction, enemy_faction: Faction) -> None:
        self.player_faction = player_faction
        self.enemy_faction = enemy_faction
        self.grid_player: Dict[str, Optional[Unit]] = {cell: None for cell in all_cells()}
        self.grid_enemy: Dict[str, Optional[Unit]] = {cell: None for cell in all_cells()}
        self.turn_index: int = 0
        self.round_num: int = 1
        self.player_shield_active: int = 0  # Humans hero ability
        self.enemy_shield_active: int = 0
        self.slowed_units: Dict[int, int] = {}  # id(unit) -> slow_turns
        self.first_strike_done: Dict[Alignment, bool] = {Alignment.GOOD: False, Alignment.EVIL: False, Alignment.NEUTRAL: False}

    # ------------- Placement -------------
    def auto_place(self, units: List[Unit], grid: Dict[str, Optional[Unit]], side: str) -> None:
        # Simple left-to-right placement for player, right-to-left for enemy
        cells = all_cells()
        cells = sorted(cells, key=lambda k: (k[1], k[0]))  # order by row then col
        if side == "enemy":
            cells = list(reversed(cells))
        i = 0
        for cell in cells:
            if i >= len(units):
                break
            if grid[cell] is None:
                grid[cell] = units[i]
                i += 1

    # ------------- Utilities -------------
    @staticmethod
    def cell_distance(a: str, b: str) -> int:
        ax = GRID_COLS.index(a[0])
        ay = GRID_ROWS.index(a[1])
        bx = GRID_COLS.index(b[0])
        by = GRID_ROWS.index(b[1])
        return abs(ax - bx) + abs(ay - by)

    def find_unit_cell(self, unit: Unit, grid: Dict[str, Optional[Unit]]) -> Optional[str]:
        for cell, occupant in grid.items():
            if occupant is unit:
                return cell
        return None

    def units_in_grid(self, grid: Dict[str, Optional[Unit]]) -> List[Unit]:
        return [u for u in grid.values() if u and u.is_alive()]

    def remove_dead(self) -> None:
        for grid in (self.grid_player, self.grid_enemy):
            for cell in list(grid.keys()):
                u = grid[cell]
                if u is not None and not u.is_alive():
                    grid[cell] = None

    # ------------- Turn order -------------
    def initiative_order(self) -> List[Tuple[str, Unit]]:
        # Combine both sides, random initiative + hero agility bonus to all friendly units
        order: List[Tuple[str, Unit]] = []
        player_units = self.units_in_grid(self.grid_player)
        enemy_units = self.units_in_grid(self.grid_enemy)
        player_agility = self.player_faction.hero.stats.agility
        enemy_agility = self.enemy_faction.hero.stats.agility
        for u in player_units:
            score = random.randint(1, 10) + player_agility
            order.append(("player", (score, u)))
        for u in enemy_units:
            score = random.randint(1, 10) + enemy_agility
            order.append(("enemy", (score, u)))
        order.sort(key=lambda x: x[1][0], reverse=True)
        # Remove scores, keep side+unit
        return [(side, unit_score[1]) for side, unit_score in order]

    # ------------- Damage calc -------------
    def worldview_multiplier(self, attacker: Unit, defender: Unit) -> float:
        # Good vs Evil and vice versa: attacker gets +30% damage; defender receives +20% more from opposite worldview
        mult = 1.0
        if attacker.alignment == Alignment.GOOD and defender.alignment == Alignment.EVIL:
            mult *= 1.30
        if attacker.alignment == Alignment.EVIL and defender.alignment == Alignment.GOOD:
            mult *= 1.30
        # Defender receives +20% from opposite
        if (attacker.alignment == Alignment.GOOD and defender.alignment == Alignment.EVIL) or (
            attacker.alignment == Alignment.EVIL and defender.alignment == Alignment.GOOD
        ):
            mult *= 1.20
        # Neutral no bonuses
        # Draconids passive vs demons: +50%
        if isinstance(attacker, Hero) and attacker.passive_flags.get("vs_demons_damage_bonus"):
            if defender.alignment == Alignment.EVIL and defender.name.lower().find("demon") != -1:
                mult *= 1.0 + attacker.passive_flags["vs_demons_damage_bonus"]
        return mult

    def apply_first_strike_bonus(self, attacker: Unit, base_damage: float) -> float:
        # Demons passive: +20% damage when attacking first in combat
        # Model: First time an alignment attacks in this battle, if faction has flag, apply bonus
        if isinstance(attacker, Hero) and attacker.passive_flags.get("first_strike_bonus_damage") and not self.first_strike_done[attacker.alignment]:
            self.first_strike_done[attacker.alignment] = True
            return base_damage * (1.0 + attacker.passive_flags["first_strike_bonus_damage"])
        return base_damage

    def compute_damage(self, attacker: Unit, defender: Unit) -> int:
        dmg = attacker.base_damage
        # Hero attack stat as modifier
        if isinstance(attacker, Hero):
            dmg += attacker.stats.attack
        # Defender defense reduces
        if isinstance(defender, Hero):
            dmg = max(0, dmg - defender.stats.defense)
        # Crit trait (for specific unit e.g. Kogtiy Ohotnik)
        dmg = int(round(dmg * (attacker.crit_multiplier if attacker.crit_multiplier > 1.0 else 1.0)))
        # Worldview
        dmg = int(round(dmg * self.worldview_multiplier(attacker, defender)))
        # First strike bonus
        dmg = int(round(self.apply_first_strike_bonus(attacker, dmg)))
        return max(0, dmg)

    # ------------- Actions -------------
    def can_attack(self, attacker: Unit, attacker_grid: Dict[str, Optional[Unit]], defender_grid: Dict[str, Optional[Unit]], target: Unit) -> bool:
        cell_a = self.find_unit_cell(attacker, attacker_grid)
        cell_d = self.find_unit_cell(target, defender_grid)
        if not cell_a or not cell_d:
            return False
        dist = self.cell_distance(cell_a, cell_d)
        if attacker.is_ranged:
            return dist <= attacker.range_distance
        else:
            return dist == 1

    def move_towards(self, unit: Unit, src_grid: Dict[str, Optional[Unit]], dst_grid: Dict[str, Optional[Unit]], target: Unit) -> None:
        src = self.find_unit_cell(unit, src_grid)
        dst = self.find_unit_cell(target, dst_grid)
        if not src or not dst:
            return
        sx, sy = GRID_COLS.index(src[0]), GRID_ROWS.index(src[1])
        tx, ty = GRID_COLS.index(dst[0]), GRID_ROWS.index(dst[1])
        best: Optional[str] = None
        best_dist = 999
        for cell in all_cells():
            if src_grid[cell] is None:
                cx, cy = GRID_COLS.index(cell[0]), GRID_ROWS.index(cell[1])
                # Only allow moving 1 step (Manhattan)
                if abs(cx - sx) + abs(cy - sy) == 1:
                    d = abs(cx - tx) + abs(cy - ty)
                    if d < best_dist:
                        best_dist = d
                        best = cell
        if best:
            src_grid[best] = unit
            src_grid[src] = None

    def attack(self, attacker: Unit, defender: Unit, attacker_side: str) -> int:
        # Shield effects
        if attacker_side == "player":
            shield_active = self.enemy_shield_active
        else:
            shield_active = self.player_shield_active
        if shield_active > 0:
            # All damage to shielded side is blocked
            return 0

        dmg = self.compute_damage(attacker, defender)
        defender.hp -= dmg
        return dmg

    # ------------- Hero Abilities -------------
    def find_any_enemy_hero(self, side: str) -> Optional[Hero]:
        grid = self.grid_enemy if side == "player" else self.grid_player
        for u in self.units_in_grid(grid):
            if isinstance(u, Hero):
                return u
        return None

    def ability_shield_of_light(self, hero: Hero, target_side: str) -> None:
        # Blocks all damage to allies for 1 full round
        if target_side == "player":
            self.player_shield_active = 1
        else:
            self.enemy_shield_active = 1

    def ability_forest_wrath(self, hero: Hero, target_side: str) -> None:
        # 40 AOE to all enemies and slow 1 turn
        grid = self.grid_enemy if target_side == "player" else self.grid_player
        for u in self.units_in_grid(grid):
            if u.is_alive():
                dmg = 40
                # Fire immunity check for draconids irrelevant; this is nature damage
                u.hp -= dmg
                self.slowed_units[id(u)] = 1

    def ability_fel_portal(self, hero: Hero, side: str) -> None:
        # Summon 2 imps (5 dmg, 15 hp)
        summoned = [Unit(name="Imp", base_damage=5, max_hp=15, hp=15, is_ranged=False, range_distance=1, alignment=Alignment.EVIL),
                    Unit(name="Imp", base_damage=5, max_hp=15, hp=15, is_ranged=False, range_distance=1, alignment=Alignment.EVIL)]
        grid = self.grid_player if side == "player" else self.grid_enemy
        # Place into free cells
        for s in summoned:
            for cell in all_cells():
                if grid[cell] is None:
                    grid[cell] = s
                    break

    def ability_breath_of_eternity(self, hero: Hero, side: str, target: Optional[Unit]) -> None:
        # Spend 80% current mana to instantly kill 1 target (ignore defense)
        if not target:
            return
        hero.stats.mana = int(hero.stats.mana * 0.20)
        target.hp = 0

    # ------------- Round handling -------------
    def tick_round(self) -> None:
        # Tick ability cooldowns and slow durations
        for h in [self.player_faction.hero, self.enemy_faction.hero]:
            for ab in h.abilities:
                ab.tick()
        # Decrement shields
        if self.player_shield_active > 0:
            self.player_shield_active -= 1
        if self.enemy_shield_active > 0:
            self.enemy_shield_active -= 1
        # Heal-over-time units
        for u in self.units_in_grid(self.grid_player) + self.units_in_grid(self.grid_enemy):
            u.heal_tick()
        # Slow wear off
        for key in list(self.slowed_units.keys()):
            self.slowed_units[key] -= 1
            if self.slowed_units[key] <= 0:
                del self.slowed_units[key]

    # ------------- Win conditions -------------
    def hero_dead(self, grid: Dict[str, Optional[Unit]]) -> bool:
        for u in self.units_in_grid(grid):
            if isinstance(u, Hero) and not u.is_alive():
                return True
        return False

    def is_battle_over(self) -> Tuple[bool, Optional[str]]:
        if self.hero_dead(self.grid_enemy):
            return True, "player"
        if self.hero_dead(self.grid_player):
            return True, "enemy"
        # Also if one side has no units alive
        if not self.units_in_grid(self.grid_enemy):
            return True, "player"
        if not self.units_in_grid(self.grid_player):
            return True, "enemy"
        return False, None

    # ------------- I/O helpers -------------
    def print_grids(self) -> None:
        def grid_str(grid: Dict[str, Optional[Unit]]) -> str:
            lines = []
            for r in GRID_ROWS:
                row = []
                for c in GRID_COLS:
                    u = grid[c + r]
                    if u is None:
                        row.append("[   ]")
                    else:
                        short = (u.name[:3]).ljust(3)
                        row.append(f"[{short}]")
                lines.append(" ".join(row))
            return "\n".join(lines)
        print("Player grid:")
        print(grid_str(self.grid_player))
        print("Enemy grid:")
        print(grid_str(self.grid_enemy))

    # ------------- Main battle loop -------------
    def run(self) -> Tuple[bool, str]:
        # Place units including heroes
        player_army = [self.player_faction.hero] + [u for u in self.player_faction.units if u.is_alive()]
        enemy_army = [self.enemy_faction.hero] + [u for u in self.enemy_faction.units if u.is_alive()]
        self.auto_place(player_army, self.grid_player, side="player")
        self.auto_place(enemy_army, self.grid_enemy, side="enemy")

        print("Battle begins! Defeat the enemy hero to win.")
        while True:
            self.print_grids()
            over, winner = self.is_battle_over()
            if over:
                return True, winner or "draw"

            order = self.initiative_order()
            for side, unit in order:
                if not unit.is_alive():
                    continue
                over, winner = self.is_battle_over()
                if over:
                    break
                # Apply slow: skip action if slowed this round
                if id(unit) in self.slowed_units:
                    print(f"{unit.name} is slowed and loses action.")
                    continue

                if side == "player":
                    self.player_turn(unit)
                else:
                    self.ai_turn(unit)
                self.remove_dead()

            self.tick_round()
            self.round_num += 1

    # ------------- Player turn -------------
    def player_turn(self, unit: Unit) -> None:
        print(f"Your turn: {unit.name} (HP {unit.hp}/{unit.max_hp})")
        # Show actions based on type
        actions = ["attack", "move", "defend", "item"]
        selected_ability: Optional[Ability] = None
        owner_hero = self.player_faction.hero
        if isinstance(unit, Hero) and any(ab.ready() and owner_hero.stats.mana >= ab.mana_cost for ab in owner_hero.abilities):
            actions.insert(0, "ability")
        while True:
            print("Choose action: " + ", ".join(actions))
            choice = input("> ").strip().lower()
            if choice not in actions:
                print("Invalid action.")
                continue
            if choice == "ability":
                # List abilities
                for idx, ab in enumerate(owner_hero.abilities):
                    status = f"ready (mana {ab.mana_cost})" if ab.ready() else f"cd {ab.cooldown_left}"
                    print(f"{idx+1}. {ab.name} - {status} :: {ab.description}")
                try:
                    sel = int(input("Choose ability #: ")) - 1
                except ValueError:
                    print("Canceled.")
                    continue
                if not (0 <= sel < len(owner_hero.abilities)):
                    print("No such ability.")
                    continue
                ab = owner_hero.abilities[sel]
                if not ab.ready() or owner_hero.stats.mana < ab.mana_cost:
                    print("Ability not ready or insufficient mana.")
                    continue
                # Target selection if needed
                if ab.name == "Breath of Eternity":
                    enemy_units = self.units_in_grid(self.grid_enemy)
                    for i, eu in enumerate(enemy_units):
                        print(f"{i+1}. {eu.name} (HP {eu.hp})")
                    try:
                        sel_t = int(input("Target #: ")) - 1
                        target = enemy_units[sel_t] if 0 <= sel_t < len(enemy_units) else None
                    except Exception:
                        target = None
                    ab.effect(owner_hero, self, target)
                elif ab.name == "Shield of Light":
                    self.ability_shield_of_light(owner_hero, target_side="player")
                elif ab.name == "Forest Wrath":
                    self.ability_forest_wrath(owner_hero, target_side="player")
                elif ab.name == "Fel Portal":
                    self.ability_fel_portal(owner_hero, side="player")
                else:
                    print("Ability has no effect.")
                # spend mana and set cooldown
                owner_hero.stats.mana -= ab.mana_cost
                ab.cooldown_left = ab.cooldown_max
                print(f"Used ability: {ab.name}")
                break
            elif choice == "attack":
                # choose target in range
                enemies = self.units_in_grid(self.grid_enemy)
                in_range = [e for e in enemies if self.can_attack(unit, self.grid_player, self.grid_enemy, e)]
                if not in_range:
                    print("No targets in range.")
                    continue
                for i, e in enumerate(in_range):
                    print(f"{i+1}. {e.name} (HP {e.hp}/{e.max_hp})")
                try:
                    sel = int(input("Target #: ")) - 1
                except ValueError:
                    print("Canceled.")
                    continue
                if not (0 <= sel < len(in_range)):
                    print("Invalid target.")
                    continue
                target = in_range[sel]
                dmg = self.attack(unit, target, attacker_side="player")
                print(f"{unit.name} hits {target.name} for {dmg} dmg.")
                break
            elif choice == "move":
                # move towards weakest enemy
                enemies = sorted(self.units_in_grid(self.grid_enemy), key=lambda u: u.hp)
                if enemies:
                    self.move_towards(unit, self.grid_player, self.grid_enemy, enemies[0])
                    print(f"{unit.name} moves.")
                else:
                    print("No enemies to move towards.")
                break
            elif choice == "defend":
                # Defend: halve next incoming damage this round -> simulate by adding small temp defense
                if isinstance(unit, Hero):
                    unit.stats.defense += 5
                else:
                    unit.base_damage = max(0, unit.base_damage - 0)  # placeholder; simplifying
                print(f"{unit.name} defends.")
                break
            elif choice == "item":
                if self.player_faction.hero.inventory.get("medkit", 0) > 0:
                    unit.hp = min(unit.max_hp, unit.hp + 20)
                    self.player_faction.hero.inventory["medkit"] -= 1
                    print(f"Used medkit on {unit.name} (+20 HP).")
                else:
                    print("No items available.")
                break

    # ------------- AI turn -------------
    def ai_turn(self, unit: Unit) -> None:
        # Pseudo-code from spec
        # 1) Attack weakest in range
        player_units = self.units_in_grid(self.grid_player)
        if not player_units:
            return
        weakest = sorted(player_units, key=lambda u: u.hp)[0]
        if self.can_attack(unit, self.grid_enemy, self.grid_player, weakest):
            dmg = self.attack(unit, weakest, attacker_side="enemy")
            print(f"Enemy {unit.name} hits {weakest.name} for {dmg} dmg.")
            return
        # 2) Use ability if hero & ready vs player hero
        if isinstance(unit, Hero):
            hero = unit
            for ab in hero.abilities:
                if ab.ready() and hero.stats.mana >= ab.mana_cost:
                    # Prefer using on player hero when applicable
                    player_hero = self.player_faction.hero
                    if ab.name == "Forest Wrath":
                        self.ability_forest_wrath(hero, target_side="enemy")
                        hero.stats.mana -= ab.mana_cost
                        ab.cooldown_left = ab.cooldown_max
                        print(f"Enemy used {ab.name}.")
                        return
                    if ab.name == "Shield of Light":
                        self.ability_shield_of_light(hero, target_side="enemy")
                        hero.stats.mana -= ab.mana_cost
                        ab.cooldown_left = ab.cooldown_max
                        print(f"Enemy used {ab.name}.")
                        return
                    if ab.name == "Fel Portal":
                        self.ability_fel_portal(hero, side="enemy")
                        hero.stats.mana -= ab.mana_cost
                        ab.cooldown_left = ab.cooldown_max
                        print(f"Enemy used {ab.name}.")
                        return
                    if ab.name == "Breath of Eternity":
                        # Try to snipe player hero
                        self.ability_breath_of_eternity(hero, side="enemy", target=player_hero)
                        ab.cooldown_left = ab.cooldown_max
                        print(f"Enemy used {ab.name}.")
                        return
        # 3) Move towards weakest
        self.move_towards(unit, self.grid_enemy, self.grid_player, weakest)
        print(f"Enemy {unit.name} moves.")


# ==============================
# Game state, events, buildings
# ==============================

@dataclass
class GameState:
    faction: Faction
    turn: int = 1

    def to_json(self) -> Dict[str, Any]:
        def unit_to_dict(u: Unit) -> Dict[str, Any]:
            d = asdict(u)
            d["alignment"] = u.alignment.value
            # Remove callable from abilities
            if d.get("abilities"):
                abilities_serialized = []
                for ab in u.abilities:  # type: ignore
                    abilities_serialized.append({
                        "name": ab.name,
                        "cooldown_max": ab.cooldown_max,
                        "mana_cost": ab.mana_cost,
                        "cooldown_left": ab.cooldown_left,
                        "description": ab.description,
                    })
                d["abilities"] = abilities_serialized
            return d

        return {
            "turn": self.turn,
            "faction": {
                "name": self.faction.name,
                "alignment": self.faction.alignment.value,
                "resources": self.faction.resources,
                "buildings": self.faction.buildings,
                "story_flags": self.faction.story_flags,
                "hero": unit_to_dict(self.faction.hero),
                "units": [unit_to_dict(u) for u in self.faction.units],
            },
        }

    @staticmethod
    def from_json(d: Dict[str, Any]) -> "GameState":
        def dict_to_unit(u: Dict[str, Any]) -> Unit:
            alignment = Alignment(u.get("alignment", "Neutral"))
            if u.get("is_hero"):
                hero = Hero(
                    name=u["name"],
                    base_damage=u["base_damage"],
                    max_hp=u["max_hp"],
                    hp=u["hp"],
                    is_ranged=u.get("is_ranged", False),
                    range_distance=u.get("range_distance", 1),
                    healing_per_turn=u.get("healing_per_turn", 0),
                    crit_multiplier=u.get("crit_multiplier", 1.0),
                    alignment=alignment,
                    traits=u.get("traits", []),
                    stats=Stats(
                        attack=u.get("stats", {}).get("attack", 0),
                        defense=u.get("stats", {}).get("defense", 0),
                        mana=u.get("stats", {}).get("mana", 0),
                        agility=u.get("stats", {}).get("agility", 0),
                    ),
                    abilities=[],  # rebind later
                    inventory=u.get("inventory", {}),
                    level=u.get("level", 1),
                    experience=u.get("experience", 0),
                    is_hero=True,
                    passive_flags=u.get("passive_flags", {}),
                )
                return hero
            else:
                return Unit(
                    name=u["name"],
                    base_damage=u["base_damage"],
                    max_hp=u["max_hp"],
                    hp=u["hp"],
                    is_ranged=u.get("is_ranged", False),
                    range_distance=u.get("range_distance", 1),
                    healing_per_turn=u.get("healing_per_turn", 0),
                    crit_multiplier=u.get("crit_multiplier", 1.0),
                    alignment=alignment,
                    traits=u.get("traits", []),
                )

        fac = d["faction"]
        hero = dict_to_unit(fac["hero"])  # type: ignore
        # Reconstruct abilities from save if present
        try:
            abilities_data = fac.get("hero", {}).get("abilities", [])
            reconstructed: List[Ability] = []
            for ab in abilities_data:
                ability = Ability(
                    name=ab.get("name", ""),
                    cooldown_max=ab.get("cooldown_max", 0),
                    mana_cost=ab.get("mana_cost", 0),
                    effect=lambda h, b, t: None,  # will be rebound below
                    description=ab.get("description", ""),
                    cooldown_left=ab.get("cooldown_left", 0),
                )
                reconstructed.append(ability)
            hero.abilities = reconstructed  # type: ignore
        except Exception:
            pass
        units = [dict_to_unit(u) for u in fac["units"]]
        faction = Faction(
            name=fac["name"],
            alignment=Alignment(fac["alignment"]),
            resources=fac["resources"],
            hero=hero,  # type: ignore
            units=units,  # type: ignore
            buildings=fac.get("buildings", {}),
            story_flags=fac.get("story_flags", {}),
        )
        state = GameState(faction=faction, turn=d.get("turn", 1))
        # Rebind abilities based on faction/hero name
        bind_hero_abilities(state.faction)
        return state


# ==============================
# Content definitions (factions)
# ==============================


def create_humans() -> Faction:
    hero = Hero(
        name="Elian Regar",
        base_damage=12,
        max_hp=120,
        hp=120,
        is_ranged=False,
        range_distance=1,
        alignment=Alignment.GOOD,
        stats=Stats(attack=3, defense=2, mana=40, agility=1),
        abilities=[],
        inventory={"medkit": 1},
        passive_flags={},
    )
    # Abilities
    def shield_effect(h: Hero, b: Battle, t: Optional[Unit]) -> None:
        b.ability_shield_of_light(h, target_side="player")

    shield = Ability(
        name="Shield of Light",
        cooldown_max=3,
        mana_cost=15,
        effect=shield_effect,
        description="Block all damage to allies for 1 round.",
    )
    hero.abilities.append(shield)

    units = [
        Unit(name="Infantry", base_damage=10, max_hp=30, hp=30, is_ranged=False, alignment=Alignment.GOOD),
        Unit(name="Archer", base_damage=15, max_hp=20, hp=20, is_ranged=True, range_distance=3, alignment=Alignment.GOOD),
    ]
    faction = Faction(
        name="Humans",
        alignment=Alignment.GOOD,
        resources={"Gold": 20, "Steel": 10},
        hero=hero,
        units=units,
        buildings={},
        story_flags={},
    )
    faction.apply_passives()
    return faction


def create_elves() -> Faction:
    hero = Hero(
        name="Sylvia Moonfang",
        base_damage=9,
        max_hp=100,
        hp=100,
        is_ranged=True,
        range_distance=3,
        alignment=Alignment.GOOD,
        stats=Stats(attack=2, defense=1, mana=60, agility=2),
        abilities=[],
        inventory={"medkit": 1},
        passive_flags={},
    )

    def wrath_effect(h: Hero, b: Battle, t: Optional[Unit]) -> None:
        b.ability_forest_wrath(h, target_side="player")

    wrath = Ability(
        name="Forest Wrath",
        cooldown_max=4,
        mana_cost=25,
        effect=wrath_effect,
        description="Deal 40 damage to all enemies and slow them for 1 round.",
    )
    hero.abilities.append(wrath)

    units = [
        Unit(name="Druid", base_damage=8, max_hp=25, hp=25, is_ranged=False, healing_per_turn=5, alignment=Alignment.GOOD),
        Unit(name="Tree Warden", base_damage=12, max_hp=40, hp=40, is_ranged=False, alignment=Alignment.GOOD),
    ]
    faction = Faction(
        name="Elves",
        alignment=Alignment.GOOD,
        resources={"Wood": 20, "Mana Crystals": 10},
        hero=hero,
        units=units,
        buildings={},
        story_flags={},
    )
    faction.apply_passives()
    return faction


def create_demons() -> Faction:
    hero = Hero(
        name="Malkator",
        base_damage=16,
        max_hp=110,
        hp=110,
        is_ranged=False,
        range_distance=1,
        alignment=Alignment.EVIL,
        stats=Stats(attack=4, defense=1, mana=50, agility=1),
        abilities=[],
        inventory={"medkit": 1},
        passive_flags={"first_strike_bonus_damage": 0.20},
    )

    def portal_effect(h: Hero, b: Battle, t: Optional[Unit]) -> None:
        b.ability_fel_portal(h, side="player")

    portal = Ability(
        name="Fel Portal",
        cooldown_max=3,
        mana_cost=20,
        effect=portal_effect,
        description="Summon two imps (5 dmg, 15 HP).",
    )
    hero.abilities.append(portal)

    units = [
        Unit(name="Imp", base_damage=12, max_hp=20, hp=20, is_ranged=False, alignment=Alignment.EVIL),
        Unit(name="Bone Demon", base_damage=18, max_hp=35, hp=35, is_ranged=False, alignment=Alignment.EVIL),
    ]
    faction = Faction(
        name="Demons",
        alignment=Alignment.EVIL,
        resources={"Fel": 20, "Bones": 10},
        hero=hero,
        units=units,
        buildings={},
        story_flags={},
    )
    faction.apply_passives()
    return faction


def create_draconids() -> Faction:
    hero = Hero(
        name="Ryo Shimizu",
        base_damage=14,
        max_hp=110,
        hp=110,
        is_ranged=True,
        range_distance=2,
        alignment=Alignment.NEUTRAL,
        stats=Stats(attack=4, defense=2, mana=80, agility=1),
        abilities=[],
        inventory={"medkit": 1},
        passive_flags={"vs_demons_damage_bonus": 0.50, "fire_immunity": True},
    )

    def breath_effect(h: Hero, b: Battle, t: Optional[Unit]) -> None:
        b.ability_breath_of_eternity(h, side="player", target=t)

    breath = Ability(
        name="Breath of Eternity",
        cooldown_max=7,
        mana_cost=0,  # consumes 80% current mana dynamically
        effect=breath_effect,
        description="Spend 80% current mana to instantly kill one target.",
    )
    hero.abilities.append(breath)

    units = [
        Unit(name="Scaled Warrior", base_damage=14, max_hp=40, hp=40, is_ranged=False, alignment=Alignment.NEUTRAL),
        Unit(name="Clawed Hunter", base_damage=20, max_hp=25, hp=25, is_ranged=False, crit_multiplier=2.0, alignment=Alignment.NEUTRAL),
    ]
    faction = Faction(
        name="Draconids",
        alignment=Alignment.NEUTRAL,
        resources={"Dragonstone": 20, "Gems": 10},
        hero=hero,
        units=units,
        buildings={},
        story_flags={"vs_demons_damage_bonus": 0.50, "fire_immunity": True},
    )
    faction.apply_passives()
    return faction


def bind_hero_abilities(faction: Faction) -> None:
    # Rebind ability effects after loading
    if faction.name == "Humans":
        def shield_effect(h: Hero, b: Battle, t: Optional[Unit]) -> None:
            b.ability_shield_of_light(h, target_side="player")
        for ab in faction.hero.abilities:
            if ab.name == "Shield of Light":
                ab.effect = shield_effect
    elif faction.name == "Elves":
        def wrath_effect(h: Hero, b: Battle, t: Optional[Unit]) -> None:
            b.ability_forest_wrath(h, target_side="player")
        for ab in faction.hero.abilities:
            if ab.name == "Forest Wrath":
                ab.effect = wrath_effect
    elif faction.name == "Demons":
        def portal_effect(h: Hero, b: Battle, t: Optional[Unit]) -> None:
            b.ability_fel_portal(h, side="player")
        for ab in faction.hero.abilities:
            if ab.name == "Fel Portal":
                ab.effect = portal_effect
    elif faction.name == "Draconids":
        def breath_effect(h: Hero, b: Battle, t: Optional[Unit]) -> None:
            b.ability_breath_of_eternity(h, side="player", target=t)
        for ab in faction.hero.abilities:
            if ab.name == "Breath of Eternity":
                ab.effect = breath_effect


# ==============================
# Events & actions
# ==============================

POSITIVE_EVENTS = [
    ("Found a forgotten altar: +20 mana to hero.", lambda gs: setattr(gs.faction.hero.stats, "mana", gs.faction.hero.stats.mana + 20)),
    ("Trader: Trade 10 Gold -> 15 Wood.", lambda gs: _event_trade(gs, give=("Gold", 10), get=("Wood", 15))),
]

NEGATIVE_EVENTS = [
    ("Ambush! 3 enemy units attack immediately.", lambda gs: print("You narrowly escape this time (placeholder).")),
    ("Epidemic: All your units lose 10 HP.", lambda gs: _event_epidemic(gs)),
]

FACTION_STORY_EVENTS = {
    "Demons": [
        ("Sacrificial ritual: Kill 1 unit to gain +30 hero attack.", lambda gs: _event_sacrifice(gs)),
    ],
    "Draconids": [
        ("Ancient artifact: Ryo gains +10% mana.", lambda gs: _event_mana_boost(gs)),
    ],
}


def _event_trade(gs: GameState, give: Tuple[str, int], get: Tuple[str, int]) -> None:
    res = gs.faction.resources
    if res.get(give[0], 0) >= give[1]:
        res[give[0]] -= give[1]
        res[get[0]] = res.get(get[0], 0) + get[1]
        print("Trade successful.")
    else:
        print("Not enough resources to trade.")


def _event_epidemic(gs: GameState) -> None:
    for u in [gs.faction.hero] + gs.faction.units:
        u.hp = max(1, u.hp - 10)


def _event_sacrifice(gs: GameState) -> None:
    alive_units = [u for u in gs.faction.units if u.is_alive()]
    if not alive_units:
        print("No units to sacrifice.")
        return
    victim = alive_units[0]
    victim.hp = 0
    gs.faction.hero.stats.attack += 30
    print(f"You sacrificed {victim.name}. Hero attack +30.")


def _event_mana_boost(gs: GameState) -> None:
    hero = gs.faction.hero
    hero.stats.mana = int(hero.stats.mana * 1.10)


# ==============================
# Game loop utilities
# ==============================

SAVE_PATH = os.path.join(os.path.dirname(__file__), "save.json")


def save_game(state: GameState) -> None:
    with open(SAVE_PATH, "w", encoding="utf-8") as f:
        json.dump(state.to_json(), f, ensure_ascii=False, indent=2)
    print(f"Game saved to {SAVE_PATH}.")


def load_game() -> Optional[GameState]:
    if not os.path.exists(SAVE_PATH):
        print("No save found.")
        return None
    with open(SAVE_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    try:
        state = GameState.from_json(data)
        print("Game loaded.")
        return state
    except Exception as e:
        print(f"Failed to load save: {e}")
        return None


def choose_faction() -> Faction:
    options = [
        ("Humans", create_humans),
        ("Elves", create_elves),
        ("Demons", create_demons),
        ("Draconids", create_draconids),
    ]
    print("Choose your faction:")
    for i, (name, _) in enumerate(options):
        print(f"{i+1}. {name}")
    while True:
        try:
            sel = int(input("> ")) - 1
            if 0 <= sel < len(options):
                faction = options[sel][1]()
                bind_hero_abilities(faction)
                return faction
        except ValueError:
            pass
        print("Invalid selection.")


def random_event(state: GameState) -> None:
    if random.random() > 0.20:
        return
    pool = []
    pool.extend(POSITIVE_EVENTS)
    pool.extend(NEGATIVE_EVENTS)
    pool.extend(FACTION_STORY_EVENTS.get(state.faction.name, []))
    if not pool:
        return
    event_desc, effect = random.choice(pool)
    print(f"Event: {event_desc}")
    try:
        effect(state)
    except Exception as e:
        print(f"Event failed: {e}")


def resource_phase(state: GameState) -> None:
    per_turn_income = {
        "Humans": {"Gold": 10, "Steel": 5},
        "Elves": {"Wood": 10, "Mana Crystals": 5},
        "Demons": {"Fel": 10, "Bones": 5},
        "Draconids": {"Dragonstone": 10, "Gems": 5},
    }
    inc = per_turn_income.get(state.faction.name, {})
    for k, v in inc.items():
        state.faction.resources[k] = state.faction.resources.get(k, 0) + v
    # Barracks: +1 basic unit per building
    barracks = state.faction.buildings.get("Barracks", 0)
    for _ in range(barracks):
        # add first unit type again as a recruit
        if state.faction.name == "Humans":
            state.faction.units.append(Unit(name="Infantry", base_damage=10, max_hp=30, hp=30, alignment=Alignment.GOOD))
        elif state.faction.name == "Elves":
            state.faction.units.append(Unit(name="Druid", base_damage=8, max_hp=25, hp=25, healing_per_turn=5, alignment=Alignment.GOOD))
        elif state.faction.name == "Demons":
            state.faction.units.append(Unit(name="Imp", base_damage=12, max_hp=20, hp=20, alignment=Alignment.EVIL))
        elif state.faction.name == "Draconids":
            state.faction.units.append(Unit(name="Scaled Warrior", base_damage=14, max_hp=40, hp=40, alignment=Alignment.NEUTRAL))


def build_phase(state: GameState) -> None:
    print("Build Menu: 1) Barracks (cost varies) 2) Cancel")
    sel = input("> ").strip()
    if sel != "1":
        return
    costs = {
        "Humans": {"Gold": 20, "Steel": 10},
        "Elves": {"Wood": 20, "Mana Crystals": 5},
        "Demons": {"Fel": 20, "Bones": 10},
        "Draconids": {"Dragonstone": 20, "Gems": 10},
    }
    cost = costs.get(state.faction.name, {})
    res = state.faction.resources
    affordable = all(res.get(k, 0) >= v for k, v in cost.items())
    if not affordable:
        print("Not enough resources.")
        return
    for k, v in cost.items():
        res[k] -= v
    state.faction.buildings["Barracks"] = state.faction.buildings.get("Barracks", 0) + 1
    print("Built Barracks. +1 unit per turn.")


def attack_phase(state: GameState) -> None:
    # Create a basic enemy encounter based on a different alignment
    enemy_factories = {
        "Humans": create_demons,
        "Elves": create_demons,
        "Demons": create_elves,
        "Draconids": create_demons,
    }
    enemy = enemy_factories[state.faction.name]()
    bind_hero_abilities(enemy)
    battle = Battle(state.faction, enemy)
    ok, winner = battle.run()
    if ok and winner == "player":
        print("Victory! +30 exp, +15 resources (secondary).")
        state.faction.hero.gain_experience(30)
        # Reward some resource themed
        if state.faction.name == "Humans":
            state.faction.resources["Steel"] = state.faction.resources.get("Steel", 0) + 15
        elif state.faction.name == "Elves":
            state.faction.resources["Wood"] = state.faction.resources.get("Wood", 0) + 15
        elif state.faction.name == "Demons":
            state.faction.resources["Bones"] = state.faction.resources.get("Bones", 0) + 15
        elif state.faction.name == "Draconids":
            state.faction.resources["Gems"] = state.faction.resources.get("Gems", 0) + 15
    else:
        print("Defeat...")


def negotiate_phase(state: GameState) -> None:
    if state.faction.alignment == Alignment.EVIL:
        print("Negotiations are unavailable to Evil factions.")
        return
    print("You attempt negotiations with local powers... (placeholder result)")
    # Simple placeholder: 50% chance to gain small resources
    if random.random() < 0.5:
        print("Negotiations succeeded. +10 generic resource.")
        # add to first resource
        if state.faction.resources:
            key = list(state.faction.resources.keys())[0]
            state.faction.resources[key] += 10


# ==============================
# Main game loop
# ==============================

def new_game() -> GameState:
    faction = choose_faction()
    state = GameState(faction=faction)
    return state


def main_loop(state: GameState) -> None:
    while True:
        print("\n=== TURN", state.turn, "===")
        print("Resources:", state.faction.resources)
        print("Army:")
        print("- Hero:", state.faction.hero.name, f"HP {state.faction.hero.hp}/{state.faction.hero.max_hp}")
        for u in state.faction.units:
            print(f"- {u.name}: HP {u.hp}/{u.max_hp}, DMG {u.base_damage}")
        print("Actions: 1) Explore 2) Build 3) Attack 4) Negotiate 5) Save 6) Quit")
        sel = input("> ").strip()
        if sel == "1":
            print("You explore the surroundings...")
            random_event(state)
        elif sel == "2":
            build_phase(state)
        elif sel == "3":
            attack_phase(state)
        elif sel == "4":
            negotiate_phase(state)
        elif sel == "5":
            save_game(state)
        elif sel == "6":
            print("Goodbye!")
            break
        else:
            print("Invalid selection.")
            continue
        resource_phase(state)
        state.turn += 1


if __name__ == "__main__":
    # If called with --compile-only, just syntax-check and exit
    if "--compile-only" in sys.argv:
        sys.exit(0)
    print("Text 4X Strategy (Prototype)")
    print("1) New Game  2) Load Game  3) Quit")
    choice = input("> ").strip()
    if choice == "1":
        gs = new_game()
        main_loop(gs)
    elif choice == "2":
        gs = load_game()
        if gs:
            main_loop(gs)
    else:
        print("Goodbye!")