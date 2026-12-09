"""Life transitions -- Level 0, data-driven.

A long-held intention ("I should quit my job") only matters if the town can act
on it. A ``TransitionTemplate`` is a named life change with a precondition (may
this agent do it now?) and pure ``effects`` (mutate occupation / wage / routine /
mood). Nobody "decides" one in a prompt: each template also has a ``maturity`` --
points from state the town already keeps -- and once that is ripe the daily rule in
agents/life.py rolls for it; the engine applies a hit at that same day boundary.

No LLM here -- templates are plain rules. The registry is the whole surface: add
a template, it becomes available to every agent whose precondition passes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable

from .routine import Routine, RoutineEntry, hm

if TYPE_CHECKING:
    from ..world.world import World
    from .agent import Agent

TRANSITION_COOLDOWN_DAYS = 7          # min sim-days between one agent's life changes

# ---- relationship stages (milestones) --------------------------------------
# Friendship bands. A conversation that crosses a boundary is a visible beat.
_STAGE_ORDER = ["stranger", "acquaintance", "friend", "close"]


def rel_stage(friendship: float) -> str:
    return ("stranger" if friendship < 35 else "acquaintance" if friendship < 55
            else "friend" if friendship < 75 else "close")


def stage_rank(stage: str) -> int:
    return _STAGE_ORDER.index(stage) if stage in _STAGE_ORDER else 0


# ---- routine builders ------------------------------------------------------
# Each keeps the agent's own home as the sleep anchor, so `Agent.home` stays valid
# after a swap. Capture `home` BEFORE reassigning the routine (home reads it).

def _mk(entries: list[tuple[int, str, str]]) -> Routine:
    return Routine([RoutineEntry(t, a, l) for (t, a, l) in entries])


def job_search_routine(home: str) -> Routine:
    """A job-seeker's day: mornings updating applications at home, then out around
    town (market, cafe, park) asking around, home by evening."""
    return _mk([
        (hm(8, 0), "eat", home),
        (hm(9, 0), "rest", home),          # applications / calls at home
        (hm(11, 0), "rest", "market"),     # asking around
        (hm(13, 0), "eat", "cafe"),
        (hm(14, 30), "rest", "park"),
        (hm(16, 30), "rest", "market"),
        (hm(18, 30), "eat", home),
        (hm(20, 0), "rest", home),
        (hm(22, 30), "sleep", home),
    ])


def shop_follow_routine(home: str, shop: str) -> Routine:
    """Staff shadow the shop's open hours. The shop's weekly closed day is handled
    by the same day-off logic as the owner (see decision.decide via `employer`), so
    it isn't baked into the timetable here."""
    return _mk([
        (hm(7, 30), "eat", home),
        (hm(8, 30), "work", shop),
        (hm(12, 30), "eat", shop),
        (hm(13, 30), "work", shop),
        (hm(18, 0), "eat", home),
        (hm(20, 0), "rest", home),
        (hm(22, 30), "sleep", home),
    ])


def freelance_routine(home: str) -> Routine:
    """Working for oneself from home, with a cafe lunch and an evening unwind."""
    return _mk([
        (hm(8, 30), "eat", home),
        (hm(9, 30), "work", home),
        (hm(12, 30), "eat", "cafe"),
        (hm(14, 0), "work", home),
        (hm(18, 30), "eat", home),
        (hm(20, 0), "rest", "park"),
        (hm(22, 30), "sleep", home),
    ])


# ---- template model --------------------------------------------------------

@dataclass
class TransitionTemplate:
    id: str
    label: str                                   # one line, shown to reflection
    goal: str                                    # the new life goal this installs
    occupation: str
    precondition: Callable[["Agent", "World"], bool]
    effects: Callable[["Agent", "World"], None]  # mutate profile/state/routine only
    clears_goal: tuple[str, ...] = ()            # drop existing goals matching these substrings
    resolves_secret_kw: tuple[str, ...] = ()     # resolve owner's secrets whose text matches (engine-side)
    label_zh: str = ""                           # the same, written for a zh-native town
    goal_zh: str = ""
    # How ripe this change is for this resident: named signals -> points, all read
    # from existing state (see the signal helpers below). The change is eligible once
    # the points reach pacing.MATURITY_THRESHOLD; agents/life.py rolls it from there.
    maturity: Callable[["Agent", "World", object, int], dict] | None = None

    def label_text(self) -> str:
        from . import texts
        return self.label_zh if texts.zh_native() and self.label_zh else self.label

    def goal_text(self) -> str:
        from . import texts
        return self.goal_zh if texts.zh_native() and self.goal_zh else self.goal


