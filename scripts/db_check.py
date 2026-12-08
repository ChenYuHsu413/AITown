"""Read-only questions about the database the server would use (AI_TOWN_DB_URL: the
real environment first, then .env). Called by server_ctl.py as a subprocess, so
start / stop work the same against the local container and a remote database and
need no Docker for the latter.

    python scripts/db_check.py kind       # "local <host/db>" | "remote <host/db>" | "unset"
    python scripts/db_check.py ping       # exit 0 when a connection opens
    python scripts/db_check.py snapshot   # minute of the snapshot written last ("" if none)

Goes through the project's own connection code (Persistence, never .start()), writes
nothing, and prints host/dbname only -- never the URL.
"""

from __future__ import annotations

import asyncio
import os
import sys
from urllib.parse import urlsplit

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from backend.app.db import url as db_url
from backend.app.llm.env import load_env


async def _ask(url: str, sql: str):
    from sqlalchemy import text as sql_text

    from backend.app.db.persistence import Persistence

    p = Persistence(url)
    try:
        async with p.engine.connect() as conn:
            return (await conn.execute(sql_text(sql))).scalar_one_or_none()
    finally:
        await p.engine.dispose()


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd not in ("kind", "ping", "snapshot"):
        print(__doc__)
        return 2
    load_env()
    url = os.environ.get("AI_TOWN_DB_URL", "")
    if not url:
        print("unset" if cmd == "kind" else "AI_TOWN_DB_URL is not set")
        return 0 if cmd == "kind" else 1
    try:
        where = db_url.describe(url)
        if cmd == "kind":
            print(("local " if db_url.is_local_container(url) else "remote ") + where)
            return 0
        if cmd == "ping":
            asyncio.run(_ask(url, "select 1"))
            print(f"ok {where}")
            return 0
        # the running world's snapshot is the one written last
        minute = asyncio.run(_ask(url, "select minute from world_snapshots order by created_at desc limit 1"))
        print("" if minute is None else minute)
        return 0
    except Exception as err:
        # a driver error names the host at most; scrub the URL and password anyway
        msg = f"{type(err).__name__}: {err}".replace(url, "<AI_TOWN_DB_URL>")
        password = urlsplit(url).password
        if password:
            msg = msg.replace(password, "***")
        print((msg.splitlines() or [""])[0][:300])
        return 1


if __name__ == "__main__":
    sys.exit(main())
