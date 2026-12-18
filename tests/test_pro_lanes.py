"""End-to-end learning from parsed pro lanes, then these facts in a visible, settled lane."""

import copy
import json
import time
import urllib.parse

from doty.advice import AdviceBus
from doty.coach import Coach, prompts
from doty.config import CoachConfig
from doty.knowledge import build, lane_coach, mode, pro_lanes, roles, study
from doty.knowledge.constants import Knowledge
from doty.rules.progression import ProLaneLesson
from doty.state import GameStateStore, IN_PROGRESS

from .test_game_sense import _ctx
from .test_nearby import _minimap, _u


def _context():
    return dict(heroes={str(i): {"name": f"hero{i}", "attack_type": "Melee" if i == 6 else "Ranged"}
                        for i in range(1, 12)}, items={"magic_wand": {}, "boots": {}},
                hero_abilities={"hero1": {"abilities": ["bolt", "wind", "rush"]}},
                ability_ids={"1": "bolt", "2": "wind", "3": "rush"}, patch_ts=1000, patch="9.99a")


def _game(i, *, foe=6, skill=2, when=420):
    players = [[n, slot, lane, farm, [], []] for n, slot, lane, farm in [
        (1, 0, 2, 600), (2, 1, 1, 700), (3, 2, 3, 500), (4, 3, 3, 300), (5, 4, 1, 250),
        (foe, 128, 2, 650), (7, 129, 1, 700), (8, 130, 3, 550), (9, 131, 3, 350), (10, 132, 1, 220)]]
    players[0][4:] = [[1, 2, 3, skill, 2, 1, 3, 3], [["boots", when], ["boots", 1080]]]
    return dict(played=1100 + i, mode=2, roster=players)


def _games(*, improve=True):
    # 36 earlier fixtures, 12 held out. The fourth point and boot timing
    # against #6 differ from the most frequent skill and median at this position.
    return [_game(i) if i < 12 or (i >= 36 and improve)
            else _game(i, foe=11 if i < 36 else 6, skill=1, when=660) for i in range(48)]


def test_fixed_time_split_matches_roles_and_counts_once():
    raw = _games()
    # Opponent #7 only in lineup, a different lane. Reject duplicates, malformed
    # replays, pre-patch games, future games and Turbo even with identical spells.
    noise = [dict(raw[0], mode=23, played=1010), dict(raw[0], played=999), dict(raw[0], played=2001),
             dict(raw[0], roster=raw[0]["roster"][:-1]), {"played": "broken"}, {}, None]
    model = pro_lanes.build(raw + raw + noise, _context(), 2000)
    assert model["games"] == 48 and model["train"] == 36 and model["split"] == 1136
    assert "1/2/7" not in model["lanes"] and "1/1/6" not in model["lanes"]
    choice = model["lanes"]["1/2/6"]
    assert choice["skill"]["key"] == "wind" and choice["skill"]["point"] == 4
    assert choice["skill"]["usual"] == "bolt" and choice["skill"]["hits"] == 12
    assert choice["skill"]["role_hits"] == 0
    assert choice["time"]["by"] == 420 and choice["time"]["usual_by"] == 660
    assert choice["time"]["mae"] == 0 and choice["time"]["role_mae"] == 240
    assert pro_lanes.build(raw[::-1], _context(), 2000) == model
    assert not pro_lanes.build(raw[:12], _context(), 2000)["lanes"]


def test_later_games_veto_differences_without_changing_the_training_choices():
    model = pro_lanes.build(_games(improve=False), _context(), 2000)
    assert model["split"] == 1136
    assert model["validation"]["skill"]["value"] == 0
    assert model["validation"]["skill"]["baseline"] > 0
    assert model["validation"]["time"]["deployed"] == 0
    assert all("skill" not in lane and "time" not in lane for lane in model["lanes"].values())


def test_sampling_handles_both_side_lanes_and_the_two_support_positions():
    for lane, role, farm, opposing in ((1, 1, 600, (8, 9)), (3, 3, 600, (7, 10)),
                                       (1, 5, 180, (8, 9)), (3, 4, 180, (7, 10))):
        roster = _game(1)["roster"]
        roster[0][2:4] = [lane, farm]
        row, = pro_lanes._roster(roster, _context(), 1500)
        assert row.role == role and row.enemies == opposing


