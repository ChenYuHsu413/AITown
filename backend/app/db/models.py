"""Database models (SQLAlchemy 2.0, async).

The tables:

    simulation_runs   one row per server boot / script run
    events            structured events (Event Contract v1, verbatim)
    memories          episodic memories + pgvector embedding (+ source_chapter_id, v11)
    llm_calls         the cost ledger (was in-memory UsageTracker only)
    world_snapshots   latest serialized world state per run (resume foundation)
    snapshot_archive  pre-operation backups saved before destructive admin ops
    translation_cache display-layer English->zh translations (translate once, keep)
    chapters          life-chapter ledger: one row per chapter per agent (started/closed)
    wishes            wish ledger: one row per wish (seeded/grown, and how it ended)
    wish_attempts     generation ledger: one row per attempt, however it turned out
    daily_digests     one sentence per closed sim day (narrative layer)
    relationship_deltas  per day, each directed pair whose friendship/trust/conflict moved
    public_objects    things residents left in public places
    facts             the fact ledger: what has already happened, one row each
    works             things residents make, in progress and finished

The events table mirrors the Event Contract exactly -- that was the point
of the structured-events refactor.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

EMBED_DIM = 64  # mock embedding dim; bump when switching to a real model


class Base(DeclarativeBase):
    pass


def _uuid() -> str:
    return uuid.uuid4().hex


class SimulationRun(Base):
    __tablename__ = "simulation_runs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    note: Mapped[str] = mapped_column(String(200), default="")
    # A closed era: read-only from then on. Resume never continues it; replay still reads it.
    archived: Mapped[bool] = mapped_column(Boolean, default=False)


class EventRow(Base):
    __tablename__ = "events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("simulation_runs.id"), index=True)
    minute: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(16))
    verb: Mapped[str] = mapped_column(String(24))
    actor: Mapped[str] = mapped_column(String(32), default="")
    target: Mapped[str] = mapped_column(String(32), default="")
    location: Mapped[str] = mapped_column(String(32), default="")
    speech: Mapped[str] = mapped_column(Text, default="")
    # Narrative layer (from the zh-native era on): major | notable | ambient, and the
    # chronicle's richer context. NULL on rows written before it -- never backfilled.
    tier: Mapped[str | None] = mapped_column(String(8), nullable=True, default=None)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    # made_object: the thing left, {kind, item, content}. NULL for every other verb.
    obj: Mapped[dict | None] = mapped_column(JSONB, nullable=True, default=None)

    __table_args__ = (Index("ix_events_run_minute", "run_id", "minute"),)


class MemoryRow(Base):
    __tablename__ = "memories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("simulation_runs.id"), index=True)
    agent_id: Mapped[str] = mapped_column(String(32), index=True)
    minute: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(16))
    importance: Mapped[int] = mapped_column(Integer, default=1)
    text: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBED_DIM))
    # v11: a ``biography`` memory traces back to the chapter it closed ("" otherwise).
    # Added to an existing DB by the ALTER in Persistence.start (create_all won't).
    source_chapter_id: Mapped[str] = mapped_column(String(32), default="")


class LLMCallRow(Base):
    __tablename__ = "llm_calls"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("simulation_runs.id"), index=True)
    sim_minute: Mapped[int] = mapped_column(Integer)
    agent_id: Mapped[str] = mapped_column(String(32))
    task_type: Mapped[str] = mapped_column(String(32))
    provider: Mapped[str] = mapped_column(String(24))
    model: Mapped[str] = mapped_column(String(48))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    estimated_cost: Mapped[float] = mapped_column(Float, default=0.0)
    cache_hit: Mapped[bool] = mapped_column(Boolean, default=False)


class WorldSnapshot(Base):
    """One row per run holding the whole serialized world (clock, agents,
    rumors, economy, dialogue budget) as a single JSON payload. Upserted on
    ``run_id`` so only the latest snapshot survives -- the resume foundation.
    Memories still live in ``memories`` for retrieval/history; the snapshot
    carries its own full copy so rehydration is a single self-contained read."""

    __tablename__ = "world_snapshots"

    run_id: Mapped[str] = mapped_column(ForeignKey("simulation_runs.id"), primary_key=True)
    minute: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class TranslationCacheRow(Base):
    """Display-layer translation cache, persisted so a restart doesn't re-translate the
    whole standing corpus (the boot-time queue storm + repeat spend). Keyed by a hash
    of (lang, source_text). A ``gave_up`` row records a text that exhausted its retries
    so the startup backfill won't re-queue it (a user opening the panel still retries it
    on demand). No FK -- the cache is content-addressed and outlives any single run."""

    __tablename__ = "translation_cache"

    text_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_text: Mapped[str] = mapped_column(Text)
    translated_text: Mapped[str] = mapped_column(Text, default="")
    lang: Mapped[str] = mapped_column(String(8), default="", index=True)  # "zh-tw"/"en"/"zh-hant" all fit
    model: Mapped[str] = mapped_column(String(64), default="")
    gave_up: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ChapterRow(Base):
    """Life-chapter ledger (see agents/chapters.py): one row per chapter, upserted
    on ``chapter_id`` -- written when a chapter starts and again when it closes
    (outcome + biography line filled in). The world snapshot stays the resume
    source of truth; this table is the queryable history (the future town paper)."""

    __tablename__ = "chapters"

    chapter_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(32), index=True, default="")
    agent_id: Mapped[str] = mapped_column(String(32), index=True)
    chapter_type: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(200), default="")
    narrative: Mapped[str] = mapped_column(Text, default="")
    goal: Mapped[str] = mapped_column(Text, default="")
    related_goal_id: Mapped[str] = mapped_column(String(16), default="")
    related_landmark_id: Mapped[str] = mapped_column(String(32), default="")
    started_on: Mapped[int] = mapped_column(Integer, default=0)      # sim day
    ended_on: Mapped[int] = mapped_column(Integer, default=0)        # sim day (0 = still open)
    outcome: Mapped[str] = mapped_column(String(16), default="")     # completed | failed | abandoned
    biography_line: Mapped[str] = mapped_column(Text, default="")
    emotional_residue: Mapped[str] = mapped_column(String(16), default="")
    trigger: Mapped[str] = mapped_column(String(24), default="")
    memory_refs: Mapped[list] = mapped_column(JSONB, default=list)   # [{"id","text"}]
    # A retracted closure (re-closed with a different outcome) is never deleted: the
    # row stays as the audit trail, flagged so readers skip it. Added to an existing
    # DB by the ALTER in Persistence.start.
    superseded: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class WishRow(Base):
    """Wish ledger (see agents/wishes.py): one row per wish, upserted when it is
    seeded and again when it ends. The private wording lives here because this table
    is the operator's own view, never a source for another resident's prompt; the
    world snapshot remains the resume source of truth.

    A database that ran the earlier, since-reverted wish code carries nine extra
    columns from that version (owner_id, created_day, ...). They are LEGACY COLUMNS
    FROM A REVERTED IMPLEMENTATION AND ARE INTENTIONALLY KEPT -- see the migration in
    db/persistence.py for the reasoning. Do not "tidy" them away."""

    __tablename__ = "wishes"

    wish_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(32), index=True, default="")
    owner: Mapped[str] = mapped_column(String(32), index=True)
    scale: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(16), default="active")
    title: Mapped[str] = mapped_column(String(200), default="")
    statement: Mapped[str] = mapped_column(Text, default="")
    motivation: Mapped[str] = mapped_column(Text, default="")
    chapter_id: Mapped[str] = mapped_column(String(32), default="")
    born: Mapped[str] = mapped_column(String(16), default="seeded")  # seeded (God Mode) | grown (2b)
    created_on: Mapped[int] = mapped_column(Integer, default=0)      # sim day
    ended_on: Mapped[int] = mapped_column(Integer, default=0)        # sim day (0 = still active)
    expires_on: Mapped[int] = mapped_column(Integer, default=0)      # sim day (0 = no deadline)
    outcome_reason: Mapped[str] = mapped_column(Text, default="")
    frustration_count: Mapped[int] = mapped_column(Integer, default=0)
    requirements: Mapped[list] = mapped_column(JSONB, default=list)
    provenance: Mapped[list] = mapped_column(JSONB, default=list)
    # Operator's annotation (an incident and how it was handled). Written by repair
    # scripts only; the engine's upserts never carry it, so it survives them.
    ledger_note: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class WishAttemptRow(Base):
    """Generation ledger (see decision.grow_wish): one row per attempt inside a
    generation run, whatever it turned out to be. Append-only -- a declined or
    gate-rejected attempt is exactly the row worth keeping, and per-process counters
    die with the process (a restart used to erase the whole distribution).

    Operator-only, like ``wishes``: it never becomes an event, never enters a
    resident's context, and carries no embedding, so retrieval cannot reach it. A
    rejected proposal's own title/statement are NOT stored -- ``reason`` is the
    redacted gate message (see wishes.ledger_reason), which is the part worth tuning
    on. Nothing is backfilled: the table records from the day it was deployed."""

    __tablename__ = "wish_attempts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(32), index=True, default="")
    agent_id: Mapped[str] = mapped_column(String(32), index=True, default="")
    sim_day: Mapped[int] = mapped_column(Integer, default=0, index=True)
    trigger: Mapped[str] = mapped_column(String(24), default="")   # interlude_end | ordinary_cadence
    attempt_no: Mapped[int] = mapped_column(Integer, default=1)    # 1-based within the run
    # born | declined | gate_rejected | gen_failed
    outcome: Mapped[str] = mapped_column(String(16), default="", index=True)
    gate: Mapped[str] = mapped_column(String(24), default="")      # gate_rejected only
    reason: Mapped[str] = mapped_column(Text, default="")          # redacted; never quotes a title
    wish_id: Mapped[str] = mapped_column(String(32), default="")   # born only
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)    # this attempt's own spend
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class DailyDigest(Base):
    """One sentence per closed sim day, from that day's major/notable beats
    (simulation/narrative.py). ``refs`` lists the beats it was written from."""

    __tablename__ = "daily_digests"

    run_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    day: Mapped[int] = mapped_column(Integer, primary_key=True)
    text: Mapped[str] = mapped_column(Text, default="")
    refs: Mapped[list] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class RelationshipDelta(Base):
    """A directed pair whose friendship / trust / conflict moved during a sim day:
    where each axis stands at the day's close, and by how much it moved."""

    __tablename__ = "relationship_deltas"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(32), default="")
    day: Mapped[int] = mapped_column(Integer, default=0)
    a: Mapped[str] = mapped_column(String(32), default="")
    b: Mapped[str] = mapped_column(String(32), default="")
    friendship: Mapped[float] = mapped_column(Float, default=0.0)
    trust: Mapped[float] = mapped_column(Float, default=0.0)
    conflict: Mapped[float] = mapped_column(Float, default=0.0)
    d_friendship: Mapped[float] = mapped_column(Float, default=0.0)
    d_trust: Mapped[float] = mapped_column(Float, default=0.0)
    d_conflict: Mapped[float] = mapped_column(Float, default=0.0)

    __table_args__ = (Index("ix_reldelta_run_day", "run_id", "day"),
                      Index("ix_reldelta_run_pair", "run_id", "a", "b"))


