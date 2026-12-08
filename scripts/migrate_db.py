"""Move the town's database from one Postgres to another (pg_dump -> pg_restore).

    python scripts/migrate_db.py                       # DRY RUN (default): survey both sides
    python scripts/migrate_db.py --execute             # dump, restore, verify
    python scripts/migrate_db.py --check               # where would a server on the target resume?

    --from NAME / --to NAME   environment variables holding the two URLs
                              (default AI_TOWN_DB_URL -> AI_TOWN_NEON_URL; the real
                              environment first, then .env). Swap them to move back.

The source is only ever read (every session is read-only, pg_dump included). The
target is written by --execute alone, and only when it is empty of this project's
tables and no server answers on the port. The dump is a custom-format archive of the
whole source database, kept outside the repo; only the `public` schema is restored.
pg_dump / pg_restore run from the pgvector/pgvector:pg17 image so the client tools
match the server (docs/deploy.md); that step needs Docker, the rest does not.

Prints host/dbname only -- never a URL or a password.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import socket
import subprocess
import sys
import time
from urllib.parse import urlsplit

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sqlalchemy import text as sql_text

from backend.app.db import url as db_url
from backend.app.db.models import Base
from backend.app.llm.env import load_env

IMAGE = "pgvector/pgvector:pg17"
PORT = int(os.environ.get("AI_TOWN_PORT", "8010"))
DEFAULT_BACKUP_DIR = os.path.join(os.path.expanduser("~"), "Documents", "AITown-backups")
PROJECT_TABLES = set(Base.metadata.tables)


class Stop(Exception):
    """A precondition or a verification failed; the message says what state things are in."""


def server_running() -> bool:
    with socket.socket() as s:
        s.settimeout(1.0)
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def scrub(text: str, *urls: str) -> str:
    for u in urls:
        text = text.replace(u, "<url>")
        password = urlsplit(u).password
        if password:
            text = text.replace(password, "***")
    return text


async def survey(url: str) -> dict:
    """Everything the comparison needs from one database, in one read-only transaction."""
    from backend.app.db.persistence import Persistence

    p = Persistence(url)          # the project's own engine; never .start()
    try:
        async with p.engine.connect() as conn:
            await conn.execute(sql_text("SET TRANSACTION READ ONLY"))

            async def rows(sql: str) -> list:
                return list((await conn.execute(sql_text(sql))).all())

            out = {
                "version": (await rows("show server_version"))[0][0],
                "vector": next(iter(await rows("select extversion from pg_extension where extname = 'vector'")),
                               (None,))[0],
                "size": (await rows("select pg_size_pretty(pg_database_size(current_database()))"))[0][0],
                "tables": {}, "snapshots": [], "runs": [], "sequences": [],
            }
            for (name,) in await rows("select tablename from pg_tables where schemaname = 'public' order by 1"):
                out["tables"][name] = (await rows(f'select count(*) from public."{name}"'))[0][0]
            if "world_snapshots" in out["tables"]:
                out["snapshots"] = [tuple(r) for r in await rows(
                    "select run_id, minute, md5(payload::text) from world_snapshots order by run_id")]
            if "simulation_runs" in out["tables"]:
                out["runs"] = [tuple(r) for r in await rows(
                    "select id, archived from simulation_runs order by id")]
            out["sequences"] = [tuple(r) for r in await rows(
                "select sequencename, last_value from pg_sequences where schemaname = 'public' order by 1")]
            return out
    finally:
        await p.engine.dispose()


def major(version: str) -> str:
    return version.split(".")[0].split()[0]


def print_side(label: str, where: str, s: dict) -> None:
    print(f"{label}: {where}")
    print(f"  Postgres {s['version']}, vector {s['vector'] or 'not installed'}, {s['size']}, "
          f"{len(s['tables'])} public tables, {sum(s['tables'].values())} rows")


def compare(src: dict, dst: dict) -> list[str]:
    """Print the table-by-table comparison; return every mismatch as a sentence."""
    problems: list[str] = []
    names = sorted(set(src["tables"]) | set(dst["tables"]))
    width = max([len(n) for n in names] + [5])
    print(f"  {'table'.ljust(width)}  {'source':>9}  {'target':>9}")
    for n in names:
        a, b = src["tables"].get(n), dst["tables"].get(n)
        mark = "" if a == b else "   <-- MISMATCH"
        print(f"  {n.ljust(width)}  {('-' if a is None else a):>9}  {('-' if b is None else b):>9}{mark}")
        if a != b:
            problems.append(f"table {n}: source {a}, target {b}")
    print(f"  {'total'.ljust(width)}  {sum(src['tables'].values()):>9}  {sum(dst['tables'].values()):>9}")
    for label, key in (("latest snapshot per run (run_id, minute, payload md5)", "snapshots"),
                       ("simulation_runs archived flags", "runs"),
                       ("sequence positions", "sequences")):
        same = src[key] == dst[key]
        print(f"  {label}: {len(src[key])} on the source, {'identical' if same else 'DIFFERENT'} on the target")
        if not same:
            problems.append(f"{label} differ: source {src[key]!r} vs target {dst[key]!r}")
    return problems


def print_snapshots(s: dict) -> None:
    from backend.app.simulation.engine import fmt_time

    archived = dict(s["runs"])
    for run_id, minute, _ in sorted(s["snapshots"], key=lambda r: -r[1]):
        print(f"    run {run_id}  minute {minute}  {fmt_time(minute)}"
              f"{'  (archived)' if archived.get(run_id) else ''}")


def docker(script: str, url: str, backup_dir: str, *, read_only_mount: bool, urls: tuple) -> str:
    """Run one client-tool command from the pg17 image. The URL travels in the
    environment (DBURL), never on a command line."""
    mount = f"{backup_dir}:/backup" + (":ro" if read_only_mount else "")
    r = subprocess.run(["docker", "run", "--rm", "-e", "DBURL", "-v", mount, IMAGE, "sh", "-c", script],
                       env={**os.environ, "DBURL": url}, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise Stop(scrub((r.stderr or r.stdout).strip()[-1500:], url, *urls) or f"docker exited {r.returncode}")
    return r.stdout


def container_url(url: str) -> str:
    """The libpq URL as a container sees it: this machine's loopback is the host's."""
    libpq = db_url.libpq_url(url)
    host = urlsplit(libpq).hostname
    if host in ("127.0.0.1", "localhost"):
        userinfo, at, hostport = urlsplit(libpq).netloc.rpartition("@")
        libpq = libpq.replace(f"{userinfo}{at}{hostport}",
                              f"{userinfo}{at}{hostport.replace(host, 'host.docker.internal', 1)}", 1)
    return libpq


async def migrate(src_url: str, dst_url: str, execute: bool, backup_dir: str) -> None:
    src_where, dst_where = db_url.describe(src_url), db_url.describe(dst_url)
    mode = "EXECUTE" if execute else "DRY RUN"
    print(f"=== migrate_db [{mode}] {src_where} -> {dst_where} ===")
    src, dst = await survey(src_url), await survey(dst_url)
    print_side("source", src_where, src)
    print("  latest snapshot of each run:")
    print_snapshots(src)
    print_side("target", dst_where, dst)

    stamp = time.strftime("%Y%m%d-%H%M")
    dump_name = f"aitown-{stamp}.dump"
    dump_path = os.path.join(backup_dir, dump_name)

    blockers: list[str] = []
    if src_url == dst_url or src_where == dst_where:
        blockers.append("source and target are the same database")
    if not src["tables"]:
        blockers.append("the source has no public tables -- nothing to move")
    clash = sorted(set(dst["tables"]) & (PROJECT_TABLES | set(src["tables"])))
    if clash:
        blockers.append(f"the target already holds {len(clash)} of this project's tables ({', '.join(clash[:6])}"
                        f"{', ...' if len(clash) > 6 else ''}) -- it must be empty")
    if major(src["version"]) != major(dst["version"]):
        blockers.append(f"major versions differ (source {src['version']}, target {dst['version']})")
    if server_running():
        blockers.append(f"a server is answering on port {PORT} -- stop it first (scripts\\stop.bat)")
    if os.path.exists(dump_path):
        blockers.append(f"{dump_path} already exists")

    if clash:
        print("the target is not empty; comparing what is there against the source:")
        compare(src, dst)
    else:
        print("source tables:")
        width = max(len(n) for n in src["tables"]) if src["tables"] else 5
        for n, c in src["tables"].items():
            print(f"  {n.ljust(width)}  {c:>9}")

    print("steps:")
    print(f"  1. pg_dump -Fc (read-only session, {IMAGE}) {src_where} -> {dump_path}")
    print(f"  2. pg_restore --list: the archive must hold TABLE DATA for all {len(src['tables'])} public tables")
    print(f"  3. CREATE EXTENSION IF NOT EXISTS vector on {dst_where}")
    print(f"  4. pg_restore -n public --no-owner --no-acl --exit-on-error -> {dst_where}")
    print("  5. verify: count(*) of every table, each run's latest snapshot, archived flags, sequences")
    if blockers:
        print("BLOCKED:" if execute else "would be blocked:")
        for b in blockers:
            print(f"  - {b}")
    if not execute:
        print("DRY RUN -- nothing changed. Re-run with --execute to apply.")
        return
    if blockers:
        raise Stop("preconditions not met; nothing was written anywhere.")

    os.makedirs(backup_dir, exist_ok=True)
    urls = (src_url, dst_url)
    print(f"[1/5] dumping {src_where} ...")
    docker('PGOPTIONS="-c default_transaction_read_only=on" pg_dump -Fc -d "$DBURL" -f /backup/' + dump_name,
           container_url(src_url), backup_dir, read_only_mount=False, urls=urls)
    print(f"      {dump_path}  ({os.path.getsize(dump_path):,} bytes)")

    print("[2/5] checking the archive ...")
    listing = docker(f"pg_restore --list /backup/{dump_name}", "", backup_dir, read_only_mount=True, urls=urls)
    in_archive = {line.split()[-2] for line in listing.splitlines() if " TABLE DATA public " in line}
    if in_archive != set(src["tables"]):
        raise Stop(f"the archive holds data for {len(in_archive)} public tables, the source has "
                   f"{len(src['tables'])} (differing: {sorted(in_archive ^ set(src['tables']))}). "
                   f"The target is untouched; the dump is at {dump_path}.")
    print(f"      TABLE DATA for {len(in_archive)} public tables")

    print(f"[3/5] vector extension on {dst_where} ...")
    from backend.app.db.persistence import Persistence
    p = Persistence(dst_url)
    try:
        async with p.engine.begin() as conn:
            await conn.execute(sql_text("CREATE EXTENSION IF NOT EXISTS vector"))
    finally:
        await p.engine.dispose()

    print(f"[4/5] restoring public into {dst_where} ...")
    try:
        docker(f'pg_restore -d "$DBURL" -n public --no-owner --no-acl --exit-on-error /backup/{dump_name}',
               container_url(dst_url), backup_dir, read_only_mount=True, urls=urls)
    except Stop as err:
        raise Stop(f"pg_restore stopped at its first error:\n{err}\n"
                   f"The target {dst_where} now holds a PARTIAL restore (the vector extension plus whatever "
                   f"was created before the error) and must be emptied before another attempt. "
                   f"The source is untouched; the dump is at {dump_path}.") from None

    print("[5/5] verifying ...")
    dst = await survey(dst_url)
    problems = compare(src, dst)
    if problems:
        raise Stop("verification FAILED:\n  - " + "\n  - ".join(problems) +
                   f"\nThe restore itself finished without an error, so the target {dst_where} holds a complete "
                   f"but NON-MATCHING copy. Do not point a server at it. The source is untouched; "
                   f"the dump is at {dump_path}.")
    print(f"[done] {dst_where} matches {src_where}: {len(src['tables'])} tables, "
          f"{sum(src['tables'].values())} rows. Dump kept at {dump_path}.")
    print("Nothing points at the new database yet: switch AI_TOWN_DB_URL in .env, then start the server.")


async def check(url: str, env_name: str) -> None:
    """Read-only: load the target's latest snapshot the way the server would and say
    where it would resume. No server, no DDL, no write (Persistence.start is never called)."""
    os.environ["AI_TOWN_LIVE"] = "0"          # nothing here may reach a model
    from backend.app.agents.decision import DecisionEngine
    from backend.app.db.persistence import Persistence
    from backend.app.llm.factory import build_router
    from backend.app.simulation import snapshot as snapshot_mod
    from backend.app.simulation.engine import SimulationEngine, fmt_time
    from backend.app.world.world import World
    from data.seed import build_agents, build_locations, seed_secrets

    print(f"=== migrate_db --check  {env_name} = {db_url.describe(url)} (read-only) ===")
    p = Persistence(url)
    try:
        snap = await p.latest_snapshot()
        if snap is None:
            print("no snapshot: a server on this database would open a new run at Day 1.")
            return
        archived = await p.is_archived(snap["run_id"])
    finally:
        await p.engine.dispose()
    world = World(build_locations(), build_agents())
    engine = SimulationEngine(world, DecisionEngine(build_router()))
    seed_secrets(engine.decisions.secrets)
    minute = snapshot_mod.restore(snap["payload"], engine, world, engine.decisions)
    print(f"latest snapshot: run {snap['run_id']}, minute {snap['minute']}, "
          f"schema v{snap['payload'].get('schema_version')}")
    print(f"snapshot loads: {len(world.agents)} residents restored, clock at {fmt_time(minute)}")
    if archived:
        print("that run is ARCHIVED: a server would not continue it and would open a new run at Day 1.")
    elif os.environ.get("AI_TOWN_RESUME", "1") == "0":
        print("AI_TOWN_RESUME=0 is set: a server would ignore the snapshot and open a new run at Day 1.")
    else:
        print(f"a server on this database would resume run {snap['run_id']} at {fmt_time(minute)}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--from", dest="src", default="AI_TOWN_DB_URL", help="env var naming the source URL")
    parser.add_argument("--to", dest="dst", default="AI_TOWN_NEON_URL", help="env var naming the target URL")
    parser.add_argument("--execute", action="store_true", help="apply (default is a dry run)")
    parser.add_argument("--check", action="store_true", help="read-only: where would the target resume?")
    parser.add_argument("--backup-dir", default=os.environ.get("AI_TOWN_BACKUP_DIR", DEFAULT_BACKUP_DIR),
                        help=f"where the dump is kept, outside the repo (default {DEFAULT_BACKUP_DIR})")
    args = parser.parse_args()
    if args.check and args.execute:
        parser.error("--check and --execute are separate runs")
    sys.stdout.reconfigure(errors="replace")

    load_env()
    src_url, dst_url = os.environ.get(args.src, ""), os.environ.get(args.dst, "")
    missing = [n for n, u in ((args.src, src_url), (args.dst, dst_url)) if not u and not (args.check and n == args.src)]
    if missing:
        print(f"{' and '.join(missing)} not set (environment or .env).")
        return 2
    try:
        if args.check:
            asyncio.run(check(dst_url, args.dst))
        else:
            asyncio.run(migrate(src_url, dst_url, args.execute, args.backup_dir))
    except Stop as err:
        print(f"STOPPED: {err}")
        return 1
    except Exception as err:
        print("FAILED: " + scrub(f"{type(err).__name__}: {err}", src_url, dst_url)[:1500])
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
