"""Review a decision the player could have made before a death.

Keep one observation per game second, limited to the current life. An earlier frame
is judged using only that frame. Later information selects a window to review, never
a killer or a cause. No coordinates, player identifiers or screenshots are retained.
"""

from __future__ import annotations

import math
import re
from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import nearby
from .knowledge import mapinfo

if TYPE_CHECKING:
    from .state import Snapshot

WINDOW = 8
LEAD = 5
MIN_LEAD = 2
HARD_CONTROL = ("stunned", "hexed", "muted")
REVIEW_GUIDANCE = ("Write three short coaching points for this player, most important first, one plain sentence "
                   "each with something concrete to practise next game. Prefer a timestamped decision before "
                   "a death. Use only this data. If evidence is missing, don't infer a cause or an available save.")
# Only tools with specific display names. Unknown cooldowns never count as ready.
TOOLS = {
    "item_black_king_bar": "BKB", "item_manta": "Manta", "item_glimmer_cape": "Glimmer Cape",
    "item_force_staff": "Force Staff", "item_hurricane_pike": "Hurricane Pike", "item_cyclone": "Eul's",
    "item_wind_waker": "Wind Waker", "item_ghost": "Ghost Scepter", "item_blink": "Blink Dagger",
    "item_invis_sword": "Shadow Blade", "item_silver_edge": "Silver Edge", "item_lotus_orb": "Lotus Orb",
    "item_swift_blink": "Swift Blink", "item_arcane_blink": "Arcane Blink",
    "item_overwhelming_blink": "Overwhelming Blink", "antimage_blink": "Blink",
    "queenofpain_blink": "Blink", "mirana_leap": "Leap", "slark_pounce": "Pounce",
    "faceless_void_time_walk": "Time Walk", "morphling_waveform": "Waveform",
}


@dataclass(frozen=True)
class Frame:
    clock: int
    hp: int
    enemies: int  # distinct visible markers within nearby.WITH_YOU, including possible illusions
    allies: int   # same radius, excludes the player
    nearest_ally: int | None
    deep: bool
    control: list[str]
    tools: dict[str, int]  # whole seconds left, 0 = reported castable, -1 = unavailable or unknown


def _tools(snap: Snapshot, flags: list[str]) -> dict[str, int]:
    out = {}
    for tool in [*snap.inventory, *(a for a in snap.abilities if a.level)]:
        if tool.name not in TOOLS or tool.passive or not math.isfinite(tool.cooldown):
            continue
        blocked = bool(set(flags) & {"stunned", "hexed", "muted" if tool.name.startswith("item_") else "silenced"})
        if tool.cooldown > 0:
            out[tool.name] = math.ceil(tool.cooldown)
        else:
            out[tool.name] = 0 if tool.can_cast and not blocked else -1
    return out


def _observe(snap: Snapshot) -> Frame | None:
    if (not 0 < snap.hp <= snap.max_hp or snap.in_own_base
            or any(type(snap.hero(flag)) is not bool for flag in HARD_CONTROL)):
        return None
    near = nearby.read(snap)
    # A partial minimap can't establish an absence of help. A marker with zero
    # vision is excluded by nearby.read, as are duplicate markers for one hero.
    if near is None or not near.reliable or near.allies_listed != 4:
        return None
    flags = [flag for flag in (*HARD_CONTROL, "silenced", "disarmed") if snap.hero(flag)]
    return Frame(snap.clock, max(1, round(snap.hp_pct * 100)), len(near.enemies_within(nearby.WITH_YOU)),
                 len(near.allies_within()), near.nearest_ally.distance if near.nearest_ally else None,
                 (mapinfo.depth(snap.position, snap.team) or 0) >= mapinfo.DEEP, flags, _tools(snap, flags))