class PublicObject(Base):
    """A thing a resident left in a public place (agents/actions.py). Rows are
    append-only: an object never changes once made."""

    __tablename__ = "public_objects"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(32), default="")
    location: Mapped[str] = mapped_column(String(32), default="")
    creator: Mapped[str] = mapped_column(String(32), default="")
    description: Mapped[str] = mapped_column(Text, default="")      # readable phrase, built from the three below
    kind: Mapped[str] = mapped_column(String(16), default="")         # note|notice|craft|repair|gift|other
    item: Mapped[str] = mapped_column(Text, default="")               # what the thing is
    content: Mapped[str] = mapped_column(Text, default="")            # the words on it (note / notice only)
    recipient: Mapped[str] = mapped_column(String(32), default="")   # a one-way delivery's addressee
    born_minute: Mapped[int] = mapped_column(Integer, default=0)
    born_day: Mapped[int] = mapped_column(Integer, default=0)
    # Each time someone tended it (straightened, watered, mended): [{"by","minute","what"}].
    tended: Mapped[list | None] = mapped_column(JSONB, nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    __table_args__ = (Index("ix_pubobj_run_loc", "run_id", "location"),)


class WorkRow(Base):
    """A work (agents/works.py): a thing a resident makes -- one row, rewritten as
    it moves from in progress to finished (or derelict, failed, sold, gifted).
    ``data`` is the work's whole dict (progress, cost, effects, usage records)."""

    __tablename__ = "works"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(32), default="")
    name: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str] = mapped_column(String(16), default="")
    status: Mapped[str] = mapped_column(String(16), default="")
    authors: Mapped[list | None] = mapped_column(JSONB, nullable=True, default=None)
    location: Mapped[str] = mapped_column(String(32), default="")
    holder: Mapped[str] = mapped_column(String(32), default="")
    content: Mapped[str] = mapped_column(Text, default="")
    started_day: Mapped[int] = mapped_column(Integer, default=0)
    completed_day: Mapped[int] = mapped_column(Integer, default=0)
    data: Mapped[dict | None] = mapped_column(JSONB, nullable=True, default=None)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    __table_args__ = (Index("ix_works_run_status", "run_id", "status"),)


