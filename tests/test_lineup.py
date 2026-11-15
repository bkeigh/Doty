"""Who's in the game: lineup votes, the hero-name check, late tips and drawings."""

import time

from doty.coach.llm import MOVED_FAR, SCREEN_MARKS_MAX_S, Coach
from doty.config import CoachConfig
from doty.advice import AdviceBus
from doty.knowledge.constants import Knowledge
from doty import lineup
from doty.lineup import Lineup, Sightings
from doty.marks import Mark
from doty.state import GameStateStore

R = ["sb", "jakiro", "cm", "axe", "lina"]
D = ["pudge", "lion", "pa", "sniper", "tiny"]


def test_one_read_confirms_nothing_two_agreeing_reads_do():
    lu = Lineup()
    assert lu.add(R, D, own="sb", team="radiant")
    assert lu.confirmed("radiant") == ["sb"] and lu.confirmed("dire") == []
    assert lu.add(R, D, own="sb", team="radiant")
    assert sorted(lu.confirmed("radiant")) == sorted(R) and sorted(lu.confirmed("dire")) == sorted(D)
    assert lu.complete and lu.side_of("jakiro") == "radiant" and lu.side_of("luna") is None


def test_a_read_with_the_sides_swapped_is_flipped_by_the_players_own_hero():
    lu = Lineup()
    lu.add(R, D, own="sb", team="radiant")
    lu.add(D, R, own="sb", team="radiant")  # the model put the player's team on the right
    assert lu.side_of("jakiro") == "radiant" and lu.side_of("lion") == "dire"


def test_misreads_dont_stick():
    lu = Lineup()
    # A full side without the player's hero is a misread and is dropped.
    assert not lu.add(["jakiro", "cm", "axe", "lina", "luna"], D, own="sb", team="radiant")
    lu.add(R, D, own="sb", team="radiant")
    lu.add(R, ["pudge", "lion", "pa", "sniper", "pugna"], own="sb", team="radiant")  # one wrong portrait
    lu.add(R, D, own="sb", team="radiant")
    assert "pugna" not in lu.confirmed("dire") and "tiny" in lu.confirmed("dire")
    # A hero read on both teams in one read counts for neither.
    lu2 = Lineup()
    lu2.add(["sb", "jakiro"], ["jakiro", "lion", "pa"], own="sb", team="radiant")
    lu2.add(["sb", "jakiro"], ["jakiro", "lion", "pa"], own="sb", team="radiant")
    assert lu2.side_of("jakiro") is None


# The game data's own minimap list ---------------------------------------------------------------------------------
# Shaped like two real matches (2026-11-12, the player on Dire): before the game all ten picked heroes are plain
# circles with team 2 whatever their side; in the game allies are "herocircle" every second and enemies
# "enemyicon" while in sight. Leftovers sit at the map's origin.
P = "npc_dota_hero_"
ALLIES = [P + n for n in ("spirit_breaker", "lina", "ogre_magi", "sven", "skywrath_mage")]  # dire, the player's team
ENEMIES = [P + n for n in ("huskar", "phantom_lancer", "doom_bringer", "legion_commander", "witch_doctor")]
STRATEGY, PRE, PLAYING = (f"DOTA_GAMERULES_STATE_{s}" for s in ("STRATEGY_TIME", "PRE_GAME", "GAME_IN_PROGRESS"))


def _unit(npc, icon, team, x=1200, y=-800):
    return {"unitname": npc, "image": icon, "team": team, "xpos": x, "ypos": y, "yaw": 0, "visionrange": 0}


def _minimap(*units):
    return {f"o{i}": u for i, u in enumerate(units)}


def _allies(own=ALLIES[0]):
    return [_unit(h, "minimap_herocircle_self" if h == own else "minimap_herocircle", 3) for h in ALLIES]


def _showcase(seen, extra=()):
    for _ in range(8):  # strategy time: the ten picks, every one "team 2"
        seen.observe(_minimap(*[_unit(h, "minimap_plaincircle", 2) for h in ALLIES + ENEMIES], *extra), STRATEGY,
                     "dire", 0)


