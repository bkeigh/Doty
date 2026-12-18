"""Learn one lane decision from OpenDota's public parsed pro matches.

One shared query per letter patch per day. Never request a player's games or identity.
The unit is a match, including in dual lanes (two melee opponents count once for
the melee comparison). A choice must improve on the hero's own position baseline
in **later matches** before it reaches the coach. This predicts choices, not wins.
"""

from __future__ import annotations

import json
import re
import statistics
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from . import cards

# No identifiers in the projection. Match ID is used only inside the query for
# joining and breaking ties. A complete purchase window avoids counting a game
# ending at 11:00 as evidence against an item usually bought at 15:00.
SQL = """WITH games AS (
 SELECT m.match_id, m.start_time, m.game_mode
 FROM matches m JOIN match_patch mp USING (match_id)
 WHERE m.start_time >= {start} AND mp.patch='{major}' AND m.game_mode=2
 AND m.duration >= 1200 AND m.version IS NOT NULL AND m.leagueid > 0
 ORDER BY m.start_time DESC, m.match_id DESC LIMIT 900
)
SELECT g.start_time AS played, g.game_mode AS mode,
 json_agg(json_build_array(p.hero_id,p.player_slot,p.lane_role,p.gold_per_min,
   p.ability_upgrades_arr[1:8],(SELECT json_agg(json_build_array(e->>'key',(e->>'time')::int))
    FROM unnest(p.purchase_log) e WHERE (e->>'time')::int BETWEEN 0 AND 1200))
 ORDER BY p.player_slot) AS roster
FROM games g JOIN player_matches p USING (match_id)
GROUP BY g.start_time,g.match_id,g.game_mode
HAVING count(*)=10 ORDER BY g.start_time DESC,g.match_id DESC"""

FORMAT = 1
CACHE_FILE = "study/pro_lanes.json"
SOURCE = "OpenDota Explorer · parsed pro Captain's Mode"
DAYS_FRESH = 3
MIN_ROLE, MIN_LANE, MIN_LATER = 24, 12, 4
MIN_LIFT = .15
# Keep first completion only. Truncate early item observations at the shared
# cutoff. An item typically bought later than 20 minutes is not a lane lesson.
ITEM_WINDOW = 1200


@dataclass(frozen=True)
class _Row:
    played: int
    hero: int
    role: int
    enemies: tuple[int, ...]
    skills: tuple[str, ...]
    buys: dict[str, int]


def _roster(roster: list, ctx: dict, played: int) -> list[_Row]:
    """Use the same farm-rank positions as the role build, requiring a matching lane."""
    heroes, items = ctx["heroes"], ctx["items"]
    if not isinstance(roster, list) or len(roster) != 10:
        return []
    players = {p[1]: p for p in roster if isinstance(p, list) and len(p) == 6}
    if set(players) != {*range(5), *range(128, 133)} or len({p[0] for p in roster}) != 10:
        return []
    if not all(str(p[0]) in heroes and type(p[3]) is int and p[3] > 0 for p in roster):
        return []
    rows = []
    for side in (0, 128):
        team = [players[s] for s in range(side, side + 5)]
        for rank, (hid, _, lane, _, skills, purchases) in enumerate(sorted(team, key=lambda p: -p[3]), 1):
            if lane not in (1, 2, 3) or not isinstance(skills, list) or not isinstance(purchases, list):
                continue
            # lane_role is relative to the side. Their offlane faces our safe lane.
            enemies = tuple(p[0] for p in roster if (p[1] >= 128) != bool(side) and p[2] == 4 - lane)
            if not enemies or len(enemies) > 2:
                continue
            role = cards.position_of(rank, lane)
            if lane == 2 and role != 2:
                continue
            npc = heroes[str(hid)]["name"]
            allowed = (ctx["hero_abilities"].get(npc) or {}).get("abilities", [])
            points = tuple(ctx["ability_ids"].get(str(ab), "") for ab in skills[:8])
            if len(points) < 6 or any(not ab or ab not in allowed for ab in points):
                continue
            buys = {}
            for item, at in purchases:
                if (type(at) is int and 0 < at <= ITEM_WINDOW and item in items
                        and (item in ("magic_wand", "magic_stick", "boots") or cards._finished(item, items))):
                    buys[item] = min(at, buys.get(item, at))
            if buys:
                rows.append(_Row(played, hid, role, enemies, points, buys))
    return rows


