"""Your games (knowledge/games.py): a summary of each game kept on this PC, the habits read from them, the profile
the coach is given, and the backfill from OpenDota."""

import json
import time

from doty.advice import AdviceBus
from doty.coach import Coach
from doty.config import CoachConfig
from doty.knowledge import games
from doty.review import Death, MatchRecorder, Review
from doty.sim import ScriptedMatch
from doty.state import GameStateStore

from .conftest import TOKEN

JUGG = 8
AXE = 2


def review(**kw):
    base = dict(match_id="777", hero="npc_dota_hero_juggernaut", hero_id=JUGG, team="radiant", won=True,
                duration=1800, kda=(5, 3, 7), lh_10=48, gpm=600, xpm=700, mode="normal", role="core",
                saved_at=time.time(), items=[("Battle Fury", 840)],
                deaths=[Death(clock=300, causes=["no_tp", "enemy_side"]), Death(clock=1200, causes=["unspent_gold"])],
                practice={"key": "lh10", "hit": True}, plan={"milestones": [{"label": "a", "state": "done"},
                                                                            {"label": "b", "state": "missed"}]},
                enemies=[AXE, 5])
    base.update(kw)
    return Review(**base)


def game(when, won=True, deaths=None, mode="normal", hero=JUGG, enemies=(), lh10=None, source="doty", kda_d=None):
    deaths = deaths or []
    return {"when": when, "source": source, "mode": mode, "hero_id": hero, "role": "core", "won": won,
            "duration": 1800, "recorded_from": 0, "kda": [3, len(deaths) if kda_d is None else kda_d, 4],
            "lh10": lh10, "deaths": [{"clock": c, "causes": causes} for c, causes in deaths],
            "enemies": list(enemies)}


def test_a_game_doty_watched_becomes_one_summary():
    e = games.entry_from_review(review())
    assert e["source"] == "doty" and e["hero_id"] == JUGG and e["won"] is True and e["kda"] == [5, 3, 7]
    assert e["deaths"] == [{"clock": 300, "causes": ["no_tp", "enemy_side"]},
                           {"clock": 1200, "causes": ["unspent_gold"]}]
    assert e["enemies"] == [AXE, 5] and e["focus"] == {"key": "lh10", "hit": True}
    assert e["plan"] == {"made": 1, "total": 2}
    assert "match_id" not in e and "777" not in json.dumps(e)
    assert games.entry_from_review(review(demo=True)) is None
    assert games.entry_from_review(review(won=None)) is None  # (Doty stopped before the end)


def test_a_game_is_kept_once_and_the_file_holds_no_match_id(tmp_path):
    path = tmp_path / "games.json"
    watched = games.entry_from_review(review())
    thin = games.entry_from_opendota({"match_id": 777, "hero_id": JUGG, "player_slot": 1, "radiant_win": True,
                                      "game_mode": 23, "duration": 1500, "kills": 5, "deaths": 3, "assists": 7,
                                      "start_time": 1_700_000_000})
    assert thin["mode"] == "turbo" and thin["won"] is True and thin["source"] == "opendota"
    assert games.add([watched], path, ["777"]) == 1
    assert games.add([thin], path, [777]) == 0  # the same game: Doty's own summary stays
    book = games.load(path)
    assert len(book["games"]) == 1 and book["games"][0]["source"] == "doty"
    text = path.read_text(encoding="utf-8")
    assert "777" not in text  # (a salted hash names the game)
    salt = book["salt"]
    assert games.load(path)["salt"] == salt  # the salt stays with the file
    assert games.add([thin], path, [778]) == 1
    dire = games.entry_from_opendota({"hero_id": 1, "player_slot": 130, "radiant_win": True})
    assert dire["won"] is False and dire["mode"] == "normal"
    assert games.entry_from_opendota({"hero_id": 0, "radiant_win": True}) is None


def test_the_backfill_reads_your_history_once_a_day(tmp_path):
    path = tmp_path / "games.json"
    asked = []

    class Stats:
        def _fetch(self, url):
            asked.append(url)
            return [{"match_id": 900 + i, "hero_id": JUGG, "player_slot": 0, "radiant_win": i % 2 == 0,
                     "game_mode": 23, "duration": 1500, "kills": 2, "deaths": 4, "assists": 6,
                     "start_time": 1_700_000_000 + i} for i in range(12)]

    assert games.backfill(Stats(), 4321, path) == 12
    assert "/players/4321/matches?" in asked[0] and "significant=0" in asked[0] and "project=game_mode" in asked[0]
    assert games.backfill(Stats(), 4321, path) == 0 and len(asked) == 1  # (once a day)
    assert games.backfill(Stats(), 4321, path, force=True) == 0 and len(asked) == 2  # (nothing new)
    assert "4321" not in path.read_text(encoding="utf-8")
    assert games.backfill(Stats(), 0, path) == 0


