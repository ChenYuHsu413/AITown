"""Relationships break and change -- Level 0, once a day.

Everything here reads and writes a resident's *own* side of a relationship; nothing
decides what the other person feels or says.

  friendship   every day a friendship above its stage's floor fades a little
               (FRIEND_FADE_PER_DAY), faster once the two have not spoken for
               FRIEND_SILENT_DAYS (FRIEND_DECAY_PER_DAY). It never falls below the
               floor of the stage it is in (acquaintance 35 / friend 55 / close 75),
               so contact is what keeps a number high, and silence alone never turns
               friends into strangers. Warm talks earn less the closer the number is
               to 100 (see Agent.apply_conversation_signals).
  romance      a couple that has not spoken for ROMANCE_SILENT_DAYS loses
               ROMANCE_DECAY_PER_DAY romance a day, each on their own side.
  estrangement conflict at/above ESTRANGE_CONFLICT on either side: the two stop
               seeking each other out until one face-to-face talk goes well.
  jealousy     someone with feelings for one of a new couple: conflict toward both,
               a drop in mood, a memory. Only their own state moves.
  cohabitation, breakup -- irreversible, so they are rolled with the life dice
               (agents/life.py); this module holds what they do to home and routine.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .. import pacing
from . import mood as mood_mod
from . import romance as romance_mod
from . import texts
from . import transitions as transitions_mod
from .core import MemoryItem
from .routine import Routine, RoutineEntry

if TYPE_CHECKING:
    from ..world.world import World
    from .agent import Agent

DAY = 24 * 60
STAGE_FLOOR = {"stranger": 0.0, "acquaintance": 35.0, "friend": 55.0, "close": 75.0}


def silent_days(agent: "Agent", other_id: str, now: int) -> int:
    last = agent.state.last_talk_minute.get(other_id)
    return (now - last) // DAY if last is not None else 10 ** 6


def fade_friendships(world: "World", now: int) -> list[dict]:
    """The daily fade. Returns the pairs whose stage it moved (none can: the floor
    is the stage's own -- kept as a list so a future rule change stays visible)."""
    for a in world.agents.values():
        for oid, r in a.relationships.items():
            floor = STAGE_FLOOR[transitions_mod.rel_stage(r.friendship)]
            if r.friendship <= floor:
                continue
            rate = (pacing.FRIEND_DECAY_PER_DAY if silent_days(a, oid, now) > pacing.FRIEND_SILENT_DAYS
                    else pacing.FRIEND_FADE_PER_DAY)
            r.friendship = max(floor, r.friendship - rate)
    return []


def fade_romance(world: "World", now: int) -> None:
    for a in world.agents.values():
        for oid, r in a.relationships.items():
            if r.romance_stage in ("dating", "partners") and r.romance > 0 \
                    and silent_days(a, oid, now) > pacing.ROMANCE_SILENT_DAYS:
                r.romance = max(0.0, r.romance - pacing.ROMANCE_DECAY_PER_DAY)


def new_estrangements(world: "World", now: int) -> list[tuple["Agent", "Agent"]]:
    """Pairs whose conflict just crossed the line. Marks both sides."""
    out = []
    seen: set[str] = set()
    for a in world.agents.values():
        for oid, r in a.relationships.items():
            b = world.agents.get(oid)
            key = "|".join(sorted((a.id, oid)))
            if b is None or key in seen or r.estranged or r.conflict < pacing.ESTRANGE_CONFLICT:
                continue
            seen.add(key)
            for x, y in ((a, b), (b, a)):
                rel = x.rel(y.id)
                rel.estranged, rel.estranged_day = True, now // DAY
                x.memory.add(MemoryItem(minute=now, importance=7, kind="reflection",
                                        text=texts.T("estranged_self", other=y.id)))
            out.append((a, b))
    return out


def reconcile_chance(agent: "Agent", other_id: str, now: int) -> float:
    """How likely this resident is, today, to go and try to talk it out."""
    r = agent.rel(other_id)
    waited = max(0, now // DAY - r.estranged_day)
    p = (pacing.RECONCILE_BASE_P + pacing.RECONCILE_AGREEABLE_P * agent.profile.personality.get("agreeableness", 0.5)
         + pacing.RECONCILE_DAY_P * waited)
    return round(min(pacing.RECONCILE_MAX_P, p), 4)


def reconciled(a: "Agent", b: "Agent", now: int) -> None:
    for x, y in ((a, b), (b, a)):
        r = x.rel(y.id)
        r.estranged = False
        r.conflict = min(r.conflict, pacing.RECONCILE_CONFLICT_TO)
        x.memory.add(MemoryItem(minute=now, importance=7, kind="reflection",
                                text=texts.T("reconciled", other=y.id)))
        mood_mod.nudge(x, pacing.MOOD_PROMISE_KEPT, texts.T("note_reconciled", other=y.id))


def jealousy(world: "World", a: "Agent", b: "Agent", now: int) -> list["Agent"]:
    """``a`` and ``b`` just became a couple. Everyone else carrying feelings for
    either takes it hard -- on their own side only."""
    hurt = []
    for x in world.agents.values():
        if x.id in (a.id, b.id) or not romance_mod.is_adult(x) or getattr(x.state, "status", "here") != "here":
            continue
        loved = next((y for y in (a, b) if x.rel(y.id).romance >= romance_mod.CRUSH
                      and romance_mod.eligible_pair(x, y)), None)
        if loved is None:
            continue
        for y in (a, b):
            r = x.rel(y.id)
            r.conflict += pacing.JEALOUSY_CONFLICT
            r.clamp()
        saw = x.state.location == a.state.location and x.state.current_action != "sleep"
        x.memory.add(MemoryItem(minute=now, importance=7, kind="reflection",
                                text=texts.T("jealous_seen" if saw else "jealous_heard", a=a.id, b=b.id)))
        mood_mod.nudge(x, -pacing.JEALOUSY_MOOD, texts.T("note_jealous", a=a.id, b=b.id))
        hurt.append((x, loved))
    return hurt


# ---- home ------------------------------------------------------------------

def rehome(agent: "Agent", new_home: str) -> str:
    """Move the resident's home: every routine entry at the old home goes to the new
    one. Returns the old home."""
    old = agent.home
    if old == new_home:
        return old

    def swap(entries):
        return [RoutineEntry(e.start, e.action, new_home if e.location == old else e.location) for e in entries]
    agent.routine = Routine(swap(agent.routine.entries), swap(agent.routine._weekend) or None)
    return old


def move_in(mover: "Agent", host: "Agent", now: int) -> str:
    """``mover`` moves into ``host``'s home. Returns the home they now share."""
    home = host.home
    mover.state.home_before = rehome(mover, home)
    mover.state.lives_with, host.state.lives_with = host.id, mover.id
    mover.memory.add(MemoryItem(minute=now, importance=9, kind="biography",
                                tags=[host.id, texts.display_name(host.id), f"loc:{home}"],
                                text=texts.T("moved_in_self", other=host.id, loc=home)))
    host.memory.add(MemoryItem(minute=now, importance=8, kind="reflection",
                               text=texts.T("moved_in_host", other=mover.id, loc=home)))
    return home


def move_apart(a: "Agent", b: "Agent", now: int) -> tuple["Agent", str] | None:
    """The two stop living together: whoever moved in goes back to where they lived
    before. Returns (who moved, where to), or None if they were not sharing a home."""
    if a.state.lives_with != b.id:
        return None
    mover = a if a.state.home_before else b
    a.state.lives_with = b.state.lives_with = ""
    back = mover.state.home_before
    mover.state.home_before = ""
    if not back or back == mover.home:      # they shared a building all along: nobody carries boxes
        return None
    rehome(mover, back)
    mover.memory.add(MemoryItem(minute=now, importance=6, kind="reflection",
                                text=texts.T("moved_apart_self", loc=back)))
    return mover, back


def break_up(leaver: "Agent", other: "Agent", now: int) -> None:
    """The couple is over: the stage ends both ways, friendship and trust take a
    heavy hit, and for a while the two can barely face each other."""
    day = now // DAY
    for x, y in ((leaver, other), (other, leaver)):
        r = x.rel(y.id)
        r.romance_stage, r.romance_stage_minute = "ended", now
        r.friendship -= pacing.BREAKUP_FRIEND_HIT
        r.trust -= pacing.BREAKUP_TRUST_HIT
        r.clamp()
        x.state.awkward_until[y.id] = day + pacing.BREAKUP_AVOID_DAYS
    leaver.memory.add(MemoryItem(minute=now, importance=9, kind="biography",
                                 tags=[other.id, texts.display_name(other.id)],
                                 text=texts.T("broke_up_self", other=other.id)))
    other.memory.add(MemoryItem(minute=now, importance=9, kind="biography",
                                tags=[leaver.id, texts.display_name(leaver.id)],
                                text=texts.T("broke_up_other", other=leaver.id)))
    mood_mod.nudge(leaver, -pacing.BREAKUP_MOOD_LEAVER, texts.T("note_breakup", other=other.id))
    mood_mod.nudge(other, -pacing.BREAKUP_MOOD_LEFT, texts.T("note_breakup", other=leaver.id))
    other.state.mood = "upset"
