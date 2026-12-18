"""Repeated reads by the rules, coach and HUD must agree, even after a caller edits its list."""

from doty.state import GameStateStore, Snapshot


def test_repeat_item_reads_share_frozen_records_but_own_their_lists():
    s = Snapshot({
        "hero": {"aghanims_scepter": True, "aghanims_shard": True},
        "items": {
            "slot5": {"name": "item_blink", "can_cast": True},
            "slot0": {"name": "item_branches"},
            "slot1": {"name": "item_branches"},
            "slot6": {"name": "item_ultimate_scepter", "can_cast": True},
            "stash5": {"name": "item_boots", "can_cast": True},
            "teleport0": {"name": "item_tpscroll", "can_cast": True},
            "neutral0": {"name": "empty"},
            "neutral1": {"name": "item_mysterious_hat", "can_cast": True},
        },
    })
    for attr in ("inventory", "backpack", "stash"):
        items = getattr(s, attr)
        first = items[0]
        items.clear()
        assert getattr(s, attr)[0] is first
    assert s.ready_items() == {"item_blink", "item_tpscroll", "item_mysterious_hat"}
    expected = ["item_branches", "item_branches", "item_blink", "item_ultimate_scepter", "item_boots",
                "item_aghanims_shard"]
    s.item_list().clear()
    s.all_item_names().clear()
    assert s.item_list() == expected
    assert s.all_item_names() == {*expected, "item_tpscroll", "item_mysterious_hat"}
    del s.raw["items"]["slot6"]  # the Scepter was consumed
    assert s.item_list()[-2:] == ["item_ultimate_scepter", "item_ultimate_scepter_2"]
    assert s.has_item("item_ultimate_scepter_2")


def test_snapshot_tracks_slot_changes_and_replacements_without_mutating_prior_reads():
    slot = {"name": "item_blink", "cooldown": 5, "can_cast": True}
    ability = {"name": "spell", "level": 1}
    s = Snapshot({"items": {"slot0": slot},
                  "abilities": {"ability10": {"name": "last"}, "ability2": ability, "extra": None}})
    old_item, old_spell = s.inventory[0], s.abilities[0]
    s.abilities.clear()
    assert s.abilities[0] is old_spell
    assert [a.name for a in s.abilities] == ["spell", "last"]
    assert not s.ready_items()
    slot["cooldown"] = 0
    ability["level"] = 2
    assert s.ready_items() == {"item_blink"} and old_item.cooldown == 5
    assert s.abilities[0].level == 2 and old_spell.level == 1
    s.raw["items"] = {"slot0": {"name": "empty"}}
    s.raw["abilities"] = {"ability2": {"name": "other"}}
    assert not s.inventory and not s.ready_items()
    assert [a.name for a in s.abilities] == ["other"]
    s.raw.update(items=None, abilities=[], hero=False, map=1, player="bad section")
    assert s.abilities == [] and s.inventory == []
    assert not s.has_hero and s.clock == 0 and s.gold == 0


def test_new_events_skips_corrupt_entries_and_deduplicates_valid_neighbors():
    store = GameStateStore()
    kill = {"event_type": "roshan_killed", "game_time": "92"}
    pickup = {"event_type": "aegis_picked_up", "game_time": 95, "player_id": 2}
    rows = [None, 7, {}, {"event_type": []}, kill, {**kill, "team": {}}, {**kill, "game_time": "bad"},
            {**kill, "game_time": float("inf")}, {**kill, "player_id": []}, pickup, kill]
    assert store.new_events(Snapshot({"map": {"events": rows}})) == [kill, pickup]
    assert store.new_events(Snapshot({"events": rows})) == []
    assert len(store.seen_events) == 2
