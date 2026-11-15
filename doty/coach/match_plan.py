"""The match plan: how this game is won, written by the stronger model and kept for the whole match.

Without it every live look started from scratch, and between deaths the coach drifted into "keep farming safely"
(docs/NEXT_PLAN.md, finding 2). With it, every look has a memory: the plan says how the game is won, the goal for
now and until when, the next objective, the two threats that matter and a few milestones; the fast live looks hold
the player to it, and the prepared calls it writes fire instantly.

What makes it more than a paragraph of advice:

- **Milestones code can check.** "Silver Edge by 14:00", "level 6 by 7:00", "60 last hits by 10:00", "at most 2
  deaths by 15:00", in a small fixed grammar (`parse_milestone`). Doty grades them live (open, done, missed) from
  the game data alone, shows them, and a missed or finished one is a reason to write the plan again.
- **If-then calls written ahead.** The plan arms prepared calls (triggers.py) that stay armed until the next
  revision, so "if they take Roshan, back off" fires the instant it comes true, with no AI in the loop.
- **Revised when the game changes, not only on a timer:** the lineup becomes known, the player dies, a milestone
  is made or missed, Roshan falls; and every few game minutes otherwise (`Keeper.due`). A revision that changes
  the plan says one line out loud, through the speech gate like any other.
- **Facts from code, judgement from the AI.** The AI picks and words the plan from the match brief, the state, the
  hero card's timings and the previous revision; every item and milestone it names is checked before it's kept.

The AI answers in JSON (`INSTRUCTION`): fields, not tags to parse out of prose.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from ..knowledge import mode as game_mode
from ..rules.base import mmss

FORMAT = 1
# How often the plan is written again when nothing else asks for it, in normal-game seconds (Turbo: half).
EVERY_S = 360
# Game seconds between two revisions; an event inside this gap waits for it (the first plan never waits).
MIN_GAP_S = 90
# A match's revisions at most: each is a request to the main model, about 1-3 US cents on Sonnet 5.5 (cold or warm
# cache), so the plan adds about 10 cents to a game.
MAX_REVISIONS = 8
MAX_MILESTONES = 4
MAX_CALLS = 4
MAX_THREATS = 2
FIELD_WORDS = 24  # a plan field longer than this is cut (the plan is read at a glance)
SAY_WORDS = 20
MILESTONE_AHEAD_S = 20 * 60  # a milestone further away than this isn't a milestone for this phase
MILESTONE_SOON_S = 20  # ...and one due sooner than this can't be worked towards

KINDS = ("item", "level", "last_hits", "deaths")
_TIME = r"(?P<m>\d{1,2}):(?P<s>[0-5]\d)"
_NUMBERED = re.compile(r"^(?:reach\s+)?(?P<kind>level|lvl|last[\s_-]?hits|lh|cs|deaths)\s*(?:<=|>=|=|of|at\s+most)?\s*"
                       r"(?P<n>\d{1,3})\s+by\s+" + _TIME + r"$", re.IGNORECASE)
_NUMBER_FIRST = re.compile(r"^(?:at\s+most\s+)?(?P<n>\d{1,3})\s+(?P<kind>last[\s_-]?hits|lh|cs|deaths?)\s+by\s+" + _TIME
                           + r"$", re.IGNORECASE)
_ITEM = re.compile(r"^(?:finish\s+|buy\s+|have\s+|get\s+)?(?P<item>[a-z][a-z0-9 _'-]{1,40}?)\s+by\s+" + _TIME + r"$",
                   re.IGNORECASE)
_KIND_WORDS = {"level": "level", "lvl": "level", "lh": "last_hits", "cs": "last_hits", "death": "deaths",
               "deaths": "deaths"}


@dataclass
class Milestone:
    kind: str  # "item" | "level" | "last_hits" | "deaths" (at most this many by then)
    var: str  # the item key for "item", else ""
    value: int  # the level / last hits to reach, or the deaths not to pass; 0 for an item
    by: int  # game clock
    label: str  # as shown: "Silver Edge by 14:00"
    state: str = "open"  # "open" | "done" | "missed"
    at: int | None = None  # clock it was made or missed

    def check(self, items: set[str], level: int, last_hits: int, deaths: int, clock: int) -> str:
        """'done' or 'missed' when that just happened, else ''."""
        if self.state != "open":
            return ""
        if self.kind == "deaths":
            if deaths > self.value:
                return self._settle("missed", clock)
            return self._settle("done", clock) if clock >= self.by else ""
        made = ((self.kind == "item" and self.var in items) or (self.kind == "level" and level >= self.value)
                or (self.kind == "last_hits" and last_hits >= self.value))
        if made:
            return self._settle("done", clock)
        return self._settle("missed", clock) if clock >= self.by else ""

    def _settle(self, state: str, clock: int) -> str:
        self.state, self.at = state, clock
        return state

    def status(self) -> str:
        if self.state == "done":
            return f"done at {mmss(self.at or 0)}" if self.kind != "deaths" else "held"
        if self.state == "missed":
            return f"missed ({mmss(self.at or 0)})"
        return "open"


@dataclass
class Plan:
    revision: int = 0
    written_at: int = 0  # game clock
    why: str = ""  # what made Doty write it ("the game is starting", "you died at 9:51", ...)
    win: str = ""  # how this game is won
    goal: str = ""  # the goal for now
    until: str = ""  # until when or what ("Silver Edge", "14:00")
    next: str = ""  # the next objective
    next_at: int | None = None  # when, if it has a time
    threats: list[str] = field(default_factory=list)
    milestones: list[Milestone] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)  # "condition => line", as armed
    build: list[str] = field(default_factory=list)  # item keys
    say: str = ""  # the one line said when this revision changes the plan
    changed: bool = True

    def open_milestones(self) -> list[Milestone]:
        return [m for m in self.milestones if m.state == "open"]

    def for_prompt(self, progress: Callable[[Milestone], str] | None = None) -> dict[str, Any]:
        """What every look is given as `match_plan`."""
        out: dict[str, Any] = {"written_at": mmss(self.written_at)}
        if self.win:
            out["how_this_game_is_won"] = self.win
        if self.goal:
            out["goal_now"] = self.goal + (f" (until {self.until})" if self.until else "")
        if self.next:
            out["next_objective"] = self.next + (f" at {mmss(self.next_at)}" if self.next_at is not None else "")
        if self.threats:
            out["threats"] = list(self.threats)
        if self.milestones:
            out["milestones"] = [f"{m.label}: {m.status()}" + (f", {progress(m)}" if progress and m.state == "open"
                                                                 and progress(m) else "") for m in self.milestones]
        return out

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Plan":
        d = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        d["milestones"] = [Milestone(**{k: v for k, v in m.items() if k in Milestone.__dataclass_fields__})
                           for m in d.get("milestones") or [] if isinstance(m, dict)]
        return cls(**d)


# the AI's answer ---------------------------------------------------------------------------------------------------
INSTRUCTION = (
    "Write or revise the plan for this whole match (it is kept, shown to the player, and every later look holds them "
    "to it). Reason: {why}. Base it on the match brief (with the player's own history, "
    "\"Your games\", when it's there: guard against their costliest habit), the game state, the hero card and "
    "previous_plan; every timing and item must come from those, never from memory. Reply with one JSON object and nothing else:\n"
    '{{"win": "how this game is won, for this lineup and this player\'s role (one sentence)",\n'
    ' "goal": "the goal for the next few minutes: an action and a place", "until": "an item, an event or m:ss",\n'
    ' "next": "the next objective (a tower, Roshan, a smoke, a fight window)", "next_at": "m:ss or empty",\n'
    ' "threats": ["the biggest threat to this player and its answer", "the second"],\n'
    ' "milestones": ["item_silver_edge by 14:00", "level 6 by 7:00", "last_hits 60 by 10:00", "deaths 1 by 12:00"],\n'
    ' "calls": ["condition => line said the instant it comes true"],\n'
    ' "build": ["item_x", "item_y"],\n'
    ' "changed": true, "say": "one sentence said aloud if the plan changed, else empty"}}\n'
    "Milestones: 2 to 4, each due between 1 and 15 game minutes from now, in exactly those four forms (an item's "
    "internal name, level N, last_hits N, deaths N meaning at most N deaths in the whole game by then); make them reachable but not "
    "certain. Calls: up to {calls}, conditions in the TRIGGER vocabulary, each line under 14 words, for what this "
    "plan expects to happen. build: the next 2-4 items to buy, internal names, in order, items not yet owned "
    "(follow the player's own build and skipped items in the state). changed: false when previous_plan still holds "
    "and you are only updating milestones; then say is empty. Write each text field in at most {words} words. "
    "If this isn't a live match, reply {{}}.")


def instruction(why: str) -> str:
    return INSTRUCTION.format(why=why, calls=MAX_CALLS, words=FIELD_WORDS)


def parse_reply(text: str) -> dict[str, Any] | None:
    """The JSON object in the AI's reply (code fences and words around it allowed), or None."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start:end + 1])
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def clock_of(raw: Any) -> int | None:
    """'14:00' / '14' (minutes) / 840 (seconds) -> seconds; None when it isn't a time."""
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return int(raw) if raw > 60 else int(raw) * 60
    if not isinstance(raw, str):
        return None
    m = re.search(r"(\d{1,2}):([0-5]\d)", raw)
    if m:
        return int(m.group(1)) * 60 + int(m.group(2))
    m = re.fullmatch(r"\s*(\d{1,2})\s*(?:min(?:utes?)?)?\s*", raw)
    return int(m.group(1)) * 60 if m else None


