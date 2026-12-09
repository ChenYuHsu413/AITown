"""Integration test: headless multi-day mock run with a chapter closure.

    python -m unittest tests.test_closure_integration -v

Verifies the event flow chapter_closed -> interlude behaviour -> chapter_started,
the natural landmark_done trigger, and measures the acceptance metric (F): how often
Aisi's dialogue context mentions the installation before vs after closure, and
that her biography surfaces when she is at the park.
"""

from __future__ import annotations

import asyncio
import os
import re
import unittest

os.environ["AI_TOWN_LIVE"] = "0"
os.environ["AI_TOWN_LANG"] = "en"
os.environ["AI_TOWN_DB_URL"] = ""

from backend.app.agents import chapters as chapters_mod
from backend.app.agents.decision import DecisionEngine
from backend.app.llm.factory import build_router
from backend.app.simulation.engine import DAY_MIN, SimulationEngine
from backend.app.world.world import World
from data.seed import build_agents, build_locations, seed_secrets


def make_engine():
    router = build_router(live=False)
    world = World(build_locations(), build_agents())
    engine = SimulationEngine(world, DecisionEngine(router))
    seed_secrets(engine.decisions.secrets)
    return world, engine


class PromptProbe:
    """Records every dialogue prompt Aisi takes part in (what the model can see)."""
    def __init__(self, engine, agent_id="aisi"):
        self.engine, self.agent_id = engine, agent_id
        self.prompts: list[tuple[int, str, str]] = []   # (minute, location, user prompt text)
        orig = engine.decisions.start_conversation

        async def wrapped(a, b, world, now, **kw):
            plan = await orig(a, b, world, now, **kw)
            if agent_id in (a.id, b.id):
                self.prompts.append((now, a.state.location, plan.preview(agent_id)))
            return plan
        engine.decisions.start_conversation = wrapped


async def run_days(engine, start_minute, days):
    engine.bootstrap(start_minute) if engine.scheduler.peek_minute() is None else None
    end = start_minute + days * DAY_MIN
    await engine.run_until(end)
    await engine.drain(end)
    return end


