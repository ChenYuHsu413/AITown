"""Two corrections that come with the first-fixes round (docs/watch-reports/2026-12-10-first-fixes.md).
Dry-run by default.

    python scripts/fix_first_fixes.py                    # DRY RUN on the live run: prints before/after
    python scripts/fix_first_fixes.py --snapshot f.json  # dry run from a saved payload, no database
    python scripts/fix_first_fixes.py --execute          # archive, then write (server must be stopped)

1. Xue's Day-70 closure. The chapter "決定要不要辭職" was closed by the transition in
   which she quit her job, but the closure was written without that event and says
   she is still in no hurry to decide. The closure reflection runs again with the
   material it lacked (the triggering fact, her record since the chapter began),
   exactly as the engine now assembles it. The new line replaces the old in the
   chapter record, her biography memory, the chronicle beat, and on --execute the
   chapter ledger row, the memories row (re-embedded) and the events row. The model
   writes the line; nothing is hand-written. If the model is unavailable, nothing
   is changed.

2. Xixi's repeat project. "感測器讀取小程式" was finished on Day 72 and a second work
   of the same name was started on Day 73 -- the gate that now refuses this did not
   exist yet. The repeat under way is cancelled (kept on the record, status
   "cancelled") and each maker is left a memory saying why. Nothing is deleted.

Prints no connection details.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import socket
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

REASON = "first-fixes"
PORT = int(os.environ.get("AI_TOWN_PORT", "8010"))
XUE_CHAPTER = "21b18027"


def server_running() -> bool:
    with socket.socket() as s:
        s.settimeout(1.0)
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def build(payload: dict, run_id: str):
    """The town in memory, on the configured (real) provider chain, with no database."""
    url = os.environ.get("AI_TOWN_DB_URL", "")
    os.environ["AI_TOWN_DB_URL"] = ""            # the in-memory engine must not write anywhere
    from backend.app.agents.decision import DecisionEngine
    from backend.app.llm.factory import build_router
    from backend.app.simulation import snapshot as snapshot_mod
    from backend.app.simulation.engine import SimulationEngine
    from backend.app.world.world import World
    from data.seed import build_agents, build_locations
    world = World(build_locations(), build_agents())
    engine = SimulationEngine(world, DecisionEngine(build_router()))
    minute = snapshot_mod.restore(payload, engine, world, engine.decisions)
    engine.bootstrap(minute)
    engine.set_run_seed(run_id)
    os.environ["AI_TOWN_DB_URL"] = url
    return engine, world


async def plan_xue(payload: dict, engine, world) -> dict | None:
    from backend.app.agents import chapters as chapters_mod
    from backend.app.agents import texts
    xue = world.agents["xue"]
    rec_raw = next((r for r in payload["agents"]["xue"].get("chapter_history") or []
                    if (r.get("chapter") or {}).get("id") == XUE_CHAPTER), None)
    if rec_raw is None:
        print("[xue] the Day-70 chapter record is not in this snapshot -- skipped")
        return None
    chapter = chapters_mod.Chapter.from_dict(rec_raw["chapter"])
    beat = next((c for c in payload.get("chronicle") or []
                 if c.get("verb") == "chapter_closed" and c.get("actor") == "xue"
                 and c.get("speech") == rec_raw["biography_line"]), None)
    at = beat["minute"] if beat else (rec_raw["ended_on"] - 1) * 24 * 60 + 23 * 60
    reason = ((beat or {}).get("detail") or "").split(" · ", 2)[2:] or [""]
    # The old line itself must not be material for the new one.
    old_bio = [m for m in xue.memory.items if m.kind == "biography" and m.source_chapter_id == XUE_CHAPTER]
    for m in old_bio:
        xue.memory.items.remove(m)
    xue.memory.invalidate_weights()
    material = chapters_mod.closure_material(xue, world, chapter, engine.now, ended_minute=at)
    material.update(chapters_mod.closure_facts(xue, world, chapter, at, reason[0]))
    out = await engine.decisions.closure_reflection(xue, world, material, rec_raw["outcome"])
    for m in old_bio:
        xue.memory.items.append(m)
    xue.memory.items.sort(key=lambda m: m.minute)
    xue.memory.invalidate_weights()
    print("[xue] material -- what just happened:")
    for line in material.get("cause") or []:
        print("   ", texts.resolve(line) if hasattr(texts, "resolve") else line)
    print("[xue] material -- on the record since the chapter began:")
    for line in material.get("facts") or []:
        print("   ", line)
    if out is None:
        print("[xue] the closure reflection was unavailable -- nothing will change for Xue")
        return None
    print(f"[xue] BEFORE: {rec_raw['biography_line']}")
    print(f"[xue] AFTER : {out['biography_line']}")
    print(f"[xue] residue {rec_raw.get('emotional_residue')} -> {out['emotional_residue']}; "
          f"refs {[r['id'] for r in rec_raw.get('memory_refs') or []]} -> {[r['id'] for r in out['memory_refs']]}")
    return {"old": rec_raw["biography_line"], "new": out["biography_line"],
            "residue": out["emotional_residue"], "refs": out["memory_refs"], "minute": at}


def plan_xixi(payload: dict) -> dict | None:
    from backend.app.agents import works as works_mod
    world = type("W", (), {"works": payload.get("works") or []})()
    going = [w for w in world.works if "xixi" in (w.get("authors") or []) and w.get("status") in works_mod.LIVE]
    for w in going:
        hit, score = works_mod.duplicate_of(world, "xixi", w["name"], exclude=w["id"])
        if hit is not None and score >= 0.85:
            print(f"[xixi] repeat under way: [{w['id']}] 「{w['name']}」 started Day {w.get('started_day')} "
                  f"-- same as [{hit['id']}] 「{hit['name']}」 ({hit['status']} Day {hit.get('completed_day')})")
            print(f"[xixi] -> status in_progress -> cancelled; a memory for {w.get('authors')} saying why")
            return {"work": w["id"], "original": hit["id"]}
    print("[xixi] no repeat under way -- nothing to cancel")
    return None


def apply(payload: dict, engine, world, xue: dict | None, xixi: dict | None) -> list:
    """Apply both to the payload. Returns the new memory items (for the DB rows)."""
    from backend.app.agents import works as works_mod
    from backend.app.simulation import snapshot as snapshot_mod
    new_memories = []
    if xue:
        a = payload["agents"]["xue"]
        for r in a["chapter_history"]:
            if r["chapter"]["id"] == XUE_CHAPTER:
                r["biography_line"], r["emotional_residue"], r["memory_refs"] = xue["new"], xue["residue"], xue["refs"]
        for m in a["memory"]["items"]:
            if m.get("kind") == "biography" and m.get("source_chapter_id") == XUE_CHAPTER:
                m["text"] = xue["new"]
        for c in payload.get("chronicle") or []:
            if c.get("verb") == "chapter_closed" and c.get("actor") == "xue" and c.get("speech") == xue["old"]:
                c["speech"] = xue["new"]
    if xixi:
        w = next(x for x in world.works if x["id"] == xixi["work"])
        orig = next(x for x in world.works if x["id"] == xixi["original"])
        before = {aid: len(world.agents[aid].memory.items) for aid in w.get("authors") or [] if aid in world.agents}
        works_mod.cancel(world, w, orig, engine.now)
        for aid, n in before.items():
            new_memories += [(aid, m) for m in world.agents[aid].memory.items[n:]]
        fresh = snapshot_mod.capture(engine, world, engine.decisions)
        payload["works"] = fresh["works"]
        for aid in before:
            payload["agents"][aid]["memory"] = fresh["agents"][aid]["memory"]
    return new_memories


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot", default="", help="dry run from a saved payload (no database)")
    ap.add_argument("--execute", action="store_true")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    from backend.app.llm.env import load_env
    load_env()

    if args.snapshot:
        raw = json.load(open(args.snapshot, encoding="utf-8"))
        payload = raw.get("payload", raw)
        engine, world = build(json.loads(json.dumps(payload)), raw.get("run_id", ""))
        xue = await plan_xue(payload, engine, world)
        xixi = plan_xixi(payload)
        apply(payload, engine, world, xue, xixi)
        print("DRY RUN from a file -- nothing was written anywhere.")
        return

    from sqlalchemy import select, text as sql_text, update

    from backend.app.db.models import ChapterRow, EventRow, MemoryRow, WorkRow, WorldSnapshot
    from backend.app.db.persistence import Persistence
    url = os.environ.get("AI_TOWN_DB_URL", "")
    if not url:
        print("no database configured (AI_TOWN_DB_URL is not set).")
        return
    if args.execute and server_running():
        print(f"a server is answering on port {PORT} -- stop it first (scripts\\stop.bat). Nothing was changed.")
        return
    p = Persistence(url)
    try:
        async with p.session() as s:
            row = (await s.execute(sql_text(
                "select s.run_id from world_snapshots s join simulation_runs r on r.id = s.run_id "
                "where not r.archived order by s.created_at desc limit 1"))).first()
            if row is None:
                print("no live run found.")
                return
            run_id = row[0]
            snap = (await s.execute(select(WorldSnapshot).where(WorldSnapshot.run_id == run_id))).scalar_one()
            payload = snap.payload
        print(f"run {run_id}  snapshot minute {payload.get('minute')}")
        engine, world = build(json.loads(json.dumps(payload)), run_id)
        xue = await plan_xue(payload, engine, world)
        xixi = plan_xixi(payload)
        if not args.execute:
            print("DRY RUN -- nothing changed. Re-run with --execute (server stopped).")
            return
        if not (xue or xixi):
            print("nothing to change.")
            return
        p.run_id = run_id
        aid = await p.archive_snapshot(payload, REASON)
        print(f"[archive] snapshot saved to snapshot_archive id={aid}")
        new_memories = apply(payload, engine, world, xue, xixi)
        async with p.session() as s:
            if xue:
                await s.execute(update(ChapterRow).where(ChapterRow.chapter_id == XUE_CHAPTER).values(
                    biography_line=xue["new"], emotional_residue=xue["residue"]))
                emb = await p.embedder.embed(xue["new"])
                await s.execute(update(MemoryRow).where(
                    MemoryRow.run_id == run_id, MemoryRow.agent_id == "xue", MemoryRow.kind == "biography",
                    MemoryRow.source_chapter_id == XUE_CHAPTER).values(text=xue["new"], embedding=emb))
                await s.execute(update(EventRow).where(
                    EventRow.run_id == run_id, EventRow.verb == "chapter_closed", EventRow.actor == "xue",
                    EventRow.speech == xue["old"]).values(speech=xue["new"]))
            if xixi:
                w = next(x for x in world.works if x["id"] == xixi["work"])
                await s.execute(update(WorkRow).where(WorkRow.id == w["id"]).values(status="cancelled", data=w))
                for agent_id, m in new_memories:
                    s.add(MemoryRow(run_id=run_id, agent_id=agent_id, minute=m.minute, kind=m.kind,
                                    importance=m.importance, text=m.text, embedding=await p.embedder.embed(m.text),
                                    source_chapter_id=m.source_chapter_id))
            await s.execute(update(WorldSnapshot).where(WorldSnapshot.run_id == run_id).values(payload=payload))
            await s.commit()
        print("[done] written. Start the server as usual; it loads the corrected snapshot.")
    finally:
        await p.engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
