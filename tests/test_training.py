"""Exercise the actual rules, speech, review and book in match order, without user files."""

import pytest

from doty.advice import Advice, AdviceBus, Priority
from doty.coach import practice
from doty.config import Config
from doty.knowledge import cards, games, mode, roles, training
from doty.review import MatchRecorder
from doty.rules import RuleEngine
from doty.rules.focus import Focus
from doty.state import POST_GAME, GameStateStore
from .test_review import feed, payload

CORE = roles.Role(1, "safe", True, True)
SUPPORT = roles.Role(5, "safe", False, True)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(cards, "current_patch", lambda *_: ("7.42a", 1))
    p = training.plan("normal", "core", "7.42a", "deaths10", 1, 3)
    path = tmp_path / "games.json"
    assert games.set_practice(p, path)
    return path, p


def play(path, match, deaths=1, *, missing=False, role=CORE, queue="normal", remember=True, restart=False,
         joined=0, muted=False, end_role=None, won=True):
    def init():
        store, bus = GameStateStore(), AdviceBus()
        rec = MatchRecorder(None, path.parent / "reviews")
        rec.remember_games = remember
        rec.games_book, rec.focus_history = path, path.with_name("focus.json")
        engine = RuleEngine(store, bus, Config().rules, rules=[Focus(rec.focus_history)])
        bus.subscribe(lambda a: training.voice_start(store, a, False) if a.speak and not muted else None)
        return store, rec, engine

    store, rec, engine = init()
    calls = []
    for clock in (joined, 155, 270, 285, 286, 295, 435, 455, 600, 601, 700):
        if restart and clock == 295:
            rec.finish()
            store, rec, engine = init()
        raw = payload(clock, match=str(match), deaths=deaths, lh=41)
        if missing:
            raw["player"].pop("deaths")
        snap = feed(rec, store, raw)
        store.memory.update(mode=mode.Mode(queue, "setting"), role=end_role if end_role and clock > 440 else role)
        calls.extend(engine.on_snapshot(snap))
    feed(rec, store, payload(820, match=str(match), state=POST_GAME, win="radiant" if won else "dire"))
    return rec.last_review, [a for a in calls if a.key.startswith("training_")]


def test_complete_three_phases_and_return_to_regular_focus(setup):
    path, p = setup
    for i in range(9):
        review, calls = play(path, i + 1, deaths=i % 3, won=i % 3 == 0)
        assert review.training["slot"] == i
        assert review.practice["target"] == 1
        assert review.training["cues"] == len(calls) == (2 if 3 <= i <= 5 else 0)
        assert all(c.check_at_output and c.stale_s == 2 for c in calls)
    book = games.load(path)
    assert not training.next_game(book, p["patch"])
    for block in training.results(book):
        assert (block.n, block.goals, block.wins) == (3, 2, 1)
    assert not play(path, 55)[0].training
    assert "On your own" in practice.block_answer("Did reminders help?", games.Book(path))
    assert not practice.block_answer("Did reminders help my item decision?", games.Book(path))


def test_patch_role_mode_missing_readings_and_late_start_do_not_fill_slots(setup, monkeypatch):
    path, p = setup
    assert not training.next_game(games.load(path), "7.42b")
    for n, options in enumerate([dict(missing=True), dict(role=SUPPORT), dict(queue="turbo"), dict(joined=61),
                                 dict(remember=False), dict(end_role=SUPPORT)], 1):
        play(path, n, **options)
    assert training.next_game(games.load(path), p["patch"])["slot"] == 0
    monkeypatch.setattr(cards, "current_patch", lambda *_: ("7.42b", 1))
    assert not play(path, 10)[0].training


def test_restart_never_duplicates_a_cue_and_muted_games_stay_in_denominator(setup):
    path, p = setup
    for i in range(3):
        play(path, i+1)
    review, calls = play(path, 11, restart=True)
    assert [a.key for a in calls] == ["training_285", "training_435"]
    assert review.training["cues"] == 2
    play(path, 12, muted=True)
    row = training.results(games.load(path))[1]
    assert (row.n, row.offers, row.cues) == (2, 4, 2)


