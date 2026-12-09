"""Simulation Engine -- the heart of the system. No LLM dependency here.

Key design: EVENT-DRIVEN scheduling. We never loop "every 10s, every agent
thinks". Instead each agent has a `next_decision_at`; the engine pops the
earliest one from a priority queue and jumps the clock straight there.
Sleeping agents cost zero compute for eight sim-hours.

Interrupts: when an agent arrives somewhere, co-located agents get an
immediate decision opportunity -- that's how spontaneous conversations
happen without polling.
"""

from __future__ import annotations

import asyncio
import hashlib
import heapq
import os
import random
from dataclasses import dataclass, field
from typing import Callable

from ..agents import actions as actions_mod
from ..agents import bonds as bonds_mod
from ..agents import chapters as chapters_mod
from ..agents import transitions as transitions_mod
from .. import pacing
from ..agents import dayplan as dayplan_mod
from ..agents import facts as facts_mod
from ..agents import works as works_mod
from ..agents import population as population_mod
from ..agents import mood as mood_mod
from ..agents import texts
from ..agents import wishes as wishes_mod
from ..agents.agent import Agent
from ..agents.core import MemoryItem
from ..agents.decision import ConvPlan, DecisionEngine
from ..llm.prompts import builders
from ..llm.router import ProvidersExhausted
from ..world.world import World
from . import narrative as narrative_mod

DAY_MIN = 24 * 60

# ---- non-blocking dialogue / reflection ------------------------------------
# A conversation's slow LLM generation runs in a background task so the town
# keeps moving; only the two participants freeze. These bound that.
# In-flight conversations. Turn-by-turn dialogue holds a slot for several sequential
# calls, so the cap is higher than the one-shot era's 3 or a 20x day would queue.
try:
    DIALOGUE_MAX_CONCURRENT = int(os.environ.get("AI_TOWN_DIALOGUE_CONCURRENCY", "6"))
except ValueError:
    DIALOGUE_MAX_CONCURRENT = 6
REFLECT_MAX_CONCURRENT = 4    # in-flight reflections (smart-tier); a soft burst limit
# Outer BACKSTOP on the whole dialogue generation. The router now bounds each
# provider individually (DIALOGUE_PROVIDER_TIMEOUT_S) and falls through to the fast
# fallback, so this only fires if the entire chain is pathologically slow -- keep it
# generous so it never pre-empts a fallback that would have answered (the too-tight
# 20s value here used to guillotine DeepSeek's normal tail straight to the mock floor).
try:
    DIALOGUE_TIMEOUT_S = float(os.environ.get("AI_TOWN_DIALOGUE_TIMEOUT", "90") or "90")
except ValueError:
    DIALOGUE_TIMEOUT_S = 90.0
# Patient retry (the "rather slow than canned" policy). When the whole live chain
# (deepseek -> gemini -> gemma) fails the zh gate, we do NOT drop to the canned mock:
# the two speakers stay "brewing" (busy) for a short pause, then the whole chain is
# re-run. With 2 extra rounds that is 3 whole-chain attempts (9 provider tries) before
# the mock floor is the last resort. The non-blocking engine means only these two
# freeze; the town keeps moving.
#
# Brew = 30s (not 20s): the only floors seen in acceptance were 429-saturation bursts
# where the whole chain was cooling at once. A provider's 429 cooldown is >= 30s
# (Retry-After, clamped to [10, 90]); a brew shorter than that re-runs into the same
# cooldown and can't recover. 30s lets a typical cooldown lapse so the retry actually
# rescues the turn -- which is the whole point. Env-overridable.
try:
    DIALOGUE_RETRY_ROUNDS = int(os.environ.get("AI_TOWN_DIALOGUE_RETRY_ROUNDS", "2"))
except ValueError:
    DIALOGUE_RETRY_ROUNDS = 2
try:
    DIALOGUE_RETRY_WAIT_S = float(os.environ.get("AI_TOWN_DIALOGUE_RETRY_WAIT", "30") or "30")
except ValueError:
    DIALOGUE_RETRY_WAIT_S = 30.0
REFLECT_TIMEOUT_S = 45.0       # wall-clock: a reflection past this is abandoned (retried, see below)
# Reflection patient retry (task 3, mirrors dialogue): belief/secret
# quality must never be a canned mock line, so a whole-chain failure brews a pause and
# re-runs the chain. If every round is still exhausted, the reflection is simply SKIPPED
# this round (no mock floor) -- unlike a dialogue, a missed reflection just happens again
# once weight re-accumulates, so "no reflection" beats "a canned one".
try:
    REFLECT_RETRY_ROUNDS = int(os.environ.get("AI_TOWN_REFLECT_RETRY_ROUNDS", "2"))
except ValueError:
    REFLECT_RETRY_ROUNDS = 2
try:
    REFLECT_RETRY_WAIT_S = float(os.environ.get("AI_TOWN_REFLECT_RETRY_WAIT", "20") or "20")
except ValueError:
    REFLECT_RETRY_WAIT_S = 20.0
# Sim-minutes the two parties are held while the exchange generates. Also the
# self-heal window on resume: a snapshot taken mid-conversation restores the pair
# as busy_until = init + this, so they free themselves within it after a restart
# (the in-flight task is gone; see the design's snapshot/resume note).
DIALOGUE_LOCK_MIN = 30
# In-process backstop only: _finish_dialogue always unlocks (it runs in a finally),
# so this fires solely if that machinery itself wedges. Must exceed the max sim-time
# a legitimate generation can span at the TOP speed, or it would guillotine a still-
# generating conversation: the outer backstop is 90s wall, and at 20x that is 1800
# sim-min, so keep this comfortably above that. (The finally is the real guarantee;
# this is pure paranoia for the case where it somehow doesn't run.)
# Turn by turn, the backstop is per conversation and scales with its lines (see
# _dialogue_task): up to 4 x 90s wall = 7200 sim-min at 20x, so the watchdog sits above it.
WATCHDOG_STUCK_MIN = 9000

# Day 1 = Monday. day_of_week 0=Mon .. 6=Sun.
_DOW_EN = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
_DOW_ZH = ["週一", "週二", "週三", "週四", "週五", "週六", "週日"]


def fmt_time(minute: int) -> str:
    day = minute // DAY_MIN + 1
    dow = (day - 1) % 7
    m = minute % DAY_MIN
    names = _DOW_ZH if builders.lang_is_zh() else _DOW_EN
    return f"Day {day} · {names[dow]} {m // 60:02d}:{m % 60:02d}"


@dataclass
class Event:
    """Structured simulation event.

    Machine-readable fields (verb/actor/target/location) are the source of
    truth -- the DB and every UI language render from these. ``text`` is a
    prerendered English fallback kept for backward compatibility with older
    frontends; treat it as deprecated.
    """

    minute: int
    kind: str                 # action | dialogue | reflection | system
    verb: str                 # sleep|eat|work|rest|idle|arrive|talk_start|say|insight
    actor: str = ""           # agent_id
    actor_name: str = ""      # denormalized for convenience
    target: str = ""          # agent_id (e.g. talk partner)
    target_name: str = ""
    location: str = ""        # location_id
    location_name: str = ""
    text: str = ""            # generated free text ONLY (dialogue line / insight)
    text_en: str = ""         # deprecated: prerendered English sentence
    detail: str = ""          # optional richer context for the chronicle (secret text, rumor wording, ...)
    tier: str = "ambient"     # major | notable | ambient (see simulation/narrative.py)
    obj: dict | None = None   # made_object: the thing left, {kind, item, content} (agents/actions.py)

    def render(self) -> str:
        return f"[{fmt_time(self.minute)}] {self.text_en}"


_EN_TEMPLATES = {
    "sleep": "{actor} went to sleep at {loc}",
    "eat": "{actor} is eating at {loc}",
    "work": "{actor} is working at {loc}",
    "make": "{actor} is making something at {loc}",
    "town_arrived": "{actor} moved to town",
    "town_left": "{actor} moved away from town",
    "town_returned": "{actor} came back to town",
    "fell_ill": "{actor} fell ill",
    "recovered": "{actor} is well again",
    "died": "{actor} died",
    "shop_closed": "{loc} closed its doors",
    "laid_off": "{actor} was let go from {loc}",
    "shop_taken": "{actor} took over {loc}",
    "shop_opened": "{actor} opened a shop at {loc}",
    "child_born": "{actor} and {target} had a baby: {text}",
    "child_adopted": "{actor} and {target} adopted a child",
    "work_started": "{actor} started making \"{text}\" at {loc}",
    "work_done": "{actor} finished \"{text}\" at {loc}",
    "work_failed": "{actor}'s \"{text}\" came to nothing",
    "work_sold": "{actor} sold \"{text}\" to {target}",
    "work_gifted": "{actor} gave \"{text}\" to {target}",
    "menu_added": "\"{text}\" is on the menu at {loc}",
    "skill_up": "{actor} got better at {text}",
    "collab_joined": "{actor} joined {target} in making \"{text}\"",
    "talk_settled": "{actor} and {target} talked something out",
    "talk_broke_down": "{actor} tried to talk something out with {target}, and it broke down",
    "collab_declined": "{actor} did not take up {target}'s invitation to make \"{text}\"",
    "rest": "{actor} is resting at {loc}",
    "idle": "{actor} is idling at {loc}",
    "move": "{actor} is heading out",
    "arrive": "{actor} → {loc}",
    "talk_start": "{actor} started talking with {target} at {loc}",
    "share_rumor": "{actor} shared a rumor with {target}: {text}",
    "seek_out": "{actor} went looking for {target}",
    "landmark_done": "{actor} finished {text} at {loc}",
    "confronted": "{actor} confronted {target} about the rumor — they {text}",
    "confide": "{actor} confided something personal to {target}",
    "belief": "{actor} formed an impression of {target}: {text}",
    "day_summary": "{actor}'s day closed — {text}",
    "broke": "{actor} couldn't afford a meal at {loc}",
    "rain_start": "It started raining",
    "rain_end": "The rain stopped",
    "festival_start": "A festival began at {loc}",
    "festival_end": "The festival at {loc} ended",
    "say": "💬 {actor}: {text}",
    "insight": "💭 {actor}: {text}",
    "leak": "{actor} let slip a secret about {target}",
    "secret_born": "{actor} started quietly keeping something to themselves",
    "week_close": "The week's books were settled",
    "transition": "{actor}'s life took a turn: {text}",
    "milestone": "{actor} and {target} — {text}",
    "romance_dating": "{actor} and {target} are together now",
    "romance_rejected": "{actor} confessed to {target}, but it wasn't mutual",
    "romance_partners": "{actor} and {target} made it official",
    "proposal_waits": "{actor} asked {target} to make it permanent; not yet",
    "moved_in": "{actor} moved in with {target} at {loc}",
    "moved_apart": "{actor} moved back to {loc}",
    "broke_up": "{actor} ended things with {target}",
    "jealous": "{actor} took the news about {target} hard",
    "estranged": "{actor} and {target} are no longer on speaking terms",
    "reconciled": "{actor} and {target} talked it out",
    "reconcile_failed": "{actor} tried to talk things out with {target}; it did not work",
    "breakdown": "Something broke down at {loc}",
    "repaired": "{actor} repaired the equipment at {loc}",
    "meetup_arranged": "{actor} and {target} arranged to meet at {loc}",
    "meetup_declined": "{actor} asked {target} to meet, but they passed",
    "met_up": "{actor} and {target} met up as planned at {loc}",
    "promise_made": "{actor} and {target} promised to meet at {loc}",
    "promise_missed": "{actor} and {target} had promised to meet at {loc}, but it never happened",
    "stormed_off": "{actor} walked away from {target} mid-conversation",
    "skipped_work": "{actor} didn't go to work today",
    "free_action": "{actor} at {loc}: {text}",
    "made_object": "{actor} left {text} at {loc}",
    "action_failed": "{actor} meant to {text}, but couldn't",
    "chapter_closed": "{actor} closed a chapter of their life — {text}",
    "chapter_started": "{actor} began a new chapter: {text}",
    # Wish beats are deliberately content-free: the intention itself is private.
    "wish_seeded": "{actor} quietly set their mind on something",
    "wish_born": "{actor} found something they want",
    "wish_closed": "{actor} settled something they had been carrying — {text}",
}

# The town's living history: the notable beats worth remembering (see Sim.chronicle
# / the frontend Chronicle). Confide/confront/landmark/belief/broke/world-events are
# ordinary bus events; leak/secret_born/week_close are published just for this.
# What happens to a work (agents/works.py); published and recorded by _work_beats.
WORK_VERBS = frozenset({"work_started", "work_done", "work_failed", "work_sold", "work_gifted",
                        "menu_added", "skill_up", "collab_joined", "collab_declined"})

CHRONICLE_VERBS = {
    "town_arrived", "town_left", "town_returned", "fell_ill", "recovered", "died",
    "shop_closed", "shop_taken", "shop_opened", "child_born", "child_adopted", "laid_off",
    "work_started", "work_done", "work_failed", "work_sold", "work_gifted", "menu_added", "skill_up",
    "collab_joined", "collab_declined",
    "confide", "confronted", "landmark_done", "belief", "broke",
    "rain_start", "rain_end", "festival_start", "festival_end",
    "leak", "secret_born", "week_close", "transition", "milestone",
    "romance_dating", "romance_rejected", "romance_partners", "proposal_waits", "breakdown", "repaired",
    "moved_in", "moved_apart", "broke_up", "jealous", "estranged", "reconciled", "reconcile_failed",
    "met_up", "chapter_closed", "chapter_started", "stormed_off", "promise_missed", "skipped_work", "made_object",
    "talk_settled", "talk_broke_down",
}
CHRONICLE_ICONS = {
    "confide": "🤫", "confronted": "⚖️", "landmark_done": "🎨", "belief": "💭",
    "broke": "💸", "rain_start": "🌧️", "rain_end": "🌤️", "festival_start": "🎉",
    "festival_end": "🎏", "leak": "🕳️", "secret_born": "🔒", "week_close": "📅",
    "transition": "🔀", "milestone": "🤝",
    "romance_dating": "💕", "romance_rejected": "💔", "romance_partners": "💍", "proposal_waits": "💍", "moved_in": "🏠", "moved_apart": "📦", "broke_up": "💔",
    "jealous": "🌧️", "estranged": "🧊", "reconciled": "🤝", "reconcile_failed": "🤝",
    "talk_settled": "🤝", "talk_broke_down": "💢",
    "breakdown": "🛠️", "repaired": "🔧", "met_up": "🫂", "stormed_off": "💢", "promise_missed": "⌛", "skipped_work": "🛋️", "made_object": "🪧",
    "chapter_closed": "📖", "chapter_started": "📗",
    "town_arrived": "🧳", "town_left": "🚪", "town_returned": "🏡", "fell_ill": "🤒", "recovered": "🌱",
    "died": "🕯️", "shop_closed": "🔒", "shop_taken": "🗝️", "shop_opened": "🏪", "child_born": "👶",
    "child_adopted": "🧒", "laid_off": "📭",
    "work_started": "🧰", "work_done": "✨", "work_failed": "🥀", "work_sold": "🪙", "work_gifted": "🎁",
    "menu_added": "🍽️", "skill_up": "📈", "collab_joined": "🤲", "collab_declined": "🤲",
}

