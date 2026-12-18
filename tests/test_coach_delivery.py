"""A controlled stream lets game data change between tokens without timers, sleeps or a provider."""

import pytest

from doty.advice import AdviceBus
from doty.coach import Coach
from doty.coach.backends import Backend
from doty.config import CoachConfig
from doty.knowledge.constants import Knowledge
from doty.state import HERO_SELECTION, GameStateStore

from .conftest import Recorder
from .test_game_sense import _feed


class Stream(Backend):
    async def stream(self, *args):
        for chunk in self.chunks:
            if callable(chunk):
                chunk()
            else:
                yield chunk


@pytest.fixture
def game():
    store, bus, rec = GameStateStore(), AdviceBus(), Recorder()
    _feed(store, 1, gold=300, tp=False)
    coach = Coach(CoachConfig(use_screenshot=False, match_plan=False), store, bus, Knowledge())
    coach.backend = Stream()
    bus.subscribe(rec)
    return coach, rec


def _heard(rec):
    return [line.text for line in rec.items if line.speak]


@pytest.mark.parametrize("kind", ["now", "question", "death", "start", "plan"])
async def test_the_last_sentence_is_spoken_before_the_hidden_tail_finishes(game, kind, monkeypatch):
    coach, rec = game
    checked = []
    check = coach._bad_sentence

    def record(text, *args):
        checked.append(text)
        return check(text, *args)

    monkeypatch.setattr(coach, "_bad_sentence", record)
    heard_before_tail = []
    line = "Farm your side until the next wave."
    coach.backend.chunks = [line + "\nTRIG", "GER:", lambda: heard_before_tail.extend(_heard(rec)),
                            " hp < 30 =>", " Get", " back", " now.", "\nDRAW:", " circle", " minimap 4 4"]
    await coach._run(kind, visible=True)
    assert heard_before_tail == _heard(rec) == [line]
    assert checked == [line]
    assert [a.text for a in rec.items if a.display] == ["…", line, line]  # placeholder, partial, final
    assert rec.items[-1].final and [t.say for t in coach.triggers.active] == ["Get back now."]


async def test_an_inline_tag_finishes_an_early_live_tip(game):
    coach, rec = game
    before_tail = []
    coach.backend.chunks = ["SAY: Back off to your tower. TRIGGER:", lambda: before_tail.extend(_heard(rec)),
                            " hp < 30 => Get back now."]
    await coach._run("watch", visible=False)
    assert before_tail == _heard(rec) == ["Back off to your tower."]
    assert [t.say for t in coach.triggers.active] == ["Get back now."]


async def test_ask_can_replay_a_checked_tip_without_cancelling_the_pending_call(game):
    coach, rec = game
    coach.backend.chunks = ["SAY: Walk back to your tower.\nTRIGGER:", lambda: coach._ask_on_loop("now"),
                            " hp < 30 => Get back now."]
    coach._launch("watch", visible=False)
    original = coach._inflight[2]
    await original
    assert coach._inflight[2] is original and not original.cancelled()
    assert _heard(rec) == ["Walk back to your tower."] * 2
    assert rec.items[-1].asked
    assert [t.say for t in coach.triggers.active] == ["Get back now."]


async def test_replaying_a_long_answer_keeps_the_same_speech_budget(game):
    coach, rec = game
    first = "Back off and farm your own side until your team groups."
    answer = first + " Wait for the next wave and meet the team behind your tower before you move out."
    coach.backend.chunks = [answer]
    await coach._run("now", visible=True)
    coach._ask_on_loop("now")
    await coach._inflight[2]
    assert _heard(rec) == [first, first]
    assert [a.text for a in rec.items if a.display and a.final] == [answer, answer]


async def test_a_decimal_is_not_spoken_in_half_or_twice(game):
    coach, rec = game
    heard = []
    coach.backend.chunks = ["Wait 2.", "5 seconds. ", lambda: heard.extend(_heard(rec)), "Then go."]
    await coach._run("now", visible=True)
    assert heard == ["Wait 2.5 seconds."]
    assert _heard(rec) == ["Wait 2.5 seconds.", "Then go."]


@pytest.mark.parametrize("tail", ["", "\nTRIGGER: hp < 30 => Back off now."])
async def test_live_tip_checks_current_items_before_first_speech_or_final_card(game, tail):
    coach, rec = game
    coach.backend.chunks = ["SAY: Buy a TP", lambda: _feed(coach.store, 2, tp=True), " scroll." + tail]
    await coach._run("watch", visible=False)
    assert not rec.items and coach.cached is None


async def test_visible_reply_uses_fresh_facts_for_each_new_sentence(game):
    coach, rec = game
    coach.backend.chunks = ["Stay near your tower. ", "Buy a TP", lambda: _feed(coach.store, 2, tp=True),
                            " scroll. ", "Keep farming."]
    await coach._run("now", visible=True)
    assert _heard(rec) == ["Stay near your tower.", "Keep farming."]
    assert rec.items[-1].text == "Stay near your tower. Keep farming."


@pytest.mark.parametrize("reply,change", [
    ("Buy a TP scroll.", {"tp": True}),
    ("Farm the bottom lane.", {"tp": False, "pos": (5000, 5000)}),
    ("Keep farming.", {"tp": False, "hp": 500}),
])
async def test_ask_discards_stale_cache_even_within_one_game_second(game, reply, change):
    coach, rec = game
    coach.backend.chunks = ["QUIET: " + reply]
    await coach._run("watch", visible=False)
    assert coach.cached.text == reply
    rec.items.clear()
    _feed(coach.store, 2, clock=601, gold=300, **change)
    coach.backend.chunks = ["Group with your team."]
    coach._ask_on_loop("now")
    await coach._inflight[2]
    assert _heard(rec) == ["Group with your team."]
    assert all(a.text != reply for a in rec.items)


@pytest.mark.parametrize("kind", ["watch", "question"])
async def test_new_match_drops_inflight_speech_and_hidden_commands(game, kind):
    coach, rec = game
    coach.backend.chunks = [lambda: _feed(coach.store, 2, clock=30),
                            ("SAY: " if kind == "watch" else "") + "Push mid.\nTRIGGER: hp < 30 => Back off."]
    await coach._run(kind, visible=kind == "question", question="Where?")
    assert not _heard(rec) and not coach.triggers.active and not coach.history
    assert coach.cached is None and all("Push" not in a.text for a in rec.items)


async def test_old_draft_suggestions_do_not_arrive_during_play(game):
    coach, rec = game
    coach.store.ingest({"map": {"matchid": "7", "game_state": HERO_SELECTION, "clock_time": -60}})
    generation = coach.store.generation
    coach.backend.chunks = [lambda: _feed(coach.store, 2, clock=0),
                            "SAY: Pick Lion.\nDRAFT: you=radiant | radiant=Lion | dire=Axe"]
    await coach._run("draft", visible=False)
    assert coach.store.generation == generation
    assert not rec.items and "draft" not in coach.store.memory
