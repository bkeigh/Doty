"""Your games: a short summary of every game you play, kept on this PC, and the habits Doty reads from them.

The AI can't hold hundreds of games in its head, and doesn't need to. Doty keeps the memory and hands the AI the
slice that matters for this game (`profile_text`, in the match brief):

1. **One summary per game, kept** (`entry_from_review` for a game Doty watched, `entry_from_opendota` for one it
   didn't): the mode, hero, role, result, length, K/D/A, last hits, GPM and XPM; from Doty's own games also every
   death with its causes (no TP scroll, deep on their side, soon after a warning, holding unspent gold, staying in
   a lost fight), the big items and when, the enemy heroes, the practice focus and the match plan's milestones.
   About 1 KB a game; the last `KEEP` games.
2. **Habits, worked out by code** (`habits`): per game over your recent games against the ones before, so a habit
   shows whether it is getting better or worse. Turbo and normal games are never mixed.
3. **A profile for this game** (`profile_text`): your record on this hero and against the heroes in this game, and
   the habits that cost you most, in a few lines. The coach and the match plan read it.
4. **Your history from OpenDota** (`backfill`): the games Doty didn't watch, from the same public match data the
   Profile page shows (Dota's "Expose Public Match Data" must be on). One request, at most once a day.

The file (`%LOCALAPPDATA%\\Doty\\games.json`) holds no match id, account id or name: a game is known by a salted
hash of its match id (so a game seen by Doty and again in the backfill is kept once), and the salt lives only in
that file. "Delete records" in Settings removes it with the match records.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import statistics
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from ..config import LOG_DIR
from . import mode as game_mode

if TYPE_CHECKING:
    from ..review import Review
    from .stats import Stats

BOOK_FILE = LOG_DIR.parent / "games.json"
FORMAT = 1
KEEP = 2000
RECENT = 10  # a habit's "lately": the last this many games it was measured in
MIN_GAMES = 3  # fewer measured games than this: the habit isn't said
BACKFILL_EVERY_S = 24 * 3600
BACKFILL_LIMIT = 500
FOLLOW_MIN_CALLS = 2  # a game with fewer judged calls says too little about how often you follow them
EARLY_S = 600  # a death before 10:00 (a Turbo game's 5:00) is an early death
OPENDOTA_FIELDS = ("hero_id", "game_mode", "radiant_win", "player_slot", "duration", "kills", "deaths", "assists",
                   "start_time", "last_hits", "gold_per_min", "xp_per_min", "lane_role")
_lock = threading.Lock()  # the book is written from the match's end and from the backfill thread

# Death causes (review.CAUSE_TEXT), as a habit is named, worst first when they tie.
CAUSES = {"after_warning": "died within 20 s of a warning from Doty",
          "low_hp_fight": "stayed in a fight on low HP and died",
          "no_tp": "died with no TP scroll",
          "enemy_side": "died deep on the enemy's side of the map",
          "unspent_gold": "died holding 2,000+ unspent gold",
          "alone": "died with no ally within a few seconds' walk"}


# the book ----------------------------------------------------------------------------------------------------------
def load(path: Path | None = None) -> dict[str, Any]:
    """The whole book: {"format", "salt", "backfilled", "games"} (a fresh one when there's no file yet)."""
    try:
        data = json.loads(Path(path or BOOK_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    games = data.get("games")
    data["games"] = [g for g in games if isinstance(g, dict)] if isinstance(games, list) else []
    if not isinstance(data.get("salt"), str) or len(data["salt"]) < 16:
        data["salt"] = secrets.token_hex(16)
    if not isinstance(data.get("backfilled"), dict):
        data["backfilled"] = {}
    data["format"] = FORMAT
    return data


def games(path: Path | None = None) -> list[dict[str, Any]]:
    return load(path)["games"]


def save(book: dict[str, Any], path: Path | None = None) -> bool:
    path = Path(path or BOOK_FILE)
    book["games"] = sorted(book["games"], key=lambda g: g.get("when") or 0)[-KEEP:]
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        part.write_text(json.dumps(book, separators=(",", ":")), encoding="utf-8")
        part.replace(path)
        return True
    except OSError as exc:
        print(f"[doty] couldn't save your games ({exc.__class__.__name__})")
        return False


# The opt-in belongs to the same book as its measurements. Deleting the book or stopping
# practice invalidates a pending cue immediately, including one already queued for speech.
practice_revision = 0


def set_practice(plan: dict | None, path: Path | None = None) -> bool:
    global practice_revision
    with _lock:
        book = load(path)
        if plan:
            book["training"] = plan
        else:
            book.pop("training", None)
        if not save(book, path):
            return False
        practice_revision += 1
        return True


def key_for(salt: str, match_id: Any) -> str:
    """A game's name in the book: a salted hash of its match id (the id itself isn't kept)."""
    return hashlib.sha256(f"{salt}:{match_id}".encode()).hexdigest()[:20]


def add(entries: list[dict[str, Any]], path: Path | None = None, match_ids: list[Any] | None = None) -> int:
    """Add games (each with its match id in `match_ids`, same order), keeping a game already there once: a game Doty
    watched replaces the backfill's thinner summary of it, never the other way round. Returns how many were new."""
    with _lock:
        book = load(path)
        by_key = {g.get("key"): i for i, g in enumerate(book["games"])}
        new = 0
        for entry, match_id in zip(entries, match_ids or [None] * len(entries)):
            entry = dict(entry)
            entry["key"] = key_for(book["salt"], match_id if match_id is not None else
                                   f"local-{entry.get('when')}-{entry.get('hero_id')}")
            at = by_key.get(entry["key"])
            if at is None:
                by_key[entry["key"]] = len(book["games"])
                book["games"].append(entry)
                new += 1
            elif entry.get("source") == "doty" or book["games"][at].get("source") != "doty":
                book["games"][at] = {**book["games"][at], **entry}
        save(book, path)
        return new


def delete(path: Path | None = None) -> bool:
    global practice_revision
    try:
        with _lock:
            Path(path or BOOK_FILE).unlink(missing_ok=True)
            practice_revision += 1
        return True
    except FileNotFoundError:
        return False
    except OSError as exc:
        print(f"[doty] couldn't delete your games ({exc.__class__.__name__})")
        return False


# entries -----------------------------------------------------------------------------------------------------------
def entry_from_review(review: "Review", enemies: list[int] | None = None) -> dict[str, Any] | None:
    """A game Doty watched to its end. None for the demo, or a game whose result wasn't seen."""
    if review.demo or review.won is None or not review.hero_id:
        return None
    milestones = [m for m in (review.plan or {}).get("milestones") or [] if isinstance(m, dict)]
    from ..review import follow_summary
    from . import tactics
    from .focus import TOPICS

    calls = follow_summary(review)
    checkpoint = TOPICS["deaths10"]
    deaths10 = checkpoint.measure(review, checkpoint.target({}))
    return {
        "when": int(review.saved_at or time.time()), "source": "doty", "mode": review.mode or "normal",
        "hero_id": int(review.hero_id), "role": review.role or "", "won": bool(review.won),
        "duration": int(review.duration), "recorded_from": int(review.recorded_from or 0),
        "kda": list(review.kda), "lh10": review.lh_10, "gpm": int(review.gpm), "xpm": int(review.xpm),
        "deaths10": int(deaths10) if deaths10 is not None else None,
        **({"tactics": tactics.summary(review.tactics)} if getattr(review, "tactics", None) else {}),
        **({"training": dict(review.training)} if getattr(review, "training", None) else {}),
        "deaths": [{"clock": d.clock, "causes": list(d.causes),
                    **({"cue": cue.key} if (cue := d.decision) else {})} for d in review.deaths],
        "items": [[name, clock] for name, clock in review.items][:8],
        "enemies": [int(e) for e in enemies or review.enemies or [] if e],
        **({"focus": {"key": review.practice.get("key", ""), "hit": bool(review.practice.get("hit"))}}
           if review.practice else {}),
        **({"plan": {"made": sum(m.get("state") == "done" for m in milestones), "total": len(milestones)}}
           if milestones else {}),
        **({"calls": {"n": calls["calls"], "followed": calls["followed"], "died": calls["died"],
                      "by": calls["by"]}} if calls["calls"] else {"calls": {"n": 0}}),
    }


def entry_from_opendota(row: dict[str, Any]) -> dict[str, Any] | None:
    """One row of OpenDota's /players/{id}/matches."""
    try:
        hero = int(row.get("hero_id") or 0)
        slot = int(row.get("player_slot") or 0)
    except (TypeError, ValueError):
        return None
    if not hero or row.get("radiant_win") is None:
        return None
    radiant = slot < 128
    role = {1: "core", 2: "core", 3: "core", 4: "support"}.get(row.get("lane_role") or 0, "")
    return {
        "when": int(row.get("start_time") or 0), "source": "opendota",
        "mode": "turbo" if row.get("game_mode") == game_mode.OPENDOTA_TURBO else "normal",
        "hero_id": hero, "role": role, "won": bool(row.get("radiant_win")) == radiant,
        "duration": int(row.get("duration") or 0),
        "kda": [int(row.get("kills") or 0), int(row.get("deaths") or 0), int(row.get("assists") or 0)],
        "lh10": None, "gpm": int(row.get("gold_per_min") or 0), "xpm": int(row.get("xp_per_min") or 0),
    }


# backfill ----------------------------------------------------------------------------------------------------------
def backfill(stats: "Stats", account_id: int, path: Path | None = None, force: bool = False) -> int:
    """Your public matches from OpenDota into the book, at most once a day per account. Returns games added."""
    if not account_id:
        return 0
    with _lock:
        book = load(path)
        if not Path(path or BOOK_FILE).exists():
            save(book, path)  # (so the salt the account is named with is the one the file keeps)
    who = key_for(book["salt"], f"account-{account_id}")
    if not force and time.time() - float(book["backfilled"].get(who) or 0) < BACKFILL_EVERY_S:
        return 0
    from .constants import OPENDOTA

    project = "".join(f"&project={f}" for f in OPENDOTA_FIELDS)
    rows = stats._fetch(f"{OPENDOTA}/players/{account_id}/matches?limit={BACKFILL_LIMIT}&significant=0{project}")
    if not isinstance(rows, list):
        return 0
    pairs = [(entry_from_opendota(r), r.get("match_id")) for r in rows if isinstance(r, dict)]
    pairs = [(e, m) for e, m in pairs if e is not None and m]
    added = add([e for e, _m in pairs], path, [m for _e, m in pairs])
    with _lock:
        book = load(path)
        book["backfilled"][who] = int(time.time())
        save(book, path)
    return added


# habits ------------------------------------------------------------------------------------------------------------
def _same(games_: list[dict[str, Any]], mode: str, role: str = "") -> list[dict[str, Any]]:
    """This mode's games (Turbo and normal never mix), and this role group's when it's known, oldest first."""
    out = [g for g in games_ if g.get("mode", "normal") == mode]
    if role:
        out = [g for g in out if g.get("role", "") in (role, "")]
    return sorted(out, key=lambda g: g.get("when") or 0)


def _rate(values: list[float]) -> float | None:
    return round(statistics.fmean(values), 1) if values else None


def _trend(now: float | None, before: float | None, lower_is_better: bool = True) -> str:
    if now is None or before is None or abs(now - before) < max(0.3, 0.15 * max(abs(before), 0.1)):
        return "steady"
    better = now < before if lower_is_better else now > before
    return "better" if better else "worse"


def _recurring_decision(same: list[dict[str, Any]], role: str) -> str:
    """One vote per game and cue. No inventory, enemy identity or timeline leaves a review."""
    if role not in ("support", "core"):
        return ""
    games = [g for g in same if g.get("source") == "doty" and g.get("role") == role
             and g.get("recorded_from", 0) <= 60 and isinstance(g.get("deaths"), list)
             and len(g["deaths"]) == (g.get("kda") or [0, -1])[1]][-RECENT:]
    if len(games) < MIN_GAMES:
        return ""
    habits = {"numbers": "more nearby enemy icons than friendly heroes",
              "health": "35% HP or less near an enemy icon",
              "depth": "deep on their side without nearby help",
              "cooldown": "a defensive tool still cooling down near an enemy icon",
              "help": "an enemy icon nearby with no ally within 3,000"}
    votes = {cue: sum(any(d.get("cue") == cue for d in g["deaths"] if isinstance(d, dict)) for g in games)
             for cue in habits}
    key = max(votes, key=votes.get)
    if votes[key] < MIN_GAMES or votes[key] * 2 <= len(games):
        return ""
    return (f"- Repeated cue before a death in {votes[key]} of {len(games)} recent {role} games — {habits[key]}. "
            "Teach a response only if the same cue appears again. The cause is unknown.")


def _death_window(same: list[dict[str, Any]]) -> str:
    """A recurring time to check the map, never a prediction. One vote per game per two-minute interval."""
    lanes = [g for g in same if g.get("source") == "doty" and g.get("duration", 0) >= 600
             and g.get("recorded_from", 0) <= 60 and isinstance(g.get("deaths"), list)
             and len(g["deaths"]) == (g.get("kda") or [0, -1])[1]][-RECENT:]
    if len(lanes) < MIN_GAMES:
        return ""
    counts = [0] * 5
    for game in lanes:
        clocks = [d.get("clock") for d in game["deaths"]]
        for window in {int(c // 120) for c in clocks if isinstance(c, (int, float)) and 0 <= c < 600}:
            counts[window] += 1
    hits = max(counts)
    if hits < MIN_GAMES or hits <= len(lanes) / 2:
        return ""
    start = 2 * counts.index(hits)
    return (f"- In {hits} of the last {len(lanes)} observed games, this player died between {start}:00 and "
            f"{start + 2}:00. Check vision and escape options before that window if relevant. "
            "This doesn't predict a gank.")


def habits(games_: list[dict[str, Any]], mode: str, role: str = "") -> list[dict[str, Any]]:
    """Each habit Doty can measure, per game: {"key", "text", "rate" (last RECENT games), "before" (the ones
    before), "trend", "games"}, the costliest first. Death habits come from the games Doty watched from the start."""
    same = _same(games_, mode, role)
    watched = [g for g in same if g.get("source") == "doty" and int(g.get("recorded_from") or 0) <= 60]
    early = game_mode.Mode(mode).at(EARLY_S)
    out: list[dict[str, Any]] = []

    def habit(key: str, text: str, values: list[float], lower_is_better: bool = True) -> None:
        if len(values) < MIN_GAMES:
            return
        now, before = _rate(values[-RECENT:]), _rate(values[:-RECENT])
        out.append({"key": key, "text": text, "rate": now, "before": before, "games": len(values),
                    "trend": _trend(now, before, lower_is_better), "lower_is_better": lower_is_better})

    habit("deaths", "deaths a game", [float((g.get("kda") or [0, 0, 0])[1]) for g in same])
    habit("early_deaths", f"deaths before {early // 60}:00",
          [float(sum(1 for d in g.get("deaths") or [] if int(d.get("clock") or 0) < early)) for g in watched])
    for cause, text in CAUSES.items():
        habit(cause, text, [float(sum(cause in (d.get("causes") or []) for d in g.get("deaths") or []))
                            for g in watched])
    # This is the 10:00 scoreboard even in Turbo. EARLY_S scales the early-death window only.
    lh = [float(g["lh10"]) for g in watched if isinstance(g.get("lh10"), (int, float))]
    habit("lh10", "last hits at 10:00", lh, lower_is_better=False)
    # Doty's calls (follow.py), from the games that judged them: the share followed, and deaths soon after one
    # that wasn't.
    judged = [g["calls"] for g in watched if isinstance(g.get("calls"), dict)]
    habit("follow", "% of Doty's calls followed",
          [100.0 * c.get("followed", 0) / c["n"] for c in judged if int(c.get("n") or 0) >= FOLLOW_MIN_CALLS],
          lower_is_better=False)
    habit("ignored_died", "deaths soon after a call from Doty they didn't follow",
          [float(c.get("died") or 0) for c in judged])
    # The costliest first: a death habit by how often it happens; last hits after them.
    out.sort(key=lambda h: (not h["lower_is_better"], -(h["rate"] or 0)))
    # ("died within 20 s of a warning" says less than "didn't follow the call, then died": once both are
    # measured, the second stands for both)
    if any(h["key"] == "ignored_died" for h in out):
        out = [h for h in out if h["key"] != "after_warning"]
    return out


def record(games_: list[dict[str, Any]], mode: str, hero_id: int = 0, enemies: list[int] | None = None,
           last: int = 50) -> dict[str, Any]:
    """Wins and games: lately, on this hero, and against each of these enemies (games where Doty saw them)."""
    same = _same(games_, mode)
    recent = same[-last:]
    out: dict[str, Any] = {"games": len(same), "recent": len(recent),
                           "recent_wins": sum(bool(g.get("won")) for g in recent)}
    if hero_id:
        mine = [g for g in same if g.get("hero_id") == hero_id]
        out["hero"] = {"games": len(mine), "wins": sum(bool(g.get("won")) for g in mine),
                       "deaths": _rate([float((g.get("kda") or [0, 0, 0])[1]) for g in mine])}
    vs = {}
    for e in enemies or []:
        met = [g for g in same if e in (g.get("enemies") or [])]
        if met:
            vs[e] = {"games": len(met), "wins": sum(bool(g.get("won")) for g in met),
                     "deaths": _rate([float((g.get("kda") or [0, 0, 0])[1]) for g in met])}
    out["vs"] = vs
    return out


def _pct(wins: int, n: int) -> str:
    return f"{round(100 * wins / n)}%" if n else "-"


def profile_text(games_: list[dict[str, Any]], mode: str, hero_id: int = 0, role: str = "",
                 enemies: list[int] | None = None, name: Callable[[int], str] = str, top: int = 4) -> str:
    """'Your games' for the match brief: a few lines, '' when there's too little to go by."""
    rec = record(games_, mode, hero_id, enemies)
    if rec["games"] < MIN_GAMES:
        return ""
    label = "Turbo" if mode == "turbo" else "normal"
    lines = [f"Your games (this player's own history, kept by Doty: {rec['games']} {label} games):",
             f"- Won {_pct(rec['recent_wins'], rec['recent'])} of the last {rec['recent']}."]
    hero = rec.get("hero")
    if hero and hero["games"]:
        lines.append(f"- On {name(hero_id)}: {hero['games']} game{'s' if hero['games'] != 1 else ''}, won "
                     f"{_pct(hero['wins'], hero['games'])}" + (f", {hero['deaths']} deaths a game" if hero["deaths"]
                                                                is not None else "") + ".")
    found = habits(games_, mode, role)
    shown = [h for h in found if h["lower_is_better"] and (h["rate"] or 0) > 0][:top]
    lh = next((h for h in found if h["key"] == "lh10"), None)
    follow = next((h for h in found if h["key"] == "follow"), None)
    if shown:
        parts = []
        for h in shown:
            change = "" if h["before"] is None else f" (was {h['before']}, {h['trend']})"
            parts.append(f"{h['text']}: {h['rate']}{change} (last {min(RECENT, h['games'])})")
        lines.append("- Per game: " + "; ".join(parts) + ".")
    same = _same(games_, mode, role)
    if cue := _recurring_decision(same, role):
        lines.append(cue)
    window = _death_window(same)
    if window:
        lines.append(window)
    if lh:
        change = "" if lh["before"] is None else f" (was {lh['before']}, {lh['trend']})"
        lines.append(f"- Average {lh['text']}: {lh['rate']}{change}.")
    if follow:
        change = "" if follow["before"] is None else f" (was {follow['before']}%, {follow['trend']})"
        lines.append(f"- Followed {follow['rate']}% of Doty's calls (back off, use an item, buy, skill){change}.")
    for e, v in list(rec["vs"].items())[:5]:
        lines.append(f"- Against {name(e)}: {v['games']} game{'s' if v['games'] != 1 else ''}, won "
                     f"{_pct(v['wins'], v['games'])}" + (f", {v['deaths']} deaths a game" if v["deaths"] is not None
                                                        else "") + ".")
    lines.append("This is their history, not a fact about this game: use it to choose what to watch for and what "
                 "the plan should guard against.")
    return "\n".join(lines)


class Book:
    """The book as the coach reads it: loaded once, again only when the file changes (another match ended, the
    backfill added games)."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path or BOOK_FILE)
        self._mtime: float | None = None
        self._games: list[dict[str, Any]] = []

    def games(self) -> list[dict[str, Any]]:
        try:
            mtime = os.stat(self.path).st_mtime
        except OSError:
            self._mtime, self._games = None, []
            return []
        if mtime != self._mtime:
            self._mtime, self._games = mtime, games(self.path)
        return self._games
