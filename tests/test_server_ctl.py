"""start / stop pick their database checks from AI_TOWN_DB_URL, not from Docker.

    python -m unittest tests.test_server_ctl -v

No server, no database, no Docker: every subprocess and HTTP call is faked.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import subprocess
import unittest
from unittest import mock

_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "server_ctl.py")
_spec = importlib.util.spec_from_file_location("server_ctl", _PATH)
ctl = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ctl)


def done(out: str = "", code: int = 0) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess([], code, stdout=out, stderr="")


class Runner:
    """Stands in for server_ctl._run: answers db_check and docker, records every call."""

    def __init__(self, kind: str, ping: int = 0, snapshot: str = "", snapshot_code: int = 0):
        self.kind, self.ping, self.snapshot, self.snapshot_code = kind, ping, snapshot, snapshot_code
        self.calls: list[list[str]] = []

    def __call__(self, cmd):
        self.calls.append(cmd)
        if cmd[0] == "docker":
            return done("abc123\n")
        if cmd[-2].endswith("db_check.py"):
            return {"kind": done(self.kind), "ping": done("ConnectionRefusedError", self.ping),
                    "snapshot": done(self.snapshot, self.snapshot_code)}[cmd[-1]]
        return done()

    def docker_calls(self):
        return [c for c in self.calls if c[0] == "docker"]


class EnsureDb(unittest.TestCase):
    def ensure(self, runner):
        with mock.patch.object(ctl, "_run", runner), contextlib.redirect_stdout(io.StringIO()) as out:
            return ctl.ensure_db(), out.getvalue()

    def test_a_remote_database_never_touches_docker(self):
        r = Runner("remote db.example.com/town\n")
        ok, out = self.ensure(r)
        self.assertTrue(ok)
        self.assertEqual(r.docker_calls(), [])
        self.assertIn("db.example.com/town", out)

    def test_an_unreachable_remote_database_refuses_to_start(self):
        r = Runner("remote db.example.com/town\n", ping=1)
        ok, out = self.ensure(r)
        self.assertFalse(ok)
        self.assertEqual(r.docker_calls(), [])
        self.assertIn("cannot reach the database db.example.com/town", out)

    def test_the_local_container_is_still_brought_up_through_docker(self):
        r = Runner("local 127.0.0.1:5433/aitown\n")
        ok, _ = self.ensure(r)
        self.assertTrue(ok)
        verbs = [c[1] for c in r.docker_calls()]
        self.assertEqual(verbs, ["version", "ps", "exec"])        # running already: no `docker start`
        self.assertIn("pg_isready", r.docker_calls()[-1])

    def test_no_database_configured_says_so_and_never_reaches_docker(self):
        r = Runner("unset\n")
        ok, out = self.ensure(r)
        self.assertFalse(ok)
        self.assertEqual(r.docker_calls(), [])
        self.assertIn("no database configured", out)


class StopSnapshotCheck(unittest.TestCase):
    STATE = {"paused": True, "inflight": 0, "drained": True, "minute": 96000, "clock": "Day 67"}

    def stop(self, runner):
        killed: list = []

        def get(path, timeout=5.0):
            return None if (killed and path == "/healthz") else dict(self.STATE)

        def run(cmd):
            if cmd[0] in ("taskkill",):
                killed.append(cmd)
            return runner(cmd)

        with mock.patch.object(ctl, "_run", run), mock.patch.object(ctl, "_get", get), \
                mock.patch.object(ctl, "_port_pids", lambda: {4242}), \
                mock.patch.object(ctl.os, "kill", lambda pid, sig: killed.append(pid), create=True), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            return ctl.stop(), killed, out.getvalue()

    def test_a_matching_snapshot_lets_the_server_stop_without_docker(self):
        r = Runner("remote db.example.com/town\n", snapshot="96000\n")
        code, killed, _ = self.stop(r)
        self.assertEqual(code, 0)
        self.assertTrue(killed)
        self.assertEqual(r.docker_calls(), [])

    def test_a_stale_snapshot_leaves_the_server_paused(self):
        code, killed, out = self.stop(Runner("remote db.example.com/town\n", snapshot="95990\n"))
        self.assertEqual(code, 1)
        self.assertEqual(killed, [])
        self.assertIn("snapshot on disk is minute 95990, clock is 96000", out)

    def test_an_unreadable_database_leaves_the_server_paused(self):
        code, killed, out = self.stop(Runner("remote db.example.com/town\n",
                                             snapshot="OSError: unreachable\n", snapshot_code=1))
        self.assertEqual(code, 1)
        self.assertEqual(killed, [])
        self.assertIn("could not read the snapshot", out)


if __name__ == "__main__":
    unittest.main()
