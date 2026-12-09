"""Works, the making of them, and the skill that comes of it -- station 4.

A *work* is a thing in the world with a maker: a dish, a program, a tool, a
painting, a bench. It is proposed by its maker (the morning plan), sized by them,
and from there the rules run it:

    proposed  -> the rules set how many hours it takes (size, dice, skill) and what
                 the materials cost; no money, or nowhere to make it, and it never
                 starts (a failure, remembered)
    in_progress  hours accrue ONLY from time actually spent making, at its place
    finishing -> the hours are in: dice decide whether it came out (skill helps);
                 if it did, ONE model call writes what it is (decision.write_work)
    completed -> a fact, a skill gain, and what its category brings (EFFECTS)
    derelict  -> nobody touched it for WORK_DERELICT_DAYS
    failed    -> it did not come out

A work is a dict (see ``new``). Structure is the rules'; the model only ever
supplies the name the maker gave it and, once, its content.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Callable

from .. import pacing
from . import texts
from .actions import _roll
from .core import MemoryItem

if TYPE_CHECKING:
    from ..world.world import World
    from .agent import Agent

DAY = 24 * 60
CATEGORIES = ("food", "drink", "program", "tool", "craft", "art", "decoration", "building",
              "installation", "writing", "other")
SIZES = ("small", "medium", "large")
LIVE = ("in_progress", "finishing")
SKILL_OF = {"food": "cooking", "drink": "cooking", "program": "coding", "tool": "crafting",
            "craft": "crafting", "art": "art", "decoration": "art", "building": "building",
            "installation": "building", "writing": "writing"}
SKILLS = tuple(dict.fromkeys(SKILL_OF.values()))


# ---- skills ----------------------------------------------------------------------

def level(agent: "Agent", skill: str) -> int:
    return int(agent.state.skills.get(skill, 0.0))


def gain(agent: "Agent", skill: str, amount: float) -> int:
    """Add to a skill; returns the new whole level if one was reached, else 0."""
    if not skill:
        return 0
    before = level(agent, skill)
    agent.state.skills[skill] = min(float(pacing.SKILL_MAX), agent.state.skills.get(skill, 0.0) + amount)
    after = level(agent, skill)
    return after if after > before else 0


# ---- a work's life ---------------------------------------------------------------

def of(world: "World", agent_id: str, statuses: tuple = ()) -> list[dict]:
    return [w for w in world.works if agent_id in w["authors"] and (not statuses or w["status"] in statuses)]


def current(world: "World", agent_id: str) -> dict | None:
    """The work this resident is making now: their own first, then one they joined."""
    mine = of(world, agent_id, LIVE)
    mine.sort(key=lambda w: w["authors"][0] != agent_id)
    return mine[0] if mine else None


def place_ok(world: "World", agent: "Agent", loc_id: str) -> bool:
    """Somewhere this resident may make things: a public place, their own home,
    their own shop, the place they work."""
    loc = world.locations.get(loc_id)
    if loc is None:
        return False
    if loc.kind == "home":
        return loc_id == agent.home
    if loc.owner and loc.owner != agent.id:
        return agent.state.employer == loc.owner
    return True


def hours_needed(size: str, skill_level: int, seed: str, key: str) -> tuple[int, float]:
    """(days it is sized at, hours of making it takes). Days: a dice pick inside the
    size's range. Hours: days x WORK_HOURS_PER_DAY, less WORK_SKILL_SPEED per level."""
    lo, hi = pacing.WORK_DAYS[size]
    days = lo + int(_roll("work-days", seed, key) * (hi - lo + 1))
    speed = min(pacing.WORK_SKILL_SPEED_MAX, pacing.WORK_SKILL_SPEED * skill_level)
    return days, round(days * pacing.WORK_HOURS_PER_DAY * (1 - speed), 1)


def success_chance(size: str, skill_level: int) -> float:
    return min(pacing.WORK_SUCCESS_MAX, pacing.WORK_SUCCESS[size] + pacing.WORK_SUCCESS_PER_LEVEL * skill_level)


