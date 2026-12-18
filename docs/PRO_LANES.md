# Learning a lane from pro replays

Ask **“What do pros do in this lane?”** in English after Doty has identified your role.
The answer runs locally after transcription. The optional AI gets the same evidence during lane.
Once per lane, in a quiet moment, a card can show a skill comparison or one way to practise
a spell you already learned. Turn off enemy or skill suggestions to hide it.

For example, in the shipped sample, Sand King mids against Earthshaker chose Sand Storm
with their fourth point in 10 of 17 earlier games. In four later examples, all four chose
Sand Storm and none chose the usual Burrowstrike. A drill to try when Earthshaker steps
up to last-hit is to cover that spot with Sand Storm and keep Burrowstrike available
to get away. Four later games are a small check. They do not establish that the choice
caused anyone to win.

## What counts as evidence

- **Source.** One daily [OpenDota Explorer](https://www.opendota.com/explorer) query for all heroes
  reads public [parsed pro matches](https://github.com/odota/core/blob/master/sql/create_tables.sql)
  in Captain's Mode. It requires a parsed version, league, ten players and at least 20 minutes.
  The latest 900 matching games are eligible. A major-patch join and the exact
  [Valve release timestamp](https://www.dota2.com/datafeed/patchnoteslist?language=english)
  exclude games before the letter patch. The query projects no player names or identifiers.
  Only aggregate counts, hero and decision keys, timings and validation results are saved.
- **Role and lane.** The same lane and team farm-rank rules as the role build estimate positions
  1–5. Safe faces off, mid faces mid. A lane with two opposing heroes can be an example
  against either one. A pair of melee enemies still counts once toward the melee comparison.
  Lane and position are inferred and can be wrong after lane swaps or unusual farm distributions.
- **Match selection.** Doty waits for a settled role and counts at least 25 separate seconds
  with the opponent visible within 1,900 units in the same lane strip. A frozen minimap marker,
  draft pick, brief rotation or pause adds no evidence. Exact opponents take priority.
  A broader result identifies the opponent as an example of a ranged or melee matchup.
- **Fallback.** Without evidence the role build stands. Turbo never gets this report's pro
  timings, skill overrides or shopping changes. Item-time examples require Normal mode confirmed
  by the game or the player's setting. The 34 short English practice cues are coaching suggestions
  based on [ability descriptions](https://github.com/odota/dotaconstants) for 7.42a.
  Those cues can still teach a learned spell in Turbo. They carry no Turbo statistics.

## Validation before coaching

Order complete matches by time. Reserve the newest quarter for validation, keeping all heroes
from one game and tied timestamps together. Require at least 24 earlier examples of the same
hero in the same position, 12 in a comparable lane and four later observations of the decision.
Build the role baseline from the same earlier games. Using the already cached whole-patch build
would leak the later games into the comparison.

For each lane, select its strongest candidate per decision using only the earlier games. A
different skill needs at least 55% support, a 15 percentage point lift and a different
role default. A newly popular purchase needs at least 60% support, the same lift and less
than 50% role support. Both must beat the role-only prediction and reach 60% in later examples.
The same skill as the role default can illustrate the usual build if it reaches 70% in both
periods. It does not change the skill order.

Compare item medians only among buyers by 20:00. Require at least ten comparable buyers,
18 role buyers, a difference of at least 75 seconds and an improvement in mean absolute
error of at least 15 seconds on later buyers. A family of overrides also has to beat the role
baseline **across all evaluated candidates**, including the ones individually rejected.
A descriptive buyer median is a reference for discussion. It does not automatically set a deadline.

## Shipped report for 7.42a

The [bundled aggregate](../doty/knowledge/pro_lanes.json) was generated December 18, 2026.
The source returned 420 matches with starts between November 24 and December 18 UTC.
419 provided usable lane observations. The first 314 informed the candidates and the remaining
105 were held out, starting December 15 at 08:08:25 UTC.

| Decision | Candidates | All later observations | Surviving comparisons |
|---|---:|---|---:|
| Existing role skill | 84 | 899 of 1,021 matched | 78 |
| Different skill | 1 | 4 of 4 matched versus 0 of 4 for the usual skill | 1 |
| Different item choice | 0 | Insufficient evidence | 0 |
| Different item time | 8 | 233 seconds mean absolute error versus 182 for role only, 56 purchases | 0 |

There are **78 distinct comparisons across 33 heroes**, including 15 exact opponent matchups and
63 broader attack-type groups. A lane can contribute to more than one comparison, so the table's
observation counts overlap. The validation period is used for selection. It is not an independent
estimate of future accuracy or an experiment on win rate.

## Refresh and inspect

With automatic study enabled, Doty refreshes the shared report daily on its worker under the
same request budget as hero cards. A matching bundled report can work offline when local patch
data confirms the same patch and timestamp. No match identifiers or recordings go into the package.

```powershell
.venv\Scripts\python.exe -m doty.knowledge.study --lanes
.venv\Scripts\python.exe -m pytest tests/test_pro_lanes.py tests/test_cards.py
```

The command prints the source, patch, time split and validation totals. The report is written to
`study/pro_lanes.json` in the cache. The source is live, so rerunning later will include new games.
[The query and validation code](../doty/knowledge/pro_lanes.py) and
[the live lane checks](../doty/knowledge/lane_coach.py) are both available for inspection.