def test_daily_shared_query_uses_exact_patch_times_and_stores_only_aggregates(tmp_path):
    urls = []

    def fetch(url):
        urls.append(urllib.parse.unquote(url))
        return {"rows": _games()}

    s = study.Study(tmp_path, fetch=fetch, now=lambda: 2000, sleep=lambda _: None)
    s.context = _context
    first = s.lanes()
    assert first["games"] == 48 and s.lanes() == first and len(urls) == 1
    assert "m.game_mode=2" in urls[0] and "m.start_time >= 1000" in urls[0]
    assert "mp.patch='9.99'" in urls[0] and "account_id" not in urls[0]
    persisted = (tmp_path / pro_lanes.CACHE_FILE).read_text()
    for private in ("roster", "match_id", "account", "player_slot", "purchase_log"):
        assert private not in persisted


def _patch(cache, name="7.42a", started=1795507200):
    (cache / "patchnoteslist.json").write_text(json.dumps({
        "patches": [{"patch_number": name, "patch_timestamp": started}]}), encoding="utf-8")


def test_shipped_report_needs_the_exact_valve_patch_and_includes_rejections(tmp_path):
    assert pro_lanes.load(tmp_path) is None
    _patch(tmp_path)
    result = pro_lanes.load(tmp_path)
    assert result["mode"] == 2 and result["train"] < result["games"]
    assert result["start"] <= result["first"] < result["split"] <= result["last"] <= result["built"]
    assert result["lanes"] and result["source"].startswith("OpenDota")
    for k, stats in result["validation"].items():
        retained = sum(k in v for v in result["lanes"].values())
        assert stats["deployed"] == retained <= stats["accepted"] <= stats["candidates"]
        if k == "time" and stats["value"] >= stats["baseline"]:
            assert not retained
    _patch(tmp_path, "7.42b")
    assert pro_lanes.load(tmp_path) is None
    _patch(tmp_path, started=1795507201)
    assert pro_lanes.load(tmp_path) is None


SK, ES = "npc_dota_hero_sand_king", "npc_dota_hero_earthshaker"
STORM, STUN = "sandking_sand_storm", "sandking_burrowstrike"


def _live(tmp_path):
    _patch(tmp_path)
    kb = Knowledge(tmp_path)
    kb.mode = mode.Mode("normal", "setting")
    kb.heroes = {SK: dict(id=16, localized_name="Sand King"), ES: dict(id=7, localized_name="Earthshaker",
                                                                     attack_type="Melee")}
    kb.items = {"item_phase_boots": {"dname": "Phase Boots", "cost": 1500}}
    kb.ability_info = {STORM: {"dname": "Sand Storm"}, STUN: {"dname": "Burrowstrike"}}
    kb.ability_ids = {"1": STORM, "2": STUN}
    kb.skill_rows = {16: [dict(lvl=i, ab=a, n=20) for i, a in enumerate((1, 2, 2, 1, 2), 1)]}
    store = GameStateStore()
    return store, kb


def _lane(store, kb, clock, *, vision=800, sure=True):
    s = store.ingest({"map": {"matchid": "7", "clock_time": clock, "game_state": IN_PROGRESS},
                      "player": {"team_name": "radiant"},
                      "hero": {"name": SK, "id": 16, "alive": True, "level": 4, "health": 900,
                               "max_health": 900, "xpos": 40, "ypos": 50},
                      "minimap": _minimap(_u("lich", "herocircle", 2, 400, 100),
                                          _u("earthshaker", "enemyicon", 3, 750, 650, vision)),
                      "abilities": {"ability0": {"name": STORM, "level": 1},
                                    "ability1": {"name": STUN, "level": 1},
                                    "ability2": {"name": "another_skill", "level": 1}}}, time.perf_counter())
    store.memory["role"] = kb.role = roles.Role(2, "mid", True, sure)
    store.memory["mode"] = kb.mode
    build.observe(s, store, kb)
    return s


