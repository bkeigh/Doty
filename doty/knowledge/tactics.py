"""Visible setup jobs, fight exits and their evidence in the post-game review.

Coordinates are world units. Distances below are conservative coaching thresholds,
not cast ranges. Only the player's minimap, inventory, public events and top bar count.
A missing marker or a timer reaching zero never confirms a capture.
"""

from __future__ import annotations

import json
import math
import re
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .. import i18n, nearby
from . import mapgeo, mapinfo, mode, timings

if TYPE_CHECKING:
    from ..state import Snapshot
    from .roles import Role


TEAM = {"radiant": 2, "dire": 3}
FRESH_S = 3.0
SETUP_S = 25
CONVERSION_S = 60
RIVER = ("power_rune_top", "power_rune_bottom")
PLACES = mapgeo.PLACES
REVIEW_NOTE = ("Objective opportunities are observational. Position does not prove capture. "
               "An unconfirmed team objective is unknown, never a failed play.")
_ENEMY_TOWER = re.compile(r"npc_dota_(goodguys|badguys)_tower([12])_(top|mid|bot)$")
_SIDES = {"radiant": "goodguys", "dire": "badguys"}


@dataclass(frozen=True, slots=True)
class View:
    creeps: tuple[tuple[int, int], ...]
    towers: tuple[tuple[str, tuple[int, int]], ...]
    roshan: tuple[int, int] | None


def _view(snap: Snapshot) -> View:
    """Real player feeds list lane creeps and enemy towers on the minimap.
    A destroyed tower can keep its marker for ~15 seconds, with visionrange zero.
    Frozen creeps have the same issue. Never infer a tower from coordinates alone.
    """
    if "_tactics_view" in snap.__dict__:
        return snap.__dict__["_tactics_view"]
    team = snap.team.lower()
    mine = TEAM.get(team)
    enemy = mapinfo.other(team)
    prefix = _SIDES.get(team, "")
    creeps, towers, rosh = [], [], None
    for u in snap._section("minimap").values():
        if not isinstance(u, dict) or type(u.get("visionrange")) not in (int, float) or u["visionrange"] <= 0:
            continue
        pos = (u.get("xpos"), u.get("ypos"))
        if not all(type(n) in (int, float) and mapgeo.WORLD_MIN <= n <= mapgeo.WORLD_MAX for n in pos):
            continue
        name = str(u.get("unitname") or "")
        if u.get("team") == mine and name.startswith((f"npc_dota_creep_{prefix}_", f"npc_dota_{prefix}_siege")):
            creeps.append(pos)
        elif u.get("team") == TEAM[enemy] and (match := _ENEMY_TOWER.fullmatch(name)) and match[1] == _SIDES[enemy]:
            towers.append((f"{enemy}_{match[3]}_t{match[2]}", pos))
        elif name == "npc_dota_roshan" and u.get("team") == 4:
            rosh = pos
    view = View(tuple(creeps), tuple(towers), rosh)
    snap.__dict__["_tactics_view"] = view
    return view


def _tp(snap: Snapshot) -> bool:
    tp = snap.teleport
    return bool(tp and tp.name == "item_tpscroll" and tp.cooldown <= 0 and tp.can_cast
                and not snap.hero("muted") and not snap.hero("rooted"))


def _ward(snap: Snapshot) -> bool:
    return not snap.hero("muted") and any(
        i.name in ("item_ward_observer", "item_ward_dispenser") and i.can_cast and i.charges > 0
        and i.cooldown <= 0 for i in snap.inventory)


def _can_act(snap: Snapshot) -> bool:
    return (snap.has_hero and snap.alive and not snap.paused and not snap.custom_game
            and snap.team.lower() in TEAM and snap.position is not None and snap.max_hp > 0
            and not any(snap.hero(flag) for flag in ("stunned", "hexed", "rooted", "channeling", "taunted")))


def _walk_seconds(snap: Snapshot, target: tuple) -> int:
    # GSI does not always report movement speed. Budget two seconds to turn or
    # detour, discount straight-line speed, never assume a TP or a mobility spell.
    speed = snap.hero("move_speed")
    speed = min(400, speed) if type(speed) in (int, float) and speed > 0 else 280
    distance = math.dist(snap.position, target)
    return 0 if distance <= 450 else 2 + math.ceil((distance - 350) / (speed * 0.8))


def pit(clock: int) -> str:
    return "roshan_top" if clock < timings.ROSHAN_ROAMS_FROM or timings.is_day(clock) else "roshan_bottom"


