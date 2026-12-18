"""Predictive objective timers: fire *before* the spawn, so latency is negative.

Each spawn time gets a unique key ("power@480"), so it's announced exactly once
per match even across reconnects.
"""

from __future__ import annotations

from typing import Callable, Iterable

from .. import i18n
from ..advice import Advice, Priority
from ..knowledge import mode as game_mode
from ..knowledge import objectives, tactics, timings
from ..knowledge.timings import Spawn
from .base import Rule, RuleContext, mmss


RUNE = (" rune", " runes")
COUNTDOWN_STALE_S = 1.25  # a spoken number is already wrong after the normal eight-second voice queue
MIN_SPEECH_S = 3  # at one or two seconds, a countdown would finish after the spawn


def _still_current(ctx: RuleContext, *, aegis: bool = False, job: tactics.Setup | None = None,
                   roshan: int | None = None) -> Callable[[], bool]:
    """A number held for speech is only valid on the game second that produced it."""
    store, clock = ctx.store, ctx.snap.clock
    generation = store.generation
    turbo = game_mode.of(ctx.mem).turbo
    pickup = ctx.mem.get("aegis_clock")

    def check() -> bool:
        now = store.current
        return (now is not None and store.generation == generation and now.in_game and not now.paused
                and now.clock == clock and game_mode.of(store.memory).turbo == turbo
                and (roshan is None or store.memory.get("roshan_killed_clock") == roshan)
                and (job is None or (not store.fight_active and tactics.allow_setup(now, store.memory)
                     and tactics.setup(now, store.memory.get("role"), job.kind, job.at) == job))
                and (not aegis or (store.memory.get("aegis_clock") == pickup and now.has_items_section
                                   and any(i.name == "item_aegis" for i in now.inventory))))

    return check


def _setup(ctx: RuleContext) -> tactics.Setup | None:
    """Mirror the live strip even with the overlay hidden. Pick one actionable
    deadline and include its job in the existing warning, never a second alert.
    """
    snap, mem = ctx.snap, ctx.mem
    mem.pop("setup_job", None)
    if (not snap.has_hero or not snap.alive or not snap.raw.get("minimap")
            or ctx.store.fight_active or not tactics.allow_setup(snap, mem)):
        return None
    events = objectives.timeline(snap, mem, ctx.cfg, strip=True)
    for group in objectives.select(events, snap.clock, False):
        if action := objectives.job(group, snap, mem.get("role")):
            tactics.remember_setup(mem, snap, action)
            mem["setup_job"] = (snap.clock, action)
            return action
    return None


def _voice_job(action: tactics.Setup | None, when: int, clock: int, keys: set[str]) -> tactics.Setup | None:
    if action and action.at == when and action.kind in keys and 10 <= when - clock <= tactics.SETUP_S:
        return action
    return None


def joined(labels: list[str]) -> str:
    """Spawns at the same moment, as one name: "Bounty and power runes", "Power rune and wisdom shrines"."""
    runes = [lb for lb in labels if lb.endswith(RUNE)]
    phrases = [lb for lb in labels if not lb.endswith(RUNE)]
    if len(runes) == 1:
        phrases.insert(0, runes[0])
    elif runes:
        kinds = [runes[0].split()[0]] + [r.split()[0].lower() for r in runes[1:]]
        phrases.insert(0, f"{', '.join(kinds[:-1])} and {kinds[-1]} runes")
    phrases = [phrases[0]] + [p[0].lower() + p[1:] for p in phrases[1:]]
    if len(phrases) == 1:
        return phrases[0]
    if len(phrases) == 2 and " and " not in phrases[0]:
        return f"{phrases[0]} and {phrases[1]}"
    return ", ".join(phrases)


def _countdown(name: str, secs: int) -> str:
    return i18n.tr("{name} in {secs}", name=name, secs=secs)


def _group_name(group: list[Spawn]) -> str:
    if i18n.language() == "en":
        return joined([sp.label for sp in group])
    return ", ".join(i18n.tr(sp.label) for sp in group)


def _corner(at: int) -> str:
    return i18n.tr("Bottom right" if timings.is_day(at) else "Top left")


def _stack_line(secs: int) -> str:
    return f"Stack in {secs}" if i18n.language() == "en" else _countdown(i18n.tr("Stack camps"), secs)


