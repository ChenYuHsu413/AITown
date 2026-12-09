"""Agent = Profile + State + Memory + Routine + Relationships.

The LLM is *not* the agent; it is one pluggable component inside the
decision system (see decision.py).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .chapters import Chapter, ChapterRecord
from .core import AgentState, EpisodicMemory, Profile, SemanticMemory
from .routine import Routine
from .. import pacing
from .wishes import Wish


@dataclass
class Relationship:
    friendship: float = 30.0   # 0..100
    trust: float = 30.0
    conflict: float = 0.0
    # Romance track -- fully independent of friendship/trust. Directional (a one-sided
    # crush is real); the stage is pair-level (kept equal both ways). See romance.py.
    romance: float = 0.0       # 0..100
    romance_stage: str = "none"          # none | crushing | dating | partners | ended
    romance_stage_minute: int = -1       # when the current stage began
    # Bad blood (see agents/bonds.py): while set, the two do not seek each other out.
    estranged: bool = False
    estranged_day: int = -1

    def clamp(self) -> None:
        self.friendship = max(0.0, min(100.0, self.friendship))
        self.trust = max(0.0, min(100.0, self.trust))
        self.conflict = max(0.0, min(100.0, self.conflict))
        self.romance = max(0.0, min(100.0, self.romance))


@dataclass
class Agent:
    profile: Profile
    state: AgentState
    routine: Routine
    memory: EpisodicMemory = field(default_factory=EpisodicMemory)
    semantic: SemanticMemory = field(default_factory=SemanticMemory)
    relationships: dict[str, Relationship] = field(default_factory=dict)
    # Life chapters (see chapters.py). ``None`` = not yet initialized, read as an
    # ordinary chapter everywhere; ``chapter_history`` is append-only.
    chapter: Chapter | None = None
    chapter_history: list[ChapterRecord] = field(default_factory=list)
    # Private structured intentions (see wishes.py). Hand-seeded in phase 2a;
    # at most 1 active major + 2 active minor.
    wishes: list[Wish] = field(default_factory=list)
    # Last sim day a wish-generation reflection was attempted for this resident
    # (phase 2b), so the ordinary-days path keeps its cadence across restarts.
    wish_last_attempt_day: int = 0

    @property
    def id(self) -> str:
        return self.profile.id

    @property
    def name(self) -> str:
        return self.profile.name

    @property
    def home(self) -> str:
        """Where this agent lives -- the location of their 'sleep' routine entry."""
        for e in self.routine.entries:
            if e.action == "sleep":
                return e.location
        return self.state.location

    def rel(self, other_id: str) -> Relationship:
        return self.relationships.setdefault(other_id, Relationship())

    def apply_conversation_signals(
        self, other_id: str, sentiment: float, trust_signal: float, conflict_signal: float
    ) -> None:
        """Relationship math stays in Python -- the LLM only emits signals,
        it never sets 'friendship = 82' directly (it would drift).

        Semantic-memory inertia: a held negative impression of the other person
        (confidence >= 0.3, sentiment < 0) dampens relationship *gains* to 0.7x
        and amplifies relationship *hits* to 1.3x -- so a bad impression takes
        more good interactions to repair, and sours faster."""
        r = self.rel(other_id)
        df = (sentiment - 0.4) * 5
        dt = trust_signal * 4
        dc = conflict_signal * 6 - 0.5

        b = self.semantic.about(other_id)
        if b is not None and b.confidence >= 0.3 and b.sentiment < 0:
            df = df * 0.7 if df > 0 else df * 1.3
            dt = dt * 0.7 if dt > 0 else dt * 1.3
            if dc > 0:               # more conflict lands harder when the impression is already bad
                dc *= 1.3

        # The closer two already are, the less one more warm talk adds: without this
        # every pair that talks at all ends at 100 and the number says nothing.
        taper = pacing.FRIEND_GAIN_TAPER_FROM
        if df > 0 and r.friendship > taper:
            df *= max(0.0, (100.0 - r.friendship) / (100.0 - taper))
        r.friendship += df
        r.trust += dt
        r.conflict += dc
        r.clamp()