def test_the_game_data_names_all_ten_before_the_horn():
    seen = Sightings()
    _showcase(seen)
    assert seen.facts(ALLIES[0], "dire") == {"radiant": [], "dire": [ALLIES[0]]}  # picks alone say no sides
    for second in range(lineup.ALLY_SECONDS):  # ten seconds of the pre-game: your own team is on your minimap
        assert seen.observe(_minimap(*_allies()), PRE, "dire", second)
        assert not seen.observe(_minimap(*_allies()), PRE, "dire", second)  # (ten updates a second count once)
    facts = seen.facts(ALLIES[0], "dire")
    assert facts["dire"][0] == ALLIES[0] and sorted(facts["dire"]) == sorted(ALLIES)
    assert sorted(facts["radiant"]) == sorted(ENEMIES)  # the other five of the ten, none of them seen yet
    assert seen.facts(ALLIES[0], "") == {"radiant": [], "dire": []}  # no team: nothing to anchor on


def test_leftovers_on_the_minimap_list_are_not_picks():
    seen = Sightings()
    hovered = _unit(P + "zuus", "minimap_plaincircle", 2, 0, 0)  # hovered in the draft
    last_game = _unit(P + "axe", "minimap_plaincircle", 2, 0, 0)  # a hero of the previous match, all game long
    _showcase(seen, extra=(hovered, last_game))
    for second in range(40):
        seen.observe(_minimap(*_allies(), last_game, _unit(P + "tinker", "minimap_ping_teleporting", 2),
                              {"unitname": "npc_dota_roshan", "image": "minimap_roshancamp", "team": 4}), PRE,
                     "dire", second)
    facts = seen.facts(ALLIES[0], "dire")
    assert sorted(facts["radiant"]) == sorted(ENEMIES) and sorted(facts["dire"]) == sorted(ALLIES)
    # An eleventh "pick" with a real place on the map: the list can't be the ten, so the enemies are the ones seen.
    odd = Sightings()
    _showcase(odd, extra=(_unit(P + "zuus", "minimap_plaincircle", 2),))
    for second in range(20):
        odd.observe(_minimap(*_allies(), _unit(ENEMIES[0], "minimap_enemyicon", 2)), PLAYING, "dire", second)
    assert odd.facts(ALLIES[0], "dire")["radiant"] == [ENEMIES[0]]


def test_enemies_are_the_ones_seen_when_doty_joins_mid_game_and_illusions_change_nothing():
    seen = Sightings()
    for second in range(600, 660):
        units = _allies()
        if second < 640:
            units.append(_unit(ENEMIES[0], "minimap_enemyicon", 2))  # their Huskar, in your lane
        if second < 603:
            units.append(_unit(ENEMIES[3], "minimap_enemyicon", 2))  # seen for three seconds: in the game
        if second < 602:
            units.append(_unit(ENEMIES[1], "minimap_enemyicon", 2))  # two: not yet
        if 620 <= second < 628:
            units.append(_unit(ALLIES[1], "minimap_enemyicon", 2))  # their illusion of your Lina
            units.append(_unit(ENEMIES[0], "minimap_herocircle", 3))  # your team's illusion of their Huskar
        if second >= 640:
            units.append(_unit(ENEMIES[2], "minimap_herocircle", 2))  # icon and team disagree: not counted
        seen.observe(_minimap(*units), PLAYING, "dire", second)
    facts = seen.facts(ALLIES[0], "dire")
    assert sorted(facts["dire"]) == sorted(ALLIES) and facts["radiant"] == [ENEMIES[0], ENEMIES[3]]
    # In the first seconds an enemy isn't settled before your own five are: an illusion of an ally can't pass as one.
    early = Sightings()
    for second in range(lineup.ENEMY_SECONDS + 1):
        early.observe(_minimap(*_allies(), _unit(ALLIES[1], "minimap_enemyicon", 2)), PLAYING, "dire", second)
    assert early.facts(ALLIES[0], "dire")["radiant"] == []


