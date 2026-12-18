# Objective setup and fight decisions

## Practice a decision

Before the next river rune, ask **“How do I set up for the next rune?”** Doty can answer that
short English question locally after transcription. A mid player with time, creeps and a teammate
covering the approach can shove the wave first. A support close to that same play can cover a
river entrance. A side-lane core may have more to gain by staying with the wave. The power rune
can appear on either side.

After a fight, check the numbers, your exit and your wave. If an outer tower is close, look for
live allied creeps at the tower and a nearby ally. Listen for a single decision. A fresh buyback,
a dead wave or a fight starting again can cancel the call before playback.

After an opening, ask **“Did we convert the last fight?”** The answer uses the most recent
recorded opportunity in the past two minutes. In the post-game review, check your positioning
separately from what your team secured. Ask yourself which cue changed what you did.

## Evidence and limits

- **Preparation.** The game clock, mode, role, position, live minimap, TP readiness, walk estimate
  and nearby allies shape the cue on the existing timer. The walk estimate allows for a detour and
  uses a conservative default speed if the feed omits it. The HUD gives a direction only under the
  leading objective. The coach avoids blind rotations, cross-map walks and guessed rune sides.
- **Position.** An opportunity needs a named approach at least five seconds before the deadline.
  A live reading within 750 world units in the last five seconds counts as in position. The pit
  entrance uses 1,400 units. Either river spot counts for river runes. A negative reading requires
  a usable observation one second before spawn. Missing observations stay outside the denominator.
  This measures proximity only. It cannot establish whether a rotation was wise or who secured the objective.
- **Securing objectives.** A team bounty pickup event within 12 seconds of a tracked bounty spawn
  confirms a pickup. Bounties stack, so it could be an older rune. The feed does not reliably
  attribute power runes, water runes or shrine captures. No credit comes from a timer alone.
- **Fight exits.** Two more enemies than allies visibly down opens a possible play after combat.
  A reachable outer tower requires two allied creeps there. A Roshan check requires a visible Roshan,
  two nearby allies, enough health and a stable pit. Both require an exit by ready TP or numbers.
  Wards, wave waits and visible-risk resets share a 90-second reminder cooldown. No map or no
  useful nearby play usually means silence. The top bar can be imperfect and fog still matters.
- **Conversion.** A public enemy tower kill credited to your team or a Roshan kill credited to your
  team within 60 game seconds of the recommendation confirms conversion. A single event counts for
  only the latest eligible window. Tower denies, marker disappearance and an Aegis pickup alone
  earn no credit. Everything unobserved stays unknown. A confirmation cannot establish who made the
  play, whether a queued voice line was heard or whether the coach affected the result.

## Reproduce the checks locally

```powershell
.venv\Scripts\python.exe -m pytest -q tests/test_tactics.py tests/test_objectives.py tests/test_triggers.py
.venv\Scripts\python.exe -m doty.bench.tactics
```

The audit reads local, scrubbed match records without sending anything. Use `--latest 3` to limit
it to the three newest records. A timer opportunity is a scheduled rune, shrine or Lotus deadline
with an observed update 15 seconds beforehand and a settled role. The count includes simultaneous
deadlines and situations where silence is appropriate. The separate job count covers the full
setup windows and all roles. The two counts have different denominators.

The 0.3.0 audit covered 426 timer opportunities in 14 records across mid, side-lane cores and
supports. The deterministic tests also vary 160 setup scenes and 112 close fight transitions
across both factions, including pauses, vanished waves and same-count buybacks.

Lightweight records contain no top-bar screenshots. In a separate stress test the audit sampled
real positions every ten game seconds and simulated a 5v3 lead. The old lead rule would have
recommended 1,177 pushes. The new policy stayed silent in 1,119 cases, recommended 32 resets,
14 wave waits, 9 tower pushes, 3 Roshan checks and no wards. Removing one dead enemy cancelled all
58 pending recommendations. Each stress case is independent of the one before it.
The audit measures rule behavior and guard coverage. It cannot establish an effect on win rate.