# Chapter closure: wall-clock bound on the one smart-tier call; past it (or on a
# whole-chain failure) the rule-layer template line is used -- closure never blocks.
CLOSURE_TIMEOUT_S = 60.0

# Public stand-in for a wish-linked chapter's private title (see agents/wishes.py).
PRIVATE_CHAPTER_TITLE = "a private chapter"


def render_en(verb: str, actor: str, target: str, loc: str, text: str) -> str:
    tpl = _EN_TEMPLATES.get(verb, "{actor} {verb} at {loc}")
    return tpl.format(actor=actor, target=target, loc=loc, text=text, verb=verb)


class EventBus:
    def __init__(self) -> None:
        self.events: list[Event] = []
        self.subscribers: list[Callable[[Event], None]] = []

    def publish(self, event: Event) -> None:
        self.events.append(event)
        for fn in self.subscribers:
            fn(event)


@dataclass(order=True)
class _ScheduledDecision:
    minute: int
    seq: int
    agent_id: str = field(compare=False)


class Scheduler:
    """Priority queue of (next_decision_at, agent)."""

    def __init__(self) -> None:
        self._heap: list[_ScheduledDecision] = []
        self._seq = 0
        self._pending: dict[str, int] = {}  # agent -> earliest scheduled minute

    def schedule(self, agent_id: str, minute: int) -> None:
        # Skip if an equal-or-earlier decision is already queued.
        if self._pending.get(agent_id, 10**12) <= minute:
            return
        self._seq += 1
        heapq.heappush(self._heap, _ScheduledDecision(minute, self._seq, agent_id))
        self._pending[agent_id] = minute

    def pop_next(self) -> _ScheduledDecision | None:
        while self._heap:
            item = heapq.heappop(self._heap)
            # Drop stale entries (agent was rescheduled earlier).
            if self._pending.get(item.agent_id) == item.minute:
                self._pending.pop(item.agent_id, None)
                return item
        return None

    def peek_minute(self) -> int | None:
        return self._heap[0].minute if self._heap else None


