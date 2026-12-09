"""World state serialization -- the substrate for snapshot & resume.

``capture`` turns the whole live simulation (clock, every agent's state /
relationships / episodic memory, the rumor registry, per-location economy,
active world effects, the daily dialogue budget) into one JSON-safe dict.
``restore`` rebuilds that state onto a freshly-seeded world in place.

Resilience is the point: restore *overlays* snapshot values onto already-valid
dataclass instances field by field, so a payload missing a field (an older
schema, or a hand-truncated one) simply keeps the seed default instead of
crashing. A catastrophically bad payload raises, and the caller falls back to a
fresh start -- a broken snapshot must never block startup.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from ..agents.agent import Relationship
from ..agents.core import AgentState, Belief, MemoryItem
from ..social.rumors import Rumor, RumorVersion
from ..social.secrets import Secret

if TYPE_CHECKING:
    from ..agents.decision import DecisionEngine
    from ..world.world import World
    from .engine import SimulationEngine

# Bump when the payload shape changes. Restore is additive/defensive, so a new
# field just needs a sensible dataclass default -- old snapshots keep loading.
#   v1 -> v2: added per-agent semantic memory (beliefs).
#   v2 -> v3: added the secret registry (secrets & confiding).
#   v3 -> v4: added per-location landmarks (world objects & their progress).
#   v4 -> v5: town expansion to 10 residents + 2 locations. Restore is unchanged --
#             it only overlays agents/locations present in the payload, so an old
#             5-agent snapshot loads with the new 5 residents kept at seed state.
#   v5 -> v6: the rolling chronicle (town history) rides along; absent -> empty.
#   v6 -> v7: secret resolution lifecycle (about/resolved/resolved_minute/resolution).
#             Restore is additive, so a v6 snapshot loads with every secret unresolved.
#   v7 -> v8: life transitions -- transition/employer/milestone state (rides in the
#             state dict) plus the mutable profile (occupation/wage/goals) and the
#             live routine, so an applied change survives a resume. Older snapshots
#             keep the seed profile/routine.
#   v8 -> v9: romance -- relationship romance/romance_stage + per-agent copresence/
#             confession/awkward state (ride in the existing dicts) and the mutable
#             romantic_inclination. Older snapshots load with romance at 0.
#   v9 -> v10: equipment faults -- per-location `broken`. Older snapshots load un-broken.
#   v10 -> v11: life chapters -- per-agent `chapter` (current) + `chapter_history`, memory
#             `weight`/`source_chapter_id`/`tags` and belief `weight` (all ride in the
#             existing dicts via overlay), landmark `decoupled`. A v10 snapshot loads with
#             chapter=None (read as ordinary), every weight 1.0 -- see scripts/backfill_chapters.py.
#   v11 -> v12: per-agent `wishes` (structured private intentions + their rule-drive
#             state). Absent on a v11 snapshot -> the resident simply has no wish, which
#             is the pre-phase-2a behaviour; a malformed wish is skipped whole.
#   v12 -> v13: phase 2b -- per-wish novelty `embedding` and `born`, plus the agent's
#             `wish_last_attempt_day` cadence. Absent on a v12 snapshot: no embedding
#             means that wish simply never blocks a new one on novelty, and day 0
#             means the resident is due an attempt, which is the safe default.
#   v13 -> v14: the narrative layer -- the day's tiered beats, the pairs that have
#             talked, the relationship baseline deltas are measured from, and recent
#             digests. Absent on a v13 snapshot: deltas measure from the restored
#             relationships and every pair's next talk counts as its first.
#   v14 -> v15: activation -- mood_valence / mood_note / day_plan ride the agent
#             state dict, a promised meetup carries "promised", a location carries
#             closed_on. Absent on a v14 snapshot: even mood, no plan (the usual
#             day), no unplanned closure.
#   v15 -> v16: free actions -- the world's public objects, and seen_objects /
#             the plan's actions in the agent state. Absent on a v15 snapshot: no
#             objects yet, nothing seen.
#   v16 -> v17: the living town -- rule-triggered life events and changing
#             relationships (eligible_since / pending_* / lives_with / status ride the
#             state dict, estranged rides the relationship dict), the fact ledger
#             (`facts`), population (`gone`, `family`, each agent's `profile_full`,
#             a location's owner / vacant / loss_weeks), works and skills (`works`; skills / lessons ride the state
#             dict), and objects that remember being tended. Absent on a v16
#             snapshot: nothing pending, nobody estranged, an empty ledger (see
#             scripts/backfill_facts.py).
SCHEMA_VERSION = 17


# ---- capture -------------------------------------------------------------


def capture(engine: "SimulationEngine", world: "World", decisions: "DecisionEngine") -> dict:
    """Serialize the whole world to a single JSON-safe dict."""
    return {
        "schema_version": SCHEMA_VERSION,
        "minute": engine.now,
        "agents": {aid: _capture_agent(a) for aid, a in world.agents.items()},
        # v17: those who moved away or died, kept whole; and the town's newborns.
        "gone": {aid: _capture_agent(a) for aid, a in world.gone.items()},
        "family": [dict(f) for f in world.family],
        "rumors": {rid: dataclasses.asdict(r) for rid, r in decisions.rumors.rumors.items()},
        "secrets": {sid: dataclasses.asdict(s) for sid, s in decisions.secrets.secrets.items()},
        "locations": {
            lid: {
                "revenue": loc.revenue,
                "revenue_today": loc.revenue_today,
                "revenue_week": loc.revenue_week,
                "landmarks": [dict(lm) for lm in loc.landmarks],
                "broken": loc.broken,
                "closed_on": loc.closed_on,
                # v17: a shop can change hands, stand empty, or be renamed by a newcomer
                "owner": loc.owner, "vacant": loc.vacant, "loss_weeks": loc.loss_weeks,
                "name_zh": loc.name_zh,
            }
            for lid, loc in world.locations.items()
        },
        "active_effects": [dict(e) for e in world.active_effects],
        "objects": [dict(o) for o in world.objects],
        "facts": [dict(f) for f in world.facts],
        "works": [dict(w) for w in world.works],
        "dialogue": {"day": decisions._dialogue_day, "count": decisions._dialogues_today},
        "chronicle": [dict(c) for c in engine.chronicle[-200:]],
        "narrative": engine.narrative.capture(),
    }


def _capture_agent(agent) -> dict:
    r = agent.routine
    return {
        "state": dataclasses.asdict(agent.state),
        # Mutable-by-transition profile bits + the live routine, so a life change
        # (occupation/wage/goals/timetable) survives a resume. The rest of the
        # profile (id/name/personality/traits) is static and comes from the seed.
        "profile": {
            "occupation": agent.profile.occupation,
            "daily_wage": agent.profile.daily_wage,
            "goals": [dict(g) for g in agent.profile.goals],
            "romantic_inclination": agent.profile.romantic_inclination,   # mutated by life-change hooks
            "age": agent.profile.age,
        },
        # v17: the whole profile, so a resident who was not in the seed (a newcomer,
        # an adopted child) can be rebuilt from the snapshot alone.
        "profile_full": dataclasses.asdict(agent.profile),
        "routine": {
            "weekday": [[e.start, e.action, e.location] for e in r.entries],
            "weekend": [[e.start, e.action, e.location] for e in r._weekend],
        },
        "relationships": {oid: dataclasses.asdict(r) for oid, r in agent.relationships.items()},
        "memory": {
            "items": [dataclasses.asdict(m) for m in agent.memory.items],
            "importance_since_reflection": agent.memory.importance_since_reflection,
        },
        "semantic": {"beliefs": [dataclasses.asdict(b) for b in agent.semantic.beliefs]},
        # v11: the current life chapter (None = uninitialized -> ordinary) + history.
        "chapter": agent.chapter.to_dict() if agent.chapter is not None else None,
        "chapter_history": [r.to_dict() for r in agent.chapter_history],
        # v12: private intentions. Their drive bookkeeping rides along, so a
        # restart cannot re-count a blocked day or re-spend a daily attempt.
        "wishes": [w.to_dict() for w in agent.wishes],
        "wish_last_attempt_day": agent.wish_last_attempt_day,
    }


# ---- restore -------------------------------------------------------------


def restore(payload: dict, engine: "SimulationEngine", world: "World",
            decisions: "DecisionEngine") -> int:
    """Rebuild live state from ``payload`` in place. Returns the sim minute the
    caller should ``bootstrap`` from. Raises only on a payload that isn't a
    usable dict -- missing individual fields are tolerated (defaults kept)."""
    if not isinstance(payload, dict):
        raise ValueError(f"snapshot payload is {type(payload).__name__}, not a dict")

    minute = int(payload.get("minute", engine.now))

    # v17: population. Someone who left or died is moved out of the live cast;
    # someone the seed never knew is rebuilt from their stored profile. An older
    # snapshot has neither key: the seeded ten, all here.
    gone = payload.get("gone") if isinstance(payload.get("gone"), dict) else {}
    for aid, adata in list((payload.get("agents") or {}).items()) + list(gone.items()):
        if not isinstance(adata, dict):
            continue
        agent = world.agents.get(aid) or world.gone.get(aid) or _new_agent(adata)
        if agent is None:
            continue
        _restore_agent(agent, adata)
        world.agents.pop(aid, None)
        world.gone.pop(aid, None)
        (world.gone if aid in gone else world.agents)[aid] = agent
    if "family" in payload:
        world.family = [dict(f) for f in (payload.get("family") or []) if isinstance(f, dict)]
    engine.refresh_roster()

    if "rumors" in payload:
        decisions.rumors.rumors = _restore_rumors(payload.get("rumors") or {})

    if "secrets" in payload:                     # v3+; older snapshots keep the empty registry
        decisions.secrets.secrets = _restore_secrets(payload.get("secrets") or {})

    for lid, ldata in (payload.get("locations") or {}).items():
        loc = world.locations.get(lid)
        if loc is not None and isinstance(ldata, dict):
            if "revenue" in ldata:
                loc.revenue = float(ldata["revenue"])
            if "revenue_today" in ldata:
                loc.revenue_today = float(ldata["revenue_today"])
            if "revenue_week" in ldata:  # v5+; older snapshots keep 0.0
                loc.revenue_week = float(ldata["revenue_week"])
            if "landmarks" in ldata:     # v4+; older snapshots keep the seed landmarks
                loc.landmarks = [dict(lm) for lm in (ldata.get("landmarks") or []) if isinstance(lm, dict)]
            if "broken" in ldata:        # v10+; older snapshots load un-broken
                loc.broken = bool(ldata["broken"])
            if "closed_on" in ldata:     # v15+; older snapshots: no unplanned closure
                loc.closed_on = int(ldata["closed_on"] or 0)
            if "owner" in ldata:         # v17+; older snapshots keep the seed's owner
                loc.owner = str(ldata["owner"] or "")
                loc.vacant = bool(ldata.get("vacant"))
                loc.loss_weeks = int(ldata.get("loss_weeks") or 0)
                if ldata.get("name_zh"):
                    loc.name_zh = str(ldata["name_zh"])

    if "active_effects" in payload:
        world.active_effects = [dict(e) for e in (payload.get("active_effects") or [])]
    if "objects" in payload:     # v16+; older snapshots: no public objects yet
        world.objects = [dict(o) for o in (payload.get("objects") or []) if isinstance(o, dict)]
        from ..agents.actions import object_fields
        for o in world.objects:  # an object from before the kind/item/content split
            if "kind" not in o:
                o.update(object_fields(o))

    if "facts" in payload:       # v17+; older snapshots: an empty ledger
        world.facts = [dict(f) for f in (payload.get("facts") or [])
                       if isinstance(f, dict) and f.get("subject") and f.get("text")]

    if "works" in payload:       # v17+; older snapshots: nothing made yet
        world.works = [dict(w) for w in (payload.get("works") or [])
                       if isinstance(w, dict) and w.get("id") and w.get("authors")]

    dialogue = payload.get("dialogue") or {}
    if "day" in dialogue:
        decisions._dialogue_day = int(dialogue["day"])
    if "count" in dialogue:
        decisions._dialogues_today = int(dialogue["count"])

    if "chronicle" in payload:  # v6+; older snapshots keep the empty history
        engine.chronicle = [dict(c) for c in (payload.get("chronicle") or []) if isinstance(c, dict)]

    # v14: the narrative layer. A snapshot without it measures from where things stand.
    narrative = payload.get("narrative")
    if isinstance(narrative, dict):
        engine.narrative.restore(narrative)
    else:
        engine.narrative.rebaseline()

    return minute


def _overlay(obj, data: dict) -> None:
    """Copy only known, present fields from ``data`` onto dataclass ``obj``,
    leaving every absent field at its current (seed default) value."""
    names = {f.name for f in dataclasses.fields(obj)}
    for key, value in data.items():
        if key in names:
            setattr(obj, key, value)


def _new_agent(adata: dict):
    """A resident the seed does not have, from their stored profile (v17+). Returns
    None when the snapshot does not carry one (nothing to build from)."""
    from ..agents.agent import Agent
    from ..agents.core import AgentState, Profile
    from ..agents.routine import Routine, RoutineEntry
    full = adata.get("profile_full")
    if not isinstance(full, dict) or not full.get("id") or not full.get("name"):
        return None
    profile = Profile(id=str(full["id"]), name=str(full["name"]), age=int(full.get("age") or 30),
                      occupation=str(full.get("occupation") or ""), personality=dict(full.get("personality") or {}))
    _overlay(profile, full)
    home = str((adata.get("state") or {}).get("location") or "")
    return Agent(profile=profile, state=AgentState(location=home),
                 routine=Routine([RoutineEntry(23 * 60, "sleep", home)]))


def _restore_agent(agent, adata: dict) -> None:
    _overlay(agent.state, adata.get("state") or {})

    prof = adata.get("profile") or {}                # v8+; older snapshots keep seed occupation/wage/goals
    if "occupation" in prof:
        agent.profile.occupation = prof["occupation"]
    if "daily_wage" in prof:
        agent.profile.daily_wage = float(prof["daily_wage"])
    if isinstance(prof.get("goals"), list):
        agent.profile.goals = [dict(g) for g in prof["goals"] if isinstance(g, dict)]
    if "romantic_inclination" in prof:               # v9+; older snapshots keep the seed value
        agent.profile.romantic_inclination = float(prof["romantic_inclination"])
    if "age" in prof:                                # v17+; people grow older
        agent.profile.age = int(prof["age"])

    rt = adata.get("routine") or {}                  # v8+; a transitioned routine rides along
    if isinstance(rt.get("weekday"), list) and rt["weekday"]:
        from ..agents.routine import Routine, RoutineEntry
        wk = [RoutineEntry(int(e[0]), str(e[1]), str(e[2])) for e in rt["weekday"] if len(e) >= 3]
        we = [RoutineEntry(int(e[0]), str(e[1]), str(e[2])) for e in (rt.get("weekend") or []) if len(e) >= 3]
        agent.routine = Routine(wk, we or None)

    if "relationships" in adata:
        rels = {}
        for oid, rdata in (adata.get("relationships") or {}).items():
            rel = Relationship()
            _overlay(rel, rdata or {})
            rels[oid] = rel
        agent.relationships = rels

    if "memory" in adata:
        mem = adata.get("memory") or {}
        items = []
        for idata in mem.get("items", []):
            if not isinstance(idata, dict):
                continue
            item = MemoryItem(minute=idata.get("minute", 0), text=idata.get("text", ""))
            _overlay(item, idata)
            items.append(item)
        agent.memory.items = items
        agent.memory.importance_since_reflection = mem.get("importance_since_reflection", 0)
        agent.memory.invalidate_weights()   # v11 weights ride on the items; rebuild the lookup lazily

    if "semantic" in adata:                      # v2+; a v1 snapshot simply keeps the empty default
        sem = adata.get("semantic") or {}
        beliefs = []
        for bd in sem.get("beliefs", []):
            if not isinstance(bd, dict):
                continue
            b = Belief(subject=bd.get("subject", ""), text=bd.get("text", ""))
            _overlay(b, bd)
            beliefs.append(b)
        agent.semantic.beliefs = beliefs

    # v11+: chapters. Absent (older snapshot) -> chapter stays None (implicit ordinary).
    if isinstance(adata.get("chapter"), dict):
        from ..agents.chapters import Chapter
        agent.chapter = Chapter.from_dict(adata["chapter"])
    if isinstance(adata.get("chapter_history"), list):
        from ..agents.chapters import ChapterRecord
        agent.chapter_history = [ChapterRecord.from_dict(r) for r in adata["chapter_history"]
                                 if isinstance(r, dict)]

    # v12+: wishes. Absent -> none (pre-phase-2a behaviour); a malformed entry is
    # dropped whole rather than half-loaded.
    if isinstance(adata.get("wishes"), list):
        from ..agents.wishes import Wish
        restored = [Wish.from_dict(w) for w in adata["wishes"]]
        agent.wishes = [w for w in restored if w is not None]
    if isinstance(adata.get("wish_last_attempt_day"), int):   # v13+; absent -> 0 (due)
        agent.wish_last_attempt_day = adata["wish_last_attempt_day"]


def _restore_rumors(rdata: dict) -> dict:
    out: dict[str, Rumor] = {}
    for rid, data in rdata.items():
        if not isinstance(data, dict):
            continue
        rumor = Rumor(
            id=data.get("id", rid),
            origin=data.get("origin", ""),
            created_minute=data.get("created_minute", 0),
        )
        for key in ("subject", "sentiment", "resolved", "resolved_minute", "outcome", "from_secret_id"):
            if key in data:
                setattr(rumor, key, data[key])
        rumor.versions = [
            RumorVersion(
                agent_id=v.get("agent_id", ""), text=v.get("text", ""),
                heard_from=v.get("heard_from", ""), minute=v.get("minute", 0),
            )
            for v in data.get("versions", []) if isinstance(v, dict)
        ]
        out[rid] = rumor
    return out


def _restore_secrets(sdata: dict) -> dict:
    out: dict[str, Secret] = {}
    for sid, data in sdata.items():
        if not isinstance(data, dict):
            continue
        secret = Secret(id=data.get("id", sid), owner=data.get("owner", ""), text=data.get("text", ""))
        for key in ("sensitivity", "created_minute", "leaked", "leaked_by",
                    "about", "resolved", "resolved_minute", "resolution"):
            if key in data:                          # about/resolution absent on pre-v7 snapshots -> defaults
                setattr(secret, key, data[key])
        confided = data.get("confided_to")
        if isinstance(confided, dict):
            secret.confided_to = {str(k): int(v) for k, v in confided.items()}
        out[sid] = secret
    return out
