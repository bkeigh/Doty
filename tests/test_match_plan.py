"""The match plan (coach/match_plan.py): its grammar, its milestones, when it's written, and the coach using it."""

import asyncio
import json

import pytest
from aiohttp.test_utils import TestServer

from doty.advice import AdviceBus
from doty.coach import Coach
from doty.coach import match_plan as planlib
from doty.config import CoachConfig
from doty.knowledge import mode as game_mode
from doty.knowledge.constants import Knowledge
from doty.sim import ScriptedMatch
from doty.state import GameStateStore

from .conftest import TOKEN, Recorder
from .fake_anthropic import FakeAnthropic

ITEMS = {"item_silver_edge": "Silver Edge", "item_black_king_bar": "Black King Bar", "item_bfury": "Battle Fury"}


def key(name):
    k = name.lower().replace(" ", "_")
    k = k if k.startswith("item_") else f"item_{k}"
    return k if k in ITEMS else None


def label(k):
    return ITEMS[k]


# the grammar -------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("raw,kind,value,text", [
    ("item_silver_edge by 14:00", "item", 0, "Silver Edge by 14:00"),
    ("Silver Edge by 14:00", "item", 0, "Silver Edge by 14:00"),
    ("level 12 by 15:30", "level", 12, "Level 12 by 15:30"),
    ("last_hits 90 by 14:00", "last_hits", 90, "90 last hits by 14:00"),
    ("90 last hits by 14:00", "last_hits", 90, "90 last hits by 14:00"),
    ("deaths 1 by 15:00", "deaths", 1, "At most 1 death by 15:00"),
    ("deaths 0 by 15:00", "deaths", 0, "No deaths by 15:00"),
    ("at most 2 deaths by 18:00", "deaths", 2, "At most 2 deaths by 18:00"),
])
def test_milestones_in_the_grammar(raw, kind, value, text):
    m = planlib.parse_milestone(raw, 600, key, label)
    assert m is not None and (m.kind, m.value, m.label) == (kind, value, text)


@pytest.mark.parametrize("raw", [
    "level 6 by 7:00",  # in the past
    "item_silver_edge by 10:10",  # too soon to work towards
    "item_silver_edge by 45:00",  # not this phase's
    "farm well by 14:00",  # not an item, not a number
    "item_made_up by 14:00",  # an item Doty doesn't know
    "win the game",  # no time
    42,
])
def test_milestones_outside_it_are_dropped(raw):
    assert planlib.parse_milestone(raw, 600, key, label) is None


def test_a_milestone_is_made_missed_or_held():
    item = planlib.parse_milestone("item_silver_edge by 14:00", 600, key, label)
    assert item.check(set(), 10, 50, 0, 700) == ""
    assert item.check({"item_silver_edge"}, 10, 50, 0, 760) == "done" and item.at == 760
    assert item.check(set(), 10, 50, 0, 900) == ""  # (settled once)
    late = planlib.parse_milestone("last_hits 90 by 14:00", 600, key, label)
    assert late.check(set(), 10, 80, 0, 840) == "missed"
    deaths = planlib.parse_milestone("deaths 1 by 15:00", 600, key, label)
    assert deaths.check(set(), 10, 50, 1, 700) == ""  # one is allowed
    assert deaths.check(set(), 10, 50, 2, 710) == "missed"
    held = planlib.parse_milestone("deaths 1 by 15:00", 600, key, label)
    assert held.check(set(), 10, 50, 1, 900) == "done" and held.status() == "held"


def test_the_reply_is_json_with_or_without_fences():
    assert planlib.parse_reply('```json\n{"win": "fight at 14:00"}\n```') == {"win": "fight at 14:00"}
    assert planlib.parse_reply("Here: {\"goal\": \"farm\"} done") == {"goal": "farm"}
    assert planlib.parse_reply("no plan today") is None
    assert planlib.parse_reply("{not json}") is None
    assert planlib.clock_of("14:00") == 840 and planlib.clock_of("14") == 840 and planlib.clock_of("") is None
    assert planlib.cut("one two three four", 3) == "one two three…"