def timer_lines(cfg, until: int = 4800) -> list[str]:
    """Every spoken timer line a match can have (spawns that coincide share one), so the voice makes them
    ahead of time."""
    out: dict[str, None] = {}
    if getattr(cfg, "announce_stacks", False):
        out[_stack_line(int(getattr(cfg, "stack_lead_s", 7)))] = None
    if i18n.language() != "en":
        out[_countdown(i18n.tr("Roshan window opens"), 20)] = None
        out[_countdown(i18n.tr("Aegis expires"), 30)] = None
    for table in (timings.SPAWNS, timings.TURBO_SPAWNS):  # (spawns that share a second differ between the modes)
        for sp in table:
            if sp.key == "tormentor":
                out[f"{i18n.tr(sp.label)}. {_corner(sp.first)}."] = None
        for _, group in _groups(table, cfg, -90, until + 90):
            lead = int(getattr(cfg, group[0].lead_setting, 15))
            out[_countdown(_group_name(group), lead)] = None
    return list(out)


def _groups(spawns: list[Spawn], cfg, clock: int, horizon: int | None = None) -> list[tuple[int, list[Spawn]]]:
    """(time, spawns) coming up within `horizon` seconds of `clock` (default: each spawn's warning lead), for
    the spawns said the usual way ("<label> in N"), grouped when they land at the same second with the same
    priority and lead."""
    found: dict[tuple[int, int, str], list[Spawn]] = {}
    for sp in spawns:
        if sp.key in ("stack", "tormentor") or (sp.toggle and not getattr(cfg, sp.toggle, True)):
            continue
        ahead = horizon if horizon is not None else int(getattr(cfg, sp.lead_setting, 15))
        for t in sp.times_after(clock, ahead):
            found.setdefault((t, sp.priority, sp.lead_setting), []).append(sp)
    return [(t, group) for (t, _, _), group in sorted(found.items(), key=lambda kv: kv[0][0])]


class SpawnTimer(Rule):
    id = "spawn_timer"
    needs_hero = False

    def __init__(self, spawns: list[Spawn] | None = None) -> None:
        self.spawns = spawns  # None: the table for this game's mode (a normal game, or Turbo)

    def evaluate(self, ctx: RuleContext) -> Iterable[Advice]:
        s = ctx.snap
        if not s.in_game or s.paused:
            return
        spawns = self.spawns if self.spawns is not None else timings.spawns(game_mode.of(ctx.mem).turbo)
        action = _setup(ctx) if self.spawns is None else None
        for sp in spawns:
            if sp.key not in ("stack", "tormentor") or (sp.toggle and not getattr(ctx.cfg, sp.toggle, True)):
                continue
            lead = int(getattr(ctx.cfg, sp.lead_setting, 15))
            for t in sp.times_after(s.clock, lead):
                secs = t - s.clock
                label = f"{i18n.tr(sp.label)} · {mmss(t)}"
                if sp.key == "stack":
                    text, speech = f"Stack in {secs}s (pull at {mmss(t)})", _stack_line(secs)
                else:
                    side = timings.tormentor_side(t)
                    corner = _corner(t)
                    label += f" · {corner}"
                    text, speech = f"Tormentor in {secs}s — {side}", f"{i18n.tr(sp.label)}. {corner}."
                if i18n.language() != "en":
                    text = label
                yield Advice(text, Priority(sp.priority), "timer", key=f"{sp.key}@{t}", speech=speech,
                             speak=secs >= MIN_SPEECH_S, recheck=_still_current(ctx),
                             ttl_s=secs, stale_s=min(secs, COUNTDOWN_STALE_S), timer_label=label)
        # Everything else: spawns landing together are one line ("Bounty and power runes in 15"), not two.
        for t, group in _groups(spawns, ctx.cfg, s.clock):
            secs, name = t - s.clock, _group_name(group)
            spoken = _countdown(name, secs)
            work = _voice_job(action, t, s.clock, {sp.key for sp in group})
            if work:
                spoken += ". " + i18n.tr(work.cue)
            yield Advice(f"{name} in {secs}s ({mmss(t)})" if i18n.language() == "en" else spoken,
                         Priority(min(sp.priority for sp in group)), "timer",
                         key="+".join(f"{sp.key}@{t}" for sp in group), speech=spoken, ttl_s=secs,
                         speak=secs >= MIN_SPEECH_S, recheck=_still_current(ctx, job=work),
                         why=work.why if work else "", check_at_output=bool(work),
                         timer_label=f"{name} · {mmss(t)}", stale_s=min(secs, COUNTDOWN_STALE_S))


