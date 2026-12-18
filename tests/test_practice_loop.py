"""Match-to-match coaching uses the numbers actually seen, sorted by mode and role."""

from doty.advice import AdviceBus
from doty.coach.prompts import state_summary
from doty.config import Config
from doty.knowledge import focus, games, roles
from doty.review import MatchRecorder, Review, review_prompt
from doty.rules import RuleEngine
from doty.rules.focus import Focus
from doty.state import IN_PROGRESS, POST_GAME, GameStateStore

from .test_review import feed, payload


SUPPORT = roles.Role(5, "safe", False, True)
CORE = roles.Role(1, "safe", True, True)


def _recorder(tmp_path):
    rec = MatchRecorder(None, out_dir=tmp_path / "reviews")
    rec.focus_history = tmp_path / "focus.json"
    rec.games_book = tmp_path / "games.json"
    return rec


def _play(tmp_path, match, deaths):
    """Rules, review, app history and the AI's input, in the same order as the live app."""
    rec, store, bus = _recorder(tmp_path), GameStateStore(), AdviceBus()
    engine = RuleEngine(store, bus, Config().rules, rules=[Focus(rec.focus_history)])
    lines, prompt = [], {}
    bus.subscribe(lines.append)
    for clock in (0, 1, 119, 200, 400, 500, 600, 601, 602, 720):
        raw = payload(clock, match=match, deaths=min(deaths, clock // 120))
        if clock == 600:
            del raw["player"]["deaths"]  # the checkpoint arrives one payload later
        snap = feed(rec, store, raw)
        store.memory["role"] = SUPPORT
        engine.on_snapshot(snap)
        prompt[clock] = state_summary(snap, store, None, []).get("practice_focus")
    feed(rec, store, payload(900, match=match, state=POST_GAME, win="dire", deaths=deaths))
    return rec.last_review, lines, prompt


def test_three_measured_matches_turn_into_a_goal_and_a_verified_result(tmp_path):
    for i, deaths in enumerate((2, 3, 2)):
        review, lines, _ = _play(tmp_path, str(i + 1), deaths)
        assert all("At most" not in line.text for line in lines)
    assert review.focus[0].startswith("Next: At most one death by 10:00. Last 3: 2, 3, 2.")
    review, lines, prompt = _play(tmp_path, "4", 1)
    assert [a.key for a in lines] == ["focus_start", "focus_deaths_600"]
    assert lines[0].text == "At most one death by 10:00. Check the minimap. If enemies are missing, step back."
    assert "one fewer death" in lines[0].why
    assert "at most 1, now 0" in prompt[1] and "now 1" in prompt[500] and prompt[600] is None
    assert not lines[1].speak and "Hit" in lines[1].text
    assert review.practice["hit"] and review.practice["trend"] == [2, 3, 2, 1]
    assert "Deaths by 10:00 — 1 (target 1)" in review_prompt(review)
    assert games.games(tmp_path / "games.json")[-1]["focus"] == {"key": "deaths10", "hit": True}


def test_death_drill_needs_repeat_evidence_and_follows_the_players_settings():
    def games_with(*values, mode="normal", role="core"):
        return [{"results": {"deaths10": [n, 1]}, "mode": mode, "role": role} for n in values]

    history = games_with(4, 4) + games_with(5, 6, 7, mode="turbo") + games_with(3, 3, 3, role="support")
    assert focus.choose(history, role=CORE).key != "deaths10"
    assert focus.choose(games_with(0, 1, 9), role=CORE).key != "deaths10"
    assert focus.choose(history, role=SUPPORT, topics_off={"deaths"}).key != "deaths10"
    choice = focus.choose(history, role=SUPPORT)
    assert choice.key == "deaths10" and choice.recent == (3, 3, 3)
    assert focus.TOPICS[choice.key].target({"recent": choice.recent}).value == 2
    assert focus.choose([], level="pro", role=SUPPORT, mode="turbo") is None


def test_only_complete_matches_and_real_checkpoint_numbers_can_train_the_goal(tmp_path):
    rec = _recorder(tmp_path)
    for i, (first, win, custom) in enumerate(((0, "none", ""), (500, "dire", ""), (0, "dire", "arcade"))):
        store = GameStateStore()
        for clock in (first, 600, 800):
            raw = payload(clock, match=str(10 + i), state=POST_GAME if clock == 800 else IN_PROGRESS,
                          win=win if clock == 800 else "none")
            raw["map"]["customgamename"] = custom
            feed(rec, store, raw)
    assert not rec.focus_history.exists()
    store = GameStateStore()
    feed(rec, store, payload(0, match="20"))
    missing = payload(600, match="20")
    del missing["player"]["deaths"]
    del missing["player"]["last_hits"]
    feed(rec, store, missing)
    feed(rec, store, payload(615, match="20", deaths=2, lh=30))
    feed(rec, store, payload(800, match="20", state=POST_GAME, win="dire", deaths=2, lh=32))
    [entry] = focus.load_history(rec.focus_history)
    assert "deaths10" not in entry["results"] and rec.last_review.lh_10 is None


def test_goal_survives_restart_and_uses_announced_number_even_if_the_card_changes(tmp_path):
    rec, store = _recorder(tmp_path), GameStateStore()
    feed(rec, store, payload(0))
    plan = {"key": "lh10", "mode": "normal", "target": 31, "source": "card_up"}
    store.memory.update(role=CORE, focus="lh10", focus_plan=plan)
    snap = feed(rec, store, payload(300, lh=15))
    assert "16 left in 5:00" in state_summary(snap, store, None, [])["practice_focus"]
    assert not focus.live_goal(plan, snap, "normal", SUPPORT) and not focus.live_goal(plan, snap, "turbo", CORE)
    rec.finish()
    rec, store = _recorder(tmp_path), GameStateStore()
    feed(rec, store, payload(301, lh=15))
    assert store.memory["focus_plan"] == plan and store.memory["focus_said"]
    store.memory["role"] = CORE
    feed(rec, store, payload(600, lh=32))
    feed(rec, store, payload(800, state=POST_GAME, win="radiant", lh=40))
    result = rec.last_review.practice
    assert result["value"] == 32 and result["target"] == 31 and result["hit"]


def test_item_time_is_tied_to_the_actual_plan_and_ignores_a_skipped_item():
    ctx = {"role": CORE, "card": {"timings": [{"item": "bfury", "target_s": 900}]}, "plan": {}}
    review = Review(duration=2000, purchases=[("item_blink", 720)])
    assert "key_item" not in focus.grade(review, ctx)
    ctx["plan"] = {"key": "key_item", "item": "item_blink", "target": 0, "at": 750}
    assert focus.grade(review, ctx)["key_item"] == [-30, 0]
    ctx["skipped"] = {"item_blink"}
    assert "key_item" not in focus.grade(review, ctx)


def test_buyback_savings_are_not_an_unspent_gold_mistake(tmp_path):
    rec, store = _recorder(tmp_path), GameStateStore()
    feed(rec, store, payload(0))
    for clock, dead in ((2000, False), (2001, True)):
        raw = payload(clock, gold=2400, deaths=int(dead), alive=not dead)
        raw["hero"].update(buyback_cost=1700, buyback_cooldown=0)
        feed(rec, store, raw)
    feed(rec, store, payload(2200, state=POST_GAME, win="dire", deaths=1))
    [death] = rec.last_review.deaths
    assert death.unspent_gold == 700 and "unspent_gold" not in death.causes
    assert focus.load_history(rec.focus_history)[0]["results"]["deaths_with_gold"] == [0, 0]
    assert "1,700 reserved for buyback" in review_prompt(rec.last_review)


def test_ai_uses_distinct_games_for_a_recurring_window_and_labels_turbo_last_hits_correctly():
    def game(deaths):
        return {"mode": "turbo", "source": "doty", "role": "support", "duration": 900, "lh10": 10,
                "kda": [0, len(deaths), 0], "deaths": [{"clock": clock} for clock in deaths]}

    rows = [game([300, 320, 340]), game([]), game([])]
    assert "escape options" not in games.profile_text(rows, "turbo")
    rows.extend([game([301]), game([330]), dict(game([320]), recorded_from=300)])
    text = games.profile_text(rows, "turbo")
    assert "3 of the last 5 observed games" in text and "between 4:00 and 6:00" in text
    assert "last hits at 10:00" in text and "last hits at 5:00" not in text
