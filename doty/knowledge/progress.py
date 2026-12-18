"""Comparable local match windows for the desktop and the coach.

The unit is a completed game Doty watched from the start. A public match summary
can tell us who won but its lane number cannot establish who played support.
Choose the matches once, then report each metric's actual coverage within them.
Missing readings never pull in an older, potentially more flattering match.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from typing import Any, Iterable

from . import focus

WINDOW = 10
MIN_GAMES = 3
Game = dict[str, Any]


@dataclass(frozen=True)
class Metric:
    key: str
    recent: float | None
    prior: float | None
    recent_n: int
    prior_n: int
    recent_calls: int = 0
    prior_calls: int = 0

    @property
    def higher_is_better(self) -> bool:
        return self.key != "deaths10"

    @property
    def delta(self) -> float | None:
        """Percentage points for rates. With few observations show the values alone."""
        if self.recent is None or self.prior is None or min(self.recent_n, self.prior_n) < MIN_GAMES:
            return None
        return round(self.recent - self.prior, 1)


@dataclass(frozen=True)
class Drill:
    key: str
    target: int
    n: int
    baseline: float


@dataclass(frozen=True)
class Board:
    mode: str
    role: str
    total: int = 0
    recent_n: int = 0
    prior_n: int = 0
    metrics: tuple[Metric, ...] = ()
    drill: Drill | None = None


def _count(value: Any) -> bool:
    # All counters in the local game book are JSON integers. True is not a reading.
    return type(value) is int and 0 <= value <= 2**63 - 1


def _eligible(g: Game) -> bool:
    return (isinstance(g, dict) and g.get("source") == "doty" and not g.get("demo") and not g.get("custom_game")
            and g.get("mode") in ("normal", "turbo") and g.get("role") in ("core", "support")
            and isinstance(g.get("won"), bool) and _count(g.get("when"))
            and _count(g.get("duration")) and g["duration"] >= 600
            and type(g.get("recorded_from")) is int and g["recorded_from"] <= 60)


def _deaths10(g: Game) -> int | None:
    if "deaths10" in g:
        # An explicit null means the scoreboard was missing at 10:00.
        return g["deaths10"] if _count(g["deaths10"]) else None
    # Books written before the scoreboard checkpoint have event times instead.
    # Use them only when the log accounts for every death in the final K/D/A.
    kda, deaths = g.get("kda"), g.get("deaths")
    if (not isinstance(kda, (tuple, list)) or len(kda) != 3 or not _count(kda[1])
            or not isinstance(deaths, list) or len(deaths) != kda[1]):
        return None
    if any(not isinstance(d, dict) or type(d.get("clock")) is not int or d["clock"] > g["duration"]
           for d in deaths):
        return None
    return sum(d["clock"] <= 600 for d in deaths)


def _values(rows: list[Game], key: str) -> list[int]:
    if key == "win_rate":
        return [100 * g["won"] for g in rows]
    if key == "deaths10":
        return [value for g in rows if (value := _deaths10(g)) is not None]
    return [g["lh10"] for g in rows if _count(g.get("lh10"))]


def _follow(rows: list[Game]) -> tuple[float | None, int, int]:
    """Fraction of checkable calls followed, not an average of percentages per match."""
    followed = calls = games = 0
    for g in rows:
        c = g.get("calls")
        if (isinstance(c, dict) and _count(c.get("n")) and c["n"] > 0
                and _count(c.get("followed")) and c["followed"] <= c["n"]):
            games += 1
            calls += c["n"]
            followed += c["followed"]
    return round(100 * followed / calls, 1) if calls else None, games, calls


def _average(values: list[int]) -> float | None:
    return round(statistics.fmean(values), 1) if values else None


def _drill(recent: dict[str, list[int]]) -> Drill | None:
    # Match the horn's practice rule for repeat deaths. A single rough game
    # shouldn't trigger a survival assignment in an otherwise clean run.
    deaths = recent["deaths10"][-focus.RECENT:]
    if len(deaths) >= focus.MIN_LANES and statistics.median_low(deaths) >= 2:
        baseline = statistics.median_low(deaths)
        return Drill("deaths10", baseline - 1, len(deaths), baseline)
    lh = recent.get("lh10", [])[-focus.RECENT:]
    if len(lh) >= MIN_GAMES:
        baseline = statistics.median(lh)
        # The smallest whole number that beats this player's recent median.
        return Drill("lh10", int(baseline) + 1, len(lh), baseline)
    return None


def scoreboard(rows: Iterable[Game], mode: str = "", role: str = "") -> Board:
    """Recent vs immediately preceding equal windows, up to ten games each.

    Missing filters use the latest eligible game's mode and role. Until there
    are six matches, keep just the baseline and don't claim a change.
    """
    eligible = [g for g in rows if _eligible(g) and (not mode or g["mode"] == mode)
                and (not role or g["role"] == role)]
    if not eligible:
        return Board(mode, role)
    eligible.sort(key=lambda g: g["when"], reverse=True)
    mode, role = eligible[0]["mode"], eligible[0]["role"]
    matched = []
    seen = set()
    for g in eligible:
        if g["mode"] != mode or g["role"] != role:
            continue
        key = g.get("key")
        if isinstance(key, str) and key:
            if key in seen:
                continue
            seen.add(key)
        matched.append(g)
    n = len(matched) if len(matched) < 2 * MIN_GAMES else min(WINDOW, len(matched) // 2)
    recent, prior = matched[:n][::-1], matched[n:2 * n][::-1]
    keys = ["win_rate", "deaths10"]
    if role == "core":
        keys.append("lh10")
    values = {key: _values(recent, key) for key in keys}
    metrics = []
    for key, now in values.items():
        before = _values(prior, key)
        metrics.append(Metric(key, _average(now), _average(before), len(now), len(before)))
    rate, games, calls = _follow(recent)
    previous, prev_games, prev_calls = _follow(prior)
    metrics.append(Metric("follow", rate, previous, games, prev_games, calls, prev_calls))
    return Board(mode, role, len(matched), len(recent), len(prior), tuple(metrics), _drill(values))


def coach_text(board: Board) -> str:
    """Short match-brief context. No identifiers, names, free text or causal inference."""
    if board.recent_n < MIN_GAMES:
        return ""
    labels = {"win_rate": "win rate", "deaths10": "deaths at 10:00", "lh10": "last hits at 10:00",
              "follow": "checked calls followed"}
    parts = []
    for m in board.metrics:
        if m.recent is None or m.recent_n < MIN_GAMES:
            continue
        unit = "%" if m.key in ("win_rate", "follow") else ""
        sample = f"{m.recent_calls} calls" if m.key == "follow" else f"{m.recent_n} games"
        part = f"{labels[m.key]} {m.recent:g}{unit} ({sample})"
        if m.delta is not None:
            before = f"{m.prior_calls} calls" if m.key == "follow" else f"{m.prior_n} games"
            part += f" vs {m.prior:g}{unit} ({before})"
        parts.append(part)
    text = f"Recorded {board.mode} {board.role} games (recent first) — " + ", ".join(parts) + "."
    drill = board.drill
    if drill:
        if drill.key == "deaths10":
            goal = "at most one death" if drill.target == 1 else f"at most {drill.target} deaths"
            action = f"check the minimap before stepping past the wave and aim for {goal}"
        else:
            action = f"time the final hit on each creep and aim for {drill.target} last hits"
        text += f" If still laning without another practice goal, {action} by 10:00."
    return text