@dataclass(frozen=True, slots=True)
class Setup:
    kind: str
    at: int
    cue: str
    target: str = ""  # a reachable staging point, never a claim about the side a power rune will spawn
    why: str = field(default="", compare=False)  # an updated walk estimate does not invalidate the same job


def setup(snap: Snapshot, role: Role | None, kind: str, at: int) -> Setup | None:
    """One job, from visible evidence. Pass on a rotation if we cannot check the approach."""
    left = at - snap.clock
    if not 0 < left <= SETUP_S or not _can_act(snap) or snap.hp_pct < .60 or not snap.in_game:
        return None
    near = nearby.read(snap)
    if not near or near.enemies_within(nearby.WITH_YOU):
        return None
    team, pos = snap.team.lower(), snap.position
    lane = mapinfo.band(pos)
    with_me = near.allies_within()
    support = bool(role and role.support)
    river = kind in ("water", "power")
    if river:
        if not role or not role.sure or (mapinfo.depth(pos, team) or 0) > mapinfo.RIVER:
            return None
        if not support and role.lane != "mid":
            # An early side core can keep a nearby lane, without leaving to check a river rune.
            if (lane in ("top", "bottom") and 10 <= left <= 20 and snap.clock < 600
                    and sum(math.dist(c, pos) < 1100 for c in _view(snap).creeps) >= 2):
                return Setup(kind, at, "Stay with your wave", why="You're already with your side lane creeps.")
            return None
        if lane != "mid" and min(math.dist(pos, PLACES[p]) for p in RIVER) > 1150:
            return None
        places = RIVER
    elif kind == "wisdom":
        places = (f"wisdom_rune_{team}",)
    elif kind == "bounty" and at > 0:
        places = (f"bounty_rune_{team}",)
    elif kind == "lotus":
        places = ("lotus_pool_top", "lotus_pool_bottom")
    elif kind in ("rosh_open", "rosh_end"):
        places = (pit(at),)
    else:
        return None
    # Require a live ally already near the approach for a rotation. Even an
    # uncontested-looking river in fog is not a reason to send a hero alone.
    for name in sorted(places, key=lambda p: math.dist(pos, PLACES[p])):
        target = PLACES[name]
        dist = math.dist(pos, target)
        walk = _walk_seconds(snap, target)
        if dist > 3000 or walk > left or any(math.dist(e.pos, target) <= 1500 for e in near.enemies):
            continue
        help_at = any(math.dist(a.pos, target) <= 1500 for a in near.allies)
        if not help_at and (dist > 550 or kind.startswith("rosh")):
            continue
        if dist > 1500 and not with_me and not _tp(snap):
            continue
        if dist > 1100 and not _tp(snap) and not support and len(with_me) < 2:
            continue
        if kind == "wisdom":
            cue = "Hold for 3s"
        elif river:
            if support:
                cue = "Cover one side for mid"
            elif (lane == "mid" and left >= walk + 5 and dist > 850
                  and sum(mapinfo.band(c) == "mid" and math.dist(c, pos) <= 1300 for c in _view(snap).creeps) >= 2):
                cue = "Push mid first"
            elif help_at:
                cue = "Check with an ally"
            else:
                continue
        elif kind.startswith("rosh"):
            cue = "Ward the approach" if support and _ward(snap) else "Cover the pit entrance"
        elif help_at:
            cue = "Check with an ally"
        else:
            continue
        why = f"An ally is near the approach. Allow about {walk}s to get in position." if help_at else (
            "You're already near your own shrine. Stay close only while uncontested.")
        return Setup(kind, at, cue, name, why)
    if kind.startswith("rosh") and math.dist(pos, PLACES[places[0]]) <= nearby.CLOSE and not with_me:
        return Setup(kind, at, "Wait for backup", why="Nobody is close enough to cover your approach.")
    return None


@dataclass(frozen=True, slots=True)
class Play:
    kind: str
    line: str
    why: str
    target: str = ""


