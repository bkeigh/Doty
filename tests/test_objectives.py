"""Public objective facts should agree across gameplay, speech, the HUD, and the AI."""

import time

import pytest

from doty.advice import Advice, AdviceBus, Priority
from doty.bench import CHECKERS, Line, Match
from doty.coach import Coach, clock, prompts
from doty.config import CoachConfig, OverlayConfig, RulesConfig
from doty.knowledge import mode, objectives, roles, timings
from doty.rules import RuleEngine
from doty.rules.matchup import PickOff
from doty.rules.survival import GankRisk
from doty.rules.timers import RoshanAegis
from doty.state import GameStateStore

from .test_game_sense import _feed
from .test_listen import _hold, make_vi
from .test_live_overlay import _doty, _overlay, _pump, qapp  # noqa: F401
from .test_nearby import _minimap, _u
from .test_rules import _ctx, _hero_snap
from .test_tactics import lane_view


def test_the_horn_and_simultaneous_runes_never_remove_the_follow_up(tmp_path, monkeypatch):
    doty = _doty(tmp_path, monkeypatch)
    for at in (-10, 0, 1, 2):
        hud = doty._hud(_feed(doty.store, 1, clock=at))
        assert hud["timers"][0] == (-at, ["Bounty runes"])
        assert hud["cues"][0] == "River and jungle"
    assert doty._hud(_feed(doty.store, 2, clock=3))["timers"][0] == (117, ["Water runes"])
    hud = doty._hud(_feed(doty.store, 3, clock=230))
    assert hud["timers"][0] == (10, ["Water runes", "Bounty runes"])
    assert hud["cues"][0] == "Both river spots"
    hud = doty._hud(_feed(doty.store, 4, clock=465))
    assert hud["timers"][0] == (15, ["Power rune", "Bounty runes"])
    assert len(hud["timers"]) == 2 and hud["cues"][0] == "One river spot"


def test_side_lane_gets_lotus_and_a_nearby_support_gets_a_different_job_from_mid(tmp_path, monkeypatch):
    doty = _doty(tmp_path, monkeypatch)
    store = doty.store
    snap = _feed(store, 1, clock=165, pos=(7200, -4550))
    assert doty._hud(snap)["timers"][0] == (15, ["Lotus pools"])
    snap = _feed(store, 2, clock=345, pos=(100, 200))
    snap = store.ingest({**snap.raw, "minimap": lane_view()}, 2)
    store.memory["role"] = roles.Role(2, "mid", True, True)
    assert doty._hud(snap)["cues"][0] == "Push mid first"
    store.memory["role"] = roles.Role(4, "off", False, True)
    hud = doty._hud(snap)
    assert hud["timers"] == [(8, ["Stack camps"]), (15, ["Power rune", "Lotus pools"])]
    assert hud["cues"][1] == "Cover one side for mid"
    snap = _feed(store, 3, clock=347, pos=(100, 200), hp=480)
    assert doty._hud(snap) is None  # being hit: no timers or shopping
    assert objectives.cue([objectives.Objective("power", "Power rune", 360)], snap, store.memory["role"]) == "One river spot"
    snap = _feed(store, 12, clock=355, pos=(100, 200))
    assert doty._hud(snap)["timers"][0][0] == -2  # exact pull is marked now for two seconds
    snap.raw["map"]["paused"] = True
    assert doty._hud(snap)["paused"]
    doty.cfg.suggest.timers = False
    assert not (doty._hud(snap) or {}).get("timers") and not doty._game_view(snap)["timers"]


