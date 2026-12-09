"""Backfill the fact ledger for a run that lived before the ledger existed.

    python scripts/backfill_facts.py                       # DRY RUN on the live run (default)
    python scripts/backfill_facts.py --run <run_id>
    python scripts/backfill_facts.py --snapshot f.json     # dry run from a saved payload, no database
    python scripts/backfill_facts.py --execute             # write (server must be stopped)

Facts are rebuilt by the same rules the engine now uses (agents/facts.py), from what
the run already holds -- nothing is invented and no model is called:
  * ended wishes                (the snapshot: each resident's wishes)
  * closed pursuit chapters     (the snapshot: chapter_history)
  * completed landmarks         (the snapshot: locations' landmarks)
  * relationship milestones, confessions and their outcomes, life transitions
                                (the events table of that run)
The dry run lists every fact. --execute first copies the snapshot into
snapshot_archive, then writes `facts` into the snapshot and the rows into the facts
table. It refuses to run while a server answers on the port. Re-running is safe: a
fact already on the record (same subject + source) is skipped.

Prints no connection details.
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import hashlib
import json
import os
import re
import socket
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

REASON = "backfill-facts"
DAY = 24 * 60
PORT = int(os.environ.get("AI_TOWN_PORT", "8010"))
EVENT_VERBS = ("milestone", "transition", "romance_dating", "romance_rejected", "romance_partners",
               "proposal_waits", "broke_up", "estranged", "reconciled", "moved_in", "moved_apart")


def server_running() -> bool:
    with socket.socket() as s:
        s.settimeout(1.0)
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def _stable(fact: dict) -> dict:
    fact["id"] = hashlib.sha256(f"{fact['subject']}|{fact['source']}".encode()).hexdigest()[:10]
    return fact


def build_facts(payload: dict, events: list[dict]) -> list[dict]:
    """Every fact the run's own records state, oldest first."""
    from backend.app.agents import facts as facts_mod
    from backend.app.agents import texts
    from backend.app.agents.wishes import Wish
    from backend.app.simulation.engine import SimulationEngine

    out: list[dict] = []
    for aid, a in (payload.get("agents") or {}).items():
        for raw in a.get("wishes") or []:
            wish = Wish.from_dict(raw)
            if wish is None or wish.status not in ("completed", "failed", "abandoned"):
                continue
            out.append(facts_mod.wish_fact(aid, wish, wish.status, max(0, int(wish.ended_on or 1) - 1) * DAY))
        for rec in a.get("chapter_history") or []:
            ch = rec.get("chapter") or {}
            if ch.get("chapter_type") != "pursuit" or not ch.get("title"):
                continue
            out.append(facts_mod.make(
                "chapter_closed", aid, texts.T(f"fact_chapter_{rec.get('outcome', 'completed')}", title=ch["title"]),
                max(0, int(rec.get("ended_on") or 1) - 1) * DAY, source=f"chapter:{ch.get('id', '')}",
                meta={"title": ch["title"], "outcome": rec.get("outcome", "")}))
    for lid, loc in (payload.get("locations") or {}).items():
        for lm in loc.get("landmarks") or []:
            if lm.get("state") == "completed" and lm.get("created_by"):
                out.append(facts_mod.make(
                    "work_completed", lm["created_by"], texts.T("fact_landmark", lid=lm["id"], loc=lid),
                    int(lm.get("completed_minute") or 0), source=f"landmark:{lm['id']}",
                    meta={"title": lm.get("name_zh") or lm.get("name", "")}))
    zh = SimulationEngine._TRANSITION_RIPPLE_ZH if texts.zh_native() else SimulationEngine._TRANSITION_RIPPLE
    for e in events:
        if e["verb"] == "transition":
            what = zh.get(e["speech"])
            if what and e["actor"]:
                out.append(facts_mod.make("transition", e["actor"], texts.T("fact_transition", what=what),
                                          e["minute"], source=f"transition:{e['speech']}:{e['minute'] // DAY}",
                                          meta={"transition": e["speech"]}))
            continue
        out.extend(facts_mod.from_event(SimpleNamespace(
            verb=e["verb"], minute=e["minute"], actor=e["actor"], target=e["target"],
            location=e["location"], text=e["speech"])))
    out.sort(key=lambda f: (f["minute"], f["subject"]))
    return [_stable(f) for f in out]


