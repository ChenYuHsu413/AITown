"""Who lives here: leaving, arriving, falling ill, dying, new life, and what
becomes of a shop -- station 5.

Everything in this module is a rule. Dice (``actions._roll``) decide whether a
thing happens; the model is asked for exactly two kinds of text: a newcomer's
persona (decision.generate_persona, validated here field by field) and a mourner's
own memory of a death (decision.write_mourning).

Presence is where a resident is kept: ``world.agents`` holds the people who live
in town now; ``world.gone`` holds those who moved away (``status == "away"``, may
return) and those who died (``"dead"``). Nothing is deleted -- memories,
relationships, works and the roster entry (name + gender) all stay.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from .. import pacing
from . import romance as romance_mod
from . import texts
from . import works as works_mod
from .actions import _roll
from .agent import Agent
from .core import AgentState, MemoryItem, Profile
from .routine import Routine, RoutineEntry

if TYPE_CHECKING:
    from ..world.world import Location, World

DAY = 24 * 60
PERSONALITY_KEYS = ("extraversion", "agreeableness", "openness", "neuroticism", "conscientiousness")


def hm(h: int, m: int = 0) -> int:
    return h * 60 + m


# ---- occupations a newcomer may arrive with: title, wage, where the work is --------
OCCUPATIONS: dict[str, dict] = {
    "office_worker": {"title": "Office Worker", "wage": 55.0, "work": "office"},
    "market_vendor": {"title": "Market Vendor", "wage": 45.0, "work": "market"},
    "gardener": {"title": "Gardener", "wage": 40.0, "work": "park"},
    "freelancer": {"title": "Freelancer", "wage": 45.0, "work": "home"},
    "retired": {"title": "Retired", "wage": 40.0, "work": ""},
    "shop_owner": {"title": "Shop Owner", "wage": 0.0, "work": "shop"},     # only when a shop stands empty
}


def routine_for(key: str, home: str, shop: str = "") -> Routine:
    """The timetable an occupation template gives (weekday; weekend where it differs)."""
    def mk(rows):
        return [RoutineEntry(t, a, l) for t, a, l in rows]
    if key == "child":
        return Routine(mk([(hm(8), "eat", home), (hm(9), "rest", "park"), (hm(12), "eat", home),
                           (hm(13), "rest", home), (hm(16), "rest", "park"), (hm(18), "eat", home),
                           (hm(19), "rest", home), (hm(21), "sleep", home)]))
    if key == "retired":
        return Routine(mk([(hm(7, 30), "eat", home), (hm(9), "rest", "park"), (hm(12), "eat", home),
                           (hm(14), "rest", "market"), (hm(17), "rest", home), (hm(18, 30), "eat", home),
                           (hm(22), "sleep", home)]))
    work = shop if key == "shop_owner" else home if key == "freelancer" else OCCUPATIONS[key]["work"]
    weekday = mk([(hm(7), "eat", home), (hm(8, 30), "work", work), (hm(12), "eat", work if key == "shop_owner" else home),
                  (hm(13), "work", work), (hm(18), "eat", home), (hm(19, 30), "rest", "park"),
                  (hm(21), "rest", home), (hm(23), "sleep", home)])
    if key == "shop_owner":
        return Routine(weekday)                  # a shop keeps its own hours all week
    return Routine(weekday, mk([(hm(8, 30), "eat", home), (hm(10), "rest", "market"), (hm(12, 30), "eat", home),
                                (hm(14), "rest", "park"), (hm(18), "eat", home), (hm(20), "rest", home),
                                (hm(23), "sleep", home)]))


def homes(world: "World") -> list[str]:
    return [l.id for l in world.locations.values() if l.kind == "home"]


def emptiest_home(world: "World") -> str:
    count = {h: sum(1 for a in world.agents.values() if a.home == h) for h in homes(world)}
    return min(count, key=lambda h: (count[h], h))


def adults(world: "World") -> list[Agent]:
    return [a for a in world.agents.values() if romance_mod.is_adult(a)]


# ---- shops -------------------------------------------------------------------------

def shops(world: "World") -> list["Location"]:
    return [l for l in world.locations.values() if l.price > 0]


def vacancies(world: "World") -> list["Location"]:
    return [l for l in shops(world) if l.vacant or l.owner not in world.agents]


def weekly_loss(world: "World", shop: "Location", takings: float) -> bool:
    """Did the shop lose money this week? Takings against its upkeep and its wages."""
    wages = 7 * sum(a.profile.daily_wage for a in world.agents.values() if a.state.employer == shop.owner)
    return takings < pacing.SHOP_WEEKLY_UPKEEP + wages


def staff_of(world: "World", shop: "Location") -> list[Agent]:
    return [a for a in world.agents.values() if shop.owner and a.state.employer == shop.owner]


def book_week(world: "World", week_rev: dict) -> tuple[list["Location"], list[Agent]]:
    """The weekly books: a losing week counts up, a good one clears the count. A shop
    with staff that has lost money SHOP_LAYOFF_WEEKS weeks running lets them go first
    (and the count starts over without their wages); one that has lost money
    SHOP_LOSS_WEEKS weeks running closes. Returns (shops closing, staff let go)."""
    closing, let_go = [], []
    for shop in shops(world):
        if shop.vacant or shop.owner not in world.agents or shop.id not in week_rev:
            continue
        shop.loss_weeks = shop.loss_weeks + 1 if weekly_loss(world, shop, week_rev[shop.id]) else 0
        staff = staff_of(world, shop)
        if staff and shop.loss_weeks >= pacing.SHOP_LAYOFF_WEEKS:
            let_go += staff
            shop.loss_weeks = 0
        elif shop.loss_weeks >= pacing.SHOP_LOSS_WEEKS:
            closing.append(shop)
    return closing, let_go


def lay_off(agent: Agent, now: int) -> None:
    agent.state.employer = ""
    _out_of_work(agent, now)


def vacate(world: "World", shop: "Location", now: int, jobless: bool = True) -> None:
    """The shop stands empty: nobody serves, its staff are out of work."""
    owner = world.agents.get(shop.owner)
    for a in world.agents.values():
        if a.state.employer == shop.owner and shop.owner:
            a.state.employer = ""
            _out_of_work(a, now)
    if owner is not None and jobless:
        _out_of_work(owner, now)
    shop.owner, shop.vacant, shop.loss_weeks = "", True, 0


def _out_of_work(agent: Agent, now: int) -> None:
    agent.profile.occupation, agent.profile.daily_wage = "Job Seeker", 0.0
    agent.state.jobless_since = now // DAY + 1
    agent.routine = routine_for("retired", agent.home)       # days without a workplace


def takeover_candidate(world: "World", shop: "Location") -> Agent | None:
    """Who in town could run this shop: an adult who knows cooking and runs no shop
    of their own, the most skilled first (out of work before employed)."""
    owners = {l.owner for l in shops(world)}
    able = [a for a in adults(world) if a.id not in owners and works_mod.level(a, "cooking") >= pacing.SHOP_TAKEOVER_SKILL]
    able.sort(key=lambda a: (-works_mod.level(a, "cooking"), a.profile.occupation.lower() != "job seeker", a.id))
    return able[0] if able else None


def take_shop(world: "World", agent: Agent, shop: "Location", name_zh: str = "") -> None:
    shop.owner, shop.vacant, shop.loss_weeks = agent.id, False, 0
    if name_zh:
        shop.name_zh = name_zh
    agent.profile.occupation, agent.profile.daily_wage = f"{shop.kind.capitalize()} Owner", 0.0
    agent.state.employer, agent.state.jobless_since = "", 0
    agent.routine = routine_for("shop_owner", agent.home, shop.id)


def sync_jobless(world: "World", day: int) -> None:
    """Keep "out of work since" true to the occupation, whichever rule changed it:
    a resident who quit (agents/transitions.py) starts counting, one who took a job
    stops. Unemployment that predates this marker counts from the day it is first seen."""
    for a in world.agents.values():
        seeking = a.profile.occupation.lower() == "job seeker"
        if seeking and not a.state.jobless_since:
            a.state.jobless_since = day
        elif not seeking and a.state.jobless_since:
            a.state.jobless_since = 0


# ---- leaving -----------------------------------------------------------------------

def leave_reasons(agent: Agent, world: "World", now: int) -> list[str]:
    """What is loosening this resident's hold on the town, today."""
    day = now // DAY + 1
    st = agent.state
    out = []
    if agent.profile.occupation.lower() == "job seeker" and st.jobless_since \
            and day - st.jobless_since >= pacing.MOVE_OUT_JOBLESS_DAYS:
        out.append("jobless")
    if any(r.romance_stage == "ended" and now - r.romance_stage_minute <= pacing.MOVE_OUT_BREAKUP_DAYS * DAY
           for r in agent.relationships.values()):
        out.append("breakup")
    if st.low_mood_days >= pacing.MOVE_OUT_LOW_MOOD_DAYS:
        out.append("low_mood")
    settling_in = bool(st.arrived_day) and day - st.arrived_day < pacing.NEWCOMER_GRACE_DAYS
    if not settling_in and not any(r.friendship >= pacing.MOVE_OUT_FRIENDSHIP for o, r in agent.relationships.items()
                                   if o in world.agents):
        out.append("no_friends")
    return out