def exit_play(snap: Snapshot, enemies: int, allies: int, mem: dict) -> Play | None:
    """Rank one local play after a fight. Only pressure an observed outer tower,
    with an allied wave already there. Roshan takes three nearby heroes including
    you, a live sighting and a stable pit. A reset needs positive evidence
    of danger. A missing minimap, a safe lane or no reachable job stays quiet.
    """
    if not _can_act(snap) or not nearby.push_advantage(snap, enemies, allies):
        return None
    near = nearby.read(snap)
    if not near or snap.in_own_base:
        return None
    pos = snap.position
    friends = near.allies_within()
    if near.enemies_within():
        exposed = (mapinfo.depth(pos, snap.team) or 0) > mapinfo.RIVER
        if snap.hp_pct < .60 or (exposed and not friends and near.enemies_within(1800)):
            return Play("reset", "Reset with your team.", "An enemy is close. The overall lead won't protect you here.")
        return None
    tp = _tp(snap)
    if snap.hp_pct < .60 or not friends or (not tp and len(friends) < 2):
        return None
    view = _view(snap)
    awaiting_wave = ""
    options: list[tuple[int, Play]] = []
    if not snap.hero("disarmed"):
        for key, tower in view.towers:
            d = math.dist(pos, tower)
            if key.endswith("_t2") and any(k == key[:-1] + "1" for k, _ in view.towers):
                continue  # their outer tower in this lane is still standing
            if d > 2200 or any(math.dist(e.pos, tower) <= nearby.CLOSE for e in near.enemies):
                continue
            if not any(math.dist(a.pos, tower) <= 2100 for a in friends):
                continue
            if sum(math.dist(c, tower) <= 950 for c in view.creeps) < 2:
                if view.creeps:
                    awaiting_wave = key
                continue
            lane = key.split("_")[1].replace("bot", "bottom")
            options.append((100 - int(d / 100), Play("tower", "Push with your creeps.",
                f"Your wave is at their {lane} tower and an ally is close. Back out if they buy back.", key)))
    killed = mem.get("roshan_killed_clock")
    possible = (killed is None or snap.clock >= timings.roshan_window(
        killed, mode.of(mem).turbo, timings.roshan_kills(mem))[0])
    name = pit(snap.clock)
    place = PLACES[name]
    if (possible and view.roshan and math.dist(view.roshan, place) <= 900 and pit(snap.clock + 20) == name
            and math.dist(pos, place) <= 1800 and snap.hp_pct >= .70
            and sum(math.dist(a.pos, place) <= 1800 for a in friends) >= 2
            and not any(math.dist(e.pos, place) <= nearby.CLOSE for e in near.enemies)):
        options.append((95, Play("roshan", "Check Roshan together.",
                                 "Roshan is visible and two allies are close to the pit. Watch for buybacks.", name)))
    if options:
        return max(options, key=lambda pair: (pair[0], pair[1].target))[1]
    if _ward(snap) and (awaiting_wave or (possible and math.dist(pos, place) <= 1800)):
        return Play("vision", "Ward behind your team.", "No clear objective yet. Cover your team's exit.")
    if awaiting_wave:
        return Play("wave", "Regroup. Wait for creeps.",
                    "Wait for an allied wave to reach a tower before committing.", awaiting_wave)
    return None


def fresh_counts(snap: Snapshot, mem: dict) -> tuple[int, int] | None:
    screen = mem.get("screen") or {}
    team = snap.team.lower()
    if (team not in TEAM or screen.get("match") != snap.match_id
            or time.monotonic() - screen.get("t", -1e9) > FRESH_S):
        return None
    dead = screen.get("dead") or {}
    return len(dead.get(mapinfo.other(team), ())), len(dead.get(team, ()))


def portraits(mem: dict) -> frozenset:
    """A buyback and a new death can preserve the headcount on the top bar."""
    screen = mem.get("screen") or {}
    dead = screen.get("dead") or {}
    since = screen.get("since") or {}
    return frozenset((side, h, since.get(h)) for side in TEAM for h in dead.get(side, ()))


def allow_setup(snap: Snapshot, mem: dict) -> bool:
    """Do not give a conflicting job on the timer while another play is urgent."""
    if mem.get("mode_pending") or 0 <= snap.clock - mem.get("last_exit_at", -100) <= 8:
        return False
    counts = fresh_counts(snap, mem)
    return not counts or abs(counts[0] - counts[1]) < 2


_TOWER_ORDER = re.compile(
    r"(?:^|[.!?]\s+)(?:push|take|hit|siege|pressure) (?:the |their )?"
    r"(?:(?:(?:top|mid|bot|bottom) )?(?:tower|t[123])|(?:top|mid|bot|bottom) with (?:the |your )?wave)\b", re.I)