def test_turbo_preview_is_the_correct_corner_and_uses_one_clock(tmp_path, monkeypatch):
    doty = _doty(tmp_path, monkeypatch)
    snap = _feed(doty.store, 1, clock=435, pos=(7200, -4550))
    doty.store.memory["mode"] = mode.Mode("turbo")
    hud = doty._hud(snap)
    assert hud["timers"][0] == (15, ["Tormentor", "Lotus pools", "Tier 2 neutral items"])
    assert hud["cues"][0] == "Top left"
    assert doty._game_view(snap)["timers"][0] == {"label": "Tormentor", "at": 450, "in_s": 15}
    summary = prompts.state_summary(snap, doty.store, None, [])
    assert "top-left" in summary["tormentor_side"] and summary["coming_up"][0].endswith("7:30")
    doty.store.memory["mode"] = mode.NORMAL
    snap = _feed(doty.store, 2, clock=899)
    assert "top-left" in prompts.state_summary(snap, doty.store, None, [])["tormentor_side"]
    snap.raw["map"]["customgamename"] = "arcade"
    assert doty._hud(snap) is None and doty._game_view(snap)["timers"] == []


def test_no_guessed_aegis_after_a_reconnect_and_no_rollback_for_old_kills(tmp_path, monkeypatch):
    doty = _doty(tmp_path, monkeypatch)
    store = doty.store
    snap = _feed(store, time.perf_counter(), clock=1510, items=["item_aegis"])
    mem = store.memory
    mem["mode"] = mode.Mode("turbo")
    snap.raw["map"]["game_time"] = 1600
    objectives.observe(snap, mem, [])
    assert "aegis_clock" not in mem
    events = [{"event_type": "roshan_killed", "game_time": 1590},
              {"event_type": "aegis_picked_up", "game_time": 1592},
              {"event_type": "roshan_killed", "game_time": 990},
              {"event_type": "roshan_killed", "game_time": "broken"}]
    objectives.observe(snap, mem, events * 2)
    assert mem["roshan_kill_clocks"] == [900, 1500] and mem["roshan_killed_clock"] == 1500
    assert mem["aegis_clock"] == 1502
    assert "29:02" in clock.answer("aegis", snap, mem)
    assert prompts.state_summary(snap, store, None, [])["aegis_expires"] == "29:02"
    snap = _feed(store, time.perf_counter(), clock=1724, items=["item_aegis"])
    alerts = doty.engine.on_snapshot(snap)
    assert next(a for a in alerts if a.key == "aegis@1502").speech == "Aegis ends in 18"
    assert doty._hud(snap)["timers"][0] == (18, ["Aegis expires"])
    assert "Roshan window closes" in [t["label"] for t in doty._game_view(snap)["timers"]]
    store.memory["fight_t"] = snap.received_t
    assert doty._hud(snap)["timers"] == [(18, ["Aegis expires"])]
    doty.engine.on_snapshot(_feed(store, time.perf_counter(), clock=1725))
    assert "aegis_clock" not in mem


def test_muting_the_rule_does_not_erase_the_public_facts():
    store = GameStateStore()
    engine = RuleEngine(store, AdviceBus(), RulesConfig(muted_rules=["roshan"]), rules=[RoshanAegis()])
    snap = _feed(store, time.perf_counter(), clock=900)
    snap.raw["map"]["game_time"] = 990
    snap.raw["events"] = [{"event_type": "roshan_killed", "game_time": 990}]
    assert not engine.on_snapshot(snap)
    assert "22:00 and 26:00" in clock.answer("roshan", snap, store.memory)


@pytest.mark.parametrize(("text", "answer"), [
    ("When's the next power rune?", "6:00"),
    ("How long until the next river rune?", "6:00"),
    ("What time do bounty runes spawn?", "8:00"),
    ("When is the next wisdom rune?", "7:00"),
    ("Lotus timer?", "6:00"),
    ("When's Rosh back?", "No Roshan kill"),
    ("How much time left on my Aegis?", "No confirmed expiry"),
    ("When does day start?", "10:00"),
    ("When does night end?", "10:00"),
    ("When does day end?", "15:00"),
])
def test_direct_clock_questions_need_no_ai_or_capture(text, answer):
    store, bus, lines = GameStateStore(), AdviceBus(), []
    _feed(store, time.perf_counter(), clock=345)
    bus.subscribe(lines.append)
    coach = Coach(CoachConfig(enabled=False), store, bus)
    coach._question_on_loop(text, None)
    assert len(lines) == 1 and lines[0].asked and lines[0].speak and answer in lines[0].text
    assert coach.history[-1] == (text, lines[0].text)
    assert coach.spend["looks"] == 0