class RoshanAegis(Rule):
    """Roshan respawn window from the public kill event, and Aegis expiry if you hold it."""

    id = "roshan"
    needs_hero = False

    def evaluate(self, ctx: RuleContext) -> Iterable[Advice]:
        s, mem = ctx.snap, ctx.mem
        turbo = game_mode.of(mem).turbo
        previous = mem.get("roshan_killed_clock")
        objectives.observe(s, mem, ctx.new_events, getattr(ctx, "prev", None))
        killed = mem.get("roshan_killed_clock")
        if killed is not None and not s.paused:
            lo, hi = timings.roshan_window(killed, turbo, timings.roshan_kills(mem))
            if previous != killed and s.clock - killed < 30:
                yield Advice(f"Roshan down — respawns {mmss(lo)}–{mmss(hi)}", Priority.INFO, "timer",
                             key=f"rosh_dead@{killed}", speech=None)
            if lo - 20 <= s.clock < lo:
                label = i18n.tr("Roshan window opens")
                speech = (f"Roshan can spawn in {lo - s.clock}" if i18n.language() == "en"
                          else _countdown(label, lo - s.clock))
                work = _voice_job(_setup(ctx), lo, s.clock, {"rosh_open"})
                if work:
                    speech += ". " + i18n.tr(work.cue)
                yield Advice(f"Roshan window opens at {mmss(lo)}", Priority.NORMAL, "timer",
                             key=f"rosh_lo@{killed}", speech=speech,
                             speak=lo - s.clock >= MIN_SPEECH_S, ttl_s=lo - s.clock,
                             recheck=_still_current(ctx, job=work, roshan=killed), why=work.why if work else "",
                             check_at_output=bool(work),
                             stale_s=min(lo - s.clock, COUNTDOWN_STALE_S),
                             timer_label=f"{label} · {mmss(lo)}")
            if hi <= s.clock < hi + 5:
                if objectives.can_check_pit(s) and not ctx.store.fight_active and tactics.allow_setup(s, mem):
                    generation = ctx.store.generation
                    yield Advice("Check the pit", Priority.NORMAL, "timer", key=f"rosh_hi@{killed}",
                                 speech="Check the pit", check_at_output=True, recheck=lambda: (
                                     ctx.store.current is not None and ctx.store.current.in_game
                                     and ctx.store.generation == generation and hi <= ctx.store.current.clock < hi + 5
                                     and not ctx.store.fight_active
                                     and tactics.allow_setup(ctx.store.current, mem)
                                     and mem.get("roshan_killed_clock") == killed
                                     and objectives.can_check_pit(ctx.store.current)))
                else:
                    yield Advice(f"{i18n.tr('Roshan window closes')} · {mmss(hi)}", Priority.INFO, "timer",
                                 key=f"rosh_hi@{killed}", speak=False)

        if not s.has_hero:
            return
        got = mem.get("aegis_clock")
        if got is not None and s.has_items_section:
            expires = got + timings.aegis_s(turbo)
            if expires - 30 <= s.clock < expires:
                label = i18n.tr("Aegis expires")
                speech = (f"Aegis ends in {expires - s.clock}" if i18n.language() == "en"
                          else _countdown(label, expires - s.clock))
                yield Advice(f"{label} · {mmss(expires)}", Priority.HIGH, "timer",
                             key=f"aegis@{got}", speech=speech,
                             speak=expires - s.clock >= MIN_SPEECH_S, ttl_s=expires - s.clock,
                             recheck=_still_current(ctx, aegis=True),
                             stale_s=min(expires - s.clock, COUNTDOWN_STALE_S),
                             timer_label=f"{label} · {mmss(expires)}")


class DayNight(Rule):
    """Natural day/night flips; from 15:00 each one also moves Roshan (7.41)."""

    id = "day_night"
    needs_hero = False

    def evaluate(self, ctx: RuleContext) -> Iterable[Advice]:
        s, p = ctx.snap, ctx.prev
        if p is None or not s.in_game or s.clock <= 0:
            return
        day = timings.is_day(s.clock)
        if timings.is_day(p.clock) == day:
            return
        half = timings.DAY_NIGHT_CYCLE_S // 2
        flip = s.clock - s.clock % half
        killed = ctx.mem.get("roshan_killed_clock")
        latest = 0
        if killed is not None:
            _, latest = timings.roshan_window(killed, game_mode.of(ctx.mem).turbo, timings.roshan_kills(ctx.mem))
        if s.clock >= max(timings.ROSHAN_ROAMS_FROM, latest):
            yield Advice(f"{'Day' if day else 'Night'}: Roshan moves to the {timings.roshan_pit(s.clock)}",
                         Priority.INFO, "timer", key=f"roshpit@{flip}", speech=None)
        elif ctx.cfg.announce_day_night:
            label = "Day" if day else "Night"
            yield Advice(f"{label} — vision {'returns' if day else 'shrinks'}", Priority.INFO, "timer",
                         key=f"daynight@{flip}", speech=label)


def rules() -> list[Rule]:
    return [SpawnTimer(), RoshanAegis(), DayNight()]