_ROSH_ORDER = re.compile(r"(?:^|[.!?]\s+)(?:go |take |start |kill |hit |rush )(?:to )?(?:the )?rosh(?:an)?\b", re.I)


def conflict(text: str, snap: Snapshot, store) -> str:
    """Reject contradictory direct orders during or immediately after the window."""
    kind = "tower" if _TOWER_ORDER.search(text) else "roshan" if _ROSH_ORDER.search(text) else ""
    if not kind or not snap.alive or not snap.in_game:
        return ""
    mem = store.memory
    counts = fresh_counts(snap, mem)
    recent = 0 <= snap.clock - mem.get("last_exit_at", -100) <= 12
    if not recent and (not counts or abs(counts[0] - counts[1]) < 2):
        return ""
    play = exit_play(snap, *counts, mem) if counts and not store.fight_active else None
    if play and play.kind == kind and not (kind == "tower" and any(
            re.search(rf"\b{lane}\b", text, re.I) and f"_{lane[:3]}_" not in play.target
            for lane in ("mid", "top", "bottom", "bot"))):
        return ""
    return "objective order no longer matches the visible wave, allies or fight advantage"


def record_play(mem: dict, snap: Snapshot, play: Play) -> None:
    # Each row represents a window when the old lead rule would have called a
    # push. Record a choice, never assume the voice got through or caused a kill.
    mem["last_exit_at"] = snap.clock
    rows = mem.setdefault("tactics", {}).setdefault("fights", [])
    rows.append({"at": snap.clock, "play": play.kind, "target": play.target, "converted": None})


def _team_event(ev: dict, team: str) -> str:
    """Team attribution only. Never read chat, parse a player's name or infer a
    rune pickup, a tower kill or an Aegis from an icon disappearing.
    """
    typ = ev.get("event_type")
    if typ == "roshan_killed" and ev.get("killed_by_team") == team:
        return "roshan"
    if typ == "bounty_rune_pickup" and ev.get("team") == team:
        return "bounty"
    if typ == "generic_event":
        data = ev.get("data")
        if not isinstance(data, str) or len(data) > 2048 or "CHAT_MESSAGE_TOWER_KILL" not in data:
            return ""
        try:
            event = json.loads(data)
        except (ValueError, RecursionError):
            return ""
        if (isinstance(event, dict) and event.get("type") == "CHAT_MESSAGE_TOWER_KILL"
                and event.get("value") == TEAM[team]):
            return "tower"
    return ""


def results(snap: Snapshot, book: dict) -> None:
    """Apply public events to the most recent compatible opportunity. No
    event means unknown. With overlapping windows one kill earns one credit.
    """
    team = snap.team.lower()
    if not book or team not in TEAM or not snap.game_time:
        return
    for ev in snap.events:
        if not isinstance(ev, dict) or "game_time" not in ev or not (kind := _team_event(ev, team)):
            continue
        try:
            at = snap.event_clock(ev)
        except (TypeError, ValueError, OverflowError):
            continue
        if not 0 <= at <= snap.clock:
            continue
        if kind in ("tower", "roshan"):
            for row in reversed(book.get("fights", [])):
                if 0 < at - row["at"] <= CONVERSION_S:
                    if row.get("converted") is None:
                        row.update(converted=kind, converted_at=at)
                    break
        if kind == "bounty":
            # Bounty runes stack. A team pickup around spawn does not prove
            # it was this rune, or that this player got it.
            for row in reversed(book.get("setups", [])):
                if row["kind"] == "bounty" and 0 <= at - row["at"] <= 12:
                    row["team_pickup_at"] = at
                    break


def remember_setup(mem: dict, snap: Snapshot, job: Setup | None) -> None:
    """Opportunity first, approach evidence separately in the last five
    seconds. Gaps before spawn leave the result unknown. A power rune can be
    covered from either side. Nobody knows its side beforehand.
    """
    if not job or not job.target or job.at - snap.clock < 5:
        return
    rows = mem.setdefault("tactics", {}).setdefault("setups", [])
    if any(r["at"] == job.at for r in rows[-4:]):
        return
    rows.append({"at": job.at, "kind": job.kind, "start": snap.clock, "target": job.target,
                 "cue": job.cue, "ready": None})