# when it's written -------------------------------------------------------------------------------------------------
def test_when_the_plan_is_written():
    k = planlib.Keeper()
    assert k.due(-80) == "the game is starting"
    assert planlib.Keeper().due(1200) == "Doty joined this game at 20:00"
    k.started(-80)
    k.ask("all ten heroes are known now")
    assert k.due(-60) == ""  # (inside the gap: it waits)
    assert k.due(-80 + planlib.MIN_GAP_S) == "all ten heroes are known now"
    k.started(-20)
    assert k.due(300) == ""
    assert k.due(-20 + planlib.EVERY_S).startswith("a regular check")
    turbo = game_mode.Mode("turbo")
    assert k.due(-20 + planlib.EVERY_S // 2, turbo).startswith("a regular check")  # Turbo: twice as often
    k.ask("the player died at 9:51")
    k.ask("the player died at 9:51")  # (asked twice, said once)
    assert k.due(600) == "the player died at 9:51"


def test_the_plan_stops_at_its_limit_and_after_failures():
    k = planlib.Keeper()
    for i in range(planlib.MAX_REVISIONS):
        k.started(i * 100)
    assert k.due(10_000) == ""
    k = planlib.Keeper()
    k.failures = 3
    assert k.due(0) == ""


def test_milestones_settled_ask_for_a_revision_and_the_summary_counts_each_once():
    k = planlib.Keeper()
    first = planlib.Plan(revision=1, milestones=[planlib.parse_milestone("item_silver_edge by 14:00", 600, key, label),
                                                 planlib.parse_milestone("level 12 by 15:00", 600, key, label)])
    k.adopt(first)
    settled = k.check({"item_silver_edge"}, 10, 50, 0, 760)
    assert [m.label for m in settled] == ["Silver Edge by 14:00"]
    assert k.reasons == ["milestone done: Silver Edge by 14:00"]
    second = planlib.Plan(revision=2, milestones=[first.milestones[1]])
    k.adopt(second)
    summary = k.summary()
    assert summary["revisions"] == 2
    assert {m["label"]: m["state"] for m in summary["milestones"]} == {"Silver Edge by 14:00": "done",
                                                                      "Level 12 by 15:00": "open"}


# the coach ---------------------------------------------------------------------------------------------------------
PLAN = {
    "win": "Win fights at your Silver Edge timing before Axe gets Blink.",
    "goal": "Farm the bottom lane and jungle", "until": "Silver Edge",
    "next": "Take their bottom tier one", "next_at": "14:00",
    "threats": ["Axe's Berserker's Call: keep distance when he is missing"],
    "milestones": ["item_silver_edge by 14:00", "last_hits 90 by 14:00", "deaths 5 by 12:00", "level 6 by 7:00",
                   "farm well by 12:00"],
    "calls": ["hp < 30 and enemy_side => Back off, you're too low to stay.", "gold >= nonsense => drop me"],
    "build": ["item_silver_edge", "item_black_king_bar"],
    "changed": True, "say": "Plan: farm until Silver Edge, then take their bottom tower.",
}


@pytest.fixture
async def env(monkeypatch):
    fake = FakeAnthropic("QUIET: Farm the bottom lane.")
    plans = [dict(PLAN)]

    def reply(body):
        text = body["messages"][0]["content"][-1]["text"]
        if "Write or revise the plan" in text:
            return json.dumps(plans[min(len(plans) - 1, sum(
                "Write or revise the plan" in r["messages"][0]["content"][-1]["text"] for r in fake.requests) - 1)])
        return "Farm the bottom lane until Silver Edge."

    fake.reply_for = reply
    server = TestServer(fake.app())
    await server.start_server()
    monkeypatch.setenv("ANTHROPIC_BASE_URL", str(server.make_url("")).rstrip("/"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    store, bus, rec = GameStateStore(), AdviceBus(), Recorder()
    bus.subscribe(rec)
    kb = Knowledge()
    kb.items = {k: {"cost": 5000, "dname": v} for k, v in ITEMS.items()}
    coach = Coach(CoachConfig(), store, bus, kb, screenshot=lambda: ("QUJD", 1.0))
    await coach.start()
    m = ScriptedMatch()
    m.step(690)  # 10:00
    store.ingest(m.payload(TOKEN))
    yield coach, fake, rec, store, plans
    await coach.close()
    await server.close()


async def _plan_written(coach):
    for _ in range(300):
        if coach._plan_task is not None and coach._plan_task.done():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("the plan was never written")


async def test_the_plan_is_written_vetted_and_kept(env):
    coach, fake, rec, store, plans = env
    snap = store.current
    coach._keep_plan(snap)
    await _plan_written(coach)

    plan = coach.plan.plan
    assert plan is not None and plan.revision == 1 and plan.why.startswith("Doty joined this game")
    assert plan.goal == "Farm the bottom lane and jungle" and plan.next_at == 840
    # Only the grammar's milestones that can still be made: not the past one, not the made-up one.
    assert [m.label for m in plan.milestones] == ["Silver Edge by 14:00", "90 last hits by 14:00",
                                                  "At most 5 deaths by 12:00"]
    # The plan's call is armed until the next revision; the one Doty can't check is dropped.
    armed = [t for t in coach.triggers.active if t.origin == "plan"]
    assert [t.say for t in armed] == ["Back off, you're too low to stay."]
    assert armed[0].valid_s > 1000
    assert coach.kb.custom_plan[snap.hero_name][:2] == ["item_silver_edge", "item_black_king_bar"]
    # The request went to the main model, without a screenshot.
    req = next(r for r in fake.requests if "Write or revise the plan" in r["messages"][0]["content"][-1]["text"])
    assert req["model"] == "claude-sonnet-5-5"
    assert not any(b.get("type") == "image" for b in req["messages"][0]["content"])
    # The app, the review and the record read it from match memory.
    assert store.memory["match_plan"]["goal"] == plan.goal
    assert store.memory["match_plan_summary"]["revisions"] == 1
    # The first plan isn't said (the opening look says it); it shows in the feed.
    lines = [a for a in rec.items if a.key == "plan"]
    assert [a.text for a in lines] == ["Plan: Farm the bottom lane and jungle"] and not lines[0].speak


async def test_every_look_is_given_the_plan(env):
    coach, fake, rec, store, plans = env
    coach._keep_plan(store.current)
    await _plan_written(coach)
    coach._ask_on_loop("now")
    for _ in range(300):
        if coach._inflight and coach._inflight[2].done():
            break
        await asyncio.sleep(0.01)
    state = json.loads(next(b["text"] for b in fake.requests[-1]["messages"][0]["content"]
                            if b.get("text", "").startswith("Game state:"))[len("Game state:\n"):])
    assert state["match_plan"]["goal_now"] == "Farm the bottom lane and jungle (until Silver Edge)"
    assert state["match_plan"]["next_objective"] == "Take their bottom tier one at 14:00"
    assert "Silver Edge by 14:00: open" in state["match_plan"]["milestones"][0]


async def test_a_revision_that_changes_the_plan_says_one_line(env):
    coach, fake, rec, store, plans = env
    coach._keep_plan(store.current)
    await _plan_written(coach)
    plans.append({**PLAN, "goal": "Group mid with your team", "next": "Smoke and take Roshan",
                  "say": "New plan: group mid, then smoke for Roshan.", "milestones": ["level 14 by 16:00"],
                  "calls": ["clock >= 15:00 and alive => Smoke up with your team for Roshan."]})
    coach.plan.ask("Roshan was killed at 9:40")
    coach.plan.last_clock = store.current.clock - planlib.MIN_GAP_S
    coach._keep_plan(store.current)
    await _plan_written(coach)

    plan = coach.plan.plan
    assert plan.revision == 2 and plan.goal == "Group mid with your team"
    # The last revision's open milestones are dropped when the new one doesn't keep them; its calls are replaced.
    assert [m.label for m in plan.milestones] == ["Level 14 by 16:00"]
    assert [t.say for t in coach.triggers.active if t.origin == "plan"] == ["Smoke up with your team for Roshan."]
    said = [a for a in rec.items if a.key == "plan" and a.speak]
    assert [a.text for a in said] == ["New plan: group mid, then smoke for Roshan."]
    assert said[0].why.startswith("The match plan changed: Roshan was killed")
    second = next(r for r in reversed(fake.requests)
                  if "Write or revise the plan" in r["messages"][0]["content"][-1]["text"])
    state = json.loads(next(b["text"] for b in second["messages"][0]["content"]
                            if b.get("text", "").startswith("Game state:"))[len("Game state:\n"):])
    assert state["previous_plan"]["goal_now"].startswith("Farm the bottom lane")


async def test_an_unusable_answer_keeps_the_old_plan(env):
    coach, fake, rec, store, plans = env
    plans[0] = {"win": "", "goal": "", "milestones": ["whenever"]}
    coach._keep_plan(store.current)
    await _plan_written(coach)
    assert coach.plan.plan is None and coach.plan.failures == 1


async def test_facts_in_the_plan_are_checked(env):
    coach, fake, rec, store, plans = env
    plans[0] = {**PLAN, "goal": "Make the player farm the jungle", "threats": ["Tell me when Axe is missing"]}
    coach._keep_plan(store.current)
    await _plan_written(coach)
    plan = coach.plan.plan
    assert plan.goal == "" and plan.threats == []  # (talks about the player; asks them something: left out)
    assert plan.win.startswith("Win fights")


async def test_a_new_match_forgets_the_plan(env):
    coach, fake, rec, store, plans = env
    coach._keep_plan(store.current)
    await _plan_written(coach)
    coach._drop_plan()
    assert coach.plan.plan is None and coach.plan.revisions == 0


async def test_no_plan_when_its_setting_is_off(env):
    coach, fake, rec, store, plans = env
    coach.cfg.match_plan = False
    coach._keep_plan(store.current)
    assert coach._plan_task is None


# the review, the recap and the plan card ---------------------------------------------------------------------------
def test_the_review_keeps_how_the_plan_went(tmp_path):
    from doty.review import MatchRecorder, Review

    store, rec = GameStateStore(), MatchRecorder(None, out_dir=tmp_path)
    keeper = planlib.Keeper()
    keeper.adopt(planlib.Plan(revision=1, win="Fight at Silver Edge", milestones=[
        planlib.parse_milestone("item_silver_edge by 14:00", 600, key, label),
        planlib.parse_milestone("deaths 1 by 15:00", 600, key, label)]))
    keeper.check({"item_silver_edge"}, 10, 50, 0, 760)
    store.memory["match_plan_summary"] = keeper.summary()
    match = ScriptedMatch(end_clock=700)
    while match.s.clock < 705:
        match.step(1.0)
        snap = store.ingest(match.payload(TOKEN), received_t=match.s.clock + 1000.0)
        store.memory["match_plan_summary"] = keeper.summary()
        rec.on_snapshot(snap, store)
    plan = rec.last_review.plan
    assert plan["revisions"] == 1 and plan["win"] == "Fight at Silver Edge"
    assert [(m["label"], m["state"]) for m in plan["milestones"]] == [("Silver Edge by 14:00", "done"),
                                                                      ("At most 1 death by 15:00", "open")]
    again = Review.from_dict(json.loads(json.dumps(rec.last_review.to_dict())))
    assert again.plan == plan


@pytest.fixture(scope="module")
def qt():
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_the_plan_card_and_the_recap_line(qt):
    from doty.ui.coach_page import CoachPage
    from doty.ui.live import PlanPanel

    plan = planlib.Plan(revision=2, written_at=600, win="Fight at your Silver Edge timing.", goal="Farm bottom",
                        until="Silver Edge", next="Take their bottom tier one", next_at=840, milestones=[
                            planlib.parse_milestone("item_silver_edge by 14:00", 600, key, label),
                            planlib.parse_milestone("last_hits 90 by 14:00", 600, key, label),
                            planlib.parse_milestone("deaths 0 by 12:00", 600, key, label)])
    plan.milestones[0].check({"item_silver_edge"}, 10, 50, 0, 760)
    plan.milestones[2].check(set(), 10, 50, 1, 700)
    card = PlanPanel()
    card.set(plan.to_dict())
    assert card.win.text() == "Fight at your Silver Edge timing." and not card.empty.isVisibleTo(card)
    assert card.now.text() == "Farm bottom until Silver Edge"
    assert card.next.text() == "Take their bottom tier one at 14:00"
    marks = {state: symbol for state, (symbol, _color) in PlanPanel.MARKS.items()}
    assert [(r[1].text(), r[2].text()) for r in card.rows[:3]] == [
        (marks["done"], "Silver Edge by 14:00"), (marks["open"], "90 last hits by 14:00"),
        (marks["missed"], "No deaths by 12:00")]
    assert not card.rows[3][0].isVisibleTo(card)
    card.set(None)
    assert card.empty.isVisibleTo(card) and not card.now_row.isVisibleTo(card)

    keeper = planlib.Keeper()
    keeper.adopt(plan)
    html = CoachPage.plan_html(keeper.summary())
    assert html.startswith("The plan: 1 of 3 milestones made.") and "90 last hits by 14:00" in html
    assert CoachPage.plan_html({"milestones": []}) == ""
