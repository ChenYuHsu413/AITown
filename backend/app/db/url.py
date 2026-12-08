"""Database URL handling -- standard library only, no driver imports.

A provider hands out a libpq connection string
(``postgresql://user:pw@host/db?sslmode=require&channel_binding=require``); the app
talks through SQLAlchemy + asyncpg, which rejects those two query parameters as
unknown keyword arguments. ``normalize`` turns either spelling into what
``create_async_engine`` takes, so ``.env`` can hold the provider's string untouched.

Nothing here ever returns or prints a password except ``normalize`` / ``libpq_url``
themselves, whose results go straight to a driver. Use ``describe`` for logs.
"""

from __future__ import annotations

import ssl
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_SCHEMES = ("postgresql+asyncpg", "postgresql", "postgres")
_LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
LOCAL_CONTAINER_PORT = 5433          # the aitown-pg Docker container (docs/deploy.md)


def _split(db_url: str):
    parts = urlsplit(db_url)
    if parts.scheme not in _SCHEMES:
        # never echo the URL: it carries the password
        raise ValueError(f"unsupported database URL scheme {parts.scheme!r} "
                         "(expected postgresql:// or postgresql+asyncpg://)")
    return parts


def is_pooler(db_url: str) -> bool:
    """A pgbouncer-family pooler endpoint: Supabase's pooler host, or a Neon endpoint
    whose hostname carries ``-pooler``. A direct connection is neither."""
    host = _split(db_url).hostname or ""
    return "pooler.supabase.com" in host or "-pooler" in host


def normalize(db_url: str) -> tuple[str, dict]:
    """``(url, connect_args)`` for ``create_async_engine``.

    * the scheme becomes ``postgresql+asyncpg``;
    * ``sslmode`` leaves the query string and becomes asyncpg's ``ssl`` argument
      (``disable`` -> False, anything else is passed by name);
    * ``channel_binding=require`` also leaves it. asyncpg has no SCRAM channel
      binding, so the protection it asks for (nobody sits between us and the server)
      is kept the way asyncpg can give it: a verified TLS session -- system trust
      store, hostname checked -- which is stricter than ``sslmode=require`` alone;
    * a pooler endpoint turns the prepared-statement cache off.

    A URL with neither parameter and no pooler comes back unchanged with no
    connect_args (the local container)."""
    parts = _split(db_url)
    query = parse_qsl(parts.query, keep_blank_values=True)
    sslmode = next((v for k, v in query if k == "sslmode"), None)
    binding = next((v for k, v in query if k == "channel_binding"), None)
    rest = [(k, v) for k, v in query if k not in ("sslmode", "channel_binding")]

    connect_args: dict = {}
    if sslmode is not None:
        connect_args["ssl"] = False if sslmode == "disable" else sslmode
    if binding == "require":
        if sslmode == "disable":
            raise ValueError("channel_binding=require cannot be combined with sslmode=disable")
        connect_args["ssl"] = ssl.create_default_context()
    if is_pooler(db_url):
        connect_args["statement_cache_size"] = 0

    url = urlunsplit(("postgresql+asyncpg", parts.netloc, parts.path, urlencode(rest), parts.fragment))
    return url, connect_args


def libpq_url(db_url: str) -> str:
    """The same database as a libpq URI, for pg_dump / pg_restore / psql (which
    understand sslmode and channel_binding themselves)."""
    parts = _split(db_url)
    return urlunsplit(("postgresql", parts.netloc, parts.path, parts.query, parts.fragment))


def describe(db_url: str) -> str:
    """``host[:port]/dbname`` -- the only form of a database URL fit for a log."""
    parts = _split(db_url)
    port = f":{parts.port}" if parts.port else ""
    return f"{parts.hostname or '?'}{port}/{parts.path.lstrip('/')}"


def is_local_container(db_url: str) -> bool:
    """True for the aitown-pg Docker container on this machine's loopback."""
    parts = _split(db_url)
    return parts.hostname in _LOCAL_HOSTS and parts.port == LOCAL_CONTAINER_PORT