def leave_chance(reasons: list) -> float:
    return min(pacing.MOVE_OUT_MAX_P, pacing.MOVE_OUT_P * len(reasons))


def detach(world: "World", gone: Agent, now: int) -> None:
    """Nobody in town is left waiting on someone who is not here: appointments,
    intentions, a shared home and a romance all let go of them."""
    from . import bonds as bonds_mod
    for a in world.agents.values():
        st = a.state
        if (st.pending_meetup or {}).get("partner") == gone.id:
            st.pending_meetup = None
        for field in ("pending_confession", "pending_proposal", "pending_breakup", "pending_reconcile"):
            if getattr(st, field, "") == gone.id:
                setattr(st, field, "")
        if isinstance(st.heart_seek, dict) and st.heart_seek.get("target") == gone.id:
            st.heart_seek = {}
        for key in [k for k in st.eligible_since if k.endswith(":" + gone.id)]:
            del st.eligible_since[key]
        if st.lives_with == gone.id:
            st.lives_with = ""
            if st.home_before and a.home != st.home_before:
                bonds_mod.rehome(a, st.home_before)
            st.home_before = ""
        rel = a.relationships.get(gone.id)
        if rel is not None and rel.romance_stage in ("crushing", "dating", "partners"):
            rel.romance_stage, rel.romance_stage_minute = "ended", now
            mine = gone.relationships.get(a.id)
            if mine is not None:
                mine.romance_stage, mine.romance_stage_minute = "ended", now
    gone.state.lives_with = ""
    for w in world.works:
        if w.get("invited") == gone.id:
            w["invited"] = ""