def test_ending_practice_or_fighting_invalidates_queued_cue(setup):
    path, p = setup
    store = GameStateStore()
    store.ingest(payload(285), received_t=1000)
    a = training.next_game(games.load(path), p["patch"])
    a.update(slot=3, assigned=True)
    store.memory.update(role=CORE, mode=mode.Mode("normal", "setting"), training=a)
    assert training.can_prompt(store, a, 285)
    store.memory["fight_t"] = 999
    assert not training.can_prompt(store, a, 285)
    store.memory.pop("fight_t")
    training.voice_start(store, Advice("Retreat", Priority.CRITICAL), True)
    training.voice_start(store, Advice("Answer", asked=True), True)
    assert a["voices"] == a["interruptions"] == 1
    games.set_practice(None, path)
    assert not training.can_prompt(store, a, 285)
    assert not training.save_state(a, True)
    assert games.delete(path) and not games.load(path).get("training")


def test_safety_call_and_voice_output_veto(monkeypatch, tmp_path):
    from .test_voice import make_voice, FakeKokoro, FakeElevenLabs
    fake = FakeElevenLabs()
    v, player = make_voice(fake, tmp_path, monkeypatch, key=None, kokoro=FakeKokoro(delay=0.03))
    started = []
    v.on_output = lambda a, cut: started.append(a.text)
    try:
        v.on_advice(Advice("Skip", check_at_output=True, recheck=lambda: False))
        assert v.wait_idle(10)
        assert not player.audio and not started
        v.on_advice(Advice("Leave", Priority.CRITICAL, "survival"))
        assert v.wait_idle(10)
        assert player.audio and started == ["Leave"]
    finally:
        v.stop(join=3)
        fake.close()


def test_only_valid_plans_and_slots_are_used(setup):
    path, p = setup
    assert not training.valid(dict(p, size=True))
    assert not training.valid(dict(p, role="support", key="lh10"))
    assert not training.valid(dict(p, target=-1))
    assert not training.valid(dict(p, patch="?"))
    assert training.interval(0, 0) is None
    assert training.interval(3, 3) == (44, 100)
    assert training.interval(0, 3) == (0, 56)
    assert training.interval(5, 10) == (24, 76)
    play(path, 1)
    b = games.load(path)
    row = b["games"][0]
    b["games"].extend([row, dict(row, key="bad", training=dict(row["training"], slot=7)),
                       dict(row, key="stale", training=dict(row["training"], slot=1, patch="7.42"))])
    assert training.results(b)[0].n == 1


def test_farm_blocks_and_nonverbal_goals(setup):
    path, _ = setup
    assert games.set_practice(training.plan("turbo", "core", "7.42a", "lh10", 40, 5), path)
    r, calls = play(path, 1, queue="turbo")
    assert r.training["target"] == 40 and r.training["key"] == "lh10"
    assert not calls and training.results(games.load(path))[0].goals == 1
    assert "Baseline" in practice.block_answer("How is my practice going?", games.Book(path))


def test_resume_after_lane_restores_observed_role_and_mode_without_forcing_new_game(setup):
    path, _ = setup
    p = training.plan("turbo", "core", "7.42a", "deaths10", 2, 3, cue="trade")
    games.set_practice(p, path)
    for i in range(3):
        play(path, i+1, queue="turbo")

    def watch(seconds):
        rec = MatchRecorder(None, path.parent / "reviews")
        rec.games_book, rec.focus_history = path, path.with_name("focus.json")
        store = GameStateStore()
        engine = RuleEngine(store, AdviceBus(), Config().rules, rules=[Focus(rec.focus_history)])
        spoken = []
        for clock in seconds:
            raw = payload(clock, match="2222", pos=(0, 0), lh=30)
            if clock == 160:
                raw["player"]["xpm"] = 900
            snap = feed(rec, store, raw)
            mode.observe(snap, store)
            roles.observe(snap, store, None)
            spoken.extend(engine.on_snapshot(snap))
        assert store.memory["role"].sure and store.memory["role"].position == 2
        assert store.memory["mode"].turbo
        assert [a.text for a in spoken if a.key.startswith("training_")] == [training.instruction(p)]
        return rec, store

    rec, _ = watch(range(0, 375))
    rec.finish()
    rec, store = watch([380, 435, 600, 601])
    feed(rec, store, payload(810, match="2222", state=POST_GAME, win="radiant"))
    assert training.results(games.load(path))[1].n == 1
    s = store.ingest(payload(0, match="3333"), received_t=2000.0)
    assert not mode.observe(s, store).turbo
    assert not store.memory.get("role")
