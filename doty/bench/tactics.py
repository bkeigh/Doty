"""Offline replay of objective jobs. Run with python -m doty.bench.tactics.

Lightweight local recordings have the minimap and event feed, but no top-bar
images. Compare the old rule and the new choices under the *same synthetic*
5v3 advantage on real positions. Never count these as historical fight wins.
No files are written and no AI service is used.
"""

from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from pathlib import Path

from .. import nearby
from ..advice import AdviceBus
from ..config import RulesConfig
from ..knowledge import mapinfo, mode, roles, tactics, timings
from ..match_record import list_records, record_folder
from ..rules import RuleEngine
from ..rules.base import RuleContext
from ..rules.matchup import PickOff
from ..rules.timers import RoshanAegis, SpawnTimer
from ..state import GameStateStore
from .replay import read_recording


def _simulate(store: GameStateStore, cfg: RulesConfig, totals: Counter) -> None:
    """One independent paired check. Do not let a synthetic fight affect the next frame."""
    snap = store.current
    if not (snap and snap.clock >= PickOff.MIN_CLOCK and not store.in_fight()
            and nearby.push_advantage(snap, 2, 0)):
        return
    totals["baseline"] += 1
    trial = GameStateStore()
    trial.current = snap
    trial.memory.update({k: store.memory[k] for k in ("mode", "role", "roshan_killed_clock", "roshan_kill_clocks")
                         if k in store.memory})
    team = snap.team.lower()
    enemies = ["one", "two"]
    trial.memory["screen"] = {"match": snap.match_id, "t": time.monotonic(),
                              "dead": {team: [], mapinfo.other(team): enemies}}
    ctx = RuleContext(snap, None, trial, cfg, None, [])
    advice = list(PickOff().evaluate(ctx))
    if not advice:
        totals["abstain"] += 1
        return
    totals[trial.memory["tactics"]["fights"][0]["play"]] += 1
    if len(advice) != 1 or not advice[0].recheck or not advice[0].recheck():
        totals["unexpected"] += 1
        return
    enemies.pop()
    totals["buybacks"] += 1
    if advice[0].recheck():
        totals["stale"] += 1


def audit(path: Path) -> Counter:
    data = json.loads((path / "match.json").read_text(encoding="utf-8"))
    store = GameStateStore()
    cfg = RulesConfig()
    engine = RuleEngine(store, AdviceBus(), cfg, rules=[SpawnTimer(), RoshanAegis()])
    totals = Counter(records=1)
    opportunities, deadlines = set(), set()
    sampled = -1
    for received, raw in read_recording(path):
        snap = store.ingest(raw, received)
        if snap.is_demo or snap.custom_game or not snap.in_game or snap.paused or not snap.has_hero:
            continue
        mem = store.memory
        mem["mode"] = mode.Mode("turbo") if data.get("mode") == "turbo" else mode.NORMAL
        role = roles.observe(snap, store)
        tactics.track_position(snap, mem.get("tactics") or {})
        for call in engine.on_snapshot(snap):
            if call.speak and call.recheck and not call.recheck():
                totals["unexpected"] += 1
        if (work := mem.get("setup_job")):
            job = work[1]
            key = (job.kind, job.at)
            if job.at <= snap.clock or not nearby.read(snap) or store.fight_active:
                totals["unexpected"] += 1
            if key not in opportunities:
                opportunities.add(key)
                totals["jobs"] += 1
        if snap.clock >= 0 and snap.clock % 10 == 0 and sampled != snap.clock:
            sampled = snap.clock
            _simulate(store, cfg, totals)
        if snap.clock % 30 == 15 and role and role.sure:
            category = "support" if role.support else "mid" if role.lane == "mid" else "side core"
            for kind in ("power", "water", "bounty", "wisdom", "lotus"):
                event = next(e for e in timings.spawns(mem["mode"].turbo) if e.key == kind)
                if event.next_after(snap.clock) == snap.clock + 15 and (event.key, snap.clock) not in deadlines:
                    deadlines.add((event.key, snap.clock))
                    totals["deadlines"] += 1
                    totals[category] += 1
    return totals


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--latest", type=int, default=0, help="last N records (default all)")
    args = parser.parse_args()
    results = Counter()
    for path in list_records(record_folder())[-max(args.latest, 0):]:
        results.update(audit(path))
    print(f"Recorded game data from {results['records']} matches")
    print(f"Scheduled opportunities at 15 seconds with settled role: {results['deadlines']} "
          f"(mid {results['mid']}, side core {results['side core']}, support {results['support']})")
    print(f"Distinct contextual jobs in the full setup windows, all roles: {results['jobs']}")
    print(f"Synthetic 5v3 comparison on recorded positions: old push rule {results['baseline']}")
    print("New decisions: " + ", ".join(f"{k} {results[k]}" for k in
                                        ("tower", "roshan", "vision", "wave", "reset", "abstain")))
    print(f"Simulated buybacks: {results['buybacks']}, stale calls {results['stale']}, "
          f"other guard failures {results['unexpected']}")
    return int(bool(results["unexpected"] or results["stale"]))


if __name__ == "__main__":
    raise SystemExit(main())