def depart(world: "World", agent: Agent, status: str, now: int) -> None:
    """Out of ``world.agents`` and into ``world.gone`` -- kept whole."""
    agent.state.status = status
    agent.state.away_since = now // DAY + 1
    agent.state.current_action = "idle"
    world.agents.pop(agent.id, None)
    world.gone[agent.id] = agent
    detach(world, agent, now)


def come_back(world: "World", agent: Agent, now: int) -> None:
    world.gone.pop(agent.id, None)
    agent.state.status, agent.state.away_since = "here", 0
    agent.state.location = agent.home if agent.home in world.locations else emptiest_home(world)
    agent.state.busy_until = now
    world.agents[agent.id] = agent


def orphaned_wishes(world: "World", gone_id: str) -> list:
    """Active wishes that reach toward someone who is no longer here: (owner, wish)."""
    return [(a, w) for a in world.agents.values() for w in a.wishes
            if w.status == "active" and any(r.target == gone_id for r in w.requirements)]


def close_ones(world: "World", agent: Agent, floor: float | None = None) -> list[Agent]:
    """The people in town to whom this resident matters (by THEIR feeling)."""
    floor = pacing.CLOSE_FRIENDSHIP if floor is None else floor
    return [o for o in world.agents.values() if o.id != agent.id and agent.id in o.relationships
            and (o.rel(agent.id).friendship >= floor
                 or o.rel(agent.id).romance_stage in ("dating", "partners"))]


