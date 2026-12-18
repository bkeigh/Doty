"""Replay the same choices with one visible input changed each time."""

import json
import time

import pytest

from doty.advice import AdviceBus
from doty.coach import prompts
from doty.config import RulesConfig
from doty.knowledge import games, mapgeo, mode, roles, tactics
from doty.review import MatchRecorder, Review
from doty.rules import RuleEngine
from doty.rules.base import RuleContext
from doty.rules.matchup import PickOff
from doty.rules.timers import SpawnTimer
from doty.state import GameStateStore, IN_PROGRESS, POST_GAME, Snapshot

from .test_nearby import _minimap, _u


def unit(name, team, x, y, vision=750):
    return {"unitname": "npc_dota_" + name, "team": team, "xpos": x, "ypos": y, "visionrange": vision}


def lane_view(team="radiant"):
    us, them = (2, 3) if team == "radiant" else (3, 2)
    side, enemy = ("goodguys", "badguys") if us == 2 else ("badguys", "goodguys")
    x, y = (832, 848) if us == 2 else (-1297, -1161)
    return {"ally": _u("lion", "herocircle", us, 720, -710),
            "tower": unit(f"{enemy}_tower1_mid", them, x, y, 1900),
            "a": unit(f"creep_{side}_ranged", us, x // 2, y // 2),
            "b": unit(f"creep_{side}_melee_upgraded", us, x // 2, y // 2)}

def payload(clock=585, team="radiant", pos=(0, 0), view=None):
    return {"map": {"clock_time": clock, "game_time": clock + 90, "game_state": IN_PROGRESS, "matchid": "123"},
            "player": {"team_name": team, "last_hits": 22, "deaths": 0, "kills": 0, "assists": 0},
            "hero": {"name": "npc_dota_hero_axe", "id": 2, "alive": True, "health": 1000, "max_health": 1000,
                     "xpos": pos[0], "ypos": pos[1], "level": 8},
            "items": {"teleport0": {"name": "item_tpscroll", "cooldown": 0, "can_cast": True}},
            "minimap": lane_view(team) if view is None else view}


MID = roles.Role(2, "mid", True, True)
OFF = roles.Role(3, "off", True, True)
SUPPORT = roles.Role(4, "off", False, True)


@pytest.mark.parametrize("team", ["radiant", "dire"])
@pytest.mark.parametrize("turbo", [False, True])
@pytest.mark.parametrize("role", [MID, OFF, SUPPORT, roles.Role(1, "safe", True, True),
                                 roles.Role(5, "safe", False, True)])
@pytest.mark.parametrize("change", ["good", "missing", "unsafe", "late", "hurt", "stunned", "no_tp", "fog"])
def test_setup_replay_matrix(team, turbo, role, change):
    # 160 pre-spawn opportunities across modes, sides, positions and safety changes.
    store = GameStateStore()
    engine = RuleEngine(store, AdviceBus(), RulesConfig(), rules=[SpawnTimer()])
    side = role.position in (1, 3)
    pos = (4800, -4800) if side else (0, 0)
    view = lane_view(team)
    if side:
        for unit_name in ("a", "b"):
            view[unit_name].update(xpos=4950, ypos=-4890)
    data = payload(360 if change == "late" else 345, team, pos, view)
    if change == "missing":
        data.pop("minimap")
    if change == "unsafe":
        view["enemy"] = _u("bane", "enemyicon", 3 if team == "radiant" else 2, *pos)
    if change == "hurt":
        data["hero"]["health"] = 430
    if change == "stunned":
        data["hero"]["stunned"] = True
    if change == "no_tp":
        data["items"]["teleport0"]["cooldown"] = 30
    if change == "fog":
        view["ally"]["visionrange"] = 0
    snap = store.ingest(data, 100)
    store.memory.update(role=role, mode=mode.Mode("turbo" if turbo else "normal"))
    calls = engine.on_snapshot(snap)
    job = store.memory.get("setup_job")
    if change in ("missing", "unsafe", "late", "hurt", "stunned") or (
            change == "fog" and not side) or (change == "no_tp" and role == MID):
        assert not job
        return
    assert job
    action = job[1]
    wanted = "Stay with your wave" if side else "Cover one side for mid" if role.support else "Push mid first"
    assert action.cue == wanted and action.at == 360
    call = next(c for c in calls if "power@360" in c.key)
    assert call.recheck() and call.check_at_output and wanted in call.speech
    assert "top" not in call.speech.lower() and "bottom" not in call.speech.lower()
    assert prompts.state_summary(snap, store, None, [])["objective_setup"]["action"] == wanted
    # Compare with the same scene after crossing the clock boundary.
    store.ingest(payload(360, team, pos), 102)
    assert not call.recheck()


def test_no_guess_when_a_walk_is_too_slow_no_wave_and_no_uncontested_shrine():
    data = payload(345)
    data["hero"]["move_speed"] = 70
    assert not tactics.setup(Snapshot(data), MID, "power", 360)
    data["hero"].pop("move_speed")
    data["minimap"]["a"]["visionrange"] = 0
    assert tactics.setup(Snapshot(data), MID, "power", 360).cue == "Check with an ally"
    data = payload(410, pos=(-7600, 870), view=_minimap(_u("lion", "herocircle", 2, -7150, 780)))
    assert tactics.setup(Snapshot(data), SUPPORT, "wisdom", 420).cue == "Hold for 3s"
    data["minimap"]["contest"] = _u("bane", "enemyicon", 3, -8100, 740)
    assert not tactics.setup(Snapshot(data), SUPPORT, "wisdom", 420)
    assert not tactics.setup(Snapshot(payload(420)), MID, "wisdom", 420)


def lead(store, snap, enemies=("a", "b"), allies=()):
    team = snap.team.lower()
    other = "dire" if team == "radiant" else "radiant"
    store.memory["screen"] = {"t": time.monotonic(), "match": snap.match_id,
                              "dead": {other: list(enemies), team: list(allies)}}
    return RuleContext(snap, None, store, RulesConfig(), None, [])


@pytest.mark.parametrize("team", ["radiant", "dire"])
@pytest.mark.parametrize("count,our", [(2, 0), (3, 1), (4, 2), (5, 3)])
@pytest.mark.parametrize("change", ["buyback", "trade", "wave", "tower", "tp", "ally", "hp", "pause", "stun",
                                    "generation", "expiry", "combat", "more_dead", "stale_screen"])
def test_recheck_all_close_fights(team, count, our, change):
    store = GameStateStore()
    data = payload(team=team)
    snap = store.ingest(data, 100)
    enemies, allies = list("abcde"[:count]), list("fghi"[:our])
    ctx = lead(store, snap, enemies, allies)
    call, = PickOff().evaluate(ctx)
    assert call.speech == "Push with your creeps." and call.recheck() and call.check_at_output
    assert prompts.state_summary(snap, store, None, [])["fight_exit"]["action"] == call.speech
    if change == "buyback":
        enemies.pop()
    elif change == "trade":
        enemies[0] = "x"
    elif change == "more_dead":
        allies.append("j")
    elif change == "wave":
        data["minimap"]["a"]["visionrange"] = 0
    elif change == "tower":
        data["minimap"]["tower"]["visionrange"] = 0
    elif change == "tp":
        data["items"]["teleport0"]["cooldown"] = 20
    elif change == "ally":
        data["minimap"]["ally"]["xpos"] = 5700
    elif change == "hp":
        data["hero"]["health"] = 410
    elif change == "pause":
        data["map"]["paused"] = True
    elif change == "stun":
        data["hero"]["stunned"] = True
    elif change == "generation":
        store.reset("123")
    elif change == "expiry":
        data["map"]["clock_time"] += 5
    elif change == "combat":
        store.memory["fight_t"] = 100
    now = store.ingest(data, 101)
    lead(store, now, enemies, allies)
    if change == "stale_screen":
        store.memory["screen"]["t"] -= 4
    assert not call.recheck()


def test_wave_vision_roshan_and_reset_have_different_evidence():
    data = payload()
    store = GameStateStore()
    del data["minimap"]["b"]
    snap = store.ingest(data, 100)
    call, = PickOff().evaluate(lead(store, snap))
    assert call.speech == "Regroup. Wait for creeps."
    assert tactics.conflict("Take mid tower now.", snap, store)
    assert not tactics.conflict("Do not take mid tower.", snap, store)
    data["items"]["slot0"] = {"name": "item_ward_observer", "can_cast": True, "charges": 1}
    assert tactics.exit_play(Snapshot(data), 3, 1, {}).kind == "vision"
    data["items"]["slot0"]["charges"] = 0
    assert tactics.exit_play(Snapshot(data), 3, 1, {}).kind == "wave"
    data["items"].clear()
    assert tactics.exit_play(Snapshot(data), 3, 1, {}) is None
    data["hero"]["health"] = 530
    data["minimap"]["enemy"] = _u("bane", "enemyicon", 3, 1750, 1200)
    assert tactics.exit_play(Snapshot(data), 3, 1, {}).kind == "reset"
    pit = mapgeo.PLACES["roshan_top"]
    view = _minimap(_u("lion", "herocircle", 2, -3130, 2160), _u("lich", "herocircle", 2, -3250, 2200),
                    unit("roshan", 4, *pit, vision=1400))
    data = payload(700, pos=pit, view=view)
    snap = Snapshot(data)
    assert tactics.exit_play(snap, 2, 0, {}).kind == "roshan"
    assert tactics.exit_play(snap, 2, 0, {"roshan_killed_clock": 600}) is None
    assert tactics.exit_play(Snapshot(payload(890, pos=pit, view=view)), 2, 0, {}) is None
    view["o102"]["visionrange"] = 0
    assert tactics.exit_play(Snapshot(data), 2, 0, {}) is None
    assert tactics.setup(Snapshot(data), SUPPORT, "rosh_open", 720).cue == "Cover the pit entrance"


def event(at, value=2, kind="CHAT_MESSAGE_TOWER_KILL"):
    return {"game_time": at + 90, "event_type": "generic_event", "data": json.dumps({"type": kind, "value": value})}


@pytest.mark.parametrize("row,expected", [
    (event(600), None), (event(601), "tower"), (event(660), "tower"), (event(661), None),
    (event(615, 3), None), (event(615, kind="CHAT_MESSAGE_TOWER_DENY"), None),
    ({"game_time": 731, "event_type": "roshan_killed", "killed_by_team": "radiant"}, "roshan"),
    ({"game_time": 731, "event_type": "roshan_killed", "killed_by_team": "dire"}, None),
    ({"game_time": 731, "event_type": "roshan_killed"}, None), ({}, None)])
def test_only_confirmed_team_events_get_credit(row, expected):
    book = {"fights": [{"at": 600, "play": "tower", "converted": None}]}
    data = payload(667)
    data["events"] = [row, row]
    tactics.results(Snapshot(data), book)
    assert book["fights"][0]["converted"] == expected
    counts = tactics.summary(book)
    assert counts["confirmed"] == int(bool(expected))


def test_end_to_end_realistic_match_review_and_reconnect(tmp_path):
    store = GameStateStore()
    rec = MatchRecorder(None, out_dir=tmp_path)
    rec.remember_games = False
    engine = RuleEngine(store, AdviceBus(), RulesConfig(), rules=[SpawnTimer(), PickOff()])

    def feed(at, pos=(0, 0), events=(), fight=False, end=False):
        data = payload(at, pos=pos)
        if end:
            data["map"].update(game_state=POST_GAME, win_team="radiant")
        data["events"] = list(events)
        snap = store.ingest(data, at)
        rec.on_snapshot(snap, store)
        store.memory["role"] = MID
        if fight:
            lead(store, snap)
        engine.on_snapshot(snap)

    feed(0)
    feed(345)
    feed(359, pos=mapgeo.PLACES["power_rune_bottom"])
    feed(360)
    feed(585, fight=True)
    first = rec.finish()
    assert first.tactics["setups"][0]["ready"] is True
    assert not first.tactics["setups"][0].get("team_pickup_at")
    assert first.tactics["fights"][0]["converted"] is None
    rec = MatchRecorder(None, out_dir=tmp_path)
    rec.remember_games = False
    store = GameStateStore()
    engine = RuleEngine(store, AdviceBus(), RulesConfig(), rules=[SpawnTimer(), PickOff()])
    feed(620)
    feed(645, events=[event(645)], end=True)
    result = Review.from_dict(rec.last_review.to_dict())
    assert result.tactics["fights"][0]["converted"] == "tower"
    assert games.entry_from_review(result)["tactics"]["confirmed"] == 1
    assert any("1 confirmed" in x for x in tactics.review_lines(result.tactics))
    assert tactics.review_lines(Review.from_dict({}).tactics) == []


def test_approaching_bounty_does_not_confirm_pickup_and_a_gap_is_unknown():
    store = GameStateStore()
    place = mapgeo.PLACES["bounty_rune_radiant"]
    snap = store.ingest(payload(465, pos=place, view=_minimap(_u("lion", "herocircle", 2, 665, -4430))))
    store.memory["role"] = SUPPORT
    engine = RuleEngine(store, AdviceBus(), RulesConfig(), rules=[SpawnTimer()])
    call = next(c for c in engine.on_snapshot(snap) if "bounty@480" in c.key)
    assert "Check with an ally" in call.spoken
    book = store.memory["tactics"]
    assert tactics.summary(book)["pickups"] == 0
    data = payload(482)
    data["events"] = [{"event_type": "bounty_rune_pickup", "team": "radiant", "game_time": 571}]
    tactics.results(Snapshot(data), book)
    assert tactics.summary(book)["pickups"] == 1
    assert tactics.summary(book)["seen"] == 0  # we missed the last seconds before spawn


def test_clock_job_waits_for_clear_map_and_no_fight():
    from doty.coach import Coach
    from doty.config import CoachConfig

    store, bus, lines = GameStateStore(), AdviceBus(), []
    bus.subscribe(lines.append)
    coach = Coach(CoachConfig(enabled=False), store, bus)
    snap = store.ingest(payload(345))
    store.memory["role"] = MID
    text = "How do I set up for the next rune?"
    coach._question_on_loop(text, None)
    assert lines[-1].asked and "6:00" in lines[-1].text and "Push mid first" in lines[-1].text
    assert coach.spend["looks"] == 0
    assert not tactics.is_question("What should I buy for the next rune?")
    store.memory["fight_t"] = snap.received_t
    assert "Recheck" in tactics.answer(text, store)
    store.memory.pop("fight_t")
    assert "6:00" in tactics.answer("How should I prepare for the next power rune?", store)
    store.ingest(payload(359))
    assert "Only contest" in tactics.answer(text, store)
    store.ingest(payload(360))
    assert "8:00" in tactics.answer(text, store)
    store.ingest(payload(362), time.perf_counter() - 9)
    assert "fresh" in tactics.answer(text, store)
    store.ingest(payload(645))
    q = "Did we convert the last fight?"
    assert "No recent" in tactics.answer(q, store)
    store.memory["tactics"] = {"fights": [{"at": 616, "play": "wave", "converted": None}]}
    assert "unknown" in tactics.answer(q, store)
    store.memory["tactics"]["fights"][0].update(converted="tower", converted_at=640)
    coach._question_on_loop(q, None)
    assert lines[-1].asked and "tower 24 seconds" in lines[-1].text


def test_a_missing_view_never_calls_a_reset_and_duplicate_reminders_are_silent():
    store = GameStateStore()
    rule = PickOff()
    for view in ({}, _minimap(_u("lion", "herocircle", 2, -4700, -5300)), lane_view()):
        data = payload(view=view)
        if view.get("tower"):
            data["minimap"]["tower"]["visionrange"] = 0
        snap = store.ingest(data)
        assert not list(rule.evaluate(lead(store, snap)))
    view = lane_view()
    del view["a"]
    snap = store.ingest(payload(view=view))
    first, = rule.evaluate(lead(store, snap))
    assert first.speech == "Regroup. Wait for creeps."
    # Another advantage, before the 90-second reminder cooldown.
    store.memory["pickoff_open"] = False
    snap = store.ingest(payload(620, view=view))
    assert not list(rule.evaluate(lead(store, snap, enemies=("x", "y"))))
    store.memory["pickoff_open"] = False
    snap = store.ingest(payload(680, view=view))
    assert list(rule.evaluate(lead(store, snap, enemies=("one", "two"))))
    assert len(store.memory["tactics"]["fights"]) == 2


def test_urgent_fight_choice_suppresses_a_competing_rune_order_and_expires_on_buyback():
    store = GameStateStore()
    snap = store.ingest(payload(345))
    store.memory["role"] = MID
    ctx = lead(store, snap)
    engine = RuleEngine(store, AdviceBus(), RulesConfig(), rules=[SpawnTimer(), PickOff()])
    calls = engine.on_snapshot(snap)
    assert not any("Push mid first" in c.spoken for c in calls)
    assert sum(c.speech == "Push with your creeps." for c in calls) == 1
    assert tactics.conflict("Take top tower now.", snap, store)
    assert not tactics.conflict("Take mid tower now.", snap, store)
    ctx.mem["screen"]["dead"]["dire"].pop()
    assert tactics.conflict("Take mid tower now.", snap, store)


def test_guard_uses_matching_top_bar_identity_and_the_post_fight_arm_only_once():
    store = GameStateStore()
    snap = store.ingest(payload(615))
    ctx = lead(store, snap)
    call, = PickOff().evaluate(ctx)
    assert call.recheck()
    ctx.mem["screen"]["since"] = {"a": 610, "b": 614}
    assert not call.recheck()
