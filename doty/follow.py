"""Follow-through: for each call Doty made, did you do it, and did you die soon after one you didn't?

Only calls the game data can check are judged. Each has a kind (`ask_for`):
- "use" an item ("Glimmer yourself", "BKB now"): followed when the item goes on cooldown, loses a charge or is
  used up within USE_S. Judged only when it was ready as the call was made.
- "retreat" ("Back off, low HP", "Head back, no TP ready", "Get out now"): followed when you moved RETREAT_UNITS
  closer to your fountain, teleported, or reached your base within RETREAT_S. Dying first is not following it.
- "buy" an item ("Buy a TP scroll", "You can afford Black King Bar", the coach's "Buy BKB"): followed when it
  arrives within BUY_S (a TP scroll within TP_S).
- "skill" ("Level Charge of Darkness"): followed when the waiting skill point is spent within SKILL_S.

Doty's rules say what a call asks in `Advice.ask`; the coach's own lines are read from their words. Everything
else (a timer, "push mid now", the game plan) isn't judged: there's no telling from the game data whether you did
it. A call made again while the same one is still being watched counts once.

The review keeps each judged call; `summary` adds them up for the recap and for your games (knowledge/games.py).
"Died soon after" is a death within DIED_S of a use or retreat call you didn't follow, or a death without a TP
scroll after a "buy a TP" you didn't follow. It says what came next, not that the call would have saved you.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .advice import Advice
    from .knowledge.constants import Knowledge
    from .state import Snapshot

TP = "item_tpscroll"
USE_S = 5
RETREAT_S = 8
RETREAT_UNITS = 600  # world units closer to your fountain (a hero walks about 300 a second)
JUMP_UNITS = 2500  # a move this far between two updates is a teleport
BUY_S = 90
TP_S = 60
SKILL_S = 20
DIED_S = 20
WINDOW = {"use": USE_S, "retreat": RETREAT_S, "buy": BUY_S, "skill": SKILL_S}
FOUNTAIN = {"radiant": (-7100, -6600), "dire": (7000, 6400)}
KINDS = ("retreat", "use", "buy", "skill")  # the recap's order

RETREAT_WORDS = re.compile(r"\b(back off|head back|get out|retreat|fall back|walk away|back to (?:your |the )?"
                           r"(?:tower|base|fountain)|go back)\b", re.I)
NEGATED = re.compile(r"\b(don't|do not|dont|no need to|never|not)\b[^.,;!?]{0,20}$", re.I)
USE_WORDS = re.compile(r"\b(use|press|pop|cast|activate|hit)\b", re.I)
NOW = re.compile(r"\bnow\b", re.I)
TP_WORDS = re.compile(r"\b(buy|get|grab|carry)\s+(?:a\s+|another\s+)?(?:TP|town portal)\b", re.I)


def ask_for(adv: "Advice", kb: "Knowledge | None" = None, hero: str = "") -> list[tuple[str, str]]:
    """What a line asks the player to do, as (kind, item key or ""), [] when it isn't a call Doty can check."""
    if adv.ask:
        kind, _, item = adv.ask.partition(":")
        return [(kind, item)] if kind in WINDOW else []
    if adv.source != "coach" or adv.category not in ("coach", "trigger"):
        return []
    text = adv.speech or adv.text
    out: list[tuple[str, str]] = []
    m = RETREAT_WORDS.search(text)
    if m and not NEGATED.search(text[:m.start()]):
        out.append(("retreat", ""))
    if TP_WORDS.search(text):
        out.append(("buy", TP))
    if kb is not None:
        buys = kb.buy_mentions(text, hero)
        out += [("buy", item) for item in sorted(buys)]
        named = kb.item_mentions(text, hero) - buys
        # "BKB now", "Use Black King Bar", a prepared call naming an item; not "Blink Dagger is done"
        if named and (USE_WORDS.search(text) or NOW.search(text) or adv.category == "trigger"):
            out += [("use", item) for item in sorted(named)]
    return out


def _fountain_distance(pos: tuple[int, int] | None, team: str) -> float | None:
    home = FOUNTAIN.get(team)
    if pos is None or home is None:
        return None
    return math.hypot(pos[0] - home[0], pos[1] - home[1])


def _slots(snap: "Snapshot") -> list:
    return snap.inventory + snap.backpack + ([snap.teleport] if snap.teleport else [])


def _held(snap: "Snapshot", item: str) -> tuple[int, int, bool]:
    """(copies held, their charges, any of them on cooldown)."""
    found = [it for it in _slots(snap) if it.name == item]
    return len(found), sum(it.charges for it in found), any(it.cooldown > 0 for it in found)


@dataclass
class Call:
    clock: int
    kind: str
    item: str
    text: str
    base: dict[str, Any] = field(default_factory=dict)  # the game as the call was made
    followed: bool | None = None  # None: still being watched

    def to_dict(self) -> dict[str, Any]:
        return {"clock": self.clock, "kind": self.kind, "item": self.item, "text": self.text,
                "followed": bool(self.followed)}