def test_the_game_data_outranks_the_screen_and_keeps_its_order():
    lu = Lineup()
    wrong = P + "pudge"  # (the real match: the top-bar reader called a Lina with another portrait "Pudge")
    for _ in range(3):
        lu.add(ENEMIES[:4] + [P + "sand_king"], [ALLIES[0], wrong], own=ALLIES[0], team="dire")
    assert wrong in lu.confirmed("dire") and P + "sand_king" in lu.confirmed("radiant")
    assert lu.know(ENEMIES, ALLIES) and lu.complete
    assert lu.confirmed("dire") == ALLIES and lu.confirmed("radiant") == ENEMIES
    assert lu.side_of(wrong) is None and lu.side_of(P + "sand_king") is None
    assert not lu.know(list(reversed(ENEMIES)), ALLIES[:1] + ALLIES[:0:-1])  # the same heroes in another order
    assert lu.confirmed("radiant") == ENEMIES
    # Part of a side known: the screen's reads fill the rest, never a hero the game data put on the other side.
    part = Lineup()
    part.know(ENEMIES[:2], ALLIES)
    for _ in range(2):
        part.add(ENEMIES + [ALLIES[1]], [ALLIES[0]], own=ALLIES[0], team="dire")
    assert part.confirmed("radiant") == ENEMIES and ALLIES[1] in part.confirmed("dire")


def test_the_coach_knows_the_lineup_from_the_game_data_with_no_ai_and_no_screenshot():
    names = {"spirit_breaker": "Spirit Breaker", "lina": "Lina", "ogre_magi": "Ogre Magi", "sven": "Sven",
             "skywrath_mage": "Skywrath Mage", "huskar": "Huskar", "phantom_lancer": "Phantom Lancer",
             "doom_bringer": "Doom", "legion_commander": "Legion Commander", "witch_doctor": "Witch Doctor"}
    kb = Knowledge()
    kb.heroes = {P + n: {"id": i, "localized_name": loc} for i, (n, loc) in enumerate(names.items(), start=1)}
    store = GameStateStore()
    coach = Coach(CoachConfig(enabled=False), store, AdviceBus(), kb)

    def update(state, clock, units, hero=True):
        raw = {"map": {"matchid": "7", "clock_time": clock, "game_time": clock + 200, "game_state": state},
               "player": {"team_name": "dire"}, "minimap": _minimap(*units)}
        if hero:
            raw["hero"] = {"name": ALLIES[0], "id": 1, "alive": True, "health": 600, "max_health": 600, "level": 1}
        coach.game_read(store.ingest(raw))

    for _ in range(8):
        update(STRATEGY, 0, [_unit(h, "minimap_plaincircle", 2) for h in ALLIES + ENEMIES], hero=False)
    assert "lineup" not in store.memory
    for clock in range(-60, -60 + lineup.ALLY_SECONDS):
        update(PRE, clock, _allies())
    assert store.memory["lineup_complete"]
    assert store.memory["lineup"]["dire"][0] == "Spirit Breaker" and "Lina" in store.memory["lineup"]["dire"]
    assert sorted(store.memory["lineup"]["radiant"]) == sorted(
        ["Huskar", "Phantom Lancer", "Doom", "Legion Commander", "Witch Doctor"])
    assert coach._phantom_heroes("Lina will stun for you") == set()


def _kb():
    kb = Knowledge()
    kb.heroes = {f"npc_dota_hero_{n}": {"id": i, "localized_name": loc} for i, (n, loc) in enumerate([
        ("spirit_breaker", "Spirit Breaker"), ("jakiro", "Jakiro"), ("crystal_maiden", "Crystal Maiden"),
        ("axe", "Axe"), ("lina", "Lina"), ("pudge", "Pudge"), ("lion", "Lion"),
        ("phantom_assassin", "Phantom Assassin"), ("sniper", "Sniper"), ("tiny", "Tiny"), ("pugna", "Pugna"),
        ("luna", "Luna")], start=1)}
    return kb