# ---- illness and death -------------------------------------------------------------

def illness_chance(age: int) -> float:
    """Per day: a small base that climbs with age (x2 by 50, x5 by 80)."""
    return pacing.ILLNESS_BASE_P * (1 + (max(0, age) / 50) ** 2 * 1.5)


def serious_chance(age: int) -> float:
    return min(0.6, pacing.ILLNESS_SERIOUS_P * (1 + max(0, age - 40) / 15))


def illness_death_chance(age: int) -> float:
    """A serious illness, at its end: rare for the young, real for the old."""
    return min(0.5, pacing.ILLNESS_DEATH_P * 2 ** (max(0, age - 40) / 15))


def age_death_chance(age: int) -> float:
    """Per day, from age alone: ~1.5% a year at 65, doubling every 8 years; nil before."""
    if age < pacing.DEATH_AGE_FROM:
        return 0.0
    return min(0.01, pacing.DEATH_AGE_YEARLY_P * 2 ** ((age - pacing.DEATH_AGE_FROM) / 8) / 365)


def doctor_in(world: "World") -> Agent | None:
    """A doctor who can be seen today: in town, and not ill themself."""
    return next((a for a in world.agents.values()
                 if a.profile.occupation.lower() == "doctor" and not a.state.ill), None)


def fall_ill(agent: Agent, day: int, seed: str) -> dict:
    serious = _roll("ill-serious", seed, agent.id, day) < serious_chance(agent.profile.age)
    lo, hi = pacing.ILLNESS_SERIOUS_DAYS if serious else pacing.ILLNESS_DAYS
    days = lo + int(_roll("ill-days", seed, agent.id, day) * (hi - lo + 1))
    agent.state.ill = {"since": day, "left": float(days), "serious": serious, "seen": False}
    return agent.state.ill


def sick_day(world: "World", agent: Agent) -> bool:
    """One more day of being ill. A doctor who is in today makes it count for more.
    Returns True when the illness has run its course."""
    ill = agent.state.ill
    doctor = doctor_in(world)
    seen = doctor is not None and doctor.id != agent.id
    ill["left"] = round(ill["left"] - (pacing.ILLNESS_DOCTOR_SPEED if seen else 1.0), 3)
    ill["seen"] = ill.get("seen") or seen
    agent.state.energy = max(10, int(agent.state.energy) - pacing.ILLNESS_ENERGY)
    return ill["left"] <= 0


def entry_override(agent: Agent, entry: RoutineEntry, day: int) -> RoutineEntry | None:
    """Ill, or in the first days of mourning: the day is spent at home (sleep is
    left alone; in mourning only the work is set down)."""
    if entry.action == "sleep":
        return None
    st = agent.state
    if st.ill:
        return RoutineEntry(entry.start, "rest", agent.home)
    if st.mourning and day <= int(st.mourning.get("home_until", 0)) and entry.action == "work":
        return RoutineEntry(entry.start, "rest", agent.home)
    return None


# ---- new life ----------------------------------------------------------------------