def _choice(train: list[_Row], role: list[_Row], later: list[_Row], stats: dict) -> dict:
    """Compare skill choices and item decisions to their role-only prediction.

    Choose the strongest training contrast for each question BEFORE checking the
    holdout. The test set can veto the choice but never nominate a replacement.
    """
    skills, buys, times, common = [], [], [], []
    for point in (1, 2, 3, 4, 5, 7, 8):
        def values(rows: list[_Row]) -> list[str]:
            return [r.skills[point - 1] for r in rows if len(r.skills) >= point]

        a, b = values(train), values(role)
        if len(a) < MIN_LANE or len(b) < MIN_ROLE:
            continue
        key, count = Counter(a).most_common(1)[0]
        standard = Counter(b).most_common(1)[0][0]
        lift = count / len(a) - b.count(key) / len(b)
        # When the role build holds up, say so. This is a check on the existing
        # recommendation, not a claim that another skill performs worse.
        if standard == key and point >= 4 and count / len(a) >= .7:
            common.append((count / len(a), dict(kind="usual_skill", key=key, point=point,
                           n=len(a), picks=count, role_n=len(b), role_picks=b.count(key))))
        if standard != key and count / len(a) >= .55 and lift >= MIN_LIFT:
            skills.append((lift, dict(kind="skill", key=key, point=point, usual=standard,
                                      n=len(a), picks=count, role_n=len(b), role_picks=b.count(key))))
    purchases = Counter(item for row in train for item in row.buys)
    for key, count in sorted(purchases.items()):
        if count < MIN_LANE // 2 or count / len(train) < .45:
            continue
        a = [r.buys[key] for r in train if key in r.buys]
        b = [r.buys[key] for r in role if key in r.buys]
        by, usual = round(statistics.median(a)), round(statistics.median(b))
        stat = dict(key=key, by=by, usual_by=usual, n=len(train), picks=count,
                    role_n=len(role), role_picks=len(b))
        lift = count / len(train) - len(b) / len(role)
        if lift >= MIN_LIFT and count / len(train) >= .6 and len(b) / len(role) < .5:
            buys.append((lift, dict(kind="item", **stat)))
        # Comparing medians only among buyers, never treating a non-purchase as a late purchase.
        if len(a) >= 10 and len(b) >= 18 and by >= 300 and abs(by - usual) >= 75:
            times.append((abs(by - usual), dict(kind="time", **stat)))

    result = {}

    def score(kind: str, n: int, score: int, baseline: int, passes: bool) -> bool:
        # Include failures too. Counts are candidate evaluations, not unique matches.
        totals = stats.setdefault(kind, dict(candidates=0, accepted=0, n=0, value=0, baseline=0))
        totals["candidates"] += 1
        totals["n"] += n
        totals["value"] += score
        totals["baseline"] += baseline
        totals["accepted"] += int(passes)
        return passes

    for candidates in (skills, buys, times, common):
        if not candidates:
            continue
        _, pick = max(candidates, key=lambda v: v[0])
        key = pick["key"]
        if pick["kind"] == "time":
            test = [r.buys[key] for r in later if key in r.buys]
            if len(test) < MIN_LATER:
                continue
            err = sum(abs(t - pick["by"]) for t in test)
            standard = sum(abs(t - pick["usual_by"]) for t in test)
            error, base = round(err / len(test)), round(standard / len(test))
            if not score("time", len(test), err, standard, error + 15 <= base):
                continue
            pick.update(test_n=len(test), mae=error, role_mae=base)
        else:
            if pick["kind"] == "usual_skill":
                p = pick["point"] - 1
                test = [r.skills[p] for r in later if len(r.skills) > p]
                hits = test.count(key)
                if len(test) >= MIN_LATER and score("usual_skill", len(test), hits, hits, hits / len(test) >= .7):
                    result["usual_skill"] = dict(pick, test_n=len(test), hits=hits, role_hits=hits)
                continue
            if pick["kind"] == "skill":
                p = pick["point"] - 1
                test = [r.skills[p] for r in later if len(r.skills) > p]
                hits, base = test.count(key), test.count(pick["usual"])
            else:
                test = later
                hits = sum(key in r.buys for r in later)
                base = len(later) - hits
            if len(test) < MIN_LATER or not score(pick["kind"], len(test), hits, base,
                                                hits > base and hits / len(test) >= .6):
                continue
            pick.update(test_n=len(test), hits=hits, role_hits=base)
        result[pick["kind"]] = pick
    return result


