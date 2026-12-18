"""Answer narrowly scoped progress questions from the same local matches as Profile."""

from __future__ import annotations

import re

from ..knowledge import focus, games, mode, progress, training


def is_block_question(question: str) -> bool:
    text = " ".join(question.lower().replace("’", "'").split()).strip(" ?!.")
    return re.fullmatch(r"(?:hey doty,? )?(?:how (?:is|are) my (?:practice|training)(?: blocks?)? going"
                        r"|how did i do (?:without reminders|on my own)|did (?:the )?reminders help"
                        r"|what(?:'s| is) my (?:practice|training) block)", text) is not None


def block_answer(question, book) -> str:
    if not is_block_question(question):
        return ""
    if book is None:
        return "Turn on Remember your games to track practice on this PC."
    data = games.load(book.path)
    p = data.get("training")
    if not training.valid(p):
        return "Pick one habit in Profile, under Practice blocks."
    blocks = training.results(data)
    active = sum(b.n for b in blocks) // p["size"]
    if active == 3:
        base, guided, last = blocks
        return (f"On your own you hit the goal in {last.goals} of {last.n}, versus {base.goals} before "
                f"and {guided.goals} in the guided block. That can't tell us what caused the change.")
    now = blocks[active]
    name = ("Baseline", "Guided practice", "On your own")[active]
    action = training.instruction(p)
    return f"{name}. {now.n} of {p['size']} games played. {now.goals} goals met. {action}"

_QUESTION = re.compile(
    r"(?:(?:hey )?doty )?(?:am i (?:improving|getting better)|how am i improving|"
    r"(?:show|tell) me my progress|(?:what's|what is|how's|how is) my progress|"
    r"what should i practi[cs]e(?: next)?|what(?:'s| is) my (?:next )?drill)"
)


def is_question(text: str) -> bool:
    clean = " ".join(text.lower().replace("’", "'").replace(",", " ").split()).strip(" ?!.")
    return _QUESTION.fullmatch(clean) is not None


def answer(book, snap, memory: dict) -> str:
    if book is None:
        return "Turn on Remember your games to track progress on this PC."
    live = snap is not None and snap.has_hero and snap.in_game and not snap.custom_game
    role, queue = memory.get("role"), mode.of(memory).key
    if live and (snap.is_demo or not focus.settled(role) or not focus.role_group(role)):
        return "I'll compare real games once I know your role. Your last results are in Profile."
    board = progress.scoreboard(book.games(), queue if live else "", focus.role_group(role) if live else "")
    if not board.total:
        return "I need a full game with a known role and result. Start Doty before the horn."
    sample = f"{board.recent_n} {board.mode} {board.role} game" + ("s" if board.recent_n != 1 else "")
    metrics = {m.key: m for m in board.metrics}
    win = metrics["win_rate"]
    wins = round(win.recent * board.recent_n / 100)
    result = f"You won {wins} of your last {sample}."
    if win.delta is not None:
        prior = round(win.prior * board.prior_n / 100)
        result = result[:-1] + f", versus {prior} of {board.prior_n} before."
    else:
        result += " That's a baseline."
    # A drill based on past games must never compete with the target already given at the horn.
    if live:
        plan = memory.get("focus_plan") or {}
        if goal := focus.live_goal(plan, snap, queue, role):
            return result + " This game, focus on " + goal + ("" if goal.endswith(".") else ".")
        if plan or snap.clock >= 600:
            return result + " See the full breakdown in Profile."
    if drill := board.drill:
        if drill.key == "deaths10":
            unit = "death" if drill.target == 1 else "deaths"
            return result + f" Check the map before stepping up. Aim for at most {drill.target} {unit} by 10:00."
        return result + f" Practise the final hit on each wave. Aim for {drill.target} last hits by 10:00."
    return result + " See the full breakdown in Profile."
