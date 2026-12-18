"""Only recommend an alternative the player could consider at the cited moment."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from doty import decisions
from doty.advice import AdviceBus
from doty.bench import decisions as audit
from doty.coach import Coach, prompts
from doty.coach.llm import mistimed_save
from doty.config import CoachConfig, RulesConfig, SuggestConfig
from doty.knowledge import games
from doty.review import Death, MatchRecorder, Review, death_prompt, load_review, review_prompt
from doty.rules.base import RuleContext
from doty.rules.survival import SaveItems, save_call
from doty.state import IN_PROGRESS, GameStateStore


def unit(name, ally, x, y=0, *, sight=800):
    return {"unitname": "npc_dota_hero_" + name, "xpos": x, "ypos": y, "visionrange": sight,
            "team": 2 if ally else 3, "image": "minimap_herocircle" if ally else "minimap_enemyicon"}


def payload(clock, *, deaths=0, alive=True, hp=950, x=0, control="", cd=0, help_at=4300, threats=2):
    minimap = {f"o{i}": unit(f"friend{i}", True, x + (help_at if i == 1 else 4700)) for i in range(1, 5)}
    minimap.update({f"o{i + 5}": unit(f"enemy{i}", False, x + 900) for i in range(threats)})
    minimap["o20"] = unit("fog", False, x + 50, sight=0)
    if threats:
        minimap["o21"] = unit("enemy0", False, x + 200)  # duplicate icon
    return {
        "map": {"game_state": IN_PROGRESS, "matchid": "9", "clock_time": clock},
        "player": {"team_name": "radiant", "deaths": deaths, "accountid": "never-in-a-lesson"},
        "hero": {"name": "npc_dota_hero_axe", "id": 2, "level": 6, "alive": alive, "xpos": x, "ypos": 0,
                 "health": hp if alive else 0, "max_health": 1000, "stunned": control == "stunned",
                 "muted": control == "muted", "hexed": control == "hexed", "silenced": control == "silenced"},
        "minimap": minimap,
        "items": {"slot0": {"name": "item_black_king_bar", "cooldown": cd, "can_cast": cd == 0},
                  "slot6": {"name": "item_manta", "cooldown": 0, "can_cast": True}},
        "abilities": {"ability0": {"name": "antimage_blink", "level": 1, "cooldown": 1.3}},
    }


def play(store, rec=None, **kwargs):
    for t in range(590, 601):
        raw = payload(t, **kwargs) if t < 600 else payload(t, alive=False, deaths=1)
        snap = store.ingest(raw, received_t=t)
        if rec:
            rec.on_snapshot(snap, store)
    assert store.just_died
    return store.memory["last_death"]


def test_live_review_and_recorded_lesson_agree_without_personal_data(tmp_path):
    store, rec = GameStateStore(), MatchRecorder(None, tmp_path)
    death = play(store, rec)
    lesson = death["decision"]
    assert lesson.startswith("At 9:55, 2 enemy icons and no allies") and "Next time" in lesson
    summary = prompts.state_summary(store.current, store, None, [])
    assert summary["how_you_died"]["decision"] == lesson
    assert "timeline" not in json.dumps(summary)
    review = rec.finish()
    saved = load_review(rec.last_path)
    [d] = saved.deaths
    assert [p.clock for p in d.timeline] == list(range(592, 600))
    assert d.timeline[0].tools == {"item_black_king_bar": 0, "antimage_blink": 2}
    assert d.lesson == review.deaths[0].lesson == lesson
    assert lesson in death_prompt(saved, 0) and lesson in review_prompt(saved)
    encoded = json.dumps(saved.to_dict()["deaths"][0]["timeline"])
    assert all(k not in encoded for k in ("never-in-a-lesson", "enemy0", "accountid", "xpos", "ypos", "npc_"))
    assert Review.from_dict({"deaths": [{"clock": 60}]}).deaths[0].lesson == ""


def test_games_off_keeps_only_ephemeral_cue_and_no_persisted_frames(tmp_path):
    store, rec = GameStateStore(), MatchRecorder(None, tmp_path)
    rec.remember_games = False
    death = play(store, rec)
    assert death["decision"]
    assert not rec.finish().deaths[0].timeline
    assert not load_review(rec.last_path).deaths[0].lesson


def test_recurring_cues_need_three_different_role_and_mode_matched_games():
    store = GameStateStore()
    play(store)
    d = Death(600, timeline=store.decisions.before(600))
    entry = games.entry_from_review(Review(hero_id=2, mode="normal", role="core", duration=870, won=True,
                                           kda=(2, 1, 4), deaths=[d]))
    assert entry["deaths"] == [{"clock": 600, "causes": [], "cue": "numbers"}]
    rows = [dict(entry, when=i) for i in range(3)]
    assert "Repeated cue" in games.profile_text(rows, "normal", role="core")
    assert "Repeated cue" not in games.profile_text(rows, "normal", role="support")
    assert "Repeated cue" not in games.profile_text(rows, "turbo", role="core")
    assert "Repeated cue" not in games.profile_text(rows[:2] + [dict(entry, role="support")], "normal", role="core")


@pytest.mark.parametrize(("args", "key", "evidence"), [
    ({"hp": 211, "threats": 1, "help_at": 400}, "health", "21% HP"),
    ({"threats": 1, "cd": 12.2}, "cooldown", "BKB had 13s"),
    ({"threats": 1, "x": 4650}, "depth", "their side"),
    ({"threats": 1}, "help", "no ally within 3,000"),
    ({"threats": 3, "help_at": 450}, "numbers", "one ally"),
])
def test_cue_only_uses_what_was_visible_at_that_second(args, key, evidence):
    store = GameStateStore()
    play(store, **args)
    frames = store.decisions.before(600)
    cue = decisions.choose(frames, 600)
    assert cue.key == key and evidence in cue.text and cue.clock == 595
    frame = next(f for f in frames if f.clock == cue.clock)
    raw = payload(595, **args)
    ev = audit.read(raw)
    assert audit.supported(cue, frame, ev)
    assert not audit.supported(cue, frame, replace(ev, clock=596))
    assert not audit.supported(cue, frame, replace(ev, enemies=0))
    assert decisions.choose([frame], 600) == cue  # no later event, skill cast or killer needed


@pytest.mark.parametrize("omit", ["minimap", "hp", "control", "team", "allies", "position", "arcade",
                                  "ally_vision", "ally_position", "no_mobs"])
def test_incomplete_vision_or_control_abstains(omit):
    store = GameStateStore()
    for t in range(592, 600):
        raw = payload(t, threats=0 if omit == "no_mobs" else 2)
        if omit == "minimap":
            del raw["minimap"]
        elif omit == "hp":
            del raw["hero"]["health"]
        elif omit == "control":
            del raw["hero"]["stunned"]
        elif omit == "team":
            del raw["player"]["team_name"]
        elif omit == "allies":
            del raw["minimap"]["o1"]
        elif omit == "ally_vision":
            del raw["minimap"]["o1"]["visionrange"]
        elif omit == "ally_position":
            del raw["minimap"]["o1"]["xpos"]
        elif omit == "position":
            del raw["hero"]["xpos"]
        elif omit == "arcade":
            raw["map"]["customgamename"] = "arcade"
        store.ingest(raw, received_t=t)
    store.ingest(payload(600, deaths=1, alive=False), received_t=600)
    assert "decision" not in store.memory["last_death"]
    assert "didn't see" in decisions.answer("Why did I die?", store.current, store.memory)


def test_choose_the_earlier_way_out_over_an_unrealistic_escape_at_three_percent_hp():
    store = GameStateStore()
    for t in range(592, 600):
        store.ingest(payload(t, hp=30 if t >= 595 else 750), received_t=t)
    frames = store.decisions.before(600)
    assert decisions.choose(frames, 600).clock == 594
    low = replace(frames[-1], enemies=1, allies=1, nearest_ally=250, hp=35)
    assert "take the next hit" in decisions.choose([low], 601).action


def test_pause_gap_respawn_and_match_boundary():
    store = GameStateStore()
    for t in range(590, 596):
        store.ingest(payload(t), received_t=t)
    paused = payload(595, threats=0)
    paused["map"]["paused"] = True
    for t in range(596, 800):
        store.ingest(paused, received_t=t)
    for t in range(596, 600):
        store.ingest(payload(t, control="hexed"), received_t=t + 300)
    store.ingest(payload(600, alive=False, deaths=1), received_t=900)
    assert "9:55" in store.memory["last_death"]["decision"]
    assert "hexed" in store.decisions.before(600)[-1].control
    assert store.decisions.before(600)[-1].tools["item_black_king_bar"] == -1
    store.ingest(payload(601, deaths=1), received_t=901)
    store.ingest(payload(602, deaths=2, alive=False), received_t=902)
    assert "decision" not in store.memory["last_death"]
    store.reset()
    assert not store.decisions.before(600) and not store.memory.get("last_death")
    for t in (592, 593, 594, 595, 599):
        store.ingest(payload(t), received_t=t)
    store.ingest(payload(600, deaths=1, alive=False), received_t=600)
    assert "decision" not in store.memory["last_death"]


def test_live_local_question_and_unprompted_death_switch():
    store, bus, lines = GameStateStore(), AdviceBus(), []
    bus.subscribe(lines.append)
    coach = Coach(CoachConfig(enabled=False), store, bus)
    play(store)
    coach.on_snapshot(store.current)
    assert len(lines) == 1 and "9:55" in lines[0].text and not lines[0].speak
    coach.suggest = SuggestConfig(deaths=False)
    coach.on_snapshot(store.current)
    assert len(lines) == 1
    store.ingest(payload(630, deaths=1), received_t=630)
    coach._question_on_loop("Hey Doty, why did I die?", None)
    assert lines[-1].asked and lines[-1].text == lines[0].text
    assert not decisions.answer("Why did I die to Drow's ultimate?", store.current, store.memory)
    assert coach.spend["looks"] == 0


@pytest.mark.parametrize("control", decisions.HARD_CONTROL)
def test_item_calls_blocked_even_if_control_arrives_during_synthesis(control):
    store = GameStateStore()
    bus = AdviceBus()
    coach = Coach(CoachConfig(enabled=False), store, bus)
    store.ingest(payload(594), received_t=594)
    snap = store.ingest(payload(595, hp=240), received_t=595)
    ctx = RuleContext(snap, store.previous, store, RulesConfig(), None, [])
    [rule] = list(SaveItems().evaluate(ctx))
    spoken = coach._speak("Use your BKB now.")
    assert rule.check_at_output and rule.recheck() and spoken.check_at_output and spoken.recheck()
    snap = store.ingest(payload(596, hp=150, control=control), received_t=596)
    assert not rule.recheck() and not spoken.recheck()
    assert not snap.ready_items() and not save_call(snap)
    for command in ("Use your Lotus Orb.", "BKB now!", "Glimmer yourself.", "Back up, then pop Manta."):
        assert coach._wrong_fact(command, snap)
    assert not mistimed_save("BKB is on cooldown.", snap)
    assert not mistimed_save("Don't press BKB while stunned.", snap)
    assert not mistimed_save("Manta now.", store.ingest(payload(599, control="silenced")))


def test_blind_audit_reads_just_the_cited_moment(tmp_path):
    rows = [{"t": t, "payload": payload(t, alive=t != 600, deaths=int(t == 600))} for t in range(590, 601)]
    (tmp_path / "gsi.jsonl").write_text("\n".join(map(json.dumps, rows)))
    [example] = list(audit.examples(tmp_path))
    assert audit.supported(*example)
    assert example[2].clock == 595
