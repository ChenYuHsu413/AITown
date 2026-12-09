"""The fact ledger: what has already happened, on the record.

A wish that was completed, a chapter that closed, a couple that formed or ended, a
job quit, a work finished -- each becomes one *fact*: who, what kind, which day, one
sentence. The sentence is put together by rule from structured fields and, where the
thing had words of its own (a wish's title, a work's name), those words verbatim; no
model rewrites it.

Facts are what "the next step" is measured against. They ride into every prompt
where a resident decides what to do or say (``for_prompt``), and a proposed wish
that only repeats one is refused (``wish_collision`` + one model judgement in
decision.grow_wish).

A fact is a dict: id, day (1-based sim day), minute, kind, subject, other, text,
source ("wish:<id>" / "chapter:<id>" / "work:<id>" / "event:<verb>:<minute>"), meta.
``text`` is a predicate with no subject ("completed ...", "向…告白,兩人在一起了"), so
the same sentence reads after a name on a page and after "I" in a prompt.
"""

from __future__ import annotations

import re
import uuid
from typing import TYPE_CHECKING

from .. import pacing
from . import texts

if TYPE_CHECKING:
    from ..world.world import World

KINDS = (
    "wish_completed", "wish_failed", "wish_abandoned", "chapter_closed",
    "work_completed", "work_failed", "work_sold", "work_gifted", "shop_menu", "skill_learned",
    "relationship", "cohabit", "transition",
    "moved_in", "moved_out", "illness", "death", "new_life",
    "shop_opened", "shop_closed", "shop_taken",
)

# An event that is itself a fact: verb -> (kind, the actor's sentence, the target's).
EVENT_FACTS: dict[str, tuple[str, str, str]] = {
    "romance_dating": ("relationship", "fact_dating_a", "fact_dating_b"),
    "romance_rejected": ("relationship", "fact_rejected_a", "fact_rejected_b"),
    "romance_partners": ("relationship", "fact_partners", "fact_partners"),
    "proposal_waits": ("relationship", "fact_proposal_waits", ""),
    "broke_up": ("relationship", "fact_broke_up_a", "fact_broke_up_b"),
    "estranged": ("relationship", "fact_estranged", "fact_estranged"),
    "reconciled": ("relationship", "fact_reconciled", "fact_reconciled"),
    "moved_in": ("cohabit", "fact_cohabit_a", "fact_cohabit_b"),
    "moved_apart": ("cohabit", "fact_moved_apart", ""),
}
_MILESTONE = {"friend": "fact_became_friends", "close": "fact_became_close", "distant": "fact_drifted"}


def make(kind: str, subject: str, text: str, minute: int, other: str = "", source: str = "",
         meta: dict | None = None) -> dict:
    return {"id": uuid.uuid4().hex[:10], "day": minute // 1440 + 1, "minute": int(minute), "kind": kind,
            "subject": subject, "other": other or "", "text": text, "source": source, "meta": dict(meta or {})}


def from_event(ev) -> list[dict]:
    """The facts an event states (one per person it is a fact about)."""
    out: list[dict] = []
    source = f"event:{ev.verb}:{ev.minute}"
    if ev.verb == "milestone":
        key = _MILESTONE.get(ev.text)
        if key and ev.actor and ev.target:
            for me, other in ((ev.actor, ev.target), (ev.target, ev.actor)):
                out.append(make("relationship", me, texts.T(key, other=other), ev.minute, other, source))
        return out
    spec = EVENT_FACTS.get(ev.verb)
    if spec is None or not ev.actor:
        return out
    kind, mine, theirs = spec
    out.append(make(kind, ev.actor, texts.T(mine, other=ev.target, loc=ev.location), ev.minute, ev.target, source))
    if theirs and ev.target:
        out.append(make(kind, ev.target, texts.T(theirs, other=ev.actor, loc=ev.location), ev.minute,
                        ev.actor, source))
    return out


def wish_fact(owner: str, wish, status: str, minute: int) -> dict:
    """A wish that ended, in its owner's own title."""
    return make(f"wish_{status}", owner, texts.T(f"fact_wish_{status}", title=wish.title), minute,
                source=f"wish:{wish.id}",
                meta={"title": wish.title,
                      "requirements": sorted([r.kind, str(r.target)] for r in wish.requirements)})


def add(world: "World", fact: dict) -> bool:
    """Append unless the same thing is already on the record (same subject + source)."""
    if fact.get("source") and any(f["subject"] == fact["subject"] and f.get("source") == fact["source"]
                                  for f in world.facts):
        return False
    world.facts.append(fact)
    return True


def of(world: "World", agent_id: str, kinds: tuple = ()) -> list[dict]:
    return [f for f in world.facts if f["subject"] == agent_id and (not kinds or f["kind"] in kinds)]


