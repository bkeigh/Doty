"""The player's Profile, a spoken answer and the next match brief use one cohort."""

import time
from types import SimpleNamespace

from doty.advice import AdviceBus
from doty.coach import Coach, practice
from doty.config import CoachConfig
from doty.knowledge import roles
from doty.state import GameStateStore

from .test_app_ui import qapp  # noqa: F401
from .test_game_sense import _feed
from .test_progress import game


def _book():
    rows = [game(i, d, won=i == 2) for i, d in enumerate((3, 4, 0))]
    return SimpleNamespace(games=lambda: rows)


def test_asking_about_progress_locally_between_matches():
    store, bus, lines = GameStateStore(), AdviceBus(), []
    coach = Coach(CoachConfig(enabled=False), store, bus)
    bus.subscribe(lines.append)
    coach.games = _book()
    coach._question_on_loop("Am I getting better?", None)
    assert lines[-1].asked and "1 of your last 3 normal core" in lines[-1].text
    assert "baseline" in lines[-1].text and "at most 2 deaths" in lines[-1].text
    assert coach.spend["looks"] == 0
    assert practice.is_question("What should I practice next?")
    assert not practice.is_question("What should I practice against Pudge?")
    assert "Remember your games" in practice.answer(None, None, {})
    coach.games.games().extend(game(i, 1, won=True) for i in range(3, 6))
    coach._question_on_loop("What's my progress?", None)
    assert "3 of your last 3" in lines[-1].text and "versus 1 of 3" in lines[-1].text


def test_brief_waits_for_role_and_live_goal_overrides_historical_drill():
    store = GameStateStore()
    coach = Coach(CoachConfig(), store, AdviceBus())
    coach.games = _book()
    snap = _feed(store, time.perf_counter(), clock=275, lh=15)
    store.memory["role"] = roles.Role(0, "", True, False)
    assert "Recorded normal core" not in coach._your_games(snap)
    store.memory["role"] = roles.Role(2, "mid", True, True)
    assert "Recorded normal core" in coach._your_games(snap)
    store.memory["focus_plan"] = {"key": "lh10", "target": 46, "mode": "normal"}
    answer = practice.answer(coach.games, snap, store.memory)
    assert "46" in answer and "2 deaths" not in answer


def test_local_profile_handles_supports_narrow_layout_and_opt_out(qapp):
    from doty.ui.profile_page import ProgressCard

    card = ProgressCard()
    card.book = _book()
    card.book.games().insert(0, game(-1, 1, role="support", when=0))
    card.resize(980, 325)
    card.refresh()
    qapp.processEvents()
    assert card.choice.count() == 2 and card.board.role == "core"
    assert "2 deaths" in card.drill.text() and "WON" in card.tiles[0][3].text()
    card.resize(640, 420)
    card.choice.setCurrentIndex(1)
    qapp.processEvents()
    assert card.board.role == "support" and card._layout == (3, 2)
    assert not card.drill.isVisible() and card.tiles[-1][0].isHidden()
    card.refresh(False)
    assert card.isHidden() and not card.board.total
    card.close()
