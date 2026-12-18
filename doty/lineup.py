"""Who is in this game, and on which side: votes from the coach's reads of the top bar and the draft.

A single read of ten small portraits is easy to get wrong (a hero on the wrong side, or one that isn't
in the game at all), and one bad read used to stick for the whole match. So every read is a vote:

- The player's own hero comes from the game data (GSI), and it anchors their side. A read that puts it
  on the other team has the sides swapped and is flipped; a read with a full side that leaves it out is
  dropped.
- A hero counts as confirmed on a side once two reads agree, and more reads put it there than on the
  other side. Heroes read only once stay unconfirmed and are never shown to the coach as fact.
- What the game data itself says outranks every read of the screen (`Sightings`, below): the heroes on
  the player's own minimap, which Dota sends with the rest of the game data, each with its team.

Lists are of npc names (npc_dota_hero_x); the coach maps them to display names.
"""

from __future__ import annotations

import re
import threading
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

SIDES = ("radiant", "dire")
CONFIRM_VOTES = 2
OWN_VOTES = 100  # the player's own hero, straight from the game data
HERO_PREFIX = "npc_dota_hero_"


def other(side: str) -> str:
    return "dire" if side == "radiant" else "radiant"


@dataclass
class Lineup:
    votes: dict[str, Counter] = field(default_factory=lambda: {s: Counter() for s in SIDES})
    # Heroes the game data itself puts on each side (Sightings.facts): never outvoted by a read of the screen.
    facts: dict[str, list[str]] = field(default_factory=lambda: {s: [] for s in SIDES})
    reads: int = 0
    rejected: int = 0
    # The coach adds votes on the event loop while the screen reader (its own thread) reads them.
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False, compare=False)

    def know(self, radiant: list[str], dire: list[str]) -> bool:
        """The heroes the game data puts on each side. True when that changed what is known. A hero already known
        keeps its place in the list (the match brief is built from it and cached: the same heroes must read the
        same)."""
        with self._lock:
            new = {"radiant": _unique(radiant)[:5], "dire": _unique(dire)[:5]}
            both = set(new["radiant"]) & set(new["dire"])
            if both:  # (Sightings never says this; a caller's mistake mustn't put a hero on both teams)
                new = {s: [h for h in names if h not in both] for s, names in new.items()}
            new = {s: [h for h in self.facts[s] if h in names] + [h for h in names if h not in self.facts[s]]
                   for s, names in new.items()}
            if new == self.facts:
                return False
            self.facts = new
            return True

    def add(self, radiant: list[str], dire: list[str], own: str = "", team: str = "", weight: int = 1) -> bool:
        """Count one read. Returns False if it was dropped as inconsistent with the game data."""
        with self._lock:
            return self._add(radiant, dire, own, team, weight)

    def _add(self, radiant: list[str], dire: list[str], own: str, team: str, weight: int) -> bool:
        sides = {"radiant": _unique(radiant)[:5], "dire": _unique(dire)[:5]}
        both = set(sides["radiant"]) & set(sides["dire"])
        if both:  # the same hero on both teams: that part of the read is noise
            sides = {s: [h for h in names if h not in both] for s, names in sides.items()}
        team = (team or "").lower()
        if own and team in SIDES:
            if own in sides[other(team)] and own not in sides[team]:
                sides = {team: sides[other(team)], other(team): sides[team]}  # read with the sides swapped
            if own not in sides[team]:
                if len(sides[team]) >= 5:
                    self.rejected += 1
                    return False  # a full side without the player's own hero: a misread
                sides[team].append(own)
            self.votes[team][own] = max(self.votes[team][own], OWN_VOTES)
        if sum(len(v) for v in sides.values()) < 3:
            self.rejected += 1
            return False
        for side, names in sides.items():
            for npc in names:
                self.votes[side][npc] += weight
        self.reads += 1
        return True

    def confirmed(self, side: str) -> list[str]:
        """Heroes on `side` (at most five): the ones the game data names first, then the ones two reads of the
        screen agree on, most-voted first. A hero the game data puts on either side is never added from a read."""
        with self._lock:
            mine, theirs = self.votes[side], self.votes[other(side)]
            known = set(self.facts[side]) | set(self.facts[other(side)])
            names = [h for h, n in mine.items() if n >= CONFIRM_VOTES and n > theirs.get(h, 0) and h not in known]
            return (list(self.facts[side]) + sorted(names, key=lambda h: -mine[h]))[:5]

    def as_dict(self) -> dict[str, list[str]]:
        return {s: self.confirmed(s) for s in SIDES}

    @property
    def complete(self) -> bool:
        return all(len(self.confirmed(s)) == 5 for s in SIDES)

    def side_of(self, npc: str) -> str | None:
        for s in SIDES:
            if npc in self.confirmed(s):
                return s
        return None


def _unique(names: list[str]) -> list[str]:
    seen: list[str] = []
    for n in names:
        if n and n not in seen:
            seen.append(n)
    return seen