def cut(text: Any, words: int = FIELD_WORDS) -> str:
    """A plan field as one tidy line of at most `words` words."""
    if not isinstance(text, str):
        return ""
    parts = " ".join(text.split()).split(" ")
    out = " ".join(parts[:words]).strip()
    if len(parts) > words:
        out = out.rstrip(",;:") + "…"
    return out


def parse_milestone(raw: Any, clock: int, item_key: Callable[[str], str | None],
                    item_label: Callable[[str], str]) -> Milestone | None:
    """One milestone in the fixed grammar, or None (unknown form or item, or due too soon or too late)."""
    if not isinstance(raw, str):
        return None
    text = " ".join(raw.strip().strip(".").split())
    m = _NUMBERED.match(text) or _NUMBER_FIRST.match(text)
    if m:
        word = m.group("kind").lower().replace(" ", "_").replace("-", "_")
        kind = "last_hits" if word.startswith("last") else _KIND_WORDS.get(word, word)
        value = int(m.group("n"))
        item = ""
    else:
        m = _ITEM.match(text)
        if not m:
            return None
        item = item_key(m.group("item").strip())
        if not item:
            return None
        kind, value = "item", 0
    by = int(m.group("m")) * 60 + int(m.group("s"))
    if not clock + MILESTONE_SOON_S <= by <= max(clock, 0) + MILESTONE_AHEAD_S:
        return None
    if kind == "level" and not 1 < value <= 30 or kind == "last_hits" and value <= 0:
        return None
    if kind == "item":
        label = f"{item_label(item)} by {mmss(by)}"
    elif kind == "level":
        label = f"Level {value} by {mmss(by)}"
    elif kind == "last_hits":
        label = f"{value} last hits by {mmss(by)}"
    else:
        label = (f"No deaths by {mmss(by)}" if value == 0 else
                 f"At most {value} death{'s' if value != 1 else ''} by {mmss(by)}")
    return Milestone(kind, item, value, by, label)