def new(world: "World", agent: "Agent", spec: dict, now: int, seed: str = "") -> tuple[dict | None, str]:
    """Start a work from a validated proposal ({name, category, size, location, with,
    for}). Returns (work, "") or (None, why it could not start)."""
    if any(w["authors"][0] == agent.id for w in of(world, agent.id, LIVE)):
        return None, "busy"
    if not place_ok(world, agent, spec["location"]):
        return None, "place"
    cost = pacing.WORK_COST[spec["size"]]
    if agent.state.money < cost:
        return None, "money"
    wid = uuid.uuid4().hex[:10]
    skill = SKILL_OF.get(spec["category"], "")
    days, hours = hours_needed(spec["size"], level(agent, skill), seed, f"{agent.id}|{spec['name']}|{now // DAY}")
    agent.state.money -= cost
    work = {"id": wid, "name": spec["name"], "category": spec["category"], "size": spec["size"],
            "content": "", "authors": [agent.id], "location": spec["location"], "holder": agent.id,
            "status": "in_progress", "started_day": now // DAY + 1, "completed_day": 0,
            "days": days, "hours_needed": hours, "hours_done": 0.0, "cost": cost,
            "last_worked_day": now // DAY + 1, "invited": spec.get("with") or "", "for": spec.get("for") or "",
            "effects": [], "uses": []}
    world.works.append(work)
    return work, ""


def advance(world: "World", agent: "Agent", minutes: int, now: int) -> dict | None:
    """Time spent making, at the work's own place, becomes progress. Returns the
    work when this stretch brought its hours in (it is then ``finishing``)."""
    work = current(world, agent.id)
    if work is None or work["status"] != "in_progress" or agent.state.location != work["location"]:
        return None
    work["hours_done"] = round(work["hours_done"] + minutes / 60, 2)
    work["last_worked_day"] = now // DAY + 1
    if work["hours_done"] < work["hours_needed"]:
        return None
    work["status"] = "finishing"
    return work


def came_out(work: dict, world: "World", seed: str) -> bool:
    """The dice on whether the finished thing came out, the lead maker's skill helping."""
    lead = world.agents.get(work["authors"][0])
    lv = level(lead, SKILL_OF.get(work["category"], "")) if lead is not None else 0
    return _roll("work-out", seed, work["id"]) < success_chance(work["size"], lv)


def _remember(world: "World", ids: list, text: str, now: int, importance: int = 6, kind: str = "reflection") -> None:
    for aid in ids:
        a = world.agents.get(aid)
        if a is not None:
            a.memory.add(MemoryItem(minute=now, importance=importance, kind=kind, text=text,
                                    tags=["work"]))


def fail(world: "World", work: dict, status: str, now: int) -> None:
    """It did not come out (``failed``) or was left too long (``derelict``)."""
    work["status"] = status
    work["completed_day"] = now // DAY + 1
    _remember(world, work["authors"], texts.T(f"work_{status}_self", name=work["name"], loc=work["location"]), now)


def stale(world: "World", day: int) -> list[dict]:
    """Works nobody has touched for WORK_DERELICT_DAYS."""
    return [w for w in world.works
            if w["status"] == "in_progress" and day - int(w["last_worked_day"]) >= pacing.WORK_DERELICT_DAYS]


