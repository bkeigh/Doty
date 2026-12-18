"""Who is near the player right now, from the game data's own minimap list (lineup.py reads the same list).

Dota sends the player the units on their own minimap ("minimap": {"o0": {"unitname", "team", "image", "xpos",
"ypos", "visionrange"}, ...}): allies always, enemies while the player's team can see them. That is exactly what
the player's own minimap shows, so it stays on the fair-play side of the line. What real records show
(2026-11-24, seven matches):

- An entry with visionrange 0 isn't where that hero is now. An ally's is a dead hero's; an enemy's is a marker
  frozen where it walked into the fog (a Spectre stayed on the same spot for 100 seconds, next to the live one
  moving across the map). A live hero gives vision: 1800 by day, 800 at night.
- Illusions are listed under their hero's name too, after the hero itself.

The coach used to judge "you're alone" from a small picture of the minimap, where an ally's marker sitting under
the player's own can't be seen. Real matches: "Walk back to your tower now, you're alone past the river" with
Dragon Knight 260 units away and Lich 414, on the player's own side of the map; "you're alone deep" with three
allies within 700.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .lineup import ENEMY_ICONS, HERO_PREFIX, OWN_ICONS, TEAM_SIDE

if TYPE_CHECKING:
    from .state import Snapshot

# World units (the map is about 16,000 across; a hero's attack reaches 150-700, most spells 600-900, and the
# screen shows about 2,000 across).
WITH_YOU = 1500  # in the same fight: a spell and a few steps away
CLOSE = 3000  # a few seconds' walk: can join a fight that starts now
ENEMIES_SHOWN = 5


@dataclass(frozen=True)
class Seen:
    npc: str
    pos: tuple[int, int]
    distance: int


@dataclass(frozen=True)
class Nearby:
    """One update's minimap list, as seen from the player's hero."""

    allies: tuple[Seen, ...]  # living allies with a current position, nearest first (the player not among them)
    enemies: tuple[Seen, ...]  # enemy heroes on the minimap now, nearest first
    allies_listed: int  # allied heroes in the list at all, dead ones too
    reliable: bool = True  # no hero had an unreadable vision or position field

    def allies_within(self, radius: float = WITH_YOU) -> list[Seen]:
        return [a for a in self.allies if a.distance <= radius]

    def enemies_within(self, radius: float = CLOSE) -> list[Seen]:
        return [e for e in self.enemies if e.distance <= radius]

    @property
    def alone(self) -> bool:
        """No living ally within a few seconds' walk."""
        return not self.allies_within(CLOSE)

    @property
    def nearest_ally(self) -> Seen | None:
        return self.allies[0] if self.allies else None


def outnumbered(snap: "Snapshot") -> bool:
    """Do visible enemies in immediate fighting range outnumber us, including the player?"""
    near = read(snap)
    return near is not None and len(near.enemies_within(WITH_YOU)) > 1 + len(near.allies_within())


def push_advantage(snap: "Snapshot", enemies_dead: int, allies_dead: int) -> bool:
    """The lead on the top bar must also be usable by the player's hero."""
    return enemies_dead - allies_dead >= 2 and snap.alive and snap.hp_pct >= 0.5 and not outnumbered(snap)


def read(snap: "Snapshot") -> Nearby | None:
    """Who is near the player's hero in this update. None when it can't be told: no minimap list (an old client,
    the cfg without it), no position, no team, or the player is dead (nothing is "near" a hero in the fountain).
    Worked out once per update (the rules, the prepared calls, the history and the coach all ask)."""
    try:
        return snap.__dict__["_nearby"]
    except KeyError:
        pass
    near = snap.__dict__["_nearby"] = _read(snap)
    return near


def _read(snap: "Snapshot") -> Nearby | None:
    minimap = snap.raw.get("minimap")
    team = (snap.team or "").lower()
    me = snap.position
    if not isinstance(minimap, dict) or not minimap or me is None or team not in ("radiant", "dire") or not snap.alive:
        return None
    own = snap.hero_name
    allies: dict[str, Seen] = {}
    enemies: dict[str, Seen] = {}
    listed: set[str] = set()
    reliable = True
    for key, unit in sorted(minimap.items(), key=lambda kv: _order(kv[0])):
        if not isinstance(unit, dict):
            continue
        npc, icon = str(unit.get("unitname") or ""), unit.get("image")
        if not npc.startswith(HERO_PREFIX) or npc == own:
            continue
        side = TEAM_SIDE.get(unit.get("team"))
        if icon in OWN_ICONS and side == team:
            listed.add(npc)
            book = allies
        elif icon in ENEMY_ICONS and side is not None and side != team:
            book = enemies
        else:
            continue  # a plain circle before the game, or the icon and the team number disagree
        vision = unit.get("visionrange")
        if type(vision) not in (int, float) or not math.isfinite(vision) or vision < 0:
            reliable = False
            continue
        if not vision:
            continue  # dead, or a marker left where it went into the fog
        try:
            pos = (int(unit["xpos"]), int(unit["ypos"]))
        except (KeyError, TypeError, ValueError, OverflowError):
            reliable = False
            continue
        seen = Seen(npc, pos, round(math.dist(me, pos)))
        if book is allies:
            allies.setdefault(npc, seen)  # the hero is listed before its illusions
        elif npc not in enemies or seen.distance < enemies[npc].distance:
            enemies[npc] = seen  # an enemy's illusion beside you is as much a warning as the hero
    if not listed:
        return None  # (allies are always listed: without one, the list isn't telling us anything)
    by_distance = lambda s: s.distance  # noqa: E731
    return Nearby(tuple(sorted(allies.values(), key=by_distance)), tuple(sorted(enemies.values(), key=by_distance)),
                  len(listed), reliable)