def test_clock_answers_skip_the_capture_wait_but_leave_strategy_questions_to_the_model():
    vi, rec, coach, _ = make_vi("When is the next rune?")
    _hold(vi, 1)
    assert coach.questions == [("When is the next rune?", None)]
    assert not clock.subject("When should we go Roshan?")
    assert not clock.subject("What should I buy before the next power rune?")
    assert not clock.subject("When's the next rune and who should take it?")
    store = GameStateStore()
    snap = _feed(store, time.perf_counter() - 10, clock=345)
    assert "stale" in clock.answer("power", snap, store.memory)
    snap.raw["map"]["customgamename"] = "arcade"
    assert not clock.answer("power", snap, store.memory)


def test_bad_spawn_times_are_vetoed_in_live_advice_and_on_the_bench():
    store = GameStateStore()
    snap = _feed(store, 1, clock=300)
    coach = Coach(CoachConfig(), store, AdviceBus())
    for text in ("Grab the 0:32 bounty rune.", "Power runes spawn at 5:00.", "Wisdom shrine spawns at 8:00."):
        assert coach._wrong_fact(text, snap)
        assert CHECKERS["wrong_spawn"].run(Line(300, text), Match("clock"))
    assert clock.wrong_spawn("The power rune spawns at 6:00.") == ""
    assert clock.wrong_spawn("Ward at 5:40 for the power rune.") is None
    assert clock.wrong_spawn("Take the bounty rune at 4:20 if it is still there.") is None


def test_strip_replaces_timer_cards_and_an_urgent_save_cannot_be_pushed_out(qapp, monkeypatch):
    o, _ = _overlay(monkeypatch, OverlayConfig(max_cards=1))
    reminder = Advice("Water runes in 15s", category="timer", timer_label="Water runes · 2:00")
    o.submit(reminder)
    assert not o.cards
    o.cfg.strip = False
    o.submit(reminder)
    assert "2:00" in o.cards[reminder.id].body.text() and "15s" not in o.cards[reminder.id].body.text()
    save = Advice("Manta now", Priority.CRITICAL, "survival")
    o.submit(save)
    o.submit(Advice("Buy boots", Priority.NORMAL, "items"))
    _pump(qapp)
    assert list(o.cards) == [save.id]
    o.close()


def test_advice_cannot_require_activating_a_save_during_a_stun():
    store = GameStateStore()
    snap = _feed(store, 1)
    coach = Coach(CoachConfig(), store, AdviceBus())
    checker = CHECKERS["mistimed_save"]
    for text in ("Press Halberd when the stun lands.", "Next fight. Pop your BKB while stunned."):
        assert coach._wrong_fact(text, snap)
        assert checker.run(Line(300, text), Match("fight"))
    for text in ("Use BKB before the stun lands.", "Don't press BKB while stunned.",
                 "Use Lotus Orb when the stun hits your carry.", "Use Manta while silenced."):
        assert not checker.run(Line(300, text), Match("fight"))


def test_lane_gauge_uses_the_real_drill_target_or_waits_for_the_scoreboard(tmp_path, monkeypatch):
    doty = _doty(tmp_path, monkeypatch)
    doty._match_running = lambda: True
    snap = _feed(doty.store, time.perf_counter(), clock=300, lh=23)
    doty.store.memory["focus_plan"] = {"key": "lh10", "mode": "normal", "target": 46}
    gauge = doty._laning()
    assert gauge["goal"] == 46 and gauge["ratio"] == 1
    del snap.raw["player"]["last_hits"]
    assert doty._laning() is None