def build(games: list, ctx: dict, now: float | None = None) -> dict:
    """Return a compact, dated evidence table for all heroes. No raw replays on the live path."""
    now = int(time.time() if now is None else now)
    start, patch = int(ctx.get("patch_ts") or 0), str(ctx.get("patch") or "")
    if start <= 0 or not re.fullmatch(r"\d+\.\d+[a-z]?", patch):
        raise ValueError("Need the current Valve patch and its timestamp")
    parsed = {}
    for game in games:
        if not isinstance(game, dict) or game.get("mode") != 2:
            continue
        played = game.get("played")
        if type(played) is not int or not start <= played <= now:
            continue
        roster = game.get("roster")
        try:
            rows = _roster(roster, ctx, played)
            if rows:
                parsed[(played, tuple(sorted(p[0] for p in roster)))] = rows
        except (IndexError, KeyError, TypeError, ValueError):
            continue
    stamps = sorted(t for t, _ in parsed)
    split = stamps[len(stamps) * 3 // 4] if stamps else 0
    out = dict(version=FORMAT, source=SOURCE, mode=2, patch=patch, start=start, built=now,
               first=stamps[0] if stamps else 0, last=stamps[-1] if stamps else 0,
               games=len(stamps), train=sum(t < split for t in stamps), split=split, validation={}, lanes={})
    groups = defaultdict(list)
    for key in sorted(parsed):
        for r in parsed[key]:
            groups[(r.hero, r.role)].append(r)
    for (hero, role), group in groups.items():
        base = [r for r in group if r.played < split]
        if len(base) < MIN_ROLE:
            continue
        lanes = defaultdict(list)
        for row in group:
            tags = {str(foe) for foe in row.enemies}
            tags.update(ctx["heroes"][str(foe)].get("attack_type") for foe in row.enemies)
            for tag in tags:
                if tag:
                    lanes[tag].append(row)
        for tag, rows in sorted(lanes.items()):
            train = [r for r in rows if r.played < split]
            later = [r for r in rows if r.played >= split]
            if len(train) < MIN_LANE or len(later) < MIN_LATER:
                continue
            choices = _choice(train, base, later, out["validation"])
            if choices:
                # One typical early completion in context, even if there's
                # insufficient evidence for changing the default timing.
                common = Counter(k for r in train for k in r.buys)
                for item, n in common.most_common():
                    if n < .6 * len(train):
                        break
                    by = round(statistics.median(r.buys[item] for r in train if item in r.buys))
                    if 360 <= by <= 1020:
                        choices["usual_item"] = dict(key=item, by=by, picks=n, n=len(train))
                        break
                out["lanes"][f"{hero}/{role}/{tag}"] = dict(train=len(train), later=len(later), **choices)
    # Avoid deploying a lucky slice of a bad predictor. In particular, if
    # matchup timings do worse overall, never move an individual's deadline.
    for kind, stat in out["validation"].items():
        enabled = (stat["value"] < stat["baseline"] if kind == "time" else
                   kind == "usual_skill" or stat["value"] > stat["baseline"])
        stat["deployed"] = stat["accepted"] if enabled else 0
        if not enabled:
            for lane in out["lanes"].values():
                lane.pop(kind, None)
    out["lanes"] = {k: v for k, v in out["lanes"].items() if v.keys() & out["validation"].keys()}
    return out


def save(model: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".study-part")
    part.write_text(json.dumps(model, separators=(",", ":"), sort_keys=True), encoding="utf-8")
    part.replace(path)


BUNDLED = Path(__file__).with_suffix(".json")


def load(cache: Path) -> dict | None:
    """Only the newest *matching* report. No major-patch guesses or old rosters."""
    patch, start = cards.current_patch(cache)
    if not patch or not start:
        return None
    newest = None
    for path in (cache / CACHE_FILE, BUNDLED):
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
            if (isinstance(report, dict) and report.get("version") == FORMAT and report.get("patch") == patch
                    and report.get("start") == start and report.get("mode") == 2
                    and isinstance(report.get("lanes"), dict) and type(report.get("built")) is int
                    and (path == BUNDLED or time.time() - report["built"] < DAYS_FRESH * 86400)
                    and (newest is None or report["built"] > newest["built"])):
                newest = report  # a newer study that vetoed a lesson also supersedes it
        except (KeyError, TypeError, OSError, ValueError):
            continue
    return newest
