"""Database URL normalization: a provider's libpq string works as-is.

    python -m unittest tests.test_db_url -v

No database, no network, no .env: every URL here is made up.
"""

from __future__ import annotations

import ssl
import unittest
from unittest import mock

from backend.app.db import url as db_url

LOCAL = "postgresql+asyncpg://aitown:pw@127.0.0.1:5433/aitown"
NEON = ("postgresql://owner:s3cr%40t@ep-fake-name-12345678.c-5.ap-southeast-1.aws.neon.tech/neondb"
        "?sslmode=require&channel_binding=require")
NEON_POOLER = NEON.replace("ep-fake-name-12345678", "ep-fake-name-12345678-pooler")
SUPABASE = "postgresql+asyncpg://postgres.ref:pw@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres"


class Normalize(unittest.TestCase):
    def test_the_local_container_url_is_untouched(self):
        self.assertEqual(db_url.normalize(LOCAL), (LOCAL, {}))

    def test_a_plain_scheme_becomes_the_asyncpg_one(self):
        for scheme in ("postgresql", "postgres"):
            url, args = db_url.normalize(f"{scheme}://aitown:pw@127.0.0.1:5433/aitown")
            self.assertEqual(url, LOCAL)
            self.assertEqual(args, {})

    def test_the_raw_neon_string_loses_both_libpq_parameters(self):
        url, args = db_url.normalize(NEON)
        self.assertEqual(
            url, "postgresql+asyncpg://owner:s3cr%40t@ep-fake-name-12345678.c-5.ap-southeast-1.aws.neon.tech/neondb")
        self.assertEqual(set(args), {"ssl"})

    def test_channel_binding_require_becomes_a_verified_tls_session(self):
        ctx = db_url.normalize(NEON)[1]["ssl"]
        self.assertIsInstance(ctx, ssl.SSLContext)
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(ctx.check_hostname)

    def test_sslmode_alone_is_passed_to_asyncpg_by_name(self):
        base = "postgresql://u:p@db.example.com/x"
        self.assertEqual(db_url.normalize(base + "?sslmode=require"),
                         ("postgresql+asyncpg://u:p@db.example.com/x", {"ssl": "require"}))
        self.assertEqual(db_url.normalize(base + "?sslmode=disable")[1], {"ssl": False})
        self.assertEqual(db_url.normalize(base + "?sslmode=require&channel_binding=prefer")[1],
                         {"ssl": "require"})

    def test_other_query_parameters_survive(self):
        url, _ = db_url.normalize("postgresql://u:p@db.example.com/x?sslmode=require&application_name=town")
        self.assertEqual(url, "postgresql+asyncpg://u:p@db.example.com/x?application_name=town")

    def test_channel_binding_without_tls_is_refused(self):
        with self.assertRaises(ValueError):
            db_url.normalize("postgresql://u:p@db.example.com/x?sslmode=disable&channel_binding=require")

    def test_an_unknown_scheme_is_refused_without_echoing_the_url(self):
        with self.assertRaises(ValueError) as cm:
            db_url.normalize("mysql://u:hunter2@db.example.com/x")
        self.assertNotIn("hunter2", str(cm.exception))


class Pooler(unittest.TestCase):
    def test_poolers_turn_the_statement_cache_off(self):
        for url in (SUPABASE, NEON_POOLER):
            self.assertTrue(db_url.is_pooler(url))
            self.assertEqual(db_url.normalize(url)[1]["statement_cache_size"], 0)

    def test_direct_connections_keep_it(self):
        for url in (LOCAL, NEON):
            self.assertFalse(db_url.is_pooler(url))
            self.assertNotIn("statement_cache_size", db_url.normalize(url)[1])

    def test_pooler_in_a_password_or_dbname_does_not_count(self):
        self.assertFalse(db_url.is_pooler("postgresql://u:x-pooler@db.example.com/my-pooler"))


class Helpers(unittest.TestCase):
    def test_describe_shows_host_and_database_only(self):
        self.assertEqual(db_url.describe(LOCAL), "127.0.0.1:5433/aitown")
        shown = db_url.describe(NEON)
        self.assertEqual(shown, "ep-fake-name-12345678.c-5.ap-southeast-1.aws.neon.tech/neondb")
        self.assertNotIn("s3cr", shown)
        self.assertNotIn("owner", shown)

    def test_libpq_url_keeps_the_provider_parameters(self):
        self.assertEqual(db_url.libpq_url(NEON), NEON)
        self.assertEqual(db_url.libpq_url(LOCAL), "postgresql://aitown:pw@127.0.0.1:5433/aitown")

    def test_only_the_loopback_5433_database_is_the_local_container(self):
        self.assertTrue(db_url.is_local_container(LOCAL))
        self.assertTrue(db_url.is_local_container("postgresql://aitown:pw@localhost:5433/aitown"))
        self.assertFalse(db_url.is_local_container("postgresql://aitown:pw@127.0.0.1:5432/aitown"))
        self.assertFalse(db_url.is_local_container(NEON))


class PersistenceUsesIt(unittest.TestCase):
    def engine_call(self, url):
        from backend.app.db import persistence
        with mock.patch.object(persistence, "create_async_engine") as make, \
                mock.patch.object(persistence, "async_sessionmaker"):
            persistence.Persistence(url)
        return make.call_args

    def test_the_local_engine_is_built_exactly_as_before(self):
        call = self.engine_call(LOCAL)
        self.assertEqual(call.args, (LOCAL,))
        self.assertEqual(call.kwargs, {"pool_size": 5, "connect_args": {}})

    def test_the_raw_neon_string_reaches_the_engine_normalized(self):
        call = self.engine_call(NEON)
        self.assertTrue(call.args[0].startswith("postgresql+asyncpg://"))
        self.assertNotIn("sslmode", call.args[0])
        self.assertNotIn("channel_binding", call.args[0])
        self.assertIsInstance(call.kwargs["connect_args"]["ssl"], ssl.SSLContext)


if __name__ == "__main__":
    unittest.main()