def test_whole_match_clock_sweep():
    for turbo in (False, True):
        table = timings.spawns(turbo)
        for sp in table:
            ticks = sp.times_after(-90, 6000)
            assert all(sp.next_after(t - 1) == t for t in ticks)
            assert all(sp.next_after(t) == following for t, following in zip(ticks, ticks[1:]))
        for t in range(-90, 5401):
            events = objectives.upcoming(t, turbo, grace=3)
            chosen = objectives.select(events, t, False)
            assert len(chosen) <= 2
            assert all(-2 <= e.at - t <= 300 for group in chosen for e in group)
            assert all(group[0].at == e.at for group in chosen for e in group)


def test_losing_a_fight_cannot_trigger_a_push_and_a_retreat_at_once():
    ctx = _ctx(_hero_snap(x=2000, y=1300, tp=False))
    dead = {"radiant": ["a", "b", "c", "d"], "dire": ["x", "y"]}
    ctx.mem["screen"] = {"t": time.monotonic(), "match": "", "dead": dead}
    assert [a.ask for a in PickOff().evaluate(ctx)] == ["retreat"]
    assert [a.ask for a in GankRisk().evaluate(ctx)] == ["retreat"]
    dead["radiant"] = ["a", "b"]
    assert not list(PickOff().evaluate(ctx))
    dead["radiant"] = []
    ctx.snap.raw["map"]["game_state"] = "DOTA_GAMERULES_STATE_GAME_IN_PROGRESS"
    assert not list(PickOff().evaluate(ctx))  # no minimap, don't guess a call
    ctx.snap.raw["minimap"] = lane_view()
    ctx.snap.raw["hero"].update(xpos=0, ypos=0)
    ctx.snap.raw["items"]["teleport0"] = {"name": "item_tpscroll", "can_cast": True}
    ctx.snap = ctx.store.ingest(ctx.snap.raw)
    ctx.mem["screen"] = {"t": time.monotonic(), "match": "", "dead": dead}
    line, = PickOff().evaluate(ctx)
    assert "5v3" in line.text and line.recheck()
    dead["dire"].pop()  # a buyback while the speech gate is holding the call
    assert not line.recheck()


def test_global_lead_never_orders_a_wounded_or_locally_outnumbered_player_to_push():
    for hp in (400, 1000):
        ctx = _ctx(_hero_snap(hp=hp))
        ctx.mem["screen"] = {"t": time.monotonic(), "match": "", "dead": {"dire": ["a", "b"]}}
        if hp == 1000:
            ctx.snap.raw["minimap"] = _minimap(
                _u("lich", "herocircle", 2, 5000, 4500), _u("lion", "enemyicon", 3, 150, 250),
                _u("axe", "enemyicon", 3, 350, 350))
        assert not list(PickOff().evaluate(ctx))


def test_shrine_setup_only_when_reachable_and_safe_even_on_shared_power_rune_tick():
    store = GameStateStore()
    role = roles.Role(4, "off", False, True)
    group = [objectives.Objective("power", "Power rune", 840), objectives.Objective("wisdom", "Wisdom shrines", 840)]
    for pos, extra, expected in [
        ((-7660, 1400), {}, "Hold for 3s"),
        ((-7660, 1400), {"health": 250}, "One river spot"),
        ((-7660, 1400), {"alive": False}, "One river spot"),
        ((-7660, 1400), {"stunned": True}, "One river spot"),
        ((-7660, 1400), {"max_health": 0}, "One river spot"),
        ((0, 0), {}, "Cover one side for mid"),
        ((1500, 1400), {}, "One river spot"),  # past the enemy mid tower
    ]:
        snap = _feed(store, 1, clock=825, pos=pos, extra=extra)
        ally = _u("lich", "herocircle", 2, -7900, 1000)
        snap = store.ingest({**snap.raw, "minimap": {**lane_view(), "shrine": ally}}, 1)
        events = objectives.timeline(snap, store.memory, RulesConfig(), strip=True)
        group = [e for e in events if e.at == 840]
        assert objectives.cue(group, snap, role) == expected
        assert events[0].key == ("wisdom" if expected == "Hold for 3s" else "power")
    snap = _feed(store, 1, clock=825, pos=(-7660, 1400))
    snap.raw["minimap"] = _minimap(_u("lich", "herocircle", 2, -7900, 1000),
                                   _u("lion", "enemyicon", 3, -8100, 750))
    # _feed has already looked at the minimap for the death history.
    assert objectives.cue(group, store.ingest(snap.raw), role) == "One river spot"