def report(facts: list[dict], names: dict[str, str]) -> None:
    by_kind = collections.Counter(f["kind"] for f in facts)
    by_subject = collections.Counter(f["subject"] for f in facts)
    for f in facts:
        line = re.sub(r"\{agent:(\w+)\}", lambda m: names.get(m.group(1), m.group(1)), f["text"])
        line = re.sub(r"\{(?:loc|landmark):(\w+)\}", r"\1", line)
        print(f"  Day {f['day']:>3}  {names.get(f['subject'], f['subject'])}  [{f['kind']}]  {line}   <{f['source']}>")
    print(f"== {len(facts)} facts   by kind: {dict(by_kind)}")
    print(f"   by resident: { {names.get(k, k): v for k, v in by_subject.items()} }")


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="")
    ap.add_argument("--snapshot", default="", help="dry run from a saved payload (no database)")
    ap.add_argument("--execute", action="store_true")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    from data.seed import build_agents
    names = {a.id: a.name for a in build_agents()}

    if args.snapshot:
        raw = json.load(open(args.snapshot, encoding="utf-8"))
        facts = build_facts(raw.get("payload", raw), raw.get("events") or [])
        report(facts, names)
        print("DRY RUN from a file -- events of the run were not read unless the file carries them.")
        return

    from sqlalchemy import select, text as sql_text, update
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    from backend.app.db.models import EventRow, FactRow, WorldSnapshot
    from backend.app.db.persistence import Persistence
    from backend.app.llm.env import load_env
    load_env()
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
            run_id = args.run
            if not run_id:
                row = (await s.execute(sql_text(
                    "select s.run_id from world_snapshots s join simulation_runs r on r.id = s.run_id "
                    "where not r.archived order by s.created_at desc limit 1"))).first()
                if row is None:
                    print("no live run found.")
                    return
                run_id = row[0]
            snap = (await s.execute(select(WorldSnapshot).where(WorldSnapshot.run_id == run_id))).scalar_one_or_none()
            if snap is None:
                print(f"no snapshot for run {run_id}.")
                return
            payload = snap.payload
            rows = (await s.execute(
                select(EventRow.minute, EventRow.verb, EventRow.actor, EventRow.target, EventRow.location,
                       EventRow.speech)
                .where(EventRow.run_id == run_id, EventRow.verb.in_(EVENT_VERBS)).order_by(EventRow.id))).all()
        events = [{"minute": r[0], "verb": r[1], "actor": r[2] or "", "target": r[3] or "",
                   "location": r[4] or "", "speech": r[5] or ""} for r in rows]
        have = {(f.get("subject"), f.get("source")) for f in payload.get("facts") or []}
        facts = [f for f in build_facts(payload, events) if (f["subject"], f["source"]) not in have]
        print(f"run {run_id}  snapshot minute {payload.get('minute')}  "
              f"already on the record: {len(have)}  to add: {len(facts)}")
        report(facts, names)
        if not args.execute:
            print("DRY RUN -- nothing changed. Re-run with --execute (server stopped).")
            return
        if not facts:
            print("nothing to add.")
            return
        p.run_id = run_id
        aid = await p.archive_snapshot(payload, REASON)
        print(f"[archive] snapshot saved to snapshot_archive id={aid}")
        payload["facts"] = sorted((payload.get("facts") or []) + facts, key=lambda f: f["minute"])
        async with p.engine.begin() as conn:
            await conn.run_sync(lambda c: FactRow.__table__.create(c, checkfirst=True))
        async with p.session() as s:
            for f in facts:
                await s.execute(pg_insert(FactRow).values(
                    id=f["id"], run_id=run_id, day=f["day"], minute=f["minute"], kind=f["kind"],
                    subject=f["subject"], other=f["other"], text=f["text"], source=f["source"][:80],
                    meta=f["meta"] or None).on_conflict_do_nothing(index_elements=[FactRow.id]))
            await s.execute(update(WorldSnapshot).where(WorldSnapshot.run_id == run_id).values(payload=payload))
            await s.commit()
            n = (await s.execute(sql_text("select count(*) from facts where run_id = :r"), {"r": run_id})).scalar()
        print(f"[done] {len(facts)} facts written; facts table now holds {n} rows for this run; "
              f"snapshot carries {len(payload['facts'])}.")
    finally:
        await p.engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
