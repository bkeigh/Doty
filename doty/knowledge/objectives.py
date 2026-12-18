"""Objective clocks shared by the HUD, the Coach page, spoken answers and the model.

An entry is a time on the game clock, never a prediction that an objective is safe or still there.
The display can keep a spawn for a couple of seconds without telling the model it is in the future.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .. import nearby
from . import mapgeo, mapinfo, mode, timings

if TYPE_CHECKING:
    from ..config import RulesConfig
    from ..state import Snapshot


@dataclass(frozen=True, slots=True)
class Objective:
    key: str
    label: str
    at: int


RUNES = frozenset({"water", "power", "bounty"})
NOW_S = 2
NEAR_POOL = 3000  # world units, a short walk in a side lane


def observe(snap: Snapshot, mem: dict, events: list[dict], prev: Snapshot | None = None) -> None:
    """Remember public kills in game order, and time our own Aegis from pickup, even after reconnecting."""
    for ev in events:
        kind = ev.get("event_type")
        if kind not in ("roshan_killed", "aegis_picked_up") or ev.get("game_time") is None:
            continue
        try:
            at = snap.event_clock(ev)
        except (TypeError, ValueError, OverflowError):
            continue
        if not 0 <= at <= snap.clock:
            continue
        if kind == "roshan_killed":
            seen = mem.setdefault("roshan_kill_clocks", [])
            if at not in seen:
                seen.append(at)
                seen.sort()
            mem["roshan_killed_clock"] = seen[-1]
        else:
            mem["last_aegis_pickup"] = max(at, mem.get("last_aegis_pickup", -1))
    if not snap.has_hero or not snap.has_items_section:
        return
    # Inventory confirms the carrier. A pickup event by itself could be anyone's.
    if not any(i.name == "item_aegis" for i in snap.inventory):
        mem.pop("aegis_clock", None)
        return
    pickup = mem.get("last_aegis_pickup")
    if (pickup is not None and pickup >= mem.get("roshan_killed_clock", 0)
            and 0 <= snap.clock - pickup < timings.aegis_s(mode.of(mem).turbo)):
        mem["aegis_clock"] = pickup
    elif ("aegis_clock" not in mem and prev is not None and prev.has_hero and prev.has_items_section
          and 0 <= snap.clock - prev.clock <= 2 and not any(i.name == "item_aegis" for i in prev.inventory)):
        # Starting mid-game already holding one with no public pickup time gives no expiry.
        mem["aegis_clock"] = snap.clock


def upcoming(clock: int, turbo: bool, *, grace: int = 0, repeat_runes: bool = False) -> list[Objective]:
    """One occurrence per objective. The strip also wants the rune after this one on a quiet map."""
    out = []
    for sp in timings.spawns(turbo):
        at = sp.next_after(clock - grace)
        if at is not None:
            out.append(Objective(sp.key, sp.label, at))
            if repeat_runes and sp.key in RUNES and (again := sp.next_after(at)) is not None:
                out.append(Objective(sp.key, sp.label, again))
    return out


def timeline(snap: Snapshot, mem: dict, rules: RulesConfig, *, strip: bool = False) -> list[Objective]:
    """The full list for Next up, or relevant candidates for the two HUD rows."""
    clock, game = snap.clock, mode.of(mem)
    role = mem.get("role")
    support = role is not None and role.support
    out = []
    if "spawn_timer" not in rules.muted_rules:
        for event in upcoming(clock, game.turbo, grace=NOW_S + 1 if strip else 0, repeat_runes=strip):
            if event.key == "bounty" and not rules.announce_bounty_runes:
                continue
            if event.key == "stack" and not (rules.announce_stacks or (strip and support and clock < game.at(1200))):
                continue
            if event.key == "lotus" and strip and not support:
                pos = snap.position
                if pos is None or all(math.dist(pos, mapgeo.PLACES[p]) > NEAR_POOL
                                      for p in ("lotus_pool_top", "lotus_pool_bottom")):
                    continue
            out.append(event)
    if clock >= 0 and not strip and "day_night" not in rules.muted_rules:
        half = timings.DAY_NIGHT_CYCLE_S // 2
        out.append(Objective("light", "Night falls" if timings.is_day(clock) else "Day breaks",
                             (clock // half + 1) * half))
    if "roshan" not in rules.muted_rules:
        killed = mem.get("roshan_killed_clock")
        if killed is not None:
            lo, hi = timings.roshan_window(killed, game.turbo, timings.roshan_kills(mem))
            if clock < lo:
                out.append(Objective("rosh_open", "Roshan window opens", lo))
            elif clock < hi:
                out.append(Objective("rosh_end", "Roshan window closes", hi))
        got = mem.get("aegis_clock")
        if got is not None and (expiry := got + timings.aegis_s(game.turbo)) > clock:
            out.append(Objective("aegis", "Aegis expires", expiry))
    # At 7:30 in Turbo, the Tormentor, a Lotus and the tier 2 unlock all coincide.
    # Keep the primary play first even when a translated label takes the entire row.
    priority = {"aegis": 0, "tormentor": 1, "rosh_open": 2, "power": 3, "water": 3,
                "wisdom": 4, "bounty": 5, "rosh_end": 6, "lotus": 7}
    # If the shrine cue wins over a simultaneous rune, it must still make sense when the second
    # label is elided. Never put "Hold for 3s" under a lone power-rune heading.
    if strip and any(e.key == "wisdom" and _shrine_setup(snap, e.at - clock) for e in out):
        priority["wisdom"] = 2
    return sorted(out, key=lambda e: (e.at, priority.get(e.key, 8)))


def select(events: list[Objective], clock: int, fighting: bool) -> list[list[Objective]]:
    """Group simultaneous spawns. Keep a rune in sight unless two deadlines need attention first."""
    groups: dict[int, list[Objective]] = {}
    for event in events:
        if fighting and event.key != "aegis":
            continue
        if -NOW_S <= event.at - clock <= 300:
            groups.setdefault(event.at, []).append(event)
    rune_at = min((at for at, group in groups.items() if any(e.key in RUNES for e in group)), default=None)

    def rank(group: list[Objective]) -> tuple[int, int]:
        left = group[0].at - clock
        if left <= 60 and any(e.key == "aegis" for e in group):
            return 0, left
        if left <= 30:
            return 1, left
        if group[0].at == rune_at:
            return 2, left
        return 3, left

    chosen = sorted(groups.values(), key=rank)[:2]
    return sorted(chosen, key=lambda group: group[0].at)


def can_set_up(snap: Snapshot) -> bool:
    """A location is useful even when the hero can't safely act on it."""
    return (snap.alive and not snap.paused and snap.max_hp > 0 and snap.hp_pct >= 0.6
            and snap.position is not None and not nearby.outnumbered(snap)
            and not any(snap.hero(flag, False) for flag in ("stunned", "hexed", "rooted", "channeling")))


