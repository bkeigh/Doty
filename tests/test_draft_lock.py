"""Hero selection: a hero someone is only selecting (hovering) is not a pick. Only locked-in heroes are in the
draft the coach is told about, the lineup's first read and the Draft page's teams; a switch drops the old hero."""

from doty.advice import AdviceBus
from doty.coach.llm import Coach
from doty.config import CoachConfig
from doty.knowledge.constants import Knowledge
from doty.state import GameStateStore

P = "npc_dota_hero_"
SELECTION = "DOTA_GAMERULES_STATE_HERO_SELECTION"
STRATEGY = "DOTA_GAMERULES_STATE_STRATEGY_TIME"


def _coach():
    kb = Knowledge()
    kb.heroes = {P + n: {"id": i, "localized_name": loc} for n, i, loc in [
        ("spirit_breaker", 71, "Spirit Breaker"), ("juggernaut", 8, "Juggernaut"), ("lion", 26, "Lion"),
        ("axe", 2, "Axe"), ("pudge", 14, "Pudge"), ("luna", 48, "Luna")]}
    store = GameStateStore()
    return Coach(CoachConfig(enabled=False), store, AdviceBus(), kb), store


def _update(coach, store, hero_id, state=SELECTION):
    """One game-data update during the draft, as Dota sends it to a player: the own hero is an id with no name
    until strategy time, and 0 until they pick."""
    hero = {"id": 0} if not hero_id else {"facet": 0, "id": hero_id, "name": ""}
    if hero_id and state == STRATEGY:
        hero["name"] = next(k for k, h in coach.kb.heroes.items() if h["id"] == hero_id)
    raw = {"map": {"matchid": "9", "clock_time": -30, "game_state": state},
           "player": {"team_name": "radiant"}, "hero": hero, "draft": {}}
    coach.on_snapshot(store.ingest(raw))


def _names(draft):
    return {h for key in ("radiant", "dire") for h in draft[key]}


def test_a_hovered_hero_is_not_a_pick():
    coach, store = _coach()
    _update(coach, store, 0)
    coach._apply_draft("DRAFT: you=radiant | radiant=Axe | dire=Pudge, Lion | bans= | selecting=Juggernaut")
    d = store.memory["draft"]
    assert d["radiant"] == ["Axe"] and d["dire"] == ["Pudge", "Lion"] and d["selecting"] == ["Juggernaut"]
    assert d["own"] == ""  # the game data: the player hasn't locked in
    tracker = coach._lineup(store.current)  # (the draft read is the lineup's first vote)
    assert tracker.votes["radiant"][P + "juggernaut"] == 0 and tracker.votes["dire"][P + "juggernaut"] == 0
    assert tracker.votes["radiant"][P + "axe"] == 1
    # Read as both locked and hovered: not locked, until a read says so.
    coach._apply_draft("DRAFT: you=radiant | radiant=Axe, Juggernaut | dire=Pudge | bans= | selecting=Juggernaut")
    assert "Juggernaut" not in _names(store.memory["draft"])


def test_a_switch_before_locking_in_drops_the_old_hero():
    coach, store = _coach()
    _update(coach, store, 0)
    coach._apply_draft("DRAFT: you=radiant | radiant=Axe | dire=Pudge | bans= | selecting=Juggernaut")
    coach._apply_draft("DRAFT: you=radiant | radiant=Axe | dire=Pudge | bans= | selecting=Luna")
    d = store.memory["draft"]
    assert d["selecting"] == ["Luna"] and "Juggernaut" not in _names(d) | set(d["selecting"])
    # The player's own hero, if the game data's id changes, follows it: the old one leaves the team.
    _update(coach, store, 71)
    assert store.memory["draft"]["radiant"][0] == "Spirit Breaker"
    _update(coach, store, 8)
    d = store.memory["draft"]
    assert d["own"] == "Juggernaut" and d["radiant"][0] == "Juggernaut" and "Spirit Breaker" not in _names(d)


def test_a_lock_makes_it_a_pick():
    coach, store = _coach()
    _update(coach, store, 0)
    coach._apply_draft("DRAFT: you=radiant | radiant=Axe | dire=Pudge | bans= | selecting=Juggernaut, Spirit Breaker")
    assert "Spirit Breaker" in store.memory["draft"]["selecting"]
    coach._apply_draft("DRAFT: you=radiant | radiant=Axe, Juggernaut | dire=Pudge | bans= | selecting=Spirit Breaker")
    d = store.memory["draft"]
    assert d["radiant"] == ["Axe", "Juggernaut"] and d["selecting"] == ["Spirit Breaker"]
    # The player locks in: the game data says so on the next update, before the coach looks again.
    _update(coach, store, 71)
    d = store.memory["draft"]
    assert d["own"] == "Spirit Breaker" and d["radiant"] == ["Spirit Breaker", "Axe", "Juggernaut"]
    assert d["selecting"] == [] and d["screen"]
    # And it stays a pick when the next read comes in, even one that still shows it as the big preview.
    coach._apply_draft("DRAFT: you=dire | radiant=Axe | dire=Pudge | bans= | selecting=Spirit Breaker")
    d = store.memory["draft"]
    assert d["you"] == "radiant" and d["radiant"][0] == "Spirit Breaker" and d["selecting"] == []
    _update(coach, store, 71, STRATEGY)
    assert store.memory["draft"]["own"] == "Spirit Breaker"


def test_the_game_data_alone_fills_your_pick():
    coach, store = _coach()
    _update(coach, store, 0)
    assert "draft" not in store.memory  # nothing known yet
    _update(coach, store, 71)
    d = store.memory["draft"]
    assert d["you"] == "radiant" and d["radiant"] == ["Spirit Breaker"] and d["own"] == "Spirit Breaker"
    assert d["screen"] is False and d["dire"] == [] and d["selecting"] == []