# The game data's own list of who is on the minimap ---------------------------------------------------------------
# Dota sends a player the units on their own minimap ("minimap": {"o0": {"unitname", "team", "image", "xpos",
# "ypos"}, ...}): the same thing the minimap shows them, so allies always and enemies while they are in sight.
# Checked on two real matches (2026-11-12), where the top-bar reader never got past 7 heroes of 10 (portraits that
# don't look like Valve's default picture: it called a Lina "Pudge" and an Invoker "Sand King" all game) and this
# list had all ten, with their teams, before the horn.
TEAM_SIDE = {2: "radiant", 3: "dire"}  # Dota's own team numbers
OWN_ICONS = frozenset({"minimap_herocircle", "minimap_herocircle_self"})  # drawn only for the player's own team
ENEMY_ICONS = frozenset({"minimap_enemyicon"})  # ...and only for the other one
HERO_ICONS = OWN_ICONS | ENEMY_ICONS | {"minimap_heroimage", "minimap_heroinvis"}  # (not pings, not plain circles)
# Before the game (strategy time, the team showcase, loading) all ten picked heroes are listed as plain circles
# with no team worth trusting. A plain circle at the map's origin is leftover: a hero hovered or banned in the
# draft, or one from the previous match.
SHOWN_ICON = "minimap_plaincircle"
SHOWN_STATES = frozenset({"DOTA_GAMERULES_STATE_STRATEGY_TIME", "DOTA_GAMERULES_STATE_TEAM_SHOWCASE",
                          "DOTA_GAMERULES_STATE_WAIT_FOR_MAP_TO_LOAD", "DOTA_GAMERULES_STATE_PRE_GAME"})
PLAYED_STATES = frozenset({"DOTA_GAMERULES_STATE_PRE_GAME", "DOTA_GAMERULES_STATE_GAME_IN_PROGRESS"})
ALLY_SECONDS = 10  # an ally is on the minimap every second; an illusion of an enemy hero isn't there for long
ENEMY_SECONDS = 3  # an enemy seen for this many game seconds is in the game
SHOWN_UPDATES = 5  # a hero listed before the game in this many updates was picked
ONE_SIDE = 4  # a hero seen on both sides (illusions) belongs where it was seen this many times as often


class Sightings:
    """Who the game data's minimap list has shown, counted per game second, and what that settles (`facts`).
    One per match (it lives in the match memory)."""

    def __init__(self) -> None:
        self.seconds: dict[str, Counter] = {s: Counter() for s in SIDES}  # side -> hero -> game seconds seen there
        self.shown: Counter = Counter()  # hero -> updates it was listed in before the game
        self.ticks = 0  # game seconds with a minimap list, in a match
        self._second: Any = None
        self._at: dict[tuple[str, str], Any] = {}  # (side, hero) -> the last second it was counted in

    def observe(self, minimap: Any, game_state: str, own_team: str, second: int) -> bool:
        """Count one update's minimap list. True when a new game second was counted (worth asking `facts` again)."""
        if not isinstance(minimap, dict) or not minimap:
            return False
        own_team = (own_team or "").lower()
        listed: set[str] = set()
        seen: set[tuple[str, str]] = set()
        for unit in minimap.values():
            if not isinstance(unit, dict):
                continue
            npc, icon = str(unit.get("unitname") or ""), unit.get("image")
            if not npc.startswith(HERO_PREFIX):
                continue
            if icon == SHOWN_ICON:
                if game_state in SHOWN_STATES and (unit.get("xpos") or unit.get("ypos")):
                    listed.add(npc)
                continue
            side = TEAM_SIDE.get(unit.get("team"))
            if icon not in HERO_ICONS or side is None or game_state not in PLAYED_STATES:
                continue
            if own_team in SIDES and ((icon in OWN_ICONS and side != own_team)
                                      or (icon in ENEMY_ICONS and side == own_team)):
                continue  # the icon and the team number disagree: not something to build on
            seen.add((side, npc))
        for npc in listed:
            self.shown[npc] += 1
        if game_state not in PLAYED_STATES:
            return False
        new_second = second != self._second
        if new_second:
            self._second = second
            self.ticks += 1
        for key in seen:
            if self._at.get(key) != second:
                self._at[key] = second
                self.seconds[key[0]][key[1]] += 1
        return new_second

    def _side_of(self, npc: str) -> str | None:
        """The one side a hero was seen on (a few seconds on the other are an illusion of it)."""
        a, b = self.seconds["radiant"][npc], self.seconds["dire"][npc]
        if a and b and max(a, b) < ONE_SIDE * min(a, b):
            return None
        return "radiant" if a >= b else "dire"

    def facts(self, own: str, own_team: str) -> dict[str, list[str]]:
        """{"radiant": [...], "dire": [...]}: the heroes this settles, at most five a side. The player's own hero
        and team come from the game data too (`own`, `own_team`); with no team there is nothing to anchor on."""
        own_team = (own_team or "").lower()
        out: dict[str, list[str]] = {s: [] for s in SIDES}
        if own_team not in SIDES:
            return out
        enemy = other(own_team)
        mine = [h for h, n in self.seconds[own_team].most_common() if n >= ALLY_SECONDS and h != own
                and self._side_of(h) == own_team]
        out[own_team] = ([own] if own.startswith(HERO_PREFIX) else []) + mine
        out[own_team] = out[own_team][:5]
        allies = set(out[own_team])
        if self.ticks >= ALLY_SECONDS:  # (by now every real ally is counted, so an illusion of one can't pass as an enemy)
            out[enemy] = [h for h, n in self.seconds[enemy].most_common() if n >= ENEMY_SECONDS and h not in allies
                          and self._side_of(h) == enemy][:5]
        # The ten picked heroes, listed before the game: with all five allies known, the other five are the enemy,
        # minutes before the last of them walks into sight. Only when the list is exactly the ten and agrees with
        # everything seen since; otherwise the enemies are the ones seen.
        picked = {h for h, n in self.shown.items() if n >= SHOWN_UPDATES}
        if len(allies) == 5 and len(picked) == 10 and allies <= picked and set(out[enemy]) <= picked:
            rest = sorted(picked - allies - set(out[enemy]))
            out[enemy] = (out[enemy] + rest)[:5]
        return out


