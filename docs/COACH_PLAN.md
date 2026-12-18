# Train one decision at a time

Pick a habit you can perform on the next wave. Then find out if you still do it after the
reminders stop. Doty 0.3.0 brings five parts of that process into the game.

## Your first nine games

1. **Before queueing**, open **Profile → Practice blocks → Set up**. Keep **Remember your games**
   on. Pick your usual mode and role group, **When to trade**, a limit for deaths by 10:00
   and **3 × 3**. For instance, if you usually die three times, try a limit of two.
   Start before the next game. If mode detection is uncertain, set **Settings → Coaching → Game mode**
   to the queue you are playing.
2. **In lane**, at half health, pick an exit before trading again. Check who can reach you
   and what can stop your retreat. If you cannot name an exit, give up the contested creep.
   A good team play can still be worth a death. Review the decision even if you met the goal.
3. **After a death**, ask “Why did I die?” Pause the replay at the time in the answer.
   Find what was visible and say what you would do if you saw it again.
4. **After each game**, look at the result in Profile. The first three eligible games set a
   baseline. The middle three add up to two practice reminders during safe moments near 4:45
   and 7:15. The last three test the habit on your own. Urgent safety calls stay enabled
   in all three blocks. Only the targeted practice reminder changes.
5. **After the last block**, compare the first and last groups. If the habit slipped, repeat
   with five or ten games per group before changing the target. If it held, try the minimap
   drill or, on a core, the last-hit drill. **End practice** stops a plan and keeps past entries.

## What to ask in a match

These English questions use local evidence after transcription. With an AI provider enabled,
a question outside a supported situation may go to that provider. See [privacy details](../SECURITY.md).

| Stage | Ask | What to look for |
|---|---|---|
| 1. Review the decision | “Why did I die?” | Doty looks two to eight seconds before the death, starting near five. Check the health, visible icons, position or unavailable escape it cites. The alternative is a play to rehearse. If the evidence is weak, review the replay yourself. |
| 2. Set up earlier | “How do I set up for the next rune?” | A mid can clear the wave, a support can cover an entrance and a side-lane core may stay in lane. Doty checks travel time, TP, visible creeps and nearby help. Getting close before a spawn and securing the objective are separate observations. |
| 3. Convert the fight | “Did we convert the last fight?” | Look for a tower with a wave, a supported Roshan attempt, vision or a reset. A buyback or lost wave can cancel the call. A public team tower or Roshan event in the next 60 seconds can confirm a result. Missing evidence stays unknown. |
| 4. Learn your lane | “What do pros do in this lane?” | Doty waits for a settled role and 25 distinct seconds observing a nearby opponent in lane. Compare a skill choice with the usual role build and rehearse a spell. A grouped matchup is labelled. Turbo gets no pro timing or skill override. |
| 5. Check retention | “How is my practice going?” or “Did reminders help?” | Compare the same goal across baseline, guided and independent play. Check how often you actually heard a cue. A muted or busy game still counts if the game itself qualifies. |

Read [the tactical examples and replay checks](TACTICS.md) and
[the pro matches, comparison method and rejected changes](PRO_LANES.md).
A visible enemy icon cannot tell you what was in fog. A pro's skill choice cannot tell you
whether copying that choice will win your lane.

## Reading your score

- Practice is opt-in. Doty needs the current patch, the same queue and role group, and a
  finished game with an outcome, a reading at ten minutes and coverage from the first minute.
  Your role and mode must settle before 5:17. A late start, missing counter, imported game or
  changed patch cannot turn into a success. Start another plan on a new patch.
- The goal records a measurable outcome. Deaths by ten minutes cannot establish that you
  checked your exit. Find one play in the replay where you made a different choice.
- The percentages include 95% Wilson intervals. Small samples have wide ranges. Compare
  goal counts, averages and wins alongside voice starts and interruptions through ten minutes.
  An audio start cannot confirm that you heard a line or acted on it.
- The three groups run in order. Opponents, heroes and your own experience change.
  These results cannot prove that Doty caused a change in win rate.

## Reproduce the release checks

Run `python -m pytest -q` and `python tools/check_locales.py`. Run
`python -m doty.bench --scripted --timings --minutes 40` to time local tracking and rules.
On the release machine the 0.3.0 scenario covered 24,900 updates with a p95 of 0.747 ms.
That excludes rendering, AI and audio. The development target is under 2 ms.

Use `python -m doty.bench --latest 3` to inspect historical calls and
`python -m doty.bench.decisions` and `python -m doty.bench.tactics` to audit local recordings.
Recorded calls reflect the version that spoke them. Keep private recordings out of releases.
See [release checks](RELEASING.md) for packaging and verification.
