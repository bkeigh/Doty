"""Follow-through (follow.py): which calls are judged, whether the player did them, and what came next."""

from doty import follow
from doty.advice import Advice, Priority
from doty.knowledge import games
from doty.review import MatchRecorder, follow_summary, focus_points, review_prompt
from doty.state import POST_GAME, GameStateStore

from .test_review import _kb, feed, payload

DEEP = (2000, 2000)  # radiant, well past the river


def _with(raw, **slots):
    """A payload with these item slots filled: slot0={"name": ..., "cooldown": ...}."""
    for slot, item in slots.items():
        raw["items"][slot] = {"can_cast": True, "cooldown": 0, "charges": 0, **item}
    return raw


def _game(tmp_path):
    store, rec = GameStateStore(), MatchRecorder(_kb(), out_dir=tmp_path)
    rec.remember_games = False
    return store, rec


def _end(rec, store, clock):
    feed(rec, store, payload(clock, state=POST_GAME, win="dire"))
    return rec.last_review


def test_rules_say_what_they_ask_and_the_coach_is_read_from_its_words():
    kb = _kb()
    assert follow.ask_for(Advice("Low HP", ask="retreat")) == [("retreat", "")]
    assert follow.ask_for(Advice("Blink is ready", ask="use:item_blink")) == [("use", "item_blink")]
    assert follow.ask_for(Advice("Roshan is up", category="timer")) == []

    def coach(text, category="coach"):
        return follow.ask_for(Advice(text, Priority.HIGH, category, source="coach"), kb)

    assert coach("Back off now, their ultimates are up") == [("retreat", "")]
    assert coach("Don't back off yet, they're both low") == []
    assert coach("Buy Blink Dagger next") == [("buy", "item_blink")]
    assert coach("Buy a TP scroll before you go") == [("buy", "item_tpscroll")]
    assert coach("Blink Dagger now on the support") == [("use", "item_blink")]
    assert coach("Blink Dagger is done, look for kills") == []  # (no use word: not a call to press it)
    # a prepared call naming an item is a call to use it ("Blink" is Blink Dagger: knowledge ITEM_ALIASES)
    assert coach("Blink in when two are dead", category="trigger") == [("use", "item_blink")]
    assert coach("Back off now", category="watching") == []  # (the coach's quiet notes aren't calls)


def test_a_retreat_followed_and_one_ignored_before_a_death(tmp_path):
    store, rec = _game(tmp_path)
    feed(rec, store, payload(100, pos=DEEP))
    rec.on_advice(Advice("Low HP and dropping — back off", Priority.CRITICAL, "survival", ask="retreat"))
    rec.on_advice(Advice("Low HP and dropping — back off", Priority.CRITICAL, "survival", ask="retreat"))  # once
    feed(rec, store, payload(103, pos=(1600, 1600)))
    feed(rec, store, payload(106, pos=(1300, 1300)))  # ~1,000 units closer to home: followed
    feed(rec, store, payload(200, pos=DEEP))
    rec.on_advice(Advice("Deep on their side — head back", Priority.NORMAL, "survival", ask="retreat"))
    feed(rec, store, payload(204, pos=(2100, 2000)))  # stays
    feed(rec, store, payload(210, pos=(2100, 2000), alive=False, deaths=1, hp=0))
    review = _end(rec, store, 230)

    assert [(c["clock"], c["kind"], c["followed"]) for c in review.calls] == [(100, "retreat", True),
                                                                              (200, "retreat", False)]
    s = follow_summary(review)
    assert (s["calls"], s["followed"], s["died"], s["by"]) == (2, 1, 1, {"retreat": [2, 1]})
    assert s["costly"][0][1] == 210
    assert focus_points(review)[0].startswith(
        'Your death came soon after a call you didn\'t follow ("Deep on their side — head back")')
    assert "followed 1 of 2 (retreat 1 of 2)" in review_prompt(review)


def test_a_save_item_pressed_a_skill_point_spent_and_a_tp_bought(tmp_path):
    store, rec = _game(tmp_path)
    blink = {"name": "item_blink"}
    feed(rec, store, _with(payload(300, tp=False), slot0=blink))
    rec.on_advice(Advice("Blink Dagger is ready: use it", Priority.CRITICAL, "survival", ask="use:item_blink"))
    rec.on_advice(Advice("No TP scroll — buy one", ask="buy:item_tpscroll"))
    feed(rec, store, _with(payload(302, tp=False), slot0={**blink, "cooldown": 14}))  # pressed
    feed(rec, store, _with(payload(330, tp=True), slot0={**blink, "cooldown": 0}))  # TP arrived
    # a use call while the item is on cooldown isn't judged: there was nothing to press
    feed(rec, store, _with(payload(400), slot0={**blink, "cooldown": 9}))
    rec.on_advice(Advice("Blink Dagger is ready: use it", Priority.CRITICAL, "survival", ask="use:item_blink"))
    feed(rec, store, _with(payload(410), slot0=blink))
    review = _end(rec, store, 500)

    assert [(c["kind"], c["item"], c["followed"]) for c in review.calls] == [
        ("use", "item_blink", True), ("buy", "item_tpscroll", True)]


def test_a_tp_not_bought_before_a_death_without_one(tmp_path):
    store, rec = _game(tmp_path)
    feed(rec, store, payload(300, tp=False))
    rec.on_advice(Advice("No TP scroll — buy one", ask="buy:item_tpscroll"))
    for clock in range(310, 390, 10):
        feed(rec, store, payload(clock, tp=False))
    feed(rec, store, payload(400, tp=False, alive=False, deaths=1, hp=0, pos=DEEP))
    review = _end(rec, store, 420)
    assert review.calls[0]["followed"] is False
    assert follow_summary(review)["died"] == 1


def test_a_call_still_being_watched_when_the_game_ends_is_not_judged(tmp_path):
    store, rec = _game(tmp_path)
    feed(rec, store, payload(100, pos=DEEP))
    rec.on_advice(Advice("Back off", ask="retreat"))
    review = _end(rec, store, 103)
    assert review.calls == []


def test_your_games_keep_the_calls_and_read_a_habit_from_them():
    def game(when, n, followed, died):
        return {"when": when, "source": "doty", "mode": "normal", "recorded_from": 0, "kda": [0, died, 0],
                "deaths": [], "calls": {"n": n, "followed": followed, "died": died}}

    played = [game(i, 4, 1, 2) for i in range(10)] + [game(100 + i, 4, 3, 0) for i in range(10)]
    found = {h["key"]: h for h in games.habits(played, "normal")}
    assert found["follow"]["rate"] == 75.0 and found["follow"]["before"] == 25.0
    assert found["follow"]["trend"] == "better"
    assert found["ignored_died"]["rate"] == 0.0 and found["ignored_died"]["trend"] == "better"
    text = games.profile_text(played, "normal")
    assert "- Followed 75.0% of Doty's calls (back off, use an item, buy, skill) (was 25.0%, better)." in text
