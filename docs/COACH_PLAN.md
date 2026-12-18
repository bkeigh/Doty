# From one useful call to a better player

The goal is a player who makes a good decision on the next comparable play, even with the coach muted.
Use wins as a long-term outcome. In the short term, measure the habit the player is working on and how
often the coach gets in the way. A rise in win rate over a few games cannot tell us what caused it.

## Play one training block

1. **Before queueing**, open Profile → Your progress. Choose Normal or Turbo and core or support.
   Pick one drill. The first useful question is “What should I practice next?”
2. **During lane**, use one repeatable cue. For a survival drill, check the minimap before crossing
   the wave. If two opponents can reach you and your nearest teammate cannot, take the safer wave.
   For a farm drill, watch the ranged creep's health and time the last hit before trading.
3. **At ten minutes**, compare the scoreboard with the goal you started with. If you already missed
   it, practise on the next wave. Chasing a number is a bad reason to abandon your team.
4. **After the match**, review one death or missed opportunity. Identify what was visible five seconds
   earlier, the action you took, and one action to try next time. Keep the cue short enough to say aloud.
5. **After six comparable games**, compare the latest three against the previous three. Repeat with
   larger samples, up to ten per group. If the habit improves across two blocks, remove the reminder
   for a block and check whether the improvement holds. Change only one drill at a time.

## What ships in 0.2.0

| Question | Evidence | What Doty does |
|---|---|---|
| Am I improving? | Local finished matches seen by the first minute, at least ten minutes long, with a known role group and outcome | Compares recent and preceding equal groups within a single mode and role group. Displays sample sizes and a baseline before six games. |
| What deserves practice? | Deaths by 10:00 and, for cores, last hits at 10:00 | Looks for repeated early deaths first. Suggests one fewer than the recent lower median, with a floor of one. Otherwise a core can aim to beat the recent last-hit median. A goal already given for this game takes precedence. |
| Did the player act on advice? | Calls with a checkable response and an observed outcome | Reports the share followed across those calls. This measures response, not the quality of the decision. |
| Should I push? | Fresh top bar, visible minimap, health and combat state | A two-hero lead can trigger the call once combat settles. A buyback can invalidate a queued call. |
| Can this play wait? | Game clock, visible objectives, inventory and role | Shows the upcoming opportunity, a short setup cue and the next timing. Clears distractions in combat. |

Every partial metric reports only games with usable readings. Imported public matches can inform matchup
context. They cannot supply an observed drill score. A game where Doty missed a counter earns no credit
for a zero. Recent results are descriptive. A role change, hero change, rank change or patch can move them.
The book stays on this PC. With history and an AI backend enabled, the coach can receive a compact summary
alongside the current match context. The narrow English progress and timer answers run locally after transcription.

## Development order

The following features are planned. Each stage has a test that can reject the change.

| Stage | Build | Acceptance test |
|---|---|---|
| 1. Teach the decision before the death | Save a small, time-ordered record of visible threats, nearby help, escape tools, control and cooldowns around a death. In review, link one cue to one alternative action. | In blind review of 50 deaths, at least 45 explanations are supported by facts available at the cited second. Abstain when vision or data is missing. No item call during a hard disable. |
| 2. Coach objective setup | Use visible lane position, creep wave, TP, movement time and teammate proximity to identify a realistic job before the next rune, shrine, tower or Roshan window. | Replay 100 opportunities across supports, mids and side-lane cores. Reject blind river rotations, invented rune sides and calls after the deadline. Track setup before spawn separately from securing the objective. |
| 3. Turn wins into objectives | At fight end rank safe tower pressure, Roshan, vision and reset. Recheck wave, health, buybacks and escape route before speaking. Measure a visible tower or Roshan conversion within 60 seconds when that event is available. | Replay every close fight around a buyback. Never give opposite orders for the same state. Mark unobserved conversions unknown. Compare against the simple lead rule. |
| 4. Specialize by hero and lane | Build matchups from current-patch high-skill replays. Record role, opponent, skill choice, item timing, game mode, patch and source count. Teach why a different branch fits. | Hold out later games by time. Compare against the existing role build. Back off to the simpler build when data is sparse. Never mix Turbo timings into ranked advice. |
| 5. Learn what actually helps | Offer an opt-in rotation of blocks with a particular reminder voiced or silent. Keep urgent safety calls on. Measure the targeted habit, independent retention, interruptions, win rate and uncertainty. | Preselect the habit and window. Compare like roles, modes and patches. Show raw counts and uncertainty. Avoid causal language for observational history or underpowered comparisons. |

## Release checks

- Run `python -m pytest -q`, `python tools/check_locales.py` and `python -m doty.bench --scripted --timings --minutes 40`.
  Track p50, p95 and p99 with the same cache. Aim for a p95 under 2 ms on the development machine.
  Measure provider first token, first useful sentence and first audible PCM separately when testing live AI.
- Run `python -m doty.bench --latest 3` locally. Inspect the worst calls manually. A perfect score on a
  scripted game only says the checks that ran passed. Keep newly discovered mistakes as regression tests.
- Verify that leaving a fight, pausing, reconnecting, changing roles and disabling history do the right thing.
  Check the small overlay and Profile at narrow widths and in long translations.
- Build from the release tag, self-test the bundle, verify its provenance and SHA-256, and test the published
  Windows link and updater against that exact file. Keep personal replays and keys out of the build.