def complete(world: "World", work: dict, content: str, now: int) -> list[dict]:
    """The work exists now. Skill for every maker, a memory, then whatever its
    category brings. Returns event beats (work_done first)."""
    work["status"], work["content"], work["completed_day"] = "completed", content, now // DAY + 1
    skill = SKILL_OF.get(work["category"], "")
    beats = [{"verb": "work_done", "actor": work["authors"][0],
              "target": work["authors"][1] if len(work["authors"]) > 1 else "",
              "location": work["location"], "text": work["name"],
              "obj": {"work": work["id"], "category": work["category"], "authors": list(work["authors"])}}]
    for aid in work["authors"]:
        a = world.agents.get(aid)
        if a is None:
            continue
        a.memory.add(MemoryItem(minute=now, importance=8, kind="biography", tags=["work", work["category"]],
                                text=texts.T("work_done_self", name=work["name"], loc=work["location"])))
        up = gain(a, skill, pacing.SKILL_GAIN[work["size"]])
        if up:
            beats.append({"verb": "skill_up", "actor": aid, "location": work["location"],
                          "text": skill, "detail": str(up)})
    for other in world.agents.values():          # whoever is there sees it finished
        if other.id not in work["authors"] and other.state.location == work["location"] \
                and other.state.current_action != "sleep":
            other.memory.add(MemoryItem(minute=now, importance=4, kind="observation",
                                        text=texts.T("work_done_seen", who=work["authors"][0],
                                                     name=work["name"], loc=work["location"])))
    effect = EFFECTS.get(work["category"])
    if effect is not None:
        beats += effect(world, work, now)
    return beats


# ---- what a finished work brings, by category (extend by adding to EFFECTS) --------

def _menu(world: "World", work: dict, now: int) -> list[dict]:
    """Food or drink made by a shop's owner in their own shop goes on its menu."""
    loc = world.locations.get(work["location"])
    if loc is not None and loc.owner in work["authors"] and loc.price > 0:
        work["effects"].append("menu")
        return [{"verb": "menu_added", "actor": loc.owner, "location": loc.id, "text": work["name"]}]
    return []


def _teachable(world: "World", work: dict, now: int) -> list[dict]:
    """A program, a tool, a craft: its maker can teach from it, and it can be sold."""
    work["effects"] += ["teachable", "for_sale"]
    return []


def _placed(world: "World", work: dict, now: int) -> list[dict]:
    """Art and decoration stay where they were made and lift the place a little --
    or go to the person they were made for."""
    to = world.agents.get(work.get("for") or "")
    if to is not None and to.id not in work["authors"]:
        return give(world, work, to, now)
    work["effects"].append("placed")
    return []


def _landmark(world: "World", work: dict, now: int) -> list[dict]:
    """A building or an installation becomes a landmark of its place."""
    loc = world.locations.get(work["location"])
    if loc is None:
        return []
    loc.landmarks.append({"id": f"work_{work['id']}", "name": work["name"], "name_zh": work["name"],
                          "state": "completed", "progress": 1.0, "decoupled": True,
                          "created_by": work["authors"][0], "completed_minute": now, "work": work["id"]})
    work["effects"].append("landmark")
    return []


EFFECTS: dict[str, Callable[["World", dict, int], list[dict]]] = {
    "food": _menu, "drink": _menu,
    "program": _teachable, "tool": _teachable, "craft": _teachable,
    "art": _placed, "decoration": _placed,
    "building": _landmark, "installation": _landmark,
}


def menu_bonus(world: "World", loc_id: str) -> float:
    """What a shop's own dishes add to each sale there."""
    n = sum(1 for w in world.works if w["status"] == "completed" and "menu" in w["effects"]
            and w["location"] == loc_id)
    return min(pacing.MENU_BONUS_MAX, pacing.MENU_BONUS * n)


