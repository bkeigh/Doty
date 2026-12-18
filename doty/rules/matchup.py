"""The other team, from who Doty knows is in the game (the lineup it reads off the top bar): when the
enemy's big items usually land, and the moments their heroes, or yours, are dead.

Fair play: the spikes are public statistics about those heroes (what their players usually have by
then), not this match's items; the dead heroes are the greyed-out portraits on the player's own screen.
"""

from __future__ import annotations

import time
from typing import Iterable

from .. import nearby
from ..advice import Advice, Priority
from ..knowledge import mode as game_mode
from ..knowledge import threats
from ..lineup import SIDES, other
from .base import Rule, RuleContext, mmss


class EnemySpikes(Rule):
    """A card with the enemy's usual power spikes once they're known, and a heads-up shortly before the
    first few (Black King Bar, Blink, Battle Fury... by when half of that hero's players have it)."""

    id = "enemy_spikes"
    LEAD_S = 40  # the heads-up comes this long before the usual time
    MAX_CALLS = 3  # spoken heads-ups per match
    # (Game times below are a normal game's; a Turbo game reaches each in half the time.)
    GAP_S = 150  # game seconds between two of them
    MIN_TIME = 480  # items usually done before 8:00 aren't a spike worth a call
    CARD_BY = 720  # the card only makes sense in the first minutes

    def evaluate(self, ctx: RuleContext) -> Iterable[Advice]:
        s, kb, mem = ctx.snap, ctx.kb, ctx.mem
        tracker = mem.get("lineup_votes")
        team = (s.team or "").lower()
        if kb is None or tracker is None or team not in SIDES:
            return
        mode = game_mode.of(mem)
        spikes = []
        for npc in tracker.confirmed(other(team)):
            hero = kb.heroes.get(npc)
            if hero:
                spikes += [(when, npc, item) for when, item in kb.spikes(int(hero["id"]))
                           if when >= mode.at(self.MIN_TIME)]
        if not spikes:
            return
        spikes.sort()
        if not mem.get("spike_card") and (tracker.complete or s.clock >= 60) and s.clock < mode.at(self.CARD_BY):
            ahead = [f"{kb.hero_name(npc)} {kb.item_name(item)} ~{mmss(when)}" for when, npc, item in spikes
                     if when > s.clock][:5]
            if ahead:
                mem["spike_card"] = True
                yield Advice("Their usual spikes: " + " · ".join(ahead), Priority.INFO, "plan", key="spike_card",
                             ttl_s=20.0, speak=False)
        if not s.alive:
            return
        calls: list[int] = mem.setdefault("spike_calls", [])
        if len(calls) >= self.MAX_CALLS or (calls and s.clock - calls[-1] < mode.at(self.GAP_S)):
            return
        said: set[str] = mem.setdefault("spikes_said", set())
        for when, npc, item in spikes:
            key = f"spike:{npc}:{item}"
            if when - self.LEAD_S <= s.clock < when and key not in said:
                said.add(key)
                calls.append(s.clock)
                hero, name = kb.hero_name(npc), kb.item_name(item)
                yield Advice(f"{hero}'s {name} usually lands by {mmss(when)}: fight before it, or play safer "
                             "once it's done", Priority.NORMAL, "objectives", key=key,
                             speech=f"{hero} gets {name} soon")
                return


class GamePlan(Rule):
    """Once all ten heroes are known: which side a long game favours, from the public win rate of each
    hero by game length, as the game plan ("their lineup is stronger late: win the game early")."""

    id = "game_plan"
    FROM, UNTIL = -90, 600  # the plan matters while there's still time to play for it

    def evaluate(self, ctx: RuleContext) -> Iterable[Advice]:
        s, kb, mem = ctx.snap, ctx.kb, ctx.mem
        tracker = mem.get("lineup_votes")
        team = (s.team or "").lower()
        mode = game_mode.of(mem)
        if (kb is None or tracker is None or not tracker.complete or team not in SIDES or mem.get("game_plan")
                or not self.FROM <= s.clock <= mode.at(self.UNTIL)):
            return
        plan = kb.game_plan(tracker.confirmed(team), tracker.confirmed(other(team)))
        if plan is None:
            return  # (the win rates are still loading: asked again on the next update)
        mem["game_plan"] = plan.side or "even"
        mem["game_plan_brief"] = plan.brief()  # (the coach's match brief says the same, all match)
        if plan.side == "them":
            yield Advice(plan.card(), Priority.NORMAL, "plan", key="game_plan", ttl_s=25.0,
                         speech="They scale better. Win early.")
        elif plan.side == "you":
            yield Advice(plan.card(), Priority.NORMAL, "plan", key="game_plan", ttl_s=25.0,
                         speech="You scale better. Play safe.")


class ThreatCall(Rule):
    """Once all five enemies are known, at a calm moment: ONE spoken line naming the enemy spell most likely to
    kill the player's hero and what answers it (knowledge/threats.py: from their abilities, ranked for this hero
    and role), and a card in the feed with every enemy's line, shown only. Once a match."""

    id = "threat_call"

    def evaluate(self, ctx: RuleContext) -> Iterable[Advice]:
        s, kb, mem = ctx.snap, ctx.kb, ctx.mem
        if "enemy" in ctx.topics_off or kb is None or mem.get("threat_call"):
            return
        tracker = mem.get("lineup_votes")
        team = (s.team or "").lower()
        if tracker is None or not tracker.complete or team not in SIDES:
            return
        if not s.alive or ctx.store.in_fight():
            return  # (a calm moment: not dead, not in a fight)
        found = threats.cards(kb, tracker.confirmed(other(team)), s.hero_name, mem.get("role"))
        if not found or found[0].top is None:
            return  # (no ability data yet: asked again on a later update)
        mem["threat_call"] = True
        yield Advice(f"Their threats: {' · '.join(c.line for c in found)}", Priority.INFO, "plan",
                     key="threat_card", ttl_s=25.0, speak=False)
        top = found[0]
        t = top.top
        line = top.line
        if ctx.level in ("experienced", "pro") and t.spell and t.answer:
            line = f"{top.hero}'s {t.spell}: {t.answer}"  # (terse: they know what it does)
        yield Advice(top.line, Priority.NORMAL, "plan", key="threat_call", speech=line, why=_threat_why(top))