def test_hero_mentions_ignore_ordinary_words():
    kb = _kb()
    assert kb.hero_mentions("Back off: Lion and PA are missing, and Tiny can toss you.") == {
        "npc_dota_hero_lion", "npc_dota_hero_phantom_assassin", "npc_dota_hero_tiny"}
    assert kb.hero_mentions("a tiny gap; walk back to the lion statue") == set()


def _coach(kb):
    store = GameStateStore()
    store.ingest({"map": {"matchid": "1", "clock_time": 300, "game_state": "DOTA_GAMERULES_STATE_GAME_IN_PROGRESS"},
                  "player": {"team_name": "radiant"},
                  "hero": {"name": "npc_dota_hero_spirit_breaker", "id": 71, "alive": True, "health": 900,
                           "max_health": 1000, "xpos": 0, "ypos": 0, "level": 5}})
    return Coach(CoachConfig(), store, AdviceBus(), kb), store


def _confirm(coach, kb):
    rad = "Spirit Breaker, Jakiro, Crystal Maiden, Axe, Lina"
    dire = "Pudge, Lion, Phantom Assassin, Sniper, Tiny"
    for _ in range(2):
        coach._apply_lineup(f"LINEUP: radiant={rad} | dire={dire}", coach.store.current)


def test_tips_naming_heroes_not_in_the_game_are_caught():
    kb = _kb()
    coach, _ = _coach(kb)
    assert coach._phantom_heroes("Pugna will ward the lane") == set()  # can't tell before all ten are known
    _confirm(coach, kb)
    assert coach.store.memory["lineup_complete"]
    assert coach._phantom_heroes("Pugna and Luna are farming top") == {"npc_dota_hero_pugna", "npc_dota_hero_luna"}
    assert coach._phantom_heroes("Lion is missing; back off") == set()


def test_marked_heroes_are_colored_by_team_and_stale_drawings_dropped():
    kb = _kb()
    coach, store = _coach(kb)
    _confirm(coach, kb)
    snap = store.current
    t0 = time.perf_counter()
    marks = (Mark("circle", "screen", 0.5, 0.5, label="Jakiro", tone="danger"),
             Mark("circle", "minimap", 0.2, 0.2, label="Lion"),
             Mark("circle", "screen", 0.4, 0.4, label="Luna"),
             Mark("box", "screen", 0.1, 0.1, 0.2, 0.2, label="buy this"))
    vetted = coach._vet_marks(marks, snap, t0)
    assert [(m.label, m.tone) for m in vetted] == [("Jakiro", "good"), ("Lion", "danger"), ("buy this", "coach")]
    # Seconds later, screen drawings point at the wrong spot; the minimap ones still hold.
    late = coach._vet_marks(marks, snap, t0 - SCREEN_MARKS_MAX_S - 1)
    assert [m.space for m in late] == ["minimap"]
    # So does walking off: the camera moved.
    store.ingest({**store.current.raw, "hero": {**store.current.raw["hero"], "xpos": MOVED_FAR + 100}})
    moved = coach._vet_marks(marks, snap, t0)
    assert [m.space for m in moved] == ["minimap"]


def test_in_fight_follows_real_damage():
    store = GameStateStore()
    t = 100.0

    def tick(hp):
        nonlocal t
        t += 0.5
        store.ingest({"map": {"matchid": "1", "clock_time": 300}, "hero": {"name": "npc_dota_hero_axe", "id": 2,
                      "alive": True, "health": hp, "max_health": 1000}}, received_t=t)

    for hp in (1000, 1000, 990, 1000):
        tick(hp)
    assert not store.in_fight()
    for hp in (950, 880, 820):
        tick(hp)
    assert store.in_fight()
    for _ in range(12):  # six quiet seconds later it's over
        tick(820)
    assert not store.in_fight()