_CHANGE_VERBS = ("romance_", "broke_up", "estranged", "reconciled", "moved_in", "moved_apart", "proposal_waits")


def tier(f: dict) -> int:
    """How much a fact shapes the person now: a bond changing shape, a life turning
    (0) before a talk settled or a change of circumstance (1) before a friendship
    growing (2) before the everyday record -- wishes, chapters, works (3)."""
    src = str(f.get("source", ""))
    if f["kind"] in ("cohabit", "death", "new_life") or (
            f["kind"] == "relationship" and any(src.startswith("event:" + v) for v in _CHANGE_VERBS)):
        return 0
    if f["kind"] in ("transition", "talk", "illness", "moved_out", "moved_in", "shop_closed"):
        return 1
    if f["kind"] == "relationship":
        return 2
    return 3


def _topic(f: dict) -> str:
    """What a fact is about, for "one slot per topic": its quoted words if it has any."""
    m = re.search(r"「([^」]+)」|\"([^\"]+)\"", f["text"])
    return (m.group(1) or m.group(2)) if m else f["text"]


def same_topic(a: str, b: str, names: tuple = ()) -> bool:
    """Two things done are one topic when, with people's names taken out, they share
    a three-character run of Chinese (感測器, 紅外線, 去市集) -- or, in English, most
    of their words."""
    for n in names:
        if n:
            a, b = a.replace(n, " "), b.replace(n, " ")
    grams = lambda s: {s[i:i + 3] for i in range(len(s) - 2)
                       if all("\u4e00" <= ch <= "\u9fff" for ch in s[i:i + 3])}
    if grams(a) & grams(b):
        return True
    return similarity(a, b) >= pacing.FACT_TOPIC_SIMILARITY


def for_prompt(world: "World", agent_id: str, about: tuple = (), cap: int | None = None) -> list[str]:
    """This resident's settled facts for a prompt, in the first person, capped.
    Changes to a bond come before everyday interactions; anything about ``about``
    (the person they are talking to) is kept ahead of the cut; one slot per topic --
    a person's bond is told once (its latest shape), and facts whose words largely
    overlap one already picked are left out, so a run of backfilled "we went through
    the sensor data together" cannot pin a couple's talk to the sensor. Names stay
    ``{agent:id}`` placeholders for the caller to resolve, as with memories."""
    cap = pacing.FACTS_PROMPT_CAP if cap is None else cap
    mine = of(world, agent_id)
    ranked = sorted(mine, key=lambda f: (bool(about) and f.get("other") in about, -tier(f), f["minute"]),
                    reverse=True)
    picked: list[dict] = []
    people: set = set()
    names = tuple(texts.display_name(i) for i in list(world.agents) + list(getattr(world, "gone", {}) or {}))
    for f in ranked:
        if len(picked) >= cap:
            break
        if f["kind"] in ("relationship", "cohabit") and f.get("other"):
            if f["other"] in people:
                continue
            people.add(f["other"])
        elif any(same_topic(_topic(f), _topic(p), names)
                 for p in picked if p["kind"] not in ("relationship", "cohabit")):
            continue
        picked.append(f)
    picked.sort(key=lambda f: (min(tier(f), 1), f["minute"]))
    return [texts.T("fact_line", day=f["day"], text=f["text"]) for f in picked]


# ---- the "already established" wish gate ----------------------------------------

def _bigrams(s: str) -> set[str]:
    return set(texts.cjk_bigrams(s)) | {w for w in texts.word_set(s) if len(w) > 2}


def similarity(a: str, b: str) -> float:
    x, y = _bigrams(a), _bigrams(b)
    return len(x & y) / len(x | y) if x and y else 0.0


def wish_collision(world: "World", agent_id: str, title: str, statement: str,
                   requirements: list) -> tuple[dict | None, float]:
    """The completed thing a proposed wish most resembles, and how strongly (0..1).
    Structural: the same doings (requirement kind + target) as a wish already
    completed, or wording that largely overlaps a completed wish / finished work."""
    def field(r, k):
        return r.get(k) if isinstance(r, dict) else getattr(r, k, "")
    sig = sorted([str(field(r, "kind")), str(field(r, "target"))] for r in requirements or [])
    best, score = None, 0.0
    for f in of(world, agent_id, ("wish_completed", "work_completed", "skill_learned")):
        done = str((f.get("meta") or {}).get("title") or f["text"])
        s = max(similarity(title, done), similarity(statement, done))
        if sig and (f.get("meta") or {}).get("requirements") == sig:
            s = max(s, 0.5 + s / 2)
        if s > score:
            best, score = f, s
    return best, round(score, 3)