def _threat_why(card) -> str:
    """For "why?" after the threat call: what the card rests on, from the enemy's own ability data
    (knowledge/threats.ThreatCard)."""
    parts = []
    for t in card.as_dict().get("threats", []):
        what = f"{t['spell'] or 'their attacks'} {t['what']}".strip()
        parts.append(what + (f" (answer: {t['answer']})" if t.get("answer") else ""))
    return f"{card.hero}: " + "; ".join(parts) + "." if parts else ""


# Spoken word for word, so the local voice makes them ahead of time (listed in rules.FIXED_LINES).
PICKOFF_LINES = {
    2: "Two enemies dead. Push a tower.",
    3: "Three enemies dead. Take an objective.",
    4: "Four enemies dead. Take an objective.",
    5: "All five dead. Push with your wave.",
}
TEAM_DOWN_LINE = "Your team is down. Back off."


def push_window(snap, dead: dict) -> bool:
    """A two-hero lead on the top bar is only useful when the player can actually join the push."""
    team = (snap.team or "").lower()
    return team in SIDES and nearby.push_advantage(snap, len(dead.get(other(team), ())), len(dead.get(team, ())))


class PickOff(Rule):
    """The top bar shows a two-hero advantage. Wait for the fighting to stop before calling a push,
    and back off in enemy territory if the advantage goes the other way."""

    id = "pick_off"
    FRESH_S = 3.0  # the reading must be this recent
    MIN_CLOCK = 300  # in the first minutes a death or two doesn't open the map
    DEEP = 1000  # world units past the river (x + y), as the prepared calls' enemy_side
    CLOSE_S = 5.0  # fewer dead for this long ends the moment

    def _still_open(self, store, match: str, count: int) -> bool:
        """The voice queue can span a buyback, a respawn or the player dying."""
        s = store.current
        screen = store.memory.get("screen") or {}
        dead = screen.get("dead") or {}
        return (s is not None and s.match_id == match and screen.get("match") == match
                and time.monotonic() - screen.get("t", -1e9) <= self.FRESH_S
                and s.in_game and not s.paused and not store.in_fight()
                and len(dead.get(other(s.team.lower()), ())) == count and push_window(s, dead))

    @classmethod
    def _moment(cls, mem: dict, name: str, now_open: bool) -> bool:
        """True when a moment opens; keeps it open through short dips."""
        below = f"{name}_below_t"
        if now_open:
            mem.pop(below, None)
            if mem.get(name):
                return False
            mem[name] = True
            return True
        if mem.get(name):
            since = mem.setdefault(below, time.monotonic())
            if time.monotonic() - since >= cls.CLOSE_S:
                mem.pop(name, None)
                mem.pop(below, None)
        return False

    def evaluate(self, ctx: RuleContext) -> Iterable[Advice]:
        s, mem = ctx.snap, ctx.mem
        screen = mem.get("screen")
        team = (s.team or "").lower()
        if (not screen or not s.alive or s.clock < self.MIN_CLOCK or team not in SIDES
                or screen.get("match") != s.match_id or time.monotonic() - screen.get("t", -1e9) > self.FRESH_S):
            # No reading to go on (you're dead, or the bar isn't readable): a moment open from before ends
            # after a while, so the next pick-off after you respawn is called.
            self._moment(mem, "pickoff_open", False)
            self._moment(mem, "team_down_open", False)
            return
        dead = screen.get("dead") or {}
        enemies, allies = len(dead.get(other(team), [])), len(dead.get(team, []))
        # Each death is one (hero, when they went down): a reading that drops out and comes back with the same
        # heroes still dead is the same pick-off, not a new one.
        since = screen.get("since") or {}
        deaths = {(h, since.get(h)) for h in dead.get(other(team), [])}
        called: set = mem.setdefault("pickoff_called", set())
        can_push = push_window(s, dead) and not ctx.store.in_fight()
        if self._moment(mem, "pickoff_open", can_push) and not deaths <= called:
            called |= deaths
            line = PICKOFF_LINES[min(enemies, 5)]
            yield Advice(f"{5 - allies}v{5 - enemies} · {line.split('. ', 1)[1]}",
                         Priority.HIGH, "objectives", key=f"pickoff@{s.clock}", speech=line,
                         why=f"{enemies} enemies and {allies} allies are down. Push with creeps before they return.",
                         stale_s=4, recheck=lambda: self._still_open(ctx.store, s.match_id, enemies))
        pos = s.position
        deep = pos is not None and ((pos[0] + pos[1]) if team == "radiant" else -(pos[0] + pos[1])) > self.DEEP
        if self._moment(mem, "team_down_open", allies - enemies >= 2 and deep):
            yield Advice(f"{allies} of your team are dead and you're on their side: back off", Priority.HIGH,
                         "survival", key=f"team_down@{s.clock}", speech=TEAM_DOWN_LINE, ask="retreat")


def rules() -> list[Rule]:
    return [GamePlan(), EnemySpikes(), PickOff(), ThreatCall()]