def test_habits_compare_lately_with_before_and_never_mix_modes():
    old = [game(i, deaths=[(200, ["no_tp"]), (900, ["enemy_side"])], lh10=40) for i in range(10)]
    new = [game(100 + i, deaths=[(900, ["enemy_side"]), (1000, ["enemy_side"])], lh10=55) for i in range(10)]
    turbo = [game(300 + i, mode="turbo", deaths=[(100, ["no_tp"])] * 6) for i in range(10)]
    found = {h["key"]: h for h in games.habits(old + new + turbo, "normal")}
    assert found["no_tp"]["rate"] == 0.0 and found["no_tp"]["before"] == 1.0 and found["no_tp"]["trend"] == "better"
    assert found["enemy_side"]["rate"] == 2.0 and found["enemy_side"]["trend"] == "worse"
    assert found["early_deaths"]["text"] == "deaths before 10:00" and found["early_deaths"]["rate"] == 0.0
    assert found["lh10"]["rate"] == 55.0 and found["lh10"]["trend"] == "better"
    assert found["deaths"]["rate"] == 2.0  # (no Turbo game counted: those have six each)
    turbo_found = {h["key"]: h for h in games.habits(old + new + turbo, "turbo")}
    assert turbo_found["early_deaths"]["text"] == "deaths before 5:00" and turbo_found["early_deaths"]["rate"] == 6.0
    # Death habits only from games Doty watched from the start: joined at 20:00, the deaths it saw aren't the game's.
    late = [dict(game(500 + i, deaths=[(1300, ["no_tp"])]), recorded_from=1200) for i in range(5)]
    assert "no_tp" not in {h["key"] for h in games.habits(late, "normal")}
    assert games.habits(old[:2], "normal") == []  # (too few games to say)


def test_the_profile_names_this_hero_these_enemies_and_the_costliest_habits():
    played = ([game(i, won=i % 3 != 0, deaths=[(900, ["enemy_side"]), (1000, ["no_tp"])], enemies=[AXE])
               for i in range(9)] + [game(20 + i, hero=11, won=False, source="opendota", kda_d=9) for i in range(4)])
    names = {JUGG: "Juggernaut", AXE: "Axe", 11: "Shadow Fiend"}
    text = games.profile_text(played, "normal", JUGG, "core", [AXE, 99], names.get)
    lines = text.splitlines()
    assert lines[0] == "Your games (this player's own history, kept by Doty: 13 normal games):"
    assert lines[1] == "- Won 46% of the last 13."
    assert lines[2] == "- On Juggernaut: 9 games, won 67%, 2.0 deaths a game."
    assert "died deep on the enemy's side of the map: 1.0" in lines[3] and "died with no TP scroll: 1.0" in lines[3]
    assert "- Against Axe: 9 games, won 67%, 2.0 deaths a game." in lines
    assert not any("hero 99" in line for line in lines)  # (never met: not said)
    assert lines[-1].startswith("This is their history")
    assert games.profile_text(played[:2], "normal", JUGG) == ""
    assert games.profile_text(played, "turbo", JUGG) == ""


def test_a_finished_game_joins_your_games(tmp_path):
    store, rec = GameStateStore(), MatchRecorder(None, out_dir=tmp_path)
    rec.games_book = tmp_path / "games.json"
    match = ScriptedMatch(match_id="4242", end_clock=700)
    while match.s.clock < 705:
        match.step(1.0)
        rec.on_snapshot(store.ingest(match.payload(TOKEN), received_t=match.s.clock + 1000.0), store)
    [entry] = games.games(rec.games_book)
    assert entry["source"] == "doty" and entry["won"] is True and entry["hero_id"] == JUGG
    assert len(entry["deaths"]) == 1 and entry["lh10"] == 50
    # The demo isn't you, and "Remember your games" off keeps nothing.
    store, demo = GameStateStore(), MatchRecorder(None, out_dir=tmp_path)
    demo.games_book = tmp_path / "demo.json"
    off = MatchRecorder(None, out_dir=tmp_path)
    off.games_book, off.remember_games = tmp_path / "off.json", False
    for recorder, mid in ((demo, "doty-sim-1"), (off, "4343")):
        store, match = GameStateStore(), ScriptedMatch(match_id=mid, end_clock=700)
        while match.s.clock < 705:
            match.step(1.0)
            recorder.on_snapshot(store.ingest(match.payload(TOKEN), received_t=match.s.clock + 1000.0), store)
    assert games.games(demo.games_book) == [] and games.games(off.games_book) == []


def test_the_coach_reads_your_games_in_its_brief(tmp_path):
    path = tmp_path / "games.json"
    games.add([game(i, deaths=[(900, ["enemy_side"])]) for i in range(6)], path, list(range(6)))
    store = GameStateStore()
    match = ScriptedMatch(match_id="4242")
    match.step(300)
    snap = store.ingest(match.payload(TOKEN))
    coach = Coach(CoachConfig(), store, AdviceBus(), None)
    assert "Your games" not in coach._brief(snap)  # (no book: "Remember your games" is off)
    coach.games = games.Book(path)
    brief = coach._brief(snap)
    assert "Your games (this player's own history" in brief and "On hero 8: 6 games" in brief
    assert coach._brief(snap) == brief  # (worked out once while nothing changes)
    games.add([game(50, deaths=[])], path, [50])
    assert "7 normal games" in coach._brief(snap)  # (the file changed: read again)
