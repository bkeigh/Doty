"""A preselected, local quiet → guided → quiet practice block.

Keep every eligible assignment, even if a fight or mute prevents both reminders.
Selecting only the easy games where the coach could speak would bias the comparison.
Only the targeted practice cue changes. Other calls, including safety alerts, stay on.
"""

from __future__ import annotations

import math
import re
import secrets
from dataclasses import dataclass

from ..i18n import tr
from . import focus, games, mode, progress, roles

SIZES = (3, 5, 10)
STAGES = ("baseline", "guided", "retention")
SLOTS = (285, 435)
WINDOW = 32
FIELDS = ("id", "mode", "role", "patch", "key", "target", "size", "cue")


def valid(p) -> bool:
    return (isinstance(p, dict) and isinstance(p.get("id"), str) and bool(re.fullmatch("[a-f0-9]{16}", p["id"]))
            and p.get("mode") in ("normal", "turbo") and p.get("role") in ("core", "support")
            and isinstance(p.get("patch"), str) and bool(re.fullmatch(r"\d+\.\d+[a-z]?", p["patch"]))
            and type(p.get("size")) is int and p["size"] in SIZES and type(p.get("target")) is int
            and ((p.get("key") == "deaths10" and p.get("cue") in ("map", "trade") and 0 <= p["target"] <= 10)
                 or (p.get("key") == "lh10" and p.get("cue") == "farm" and p["role"] == "core"
                     and 1 <= p["target"] <= 200)))


def plan(queue: str, role: str, patch: str, key: str, target: int, size: int, cue: str = "") -> dict:
    p = {"id": secrets.token_hex(8), "mode": queue, "role": role, "patch": patch, "key": key,
         "target": target, "size": size, "cue": cue or ("farm" if key == "lh10" else "map")}
    if not valid(p):
        raise ValueError("Invalid training plan")
    return p


def instruction(run: dict) -> str:
    if run["cue"] == "farm":
        return tr("Time the final hit on each creep.")
    if run["cue"] == "trade":
        return tr("At half health, pick an exit before trading again.")
    return tr("Check the minimap before stepping past the wave.")


def _matches(p, data) -> bool:
    return valid(data) and all(p[k] == data[k] for k in FIELDS)


def interval(hits: int, n: int) -> tuple[int, int] | None:
    """Wilson 95% interval as percentages. A 3/3 block is still very uncertain."""
    if not n:
        return None
    z, rate = 1.96, hits / n
    center = rate + z*z / (2*n)
    half = z * math.sqrt(rate * (1-rate) / n + z*z / (4*n*n))
    return tuple(round(100 * min(1, max(0, v / (1 + z*z/n)))) for v in (center-half, center+half))


@dataclass
class Result:
    n: int = 0
    goals: int = 0
    wins: int = 0
    total: int = 0
    offers: int = 0
    cues: int = 0
    voices: int = 0
    interruptions: int = 0