def couples(world: "World", now: int) -> list[tuple[Agent, Agent]]:
    """Partners of long enough standing, living together, both here."""
    out, seen = [], set()
    for a in adults(world):
        for oid, rel in a.relationships.items():
            b = world.agents.get(oid)
            if b is None or (b.id, a.id) in seen or rel.romance_stage != "partners":
                continue
            if (now - rel.romance_stage_minute) // DAY < pacing.NEWLIFE_PARTNER_DAYS:
                continue
            if a.home != b.home or b.rel(a.id).romance_stage != "partners":
                continue
            seen.add((a.id, b.id))
            out.append((a, b))
    return out


def willing(agent: Agent, seed: str, period: int) -> bool:
    """Their own leaning toward raising a child, from their own nature -- one roll
    per resident per period, independent of what their partner wants."""
    p = agent.profile.personality
    lean = (pacing.NEWLIFE_WILLING_BASE + pacing.NEWLIFE_WILLING_AGREEABLE * float(p.get("agreeableness", 0.5))
            - pacing.NEWLIFE_WILLING_NEUROTIC * float(p.get("neuroticism", 0.5)))
    return _roll("newlife-willing", seed, agent.id, period) < max(0.0, min(1.0, lean))


def can_bear(a: Agent, b: Agent) -> bool:
    genders = {a.profile.gender, b.profile.gender}
    woman = a if a.profile.gender == "female" else b
    return genders == {"male", "female"} and woman.profile.age <= pacing.NEWLIFE_BIRTH_MAX_AGE


def family_of(world: "World", agent_id: str) -> list[dict]:
    return [f for f in world.family if agent_id in f.get("parents", [])]


# A newborn is named by rule (no model call): a fixed list, the first free one by dice.
BABY_NAMES = {
    "female": ["小禾", "芽芽", "安安", "晴晴", "朵朵", "悠悠", "米米", "圓圓"],
    "male": ["小樹", "阿澄", "樂樂", "小滿", "阿光", "禾禾", "小川", "東東"],
}


# ---- arriving: a persona is generated, the rules decide whether it may exist --------

_ROMAN_RE = re.compile(r"^[a-z]{3,12}$")
_SHOP_NAME_RE = re.compile(r"^[\u4e00-\u9fff]{2,8}$")
_ZH_NAME_RE = re.compile(r"^[一-鿿ㄅ-ㄯ]{2,4}$")


def taken_names(world: "World") -> set[str]:
    people = list(world.agents.values()) + list(world.gone.values())
    names = {a.id.lower() for a in people} | {a.name for a in people}
    names |= {f.get("name", "") for f in world.family}
    for l in world.locations.values():
        names |= {l.id.lower(), l.name.lower(), l.name_zh}
    return {n for n in names if n}


def offers(world: "World") -> list[str]:
    """The occupations a newcomer may arrive with today."""
    return [k for k in OCCUPATIONS if k != "shop_owner" or vacancies(world)]


def _unit(raw: object, name: str, problems: list) -> float:
    try:
        v = float(raw)
    except (TypeError, ValueError):
        problems.append(f"{name} must be a number 0..1")
        return 0.5
    if not 0.0 <= v <= 1.0:
        problems.append(f"{name} must be within 0..1 (got {v})")
    return max(0.0, min(1.0, v))


