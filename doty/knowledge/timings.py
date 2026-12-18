"""Map-objective timings for the current patch.

All times are in-game clock seconds (GSI map.clock_time). Keep this file the
single source of truth: the timer rules and the coach's system prompt both
read it, so a patch update is a one-file change. Sources for each number are
in docs/RESEARCH.md (Valve patch-note JSON + Liquipedia, checked 2026-11-04;
re-checked for 7.42 against Valve's 7.42 notes on 2026-11-18).
"""

from __future__ import annotations

from dataclasses import dataclass, replace

PATCH = "7.42"


@dataclass(frozen=True)
class Spawn:
    key: str
    label: str  # spoken/displayed name, e.g. "Power rune"
    first: int  # first spawn (clock seconds)
    every: int | None  # repeat interval; None = one-off
    until: int | None = None  # last spawn (inclusive), None = forever
    lead_setting: str = "rune_lead_s"  # which RulesConfig field gives the warning lead
    toggle: str | None = None  # RulesConfig bool that must be True to announce
    priority: int = 3  # advice.Priority value

    def next_after(self, clock: int) -> int | None:
        """First occurrence strictly after the clock, without enumerating the rest of the match."""
        if clock < self.first:
            return self.first
        if not self.every:
            return None
        t = clock + self.every - (clock - self.first) % self.every
        return t if self.until is None or t <= self.until else None

    def times_after(self, clock: int, horizon: int) -> list[int]:
        """Spawn times t with clock < t <= clock + horizon."""
        t = self.next_after(clock)
        end = clock + horizon
        if t is None or t > end:
            return []
        if not self.every:
            return [t]
        if self.until is not None:
            end = min(end, self.until)
        return list(range(t, end + 1, self.every))


TORMENTOR_FIRST_S = 900
SPAWNS: list[Spawn] = [
    # River and jungle at the horn, then every 4:00 at the two jungle spots (they stack).
    Spawn("bounty", "Bounty runes", first=0, every=240, toggle="announce_bounty_runes"),
    Spawn("water", "Water runes", first=120, every=120, until=240),
    Spawn("power", "Power rune", first=360, every=120),
    # Wisdom runes became Shrines of Wisdom in 7.38: stand in range 3s for XP.
    Spawn("wisdom", "Wisdom shrines", first=420, every=420),
    # A lotus grows every 3:00 into a free slot (max 6), so missing one isn't fatal.
    Spawn("lotus", "Lotus pools", first=180, every=180, priority=4),
    Spawn("tormentor", "Tormentor", first=TORMENTOR_FIRST_S, every=None),
    # Madstone neutral-item tiers (T1 is available from 0:00). 7.42 cut them from five to four; from 65:00
    # Madstones are unlimited (in the coach's summary, not announced).
    Spawn("neutral_t2", "Tier 2 neutral items", first=900, every=None, priority=4),
    Spawn("neutral_t3", "Tier 3 neutral items", first=1800, every=None, priority=4),
    Spawn("neutral_t4", "Tier 4 neutral items", first=3000, every=None, priority=4),
    # Camps respawn on the minute from 1:00; pull at about x:53-x:55 to stack.
    Spawn("stack", "Stack camps", first=60 + 53, every=60, lead_setting="stack_lead_s", toggle="announce_stacks"),
]

DAY_NIGHT_CYCLE_S = 600  # 5:00 day (from 0:00) then 5:00 night