def _order(key: str) -> int:
    digits = re.sub(r"\D", "", key)
    return int(digits) if digits else 0


def facts(near: Nearby | None) -> dict[str, float | bool]:
    """The prepared calls' words for it (triggers.py): allies_near, enemies_near, enemies_seen and alone. Empty
    when it can't be told (a call that uses one then waits)."""
    if near is None:
        return {}
    return {"allies_near": len(near.allies_within(WITH_YOU)), "enemies_near": len(near.enemies_within(CLOSE)),
            "enemies_seen": len(near.enemies), "alone": near.alone}


def summary(near: Nearby | None, name, where, enemies: list[str] | None = None,
            dead: list[str] | None = None) -> dict[str, Any]:
    """For the coach's state ("near_you"). `name`: npc -> display name; `where`: a position -> words for it
    (mapinfo.describe for the player's team). `enemies`: the confirmed enemy lineup (display names), so the ones
    not on the minimap can be listed; `dead`: enemies dead right now (display names), who aren't "missing"."""
    if near is None:
        return {}

    def far(s: Seen) -> str:
        return f"{name(s.npc)}, {s.distance:,} away"

    out: dict[str, Any] = {"alone": near.alone}
    with_you = near.allies_within(WITH_YOU)
    close = [a for a in near.allies_within(CLOSE) if a not in with_you]
    if with_you:
        out["allies_with_you"] = [far(a) for a in with_you]
    if close:
        out["allies_close"] = [far(a) for a in close]
    if not with_you and near.nearest_ally is not None:
        a = near.nearest_ally
        spot = where(a.pos)
        out["nearest_ally"] = far(a) + (f" ({spot})" if spot else "")
    dead_allies = near.allies_listed - len(near.allies)
    if dead_allies > 0:
        out["allies_not_on_map"] = dead_allies  # (dead, mostly)
    shown = [f"{far(e)}" + (f" ({where(e.pos)})" if where(e.pos) else "") for e in near.enemies[:ENEMIES_SHOWN]]
    out["enemies_on_minimap"] = shown or "none"
    if enemies:
        on_map = {name(e.npc) for e in near.enemies}
        gone = [n for n in enemies if n and n not in on_map and n not in (dead or [])]
        if gone:
            out["enemies_missing"] = gone
    return out


# What a line says about the player being alone -------------------------------------------------------------------
# "you're alone", "you are alone past the river", "you're low and alone", "you're deep alone", "you're by yourself":
# a claim about right now. "Don't walk out alone", "if you're alone, back off" and "charge heroes who are alone"
# aren't (a warning, a condition, someone else).
ALONE_CLAIM = re.compile(
    r"\byou(?:'re| are)\s+(?:[\w']+\s+){0,3}?(?:alone|by yourself|on your own|isolated)\b"
    r"|\b(?:low|deep|far|out)\s+(?:and\s+)?alone\b",
    re.IGNORECASE)
NOT_A_CLAIM = re.compile(r"\b(?:if|when|whenever|unless|don't|do not|never|avoid|not)\b", re.IGNORECASE)


# "you're past the river", "you are on their side", "you're deep": where the player is, right now.
PAST_RIVER_CLAIM = re.compile(
    r"\byou(?:'re| are)\s+(?:[\w']+\s+){0,3}?(?:past|over|across) the river\b"
    r"|\byou(?:'re| are)\s+(?:[\w']+\s+){0,3}?(?:on|in) (?:their|the enemy's) (?:side|half|jungle|territory)\b"
    r"|\byou(?:'re| are)\s+(?:too\s+|so\s+|very\s+)?deep\b(?!\s+(?:in|on) your)",
    re.IGNORECASE)
OWN_SIDE = 1500  # world units on the player's own side of the river: nobody would call that "past the river"


def _claimed(pattern: re.Pattern, text: str) -> bool:
    text = text or ""
    for m in pattern.finditer(text):
        clause = re.split(r"[.;:!?,]", text[:m.start()])[-1]  # (the words before it, in its own clause)
        if not NOT_A_CLAIM.search(clause):
            return True
    return False


def claims_alone(text: str) -> bool:
    return _claimed(ALONE_CLAIM, text)


def claims_enemy_side(text: str) -> bool:
    return _claimed(PAST_RIVER_CLAIM, text)


def wrong_place(text: str, snap: "Snapshot") -> str:
    """Why a line is wrong about where the player is ('' when it isn't, or it can't be told): it says they're past
    the river, or deep on the enemy's side, while the game data has them well inside their own half."""
    from .knowledge import mapinfo

    if not snap.alive or not claims_enemy_side(text):
        return ""
    depth = mapinfo.depth(snap.position, snap.team)
    if depth is None or depth > -OWN_SIDE:
        return ""
    return f"says the player is on the enemy's side, but they are on their own ({mapinfo.describe(snap.position, snap.team)})"


def false_alone(text: str, near: Nearby | None, name=None) -> str:
    """Why a line is wrong to call the player alone ('' when it isn't, or it can't be told): an ally is with them.
    `name`: npc -> display name, for the reason."""
    if near is None or not claims_alone(text):
        return ""
    with_you = near.allies_within(WITH_YOU)
    if not with_you:
        return ""
    a = with_you[0]
    who = name(a.npc) if name else a.npc.removeprefix(HERO_PREFIX).replace("_", " ")
    return f"says the player is alone, but {who} is {a.distance:,} away"
