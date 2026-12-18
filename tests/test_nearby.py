"""Who is near the player (nearby.py), and the coach's lines about it: "alone", "past the river", whose side a hero is
on. The fixture is a real moment (a match record, 2026-11-17, 18:50, the player Spirit Breaker on Dire): the coach
said "Walk back to your tower now, you're alone past the river and at 1195 HP." with Dragon Knight 307 units away
and Lich 414, on the player's own side of the map."""

from doty import nearby, triggers
from doty.advice import AdviceBus
from doty.bench.checks import wrong_map
from doty.bench.model import Context, Line, Match
from doty.coach import prompts
from doty.coach.llm import Coach
from doty.config import CoachConfig
from doty.knowledge.constants import Knowledge
from doty.lineup import wrong_side
from doty.state import GameStateStore, Snapshot

P = "npc_dota_hero_"
PLAYING = "DOTA_GAMERULES_STATE_GAME_IN_PROGRESS"


def _u(npc, icon, team, x, y, vision=800):
    return {"unitname": P + npc, "name": P + npc, "image": "minimap_" + icon, "team": team, "xpos": x, "ypos": y,
            "yaw": 0, "visionrange": vision}


def _minimap(*units):
    return {f"o{i + 100}": u for i, u in enumerate(units)}


# 18:50 of the real match, as the game data listed it (Dire is team 3).
REAL = _minimap(
    _u("drow_ranger", "plaincircle", 2, 0, 0, 0),  # leftover from the draft
    _u("lich", "herocircle", 3, 6027, 4241),
    _u("dragon_knight", "herocircle", 3, 5825, 4020),
    _u("spirit_breaker", "herocircle_self", 3, 6000, 3828),
    _u("lina", "herocircle", 3, 6743, 5835, 0),  # dead: no vision
    _u("witch_doctor", "herocircle", 3, 6075, 5850, 0),
    _u("spectre", "enemyicon", 2, 5867, 3660),  # in sight, beside the player
    _u("spectre", "enemyicon", 2, 5239, 4576, 0),  # markers frozen where it went into the fog
    _u("drow_ranger", "enemyicon", 2, 4609, 4320, 0),
    _u("crystal_maiden", "enemyicon", 2, 6801, 5535, 0),
)


def _snap(minimap=REAL, x=6000, y=3828, team="dire", alive=True, clock=1130):
    return Snapshot({"map": {"matchid": "7", "clock_time": clock, "game_state": PLAYING, "daytime": False},
                     "player": {"team_name": team},
                     "hero": {"name": P + "spirit_breaker", "id": 71, "alive": alive, "health": 1195,
                              "max_health": 2400, "xpos": x, "ypos": y, "level": 14},
                     "minimap": minimap})


def test_allies_and_enemies_near_the_player_from_the_game_data():
    near = nearby.read(_snap())
    assert [(a.npc, a.distance) for a in near.allies] == [(P + "dragon_knight", 260), (P + "lich", 414)]
    assert near.allies_listed == 4  # Lina and Witch Doctor are listed, but dead: not near anyone
    assert [e.npc for e in near.enemies] == [P + "spectre"]  # the frozen fog markers don't count
    assert not near.alone and len(near.allies_within()) == 2


def test_nothing_is_near_a_dead_hero_or_without_the_list():
    assert nearby.read(_snap(alive=False)) is None
    assert nearby.read(_snap(minimap={})) is None
    assert nearby.read(_snap(team="")) is None
    only_enemies = _minimap(_u("spectre", "enemyicon", 2, 5867, 3660))
    assert nearby.read(_snap(minimap=only_enemies)) is None  # allies are always listed: this list says nothing


def test_alone_means_no_living_ally_within_a_few_seconds_walk():
    far = _minimap(_u("lich", "herocircle", 3, 0, 0), _u("spirit_breaker", "herocircle_self", 3, 6000, 3828))
    near = nearby.read(_snap(minimap=far))
    assert near.alone and near.nearest_ally.npc == P + "lich"


def test_an_illusion_doesnt_pass_for_the_ally_and_an_enemy_illusion_still_warns():
    units = _minimap(_u("phantom_lancer", "herocircle", 3, 0, 0), _u("phantom_lancer", "herocircle", 3, 6010, 3830),
                     _u("spectre", "enemyicon", 2, 0, 0), _u("spectre", "enemyicon", 2, 6100, 3900))
    near = nearby.read(_snap(minimap=units))
    assert near.allies[0].pos == (0, 0) and near.alone  # the hero is listed first, its illusions after
    assert near.enemies[0].pos == (6100, 3900)  # the nearest one: an illusion beside you is still a warning


