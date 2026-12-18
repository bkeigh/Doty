"""The coaching scoreboard never fills gaps with zeros or compares different queues and roles."""

from copy import deepcopy

from doty.knowledge import games, progress
from doty.review import Review


def game(i, deaths=0, **kw):
    row = {"key": str(i), "when": i, "source": "doty", "mode": "normal", "role": "core", "won": i % 2 == 0,
           "duration": 1800, "recorded_from": -20, "kda": [3, deaths, 4], "lh10": 30 + i,
           "deaths": [{"clock": 100 * n} for n in range(1, deaths + 1)]}
    return {**row, **kw}


def metrics(board):
    return {m.key: m for m in board.metrics}


def test_legacy_turbo_games_have_a_specific_goal_and_never_borrow_public_or_support_history():
    rows = [game(i, n, mode="turbo") for i, n in enumerate((3, 4, 0))]
    rows += [game(3, role="support", mode="turbo"), game(4), game(5, role=""),
             game(6, mode="turbo", source="opendota"), game(7, won=None), game(8, demo=True)]
    original = deepcopy(rows)
    board = progress.scoreboard(rows[::-1], "turbo", "core")
    assert (board.total, board.recent_n, board.prior_n) == (3, 3, 0)
    early = metrics(board)["deaths10"]
    assert early.recent == 2.3 and early.prior is None and early.delta is None and not early.higher_is_better
    assert board.drill == progress.Drill("deaths10", 2, 3, 3)
    text = progress.coach_text(board)
    assert "turbo core" in text and "at most 2 deaths by 10:00" in text and " vs " not in text
    latest = progress.scoreboard(rows)
    assert (latest.mode, latest.role, latest.total) == ("normal", "core", 1)
    assert not progress.coach_text(latest)
    assert rows == original


def test_windows_are_equal_consecutive_and_deduplicated():
    rows = [game(i, won=i > 4) for i in range(9)]
    board = progress.scoreboard([rows[2], *reversed(rows)])
    assert (board.total, board.recent_n, board.prior_n) == (9, 4, 4)
    win = metrics(board)["win_rate"]
    assert win.recent == 100 and win.prior == 0 and win.delta == 100 and win.higher_is_better
    assert board.drill == progress.Drill("lh10", 37, 4, 36.5)
    assert "100% (4 games) vs 0% (4 games)" in progress.coach_text(board)
    many = progress.scoreboard([game(i) for i in range(24)])
    assert (many.total, many.recent_n, many.prior_n) == (24, 10, 10)
    assert metrics(many)["lh10"].prior == 38.5


def test_metrics_keep_their_own_sample_sizes_in_the_same_windows():
    rows = [game(i, deaths=2) for i in range(6)]
    rows[3].update(lh10=None, deaths10=None)  # explicit missing checkpoint never falls back to event counts
    rows[4].update(kda=[1, 9, 2])  # event list cannot explain the final K/D/A
    rows[5].update(deaths10=0, lh10=0)
    board = progress.scoreboard(rows)
    early, hits = metrics(board)["deaths10"], metrics(board)["lh10"]
    assert early.recent == 0 and early.recent_n == 1 and early.prior_n == 3 and early.delta is None
    assert hits.recent == 17 and hits.recent_n == 2 and hits.delta is None
    assert board.drill is None and "last hits" not in progress.coach_text(board)


def test_support_doesnt_get_a_farming_drill_and_follow_counts_calls_not_percentages():
    rows = [game(i, role="support", calls={"n": 2, "followed": 1}) for i in range(6)]
    rows[-1]["calls"] = {"n": 6, "followed": 6}
    board = progress.scoreboard(rows)
    assert "lh10" not in metrics(board) and board.drill is None
    follow = metrics(board)["follow"]
    assert (follow.recent, follow.prior, follow.delta) == (80, 50, 30)
    assert (follow.recent_calls, follow.prior_calls) == (10, 6)
    assert "80% (10 calls) vs 50% (6 calls)" in progress.coach_text(board)
    rows[-1]["calls"] = {"n": 2, "followed": 3}
    assert metrics(progress.scoreboard(rows))["follow"].delta is None


def test_invalid_data_remains_unknown_and_does_not_trigger_coaching():
    bad = [None, {}, game(1, recorded_from=65), game(2, won=1), game(3, mode=None), game(4, when=None),
           game(5, role=[]), game(6, duration=599), game(7, source="opendota"), game(8, custom_game=True)]
    board = progress.scoreboard(bad)
    assert board.total == 0 and not board.metrics and not progress.coach_text(board)
    rows = [game(i, lh10=v, deaths=1, calls={"n": v, "followed": 0}) for i, v in enumerate((False, "bad", -1))]
    rows[0]["deaths"] = [{"clock": None}]
    rows[1]["deaths"] = [None]
    rows[2]["deaths"] = []
    board = progress.scoreboard(rows)
    assert all(m.recent is None for m in board.metrics if m.key != "win_rate")
    assert board.drill is None


def test_book_retains_actual_scoreboard_over_events_without_duplicating_a_recovery(tmp_path):
    review = Review(match_id="777", hero_id=1, won=True, role="core", duration=1900, recorded_from=-10,
                    minutes=[{"clock": 601, "deaths": 3}], kda=(5, 4, 8), lh_10=51)
    row = games.entry_from_review(review)
    assert row["deaths10"] == 3
    path = tmp_path / "games.json"
    games.add([row, row], path, ["777", "777"])
    board = progress.scoreboard(games.Book(path).games())
    assert board.total == 1 and metrics(board)["deaths10"].recent == 3
    review.minutes = [{"clock": 620, "deaths": 5}]
    assert games.entry_from_review(review)["deaths10"] is None