def test_roshan_check_call_needs_a_nearby_healthy_hero_and_drops_if_hit():
    store = GameStateStore()
    engine = RuleEngine(store, AdviceBus(), RulesConfig())
    for pos, should_speak in [((6000, -4000), False), ((-3000, 2000), True)]:
        store.reset("7")
        store.memory["roshan_killed_clock"] = 600
        snap = _feed(store, 1, clock=1260, pos=pos)
        snap = store.ingest({**snap.raw, "minimap": _minimap(_u("lich", "herocircle", 2, -3090, 2230))}, 1)
        line = next(a for a in engine.on_snapshot(snap) if a.key == "rosh_hi@600")
        assert line.speak == should_speak
        if should_speak:
            assert line.recheck()
            _feed(store, 2, clock=1261, pos=pos, hp=200)
            assert not line.recheck()


def test_timer_held_by_speech_drops_on_the_clock_edge_or_pause():
    store = GameStateStore()
    engine = RuleEngine(store, AdviceBus(), RulesConfig())
    first = _feed(store, 1, clock=345)
    line = next(a for a in engine.on_snapshot(first) if a.key == "power@360")
    assert line.speak and line.recheck()
    first.raw["map"]["paused"] = True
    assert not line.recheck()
    _feed(store, 2, clock=346)
    assert not line.recheck()
    late = _feed(store, 3, clock=419)
    last = next(a for a in engine.on_snapshot(late) if a.key == "wisdom@420")
    assert not last.speak and last.ttl_s == 1 and "7:00" in last.timer_label
    assert not objectives.select([objectives.Objective("power", "Power rune", 360)], 419, False)


def test_clock_answers_at_the_spawn_keep_the_next_rune_visible():
    store = GameStateStore()
    snap = _feed(store, time.perf_counter(), clock=-10)
    assert "0:00" in clock.answer("river", snap, {})
    for t in (360, 361, 362):
        snap = _feed(store, time.perf_counter(), clock=t)
        response = clock.answer("power", snap, {})
        assert "6:00" in response and "8:00" in response
    snap = _feed(store, time.perf_counter(), clock=363)
    assert "6:00" not in clock.answer("power", snap, {})


def test_support_sees_setup_under_stack_and_shop_cards_clear_in_fights(qapp, monkeypatch, tmp_path):
    doty = _doty(tmp_path, monkeypatch)
    o, ov = _overlay(monkeypatch)
    doty.overlay = o
    snap = _feed(doty.store, 1, clock=345, pos=(0, 0))
    snap = doty.store.ingest({**snap.raw, "minimap": lane_view()}, 1)
    doty.store.memory["role"] = roles.Role(4, "off", False, True)
    drawn = []
    static = ov._static
    monkeypatch.setattr(ov, "_static", lambda text: drawn.append(text) or static(text))
    doty._each_second(snap)
    _pump(qapp)
    o.strip.grab()
    assert "Cover one side for mid" in drawn
    buy = Advice("Finish Blink", Priority.NORMAL, "economy")
    o.submit(buy)
    assert buy.id in o.cards
    doty._each_second(_feed(doty.store, 2, clock=346, hp=450))
    o.submit(Advice("Buy boots", Priority.NORMAL, "items"))
    save = Advice("Use Manta", Priority.CRITICAL, "survival")
    o.submit(save)
    assert not o.strip.isVisible() and list(o.cards) == [save.id]
    o.set_fighting(False)
    o.cfg.strip = False
    expired = Advice("Rune in 1", category="timer", ttl_s=1, created_t=time.perf_counter() - 2,
                     timer_label="Power rune · 6:00")
    o.submit(expired)
    assert expired.id not in o.cards
    o.close()