def test_the_coach_is_told_who_is_with_the_player():
    kb = Knowledge()
    kb.heroes = {P + n: {"id": i, "localized_name": loc} for i, (n, loc) in enumerate(
        [("lich", "Lich"), ("dragon_knight", "Dragon Knight"), ("spectre", "Spectre"), ("drow_ranger", "Drow Ranger"),
         ("crystal_maiden", "Crystal Maiden"), ("omniknight", "Omniknight"), ("venomancer", "Venomancer")], start=1)}
    store = GameStateStore()
    store.memory["lineup"] = {"radiant": ["Spectre", "Drow Ranger", "Omniknight", "Crystal Maiden", "Venomancer"],
                              "dire": ["Spirit Breaker", "Lich", "Dragon Knight", "Witch Doctor", "Lina"]}
    out = prompts.near_you(_snap(), store, kb, ["Venomancer (dead 12 s)"])
    assert out["alone"] is False
    assert out["allies_with_you"] == ["Dragon Knight, 260 away", "Lich, 414 away"]
    assert out["allies_not_on_map"] == 2
    assert out["enemies_on_minimap"][0].startswith("Spectre, 214 away")
    assert out["enemies_missing"] == ["Drow Ranger", "Omniknight", "Crystal Maiden"]  # Venomancer is dead


def test_prepared_calls_can_ask_whether_the_player_is_alone():
    facts = triggers.facts_for(_snap())
    assert facts["alone"] is False and facts["allies_near"] == 2 and facts["enemies_seen"] == 1
    [t] = triggers.parse("TRIGGER: alone and enemy_side => Walk back, you're alone.", 1130)
    assert t.state(facts, set()) is False
    assert "alone" not in triggers.facts_for(_snap(alive=False))  # (unknown: the call waits)


# What a line claims -----------------------------------------------------------------------------------------------
REAL_ALONE = [  # said in real matches, each with allies within 500 units
    "Walk back to your tower now, you're alone past the river and at 1195 HP.",
    "Walk back to your side now, you're low and alone.",
    "Stay on your side of the map; you're alone deep with no TP for the 2,668 gold you're holding.",
    "Stay with your team and farm the far side; you're too deep alone again.",
]
NOT_CLAIMS = [
    "Farm your lane with Undying and Lich, and walk back to tower if you're alone.",
    "Don't walk out alone; you're past the river with no Black King Bar.",
    "Stay with your Undying and Lich; don't push deep alone.",
    "Charge only at heroes who are alone, buy Boots first.",
    "Naga is alone on the far side.",
]


def test_lines_that_say_the_player_is_alone_right_now():
    assert all(nearby.claims_alone(t) for t in REAL_ALONE)
    assert not any(nearby.claims_alone(t) for t in NOT_CLAIMS)


def test_alone_with_an_ally_beside_you_is_wrong_and_said_alone_isnt():
    near = nearby.read(_snap())
    assert "Dragon Knight is 260 away" in nearby.false_alone(REAL_ALONE[0], near, lambda n: "Dragon Knight")
    lonely = nearby.read(_snap(minimap=_minimap(_u("spirit_breaker", "herocircle_self", 3, 6000, 3828),
                                                _u("lich", "herocircle", 3, 0, 0))))
    assert nearby.false_alone(REAL_ALONE[0], lonely) == ""
    assert nearby.false_alone("Farm the bottom triangle.", near) == ""


def test_past_the_river_on_your_own_side_is_wrong():
    assert "on their own" in nearby.wrong_place(REAL_ALONE[0], _snap())  # Dire, at (6000, 3828): home
    assert nearby.wrong_place(REAL_ALONE[0], _snap(x=-2000, y=-1500)) == ""  # really past the river
    assert nearby.wrong_place("Don't step past the river alone.", _snap()) == ""