class ClosureFlow(unittest.TestCase):

    def test_manual_close_then_interlude_then_started(self):
        world, engine = make_engine()
        aisi = world.agents["aisi"]
        probe = PromptProbe(engine)

        async def scenario():
            engine.bootstrap(6 * 60)
            # Day 1-3: the pursuit is live.
            await engine.run_until(3 * DAY_MIN)
            await engine.drain(3 * DAY_MIN)
            before = list(probe.prompts)
            # Manual trigger (God Mode path) at the start of day 4 -- unless the
            # landmark already finished and closed it naturally.
            if aisi.chapter.chapter_type == "pursuit":
                rec = await engine.close_chapter(aisi, "completed", trigger="manual", reason="test")
                self.assertIsNotNone(rec)
            close_minute = engine.now
            until = aisi.chapter.until_day
            # Run through the interlude and 2 more days.
            days = (until - (close_minute // DAY_MIN + 1)) + 2
            end = (close_minute // DAY_MIN + 1 + days) * DAY_MIN
            await engine.run_until(end)
            await engine.drain(end)
            after = [p for p in probe.prompts if p[0] > close_minute]
            return before, after, close_minute

        before, after, close_minute = asyncio.run(scenario())

        verbs = [(e.minute, e.verb, e.actor) for e in engine.bus.events if e.verb in ("chapter_closed", "chapter_started")]
        closed = [v for v in verbs if v[1] == "chapter_closed" and v[2] == "aisi"]
        started = [v for v in verbs if v[1] == "chapter_started" and v[2] == "aisi"]
        # The interlude ends and a chapter opens after the close. With the zh-native
        # era's tempo (2-4 day interludes, a 3-day ordinary cadence) a grown wish can
        # open a second one inside this window -- and that wish may itself end (and
        # close its chapter) before the window does: phase 2b's business. Phase 1's
        # contract is one closure, then the interlude, then a new chapter.
        self.assertGreaterEqual(len(started), 1, verbs)
        self.assertEqual(len([c for c in closed if c[0] < started[0][0]]), 1, verbs)
        self.assertLess(closed[0][0], started[0][0])
        # The interlude is over. WHICH chapter follows is phase 2b's business: if a
        # wish grew out of her material she is in a fresh pursuit, otherwise plain
        # ordinary days. Phase 1's contract is only that the interlude ends and a new
        # chapter opens.
        # (or that pursuit has already ended and she is in its own interlude)
        self.assertIn(aisi.chapter.chapter_type, ("ordinary", "pursuit", "interlude"))
        self.assertEqual(aisi.chapter_history[0].outcome, "completed")

        # interlude behaviour: at least one aimless drift decision during the interlude
        drifts = [t for t in engine.decisions.traces
                  if t.agent_id == "aisi" and "interlude" in t.decision.reason]
        first = [t for t in drifts if t.minute < started[0][0]]
        self.assertGreater(len(first), 0)
        self.assertTrue(all(closed[0][0] <= t.minute for t in first))
        # a drift after the new chapter opened belongs to a later closure's interlude
        self.assertTrue(all(t.minute >= closed[-1][0] for t in drifts if t.minute >= started[0][0]))

        # Acceptance metric (F): installation mentions in AISI'S OWN dialogue context.
        # Turn by turn, the probe records her seat only (plan.preview) -- her partner's
        # card and memories never enter her prompt. The scene lines (the place and what
        # stands there) are the setting, not her context, so they're left out.
        # Nor is the fact ledger's block ("Already settled in your life"): that is the
        # record that it HAPPENED, carried on purpose so nobody sets out to redo it --
        # the opposite of the live pursuit this metric watches fade.
        settled = re.compile(r"^- (day \d+: i |第\d+天:我)")

        def own_half(txt: str) -> str:
            return "\n".join(l for l in txt.lower().split("\n")
                             if not l.startswith(("scene:", "nearby:")) and not settled.match(l))

        def rate(ps):
            return (sum(1 for _, _, txt in ps if "installation" in own_half(txt)) / len(ps)) if ps else 0.0
        # "Before" = while the pursuit was actually live: the landmark can finish on its
        # own inside days 1-3, and a prompt after that natural close is not "before".
        before = [p for p in before if p[0] < closed[0][0]]
        r_before, r_after = rate(before), rate(after)
        # what surfaces after closure must be the biography (place/topic), not the old context
        after_at_park = [p for p in after if p[1] == "park"]
        after_elsewhere = [p for p in after if p[1] != "park"]
        bio = next(m.text for m in aisi.memory.items if m.kind == "biography")
        print(f"\n[metric] aisi dialogue prompts mentioning 'installation': "
              f"before {r_before:.0%} ({len(before)} prompts) -> after {r_after:.0%} ({len(after)} prompts); "
              f"after@park {rate(after_at_park):.0%} ({len(after_at_park)}), "
              f"after elsewhere {rate(after_elsewhere):.0%} ({len(after_elsewhere)})")
        self.assertGreater(len(before), 0)
        # While she is in the pursuit chapter the narrative is in her card every time.
        # It is not 100% of the window, because the landmark can finish on its own
        # partway through and close the chapter early -- which is the feature working,
        # not a miss. What matters is that it dominates before and vanishes after.
        self.assertGreaterEqual(r_before, 0.8)
        self.assertLess(r_after, r_before)
        for _, loc, txt in after_elsewhere:
            self.assertNotIn("installation", own_half(txt))  # away from the park: gone from HER context
        for _, loc, txt in after_at_park:
            self.assertIn(bio.lower(), own_half(txt))        # at the park: the biography surfaces
        if after_at_park:
            print(f"[metric] biography surfaced at the park: \"{bio}\"")

    def test_landmark_done_closes_naturally(self):
        world, engine = make_engine()
        aisi = world.agents["aisi"]

        async def scenario():
            engine.bootstrap(6 * 60)
            end = 8 * DAY_MIN
            await engine.run_until(end)
            await engine.drain(end)
        asyncio.run(scenario())
        lm = world.locations["park"].landmarks[0]
        self.assertEqual(lm["state"], "completed")
        self.assertTrue(lm.get("decoupled"))
        done = [e for e in engine.bus.events if e.verb == "landmark_done"]
        closed = [e for e in engine.bus.events if e.verb == "chapter_closed" and e.actor == "aisi"]
        self.assertEqual(len(done), 1)
        # A wish grown after the interlude may open (and end) a later pursuit inside
        # these 8 days; the landmark's own closure is the first one, and only one.
        self.assertGreaterEqual(len(closed), 1)
        self.assertEqual(closed[0].minute, done[0].minute)
        self.assertEqual(aisi.chapter_history[0].trigger, "landmark")
        # the worry-resolution hook fired in the same tick and must NOT double-close
        self.assertEqual(len([e for e in closed if e.minute == done[0].minute]), 1)
        self.assertEqual([h.trigger for h in aisi.chapter_history].count("landmark"), 1)
        calls = [c for c in engine.decisions.router.usage.calls
                 if c.task_type == "chapter_closure" and c.agent_id == "aisi"]
        self.assertEqual(len(calls), len(aisi.chapter_history))   # exactly one LLM call per closure
        # (Xixi's "ask Aisi" pursuit may close in the same run via the secret_resolved
        # signal when he confides in her -- a separate closure with its own single call.)
        for a in world.agents.values():
            n = sum(1 for c in engine.decisions.router.usage.calls
                    if c.task_type == "chapter_closure" and c.agent_id == a.id)
            self.assertEqual(n, len(a.chapter_history), a.id)


if __name__ == "__main__":
    unittest.main()