def give(world: "World", work: dict, to: "Agent", now: int) -> list[dict]:
    """The work changes hands as a gift. What the receiver makes of it is theirs."""
    giver = work["holder"]
    work["holder"], work["status"] = to.id, "gifted"
    work["uses"].append({"day": now // DAY + 1, "what": "gifted", "to": to.id})
    to.memory.add(MemoryItem(minute=now, importance=6, kind="observation", tags=["work", "delivery"],
                             text=texts.T("work_gift_got", who=giver, name=work["name"])))
    return [{"verb": "work_gifted", "actor": giver, "target": to.id, "location": work["location"],
             "text": work["name"]}]


def daily(world: "World", day: int, now: int, seed: str = "") -> list[dict]:
    """The day's settlement for finished works: a thing for sale may find a buyer;
    a placed piece lifts whoever spends time around it. Returns event beats."""
    from . import bonds  # noqa: F401  (kept close: relationships gate who buys)
    from . import mood as mood_mod
    beats: list[dict] = []
    for w in world.works:
        if w["status"] != "completed":
            continue
        if "for_sale" in w["effects"] and _roll("work-sale", seed, w["id"], day) < pacing.WORK_SALE_DAILY_P:
            price = pacing.WORK_PRICE[w["size"]]
            seller = world.agents.get(w["holder"])
            buyers = [a for a in world.agents.values()
                      if a.id not in w["authors"] and a.state.status == "here" and a.state.money >= price * 2
                      and seller is not None and not a.rel(seller.id).estranged]
            if seller is not None and buyers:
                buyer = max(buyers, key=lambda a: (a.rel(seller.id).friendship, a.id))
                buyer.state.money -= price
                seller.state.money += price
                w["holder"], w["status"] = buyer.id, "sold"
                w["effects"].remove("for_sale")
                w["uses"].append({"day": day, "what": "sold", "to": buyer.id, "price": price})
                seller.memory.add(MemoryItem(minute=now, importance=5, kind="reflection", tags=["work"],
                                             text=texts.T("work_sold_self", name=w["name"], who=buyer.id)))
                buyer.memory.add(MemoryItem(minute=now, importance=4, kind="reflection", tags=["work"],
                                            text=texts.T("work_bought_self", name=w["name"], who=seller.id)))
                beats.append({"verb": "work_sold", "actor": seller.id, "target": buyer.id,
                              "location": w["location"], "text": w["name"], "detail": str(price)})
        if "placed" in w["effects"]:
            for a in world.agents.values():
                if a.state.location == w["location"] and a.state.status == "here":
                    mood_mod.nudge(a, pacing.ART_MOOD, texts.T("note_art", name=w["name"]))
    return beats


# ---- teaching: real time together, several times ---------------------------------

def learning(agent: "Agent", world: "World") -> set[str]:
    """The skills this resident is trying to learn right now: a wish that asks for
    the skill, or a work under way that needs it."""
    out = {r.target for w in agent.wishes if w.status == "active"
           for r in w.requirements if r.kind == "skill_level" and not r.completed}
    work = current(world, agent.id)
    if work is not None and SKILL_OF.get(work["category"]):
        out.add(SKILL_OF[work["category"]])
    return out


def lesson(world: "World", a: "Agent", b: "Agent", day: int) -> list[dict]:
    """a and b just spent a real conversation together. If one is learning a skill
    the other is better at, that is a lesson (one a day); TEACH_SESSIONS of them
    and the learner goes up a level. Returns event beats."""
    beats: list[dict] = []
    for learner, teacher in ((a, b), (b, a)):
        for skill in sorted(learning(learner, world)):
            if level(teacher, skill) < level(learner, skill) + 1:
                continue
            rec = learner.state.lessons.setdefault(skill, {"from": teacher.id, "n": 0, "day": 0})
            if rec["day"] == day:
                continue
            rec.update({"from": teacher.id, "n": rec["n"] + 1, "day": day})
            if rec["n"] < pacing.TEACH_SESSIONS:
                continue
            rec["n"] = 0
            up = gain(learner, skill, 1.0)
            if up:
                learner.memory.add(MemoryItem(
                    minute=day * DAY, importance=7, kind="biography", tags=["skill", skill],
                    text=texts.T("skill_taught_self", who=teacher.id, skill=texts.skill_name(skill))))
                beats.append({"verb": "skill_up", "actor": learner.id, "target": teacher.id,
                              "location": learner.state.location, "text": skill, "detail": str(up)})
    return beats


# ---- making it together: the other side decides for themselves --------------------

def invite_answer(world: "World", work: dict, other: "Agent", their_sentiment: float, seed: str, day: int) -> bool:
    """The invited resident's own answer, by their own rule: they are on good terms
    with the maker, the talk they just had felt good TO THEM, and their own nature
    (agreeableness) tips the dice."""
    lead = world.agents.get(work["authors"][0])
    if lead is None or other.state.status != "here":
        return False
    rel = other.rel(lead.id)
    if rel.estranged or rel.friendship < pacing.COLLAB_FRIENDSHIP or their_sentiment < pacing.COLLAB_SENTIMENT:
        return False
    agree = float(other.profile.personality.get("agreeableness", 0.5))
    return _roll("collab", seed, work["id"], other.id, day) < pacing.COLLAB_BASE_P + pacing.COLLAB_AGREEABLE_P * agree


def settle_invite(world: "World", a: "Agent", b: "Agent", sentiments: dict, seed: str, now: int) -> list[dict]:
    """a and b just talked. If one had asked the other to make something together,
    the other answers now. Returns event beats."""
    beats: list[dict] = []
    for lead, other in ((a, b), (b, a)):
        work = next((w for w in of(world, lead.id, ("in_progress",))
                     if w["authors"][0] == lead.id and w.get("invited") == other.id), None)
        if work is None:
            continue
        work["invited"] = ""
        yes = invite_answer(world, work, other, float(sentiments.get(other.id, 0.5)), seed, now // DAY + 1)
        if yes:
            work["authors"].append(other.id)
        key = "collab_joined" if yes else "collab_declined"
        lead.memory.add(MemoryItem(minute=now, importance=5, kind="reflection", tags=["work"],
                                   text=texts.T(f"{key}_lead", who=other.id, name=work["name"])))
        other.memory.add(MemoryItem(minute=now, importance=5, kind="reflection", tags=["work"],
                                    text=texts.T(f"{key}_other", who=lead.id, name=work["name"])))
        beats.append({"verb": key, "actor": other.id, "target": lead.id, "location": work["location"],
                      "text": work["name"]})
    return beats


# ---- the "already made" gate (a project that only repeats one) ---------------------

GONE_WRONG = ("failed", "derelict", "cancelled")


def _norm(name: str) -> str:
    return "".join(ch for ch in str(name).lower() if ch.isalnum())


def duplicate_of(world: "World", agent_id: str, name: str, exclude: str = "") -> tuple[dict | None, float]:
    """The resident's own work (finished or under way) a proposed name most
    resembles, and how strongly (0..1; the same name is 1). Failed, derelict and
    cancelled works do not count: trying again is not a repeat."""
    from . import facts as facts_mod
    best, score = None, 0.0
    for w in world.works:
        if w["id"] == exclude or agent_id not in w["authors"] or w["status"] in GONE_WRONG:
            continue
        s = 1.0 if _norm(w["name"]) == _norm(name) else facts_mod.similarity(w["name"], name)
        if s > score:
            best, score = w, s
    return best, score


def cancel(world: "World", work: dict, original: dict, now: int) -> None:
    """A work that only repeats one its maker already made is set down -- kept on
    the record as cancelled, with a memory saying why (never silently deleted)."""
    work["status"] = "cancelled"
    work["uses"].append({"day": now // DAY + 1, "what": "cancelled", "repeats": original["id"]})
    for aid in work["authors"]:
        a = world.agents.get(aid)
        if a is not None:
            a.memory.add(MemoryItem(minute=now, importance=5, kind="reflection", tags=["work"],
                                    text=texts.T("work_cancelled_repeat", name=work["name"],
                                                 day=original.get("completed_day") or original.get("started_day"))))


# ---- for prompts and pages -------------------------------------------------------

def progress_line(work: dict) -> str:
    pct = int(100 * min(1.0, work["hours_done"] / max(0.1, work["hours_needed"])))
    return texts.T("work_progress", name=work["name"], category=texts.category_name(work["category"]),
                   loc=work["location"], pct=pct)


def skills_line(agent: "Agent") -> str:
    have = [(s, level(agent, s)) for s in SKILLS if level(agent, s) > 0]
    return ", ".join(f"{texts.skill_name(s)} {texts.T('skill_level', n=n)}" for s, n in have)