REGISTRY: dict[str, TransitionTemplate] = {}


def _register(t: TransitionTemplate) -> TransitionTemplate:
    REGISTRY[t.id] = t
    return t


def _owns_shop(a: "Agent", w: "World") -> bool:
    return any(l.owner == a.id and l.price > 0 for l in w.locations.values())


_NO_JOB = {"job seeker", "retired", "student", "freelancer"}


def available_for(agent: "Agent", world: "World") -> list[TransitionTemplate]:
    """Every template whose precondition currently passes for this agent."""
    return [t for t in REGISTRY.values() if t.precondition(agent, world)]


# ---- maturity signals --------------------------------------------------------
# Each returns points from state the town already keeps. ``now`` is the sim minute.

def _capped(x: float, cap: float) -> float:
    return round(max(0.0, min(cap, x)), 1)


def sig_chapter_days(a: "Agent", now: int, kws: tuple, per_day: float, cap: float) -> float:
    """Days the resident's open pursuit chapter on this theme has been running."""
    from . import chapters as chapters_mod
    if not chapters_mod.goal_matches_chapter(a.chapter, *kws):
        return 0.0
    return _capped((now // 1440 + 1 - a.chapter.started_on) * per_day, cap)


def sig_secret_days(a: "Agent", secrets, now: int, kws: tuple, per_day: float, cap: float) -> float:
    """The longest one of their own secrets on this theme has hung (or hung, if it
    has since been laid to rest)."""
    best = 0
    for s in (secrets.secrets_of(a.id) if secrets is not None else []):
        if any(k in s.text.lower() for k in kws):
            end = s.resolved_minute if s.resolved and s.resolved_minute >= 0 else now
            best = max(best, (end - s.created_minute) // 1440)
    return _capped(best * per_day, cap)


def sig_low_mood(a: "Agent", per_day: float, cap: float) -> float:
    return _capped(a.state.low_mood_days * per_day, cap)


def sig_skipped_work(a: "Agent", now: int, each: float, cap: float, window_days: int = 30) -> float:
    from . import texts
    marks = set(texts._CATALOGUE["skipped_work_self"])
    lo = now - window_days * 1440
    n = sum(1 for m in a.memory.items if m.minute >= lo and m.text in marks)
    return _capped(n * each, cap)


def sig_seeking_days(a: "Agent", now: int, per_day: float, cap: float) -> float:
    """Days out of work since the change that left them looking."""
    if a.profile.occupation.lower() != "job seeker":
        return 0.0
    return _capped((now // 1440 - a.state.last_transition_day) * per_day, cap)


def maturity_of(tmpl: "TransitionTemplate", a: "Agent", w: "World", secrets, now: int) -> tuple[float, dict]:
    """(total points, the signals that made them up)."""
    parts = tmpl.maturity(a, w, secrets, now) if tmpl.maturity is not None else {}
    parts = {k: v for k, v in parts.items() if v}
    return round(sum(parts.values()), 1), parts


_JOB_KW = ("job", "quit", "resign", "工作", "辭職", "辭掉")
_JOB_SECRET_KW = ("interview", "resign", "quit", "job", "面試", "辭職", "辭掉", "工作")
_FREELANCE_KW = ("freelanc", "on my own", "接案", "自立", "自己的方式")


def _mat_quit(a: "Agent", w: "World", secrets, now: int) -> dict:
    return {"chapter_days": sig_chapter_days(a, now, _JOB_KW, 1.0, 60),
            "secret_days": sig_secret_days(a, secrets, now, _JOB_SECRET_KW, 0.5, 20),
            "low_mood_days": sig_low_mood(a, 3.0, 30),
            "skipped_work": sig_skipped_work(a, now, 10.0, 30)}


def _mat_shop(shop_id: str):
    def mat(a: "Agent", w: "World", secrets, now: int) -> dict:
        shop = w.locations.get(shop_id)
        owner = shop.owner if shop is not None else ""
        return {"seeking_days": sig_seeking_days(a, now, 6.0, 60),
                "owner_friendship": _capped((a.rel(owner).friendship - 50) * 0.4, 20) if owner else 0.0,
                "short_of_money": 20.0 if a.state.money < 200 else 0.0}
    return mat


def _mat_freelance(a: "Agent", w: "World", secrets, now: int) -> dict:
    return {"seeking_days": sig_seeking_days(a, now, 4.0, 40),
            "chapter_days": sig_chapter_days(a, now, _FREELANCE_KW, 1.0, 40),
            "low_mood_days": sig_low_mood(a, 3.0, 30),
            "skipped_work": sig_skipped_work(a, now, 10.0, 30),
            "openness": _capped(a.profile.personality.get("openness", 0.5) * 10, 10)}


# ---- the four starter templates --------------------------------------------

def _pre_quit(a: "Agent", w: "World") -> bool:
    return a.profile.occupation.lower() not in _NO_JOB and not _owns_shop(a, w)


def _eff_quit(a: "Agent", w: "World") -> None:
    home = a.home                         # read before the routine swap
    a.profile.occupation = "job seeker"
    a.profile.daily_wage = 0.0
    a.state.employer = ""
    a.state.mood = "anxious"
    a.routine = job_search_routine(home)


_register(TransitionTemplate(
    id="quit_job", label="quit your current job to look for something that fits better",
    goal="Find a job that feels right", occupation="job seeker",
    precondition=_pre_quit, effects=_eff_quit,
    clears_goal=("job", "quit", "resign", "工作", "辭職", "辭掉"),
    resolves_secret_kw=("interview", "resign", "quit", "job", "面試", "辭職", "辭掉", "工作"),
    label_zh="辭掉現在的工作,去找更適合自己的", goal_zh="找到一份感覺對的工作",
    maturity=_mat_quit,
))


def _shop_precondition(shop_id: str):
    def pre(a: "Agent", w: "World") -> bool:
        shop = w.locations.get(shop_id)
        if shop is None or not shop.owner or shop.owner == a.id:
            return False
        if a.state.employer == shop.owner:       # already works there
            return False
        if _owns_shop(a, w):                      # a shop owner won't go be someone's staff
            return False
        seeking = a.profile.occupation.lower() == "job seeker"
        return seeking or a.rel(shop.owner).friendship >= 50
    return pre


def _shop_effects(shop_id: str, occupation: str):
    def eff(a: "Agent", w: "World") -> None:
        home = a.home
        shop = w.locations[shop_id]
        a.profile.occupation = occupation
        a.profile.daily_wage = 45.0               # paid by the owner (real transfer at settlement)
        a.state.employer = shop.owner
        a.state.mood = "neutral"
        a.routine = shop_follow_routine(home, shop_id)
    return eff


_register(TransitionTemplate(
    id="take_job_cafe", label="take a job working at the cafe",
    goal="Make a real go of working at the cafe", occupation="cafe staff",
    precondition=_shop_precondition("cafe"), effects=_shop_effects("cafe", "cafe staff"),
    clears_goal=("job", "quit", "resign", "工作", "辭職", "辭掉"),
    label_zh="去咖啡館工作", goal_zh="在咖啡館好好做出一番成績",
    maturity=_mat_shop("cafe"),
))

_register(TransitionTemplate(
    id="take_job_bakery", label="take a job working at the bakery",
    goal="Make a real go of working at the bakery", occupation="bakery staff",
    precondition=_shop_precondition("bakery"), effects=_shop_effects("bakery", "bakery staff"),
    clears_goal=("job", "quit", "resign", "工作", "辭職", "辭掉"),
    label_zh="去麵包店工作", goal_zh="在麵包店好好做出一番成績",
    maturity=_mat_shop("bakery"),
))


def _pre_freelance(a: "Agent", w: "World") -> bool:
    return a.profile.occupation.lower() != "freelancer" and not _owns_shop(a, w)


def _eff_freelance(a: "Agent", w: "World") -> None:
    home = a.home
    a.profile.occupation = "freelancer"
    a.profile.daily_wage = 35.0
    a.state.employer = ""
    a.state.mood = "neutral"
    a.routine = freelance_routine(home)


_register(TransitionTemplate(
    id="freelance_from_home", label="strike out on your own, freelancing from home",
    goal="Build a freelance living on my own terms", occupation="freelancer",
    precondition=_pre_freelance, effects=_eff_freelance,
    clears_goal=("job", "quit", "resign", "工作", "辭職", "辭掉"),
    label_zh="自立門戶,在家接案", goal_zh="照自己的方式,靠接案過生活",
    maturity=_mat_freelance,
))