def track_position(snap: Snapshot, book: dict) -> None:
    if snap.paused or not snap.alive or snap.position is None or not snap.in_game:
        return
    for row in book.get("setups", [])[-4:]:
        left = row["at"] - snap.clock
        if not 0 < left <= 5 or row["ready"] is True or not nearby.read(snap):
            continue
        targets = RIVER if row["kind"] in ("power", "water") else (row["target"],)
        radius = 1400 if row["kind"].startswith("rosh") else 750
        if any(name in PLACES and math.dist(PLACES[name], snap.position) <= radius for name in targets):
            row["ready"] = True
        elif left == 1 and row["start"] < snap.clock - 4:
            row["ready"] = False


def summary(book: dict) -> dict:
    """Compact per-match counters. Keep missed observations out of denominators."""
    if not isinstance(book, dict) or not book:
        return {}
    setups = [r for r in book.get("setups", []) if isinstance(r, dict)]
    fights = [r for r in book.get("fights", []) if isinstance(r, dict)]
    return {"ready": sum(r.get("ready") is True for r in setups),
            "seen": sum(type(r.get("ready")) is bool for r in setups),
            "pickups": sum("team_pickup_at" in r for r in setups),
            "windows": len(fights),
            "confirmed": sum(r.get("converted") in ("tower", "roshan") for r in fights),
            "choices": {k: sum(r.get("play") == k for r in fights)
                        for k in ("tower", "roshan", "vision", "wave", "reset")}}


def review_lines(book: dict) -> list[str]:
    stats = summary(book)
    lines = []
    if stats.get("seen"):
        lines.append(i18n.tr("In position before spawn · {ready}/{seen}", ready=stats["ready"], seen=stats["seen"]))
    if stats.get("pickups"):
        lines.append(i18n.tr("Team pickups confirmed · {n}", n=stats["pickups"]))
    if stats.get("windows"):
        lines.append(i18n.tr("Tower or Roshan within 60s · {seen} confirmed · {unknown} unknown",
                             seen=stats["confirmed"], unknown=stats["windows"] - stats["confirmed"]))
        if stats["choices"]["wave"]:
            lines.append(i18n.tr("Next time, check the wave before you push."))
    return lines


_STAGE = re.compile(r"(?:how (?:do|should) (?:i|we) (?:set up|prepare) for|how to set up for) "
                    r"(?:the )?(?:next )?(?P<power>power )?runes?")
_CONVERT = re.compile(r"did we convert (?:the |our )?(?:last |that )?fight")


def _question(text: str):
    clean = " ".join(text.lower().split()).strip(" ?!.")
    return _CONVERT.fullmatch(clean) or _STAGE.fullmatch(clean)


def is_question(text: str) -> bool:
    return bool(_question(text))


def answer(text: str, store) -> str:
    """One short, local answer. Never predict a side or prescribe an arrival
    after the window has closed. Longer strategic questions go to the model.
    """
    q = _question(text)
    snap, mem = store.current, store.memory
    if not q or not snap or not snap.in_game or not snap.has_hero or snap.custom_game:
        return ""
    if q.re == _CONVERT:
        rows = (mem.get("tactics") or {}).get("fights", [])
        if not rows or not 0 <= snap.clock - rows[-1]["at"] <= 120:
            return "No recent fight window recorded. Look for a tower or Roshan within a minute of winning."
        row = rows[-1]
        if row.get("converted") in ("tower", "roshan"):
            label = "a tower" if row["converted"] == "tower" else "Roshan"
            return f"Your team took {label} {row['converted_at'] - row['at']} seconds after the last recorded opening."
        return "No tower or Roshan confirmed yet. A missing event leaves the result unknown."

    if time.perf_counter() - snap.received_t > 3 or snap.paused:
        return "Check the game clock. Wait for a fresh read before rotating."
    from ..rules.base import mmss
    from . import objectives

    keys = {"power"} if q["power"] else objectives.RUNES
    event = min((e for e in objectives.upcoming(snap.clock, mode.of(mem).turbo) if e.key in keys),
                key=lambda e: (e.at, e.key == "bounty"))
    lead = f"{event.label} at {mmss(event.at)}. "
    if store.fight_active or not allow_setup(snap, mem) or not snap.alive:
        return lead + "Recheck after the fight. Don't force a rotation."
    if event.at - snap.clock < 8:
        return lead + "Only contest if you're already there with backup."
    work = setup(snap, mem.get("role"), event.key, event.at)
    if work:
        return lead + work.cue + ". " + work.why
    if event.at - snap.clock > SETUP_S:
        return lead + "Check your wave and nearby help 20 seconds beforehand."
    return lead + "No clear approach. Avoid walking into fog alone."