class SimulationEngine:
    def __init__(self, world: World, decision_engine: DecisionEngine):
        self.world = world
        self.decisions = decision_engine
        # Publish the cast to the prompt builders so every free-text prompt can
        # forbid inventing names (Lengyue must never become a hallucinated name).
        from ..llm.prompts import builders
        builders.set_roster([(a.id.capitalize(), a.name, a.profile.gender)
                             for a in list(world.agents.values()) + list(world.gone.values())])
        # Places too, so zh dialogue speaks "潮汐咖啡館" rather than "Tide Cafe".
        builders.set_places([(l.name, l.name_zh) for l in world.locations.values() if l.name_zh])
        self.scheduler = Scheduler()
        self.bus = EventBus()
        # The town's rolling chronicle of notable beats (last 200), fed straight off
        # the bus. Persisted in the snapshot; served at /api/chronicle.
        self.chronicle: list[dict] = []
        self.bus.subscribers.append(self._chronicle_add)
        # The narrative data layer: event tiers, daily digests, relationship deltas.
        self.narrative = narrative_mod.Narrative(self)
        self.now = 0
        self._last_decision_at: dict[str, int] = {}
        self._last_day = 0
        # Fired (zero-arg) after each daily settlement so the host can persist a
        # snapshot; stays None -- and thus a no-op -- for headless/no-DB runs.
        self.on_snapshot: Callable[[], None] | None = None
        # Event-driven snapshots: a rare beat (a wish born, a chapter turned) rides the
        # SAME hook the moment it lands, so a restart can never roll it back onto a
        # stale cadence point. Debounced to one write per sim minute.
        self._event_snap_minute: int = -1
        self.snapshot_stats: dict[str, int] = {
            "periodic": 0, "event": 0, "debounced": 0, "event_snapshot_failures": 0,
        }
        # ---- background dialogue / reflection state ----------------------
        # A conversation's slow generation runs in a background task; the two
        # participants are locked in ``_in_dialogue`` (agent_id -> initiation minute,
        # the authoritative lock + settlement token) until it settles.
        self._in_dialogue: dict[str, int] = {}
        self._reflecting: set[str] = set()          # agents with a reflection in flight
        self._tasks: set[asyncio.Task] = set()      # live background tasks (kept referenced)
        self._dialogue_sem = asyncio.Semaphore(DIALOGUE_MAX_CONCURRENT)
        self._plan_sem = asyncio.Semaphore(4)       # morning plans: ten small calls at the turn of the day
        self._planning: set[str] = set()
        self.plan_stats = {"plans": 0, "changed": 0, "skipped_work": 0, "dropped_slots": 0}
        self.action_stats = {"free_action": 0, "made_object": 0, "action_failed": 0, "objects": 0}
        self.life_table: list[dict] = []     # the last settlement's life-event dice (agents/life.py)
        self.on_public_object: Callable[[dict], None] | None = None   # public_objects ledger
        self.on_fact: Callable[[dict], None] | None = None            # the fact ledger (agents/facts.py)
        self.on_work: Callable[[dict], None] | None = None            # works (agents/works.py), upserted
        self._finishing: set[str] = set()                             # works whose content is being written
        self._arriving: set[str] = set()                              # persona generations in flight
        self._reflect_sem = asyncio.Semaphore(REFLECT_MAX_CONCURRENT)
        # Dialogue patient-retry observability (surfaced at /api/usage as proof the
        # retry is doing its job). ``retried`` = conversations that failed the first
        # whole-chain pass and had to brew+retry; ``recovered`` = those a retry then
        # rescued to a real model; ``exhausted`` = those that spent every round and
        # still fell to the mock floor. rounds_extra = total extra chain re-runs.
        self.dialogue_retry_stats: dict[str, int] = {
            "retried": 0, "recovered": 0, "exhausted": 0, "rounds_extra": 0,
        }
        # ---- life chapters (see agents/chapters.py) ------------------------
        self._closing: set[str] = set()             # agents with a closure in flight
        self.chapter_stats: dict[str, int] = {"closed": 0, "llm": 0, "template": 0}
        # Fired with a chapter-ledger row (dict) when a chapter starts or closes, so
        # the host can persist it; None for headless runs.
        self.on_chapter_record: Callable[[dict], None] | None = None
        # The decision layer raises the flag (a resolved secret ending a pursuit);
        # the engine owns the pipeline.
        self.decisions.on_chapter_signal = self.request_chapter_close
        # ---- wishes (see agents/wishes.py) ---------------------------------
        # Progress is driven purely by published events; terminals are drained at
        # a safe point (never re-entrantly inside a publish).
        self._wish_terminals: list[tuple[str, str]] = []   # (agent_id, wish_id)
        self._growing: set[str] = set()                    # agents with a generation in flight
        self.wish_stats: dict[str, int] = {
            "seeded": 0, "grown": 0, "completed": 0, "failed": 0, "abandoned": 0,
            "gen_ok": 0, "gen_declined": 0, "gen_gates": 0, "gen_failed": 0,
            "attempt_ledger_failures": 0,
        }
        # Fired with a wish-ledger row when a wish is seeded or ends; None headless.
        self.on_wish_record: Callable[[dict], None] | None = None
        # Fired with a generation-ledger row for EVERY attempt, however it turned out
        # (see decision.grow_wish). A decline that only ever lived in a counter died
        # with the process; this is the durable record. None headless.
        self.on_wish_attempt: Callable[[dict], None] | None = None
        self.bus.subscribers.append(self._progress_wishes)
        # Stable across restarts: the drive's dice are seeded from the run id
        # (set by the host when persistence attaches), the sim day, agent and wish.
        self.run_seed: str = ""
        self.decisions.wish_run_seed = ""

    def bootstrap(self, start_minute: int) -> None:
        # Fresh scheduler each call so re-bootstrapping onto a restored world
        # (resume) starts from a clean queue instead of stale START_MINUTE entries.
        self.now = start_minute
        self._last_day = start_minute // DAY_MIN
        self.scheduler = Scheduler()
        self._last_decision_at.clear()
        for agent in self.world.agents.values():
            self.scheduler.schedule(agent.id, start_minute)
            self._last_decision_at[agent.id] = start_minute - 1

    async def run_until(self, end_minute: int) -> None:
        while True:
            nxt = self.scheduler.peek_minute()
            if nxt is None or nxt >= end_minute:
                break
            await self.tick()
            # Yield to the event loop while a dialogue/reflection is in flight so its
            # background task actually gets to run (and settle) between ticks. Without
            # this, an instant provider (mock) never suspends, so the loop would race
            # ahead with the two talkers locked and nothing settling. Only when tasks
            # are pending -- a pure-rules stretch keeps running at full tilt.
            if self._tasks:
                await asyncio.sleep(0)

    def _publish(
        self,
        kind: str,
        verb: str,
        actor: Agent | None = None,
        target: Agent | None = None,
        location_id: str = "",
        text: str = "",
        target_name: str | None = None,
        detail: str = "",
        minute: int | None = None,
        obj: dict | None = None,
    ) -> None:
        # ``minute`` lets a background settlement stamp its events at the
        # conversation's initiation time (the exchange narratively happened then,
        # even though generation finished a few seconds -- and some sim-minutes --
        # later). Defaults to the live clock.
        loc = self.world.locations.get(location_id)
        ev = Event(
            minute=self.now if minute is None else minute,
            kind=kind,
            verb=verb,
            actor=actor.id if actor else "",
            actor_name=actor.name if actor else "",
            target=target.id if target else "",
            # target_name override lets non-agent subjects (a place, "self") still
            # render a name when there's no Agent to derive it from.
            target_name=(target_name if target_name is not None else (target.name if target else "")),
            location=location_id,
            location_name=loc.name if loc else "",
        )
        ev.text = text
        ev.detail = detail
        ev.obj = obj
        ev.text_en = render_en(
            verb, ev.actor_name, ev.target_name, ev.location_name, text
        )
        ev.tier = self.narrative.tier_for(ev)
        self.bus.publish(ev)
        self.narrative.observe(ev)
        for fact in facts_mod.from_event(ev):      # an event that is itself a settled fact
            self.record_fact(fact)

    def record_fact(self, fact: dict) -> bool:
        """Put a fact on the record (once): the world's ledger, then the database's."""
        if not facts_mod.add(self.world, fact):
            return False
        if self.on_fact is not None:
            try:
                self.on_fact(dict(fact))
            except Exception as err:       # the record must never break the thing it records
                print(f"[facts] write failed: {err!r}", flush=True)
        return True

    # Conversation-borne beats (confide/confront) carry a time window so the UI can
    # pull the actual dialogue lines said around them from /api/history.
    _CONV_VERBS = {"confide", "confronted"}

    def _chronicle_add(self, ev: Event) -> None:
        """Bus subscriber: keep the notable beats (last 200) as the town's history.
        Structured fields mirror the event so the UI renders/translates them like
        any other event and can jump replay to the minute. ``detail`` carries the
        expandable specifics; conversation beats also carry their dialogue window."""
        if ev.verb not in CHRONICLE_VERBS:
            return
        entry = {
            "minute": ev.minute, "kind": ev.kind, "verb": ev.verb,
            "icon_hint": CHRONICLE_ICONS.get(ev.verb, "•"),
            "actor": ev.actor, "actor_name": ev.actor_name,
            "target": ev.target, "target_name": ev.target_name,
            "location": ev.location, "location_name": ev.location_name,
            "speech": ev.text, "detail": ev.detail, "tier": ev.tier,
        }
        if ev.obj:
            entry["obj"] = dict(ev.obj)
        if ev.verb in self._CONV_VERBS:  # the surrounding exchange spans a few sim-minutes
            entry["conversation_minutes"] = [ev.minute, ev.minute + 20]
        self.chronicle.append(entry)
        if len(self.chronicle) > 200:
            del self.chronicle[:-200]

    # ---- world effects (rain / festival, Level 0) --------------------

    def trigger_world_effect(self, etype: str, location: str, duration: int) -> dict | None:
        """God Mode: start (or extend) a world effect. Publishes a system
        start event only on a fresh activation; a repeat just extends the
        window. Returns the live effect."""
        until = self.now + max(1, duration)
        newly = self.world.set_effect(etype, location, until)
        if newly:
            self._publish(
                "system", "rain_start" if etype == "rain" else "festival_start",
                location_id=location or "",
            )
        return self.world.effect_active(etype)

    def expire_world_effects(self) -> None:
        """Drop any effects whose window has closed and announce their end.
        Safe to call every tick and from the server loop -- a no-op when idle."""
        for eff in self.world.expire_effects(self.now):
            self._publish(
                "system", "rain_end" if eff["type"] == "rain" else "festival_end",
                location_id=eff.get("location", ""),
            )

    # ---- snapshots ---------------------------------------------------

    def _event_snapshot(self, verb: str, force: bool = False) -> None:
        """A rare beat just landed -- persist it now instead of waiting for the next
        fixed-cadence point, so a restart cannot roll it back. Same hook, same payload:
        only the trigger is new. At most one write per sim minute, so a wish settling
        and its chapter turning on the same minute cost one snapshot, not two. Never
        raises and never retries: the beat itself is already fact, and a failed write
        only means this one missed the free ride -- the next cadence point carries it.

        ``force`` skips the debounce: a pause must leave the snapshot equal to the
        frozen world, even if a beat already wrote one earlier in the same minute."""
        if self.on_snapshot is None:
            return
        if self.now == self._event_snap_minute and not force:
            self.snapshot_stats["debounced"] += 1
            return
        self._event_snap_minute = self.now
        try:
            self.on_snapshot()
        except Exception as err:
            self.snapshot_stats["event_snapshot_failures"] += 1
            print(f"[snapshot] event:{verb} write failed: {err!r}", flush=True)
            return
        self.snapshot_stats["event"] += 1

    # ---- daily economy settlement (Level 0, no LLM) ------------------

    def _settle_days_through(self) -> None:
        """Run one settlement per midnight crossed since the last check.
        Handles multi-day jumps (e.g. an agent sleeping across a boundary)."""
        while self._last_day < self.now // DAY_MIN:
            self._last_day += 1
            self._daily_settlement()
            if self.on_snapshot is not None:
                self.on_snapshot()   # persist the freshly-closed day
                self.snapshot_stats["periodic"] += 1

    def _daily_settlement(self) -> None:
        """Close each shop's books (record + reset today's revenue, nudge the
        owner's mood/memory) and pay everyone their daily wage. When the day that
        just closed was a Sunday, also run the weekly books."""
        # The day's story first, before the settlement itself writes tomorrow's beats.
        self.narrative.settle(self._last_day)
        closed_dow = (self._last_day - 1) % 7        # dow of the day just closed (Day 1 = Mon)
        week_close = closed_dow == 6                  # Sunday -> weekly settlement too
        week_rev: dict[str, float] = {}              # shop id -> weekly takings (captured before reset)
        for loc in self.world.locations.values():
            if not (loc.owner and loc.price > 0):
                continue
            owner = self.world.agents.get(loc.owner)
            x = loc.revenue_today
            if owner is not None:
                if x < 15:
                    imp, mood = 6, "worried"
                elif x >= 40:
                    imp, mood = 4, "happy"
                else:
                    imp, mood = 2, ""
                owner.memory.add(MemoryItem(
                    minute=self.now, text=texts.T("revenue_today", loc=loc.id, amount=f"{x:.0f}"),
                    importance=imp))
                if mood:
                    owner.state.mood = mood
                    mood_mod.nudge(owner, pacing.MOOD_REVENUE * (1 if mood == "happy" else -1),
                                   texts.T("note_revenue_high" if mood == "happy" else "note_revenue_low",
                                           loc=loc.id))
                self._publish(
                    "action", "day_summary", actor=owner,
                    location_id=loc.id, text=f"cafe revenue ${x:.0f}",
                )
                if week_close:
                    xw = loc.revenue_week
                    if xw < 100:
                        wimp, wmood = 6, "worried"
                    elif xw >= 250:
                        wimp, wmood = 4, "happy"
                    else:
                        wimp, wmood = 3, ""
                    owner.memory.add(MemoryItem(
                        minute=self.now, text=texts.T("revenue_week", loc=loc.id, amount=f"{xw:.0f}"),
                        importance=wimp))
                    if wmood:
                        owner.state.mood = wmood
            loc.revenue_today = 0.0
            if week_close:
                week_rev[loc.id] = loc.revenue_week
                loc.revenue_week = 0.0
        for ag in self.world.agents.values():
            ag.state.money += ag.profile.daily_wage
            # Shop staff are paid BY their employer -- a real transfer out of the
            # owner's wallet, so hiring actually costs (can Jiji afford it?).
            if ag.state.employer and ag.profile.daily_wage > 0:
                owner = self.world.agents.get(ag.state.employer)
                if owner is not None:
                    owner.state.money -= ag.profile.daily_wage
            ag.semantic.decay()   # unreinforced impressions fade a little each day
            mood_mod.decay(ag)    # feelings soften overnight
        if week_close:            # a chronicle beat: the week's books closed, with the shop-vs-shop takings
            detail = " vs ".join(f"{{loc:{lid}}} ${rev:.0f}" for lid, rev in week_rev.items())
            self._publish("system", "week_close", detail=detail)
        # Irreversible things -- a confession, a proposal, a life change -- are rolled
        # by rule (agents/life.py); a life change that comes up applies right below.
        self._roll_life_events()
        self._settle_bonds()
        self._settle_works()
        self._settle_population(week_close, week_rev)
        # Staged life changes take effect now, on the clean day boundary.
        self._apply_pending_transitions()
        population_mod.sync_jobless(self.world, self.now // DAY_MIN + 1)   # a job quit or taken just now
        # Interludes that have run their course lapse into ordinary days.
        self._advance_chapters()
        # Wishes: sample the state-derived requirements, then judge outcomes and
        # abandonment (pure rules, once a day).
        self._settle_wishes()
        # ...and, more slowly, give an ordinary life a chance to want something.
        self._roll_wish_generation()
        # Romance spark judged once per day per resident (see decision._maybe_ignite).
        for agent in self.world.agents.values():
            self.decisions._maybe_ignite(agent, self.world, self.now)
        self._maybe_break_equipment()   # a place or two may fault today -> work for Long
        self._roll_meetups()            # social initiative: friends arrange to meet today
        self._roll_day_plans()          # everyone wakes up deciding how to spend today

    def _roll_day_plans(self) -> None:
        """The morning micro-decision, one background call per resident (agents/
        dayplan.py). Residents are asleep at the turn of the day, so the plan is in
        place before they wake; a resident whose call fails lives the usual day."""
        day = self._last_day + 1
        for agent in self.world.agents.values():
            if agent.id in self._planning:
                continue
            self._planning.add(agent.id)
            self._spawn(self._day_plan_task(agent, day))

    async def _day_plan_task(self, agent: Agent, day: int) -> None:
        plan = None
        try:
            async with self._plan_sem:
                plan = await self.decisions.plan_day(agent, self.world, day, self.now)
        except Exception as err:
            print(f"[dayplan] {agent.id} day {day}: no plan ({err!r}) -- the usual day stands", flush=True)
        finally:
            self._planning.discard(agent.id)
        if plan is not None:
            self.apply_day_plan(agent, plan)

    def apply_day_plan(self, agent: Agent, plan: dict) -> None:
        """Install a validated plan: the intent becomes the resident's own memory; a
        skipped work day is a beat, and an owner who skips shuts the shop today."""
        if self.now // DAY_MIN + 1 != plan["day"]:
            return                                   # it arrived after its day was over
        agent.state.day_plan = plan
        # One audit line per morning (log only -- not an event, so the feed stays quiet).
        print(f"[dayplan] {agent.id} day {plan['day']}: "
              f"duty={agent.profile.personality.get('conscientiousness', 0.5)} "
              f"skip_desire={plan.get('skip_desire', 0)} skip={plan.get('skip_work')} "
              f"slots={len(plan.get('slots') or [])} actions={len(plan.get('actions') or [])} "
              f"dropped={plan.get('dropped') or []}", flush=True)
        if plan.get("intent"):
            agent.memory.add(MemoryItem(minute=self.now, importance=3, kind="reflection",
                                        text=texts.T("day_intent", text=plan["intent"])))
        new = (plan.get("project") or {}).get("new")
        if new:
            self._start_work(agent, new, plan)
        self.plan_stats["plans"] += 1
        self.plan_stats["changed"] += bool(plan["slots"] or plan["skip_work"])
        self.plan_stats["dropped_slots"] += len(plan.get("dropped") or [])
        if plan.get("skip_work"):
            self.plan_stats["skipped_work"] += 1
            agent.memory.add(MemoryItem(minute=self.now, importance=4, kind="reflection",
                                        text=texts.T("skipped_work_self")))
            for loc in self.world.locations.values():
                if loc.owner == agent.id and loc.price > 0:
                    loc.closed_on = plan["day"]
            self._publish("action", "skipped_work", actor=agent, location_id=agent.state.location)

    # ---- population: who lives here (agents/population.py) ---------------------

    def refresh_roster(self) -> None:
        """Everyone who has ever lived here stays a known name (and gender)."""
        people = list(self.world.agents.values()) + list(self.world.gone.values())
        builders.set_roster([(a.id.capitalize(), a.name, a.profile.gender) for a in people])

    def _population_fact(self, kind: str, agent_id: str, text: str, source: str, other: str = "",
                         meta: dict | None = None) -> None:
        self.record_fact(facts_mod.make(kind, agent_id, text, self.now, other=other, source=source, meta=meta))

    def _end_wishes_toward(self, gone_id: str) -> None:
        for owner, wish in population_mod.orphaned_wishes(self.world, gone_id):
            self._close_wish(owner, wish, "failed", texts.T("wish_target_gone"))

    def _rehouse_shops_of(self, owner_id: str) -> None:
        """A shop whose keeper is gone: someone in town who can cook takes it over,
        or it stands empty (a newcomer may open their own there)."""
        for shop in population_mod.shops(self.world):
            if shop.owner != owner_id:
                continue
            population_mod.vacate(self.world, shop, self.now, jobless=False)
            heir = population_mod.takeover_candidate(self.world, shop)
            if heir is None:
                self._publish("system", "shop_closed", location_id=shop.id, detail="owner gone")
                continue
            self._take_shop(heir, shop)

    def _take_shop(self, agent: Agent, shop, opened: bool = False, name_zh: str = "") -> None:
        if not opened:
            population_mod.take_shop(self.world, agent, shop, name_zh)
        agent.memory.add(MemoryItem(minute=self.now, importance=9, kind="biography", tags=[f"loc:{shop.id}"],
                                    text=texts.T("shop_taken_self", loc=shop.id)))
        verb = "shop_opened" if opened else "shop_taken"
        self._publish("system", verb, actor=agent, location_id=shop.id)
        self._population_fact(verb, agent.id, texts.T(f"fact_{verb}", loc=shop.id),
                              f"{verb}:{shop.id}:{self.now // DAY_MIN}")

    def _leave_town(self, agent: Agent, reasons: list) -> None:
        close = population_mod.close_ones(self.world, agent)
        agent.memory.add(MemoryItem(minute=self.now, importance=9, kind="biography", text=texts.T("left_self")))
        loc = agent.state.location
        population_mod.depart(self.world, agent, "away", self.now)
        for o in close:
            o.memory.add(MemoryItem(minute=self.now, importance=6, kind="observation",
                                    text=texts.T("left_close", who=agent.id)))
            mood_mod.nudge(o, -pacing.LEAVING_MOOD, texts.T("note_left", who=agent.id))
        self._publish("system", "town_left", actor=agent, location_id=loc, detail=",".join(reasons))
        self._population_fact("moved_out", agent.id, texts.T("fact_left"), f"left:{self.now // DAY_MIN}",
                              meta={"reasons": list(reasons)})
        self._end_wishes_toward(agent.id)
        self._rehouse_shops_of(agent.id)
        self._event_snapshot("town_left")

    def _return_to_town(self, agent: Agent) -> None:
        population_mod.come_back(self.world, agent, self.now)
        self.scheduler.schedule(agent.id, self.now)
        self._last_decision_at[agent.id] = self.now - 1
        agent.memory.add(MemoryItem(minute=self.now, importance=8, kind="biography", text=texts.T("back_self")))
        for o in population_mod.close_ones(self.world, agent):
            o.memory.add(MemoryItem(minute=self.now, importance=5, kind="observation",
                                    text=texts.T("back_close", who=agent.id)))
        self._publish("system", "town_returned", actor=agent, location_id=agent.state.location)
        self._population_fact("moved_in", agent.id, texts.T("fact_back"), f"back:{self.now // DAY_MIN}")
        self._event_snapshot("town_returned")

    def _die(self, agent: Agent, cause: str) -> None:
        """A death, by rule (age or a serious illness). The dead stay on the record
        and on the roster; the close ones mourn -- each with a memory of their own."""
        mourners = population_mod.close_ones(self.world, agent, pacing.CLOSE_FRIENDSHIP - 10)
        partners = {o.id for o in mourners if o.rel(agent.id).romance_stage in ("dating", "partners")}
        loc = agent.state.location
        agent.state.death_cause = cause
        population_mod.depart(self.world, agent, "dead", self.now)
        day = self.now // DAY_MIN + 1
        self._publish("system", "died", actor=agent, location_id=loc, detail=cause)
        self._population_fact("death", agent.id, texts.T(f"fact_died_{cause}"), "death", meta={"cause": cause})
        for o in self.world.agents.values():
            if o in mourners:
                closeness = 1.0 if o.id in partners else o.rel(agent.id).friendship / 100.0
                o.state.mourning = {"for": agent.id, "until": day + pacing.MOURNING_DAYS,
                                    "home_until": day + pacing.MOURNING_HOME_DAYS}
                mood_mod.nudge(o, -pacing.MOURNING_MOOD * max(0.5, closeness), texts.T("note_mourning", who=agent.id))
                self._population_fact("death", o.id, texts.T("fact_lost", other=agent.id),
                                      f"lost:{agent.id}", other=agent.id)
                self._spawn(self._mourning_task(o, agent, cause))
            elif agent.id in o.relationships:
                o.memory.add(MemoryItem(minute=self.now, importance=5, kind="observation",
                                        text=texts.T("death_heard", who=agent.id)))
        self._end_wishes_toward(agent.id)
        self._rehouse_shops_of(agent.id)
        self._event_snapshot("died")

    async def _mourning_task(self, mourner: Agent, dead: Agent, cause: str) -> None:
        try:
            text = await self.decisions.write_mourning(mourner, self.world, dead, cause, self.now)
        except builders.RosterNotLoadedError:
            raise
        except Exception as err:      # the plain, rule-built memory: a death does not wait on a model
            print(f"[mourning] {mourner.id}: no acceptable memory ({err!r}) -- the plain one is kept", flush=True)
            text = texts.T("death_mourn_self", who=dead.id)
        mourner.memory.add(MemoryItem(minute=self.now, importance=9, kind="biography",
                                      tags=[dead.id, dead.name, "death"], text=text))

    async def _arrival_task(self, child_of: tuple = ()) -> None:
        """Someone new: one generated persona, admitted by the rules, installed at
        once -- on the roster before anything else can mention them."""
        key = "child:" + ":".join(child_of) if child_of else "newcomer"
        try:
            clean = await self.decisions.generate_persona(self.world, self.now, bool(child_of), child_of)
        except builders.RosterNotLoadedError:
            raise
        except Exception as err:
            print(f"[persona] no one arrives ({err!r})", flush=True)
            clean = None
        finally:
            self._arriving.discard(key)
        parents = [self.world.agents.get(p) for p in child_of]
        if clean is None or any(p is None for p in parents):
            return
        vacancy = (population_mod.vacancies(self.world) or [None])[0] if clean["occupation"] == "shop_owner" else None
        agent = population_mod.make_resident(self.world, clean, self.now,
                                             home=parents[0].home if parents else "", guardians=child_of)
        builders.add_to_roster(agent.id.capitalize(), agent.name, agent.profile.gender)
        self.scheduler.schedule(agent.id, self.now)
        self._last_decision_at[agent.id] = self.now - 1
        day = self.now // DAY_MIN
        if parents:
            a, b = parents
            agent.memory.add(MemoryItem(minute=self.now, importance=9, kind="biography",
                                        text=texts.T("child_arrived_self", a=a.id, b=b.id)))
            for me, other in ((a, b), (b, a)):
                me.state.last_child_day = day + 1
                me.memory.add(MemoryItem(minute=self.now, importance=9, kind="biography", tags=[agent.id, agent.name],
                                         text=texts.T("child_adopted_self", who=agent.id)))
                mood_mod.nudge(me, pacing.NEWLIFE_MOOD, texts.T("note_newlife"))
                self._population_fact("new_life", me.id, texts.T("fact_child_adopted", child=agent.id, other=other.id),
                                      f"adopted:{agent.id}", other=other.id)
            self._publish("system", "child_adopted", actor=a, target=b, location_id=agent.home, text=agent.name,
                          obj={"child": agent.id})
            self._population_fact("new_life", agent.id, texts.T("fact_adopted_by", a=a.id, b=b.id),
                                  f"adopted:{agent.id}")
        else:
            for o in self.world.agents.values():
                if o.id != agent.id and o.home == agent.home:
                    o.memory.add(MemoryItem(minute=self.now, importance=4, kind="observation",
                                            text=texts.T("arrived_seen", who=agent.id)))
            self._publish("system", "town_arrived", actor=agent, location_id=agent.home,
                          detail=agent.profile.occupation, obj={"resident": agent.id})
            self._population_fact("moved_in", agent.id, texts.T("fact_arrived"), "arrived")
            if vacancy is not None and vacancy.owner == agent.id:
                self._take_shop(agent, vacancy, opened=True)
        self._event_snapshot("town_arrived")

    def _settle_population(self, week_close: bool, week_rev: dict) -> None:
        """The day's turn for who lives here. Illness runs and ends; age and serious
        illness may end a life; someone with little holding them here may leave; on
        the weekly close the shops' books may shut one, someone who left may come
        back, someone new may arrive, and partners may become parents."""
        day = self.now // DAY_MIN + 1
        seed = self.run_seed
        population_mod.sync_jobless(self.world, day)
        if day % 365 == 0:
            for a in list(self.world.agents.values()):
                a.profile.age += 1
        # -- illness: its course, then who falls ill today
        for a in list(self.world.agents.values()):
            st = a.state
            if st.ill:
                if not population_mod.sick_day(self.world, a):
                    continue
                ill, st.ill = st.ill, {}
                if ill["serious"] and actions_mod._roll("ill-death", seed, a.id, day) < \
                        population_mod.illness_death_chance(a.profile.age):
                    self._die(a, "illness")
                    continue
                a.memory.add(MemoryItem(minute=self.now, importance=5, kind="reflection",
                                        text=texts.T("recovered_self")))
                self._publish("system", "recovered", actor=a, location_id=a.state.location,
                              detail="seen by a doctor" if ill.get("seen") else "")
                self._population_fact("illness", a.id, texts.T("fact_recovered"), f"recovered:{ill['since']}")
            elif actions_mod._roll("ill", seed, a.id, day) < population_mod.illness_chance(a.profile.age):
                ill = population_mod.fall_ill(a, day, seed)
                a.memory.add(MemoryItem(minute=self.now, importance=6 if ill["serious"] else 4, kind="reflection",
                                        text=texts.T("ill_serious_self" if ill["serious"] else "ill_self")))
                self._publish("system", "fell_ill", actor=a, location_id=a.home,
                              detail="serious" if ill["serious"] else "")
                self._population_fact("illness", a.id,
                                      texts.T("fact_ill_serious" if ill["serious"] else "fact_ill"), f"ill:{day}")
        # -- mourning and broken nights run their course
        for a in self.world.agents.values():
            st = a.state
            if st.mourning:
                if day > int(st.mourning.get("until", 0)):
                    st.mourning = {}
                else:
                    mood_mod.nudge(a, -pacing.MOURNING_DAILY_MOOD, texts.T("note_mourning", who=st.mourning["for"]))
            if st.newborn_until and day <= st.newborn_until:
                st.energy = max(10, int(st.energy) - pacing.NEWBORN_ENERGY)
        # -- age
        for a in list(self.world.agents.values()):
            if actions_mod._roll("age-death", seed, a.id, day) < population_mod.age_death_chance(a.profile.age):
                self._die(a, "age")
        # -- leaving
        for a in population_mod.adults(self.world):
            if a.state.ill or a.id not in self.world.agents:
                continue
            reasons = population_mod.leave_reasons(a, self.world, self.now)
            if reasons and actions_mod._roll("leave", seed, a.id, day) < population_mod.leave_chance(reasons):
                self._leave_town(a, reasons)
        if not week_close:
            return
        week = day // 7
        # -- the shops' books
        closing, let_go = population_mod.book_week(self.world, week_rev)
        for a in let_go:                 # the shop cannot carry their wage: let go before it closes
            shop = next((s for s in population_mod.shops(self.world) if s.owner == a.state.employer), None)
            population_mod.lay_off(a, self.now)
            a.memory.add(MemoryItem(minute=self.now, importance=8, kind="biography",
                                    text=texts.T("laid_off_self", loc=shop.id if shop else "")))
            self._publish("system", "laid_off", actor=a, location_id=shop.id if shop else "")
            self._population_fact("transition", a.id, texts.T("fact_laid_off", loc=shop.id if shop else ""),
                                  f"laid_off:{day}")
        for shop in closing:
            owner = self.world.agents.get(shop.owner)
            staff = [a for a in self.world.agents.values() if a.state.employer == shop.owner]
            population_mod.vacate(self.world, shop, self.now)
            if owner is not None:
                owner.memory.add(MemoryItem(minute=self.now, importance=9, kind="biography", tags=[f"loc:{shop.id}"],
                                            text=texts.T("shop_closed_self", loc=shop.id)))
                self._population_fact("shop_closed", owner.id, texts.T("fact_shop_closed", loc=shop.id),
                                      f"shop_closed:{shop.id}:{day}")
            for a in staff:
                a.memory.add(MemoryItem(minute=self.now, importance=7, kind="reflection",
                                        text=texts.T("job_lost_self", loc=shop.id)))
            self._publish("system", "shop_closed", actor=owner, location_id=shop.id, detail="losses")
        # -- an empty shop may be taken up by someone in town who can run it
        for shop in population_mod.vacancies(self.world):
            heir = population_mod.takeover_candidate(self.world, shop)
            if heir is not None and heir.profile.occupation.lower() == "job seeker":
                self._take_shop(heir, shop)
        # -- someone who left may come back
        for a in list(self.world.gone.values()):
            if a.state.status == "away" and actions_mod._roll("return", seed, a.id, week) < pacing.MOVE_BACK_WEEKLY_P:
                self._return_to_town(a)
        # -- someone new may arrive: room in town, or a shop standing empty
        room = len(population_mod.adults(self.world)) < pacing.TOWN_SIZE or bool(population_mod.vacancies(self.world))
        if room and "newcomer" not in self._arriving \
                and actions_mod._roll("arrive", seed, week) < pacing.MOVE_IN_WEEKLY_P:
            self._arriving.add("newcomer")
            self._spawn(self._arrival_task())
        # -- partners may become parents: each one's own willingness, then the dice
        for a, b in population_mod.couples(self.world, self.now):
            if any(day - x.state.last_child_day < pacing.NEWLIFE_GAP_DAYS for x in (a, b) if x.state.last_child_day):
                continue
            period = day // 30
            if not (population_mod.willing(a, seed, period) and population_mod.willing(b, seed, period)):
                continue
            if actions_mod._roll("newlife", seed, a.id, b.id, week) >= pacing.NEWLIFE_WEEKLY_P:
                continue
            if population_mod.can_bear(a, b):
                self._birth(a, b)
            elif f"child:{a.id}:{b.id}" not in self._arriving:
                self._arriving.add(f"child:{a.id}:{b.id}")
                self._spawn(self._arrival_task((a.id, b.id)))

    def _birth(self, a: Agent, b: Agent) -> None:
        """A birth: the newborn is registered as family (not a resident who acts),
        named by rule from a fixed list, and the parents' days change."""
        day = self.now // DAY_MIN + 1
        taken = population_mod.taken_names(self.world)
        gender = "female" if actions_mod._roll("baby-gender", self.run_seed, a.id, b.id, day) < 0.5 else "male"
        pool = [n for n in population_mod.BABY_NAMES[gender] if n not in taken]
        if not pool:
            return
        name = pool[int(actions_mod._roll("baby-name", self.run_seed, a.id, b.id, day) * len(pool))]
        self.world.family.append({"name": name, "gender": gender, "born_day": day, "parents": [a.id, b.id]})
        for me, other in ((a, b), (b, a)):
            me.state.last_child_day, me.state.newborn_until = day, day + pacing.NEWBORN_DAYS
            me.memory.add(MemoryItem(minute=self.now, importance=10, kind="biography", tags=["family", name],
                                     text=texts.T("child_born_self", name=name)))
            mood_mod.nudge(me, pacing.NEWLIFE_MOOD, texts.T("note_newlife"))
            self._population_fact("new_life", me.id, texts.T("fact_child_born", other=other.id, name=name),
                                  f"born:{name}", other=other.id)
        self._publish("system", "child_born", actor=a, target=b, location_id=a.home, text=name,
                      obj={"name": name, "gender": gender})
        self._event_snapshot("child_born")

    # ---- works: making, finishing, what comes of it (agents/works.py) ----------

    def _emit_work(self, work: dict) -> None:
        if self.on_work is not None:
            try:
                self.on_work(dict(work))
            except Exception as err:
                print(f"[works] write failed: {err!r}", flush=True)

    def _start_work(self, agent: Agent, spec: dict, plan: dict | None = None) -> dict | None:
        """A proposed work starts, if the rules let it: the materials are paid for
        and the place is theirs to use. A start that fails is remembered and goes on
        the record; today's making stretch is then just time at the place."""
        work, why = works_mod.new(self.world, agent, spec, self.now, self.run_seed)
        if work is None:
            for s in (plan or {}).get("slots") or []:
                if s.get("action") == "make":
                    s["action"] = "idle"
            if why in ("money", "place"):
                agent.memory.add(MemoryItem(minute=self.now, importance=5, kind="reflection", tags=["work"],
                                            text=texts.T(f"work_nostart_{why}", name=spec["name"])))
                self._work_beats([{"verb": "work_failed", "actor": agent.id, "location": spec["location"],
                                   "text": spec["name"], "detail": f"nostart:{why}"}])
            return None
        agent.memory.add(MemoryItem(minute=self.now, importance=5, kind="reflection", tags=["work"],
                                    text=texts.T("work_started_self", name=work["name"], loc=work["location"])))
        self._emit_work(work)
        self._work_beats([{"verb": "work_started", "actor": agent.id, "target": work.get("invited", ""),
                           "location": work["location"], "text": work["name"],
                           "detail": f"{work['category']}:{work['size']}:{work['hours_needed']}h:{work['cost']}",
                           "obj": {"work": work["id"], "category": work["category"]}}])
        return work

    def _finish_work(self, work: dict) -> None:
        """The hours are in. Dice say whether it came out; if it did, its content is
        written in the background (one call) and then it exists."""
        if work["id"] in self._finishing:
            return
        if not work.get("rolled"):
            work["rolled"] = True
            if not works_mod.came_out(work, self.world, self.run_seed):
                works_mod.fail(self.world, work, "failed", self.now)
                self._emit_work(work)
                self._work_beats([{"verb": "work_failed", "actor": work["authors"][0],
                                   "location": work["location"], "text": work["name"], "detail": "failed",
                                   "obj": {"work": work["id"], "authors": list(work["authors"])}}])
                return
        self._finishing.add(work["id"])
        self._spawn(self._work_content_task(work))

    async def _work_content_task(self, work: dict) -> None:
        lead = self.world.agents.get(work["authors"][0])
        try:
            content = await self.decisions.write_work(lead, self.world, work, self.now)
        except builders.RosterNotLoadedError:
            raise
        except Exception as err:        # no acceptable answer: it stays `finishing`, asked again tomorrow
            print(f"[works] {work['id']} content not written ({err!r}) -- retried at the next settlement", flush=True)
            return
        finally:
            self._finishing.discard(work["id"])
        self._work_beats(works_mod.complete(self.world, work, content, self.now))
        self._emit_work(work)
        self._event_snapshot("work_done")

    def _work_beats(self, beats: list[dict], minute: int | None = None) -> None:
        """Publish what happened to a work and put the lasting part on the record."""
        at = self.now if minute is None else minute
        agents = self.world.agents
        for b in beats:
            actor, target = agents.get(b.get("actor", "")), agents.get(b.get("target", ""))
            self._publish("action", b["verb"], actor=actor, target=target, location_id=b.get("location", ""),
                          text=b.get("text", ""), detail=b.get("detail", ""), minute=minute, obj=b.get("obj"))
            verb, name, loc = b["verb"], b.get("text", ""), b.get("location", "")
            obj = b.get("obj") or {}
            if verb == "work_done":
                work = next((w for w in self.world.works if w["id"] == obj.get("work")), None)
                cat = texts.category_name(obj.get("category", "other"))
                for aid in obj.get("authors") or []:
                    others = [x for x in obj["authors"] if x != aid]
                    text = (texts.T("fact_work_done_with", name=name, category=cat, loc=loc, other=others[0])
                            if others else texts.T("fact_work_done", name=name, category=cat, loc=loc))
                    self.record_fact(facts_mod.make(
                        "work_completed", aid, text, at, other=others[0] if others else "",
                        source=f"work:{obj.get('work')}",
                        meta={"title": name, "category": obj.get("category", ""),
                              "content": (work or {}).get("content", "")[:200]}))
            elif verb == "work_failed" and actor is not None:
                key = ("fact_work_nostart" if b.get("detail", "").startswith("nostart")
                       else "fact_work_derelict" if b.get("detail") == "derelict" else "fact_work_failed")
                for aid in obj.get("authors") or [actor.id]:
                    self.record_fact(facts_mod.make(
                        "work_failed", aid, texts.T(key, name=name), at,
                        source=f"work:{obj.get('work') or name}:{b.get('detail', '')}:{at // DAY_MIN}",
                        meta={"title": name}))
            elif verb == "skill_up" and actor is not None:
                skill, n = texts.skill_name(name), b.get("detail", "")
                text = (texts.T("fact_skill_taught", skill=skill, n=n, other=target.id) if target is not None
                        else texts.T("fact_skill", skill=skill, n=n))
                self.record_fact(facts_mod.make(
                    "skill_learned", actor.id, text, at, other=target.id if target else "",
                    source=f"skill:{name}:{n}", meta={"title": f"{skill} {n}", "skill": name, "level": n}))
            elif verb in ("work_sold", "work_gifted") and actor is not None and target is not None:
                self.record_fact(facts_mod.make(
                    verb, actor.id, texts.T(f"fact_{verb}", name=name, other=target.id), at, other=target.id,
                    source=f"{verb}:{name}:{at // DAY_MIN}", meta={"title": name}))
            elif verb == "menu_added" and actor is not None:
                self.record_fact(facts_mod.make(
                    "shop_menu", actor.id, texts.T("fact_menu", name=name, loc=loc), at,
                    source=f"menu:{loc}:{name}", meta={"title": name}))

    def _settle_works(self) -> None:
        """The day's turn for works: one left untouched too long goes derelict; a
        finished thing for sale may find a buyer; a placed piece lifts its place; a
        work whose content could not be written yesterday is asked again."""
        day = self.now // DAY_MIN + 1
        for w in works_mod.stale(self.world, day):
            works_mod.fail(self.world, w, "derelict", self.now)
            self._emit_work(w)
            self._work_beats([{"verb": "work_failed", "actor": w["authors"][0], "location": w["location"],
                               "text": w["name"], "detail": "derelict",
                               "obj": {"work": w["id"], "authors": list(w["authors"])}}])
        beats = works_mod.daily(self.world, day, self.now, self.run_seed)
        self._work_beats(beats)
        for w in self.world.works:
            if w["status"] == "finishing":
                self._finish_work(w)
            elif w["status"] in ("sold", "gifted") and any(u.get("day") == day for u in w["uses"]):
                self._emit_work(w)

    def _roll_meetups(self) -> None:
        """Once a day, residents may arrange to meet a friend later today (live only; see
        decision.maybe_arrange_meetup). An arranged pair is scheduled to the appointed
        minute so both drift to the venue; a decline is a quiet beat."""
        for agent in list(self.world.agents.values()):
            outcome = self.decisions.maybe_arrange_meetup(agent, self.world, self.now)
            if outcome is None:
                continue
            a, b = self.world.agents[outcome["a"]], self.world.agents[outcome["b"]]
            if outcome["verb"] == "meetup_arranged":
                self.scheduler.schedule(a.id, outcome["minute"])   # both get a tick at the meetup time
                self.scheduler.schedule(b.id, outcome["minute"])
                self._publish("action", "meetup_arranged", actor=a, target=b,
                              location_id=outcome["location"])
            else:
                self._publish("action", "meetup_declined", actor=a, target=b)

    _BREAKDOWN_DAILY_P = 0.08
    _MAX_BROKEN = 2

    def _maybe_break_equipment(self) -> None:
        """Once a day, non-home places have a small chance of an equipment fault, up
        to two broken at once. A fault bites the shop's takings (0.6x, see
        World.execute) until Long repairs it."""
        day = self.now // DAY_MIN
        broken = [l for l in self.world.locations.values() if l.broken]
        for loc in self.world.locations.values():
            if len(broken) >= self._MAX_BROKEN:
                break
            if loc.kind == "home" or loc.broken:
                continue
            seed = int(hashlib.sha256(f"break|{loc.id}|{day}".encode()).hexdigest()[:8], 16)
            if random.Random(seed).random() < self._BREAKDOWN_DAILY_P:
                loc.broken = True
                broken.append(loc)
                self._publish("system", "breakdown", location_id=loc.id)

    def _do_repair(self, tech: Agent, loc_id: str) -> None:
        """Long fixes a broken place: fee $15 out of the owner's wallet into his (an
        ownerless public place is a freebie -- good neighbourliness), a public beat,
        and a memory each (the owner's carries a grudging thanks)."""
        loc = self.world.locations.get(loc_id)
        if loc is None or not loc.broken:
            return
        loc.broken = False
        fee = 15.0
        owner = self.world.agents.get(loc.owner) if loc.owner else None
        if owner is not None:
            owner.state.money -= fee
            tech.state.money += fee
            owner.memory.add(MemoryItem(
                minute=self.now, importance=3, kind="conversation",
                text=texts.T("repaired_owner", tech=tech.id, loc=loc_id)))
        tech.memory.add(MemoryItem(
            minute=self.now, importance=3, kind="conversation",
            text=texts.T("repaired_tech", loc=loc_id)))
        self._publish("action", "repaired", actor=tech, location_id=loc_id)

    _TRANSITION_RIPPLE = {                        # third person, for friends' memories
        "quit_job": "quit their job",
        "take_job_cafe": "started working at the cafe",
        "take_job_bakery": "started working at the bakery",
        "freelance_from_home": "started freelancing from home",
    }
    _TRANSITION_SELF = {                          # first person, for the owner's own memory
        "quit_job": "quit my job to find a new direction",
        "take_job_cafe": "started working at the cafe",
        "take_job_bakery": "started working at the bakery",
        "freelance_from_home": "started freelancing from home",
    }
    _TRANSITION_RIPPLE_ZH = {
        "quit_job": "辭掉了工作",
        "take_job_cafe": "開始在咖啡館工作",
        "take_job_bakery": "開始在麵包店工作",
        "freelance_from_home": "開始在家接案",
    }
    _TRANSITION_SELF_ZH = {
        "quit_job": "辭掉工作,去尋找新的方向",
        "take_job_cafe": "開始在咖啡館工作",
        "take_job_bakery": "開始在麵包店工作",
        "freelance_from_home": "開始在家接案",
    }

    def _roll_life_events(self) -> None:
        """Today's dice for every resident's eligible irreversible things. A hit on a
        confession / proposal sends them looking for the other today; a hit on a life
        change is staged and applied by ``_apply_pending_transitions`` just after."""
        from ..agents import life as life_mod
        self.life_table = []
        for agent in list(self.world.agents.values()):
            life_mod.note_mood(agent)
            hit, table = life_mod.roll(agent, self.world, self.decisions.secrets, self.now, self.run_seed)
            self.life_table += table
            if hit is None:
                continue
            if hit.kind == "confess":
                self.decisions.arm_confession(agent, self.world.agents[hit.target], self.now)
            elif hit.kind == "propose":
                self.decisions.arm_proposal(agent, self.world.agents[hit.target], self.now)
            elif hit.kind == "breakup":
                self.decisions.arm_breakup(agent, self.world.agents[hit.target], self.now)
            elif hit.kind == "cohabit":
                host = self.world.agents[hit.target]
                home = bonds_mod.move_in(agent, host, self.now)
                self._publish("system", "moved_in", actor=agent, target=host, location_id=home)
            else:
                agent.state.pending_transition = hit.target
                agent.state.pending_transition_reason = ""
                print(f"[life] {agent.id}: '{hit.target}' is ripe ({hit.parts}) -- applies now", flush=True)

    def _settle_bonds(self) -> None:
        """Relationships break and change (agents/bonds.py): the daily fade, a couple
        gone silent, pairs whose conflict has turned to bad blood, and whether anyone
        estranged goes to talk it out today."""
        w, now, day = self.world, self.now, self.now // DAY_MIN
        before = {(a.id, oid): transitions_mod.rel_stage(r.friendship)
                  for a in w.agents.values() for oid, r in a.relationships.items()}
        bonds_mod.fade_friendships(w, now)
        bonds_mod.fade_romance(w, now)
        for a in w.agents.values():                     # a fade that crosses a stage is a beat
            for oid, r in a.relationships.items():
                b = w.agents.get(oid)
                if b is not None and transitions_mod.rel_stage(r.friendship) != before[(a.id, oid)]:
                    m = self.decisions._detect_milestone(a, b, r.friendship + 1, now)
                    if m:
                        self._publish_milestone(a, b, m)
        for a, b in bonds_mod.new_estrangements(w, now):
            self._publish("system", "estranged", actor=a, target=b, location_id=a.state.location)
        for a in w.agents.values():
            st = a.state
            if (st.status != "here" or self.decisions._heart_of(a)[1]
                    or day - st.last_reconcile_day < pacing.RECONCILE_COOLDOWN_DAYS):
                continue
            for oid, r in a.relationships.items():
                b = w.agents.get(oid)
                if r.estranged and b is not None and b.state.status == "here" \
                        and actions_mod._roll("reconcile", self.run_seed, a.id, oid, day) \
                        < bonds_mod.reconcile_chance(a, oid, now):
                    self.decisions.arm_reconcile(a, b, now)
                    break

    def _transition_note(self, tid: str, first_person: bool) -> str:
        if texts.zh_native():
            table = self._TRANSITION_SELF_ZH if first_person else self._TRANSITION_RIPPLE_ZH
            return table.get(tid, "做了一個重大的改變")
        table = self._TRANSITION_SELF if first_person else self._TRANSITION_RIPPLE
        return table.get(tid, "made a big change")

    def _apply_pending_transitions(self) -> None:
        """Apply every staged life change (rolled by rule just before). Each:
        re-verify the precondition, run the template's effects (occupation / wage /
        routine / mood), rewrite goals, resolve any secret the change settles, then
        publish a chronicle beat, an importance-9 self memory, and a light ripple to
        close friends. Runs once per day boundary, so routines swap cleanly."""
        from ..agents import transitions as transitions_mod
        for agent in self.world.agents.values():
            tid = agent.state.pending_transition
            if not tid:
                continue
            reason = agent.state.pending_transition_reason
            agent.state.pending_transition = ""
            agent.state.pending_transition_reason = ""
            tmpl = transitions_mod.REGISTRY.get(tid)
            if tmpl is None or not tmpl.precondition(agent, self.world):
                continue                                  # conditions changed overnight -> drop it
            tmpl.effects(agent, self.world)
            if tid == "quit_job":   # a fresh start opens them up a little (romance hook)
                agent.profile.romantic_inclination = max(agent.profile.romantic_inclination, 0.55)
            # Goal rewrite: drop the goals this change makes moot, install the new one.
            agent.profile.goals = [
                g for g in agent.profile.goals
                if not any(s in str(g.get("goal", "")).lower() for s in tmpl.clears_goal)
            ]
            agent.profile.goals.insert(0, {"goal": tmpl.goal_text(), "priority": 0.85})
            # Resolve the secret this change acts on (Xue's interview secret on quit).
            for s in self.decisions.secrets.active_secrets_of(agent.id):
                if tmpl.resolves_secret_kw and any(kw in s.text.lower() for kw in tmpl.resolves_secret_kw):
                    self.decisions._resolve_secret(
                        agent, s, self.now,
                        texts.T("secret_acted_on", owner=texts.display_name(agent.id)))
            agent.state.last_transition_day = self.now // DAY_MIN
            agent.memory.add(MemoryItem(     # a line of their own life story
                minute=self.now, importance=9, kind="biography",
                tags=[k for k in tmpl.clears_goal] + [f"loc:{agent.home}"],
                text=texts.T("transition_self", what=self._transition_note(tid, True))
                     + (f" ({reason})" if reason else "")))
            self._publish("system", "transition", actor=agent,
                          location_id=agent.state.location, text=tid, detail=reason or tmpl.label_text())
            self.record_fact(facts_mod.make(
                "transition", agent.id, texts.T("fact_transition", what=self._transition_note(tid, False)),
                self.now, source=f"transition:{tid}:{self.now // DAY_MIN}", meta={"transition": tid}))
            # A life change that makes the current pursuit moot (a job-themed chapter
            # vs quit/take-job/freelance) closes that chapter as completed.
            if chapters_mod.goal_matches_chapter(agent.chapter, *tmpl.clears_goal):
                self.request_chapter_close(agent, "completed", "transition", tmpl.label_text())
            # Friends hear about it.
            note = self._transition_note(tid, False)
            for other in self.world.agents.values():
                rel = other.relationships.get(agent.id)
                if other.id != agent.id and rel is not None and rel.friendship >= 55:
                    other.memory.add(MemoryItem(
                        minute=self.now, importance=4, kind="reflection",
                        text=texts.T("transition_heard", who=agent.id, what=note)))

    async def tick(self) -> None:
        item = self.scheduler.pop_next()
        if item is None:
            return
        self.now = max(self.now, item.minute)
        self._settle_days_through()   # pay wages + close the cafe's books at each midnight
        self.expire_world_effects()   # end rain/festival whose window has closed
        agent = self.world.agents.get(item.agent_id)
        if agent is None:                # moved away or died since this was scheduled
            return

        # Locked mid-conversation (its dialogue is generating in the background):
        # keep the participant frozen -- reschedule shortly and skip. These small
        # hops also keep the clock advancing even when only the two talkers have
        # near-term work, so the town never stalls waiting on a conversation.
        locked = self._in_dialogue.get(agent.id)
        if locked is not None:
            if self.now - locked > WATCHDOG_STUCK_MIN:   # backstop: settlement machinery wedged
                self._in_dialogue.pop(agent.id, None)
                agent.state.busy_until = self.now
                print(f"[watchdog] {agent.id} stuck in dialogue {self.now - locked} sim-min "
                      f"-> force unlock", flush=True)
            else:
                self.scheduler.schedule(agent.id, self.now + 5)
                return

        # Busy agents (resting/asleep, or a conversation whose lock hasn't lifted)
        # get pushed to when they free up.
        if agent.state.busy_until > self.now:
            self.scheduler.schedule(agent.id, agent.state.busy_until)
            return

        since = self._last_decision_at.get(agent.id, self.now - 1)
        obs = self.world.observe(agent, since_minute=since, now=self.now)
        self._last_decision_at[agent.id] = self.now
        self._accrue_copresence(agent, self.now - since)   # romance-spark fuel

        decision = await self.decisions.decide(agent, self.world, obs, self.now)
        for beat in self.decisions.drain_outbox():     # a promise that came to nothing, a free action
            if beat.get("tended") and self.on_public_object is not None:
                self.on_public_object(dict(beat.pop("tended")))     # an existing thing's record grew
            if beat["verb"] == "__object__":            # a public object came into the world
                self.action_stats["objects"] += 1
                kinds = self.action_stats.setdefault("objects_by_kind", {})
                kind = beat["object"].get("kind") or "other"
                kinds[kind] = kinds.get(kind, 0) + 1
                if self.on_public_object is not None:
                    self.on_public_object(dict(beat["object"]))
                continue
            if beat["verb"] == "made_object" and beat.get("target"):
                self.action_stats["deliveries"] = self.action_stats.get("deliveries", 0) + 1
            if beat["verb"] in ("free_action", "made_object", "action_failed"):
                self.action_stats[beat["verb"]] += 1
            self._publish("action", beat["verb"], actor=self.world.agents.get(beat["actor"]),
                          target=self.world.agents.get(beat["target"]), location_id=beat.get("location", ""),
                          text=beat.get("text", ""), detail=beat.get("detail", ""), obj=beat.get("obj"))

        if decision.action == "talk" and decision.talk_partner:
            await self._initiate_conversation(
                agent, decision.talk_partner, decision.confront_text, decision.confront_rumor_id,
                is_meetup=decision.is_meetup,
            )
        else:
            if decision.narrative_verb == "seek_out":
                self._publish(
                    "action", "seek_out", actor=agent,
                    target=self.world.agents.get(decision.narrative_target),
                    location_id=agent.state.location,
                )
            result = self.world.execute(
                agent, decision.action, decision.target_location, self.now, decision.duration
            )
            if result:
                self._publish(
                    "action", result["verb"], actor=agent, location_id=result["location"]
                )
            if decision.narrative_verb == "repair" and decision.narrative_target:
                self._do_repair(agent, decision.narrative_target)
            # Working the creator's own landmark nudges it along (pure rules); a
            # completion rings out as its own event beat.
            if decision.action == "work":
                done = self.world.advance_landmark(agent, decision.duration, self.now)
                if done:
                    self._publish(
                        "action", "landmark_done", actor=agent,
                        location_id=done["location"], text=done["text"],
                    )
                    self.record_fact(facts_mod.make(
                        "work_completed", agent.id,
                        texts.T("fact_landmark", lid=done.get("id", ""), loc=done["location"]), self.now,
                        source=f"landmark:{done.get('id', '')}", meta={"title": done.get("text", "")}))
                    # Finishing the installation opens Aisi up a little (romance hook).
                    agent.profile.romantic_inclination = max(agent.profile.romantic_inclination, 0.50)
                    # The finished piece closes the creator's pursuit chapter (this must
                    # come first: the worry resolution below would otherwise race it
                    # through the secret_resolved signal -- both are guarded anyway).
                    if agent.chapter is not None and agent.chapter.related_landmark_id == done.get("id", ""):
                        self.request_chapter_close(agent, "completed", "landmark", done.get("text", ""))
                    # The world fact settles the "will I ever finish it?" worry.
                    self._resolve_landmark_worries(agent, done.get("text", ""))
            if decision.action == "make":      # hours actually spent making, at the work's place
                ready = works_mod.advance(self.world, agent, decision.duration, self.now)
                if ready is not None:
                    self._finish_work(ready)
            if decision.action == "move":
                self._interrupt_colocated(agent)

        # Reflection (Level 3) fires on accumulated importance, then runs in the
        # BACKGROUND -- it's a slow smart-tier call and a pure psychological beat, so
        # the agent doesn't lock (it keeps acting; any life-decision it stages waits
        # for the next day boundary anyway). Reset the counter now so a second
        # reflection can't pile up while this one generates.
        if self.decisions.should_reflect(agent) and agent.id not in self._reflecting:
            agent.memory.importance_since_reflection = 0
            self._reflecting.add(agent.id)
            self._spawn(self._reflect_task(agent, self.now))

        # A wish whose last requirement was met by this tick's events settles here,
        # outside the publish path.
        self.drain_wish_terminals()

        self.scheduler.schedule(agent.id, self.now + decision.duration)

    # ---- background dialogue / reflection --------------------------------

    def _spawn(self, coro) -> None:
        """Launch a background task, keep it referenced (so it isn't GC'd mid-flight),
        and drop it from the set when done."""
        t = asyncio.ensure_future(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    async def _initiate_conversation(
        self, a: Agent, partner_id: str, confront_text: str = "", confront_rumor_id: str = "",
        is_meetup: bool = False,
    ) -> None:
        """Initiation (synchronous in the tick): if the partner is free, build the
        conversation plan (rumor/leak/confide effects apply now), LOCK both parties,
        publish the opening beats immediately (talk_start + any shared_rumor/leak/
        confide), and hand the slow dialogue generation to a background task. The
        world keeps advancing; only these two freeze until it settles."""
        b = self.world.agents[partner_id]
        if (b.state.busy_until > self.now or b.state.current_action == "sleep"
                or b.id in self._in_dialogue or a.id in self._in_dialogue):
            # Partner (or self) got occupied since the decision; retry shortly.
            self.scheduler.schedule(a.id, self.now + 5)
            return
        if (a.rel(b.id).estranged and not confront_text
                and self.decisions._heart_of(a)[1] != b.id and self.decisions._heart_of(b)[1] != a.id):
            # Bad blood: the two don't strike up a conversation (see agents/bonds.py).
            self.scheduler.schedule(a.id, self.now + 30)
            return
        plan = await self.decisions.start_conversation(
            a, b, self.world, self.now,
            confront_text=confront_text or None, confront_rumor_id=confront_rumor_id,
            count_against_cap=not is_meetup,   # a kept meetup is exempt from the daily cap
        )
        init = self.now
        if is_meetup:   # both kept the appointment -> clear the mirror, mark the beat
            promised = bool((b.state.pending_meetup or {}).get("promised"))
            a.state.pending_meetup = None
            b.state.pending_meetup = None
            if promised:    # a meeting they promised each other in conversation: kept
                for x, y in ((a, b), (b, a)):
                    x.memory.add(MemoryItem(minute=self.now, importance=5, kind="conversation",
                                            tags=["promise"],
                                            text=texts.T("promise_kept", other=y.id, loc=a.state.location)))
                    mood_mod.nudge(x, pacing.MOOD_PROMISE_KEPT, texts.T("note_promise_kept", other=y.id))
            self._publish("action", "met_up", actor=a, target=b, location_id=a.state.location,
                          detail="promised" if promised else "")
        # Lock both. ``_in_dialogue`` is the authoritative lock + settlement token;
        # busy_until mirrors it for the UI ("talk" bubble) and third-party free checks,
        # and is the resume self-heal window (see DIALOGUE_LOCK_MIN).
        self._in_dialogue[a.id] = init
        self._in_dialogue[b.id] = init
        a.state.current_action = "talk"
        b.state.current_action = "talk"
        a.state.busy_until = init + DIALOGUE_LOCK_MIN
        b.state.busy_until = init + DIALOGUE_LOCK_MIN
        self._publish("action", "talk_start", actor=a, target=b, location_id=a.state.location)
        for sr in plan.shared_rumors:  # one event per direction actually shared
            self._publish(
                "action", "share_rumor",
                actor=self.world.agents.get(sr["from"]),
                target=self.world.agents.get(sr["to"]),
                location_id=a.state.location, text=sr["text"],
            )
            if sr.get("leak"):  # a confided secret just became gossip -> a chronicle beat
                secret_text = sr.get("secret_text", "")
                self._publish(
                    "action", "leak",
                    actor=self.world.agents.get(sr["from"]),
                    target=self.world.agents.get(sr.get("subject", "")),
                    location_id=a.state.location, text=sr["text"],
                    detail=(texts.T("leak_detail", secret=secret_text, rumor=sr["text"])
                            if secret_text else texts.T("leak_detail_bare", rumor=sr["text"])),
                )
        for cf in plan.confided:  # content-free to the world; the chronicle (god's-eye) keeps the detail
            self._publish(
                "action", "confide",
                actor=self.world.agents.get(cf["from"]),
                target=self.world.agents.get(cf["to"]),
                location_id=a.state.location,
                detail=cf.get("text", ""),   # the confided secret's text
            )
        self._spawn(self._dialogue_task(plan))

    async def _dialogue_task(self, plan: ConvPlan) -> None:
        """Background: generate the exchange, then settle. Patient retry (the "rather
        slow than canned" policy): a whole-chain failure -- every live provider fails
        the zh gate (``ProvidersExhausted``) or the chain overruns the backstop --
        does NOT drop to the canned mock. Instead the two speakers keep "brewing"
        (they stay locked) for ``DIALOGUE_RETRY_WAIT_S``, then the whole chain re-runs,
        up to ``DIALOGUE_RETRY_ROUNDS`` extra rounds. Only once every round is spent is
        the mock floor served. The settlement runs in a ``finally`` so the participants
        ALWAYS unlock, even on cancellation or error -- no one gets stuck in ``talk``.

        The semaphore is re-acquired per round (released during the brew pause) so a
        brewing pair never holds a generation slot away from other conversations."""
        res: object | None = None
        reason: str | None = None   # non-None only when we fell to the mock floor
        rounds = 1 + max(0, DIALOGUE_RETRY_ROUNDS)
        retried = False
        try:
            for attempt in range(rounds):
                try:
                    async with self._dialogue_sem:
                        # The backstop covers the whole exchange, so it scales with its
                        # lines; a timeout keeps the lines already spoken (plan.turns).
                        res = await asyncio.wait_for(
                            self.decisions.generate_conversation(plan),
                            timeout=DIALOGUE_TIMEOUT_S * max(1, plan.max_turns // 2))
                    if retried:
                        self.dialogue_retry_stats["recovered"] += 1  # a retry rescued this from mock
                    break  # a real, gate-passing exchange
                except (ProvidersExhausted, asyncio.TimeoutError) as err:
                    # "exhausted" = every real provider failed (429-cooled or gate-rejected);
                    # "timeout" = the whole chain overran the backstop.
                    cause = "timeout" if isinstance(err, asyncio.TimeoutError) else "exhausted"
                    if attempt < rounds - 1:
                        if not retried:
                            retried = True
                            self.dialogue_retry_stats["retried"] += 1
                        self.dialogue_retry_stats["rounds_extra"] += 1
                        print(f"[dialogue] chain exhausted ({cause}, round {attempt + 1}/{rounds}); "
                              f"brewing {DIALOGUE_RETRY_WAIT_S:.0f}s then retrying whole chain "
                              f"({plan.a.id}/{plan.b.id} @ min {plan.init_minute})", flush=True)
                        await asyncio.sleep(DIALOGUE_RETRY_WAIT_S)
                        continue
                    # Every round spent -> the mock floor is the last resort.
                    reason = "exhausted"
                    self.dialogue_retry_stats["exhausted"] += 1
                    print(f"[dialogue] floor: all {rounds} chain rounds exhausted ({cause}), "
                          f"degrading to mock ({plan.a.id}/{plan.b.id} @ min {plan.init_minute})", flush=True)
                    try:
                        res = await self.decisions.mock_dialogue(plan)
                    except Exception:
                        res = None
        except Exception as err:
            reason = "error"
            print(f"[dialogue] floor: generation errored ({err!r}), degrading to mock "
                  f"({plan.a.id}/{plan.b.id} @ min {plan.init_minute})", flush=True)
            try:
                res = await self.decisions.mock_dialogue(plan)
            except Exception:
                res = None
        finally:
            self._finish_dialogue(plan, res, reason)

    def _finish_dialogue(self, plan: ConvPlan, res: object | None, reason: str | None = None) -> None:
        """Settlement (synchronous): apply the aftermath and publish the exchange
        (say lines + confronted/milestone/romance beats), stamped at the initiation
        minute. Guarded by the ``_in_dialogue`` token so a late task can't stomp a
        conversation the watchdog already cleared."""
        a, b, init = plan.a, plan.b, plan.init_minute
        if self._in_dialogue.get(a.id) != init or self._in_dialogue.get(b.id) != init:
            return   # superseded / watchdog-cleared -> these two already moved on
        self._in_dialogue.pop(a.id, None)
        self._in_dialogue.pop(b.id, None)
        # Normal-path chain floor: the router exhausted every live provider and
        # returned the mock floor (already recorded). One clear line (the outer
        # backstop paths logged their own already, so only log here when reason=None).
        if reason is None and getattr(res, "provider", "") == "mock":
            print(f"[dialogue] floor: all live providers failed the gate, served mock "
                  f"({a.id}/{b.id} @ min {init})", flush=True)
        duration = 6
        if res is not None:
            turns, _signals, confrontation, milestone, romance_events, beats = \
                self.decisions.settle_conversation(plan, self.world, res)
            duration = max(6, len(turns) * 2)
            by_name = {a.name.lower(): a, b.name.lower(): b}
            for i, turn in enumerate(turns):
                speaker = by_name.get(
                    str(turn.get("speaker", "")).lower(),
                    a if i % 2 == 0 else b,  # fallback: alternate speakers
                )
                self._publish(
                    "dialogue", "say", actor=speaker,
                    target=b if speaker is a else a,
                    # where the exchange happened (both were there, locked) -- never a
                    # position read at settlement, after generation
                    location_id=plan.location,
                    text=str(turn.get("text", "")), minute=init + i,  # stagger, stamped at initiation
                )
            if confrontation is not None:  # the rumor's endpoint: publish the verdict
                outcome = "admitted it" if confrontation["outcome"] == "admitted" else "denied it"
                rumor = self.decisions.rumors.rumors.get(confrontation.get("rumor_id", ""))
                rumor_text = rumor.versions[-1].text if rumor and rumor.versions else ""
                self._publish(
                    "action", "confronted", actor=a, target=b,
                    location_id=a.state.location, text=outcome, minute=init,
                    detail=(texts.T("confronted_detail", rumor=rumor_text, who=b.id,
                                    outcome=texts.T("outcome_" + confrontation["outcome"]))
                            if rumor_text else
                            texts.T("confronted_detail_bare", who=b.id,
                                    outcome=texts.T("outcome_" + confrontation["outcome"]))),
                )
            if milestone is not None:  # a friendship crossed a stage boundary -> a visible beat
                self._publish_milestone(a, b, milestone, minute=init)
            for ev in romance_events:  # a confession that just resolved (accepted -> dating, or turned down)
                self._publish_romance(ev, minute=init)
            for beat in beats:         # read off the lines: a promise made, a walk-out
                if beat["verb"] in WORK_VERBS:
                    self._work_beats([beat], minute=init + len(turns))
                    continue
                self._publish("action", beat["verb"], actor=self.world.agents.get(beat["actor"]),
                              target=self.world.agents.get(beat["target"]),
                              location_id=beat.get("location", ""), minute=init + len(turns))
                if beat["verb"] == "promise_made":   # both get a tick at the appointed time
                    self.scheduler.schedule(beat["actor"], beat["at"])
                    self.scheduler.schedule(beat["target"], beat["at"])
            # Did it settle anything at stake? One structured judgement, in the
            # background (this settlement must never wait); the rules apply it.
            if plan.matters and len(turns) >= 2:
                self._spawn(self._judge_task(plan, init + len(turns) + 1))
        # Narrative duration: the exchange occupies ``init .. init+duration`` in sim
        # time regardless of how long generation took. Unlock and reschedule both;
        # if that window is already in the past, they decide again immediately.
        a.state.busy_until = init + duration
        b.state.busy_until = init + duration
        # Generation latency froze both for longer than the talk itself lasted; a doing
        # planned in that frozen stretch is deferred, not failed (agents/dayplan.py).
        if self.now > init + duration:
            for x in (a, b):
                self.action_stats["deferred"] = (self.action_stats.get("deferred", 0)
                                                 + dayplan_mod.defer_actions(x, init + duration, self.now))
        self.scheduler.schedule(a.id, max(self.now, a.state.busy_until))
        self.scheduler.schedule(b.id, max(self.now, b.state.busy_until))

    async def _judge_task(self, plan, minute: int) -> None:
        try:
            outcome = await asyncio.wait_for(self.decisions.judge_talk(plan, self.world), timeout=90)
        except builders.RosterNotLoadedError:
            raise
        except Exception as err:
            print(f"[talk] outcome skipped for {plan.a.id}/{plan.b.id} ({err!r})", flush=True)
            return
        if outcome is not None:
            self._apply_talk_outcome(plan, outcome, minute)

    def _apply_talk_outcome(self, plan, outcome: dict, minute: int) -> None:
        """A talk that settled or broke down on something at stake: both sides know it
        (a fact and a memory each), the town sees a beat, and a wish whose whole point
        was to talk it out is done (settled) or set back (broke down)."""
        owner = self.world.agents.get(outcome["owner"])
        other = plan.b if owner is plan.a else plan.a
        if owner is None:
            return
        verb = "talk_settled" if outcome["result"] == "settled" else "talk_broke_down"
        title = outcome["title"]
        # The matter's wording is the owner's own (a wish, a chapter): only they
        # carry it; the other side knows that something on the owner's mind was
        # settled or broke down between them.
        for x, y, side in ((owner, other, ""), (other, owner, "_other")):
            self.record_fact(facts_mod.make(
                "talk", x.id, texts.T("fact_" + verb + side, title=title, other=y.id), minute, y.id,
                f"{verb}:{plan.init_minute}", meta={"matter": outcome["kind"], "ref": outcome["ref"] if not side else ""}))
            x.memory.add(MemoryItem(minute=minute, importance=6, kind="conversation",
                                    tags=[f"goal:{outcome['ref']}"] if not side else [],
                                    text=texts.T(verb + side + "_note", title=title, other=y.id)))
        # Content-free public beat, like a wish's: that something was settled is
        # visible, what it was is the two people's own (the ledger keeps it).
        self._publish("action", verb, actor=owner, target=other, location_id=plan.location, minute=minute)
        if outcome["kind"] != "wish":
            return
        wish = next((w for w in owner.wishes if w.id == outcome["ref"] and w.status == "active"), None)
        if wish is None:
            return
        if verb == "talk_settled" and outcome.get("talk_out"):
            self._close_wish(owner, wish, "completed", texts.T("wish_talked_out", other=other.id))
            self.decisions.talk_stats["wish_completed"] += 1
        elif verb == "talk_broke_down":
            wishes_mod.note_blocked(owner, wish, minute)
            self.decisions.talk_stats["wish_setback"] += 1

    async def _reflect_task(self, agent: Agent, at_minute: int) -> None:
        """Background reflection: generate insights/beliefs/new-secret,
        then publish them (stamped at ``at_minute``). Patient retry (task 3): reflection
        runs no_floor, so a whole-chain failure raises ``ProvidersExhausted``; rather
        than accept a canned mock, brew ``REFLECT_RETRY_WAIT_S`` and re-run the chain,
        up to ``REFLECT_RETRY_ROUNDS`` extra rounds. If every round is still exhausted,
        the reflection is SKIPPED this round -- no mock floor -- since a missed
        reflection simply recurs once weight re-accumulates. Always clears the per-agent
        in-flight guard."""
        insights: list[str] = []
        beliefs: list[dict] = []
        secret_born = False
        rounds = 1 + max(0, REFLECT_RETRY_ROUNDS)
        try:
            for attempt in range(rounds):
                try:
                    async with self._reflect_sem:
                        insights, beliefs, secret_born = await asyncio.wait_for(
                            self.decisions.reflect(agent, self.world, at_minute), timeout=REFLECT_TIMEOUT_S)
                    break  # a real, gate-passing reflection
                except (ProvidersExhausted, asyncio.TimeoutError):
                    if attempt < rounds - 1:
                        await asyncio.sleep(REFLECT_RETRY_WAIT_S)   # brew, then re-run the chain
                        continue
                    print(f"[reflect] chain exhausted after {rounds} rounds; skipping "
                          f"{agent.id}'s reflection this round (no canned floor)", flush=True)
                except builders.RosterNotLoadedError:
                    raise      # a bare gender gate is a programming error -- let it out
                except Exception:
                    break  # unexpected error -> no reflection this round, don't spin
        finally:
            self._reflecting.discard(agent.id)
        if secret_born:  # content-free beat: the town notes they're holding something back
            self._publish("reflection", "secret_born", actor=agent,
                          location_id=agent.state.location, minute=at_minute)
        for ins in insights:
            self._publish("reflection", "insight", actor=agent,
                          location_id=agent.state.location, text=ins, minute=at_minute)
        for be in beliefs:
            conf = be.get("confidence")
            detail = be["text"] + (f"  (confidence {int(conf * 100)}%)" if conf is not None else "")
            self._publish(
                "reflection", "belief", actor=agent,
                target=self.world.agents.get(be["subject_id"]),
                target_name=be["subject_name"],
                location_id=agent.state.location, text=be["text"], detail=detail, minute=at_minute,
            )

    # ---- wishes (see agents/wishes.py) --------------------------------------

    def set_run_seed(self, seed: str) -> None:
        """Bind the wish drive's deterministic dice to this run."""
        self.run_seed = seed or ""
        self.decisions.wish_run_seed = self.run_seed

    def _emit_wish_record(self, wish) -> None:
        if self.on_wish_record is None:
            return
        try:
            self.on_wish_record({
                "wish_id": wish.id, "owner": wish.owner, "scale": wish.scale,
                "status": wish.status, "title": wish.title, "statement": wish.statement,
                "motivation": wish.motivation, "chapter_id": wish.chapter_id, "born": wish.born,
                "created_on": wish.created_on, "ended_on": wish.ended_on,
                "expires_on": wish.expires_on or 0, "outcome_reason": wish.outcome_reason,
                "frustration_count": wish.frustration_count,
                "requirements": [r.to_dict() for r in wish.requirements],
                "provenance": list(wish.provenance),
            })
        except Exception as err:
            print(f"[wish] ledger hook failed: {err}", flush=True)

    def _emit_attempt_records(self, agent: Agent, day: int, trigger: str, rows: list) -> None:
        """Hand the generation ledger to the host (no-op headless). A row that cannot
        be queued is counted and dropped -- the attempt already happened, and losing
        its bookkeeping must never change what the resident ended up with."""
        if self.on_wish_attempt is None:
            return
        for row in rows:
            try:
                self.on_wish_attempt({**row, "agent_id": agent.id, "sim_day": day,
                                      "trigger": trigger})
            except Exception as err:
                self.wish_stats["attempt_ledger_failures"] += 1
                print(f"[wish] attempt ledger hook failed: {err!r}", flush=True)

    def _linked_wish(self, agent: Agent, chapter_id: str):
        """The wish (any status) whose pursuit chapter this is -- the marker that the
        chapter's title/goal are private text."""
        if not chapter_id:
            return None
        return next((w for w in agent.wishes if w.chapter_id == chapter_id), None)

    def _progress_wishes(self, ev: Event) -> None:
        """Bus subscriber: a real event is the ONLY thing that advances an
        event-kind requirement. Terminals are queued, never handled in-line."""
        for agent in self.world.agents.values():
            for wish in agent.wishes:
                if wish.status != "active":
                    continue
                if wishes_mod.update_from_event(wish, agent, ev):
                    if wishes_mod.outcome(wish, ev.minute // DAY_MIN + 1) is not None:
                        self._queue_wish_terminal(agent, wish)

    def _queue_wish_terminal(self, agent: Agent, wish) -> None:
        key = (agent.id, wish.id)
        if key not in self._wish_terminals:
            self._wish_terminals.append(key)

    def drain_wish_terminals(self) -> None:
        """Settle every wish that reached an outcome, outside the publish path."""
        while self._wish_terminals:
            aid, wid = self._wish_terminals.pop(0)
            agent = self.world.agents.get(aid)
            wish = next((w for w in agent.wishes if w.id == wid), None) if agent else None
            if wish is None or wish.status != "active":
                continue
            result = wishes_mod.outcome(wish, self.now // DAY_MIN + 1)
            if result is None:
                continue
            self._close_wish(agent, wish, *result)

    def _settle_wishes(self) -> None:
        """Daily: sample state-derived requirements, judge completion/expiry, then
        weigh abandonment. All pure rules -- no LLM call originates here."""
        day = self._last_day + 1
        for agent in self.world.agents.values():
            for wish in list(agent.wishes):
                if wish.status != "active":
                    continue
                wishes_mod.update_from_state(wish, agent)
                result = wishes_mod.outcome(wish, day)      # completion beats expiry
                if result is not None:
                    self._close_wish(agent, wish, *result, day=day)
                elif wishes_mod.should_abandon(agent, wish, day):
                    self._close_wish(agent, wish, "abandoned",
                                     "the repeated obstacles outweighed how much it was still worth",
                                     day=day)

    def _close_wish(self, agent: Agent, wish, status: str, reason: str, day: int | None = None) -> None:
        """A wish ends. A *major* wish runs the phase-1 closure pipeline (biography,
        down-weighting, interlude) for all three outcomes -- this is the first
        automatic source of a failed/abandoned closure. A *minor* wish is a smaller
        beat: one event and one ordinary memory, no biography, no chapter change."""
        day = self.now // DAY_MIN + 1 if day is None else day
        if not wishes_mod.finish(wish, status, day, reason):
            return
        self.wish_stats[status] = self.wish_stats.get(status, 0) + 1
        mood_mod.nudge(agent, pacing.MOOD_WISH.get(status, 0.0), texts.T(f"note_wish_{status}"))
        self._emit_wish_record(wish)
        self.record_fact(facts_mod.wish_fact(agent.id, wish, status, self.now))
        # Content-free public beat: the outcome is visible, the intention is not.
        self._publish("system", "wish_closed", actor=agent,
                      location_id=agent.state.location, text=status)
        if wish.scale != "major":
            agent.memory.add(MemoryItem(
                minute=self.now, importance=3, kind="reflection",
                text=wishes_mod.minor_close_text(status),
                tags=[f"goal:{wish.id}"]))
            self._event_snapshot("wish_closed")
            return
        closing = False
        if agent.chapter is not None and agent.chapter.chapter_type == "pursuit" \
                and agent.chapter.id == wish.chapter_id:
            closing = self.request_chapter_close(agent, status, "wish", reason)
        if not closing:
            self._event_snapshot("wish_closed")   # no chapter beat follows this ending

    def seed_wish(self, agent: Agent, clean: dict, day: int | None = None, born: str = "seeded"):
        """Install a validated wish. A major wish opens its pursuit chapter through
        the ordinary phase-1 machinery. Shared by God Mode (``born="seeded"``) and
        phase 2b generation (``born="grown"``) so both take exactly one path in."""
        day = self.now // DAY_MIN + 1 if day is None else day
        wish = wishes_mod.install(agent, clean, day)
        wish.born = born
        if wish.scale == "major":
            chapter = chapters_mod.make_pursuit(wish.statement, wish.title, clean["narrative"], day)
            chapter.related_goal_id = wish.id
            chapters_mod.start_pursuit(agent, chapter)
            wish.chapter_id = chapter.id
            self._emit_chapter_record(agent, chapter=chapter)
            # Neutral text: the chapter's own title is the wish's private wording.
            self._publish("system", "chapter_started", actor=agent,
                          location_id=agent.state.location, text=PRIVATE_CHAPTER_TITLE)
        if born == "seeded":
            self.wish_stats["seeded"] += 1
            self._emit_wish_record(wish)
            self._publish("system", "wish_seeded", actor=agent, location_id=agent.state.location,
                          text=wish.scale)   # scale only -- never the wish's own words
        return wish

    # ---- life chapters: the closure pipeline (see agents/chapters.py) --------

    def request_chapter_close(self, agent: Agent, outcome: str, trigger: str, reason: str = "") -> bool:
        """Signal entry point (landmark done / transition / secret resolved / God Mode):
        if the agent is in a pursuit and no closure is in flight, launch the pipeline
        in the background. Returns True if a closure was launched."""
        if agent.chapter is None or agent.chapter.chapter_type != "pursuit" or agent.id in self._closing:
            return False
        self._closing.add(agent.id)
        self._spawn(self._closure_task(agent, outcome, trigger, reason))
        return True

    async def _closure_task(self, agent: Agent, outcome: str, trigger: str, reason: str) -> None:
        try:
            await self._close_chapter_locked(agent, outcome, trigger, reason)
        finally:
            self._closing.discard(agent.id)

    async def close_chapter(self, agent: Agent, outcome: str, trigger: str = "manual",
                            reason: str = "", ended_minute: int | None = None,
                            aftermath_window: tuple[int, int] | None = None,
                            forbid_terms: tuple[str, ...] = (),
                            ) -> chapters_mod.ChapterRecord | None:
        """Awaitable form (God Mode endpoint, backfill, tests): run the whole pipeline
        now and return the history record (None if there was no pursuit to close or
        one is already closing). ``ended_minute``: when the matter really ended, for a
        retroactive closure (the model is told the true span, never the stale one);
        ``aftermath_window`` / ``forbid_terms``: see chapters.closure_material."""
        if agent.chapter is None or agent.chapter.chapter_type != "pursuit" or agent.id in self._closing:
            return None
        self._closing.add(agent.id)
        try:
            return await self._close_chapter_locked(agent, outcome, trigger, reason, ended_minute,
                                                    aftermath_window, forbid_terms)
        finally:
            self._closing.discard(agent.id)

    async def _close_chapter_locked(self, agent: Agent, outcome: str, trigger: str,
                                    reason: str, ended_minute: int | None = None,
                                    aftermath_window: tuple[int, int] | None = None,
                                    forbid_terms: tuple[str, ...] = (),
                                    ) -> chapters_mod.ChapterRecord | None:
        """The pipeline: rule-assembled material -> ONE smart-tier reflection (bounded;
        any failure falls back to the template line) -> the atomic rule-layer state
        change -> the ``chapter_closed`` beat. The apply step runs in a ``finally`` so
        a wedged or failed model can never leave the chapter half-closed."""
        at = self.now
        chapter = agent.chapter
        material = chapters_mod.closure_material(agent, self.world, chapter, at, ended_minute,
                                                 aftermath_window, forbid_terms)
        # What closed it, and what is on the record: a closure must never contradict the
        # thing that just happened (Era 3, Day 70: Xue quit her job, and the line said she
        # had stopped pushing herself to decide).
        material.update(chapters_mod.closure_facts(agent, self.world, chapter, at, reason))
        out: dict | None = None
        bare_roster = False
        try:
            out = await asyncio.wait_for(
                self.decisions.closure_reflection(agent, self.world, material, outcome),
                timeout=CLOSURE_TIMEOUT_S)
        except builders.RosterNotLoadedError:
            # A bare gender gate is a programming error, not a slow model: let it out,
            # and do NOT let the finally close the chapter on a template line first --
            # that would bury the bug under a completed closure.
            bare_roster = True
            raise
        except Exception as err:
            print(f"[chapter] closure reflection unavailable for {agent.id} ({err!r}); template line", flush=True)
            out = None
        finally:
            if bare_roster:
                pass       # leave the chapter untouched; the exception is propagating
            elif out is not None:
                line, residue, refs, source = (out["biography_line"], out["emotional_residue"],
                                               out["memory_refs"], "llm")
            else:
                line, residue, refs, source = (chapters_mod.template_biography(agent, chapter, outcome),
                                               "", [], "template")
            if not bare_roster:
                record = chapters_mod.apply_closure(
                    agent, self.world, outcome, line, residue, refs, at,
                    trigger=trigger, biography_source=source)
        if record is None:
            return None
        self.chapter_stats["closed"] += 1
        self.chapter_stats[source] += 1
        # A wish-linked chapter carries the owner's PRIVATE wording in its title and
        # goal, so the public beat names neither -- only the outcome. The biography
        # line itself stays public: it is the owner's own account (phase-1 rule).
        linked = self._linked_wish(agent, chapter.id)
        title = record.chapter.get("title", "")
        detail = (f"{record.outcome} · a private chapter" if linked is not None
                  else f"{record.outcome} · {title}" + (f" · {reason}" if reason else ""))
        self._publish(
            "system", "chapter_closed", actor=agent, location_id=agent.state.location,
            text=record.biography_line, minute=at, detail=detail,
        )
        # The chapter may have been closed by something other than the wish itself
        # (a landmark, a transition, God Mode). The linked wish settles with it --
        # ``finish`` first, so this can never bounce back into a second closure.
        if linked is not None and linked.status == "active":
            wishes_mod.finish(linked, record.outcome, record.ended_on,
                              reason or f"the linked chapter closed via {trigger}")
            self.wish_stats[record.outcome] = self.wish_stats.get(record.outcome, 0) + 1
            mood_mod.nudge(agent, pacing.MOOD_WISH.get(record.outcome, 0.0),
                           texts.T(f"note_wish_{record.outcome}"))
            self._emit_wish_record(linked)
            self.record_fact(facts_mod.wish_fact(agent.id, linked, record.outcome, at))
            self._publish("system", "wish_closed", actor=agent,
                          location_id=agent.state.location, text=record.outcome, minute=at)
        if title and record.chapter.get("chapter_type") == "pursuit":
            self.record_fact(facts_mod.make(
                "chapter_closed", agent.id, texts.T(f"fact_chapter_{record.outcome}", title=title), at,
                source=f"chapter:{chapter.id}", meta={"title": title, "outcome": record.outcome}))
        self._emit_chapter_record(agent, record=record)
        self._emit_chapter_record(agent, chapter=agent.chapter)   # the interlude, ledger only
        self._event_snapshot("chapter_closed")   # after the ledger: the page is fully turned
        return record

    def _advance_chapters(self) -> None:
        """Daily: a spent interlude gives way. Phase 2b asks first whether a wish
        grows out of this resident's own material -- that attempt runs in the
        background and, if it succeeds, opens a pursuit instead. The interlude is
        held (not lapsed) while the attempt is in flight, so the resident is never in
        an undefined state and the attempt cannot fire twice."""
        day = self._last_day + 1                    # the sim day that just began (1-based)
        for agent in self.world.agents.values():
            if not chapters_mod.interlude_lapsed(agent, day):
                continue
            if agent.id not in self._growing and self._may_attempt_generation(agent, day):
                residue = agent.chapter.emotional_residue if agent.chapter else ""
                self._growing.add(agent.id)
                agent.wish_last_attempt_day = day
                self._spawn(self._grow_wish_task(agent, day, residue, lapse_on_failure=True))
                continue
            self._lapse_interlude(agent, day)

    def _lapse_interlude(self, agent: Agent, day: int) -> None:
        new = chapters_mod.end_interlude(agent, day)
        if new is not None:
            self._publish("system", "chapter_started", actor=agent,
                          location_id=agent.state.location, text=new.title, detail=new.narrative)
            self._emit_chapter_record(agent, chapter=new)
            self._event_snapshot("chapter_started")

    # ---- wish generation (phase 2b) -----------------------------------------

    def _active_majors_town_wide(self) -> int:
        return sum(len(wishes_mod.active_wishes(a, "major")) for a in self.world.agents.values())

    def _may_attempt_generation(self, agent: Agent, day: int) -> bool:
        """The environment's pressure valve: the more major wishes the town already
        carries, the less likely anyone starts another. Deterministic per
        (run, agent, day) so a restart replays the same decision."""
        if wishes_mod.capacity_left(agent, "major") <= 0 and wishes_mod.capacity_left(agent, "minor") <= 0:
            return False
        p = wishes_mod.generation_probability(self._active_majors_town_wide())
        seed = hashlib.sha256(f"wish-gen|{self.run_seed}|{agent.id}|{day}".encode()).hexdigest()
        return int(seed[:8], 16) / 0xFFFFFFFF < p

    def _roll_wish_generation(self) -> None:
        """The slower path: a resident living ordinary days gets an occasional chance
        for something to surface, no more often than every GENERATION_ORDINARY_EVERY
        days and subject to the same valve."""
        day = self._last_day + 1
        for agent in self.world.agents.values():
            if agent.id in self._growing or chapters_mod.chapter_type(agent) != "ordinary":
                continue
            if day - agent.wish_last_attempt_day < wishes_mod.GENERATION_ORDINARY_EVERY:
                continue
            if not self._may_attempt_generation(agent, day):
                continue
            agent.wish_last_attempt_day = day
            self._growing.add(agent.id)
            self._spawn(self._grow_wish_task(agent, day, "", lapse_on_failure=False))

    async def _grow_wish_task(self, agent: Agent, day: int, residue: str,
                              lapse_on_failure: bool) -> None:
        """Run the generation reflection and, if a wish survives all three gates,
        let it into the world immediately -- no queue, no confirmation. Every attempt
        is written to the generation ledger, including the ones that came to nothing."""
        trigger = "interlude_end" if lapse_on_failure else "ordinary_cadence"
        rows: list[dict] = []
        try:
            clean, outcome = await self.decisions.grow_wish(agent, self.world, day, residue,
                                                            attempts=rows)
            self.wish_stats[f"gen_{outcome}"] = self.wish_stats.get(f"gen_{outcome}", 0) + 1
            if clean is not None:
                wish = self._install_grown_wish(agent, clean, day)
                if rows:
                    rows[-1]["wish_id"] = wish.id     # the attempt that actually landed
                return
        except Exception as err:
            self.wish_stats["gen_failed"] = self.wish_stats.get("gen_failed", 0) + 1
            print(f"[wish] generation errored for {agent.id}: {err!r}", flush=True)
        finally:
            self._emit_attempt_records(agent, day, trigger, rows)
            self._growing.discard(agent.id)
        if lapse_on_failure:
            self._lapse_interlude(agent, day)      # nothing grew -> plain ordinary days

    def _install_grown_wish(self, agent: Agent, clean: dict, day: int):
        wish = self.seed_wish(agent, clean, day, born="grown")
        wish.embedding = list(clean.get("embedding") or [])
        self.wish_stats["grown"] = self.wish_stats.get("grown", 0) + 1
        self._emit_wish_record(wish)
        self._publish("system", "wish_born", actor=agent, location_id=agent.state.location,
                      text=wish.scale)          # scale only -- the wish itself stays private
        print(f"[wish] {agent.id} grew a {wish.scale} wish: \"{wish.title}\" "
              f"({len(wish.provenance)} memories cited)", flush=True)
        # A major wish's pursuit chapter_started shares this minute -- one write.
        self._event_snapshot("wish_born")
        return wish

    def _emit_chapter_record(self, agent: Agent, chapter: chapters_mod.Chapter | None = None,
                             record: chapters_mod.ChapterRecord | None = None) -> None:
        """Hand a chapter-ledger row to the host (no-op headless)."""
        if self.on_chapter_record is None:
            return
        if record is not None:
            ch = record.chapter
            row = {**{k: ch.get(k, "") for k in ("title", "narrative", "goal", "related_landmark_id")},
                   "chapter_id": ch.get("id", ""), "agent_id": agent.id,
                   "chapter_type": ch.get("chapter_type", "pursuit"),
                   "related_goal_id": ch.get("related_goal_id") or "",
                   "started_on": int(ch.get("started_on", 0)), "ended_on": record.ended_on,
                   "outcome": record.outcome, "biography_line": record.biography_line,
                   "emotional_residue": record.emotional_residue, "trigger": record.trigger,
                   "memory_refs": list(record.memory_refs)}
        elif chapter is not None:
            row = {"chapter_id": chapter.id, "agent_id": agent.id, "chapter_type": chapter.chapter_type,
                   "title": chapter.title, "narrative": chapter.narrative, "goal": chapter.goal,
                   "related_goal_id": chapter.related_goal_id or "",
                   "related_landmark_id": chapter.related_landmark_id,
                   "started_on": chapter.started_on, "ended_on": 0, "outcome": "",
                   "biography_line": "", "emotional_residue": chapter.emotional_residue,
                   "trigger": "", "memory_refs": []}
        else:
            return
        try:
            self.on_chapter_record(row)
        except Exception as err:
            print(f"[chapter] ledger hook failed: {err}", flush=True)

    async def drain(self, end_minute: int) -> None:
        """Headless helper (run_day): settle every in-flight dialogue/reflection and
        process any decisions they reschedule, until nothing is pending and the
        scheduler is exhausted to ``end_minute``. Lets a day's conversations fully
        play out even though generation is now backgrounded (the server never calls
        this -- it runs continuously and lets settlements arrive on their own)."""
        guard = 0
        while self._tasks or (
            self.scheduler.peek_minute() is not None and self.scheduler.peek_minute() < end_minute
        ):
            if self._tasks:
                await asyncio.gather(*list(self._tasks), return_exceptions=True)
            await self.run_until(end_minute)
            guard += 1
            if guard > 10000:   # backstop against a pathological reschedule loop
                break

    def _accrue_copresence(self, agent: Agent, elapsed: int) -> None:
        """Credit the time this agent just spent co-located with other awake residents
        toward the romance spark (see decision._maybe_ignite). A soft proxy: cheap and
        good enough to surface pairs who are always around each other."""
        if elapsed <= 0 or agent.state.current_action == "sleep":
            return
        for other in self.world.agents.values():
            if (other.id != agent.id and other.state.location == agent.state.location
                    and other.state.current_action != "sleep"):
                cp = agent.state.copresence
                cp[other.id] = cp.get(other.id, 0) + elapsed

    _LANDMARK_WORDS = ("installation", "mural", "artwork", "project", "sculpture",
                       "裝置", "壁畫", "作品", "計畫", "雕塑")

    def _resolve_landmark_worries(self, creator: Agent, landmark_text: str) -> int:
        """A finished landmark lays to rest the creator's worry about finishing it --
        a generic world-fact resolution (not an Aisi special-case). Matches an active
        secret that names the piece (installation/mural/...). Returns how many settled."""
        n = 0
        for s in self.decisions.secrets.active_secrets_of(creator.id):
            words = texts.word_set(s.text)
            if any(k in words for k in self._LANDMARK_WORDS):
                if self.decisions._resolve_secret(
                        creator, s, self.now,
                        texts.T("secret_landmark_done", owner=texts.display_name(creator.id))):
                    n += 1
        return n

    def _publish_romance(self, ev: dict, minute: int | None = None) -> None:
        """A public beat of the heart: dating / rejection / partnership / an ending /
        a talking-out. (A crush stays private -- it plants a secret, never a chronicle
        line.) A new couple also lands on whoever else had feelings for either."""
        a = self.world.agents.get(ev["a"])
        b = self.world.agents.get(ev["b"])
        self._publish("system", ev["verb"], actor=a, target=b,
                      location_id=ev.get("location") or (a.state.location if a else ""), minute=minute)
        if ev["verb"] == "romance_dating" and a is not None and b is not None:
            for x, loved in bonds_mod.jealousy(self.world, a, b, self.now if minute is None else minute):
                self._publish("system", "jealous", actor=x, target=loved,
                              location_id=x.state.location, minute=minute)

    def _publish_milestone(self, a: Agent, b: Agent, m: dict, minute: int | None = None) -> None:
        """A relationship stage-change: one chronicle beat + a memory for each side.
        ``text`` is the stage reached (up) or 'distant' (a conflict-driven drop); the
        frontend renders both languages. ``detail`` carries the current friendship
        both ways so the expanded row shows where they stand."""
        m_at = self.now if minute is None else minute
        stage = m["stage"] if m["up"] else "distant"
        detail = f"{{agent:{a.id}}} ↔ {{agent:{b.id}}} · {m['fa']} / {m['fb']}"
        self._publish("system", "milestone", actor=a, target=b,
                      location_id=a.state.location, text=stage, detail=detail, minute=minute)
        note = "grew_closer" if m["up"] else "drifted_apart"
        a.memory.add(MemoryItem(minute=m_at, importance=4, kind="reflection",
                                text=texts.T(note, other=b.id)))
        b.memory.add(MemoryItem(minute=m_at, importance=4, kind="reflection",
                                text=texts.T(note, other=a.id)))

    def _interrupt_colocated(self, mover: Agent) -> None:
        """Arrival interrupt: others at the destination may react now."""
        for other in self.world.agents.values():
            if (
                other.id != mover.id
                and other.state.location == mover.state.location
                and other.state.current_action not in ("sleep",)
                and other.state.busy_until <= self.now
            ):
                self.scheduler.schedule(other.id, self.now + 1)
