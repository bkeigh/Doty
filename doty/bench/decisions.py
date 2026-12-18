"""Read-only replay audit. Run python -m doty.bench.decisions --blind to inspect 50 shuffled examples.

Each example contains a lesson and an independent reading of the raw update
it cites, without match identifiers, player names, outcomes or later frames.
The automated comparison checks evidence only. A reviewer should judge whether
the alternative is useful and plausible before promoting a new rule.
"""

from __future__ import annotations

import argparse
import math
import random
from dataclasses import dataclass
from pathlib import Path

from ..decisions import TOOLS, Decision, Frame, choose
from ..match_record import list_records, record_folder
from ..state import GameStateStore
from .replay import read_recording


@dataclass(frozen=True)
class Evidence:
    clock: int
    hp: int
    enemies: int
    allies: int
    distant: bool
    deep: bool
    blocked: bool
    cooldowns: dict[str, int]


def read(raw: dict) -> Evidence:
    """Recount the display from one payload, independent of the nearby and decision code."""
    hero = raw["hero"]
    x, y = int(hero["xpos"]), int(hero["ypos"])
    team = 2 if raw["player"]["team_name"].lower() == "radiant" else 3
    distance = {}
    for unit in raw["minimap"].values():
        if not isinstance(unit, dict) or not unit.get("visionrange"):
            continue
        npc = unit.get("unitname") or ""
        if not npc.startswith("npc_dota_hero_") or npc == hero["name"]:
            continue
        ally = unit.get("team") == team
        if unit.get("image") != ("minimap_herocircle" if ally else "minimap_enemyicon"):
            continue
        r = round(math.hypot(int(unit["xpos"]) - x, int(unit["ypos"]) - y))
        # A second marker may be an illusion. Use the first ally or nearest enemy, once per hero.
        key = ally, npc
        if key not in distance or (not ally and distance[key] > r):
            distance[key] = r
    cooldowns = {}
    for section in ("items", "abilities"):
        for key, data in (raw.get(section) or {}).items():
            if section == "items" and key not in {f"slot{i}" for i in range(6)}:
                continue
            if not isinstance(data, dict) or not data.get("name") or not data.get("cooldown"):
                continue
            cooldowns[data["name"]] = math.ceil(float(data["cooldown"]))
    return Evidence(int(raw["map"]["clock_time"]), max(1, round(100 * hero["health"] / hero["max_health"])),
                    sum(d <= 1500 for (ally, _), d in distance.items() if not ally),
                    sum(d <= 1500 for (ally, _), d in distance.items() if ally),
                    all(d > 3000 for (ally, _), d in distance.items() if ally),
                    (x + y if team == 2 else -x - y) >= 4500,
                    any(hero.get(k) is not False for k in ("stunned", "muted", "hexed")), cooldowns)


def supported(cue: Decision, frame: Frame, ev: Evidence) -> bool:
    if (ev.blocked or not ev.enemies or cue.clock != ev.clock or frame.clock != ev.clock
            or (ev.allies, ev.enemies, ev.hp) != (frame.allies, frame.enemies, frame.hp)
            or ev.distant != (frame.nearest_ally is None or frame.nearest_ally > 3000)):
        return False
    if cue.key == "health":
        return ev.hp == frame.hp and ev.hp <= 35 and f"{ev.hp}%" in cue.cue
    if cue.key == "numbers":
        return ev.enemies == frame.enemies and ev.allies == frame.allies and ev.enemies > ev.allies + 1
    if cue.key == "depth":
        return ev.deep and ev.distant
    if cue.key == "help":
        return ev.distant
    if cue.key == "cooldown":
        return any(ev.cooldowns.get(k) == v and v > 0 and f"{TOOLS[k]} had {v}s " in cue.cue
                   for k, v in frame.tools.items())
    return False


def examples(folder: Path):
    store = GameStateStore()
    frames = {}
    for received, raw in read_recording(folder):
        snap = store.ingest(raw, received)
        if snap.is_demo or snap.custom_game:
            continue
        if snap.alive and snap.in_game and not snap.paused:
            frames.setdefault(snap.clock, raw)
            while len(frames) > 10:
                frames.pop(next(iter(frames)))
        if store.just_died:
            timeline = store.decisions.before(snap.clock)
            cue = choose(timeline, snap.clock)
            if cue is None:
                yield None
            else:
                frame = next(f for f in timeline if f.clock == cue.clock)
                yield cue, frame, read(frames[cue.clock])
            frames.clear()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--records", type=Path, default=record_folder())
    parser.add_argument("--blind", action="store_true", help="show cues beside raw counts, hiding later events")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    rows, abstained = [], 0
    for folder in list_records(args.records):
        for example in examples(folder):
            if example is None:
                abstained += 1
            else:
                rows.append(example)
    sample = random.Random(args.seed).sample(rows, min(50, len(rows)))
    if args.blind:
        for i, (cue, _, ev) in enumerate(sample, start=1):
            print(f"{i:02d}. {cue.text}\n    {ev}")
    good = sum(supported(*row) for row in sample)
    print(f"{len(rows) + abstained} observed deaths, {len(rows)} lessons, {abstained} abstentions.")
    print(f"Evidence supported {good}/{len(sample)} sampled lessons. Tactical value needs human review.")
    return 0 if good >= 45 and len(sample) == 50 else 1


if __name__ == "__main__":
    raise SystemExit(main())