class FactRow(Base):
    """The fact ledger (agents/facts.py): one row per settled fact -- a wish that
    ended, a chapter closed, a work finished, a relationship changing stage, a life
    change, someone arriving or leaving. ``text`` is the rule-built sentence (a
    predicate with no subject); ``source`` names the wish / chapter / work / event it
    came from. The world snapshot stays the resume source of truth; this table is
    the queryable history."""

    __tablename__ = "facts"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(32), default="")
    day: Mapped[int] = mapped_column(Integer, default=0)
    minute: Mapped[int] = mapped_column(Integer, default=0)
    kind: Mapped[str] = mapped_column(String(24), default="")
    subject: Mapped[str] = mapped_column(String(32), default="")
    other: Mapped[str] = mapped_column(String(32), default="")
    text: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(80), default="")
    meta: Mapped[dict | None] = mapped_column(JSONB, nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    __table_args__ = (Index("ix_facts_run_subject", "run_id", "subject"),
                      Index("ix_facts_run_day", "run_id", "day"))


class SnapshotArchive(Base):
    """Append-only safety net: a full world payload saved *before* any destructive
    admin operation (unlike world_snapshots, which is upsert/single-row). Every row
    is the exact pre-operation state, so a mistaken prune can always be recovered
    (see docs/admin.md). No FK -- the archive outlives everything."""

    __tablename__ = "snapshot_archive"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(32), index=True, default="")
    minute: Mapped[int] = mapped_column(Integer, default=0)
    reason: Mapped[str] = mapped_column(String(200), default="")
    payload: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
