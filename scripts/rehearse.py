"""Rehearsal: fast-forward the live town in memory, and see what the rules do.

    python scripts/rehearse.py                    # 30 sim days from the live run's latest snapshot
    python scripts/rehearse.py --days 10
    python scripts/rehearse.py --eligible         # only list what is already eligible today
    python scripts/rehearse.py --snapshot f.json  # from a saved payload instead of the database
    python scripts/rehearse.py --save f.json      # also save the payload that was read

Read-only by construction: the snapshot is read with one SELECT and the connection is
closed; nothing attaches to the database afterwards (no Persistence.start, no hooks),
the provider is the mock, and the world lives in this process only. The live town is
never written to. Prints no connection details.
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


async def read_live_snapshot() -> dict:
    from sqlalchemy import text as sql_text

    from backend.app.db.persistence import Persistence
    from backend.app.llm.env import load_env
    load_env()
    url = os.environ.get("AI_TOWN_DB_URL", "")
    if not url:
        raise SystemExit("no database configured (AI_TOWN_DB_URL) -- pass --snapshot <file>")
    p = Persistence(url)
    try:
        async with p.engine.connect() as conn:
            row = (await conn.execute(sql_text(
                "select s.run_id, s.minute, s.payload from world_snapshots s "
                "join simulation_runs r on r.id = s.run_id where not r.archived "
                "order by s.created_at desc limit 1"))).first()
    finally:
        await p.engine.dispose()
    if row is None:
        raise SystemExit("no live snapshot found")
    return {"run_id": row[0], "minute": row[1], "payload": row[2]}


def build(payload: dict, run_id: str = ""):
    """A whole in-memory town from a snapshot payload, on the mock provider."""
    os.environ["AI_TOWN_LIVE"] = "0"
    os.environ["AI_TOWN_DB_URL"] = ""          # nothing below may reach a database
    os.environ["AI_TOWN_MOCK_MAKING"] = "1"    # the mock floor proposes and continues making projects
    os.environ["AI_TOWN_MOCK_TALKS"] = "1"     # ...and judges talks with something at stake (hash, not reading)
    from backend.app.agents.decision import DecisionEngine
    from backend.app.llm.factory import build_router
    from backend.app.simulation import snapshot as snapshot_mod
    from backend.app.simulation.engine import SimulationEngine
    from backend.app.world.world import World
    from data.seed import build_agents, build_locations

    world = World(build_locations(), build_agents())
    engine = SimulationEngine(world, DecisionEngine(build_router(live=False)))
    minute = snapshot_mod.restore(payload, engine, world, engine.decisions)
    engine.bootstrap(minute)
    engine.set_run_seed(run_id)
    return engine, world


def eligible_table(engine, world) -> list[dict]:
    """What the daily rule would roll right now (nothing is changed)."""
    from backend.app.agents import life as life_mod
    rows = []
    day = engine.now // 1440
    for a in world.agents.values():
        for c in life_mod.candidates(a, world, engine.decisions.secrets, engine.now):
            waited = day - int(a.state.eligible_since.get(c.key, day))
            rows.append({"agent": a.id, "key": c.key, "margin": round(c.margin, 1),
                         "days_eligible": waited, "p": life_mod.chance(waited, c.margin), "parts": c.parts})
    return rows


def friendship_hist(world) -> dict:
    vals = [r.friendship for a in world.agents.values() for r in a.relationships.values()]
    bands = collections.Counter("100" if v >= 99.5 else "70-99" if v >= 70 else "55-69" if v >= 55
                                else "35-54" if v >= 35 else "<35" for v in vals)
    return {"n": len(vals), "mean": round(sum(vals) / max(1, len(vals)), 1), **dict(sorted(bands.items()))}


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--snapshot", default="")
    ap.add_argument("--save", default="")
    ap.add_argument("--eligible", action="store_true")
    ap.add_argument("--events", default="", help="write every event of the rehearsal to this JSON file")
    args = ap.parse_args()

    if args.snapshot:
        snap = json.load(open(args.snapshot, encoding="utf-8"))
        if "payload" not in snap:
            snap = {"run_id": "", "minute": snap.get("minute", 0), "payload": snap}
    else:
        snap = await read_live_snapshot()
    if args.save:
        json.dump(snap, open(args.save, "w", encoding="utf-8"), ensure_ascii=False)
    engine, world = build(snap["payload"], snap.get("run_id", ""))
    from backend.app.simulation.engine import DAY_MIN, fmt_time
    print(f"loaded run {snap.get('run_id') or '(file)'} at {fmt_time(engine.now)} "
          f"(schema {snap['payload'].get('schema_version')})")

    print("\n== eligible today ==")
    for r in eligible_table(engine, world):
        print(f"  {r['agent']:<10} {r['key']:<24} margin {r['margin']:>5}  waited {r['days_eligible']}d  "
              f"p={r['p']:.2f}  {r['parts']}")
    if args.eligible:
        return

    before = friendship_hist(world)
    events: list = []
    engine.bus.subscribers.append(events.append)
    rolled: list[dict] = []
    start_day = engine.now // DAY_MIN
    for d in range(1, args.days + 1):
        # just past each midnight, so the day's settlement (and its dice) has run
        target = (start_day + d) * DAY_MIN + 6 * 60
        await engine.run_until(target)
        await engine.drain(target)
        rolled += [r for r in engine.life_table if r["fired"]]
        engine.life_table = []
    print(f"\n== rehearsed to {fmt_time(engine.now)} ({args.days} days, mock provider, nothing written) ==")
    verbs = collections.Counter(e.verb for e in events)
    tiers = collections.Counter(e.tier for e in events)
    print("events by tier:", dict(tiers))
    print("major / notable verbs:")
    for v, n in sorted(collections.Counter(e.verb for e in events if e.tier != "ambient").items(),
                       key=lambda kv: -kv[1]):
        print(f"  {v:<22} {n}")
    print("life dice that came up:")
    for r in rolled:
        print(f"  {r['agent']:<10} {r['key']:<24} p={r['p']:.2f} roll={r['roll']:.2f} after {r['days_eligible']}d")
    print("friendship before:", before)
    print("friendship after: ", friendship_hist(world))
    print("fact ledger:", len(world.facts), dict(collections.Counter(f["kind"] for f in world.facts)))
    print("works:", dict(collections.Counter(f"{w['category']}:{w['status']}" for w in world.works)))
    print("skills:", {a.id: {k: round(v, 2) for k, v in a.state.skills.items()} for a in world.agents.values() if a.state.skills})
    print("all verbs:", dict(sorted(verbs.items(), key=lambda kv: -kv[1])))
    print("talk outcomes:", dict(engine.decisions.talk_stats))
    print("gates:", dict(engine.decisions.gate_stats))
    extra = getattr(engine, "rehearsal_summary", None)
    if callable(extra):
        for line in extra():
            print(line)
    if args.events:
        json.dump([{"minute": e.minute, "kind": e.kind, "verb": e.verb, "actor": e.actor, "target": e.target,
                    "location": e.location, "text": e.text, "detail": e.detail, "tier": e.tier, "obj": e.obj}
                   for e in events], open(args.events, "w", encoding="utf-8"), ensure_ascii=False)


if __name__ == "__main__":
    asyncio.run(main())