# What a line says about whose side a hero is on ----------------------------------------------------------------
# A real draft look said "Your team has Dawnbreaker, Tusk, Sniper and you" with Dawnbreaker on the other team. A
# line that puts an enemy at the player's side ("stay near Huskar", "help Lion", "your Lina") or sends them at an
# ally ("kill Sven", "their Ogre Magi", "Ogre Magi is missing": allies never go missing from your minimap) tells
# the player to do the wrong thing.
_I = "(?i:{})"
# Right before the name (after any other names listed with it): it's on the player's side.
ALLY_BEFORE = re.compile(_I.format(
    r"\b(?:stay|stick|farm|walk|go|group|move|play|rotate|hang|lane|come|head|back|fight|push|wait|hold|regroup)"
    r"\s+(?:back\s+)?(?:near|with|beside|next to|behind|close to|alongside|by)\s+(?:your\s+)?"
    r"|\b(?:help|save|protect|follow|join|cover|guard|peel for|group up with|stay on)\s+(?:your\s+)?"
    r"|\byour\s+(?:ally\s+|teammate\s+|core\s+|support\s+|carry\s+|mid\s+|offlaner\s+)?"
    r"|\byour team(?:'s| has| is| of)?:?\s+"
    r"|\ballies?\s*(?:like\s+)?") + r"$")
# Right before the name: it's on the other side.
ENEMY_BEFORE = re.compile(_I.format(
    r"\b(?:kill|gank|chase|focus|hunt|dive|catch|pick off|burst|kite|harass|zone out|trade with|against|"
    r"lane against|their|enemy|enemy's|enemies|the enemy|their team has|they have)\s+(?:the\s+)?") + r"$")
# Right after the name (and any other names listed with it): it's on the other side.
ENEMY_AFTER = re.compile(_I.format(
    r"^\s*(?:is|are)\s+(?:missing|not on the (?:mini)?map|roaming|hunting you|coming for you)\b"
    r"|^\s*(?:can|will|could)\s+(?:kill|gank|catch|burst)\s+you\b"))


def wrong_side(text: str, sides: dict[str, str]) -> list[tuple[str, str]]:
    """The heroes a line puts on the wrong side: [(name, "ally"|"enemy" as the line has it)]. `sides`: every name
    a hero in this game goes by (display names, nicknames) -> "ally" or "enemy", from what is confirmed. Only
    the hero's own clause counts, and only the words right around it."""
    if not text or not sides:
        return []
    names = sorted((n for n in sides if n), key=len, reverse=True)
    any_name = "|".join(re.escape(n) for n in names)
    mention = re.compile(rf"(?<![A-Za-z'])({any_name})(?![A-Za-z])")
    lead = re.compile(rf"(?:(?:{any_name})(?:'s)?\s*(?:,\s*(?:and\s+)?|\s+and\s+|\s*&\s*|\s+or\s+))+$")
    trail = re.compile(rf"^(?:\s*(?:,\s*(?:and\s+)?|\s+and\s+|\s*&\s*|\s+or\s+)(?:{any_name}))+")
    out: list[tuple[str, str]] = []
    for m in mention.finditer(text):
        name, real = m.group(1), sides[m.group(1)]
        before = re.split(r"[.;:!?(]|\bbut\b|\bwhile\b", text[:m.start()])[-1]
        before = lead.sub("", before)  # "stay near Sven and Ogre Magi": Ogre Magi has "stay near" too
        after = trail.sub("", text[m.end():])
        if after.startswith("'s"):
            continue  # "Huskar's Inner Fire": anyone's spell
        said = ("ally" if ALLY_BEFORE.search(before) else
                "enemy" if ENEMY_BEFORE.search(before) or ENEMY_AFTER.search(after) else "")
        if said and said != real and (name, said) not in out:
            out.append((name, said))
    return out
