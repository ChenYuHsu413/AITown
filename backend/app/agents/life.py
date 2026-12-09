"""Irreversible things happen by rule -- Level 0.

A confession, a proposal, quitting a job: none of these is decided inside a prompt.
Once a day, at the settlement, each resident's eligible irreversible things are
listed from state the town already keeps, and each is rolled with reproducible dice:

    p = LIFE_BASE_P + LIFE_DAY_P * days_eligible + LIFE_MARGIN_P * (margin / 10)   (capped)

``margin`` is how far past its own threshold the thing is (romance above the
confession line, maturity points above the ripeness line). At most one thing per
resident per day; a life transition also keeps its 7-day cooldown. The model's only
part comes later: it plays the scene the rule has already settled.

What is eligible:
  confess   own romance >= CONFESS_ROMANCE and friendship >= CONFESS_FRIEND toward an
            eligible adult, neither side attached to someone, off the 14-day cooldown.
  propose   dating that person for DATING_TO_PARTNER_DAYS, own romance >= PARTNER_ROMANCE.
  cohabit   a couple for COHABIT_DATING_DAYS, both sides' romance >= COHABIT_ROMANCE,
            not yet sharing a home; whoever's dice come up moves in with the other.
  breakup   in a couple, and own conflict toward the partner >= BREAKUP_CONFLICT or
            own romance < BREAKUP_ROMANCE.
  <transition id>   the template's precondition holds and its maturity is ripe.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .. import pacing
from . import romance as romance_mod
from . import transitions as transitions_mod
from .actions import _roll

if TYPE_CHECKING:
    from ..world.world import World
    from .agent import Agent

DAY = 24 * 60


@dataclass
class Candidate:
    key: str                  # "confess:<id>" | "propose:<id>" | "cohabit:<id>" | "breakup:<id>" | "<transition id>"
    kind: str                 # confess | propose | cohabit | breakup | transition
    target: str               # the other resident, or the transition id
    margin: float             # points past the thing's own threshold
    parts: dict = field(default_factory=dict)   # what the margin was made of (for the record)


def chance(days_eligible: int, margin: float) -> float:
    p = (pacing.LIFE_BASE_P + pacing.LIFE_DAY_P * max(0, days_eligible)
         + pacing.LIFE_MARGIN_P * max(0.0, margin) / 10.0)
    return round(min(pacing.LIFE_MAX_P, p), 4)


def present(agent: "Agent") -> bool:
    """In town and alive (a departed or dead resident takes no part in any of this)."""
    return getattr(agent.state, "status", "here") == "here"


def turned_down_by(agent: "Agent", world: "World", other_id: str) -> int:
    """The last day (0-based) ``other_id`` turned this resident's confession down, from
    the fact ledger; a very old day if they never did."""
    days = [f["minute"] // DAY for f in getattr(world, "facts", None) or []
            if f["subject"] == agent.id and f.get("other") == other_id
            and str(f.get("source", "")).startswith("event:romance_rejected")]
    return max(days, default=-10**6)


def romance_candidates(agent: "Agent", world: "World", now: int) -> list[Candidate]:
    st = agent.state
    if (st.pending_confession or st.pending_proposal or st.pending_breakup
            or not romance_mod.is_adult(agent)):
        return []
    day = now // DAY
    out: list[Candidate] = []
    mine = romance_mod.attached_to(agent)
    for other in world.agents.values():
        if other.id == agent.id or not present(other) or not romance_mod.eligible_pair(agent, other):
            continue
        rel = agent.rel(other.id)
        if (not mine and rel.romance_stage in ("none", "crushing")
                and day - st.last_confess_day >= romance_mod.CONFESS_COOLDOWN_DAYS
                and day - turned_down_by(agent, world, other.id) >= pacing.CONFESS_SAME_TARGET_DAYS
                and rel.romance >= romance_mod.CONFESS_ROMANCE
                and rel.friendship >= romance_mod.CONFESS_FRIEND):
            out.append(Candidate(f"confess:{other.id}", "confess", other.id,
                                 rel.romance - romance_mod.CONFESS_ROMANCE,
                                 {"romance": round(rel.romance, 1), "friendship": round(rel.friendship, 1)}))
        if rel.romance_stage in ("dating", "partners"):
            together = day - rel.romance_stage_minute // DAY
            worst = max(rel.conflict - pacing.BREAKUP_CONFLICT, pacing.BREAKUP_ROMANCE - rel.romance)
            if rel.conflict >= pacing.BREAKUP_CONFLICT or rel.romance < pacing.BREAKUP_ROMANCE:
                out.append(Candidate(f"breakup:{other.id}", "breakup", other.id, worst,
                                     {"conflict": round(rel.conflict, 1), "romance": round(rel.romance, 1)}))
                continue
            theirs = other.rel(agent.id).romance
            if (not st.lives_with and not other.state.lives_with
                    and together >= pacing.COHABIT_DATING_DAYS
                    and rel.romance >= pacing.COHABIT_ROMANCE and theirs >= pacing.COHABIT_ROMANCE):
                out.append(Candidate(f"cohabit:{other.id}", "cohabit", other.id,
                                     min(rel.romance, theirs) - pacing.COHABIT_ROMANCE,
                                     {"romance": round(rel.romance, 1), "theirs": round(theirs, 1),
                                      "together_days": together}))
        if (rel.romance_stage == "dating"
                and day - rel.romance_stage_minute // DAY >= romance_mod.DATING_TO_PARTNER_DAYS
                and day - st.last_propose_day >= pacing.PROPOSE_COOLDOWN_DAYS
                and rel.romance >= romance_mod.PARTNER_ROMANCE):
            out.append(Candidate(f"propose:{other.id}", "propose", other.id,
                                 rel.romance - romance_mod.PARTNER_ROMANCE,
                                 {"romance": round(rel.romance, 1),
                                  "dating_days": day - rel.romance_stage_minute // DAY}))
    return out


def transition_candidates(agent: "Agent", world: "World", secrets, now: int) -> list[Candidate]:
    st = agent.state
    if st.pending_transition or now // DAY - st.last_transition_day < transitions_mod.TRANSITION_COOLDOWN_DAYS:
        return []
    out: list[Candidate] = []
    for tmpl in transitions_mod.available_for(agent, world):
        total, parts = transitions_mod.maturity_of(tmpl, agent, world, secrets, now)
        if total >= pacing.MATURITY_THRESHOLD:
            out.append(Candidate(tmpl.id, "transition", tmpl.id, total - pacing.MATURITY_THRESHOLD, parts))
    return out


def candidates(agent: "Agent", world: "World", secrets, now: int) -> list[Candidate]:
    """Everything irreversible this resident could do today, ripest first."""
    if not present(agent):
        return []
    out = romance_candidates(agent, world, now) + transition_candidates(agent, world, secrets, now)
    out.sort(key=lambda c: (-c.margin, c.key))
    return out


def note_mood(agent: "Agent") -> None:
    """One more low day, or the run of them is broken (called once per settlement)."""
    low = float(agent.state.mood_valence) <= pacing.LOW_MOOD_VALENCE
    agent.state.low_mood_days = agent.state.low_mood_days + 1 if low else 0


def roll(agent: "Agent", world: "World", secrets, now: int, seed: str = "") -> tuple[Candidate | None, list[dict]]:
    """Today's dice for one resident. Returns (the thing that fires or None, the
    table of what was eligible and how it rolled). Keeps ``eligible_since`` in step:
    a thing that stops being eligible forgets how long it had waited."""
    day = now // DAY
    cands = candidates(agent, world, secrets, now)
    since = agent.state.eligible_since
    agent.state.eligible_since = {c.key: int(since.get(c.key, day)) for c in cands}
    table: list[dict] = []
    hit: Candidate | None = None
    for c in cands:
        waited = day - agent.state.eligible_since[c.key]
        p = chance(waited, c.margin)
        r = _roll("life", seed, agent.id, c.key, day)
        fired = hit is None and r < p
        table.append({"agent": agent.id, "key": c.key, "kind": c.kind, "target": c.target,
                      "margin": round(c.margin, 1), "days_eligible": waited, "p": p,
                      "roll": round(r, 4), "fired": fired, "parts": c.parts})
        if fired:
            hit = c
    if hit is not None:
        agent.state.eligible_since.pop(hit.key, None)
    return hit, table