def _shrine_setup(snap: Snapshot, left: int) -> bool:
    # At 14:00 a power rune and both shrines coincide. Show the shrine mechanic only in that area.
    if not -NOW_S <= left <= 30 or not can_set_up(snap):
        return False
    radius = min(3000, 300 + max(0, left) * 250)
    for side in ("radiant", "dire"):
        shrine = mapgeo.PLACES[f"wisdom_rune_{side}"]
        if math.dist(snap.position, shrine) <= radius:
            near = nearby.read(snap)
            return not near or not any(math.dist(e.pos, shrine) <= 300 for e in near.enemies)
    return False


def can_check_pit(snap: Snapshot) -> bool:
    """A nearby objective can be checked without suggesting a cross-map rotation."""
    pit = "roshan_top" if snap.clock < timings.ROSHAN_ROAMS_FROM or timings.is_day(snap.clock) else "roshan_bottom"
    return can_set_up(snap) and math.dist(snap.position, mapgeo.PLACES[pit]) <= nearby.CLOSE


def cue(group: list[Objective], snap: Snapshot, role) -> str:
    """One extra glance buys a location or a setup cue. Never guess the random side or order a blind rotation."""
    keys = {e.key for e in group}
    at = group[0].at
    left = at - snap.clock
    if "aegis" in keys:
        return "Back out before it fades" if snap.alive and 0 < left <= 30 else ""
    if "tormentor" in keys:
        return "Bottom right" if timings.is_day(at) else "Top left"
    if "rosh_open" in keys:
        return "Top pit" if at < timings.ROSHAN_ROAMS_FROM or timings.is_day(at) else "Bottom pit"
    if "wisdom" in keys and _shrine_setup(snap, left):
        return "Hold for 3s"
    if keys & {"water", "power"}:
        if (role and 10 <= left <= 25 and can_set_up(snap)
                and math.dist(snap.position, mapgeo.PLACES["mid_lane"]) <= 3200
                and mapinfo.band(snap.position) == "mid"
                and (mapinfo.depth(snap.position, snap.team) or 0) <= mapinfo.RIVER):
            if role.support:
                return "Cover one side for mid"
            if role.lane == "mid":
                return "Push mid first"
        return "Both river spots" if "water" in keys else "One river spot"
    if "bounty" in keys:
        return "River and jungle" if at == 0 else "Jungle"
    if "rosh_end" in keys and left <= 30 and can_check_pit(snap):
        return "Check the pit"
    return ""
