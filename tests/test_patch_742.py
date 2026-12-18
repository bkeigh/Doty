"""Patch 7.42 (Valve's notes, 2026-11-18): the timings, Roshan's shrinking respawn, items gone from the shop,
the map's moved mid towers and what the coach is told."""

from doty.coach import prompts
from doty.knowledge import cards, counters, mapgeo, timings
from doty.knowledge.constants import GONE_ITEMS, Knowledge
from doty.knowledge.judgement import OVERRIDES
from doty.rules.timers import RoshanAegis
from doty.state import GameStateStore


def test_the_timing_table_is_742s():
    by_key = {sp.key: sp for sp in timings.SPAWNS}
    assert timings.PATCH == "7.42"
    assert by_key["tormentor"].first == timings.TORMENTOR_FIRST_S == 900  # 15:00, was 20:00
    # Four neutral tiers: 0:00, 15:00, 30:00, 50:00 (Tier 5 is gone).
    assert [by_key[k].first for k in ("neutral_t2", "neutral_t3", "neutral_t4")] == [900, 1800, 3000]
    assert "neutral_t5" not in by_key
    summary = timings.prompt_summary()
    assert "first at 15:00" in summary and "Greater Horn of Battle" in summary
    assert "0:00, 15:00, 30:00 and 50:00" in summary and "2 charges" in summary
    assert "Glyph cooldown" not in summary and "35:00" not in summary


def test_roshan_comes_back_sooner_after_each_death():
    # The window spans both readings of "decreases by 1 minute every time Roshan is defeated".
    assert timings.roshan_respawn(1) == (420, 660)  # 7:00-11:00
    assert timings.roshan_respawn(2) == (360, 600)
    assert timings.roshan_respawn(3) == (300, 540)
    assert timings.roshan_respawn(4) == timings.roshan_respawn(9) == (300, 480)  # the 5:00 floor, plus 0-3:00
    assert timings.roshan_window(1200, kills=2) == (1560, 1800)
    assert timings.roshan_window(1200, turbo=True, kills=2) == (1380, 1500)  # Turbo: half
    assert timings.roshan_kills({}) == 1 and timings.roshan_kills({"roshan_kill_clocks": [900, 1500]}) == 2


def test_the_rule_counts_kills_once_each(monkeypatch):
    store = GameStateStore()
    mem = store.memory

    class Snap:
        clock, paused, has_hero = 1500, False, False

        @staticmethod
        def event_clock(ev):
            return ev["game_time"]

    class Ctx:
        snap, mem = Snap(), store.memory
        new_events = [{"event_type": "roshan_killed", "game_time": 900},
                      {"event_type": "roshan_killed", "game_time": 1490}]

    said = [a.text for a in RoshanAegis().evaluate(Ctx())]
    assert mem["roshan_kill_clocks"] == [900, 1490] and mem["roshan_killed_clock"] == 1490
    assert any("respawns 30:50–34:50" in t for t in said)  # the second kill: 6:00-10:00
    Ctx.new_events = [{"event_type": "roshan_killed", "game_time": 1490}]  # (seen again after a reconnect)
    list(RoshanAegis().evaluate(Ctx()))
    assert mem["roshan_kill_clocks"] == [900, 1490]


def test_items_gone_from_the_shop_are_never_a_build_target():
    assert {"javelin", "angels_demise", "helm_of_the_overlord"} <= GONE_ITEMS
    kb = Knowledge()
    kb.items = {"item_angels_demise": {"id": 1, "cost": 5600, "components": ["phylactery", "soul_booster"]},
                "item_caduceus": {"id": 2, "cost": 5400, "components": ["force_staff", "phylactery"]},
                "item_javelin": {"id": 3, "cost": 900}}
    assert not kb._is_build_target("item_angels_demise") and kb._is_build_target("item_caduceus")
    kb.item_popularity[8] = {"late_game_items": {"1": 50, "2": 40, "3": 30}}
    assert kb.bought_items(8) == {"item_caduceus"}
    assert not cards._finished("angels_demise", {"angels_demise": kb.items["item_angels_demise"]})
    assert all(item not in GONE_ITEMS for t in counters.TRAITS for item in t.items)


def test_the_map_has_742s_mid_towers_and_no_guessed_twin_gates():
    assert mapgeo.MAP_PATCH == "7.42"
    assert mapgeo.place("radiant_mid_t1") == (-1297, -1161) and mapgeo.place("dire_mid_t2") == (2680, 2296)
    assert mapgeo.place("twin_gate_top") is None and mapgeo.canonical("twin_gate_bot") == ""
    assert "twin_gate" not in prompts.SYSTEM_PROMPT


def test_the_coach_is_told_what_742_changed():
    assert "What this patch changed:" in prompts.SYSTEM_PROMPT
    for fact in ("Item Potency", "Javelin, Khanda, Helm of the Overlord", "Caduceus", "Bloodthorn lost its Pierce",
                 "Passive gold no longer grows"):
        assert fact in prompts.SYSTEM_PROMPT, fact


def test_742s_spell_corrections():
    assert OVERRIDES["dazzle_through_the_realm"][0]["hostile"] is False
    assert OVERRIDES["lycan_pack_hunter"][0] == {"dispel": "none"}