def test_no_fog_or_transient_visits_and_no_early_role_guess(tmp_path):
    store, kb = _live(tmp_path)
    for t in range(201, 266):
        _lane(store, kb, t, vision=0)
    for _ in range(30):
        _lane(store, kb, 270)
    assert kb.lane_lesson is None
    for t in range(271, 301):
        _lane(store, kb, t, sure=False)
    assert kb.lane_lesson is None
    _lane(store, kb, 301)
    assert kb.lane_lesson.foe == ES
    _lane(store, kb, 90)
    assert kb.lane_lesson is None  # rewind, no stale evidence


def test_visible_lane_works_from_packaged_fallback_with_ai_off_and_respects_turbo(tmp_path):
    store, kb = _live(tmp_path)
    for t in range(240, 271):
        s = _lane(store, kb, t, sure=t >= 270)
    lesson = kb.lane_lesson
    assert lesson.exact and lesson.patch == "7.42a"
    assert "Earthshaker" in prompts.hero_card(s, store, kb, kb.mode)
    bus, heard = AdviceBus(), []
    bus.subscribe(heard.append)
    coach = Coach(CoachConfig(enabled=False), store, bus, kb)
    coach._question_on_loop("What do pros do in this lane?", None)
    assert heard and heard[-1].asked and coach.spend["looks"] == 0
    assert "Earthshaker" in heard[-1].text and "Sand Storm" in heard[-1].text
    assert "Phase Boots" in heard[-1].text and "7.42a" in heard[-1].text
    assert kb.next_skill(s) == STORM
    ctx = _ctx(store, kb)
    ctx.topics_off = {"skills"}
    assert not list(ProLaneLesson().evaluate(ctx))
    ctx.topics_off = set()
    call, = list(ProLaneLesson().evaluate(ctx))
    assert "10/17" in call.text and not call.speak and "Earthshaker" in call.text
    assert not list(ProLaneLesson().evaluate(ctx))
    kb.skipped["item_phase_boots"] = "no"
    assert "Phase Boots" not in lesson.evidence(kb, s)
    kb.mode = mode.Mode("turbo", "match")
    _lane(store, kb, 272)
    answer = lane_coach.answer("What's my lane matchup?", s, kb)
    assert "Turbo" in answer and "7.42a" not in answer and "Phase Boots" not in answer
    assert kb.next_skill(s) == STUN


def test_practice_examples_cannot_change_other_roles_modes_or_custom_builds(tmp_path):
    from .test_card_wiring import JUGG, _carded, CORE

    kb = _carded(tmp_path)
    kb.role, kb.mode = CORE, mode.Mode("normal", "setting")
    plan = kb.build_plan(JUGG, 350)
    assert "item_blink" not in plan
    kb.lane_lesson = lane_coach.Lesson(8, 1, ES, "Melee", True, "9.99a", {
        "time": {"key": "blink", "by": 745}, "item": {"key": "invis_sword"}})
    assert kb.typical_time(8, "item_blink") == 745 and kb.typical_time(1, "item_blink") is None
    assert kb.build_plan(JUGG, 350)[0] == "item_phase_boots"
    kb.custom_plan[JUGG] = ["item_bfury"]
    assert kb.build_plan(JUGG, 350)[0] == "item_bfury"
    kb.mode = mode.Mode("turbo", "setting")
    assert kb.typical_time(8, "item_blink") is None


def test_corrupt_report_cannot_supply_a_tip(tmp_path):
    store, kb = _live(tmp_path)
    data = copy.deepcopy(pro_lanes.load(tmp_path))
    data["built"] = max(int(time.time()), data["built"])  # exercise the cache even after bundle + 3 days
    for lane in data["lanes"].values():
        lane["skill"] = {"key": "unknown", "point": "bogus"}
    pro_lanes.save(data, tmp_path / pro_lanes.CACHE_FILE)
    for t in range(240, 271):
        _lane(store, kb, t, sure=t >= 270)
    assert not kb.lane_lesson.lane
