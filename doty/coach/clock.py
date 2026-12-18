"""Fast answers to narrow clock questions. Strategy, routing and mixed questions stay with the coach."""

from __future__ import annotations

import re
import time

from ..knowledge import mode, objectives, timings
from ..rules.base import mmss
from ..state import Snapshot

_QUESTION = re.compile(
    r"(?:(?:hey )?doty )?"
    r"(?:(?:when(?:'s| is| are| do| does| will)?|what time(?: is| are| do| does| will)?|"
    r"how (?:long|much time)(?: left)? (?:on|before|until|till|til|for)) )?"
    r"(?:(?:the|my|our) )?(?:next )?"
    r"(?P<subject>(?:power|water|bounty|river) runes?|runes?|wisdom(?: runes?| shrines?)?|shrines? of wisdom|"
    r"lotus(?: pools?|es)?|tormentor|rosh(?:an)?|aegis|night(?:time)?|day(?:time)?)"
    r"(?: (?P<verb>timer|timing|up|back|come back|be back|spawn(?:ing|s)?|respawn(?:ing|s)?|"
    r"expir(?:e|es|ing)|run out|left|again|end|start))?(?: please)?"
)


def subject(text: str) -> str:
    clean = " ".join(text.lower().replace("’", "'").replace(",", " ").split()).strip(" ?!.")
    match = _QUESTION.fullmatch(clean)
    if not match:
        return ""
    word = match["subject"].split()[0]
    if word.startswith("rosh"):
        return "roshan"
    if word.startswith("lotus"):
        return "lotus"
    if word.startswith("shrine"):
        return "wisdom"
    if word.startswith("rune"):
        return "rune"
    word = word.removesuffix("time")
    if word in ("day", "night") and match["verb"] in ("end", "run out", "left"):
        return "day" if word == "night" else "night"
    return word


def answer(key: str, snap: Snapshot | None, mem: dict) -> str:
    """Use absolute times so the words survive transcription and playback. Never assert an unseen pickup."""
    if not key or snap is None or not snap.in_game or not snap.has_hero or snap.custom_game:
        return ""
    if time.perf_counter() - snap.received_t > (35 if snap.paused else 3):
        return "The match feed is stale. Check the game clock."
    clock, turbo = snap.clock, mode.of(mem).turbo
    if key == "roshan":
        killed = mem.get("roshan_killed_clock")
        if killed is None:
            return "No Roshan kill recorded. Check the map timer."
        lo, hi = timings.roshan_window(killed, turbo, timings.roshan_kills(mem))
        if clock < lo:
            return f"Roshan can return between {mmss(lo)} and {mmss(hi)}."
        pit = "top" if clock < timings.ROSHAN_ROAMS_FROM or timings.is_day(clock) else "bottom"
        status = f"Roshan could be back. Latest spawn at {mmss(hi)}." if clock < hi else "Respawn window passed."
        return f"{status} The active pit is {pit}."
    if key == "aegis":
        got = mem.get("aegis_clock")
        if got is None or not snap.has_item("item_aegis") or got + timings.aegis_s(turbo) <= clock:
            return "No confirmed expiry for your Aegis."
        return f"Your Aegis expires at {mmss(got + timings.aegis_s(turbo))}."
    if key in ("day", "night"):
        cycle = timings.DAY_NIGHT_CYCLE_S
        start = 0 if key == "day" else cycle // 2
        at = start + max(0, (clock - start) // cycle + 1) * cycle
        return f"Next {key} at {mmss(at)}."
    keys = {"rune": objectives.RUNES, "river": {"water", "power"}}.get(key, {key})
    # The opening bounty set also counts as a river rune. A question can cross the spawn while
    # being transcribed, so mention a just-due timing as well as the next one, as the HUD does.
    events = [e for e in objectives.upcoming(clock, turbo, grace=objectives.NOW_S + 1)
              if e.key in keys or (key == "river" and e.key == "bounty" and e.at == 0)]
    if not events:
        if key == "water":
            return "Water runes are over. Power runes start at 6:00."
        if key == "tormentor":
            return "The first Tormentor has spawned. Check its timer on the map."
        return ""
    at = min(e.at for e in events)
    if at <= clock:
        now = " and ".join(e.label for e in events if e.at == at)
        following = [e for e in objectives.upcoming(clock, turbo) if e.key in keys]
        if not following:
            return f"{now} at {mmss(at)}."
        next_at = min(e.at for e in following)
        name = " and ".join(e.label for e in following if e.at == next_at)
        return f"{now} at {mmss(at)}. Next {name.lower()} at {mmss(next_at)}."
    next_up = [e for e in events if e.at == at]
    name = " and ".join(e.label for e in next_up)
    where = {"water": " Both river spots.", "power": " One random river spot.",
             "bounty": " River and jungle." if at == 0 else " In the jungles.",
             "wisdom": " Hold the shrine for 3 seconds uncontested.",
             "tormentor": " Top left." if not timings.is_day(at) else " Bottom right."}
    return f"{name} at {mmss(at)}." + (where.get(next_up[0].key, "") if len(next_up) == 1 else "")


# Specific named spawns only. "Ward at 5:40 for the power rune" is preparation, not a spawn claim.
_KIND = r"(?:(?:power|water|bounty|wisdom) runes?|wisdom shrines?|shrines? of wisdom)"
_TIME = r"\d{1,3}:[0-5]\d"
_CLAIM = re.compile(
    rf"\b(?:(?P<before>{_TIME})[- ](?P<kind>{_KIND})|"
    rf"(?P<subject>{_KIND}) (?:will )?(?:spawns?|respawns?|appears?|comes? up|is due|are due|is up|are up) "
    rf"(?:at )?(?P<after>{_TIME}))\b", re.I)


def wrong_spawn(text: str) -> str | None:
    """The same conservative test for live answers and recorded games. Rune times apply in both modes."""
    if ":" not in text:
        return None
    result = None
    for match in _CLAIM.finditer(text):
        name = (match["kind"] or match["subject"]).lower()
        key = "wisdom" if "wisdom" in name else name.split()[0]
        stamp = match["before"] or match["after"]
        mins, secs = map(int, stamp.split(":"))
        at = mins * 60 + secs
        entry = next(sp for sp in timings.SPAWNS if sp.key == key)
        if entry.next_after(at - 1) != at:
            return f"{name} does not spawn at {stamp}"
        result = ""
    return result