def validate_persona(raw: object, world: "World", child: bool = False) -> tuple[dict | None, list[str]]:
    """Field-by-field check of a generated persona. Returns (clean, problems); any
    problem means it is not installed and the reasons go back to the retry."""
    p = raw if isinstance(raw, dict) else {}
    problems: list[str] = []
    taken = taken_names(world)
    name = str(p.get("name") or "").strip()
    roman = str(p.get("roman") or "").strip().lower()
    if not _ZH_NAME_RE.match(name):
        problems.append("name must be 2-4 Chinese characters")
    elif name in taken or any(name in t or t in name for t in taken if len(t) >= 2 and not t.isascii()):
        problems.append(f"name '{name}' collides with an existing resident or place")
    if not _ROMAN_RE.match(roman):
        problems.append("roman must be 3-12 lower-case latin letters")
    elif roman in taken:
        problems.append(f"roman '{roman}' is already taken")
    gender = str(p.get("gender") or "").strip().lower()
    if gender not in ("male", "female"):
        problems.append("gender must be male or female")
    try:
        age = int(p.get("age"))
    except (TypeError, ValueError):
        age = -1
    lo, hi = (pacing.CHILD_AGE if child else pacing.NEWCOMER_AGE)
    if not lo <= age <= hi:
        problems.append(f"age must be {lo}..{hi}")
    occupation = "child" if child else str(p.get("occupation") or "").strip().lower()
    if not child and occupation not in offers(world):
        problems.append(f"occupation must be one of {offers(world)}")
    pers_raw = p.get("personality") if isinstance(p.get("personality"), dict) else {}
    personality = {k: _unit(pers_raw.get(k), f"personality.{k}", problems) for k in PERSONALITY_KEYS}
    if child:
        inclination, orientation = 0.0, {"same": 0.0, "other": 0.0}
    else:
        inclination = _unit(p.get("romantic_inclination"), "romantic_inclination", problems)
        o = p.get("orientation") if isinstance(p.get("orientation"), dict) else {}
        orientation = {"same": _unit(o.get("same"), "orientation.same", problems),
                       "other": _unit(o.get("other"), "orientation.other", problems)}
    texts_out = {}
    for key, cap in (("reason", 80), ("self_description", 80), ("speech_style", 60)):
        t = str(p.get(key) or "").strip()
        if not t or len(t) > cap:
            problems.append(f"{key} must be 1..{cap} characters")
        texts_out[key] = t
    traits = [str(t).strip() for t in (p.get("traits") if isinstance(p.get("traits"), list) else [])][:3]
    if not traits or any(not t or len(t) > 8 for t in traits):
        problems.append("traits must be 1-3 short words")
    shop_name = str(p.get("shop_name") or "").strip()
    if occupation == "shop_owner" and (not _SHOP_NAME_RE.match(shop_name) or shop_name in taken):
        problems.append("shop_name must be 2-8 Chinese characters and not an existing name")
    if problems:
        return None, problems
    return {"name": name, "roman": roman, "gender": gender, "age": age, "occupation": occupation,
            "personality": personality, "romantic_inclination": inclination, "orientation": orientation,
            "traits": traits, "shop_name": shop_name, **texts_out}, []


def make_resident(world: "World", clean: dict, now: int, home: str = "", guardians: tuple = ()) -> Agent:
    """A validated persona becomes a resident: a home, a timetable from their
    occupation's template, no relationships, and their own account of why they came."""
    key = clean["occupation"]
    home = home or emptiest_home(world)
    shop = vacancies(world)[0] if key == "shop_owner" and vacancies(world) else None
    tmpl = OCCUPATIONS.get(key, {"title": "Child", "wage": 0.0})
    pers = dict(clean["personality"])
    agent = Agent(
        profile=Profile(
            id=clean["roman"], name=clean["name"], age=clean["age"], occupation=tmpl["title"],
            personality=pers, gender=clean["gender"], speech_style=clean["speech_style"],
            romantic_inclination=clean["romantic_inclination"], orientation_bias=dict(clean["orientation"]),
            traits=list(clean["traits"]), goals=[], daily_wage=tmpl["wage"]),
        state=AgentState(location=home, money=0.0 if key == "child" else pacing.NEWCOMER_MONEY),
        routine=routine_for(key if key != "shop_owner" or shop else "retired", home, shop.id if shop else ""),
    )
    agent.state.arrived_day = now // DAY + 1
    agent.state.self_description = clean["self_description"]
    agent.state.guardians = list(guardians)
    if shop is not None:
        take_shop(world, agent, shop, clean.get("shop_name", ""))
    agent.memory.add(MemoryItem(minute=now, importance=9, kind="biography", tags=["arrival"],
                                text=texts.T("arrived_self", reason=clean["reason"])))
    world.agents[agent.id] = agent
    return agent