# the keeper --------------------------------------------------------------------------------------------------------
class Keeper:
    """This match's plan, its revisions and what asks for the next one. The coach owns one and clears it with
    each new match; the plan itself is also put in match memory (`store.memory["match_plan"]`) for the app, the
    match's review and the record."""

    def __init__(self) -> None:
        self.plan: Plan | None = None
        self.log: list[Plan] = []  # every revision (its milestones keep being graded: they're the same objects)
        self.reasons: list[str] = []  # what asked for a revision that hasn't been written yet
        self.last_clock: int | None = None  # clock the latest revision was asked for
        self.revisions = 0
        self.failures = 0

    def clear(self) -> None:
        self.__init__()

    def ask(self, why: str) -> None:
        """Something happened that the plan should answer (written at the next allowed moment)."""
        if why and why not in self.reasons:
            self.reasons.append(why)

    def due(self, clock: int, mode: game_mode.Mode = game_mode.NORMAL) -> str:
        """The reason to write the plan now ('' if not now)."""
        if self.revisions >= MAX_REVISIONS or self.failures >= 3:
            return ""
        if self.plan is None and self.last_clock is None:
            return self.reasons[0] if self.reasons else (
                "the game is starting" if clock < 90 else f"Doty joined this game at {mmss(clock)}")
        if self.last_clock is not None and clock - self.last_clock < MIN_GAP_S:
            return ""
        if self.reasons:
            return "; ".join(self.reasons)
        if self.last_clock is not None and clock - self.last_clock >= mode.at(EVERY_S):
            return "a regular check: the game has moved on since the last plan"
        return ""

    def started(self, clock: int) -> None:
        self.last_clock = clock
        self.revisions += 1
        self.reasons.clear()

    def check(self, items: set[str], level: int, last_hits: int, deaths: int, clock: int) -> list[Milestone]:
        """Milestones settled by this update (made or missed); each is also a reason for the next revision."""
        if self.plan is None:
            return []
        settled = [m for m in self.plan.milestones if m.check(items, level, last_hits, deaths, clock)]
        for m in settled:
            self.ask(f"milestone {m.state}: {m.label}")
        return settled

    def adopt(self, plan: Plan) -> None:
        """A new revision. Milestones the previous one had made or missed stay in the log, not in the plan."""
        self.plan = plan
        self.log.append(plan)

    def summary(self) -> dict[str, Any]:
        """For the review: how many revisions, the last plan's "how it's won", and every milestone once, as it ended
        (a milestone repeated by a later revision counts once, with its latest state)."""
        seen: dict[str, dict[str, Any]] = {}
        for rev in self.log:
            for m in rev.milestones:
                seen[m.label] = asdict(m)
        return {"revisions": len(self.log), "win": self.plan.win if self.plan else "",
                "milestones": list(seen.values())}