def test_whose_side_a_line_puts_a_hero_on():
    sides = {"Sven": "ally", "Ogre Magi": "ally", "Huskar": "enemy", "Lion": "enemy", "PA": "enemy",
             "Dawnbreaker": "enemy", "Sniper": "ally", "Chaos Knight": "ally", "Dragon Knight": "enemy"}
    # a real draft look, with Dawnbreaker on the other team
    assert wrong_side("Your team has Dawnbreaker, Tusk, Sniper and you, so you're the offlaner.", sides) == [
        ("Dawnbreaker", "ally")]
    assert wrong_side("Stay near Huskar in lane.", sides) == [("Huskar", "ally")]
    assert wrong_side("Kill Sven when he's low.", sides) == [("Sven", "enemy")]
    assert wrong_side("Back off, Lion and Ogre Magi are missing.", sides) == [("Ogre Magi", "enemy")]
    for fine in ("Stay on your side near Sven and Ogre Magi; Huskar's Inner Fire silences.",
                 "Stay near Chaos Knight in the safe lane.",  # (not Dragon Knight: the whole name counts)
                 "Trade with Dragon Knight when he goes for a last hit.",
                 "Don't chase alone: Huskar and PA can kill you fast."):
        assert wrong_side(fine, sides) == [], fine


def test_the_coach_drops_a_tip_that_gets_the_map_or_the_sides_wrong():
    kb = Knowledge()
    kb.heroes = {P + n: {"id": i, "localized_name": loc} for i, (n, loc) in enumerate(
        [("spirit_breaker", "Spirit Breaker"), ("lich", "Lich"), ("dragon_knight", "Dragon Knight"),
         ("spectre", "Spectre")], start=1)}
    store = GameStateStore()
    store.ingest(_snap().raw)
    coach = Coach(CoachConfig(enabled=False), store, AdviceBus(), kb)
    coach.game_read(store.current)
    snap = store.current
    assert "Dragon Knight is 260 away" in coach._wrong_fact(REAL_ALONE[0], snap)
    tracker = coach._lineup(snap)
    tracker.know(["npc_dota_hero_spectre"], ["npc_dota_hero_spirit_breaker", "npc_dota_hero_lich"])
    assert "Spectre as an ally" in coach._map_wrong("Stay near Spectre and farm.", snap)
    assert "Lich as an enemy" in coach._map_wrong("Kill Lich first.", snap)
    assert coach._map_wrong("Stay near Lich and farm the jungle.", snap) == ""


def test_the_bench_scores_it():
    line = Line(clock=1130, text=REAL_ALONE[0], source="coach", ctx=Context(clock=1130, snap=_snap()))
    assert "alone" in wrong_map(line, Match(label="t"))
    assert wrong_map(Line(clock=1130, text="Farm the bottom triangle.", ctx=Context(clock=1130, snap=_snap())),
                     Match(label="t")) is None


def test_gank_risk_stays_quiet_when_you_push_with_two_allies():
    from doty.config import RulesConfig
    from doty.rules.base import RuleContext
    from doty.rules.survival import GankRisk

    def ctx(minimap):  # the player is Radiant, deep on Dire's side, at night, with no TP
        snap = Snapshot({"map": {"clock_time": 900, "daytime": False}, "player": {"team_name": "radiant"},
                         "hero": {"name": P + "spirit_breaker", "alive": True, "health": 400, "max_health": 1000,
                                  "xpos": 2000, "ypos": 1000}, "items": {}, "minimap": minimap})
        store = GameStateStore()
        store.current = snap
        return RuleContext(snap, None, store, RulesConfig(), None, [])

    me = _u("spirit_breaker", "herocircle_self", 2, 2000, 1000)
    two = _minimap(me, _u("lich", "herocircle", 2, 2300, 1100), _u("sven", "herocircle", 2, 1700, 800))
    assert list(GankRisk().evaluate(ctx(two))) == []
    one = _minimap(me, _u("lich", "herocircle", 2, 2300, 1100))
    assert len(list(GankRisk().evaluate(ctx(one)))) == 1


def test_a_death_with_nobody_around_is_a_lone_death():
    from doty.review import Death, death_causes
    from doty.state import HistoryPoint, death_summary

    points = [HistoryPoint(t, 600, 0.5, 0, True, allies_near=n) for t, n in ((1.0, 0), (2.0, 0))]
    assert "you were alone" in death_summary(points, None, 3.0)["allies_nearby"]
    company = points + [HistoryPoint(2.5, 600, 0.2, 0, True, allies_near=1)]  # (an ally who died first counts)
    assert death_summary(company, None, 3.0)["allies_nearby"].startswith("1 within")
    assert "alone" in death_causes(Death(clock=600, allies_near=0), "radiant")
    assert "alone" not in death_causes(Death(clock=600, allies_near=2), "radiant")
    assert "alone" not in death_causes(Death(clock=600), "radiant")  # (not known: no cause)