def results(book: dict) -> list[Result]:
    """One reading per completed game and assigned slot. Missing counters never become zero."""
    out = [Result() for _ in STAGES]
    p = book.get("training")
    if not valid(p):
        return out
    seen, slot = set(), 0
    rows = [r for r in book.get("games", ()) if progress._eligible(r)]
    for r in sorted(rows, key=lambda g: g["when"]):
        a, identity = r.get("training"), r.get("key")
        if (not _matches(p, a) or r["role"] != p["role"] or r["mode"] != p["mode"]
                or not isinstance(identity, str) or not identity or identity in seen
                or not a.get("assigned") or type(a.get("slot")) is not int or a["slot"] != slot):
            continue
        value = r.get(p["key"])
        if type(value) is not int or not 0 <= value <= 10000:
            continue
        result = out[slot // p["size"]]
        result.n += 1
        result.goals += int(focus.TOPICS[p["key"]].hit(value, p["target"]))
        result.wins += int(r["won"])
        result.total += value
        for field in ("offers", "cues", "voices", "interruptions"):
            count = a.get(field)
            if type(count) is int and 0 <= count <= 10000:
                setattr(result, field, getattr(result, field) + count)
        slot += 1
        seen.add(identity)
        if slot == len(STAGES) * p["size"]:
            break
    return out


def next_game(book: dict, patch: str, resume: dict | None = None) -> dict:
    p = book.get("training")
    if not valid(p) or p["patch"] != patch:
        return {}
    slot = sum(row.n for row in results(book))
    if slot >= len(STAGES) * p["size"]:
        return {}
    if resume:
        if (not _matches(p, resume) or resume.get("slot") != slot or type(resume.get("assigned")) is not bool
                or any(type(resume.get(k)) is not int for k in ("cues", "offers", "voices", "interruptions"))):
            return {}
        return {**resume, "revision": games.practice_revision}
    return {**p, "slot": slot, "revision": games.practice_revision, "assigned": False,
            "offers": 0, "cues": 0, "voices": 0, "interruptions": 0}


def current(run) -> bool:
    return bool(run and run.get("revision") == games.practice_revision and not run.get("invalid"))


def phase(run: dict) -> int:
    return run["slot"] // run["size"]


def restore(run: dict, memory: dict) -> None:
    """Only called for a verified same-match resume, never a new game or a role guess."""
    if not run.get("assigned"):
        return
    position, lane = run.get("position"), run.get("lane")
    if (type(position) is int and position in range(1, 6) and lane in ("safe", "mid", "off", "roam")
            and (position <= 3) == (run["role"] == "core") and not focus.settled(memory.get("role"))):
        memory["role"] = roles.Role(position, lane, position <= 3, True)
        memory["role_track"] = {"done": True}
    if run.get("mode_source") == "match":
        memory.setdefault("mode_seen", run["mode"])
    elif run.get("mode_source") == "history":
        memory["resumed_mode"] = run["mode"]


def observe(run: dict, memory: dict, clock: int) -> None:
    """Wait for role evidence and a mode decision. An early hero-tag guess is insufficient."""
    if not current(run) or clock < 270:
        return
    role, queue = memory.get("role"), mode.of(memory)
    ok = (getattr(role, "sure", False) and focus.role_group(role) == run["role"]
          and queue.key == run["mode"] and queue.source in ("match", "setting", "history")
          and not memory.get("mode_pending"))
    if not run["assigned"] and clock < SLOTS[0] + WINDOW:
        run["assigned"] = bool(ok)
    elif not run["assigned"] or (not ok and not memory.get("mode_pending")):
        run["invalid"] = True
    if ok and run["assigned"] and not run.get("invalid"):
        run.update(position=role.position, lane=role.lane, mode_source=queue.source)
        # Both quiet phases withhold the same targeted cue. Keep its target for review
        # and direct questions, but do not leak it into unsolicited AI reminders.
        if (memory.get("focus_plan") or {}).get("training") != run["id"]:
            memory.update(focus=run["key"], focus_said=True, focus_plan={
                "training": run["id"], "cue": run["cue"], "mode": run["mode"], "key": run["key"],
                "target": run["target"], "source": "training", "why": "training",
                "level": run.get("level", "some")})


def save_state(run: dict, ended: bool) -> dict:
    if not current(run) or (ended and not run.get("assigned")):
        return {}
    return {k: v for k, v in run.items() if k != "revision"}


def can_prompt(store, run: dict, at: int) -> bool:
    s = store.current
    return bool(s and current(run) and store.memory.get("training") is run and run.get("assigned")
                and phase(run) == 1 and at <= s.clock < at + WINDOW and s.in_game and s.alive
                and not s.paused and not s.custom_game and not s.is_demo and not store.fight_active
                and not store.memory.get("mode_pending")
                and s.max_hp > 0 and s.hp_pct >= 0.55 and mode.of(store.memory).key == run["mode"]
                and getattr(store.memory.get("role"), "sure", False)
                and focus.role_group(store.memory.get("role")) == run["role"])


def voice_start(store, adv, interrupt: bool) -> None:
    """Count starts of unsolicited speech in the first ten minutes, including priority cut-ins."""
    run = store.memory.get("training")
    s = store.current
    if not current(run) or not s or not 0 <= s.clock < 600 or adv.asked or adv.source == "player":
        return
    run["voices"] += 1
    run["interruptions"] += int(interrupt)
    if adv.key.startswith("training_"):
        run["cues"] += 1