class Watcher:
    """Calls being watched, and the ones judged. Feed it each call with the game as it stood (`call`), every update
    (`update`), and take the judged calls at the end (`judged`)."""

    def __init__(self, points=None) -> None:
        self.open: list[Call] = []
        self.done: list[dict[str, Any]] = []
        # skill points waiting to be spent (the recorder's own count, which knows the hero's abilities)
        self.points = points or (lambda snap: snap.unspent_skill_points)

    def call(self, adv: "Advice", clock: int, snap: "Snapshot | None", kb: "Knowledge | None" = None,
             hero: str = "") -> None:
        if snap is None or not snap.alive:
            return
        text = adv.speech or adv.text
        for kind, item in ask_for(adv, kb, hero):
            if any(c.kind == kind and c.item == item for c in self.open):
                continue  # (said again while it's still being watched: one call)
            base: dict[str, Any] = {}
            if kind == "use":
                if item not in snap.ready_items():
                    continue  # not ready as it was said: nothing to press
                base["held"] = _held(snap, item)
            elif kind == "retreat":
                dist = _fountain_distance(snap.position, snap.team)
                if dist is None or snap.in_own_base:
                    continue
                base["dist"], base["pos"] = dist, snap.position
            elif kind == "buy":
                if not item:
                    continue
                base["held"] = _held(snap, item)[0]
            elif kind == "skill":
                points = self.points(snap)
                if not points:
                    continue
                base["points"] = points
            self.open.append(Call(clock, kind, item, text, base))

    def update(self, snap: "Snapshot", purchases: list[tuple[str, int]] | None = None) -> None:
        """One game update: judge what it settles. `purchases` is every item that arrived, with its clock."""
        if not self.open:
            return
        clock = snap.clock
        still = []
        for c in self.open:
            limit = TP_S if c.item == TP else WINDOW[c.kind]
            c.followed = self._followed(c, snap, purchases or [], self.points)
            if c.followed is None and clock - c.clock > limit:
                c.followed = False
            if c.followed is None:
                still.append(c)
            else:
                self.done.append(c.to_dict())
        self.open = still

    @staticmethod
    def _followed(c: Call, snap: "Snapshot", purchases: list[tuple[str, int]], points_of) -> bool | None:
        if c.kind == "buy":
            return True if any(item == c.item and clock >= c.clock for item, clock in purchases) else None
        if c.kind == "skill":
            points = points_of(snap)
            return True if points is not None and points < c.base["points"] else None
        if not snap.alive:
            return False  # (died before doing it)
        if c.kind == "use":
            n, charges, cooling = _held(snap, c.item)
            n0, charges0, _ = c.base["held"]
            return True if cooling or n < n0 or charges < charges0 else None
        if c.kind == "retreat":
            if snap.in_own_base:
                return True
            pos, before = snap.position, c.base["pos"]
            dist = _fountain_distance(pos, snap.team)
            if pos is None or dist is None:
                return None
            if c.base["dist"] - dist >= RETREAT_UNITS:
                return True
            jumped = math.hypot(pos[0] - before[0], pos[1] - before[1]) >= JUMP_UNITS
            return True if jumped and dist < c.base["dist"] else None
        return None

    def judged(self) -> list[dict[str, Any]]:
        """Every call judged so far, oldest first (calls still inside their window aren't: the game ended first)."""
        return sorted(self.done, key=lambda c: c["clock"])


def died_after(call: dict[str, Any], death_clocks: list[int], tp_by: dict[int, bool] | None = None) -> int | None:
    """The clock of a death that came soon after a call you didn't follow (see the module notes), else None."""
    if call.get("followed"):
        return None
    at = int(call.get("clock") or 0)
    kind, item = call.get("kind"), call.get("item")
    if kind in ("use", "retreat"):
        return next((d for d in death_clocks if at <= d <= at + DIED_S), None)
    if kind == "buy" and item == TP:
        # the first death after it, while still without a TP scroll
        return next((d for d in death_clocks if d >= at and (tp_by or {}).get(d) is False), None)
    return None


def summary(calls: list[dict[str, Any]], death_clocks: list[int],
            tp_by: dict[int, bool] | None = None) -> dict[str, Any]:
    """{"calls", "followed", "died" (deaths soon after a call you didn't follow, each death once), "by": {kind:
    [calls, followed]}, "costly": [(call, death clock)] for those}; calls == 0 when nothing was judged."""
    by: dict[str, list[int]] = {}
    costly = []
    deaths_seen: set[int] = set()
    for c in calls:
        row = by.setdefault(str(c.get("kind")), [0, 0])
        row[0] += 1
        row[1] += bool(c.get("followed"))
        died = died_after(c, death_clocks, tp_by)
        if died is not None and died not in deaths_seen:
            deaths_seen.add(died)
            costly.append((c, died))
    return {"calls": len(calls), "followed": sum(bool(c.get("followed")) for c in calls), "died": len(costly),
            "by": {k: by[k] for k in KINDS if k in by}, "costly": costly}
