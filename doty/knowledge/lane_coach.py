"""Match the player's observed lane to the small, validated pro replay report."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .. import nearby
from ..i18n import language, tr
from . import cards, mapinfo, pro_lanes, roles

MIN_SIGHTINGS = 25  # distinct seconds, never extrapolated through fog or a pause
WATCH_UNTIL = 390
LANE_END = 600
QUESTION = re.compile(
    r"(?:what (?:do|would) (?:the )?pros (?:do|buy|skill|build|level) (?:in|for) (?:this|my) (?:lane|matchup)"
    r"|(?:what(?:'s| is) my|show (?:me )?my) (?:pro lane|lane matchup|lane lesson)"
    r"|how (?:do|would) (?:the )?pros play (?:this|my) lane)[?.!]*", re.I)

# Practice cues are hand-written from the reviewed 7.42a ability descriptions,
# never inferred from a statistical preference. Keep the spell unambiguous in
# the English local answer. The translated strip uses the opponent's range.
_CUES = {
    "abaddon_aphotic_shield": "If a disable is coming, save the shield to dispel it from your partner.",
    "ancient_apparition_ice_vortex": "Place the vortex first so your partner's magic damage hits harder.",
    "antimage_blink": "Keep Blink for the way out while enemy disables are ready.",
    "beastmaster_wild_axes": "Aim both axes through the enemy and a low creep with one cast.",
    "bounty_hunter_wind_walk": "Use invisibility to change your angle. Check for detection before committing.",
    "dark_seer_ion_shell": "Shell a creep they need to stand near. Back up as it pushes the wave.",
    "dark_willow_bramble_maze": "Place brambles on the path back to their tower before they retreat.",
    "dazzle_shadow_wave": "Time the heal when the enemy stands next to your creeps for extra damage.",
    "doom_bringer_scorched_earth": "Trade inside the flames and leave before your speed boost ends.",
    "dragon_knight_breathe_fire": "Breathe on their core before a trade to weaken their attacks.",
    "earthshaker_fissure": "Cut off their retreat with the ridge. Leave your partner a way through.",
    "grimstroke_ink_creature": "Silence just as they step up to cast. Follow while they attack the phantom.",
    "invoker_quas": "Use Quas to recover between trades before stepping up for another creep.",
    "kez_echo_slash": "Line up the last hit and their hero so both slashes threaten the same space.",
    "largo_frogstomp": "Place the stomps where the enemy must stand for the next last hit.",
    "lone_druid_spirit_link": "Use the bear's attacks to recover between trades through shared lifesteal.",
    "luna_moon_glaive": "Bounces push the wave. Check for missing enemies before following it.",
    "magnataur_empower": "Angle the cleave through a low creep toward the hero behind it.",
    "mars_spear": "Move sideways until a tree is behind the enemy, then spear toward it.",
    "monkey_king_tree_dance": "Check for tree cutters before perching to set up a jump.",
    "nyx_assassin_impale": "Wait for two enemies to line up before committing the stun.",
    "pangolier_swashbuckle": "Dash toward safety and aim the slashes back through the wave.",
    "ringmaster_tame_the_beasts": "Channel while the enemy is pinned so they stay in the whip's path.",
    "rubick_arcane_supremacy": "Use the extra cast range to stand outside their easy trade distance.",
    "sandking_sand_storm": "Cover the last-hit spot with Sand Storm. Save Burrowstrike to escape.",
    "shredder_whirling_death": "Trade beside trees so the spin cuts trees and hits the enemy together.",
    "storm_spirit_static_remnant": "Put the remnant where the enemy has to walk for a last hit.",
    "sven_great_cleave": "Cleave pushes the wave. Hit at the last moment when you want it near your tower.",
    "void_spirit_resonant_pulse": "Time the physical shield just before trading attacks.",
    "warlock_fatal_bonds": "Link the enemy to low creeps before your partner clears the wave.",
    "warlock_shadow_word": "Cast on a partner trading in melee range to heal and pressure together.",
    "windrunner_powershot": "Step to the side so the arrow hits the hero before the creeps reduce its damage.",
    "winter_wyvern_arctic_burn": "Use the extra reach to harass from beyond their return attacks.",
    "witch_doctor_maledict": "Curse before your partner's burst so the lost health feeds the next tick.",
}


@dataclass(frozen=True)
class Lesson:
    hero: int
    position: int
    foe: str
    attack: str
    exact: bool
    patch: str
    lane: dict

    @property
    def skill(self) -> dict:
        return self.lane.get("skill") or self.lane.get("usual_skill") or {}

    def tactic(self) -> str:
        if self.patch == "7.42a" and language() == "en" and self.skill.get("key") in _CUES:
            return _CUES[self.skill["key"]]
        if self.attack == "Ranged":
            return tr("If they poke from range, draw the creeps back before trading.")
        return tr("If they step up for a last hit, punish the swing and step back.")

    def card(self, kb) -> str:
        skill = self.skill
        if not skill:
            return ""
        one = tr("{foe} · {skill} at point {point} in {n}/{total} comparable pro lanes.",
                 foe=kb.hero_name(self.foe), skill=kb.ability_name(skill["key"]),
                 point=skill["point"], n=skill["picks"], total=skill["n"])
        return f"{one} {self.tactic()}"

    def practice(self, kb, snap) -> str:
        """Transfer an already learned spell to a drill. No assumed role build or pro timing."""
        if language() != "en" or self.patch != "7.42a":
            return ""
        chosen = self.skill.get("key")
        for ab in snap.abilities:
            if ab.level and ab.name in _CUES and (not chosen or ab.name == chosen):
                return f"{kb.hero_name(self.foe)} · {kb.ability_name(ab.name)}. {_CUES[ab.name]}"
        return ""

    def evidence(self, kb, snap, *, prompt: bool = False) -> str:
        """Visible facts only. Even a held-out win here predicts a choice, never its payoff."""
        foe = kb.hero_name(self.foe)
        role = roles.NAMES[self.position]
        if not self.lane:
            reason = ("Turbo has no matching pro sample." if kb.mode.turbo
                      else "Too little confirmed pro evidence to change your role build.")
            practice = self.practice(kb, snap)
            return f"{reason} {practice}" if practice else f"{role.capitalize()} against {foe}. {reason} {self.tactic()}"
        context = foe if self.exact else f"a {self.attack.lower()} opponent like {foe}"
        facts = [f"Patch {self.patch}, pro Captain's Mode, {role} against {context}."]
        if (s := self.skill):
            skill = kb.ability_name(s["key"])
            facts.append(f"{s['picks']}/{s['n']} picked {skill} at point {s['point']}.")
            if "usual" in s:
                default = kb.ability_name(s["usual"])
                facts.append(f"In {s['test_n']} later lanes, {s['hits']} took it and "
                             f"{s['role_hits']} took the usual {default}.")
            elif prompt:
                facts.append(f"Same as role default. Repeated in {s['hits']}/{s['test_n']} later games.")
        item = self.lane.get("time") or self.lane.get("item") or self.lane.get("usual_item")
        if item and kb.mode.source in ("setting", "match") and not kb.mode.turbo:
            name = "item_" + item["key"]
            if (name in kb.items and name not in kb.skipped and not kb.weak_here(name)
                    and not kb.second_boots(name, snap.all_item_names())
                    and (not kb.custom_plan.get(snap.hero_name) or name in kb.custom_plan[snap.hero_name])):
                minute, second = divmod(item["by"], 60)
                facts.append(f"{item['picks']}/{item['n']} bought {kb.item_name(name)} by 20:00, "
                             f"median {minute}:{second:02d} among buyers.")
        facts.append(self.tactic())
        if prompt:
            facts.append("Treat this as an example, not a deadline or win claim. Respect points already spent.")
        return " ".join(facts)


def _pick(kb, hero: int, role: int, foes: list[str]) -> Lesson | None:
    """Exact opponent first, then explicitly marked melee/ranged examples. Never infer a lane from a draft."""
    report = None if kb.mode.turbo else pro_lanes.load(kb.cache_dir)
    options = []
    for foe in foes:
        info = kb.heroes.get(foe) or {}
        attack = info.get("attack_type")
        if attack not in ("Ranged", "Melee") or not info.get("id"):
            continue
        for tag in (str(info["id"]), attack):
            lane = (report or {}).get("lanes", {}).get(f"{hero}/{role}/{tag}")
            if lane:
                if not _valid(lane, kb):
                    continue
                lesson = Lesson(hero, role, foe, attack, tag != attack, report["patch"], lane)
                options.append((2 if lesson.exact else 1, lesson))
                break
        else:
            patch = report["patch"] if report else cards.current_patch(kb.cache_dir)[0]
            options.append((0, Lesson(hero, role, foe, attack, False, patch, {})))
    return max(options, key=lambda pair: pair[0])[1] if options else None


def _valid(lane, kb) -> bool:
    if not isinstance(lane, dict) or not {"skill", "usual_skill", "item", "time"}.intersection(lane):
        return False
    for key in ("skill", "usual_skill", "item", "time", "usual_item"):
        if key not in lane:
            continue
        value = lane[key]
        if not isinstance(value, dict) or not isinstance(value.get("key"), str):
            return False
        if not (type(value.get("n")) is int and type(value.get("picks")) is int
                and value["n"] >= pro_lanes.MIN_LANE and 0 < value["picks"] <= value["n"]):
            return False
        if key in ("skill", "usual_skill"):
            if (value["key"] not in kb.ability_info or value.get("point") not in (1, 2, 3, 4, 5, 7, 8)
                    or ("usual" in value and (not isinstance(value["usual"], str)
                                             or value["usual"] not in kb.ability_info))
                    or not all(type(value.get(k)) is int for k in ("hits", "test_n", "role_hits"))
                    or value["test_n"] < pro_lanes.MIN_LATER):
                return False
        elif type(value.get("by")) is not int or not 0 < value["by"] <= pro_lanes.ITEM_WINDOW:
            return False
    return True


def observe(snap, store, kb) -> None:
    """Once per game second. Only repeated visible presence near the player in their own lane counts."""
    mem = store.memory
    if (not snap.in_game or snap.custom_game or snap.is_demo or not snap.has_hero
            or not roles.WATCH_FROM <= snap.clock <= pro_lanes.ITEM_WINDOW):
        kb.lane_lesson = None
        return
    if snap.paused:
        return
    track = mem.get("lane_sightings")
    if track is None or track["hero"] != snap.hero_id or snap.clock < track["at"]:
        track = mem["lane_sightings"] = dict(hero=snap.hero_id, at=-1, seen={}, last={}, key=None)
        kb.lane_lesson = None
    role = mem.get("role")
    position = getattr(role, "position", 0) if getattr(role, "sure", False) else 0
    key = (position, kb.mode)
    if track["at"] == snap.clock and track["key"] == key:
        return
    if track["at"] != snap.clock and snap.clock <= WATCH_UNTIL and snap.alive and snap.position:
        band = mapinfo.band(snap.position)
        lane = mapinfo.lane_role(band, snap.team)
        if lane and (near := nearby.read(snap)) is not None:
            for e in near.enemies_within(1900):
                if mapinfo.band(e.pos) != band:
                    continue
                pair = lane, e.npc
                track["seen"][pair] = track["seen"].get(pair, 0) + 1
                track["last"][pair] = snap.clock
    track["at"] = snap.clock
    changed = track["key"] != key
    track["key"] = key
    if not position or getattr(role, "lane", "") not in ("mid", "safe", "off"):
        kb.lane_lesson = None
        return
    # Don't parse the shared report in the per-frame path. Revisit a settled
    # lane periodically to pick up fresh study results or a patch transition.
    if not changed and snap.clock < track.get("next", 0):
        return
    track["next"] = snap.clock + 30
    seen = sorted(track["seen"].items(), key=lambda pair: -pair[1])
    foes = [npc for (lane, npc), n in seen if lane == role.lane and n >= MIN_SIGHTINGS]
    kb.lane_lesson = _pick(kb, snap.hero_id, position, foes[:2]) if foes else None


def current(snap, kb) -> Lesson | None:
    lesson = getattr(kb, "lane_lesson", None)
    if (isinstance(lesson, Lesson) and snap and snap.hero_id == lesson.hero and snap.in_game
            and not snap.custom_game and (not kb.mode.turbo or not lesson.lane)
            and getattr(kb.role, "sure", False) and kb.role.position == lesson.position):
        return lesson
    return None


def is_question(question: str) -> bool:
    return QUESTION.fullmatch(question.strip().replace("’", "'")) is not None


def answer(question: str, snap, kb) -> str:
    if not is_question(question):
        return ""
    if (lesson := current(snap, kb)):
        return lesson.evidence(kb, snap)
    return "I need a settled role and a lane opponent seen repeatedly before I can compare pro lanes."