# Roshan's respawn: a base time plus up to 3:00 at random (8:00-11:00 after a kill through 7.41). Since 7.42 the
# base drops by 1:00 each time he dies, to no less than 5:00. Valve's note doesn't say whether the first kill
# already counts, so the window after the n-th kill spans both readings: it opens at a base of 8:00 - n and
# closes at 8:00 - (n - 1) plus the random 3:00 (7:00-11:00 after the first kill, 5:00-8:00 from the fourth).
# Narrow it once a recorded match shows the real timer (the game now shows it too).
ROSHAN_RESPAWN_MIN_S = 480  # the base before any kill
ROSHAN_RESPAWN_RANDOM_S = 180
ROSHAN_RESPAWN_STEP_S = 60
ROSHAN_RESPAWN_FLOOR_S = 300
ROSHAN_RESPAWN_MAX_S = ROSHAN_RESPAWN_MIN_S + ROSHAN_RESPAWN_RANDOM_S
ROSHAN_ROAMS_FROM = 900  # stays in its starting pit until 15:00
AEGIS_DURATION_S = 300
TORMENTOR_RESPAWN_S = 600
BUYBACK_COOLDOWN_S = 480
# 7.42: the Glyph has 2 charges, each coming back 6:00 after use, with 7 s between uses (it no longer resets
# when towers fall).
GLYPH_CHARGES = 2
GLYPH_CHARGE_S = 360
UNLIMITED_MADSTONE_S = 3900

