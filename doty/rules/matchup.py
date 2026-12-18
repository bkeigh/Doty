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
from ..knowledge import tactics, threats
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


TEAM_DOWN_LINE = "Your team is down. Back off."


def push_window(snap, dead: dict, mem: dict) -> bool:
    """A defensive warning can only yield to a supported push."""
    team = (snap.team or "").lower()
    play = tactics.exit_play(snap, len(dead.get(other(team), ())), len(dead.get(team, ())), mem)
    return bool(play and play.kind in ("tower", "roshan"))


class PickOff(Rule):
    """The top bar shows a two-hero advantage. Wait for the fighting to stop before calling a push,
    and back off in enemy territory if the advantage goes the other way."""

    id = "pick_off"
    FRESH_S = tactics.FRESH_S
    MIN_CLOCK = 300  # in the first minutes a death or two doesn't open the map
    DEEP = 1000  # world units past the river (x + y), as the prepared calls' enemy_side
    CLOSE_S = 5.0  # fewer dead for this long ends the moment

    def _guard(self, ctx, play: tactics.Play | None):
        """Re-evaluate the original decision on the latest snapshot. Check the
        actual portraits too: a buyback and a new death can leave counts unchanged.
        """
        store, mem, team, clock = ctx.store, ctx.mem, ctx.snap.team.lower(), ctx.snap.clock
        generation = store.generation

        original = tactics.portraits(mem)

        def check() -> bool:
            s = store.current
            if (not s or store.generation != generation or not s.in_game or s.paused or not s.alive
                    or s.team.lower() != team or not 0 <= s.clock - clock <= 4 or tactics.portraits(mem) != original):
                return False
            counts = tactics.fresh_counts(s, mem)
            if not counts:
                return False
            if play is None:
                pos = s.position
                depth = sum(pos) * (1 if team == "radiant" else -1) if pos else 0
                return counts[1] - counts[0] >= 2 and depth > self.DEEP
            return not store.fight_active and tactics.exit_play(s, *counts, mem) == play

        return check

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
        if (not screen or not s.alive or s.paused or s.clock < self.MIN_CLOCK or team not in SIDES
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
        window = nearby.push_advantage(s, enemies, allies) and not ctx.store.in_fight()
        if self._moment(mem, "pickoff_open", window) and not deaths <= called:
            play = tactics.exit_play(s, enemies, allies, mem)
            if play is None:
                mem.pop("pickoff_open", None)
                return
            called |= deaths
            # A fresh advantage after another death is not permission to
            # repeat a reset, wave or ward reminder. Survival warnings win.
            secondary = play.kind not in ("tower", "roshan")
            if (secondary and (s.clock - mem.get("exit_reminder_at", -100) < 90
                               or (play.kind == "reset" and mem.get("gank_risk_armed")))):
                return
            if secondary:
                mem["exit_reminder_at"] = s.clock
            tactics.record_play(mem, s, play)
            yield Advice(f"{5 - allies}v{5 - enemies} · {play.line}",
                         Priority.NORMAL if secondary else Priority.HIGH, "objectives",
                         key=f"pickoff@{s.clock}", speech=play.line,
                         why=f"{enemies} enemies and {allies} allies are down. {play.why}", ttl_s=4,
                         stale_s=4, recheck=self._guard(ctx, play), check_at_output=True)
        pos = s.position
        deep = pos is not None and ((pos[0] + pos[1]) if team == "radiant" else -(pos[0] + pos[1])) > self.DEEP
        if self._moment(mem, "team_down_open", allies - enemies >= 2 and deep):
            yield Advice(f"{allies} of your team are dead and you're on their side: back off", Priority.HIGH,
                         "survival", key=f"team_down@{s.clock}", speech=TEAM_DOWN_LINE, ask="retreat",
                         stale_s=4, recheck=self._guard(ctx, None), check_at_output=True)


def rules() -> list[Rule]:
    return [GamePlan(), EnemySpikes(), PickOff(), ThreatCall()]