class Timeline:
    """Bounded by the game clock even if a pause lasts longer than the HP history."""

    def __init__(self) -> None:
        self.frames: deque[Frame] = deque(maxlen=WINDOW + 1)
        self._life = ""
        self._last: int | None = None

    def observe(self, snap: Snapshot) -> None:
        if not snap.has_hero or not snap.in_game or snap.custom_game or snap.hero("alive") is not True:
            self._life = ""  # keep frames until the death counter catches up
            return
        if snap.paused:
            return
        clock = snap.clock
        if self._life != snap.hero_name or self._last is None or not 0 <= clock - self._last <= 2:
            self.frames.clear()
        elif self._last == clock:
            return
        self._life, self._last = snap.hero_name, clock
        try:
            point = _observe(snap)
        except (ValueError, TypeError, OverflowError):
            point = None  # a malformed optional cooldown or position isn't evidence
        if point:
            self.frames.append(point)

    def before(self, clock: int) -> list[Frame]:
        frames = [f for f in self.frames if clock - WINDOW <= f.clock < clock]
        if len(frames) < 2 or clock - frames[-1].clock > 2:
            return []
        # A reconnect or long gap in reliable map readings breaks the chain.
        for i in range(len(frames) - 1, 0, -1):
            if frames[i].clock - frames[i - 1].clock > 2:
                return frames[i:] if len(frames) - i >= 2 else []
        return frames


@dataclass(frozen=True)
class Decision:
    clock: int
    key: str
    cue: str
    action: str

    @property
    def text(self) -> str:
        return f"At {self.clock // 60}:{self.clock % 60:02d}, {self.cue}. {self.action}"


def _cue(frame: Frame) -> Decision | None:
    if frame.enemies < 1 or any(flag in frame.control for flag in HARD_CONTROL):
        return None
    t, enemies, allies = frame.clock, frame.enemies, frame.allies
    isolated = frame.nearest_ally is None or frame.nearest_ally > nearby.CLOSE
    if enemies > allies + 1:
        help_seen = "no allies" if not allies else ("one ally" if allies == 1 else f"{allies} allies")
        if frame.hp <= 10:
            action = "Next time, count the nearby icons before stepping in."
        elif allies:
            action = "Next time, fall back together and make them chase."
        elif isolated:
            action = "Next time, wait for backup before showing there."
        else:
            action = "Next time, let an ally get closer before you commit."
        return Decision(t, "numbers", f"{enemies} enemy icons and {help_seen} were within 1,500", action)
    if frame.hp <= 35:
        if frame.hp <= 10:
            action = "Next time, pick your exit before trading hits."
        elif allies:
            action = "Check who can take the next hit before trading again."
        else:
            action = "Break contact and heal before trading again."
        return Decision(t, "health", f"you had {frame.hp}% HP with an enemy icon within 1,500", action)
    if frame.deep and isolated:
        return Decision(t, "depth", "you were deep on their side with no ally within 3,000",
                        "Take the next wave closer to your team.")
    if enemies > allies:
        for key, name in TOOLS.items():
            wait = frame.tools.get(key, -1)
            if wait >= 3:
                return Decision(t, "cooldown", f"{name} had {wait}s left with an enemy icon within 1,500",
                                "Leave yourself an exit until it recharges.")
    if isolated:
        return Decision(t, "help", "an enemy icon was within 1,500 and no ally within 3,000",
                        "Keep a path back to your team before taking the duel.")
    return None


def choose(frames: list[Frame], death_clock: int) -> Decision | None:
    """Look five seconds back first. A tie goes to the earlier opportunity."""
    candidates = [f for f in frames if f.clock >= 0 and MIN_LEAD <= death_clock - f.clock <= WINDOW]
    # Prefer a moment where a choice is still practical over one at the brink of death.
    for frame in sorted(candidates, key=lambda f: (f.hp <= 10, abs(death_clock - f.clock - LEAD), f.clock)):
        if cue := _cue(frame):
            return cue
    return None


_ASK = re.compile(r"(?:(?:hey )?doty )?(?:(?:why|how) did i (?:just )?die(?: there)?|"
                  r"(?:explain|review) my last death|what (?:could|should) i have done before i died)")


def answer(question: str, snap: Snapshot | None, memory: dict) -> str:
    """Narrow English answers use the last death of this match, even after respawning."""
    text = " ".join(question.lower().replace(",", " ").split()).strip(" ?!.")
    if not _ASK.fullmatch(text) or not snap or not snap.in_game or snap.custom_game:
        return ""
    death = memory.get("last_death")
    if not death or death.get("clock", 0) > snap.clock:
        return "I haven't seen a death in this match yet."
    return death.get("decision") or "I didn't see a clear earlier decision. Check the replay five seconds before you died."