# Turbo changes particular intervals, never the whole game clock (sources in docs/RESEARCH.md).
TURBO_SPAWNS: list[Spawn] = [
    replace(sp, first=sp.first // 2, every=sp.every // 2 if sp.every else None)
    if sp.key.startswith("neutral_") or sp.key in ("lotus", "tormentor") else sp
    for sp in SPAWNS
]


def spawns(turbo: bool = False) -> list[Spawn]:
    return TURBO_SPAWNS if turbo else SPAWNS


def roshan_respawn(kills: int = 1) -> tuple[int, int]:
    """(soonest, latest) seconds from Roshan's `kills`-th death to his respawn, in a normal game (see above)."""
    n = max(1, int(kills or 1))
    soonest = max(ROSHAN_RESPAWN_FLOOR_S, ROSHAN_RESPAWN_MIN_S - n * ROSHAN_RESPAWN_STEP_S)
    latest = max(ROSHAN_RESPAWN_FLOOR_S, ROSHAN_RESPAWN_MIN_S - (n - 1) * ROSHAN_RESPAWN_STEP_S)
    return soonest, latest + ROSHAN_RESPAWN_RANDOM_S


def roshan_window(kill_clock: int, turbo: bool = False, kills: int = 1) -> tuple[int, int]:
    """When Roshan can be back after the kill at `kill_clock`, his `kills`-th this game. Turbo halves it."""
    lo, hi = roshan_respawn(kills)
    if turbo:
        from .mode import ROSHAN_RESPAWN_FACTOR

        lo, hi = int(lo * ROSHAN_RESPAWN_FACTOR), int(hi * ROSHAN_RESPAWN_FACTOR)
    return kill_clock + lo, kill_clock + hi


def roshan_kills(memory: dict | None) -> int:
    """How many Roshan kills this match Doty has seen (at least 1 once one is known)."""
    return max(1, len((memory or {}).get("roshan_kill_clocks") or ()))


def aegis_s(turbo: bool = False) -> int:
    if turbo:
        from .mode import AEGIS_S

        return AEGIS_S
    return AEGIS_DURATION_S


def is_day(clock: int) -> bool:
    """The *natural* cycle. Roshan and Tormentors follow this, not map.daytime,
    which Night Stalker's ultimate can flip."""
    return clock < 0 or (clock // (DAY_NIGHT_CYCLE_S // 2)) % 2 == 0


def roshan_pit(clock: int) -> str:
    """Since 7.41: from 15:00 Roshan walks to the other pit at each day/night change."""
    if clock < ROSHAN_ROAMS_FROM:
        return "starting pit (top, Dire side)"
    return "top pit (Dire side)" if is_day(clock) else "bottom pit (Radiant side)"


def tormentor_side(clock: int) -> str:
    return "bottom-right (Radiant) corner" if is_day(clock) else "top-left (Dire) corner"


def prompt_summary() -> str:
    return "\n".join([
        f"(patch {PATCH})",
        "- Bounty runes: 0:00 in river and jungle, then every 4:00 in the jungles (uncollected ones stack).",
        "- Water runes: both river spots at 2:00 and 4:00. Power rune: from 6:00, every 2:00, one random river spot.",
        "- Shrines of Wisdom (XP): every 7:00 from 7:00. Stand close for 3s uncontested.",
        "- Lotus pools: a lotus every 3:00, up to 6 stored.",
        f"- One Tormentor: first at {TORMENTOR_FIRST_S // 60}:00, respawn {TORMENTOR_RESPAWN_S // 60}:00 after death; "
        "bottom-right corner by day, top-left by night. Each kill gives every player 125 gold plus 50 per earlier "
        "Tormentor death, always drops a Greater Horn of Battle (one use, global, also from the backpack: summons a "
        "wave of super creeps in each lane, mega only after all enemy barracks fall), and from its 2nd death an Aghanim's "
        "Shard for a low-net-worth player.",
        f"- Roshan: respawns {roshan_respawn(1)[0] // 60}-{roshan_respawn(1)[1] // 60} min after his first death; "
        "each death makes the next respawn about a minute sooner, down to 5-8 min (the state's \"roshan\" has this "
        "game's window). From 15:00 he is in the top pit by day and the bottom pit by night. "
        "Drops Aegis (lasts 5:00); Banner from the 2nd kill; Cheese and Refresher Shard from the 3rd.",
        "- Neutral items: Madstone crafting; four tiers, unlocking at 0:00, 15:00, 30:00 and 50:00; unlimited "
        f"Madstones from {UNLIMITED_MADSTONE_S // 60}:00.",
        "- Neutral camps respawn every minute from 1:00; pull at about x:53-x:55 to stack. Each side's jungle has its "
        "own camps. Creeps pulled out of their lane walk up to 25% slower (not near the safe-lane tier 1 tower).",
        f"- Day 0:00-5:00, night 5:00-10:00, repeating. Buyback cooldown {BUYBACK_COOLDOWN_S // 60}:00. "
        f"Glyph: {GLYPH_CHARGES} charges, each back {GLYPH_CHARGE_S // 60}:00 after use, 7 s between uses.",
    ])


def patch_notes_summary() -> str:
    """What this patch changed that an AI's memory of older patches gets wrong (Valve's 7.42 notes)."""
    return "\n".join([
        f"(patch {PATCH}, new; trust this over what you remember)",
        "- Passive gold no longer grows over the game; every hero gets 50 experience a minute; towers, barracks "
        "and Roshan give less gold.",
        "- Base health 200 (was 120); 20 health per Strength (was 22).",
        "- Item Potency: illusions now apply most on-hit item effects (Desolator, Eye of Skadi, Diffusal Blade, "
        "Orb of Corrosion, Mage Slayer, Monkey King Bar) at reduced strength: 20% for most illusions, 35% Manta "
        "Style, 40% Illusion rune. The strongest source applies.",
        "- Gone from the game: Javelin, Khanda, Helm of the Overlord. New: Bloodslinger, Caduceus, Ristul's "
        "Devotion, Sabatons of Mordiggian, Skypiercer, Starforge; Quarterstaff is back (Butterfly, Mask of "
        "Madness and Monkey King Bar use it). Bloodthorn lost its Pierce passive (its active still makes attacks "
        "on the silenced target never miss). Monkey King Bar no longer gives melee range; Dragon Lance, Abyssal "
        "Blade and Harpoon do (+25 melee). Heaven's Halberd is a cheap Strength item now (no evasion).",
        "- Invisibility rune also hides you from True Sight while you stay away from enemy heroes and buildings. "
        "Smoke of Deceit: 4 in stock, faster restock.",
        "- After 30:00 a siege creep comes every 2:30 (two from 60:00), and a flagbearer every wave.",
    ])
