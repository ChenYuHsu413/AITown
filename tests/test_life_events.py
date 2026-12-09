"""Irreversible things are rolled by rule (agents/life.py) -- station 1.

    python -m unittest tests.test_life_events -v
"""

from __future__ import annotations

import asyncio
import os
import unittest

os.environ["AI_TOWN_LIVE"] = "0"
os.environ["AI_TOWN_LANG"] = "en"
os.environ["AI_TOWN_DB_URL"] = ""

from backend.app import pacing
from backend.app.agents import life as life_mod
from backend.app.agents import romance as romance_mod
from backend.app.agents import transitions as transitions_mod
from backend.app.agents.decision import DecisionEngine
from backend.app.llm.factory import build_router
from backend.app.llm.prompts import builders
from backend.app.simulation import snapshot as snapshot_mod
from backend.app.simulation.engine import DAY_MIN, SimulationEngine
from backend.app.world.world import World
from data.seed import build_agents, build_locations, seed_secrets

NOW = 40 * DAY_MIN + 10 * 60          # day index 40, mid-morning


def make_world():
    world = World(build_locations(), build_agents())
    engine = SimulationEngine(world, DecisionEngine(build_router(live=False)))
    seed_secrets(engine.decisions.secrets)
    engine.bootstrap(6 * 60)
    return world, engine


def fond(a, b, romance=70.0, friendship=80.0, stage="crushing"):
    r = a.rel(b.id)
    r.romance, r.friendship, r.romance_stage = romance, friendship, stage
    return r


class Formula(unittest.TestCase):
    def test_probability_is_base_plus_days_plus_margin_capped(self):
        self.assertAlmostEqual(life_mod.chance(0, 0), 0.15)
        self.assertAlmostEqual(life_mod.chance(3, 0), 0.30)
        self.assertAlmostEqual(life_mod.chance(0, 20), 0.35)
        self.assertAlmostEqual(life_mod.chance(7, 0), 0.50)
        self.assertEqual(life_mod.chance(40, 100), pacing.LIFE_MAX_P)

    def test_the_dice_are_reproducible(self):
        w1, e1 = make_world()
        w2, e2 = make_world()
        for w in (w1, w2):
            fond(w.agents["oula"], w.agents["jiji"])
        t1 = life_mod.roll(w1.agents["oula"], w1, e1.decisions.secrets, NOW, "seed")[1]
        t2 = life_mod.roll(w2.agents["oula"], w2, e2.decisions.secrets, NOW, "seed")[1]
        self.assertEqual(t1, t2)
        self.assertTrue(t1)


class Confession(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()
        self.a, self.b = self.world.agents["jiji"], self.world.agents["azong"]

    def keys(self, agent):
        return [c.key for c in life_mod.candidates(agent, self.world, self.engine.decisions.secrets, NOW)]

    def test_eligible_only_past_both_thresholds(self):
        fond(self.a, self.b, romance=59, friendship=80)
        self.assertNotIn("confess:azong", self.keys(self.a))
        fond(self.a, self.b, romance=62, friendship=54)
        self.assertNotIn("confess:azong", self.keys(self.a))
        fond(self.a, self.b, romance=62, friendship=56)
        self.assertIn("confess:azong", self.keys(self.a))

    def test_cooldown_and_attachment_hold_it_back(self):
        fond(self.a, self.b)
        self.a.state.last_confess_day = NOW // DAY_MIN - 3
        self.assertNotIn("confess:azong", self.keys(self.a))
        self.a.state.last_confess_day = -100
        fond(self.a, self.world.agents["lengyue"], stage="dating")
        self.assertNotIn("confess:azong", self.keys(self.a))

    def test_a_crush_is_never_confided_to_the_one_it_is_about(self):
        d = self.engine.decisions
        for s in list(d.secrets.secrets_of("jiji")):
            d.secrets.resolve(s.id, NOW, "cleared for the test")
        self.a.rel("azong").romance = romance_mod.CRUSH + 1
        d._maybe_crush(self.a, self.b, NOW)
        crush = next(s for s in d.secrets.active_secrets_of("jiji") if romance_mod.is_crush_text(s.text))
        other = self.world.agents["lengyue"]
        for x in (self.b, other):
            self.a.rel(x.id).trust = 100
        told = {"azong": 0, "lengyue": 0}
        for i in range(300):
            for x in (self.b, other):
                if d._maybe_confide(self.a, x, NOW + i) is not None:
                    told[x.id] += 1
                    d.secrets.secrets[crush.id].confided_to.pop(x.id, None)
        self.assertEqual(told["azong"], 0)               # never to them -- that is the confession's job
        self.assertGreater(told["lengyue"], 0)           # to a friend, yes

    def test_a_couple_forming_lays_both_crush_secrets_to_rest(self):
        d = self.engine.decisions
        fond(self.a, self.b, romance=romance_mod.CRUSH + 1, stage="none")
        fond(self.b, self.a, romance=romance_mod.CRUSH + 1, stage="none")
        d._maybe_crush(self.a, self.b, NOW)
        self.b.rel("jiji").romance_stage = "none"
        d._maybe_crush(self.b, self.a, NOW)
        crushes = lambda who: [s for s in d.secrets.active_secrets_of(who) if romance_mod.is_crush_text(s.text)]
        self.assertTrue(crushes("jiji") and crushes("azong"))
        d._settle_confession(self.world, {"kind": "confess", "from": "jiji", "to": "azong", "accepted": True}, NOW)
        self.assertEqual(crushes("jiji") + crushes("azong"), [])

    def test_turned_down_by_them_waits_30_days_for_them_only(self):
        from backend.app.agents import facts as facts_mod
        fond(self.a, self.b)
        fond(self.a, self.world.agents["lengyue"])
        day = NOW // DAY_MIN
        self.world.facts.append(facts_mod.make(
            "relationship", "jiji", "x", (day - 20) * DAY_MIN, "azong", f"event:romance_rejected:{(day - 20) * DAY_MIN}"))
        keys = self.keys(self.a)
        self.assertNotIn("confess:azong", keys)          # 20 days after azong said no
        self.assertIn("confess:lengyue", keys)           # someone else: the ordinary 14-day cooldown only
        self.world.facts[-1]["minute"] = (day - 30) * DAY_MIN
        self.assertIn("confess:azong", self.keys(self.a))

    def test_waiting_raises_the_odds_and_is_forgotten_when_it_lapses(self):
        fond(self.a, self.b, romance=60)
        self.a.state.eligible_since = {"confess:azong": NOW // DAY_MIN - 5}
        _, table = life_mod.roll(self.a, self.world, self.engine.decisions.secrets, NOW, "s")
        row = next(r for r in table if r["key"] == "confess:azong")
        self.assertEqual(row["days_eligible"], 5)
        self.assertAlmostEqual(row["p"], 0.40)
        fond(self.a, self.b, romance=10)
        life_mod.roll(self.a, self.world, self.engine.decisions.secrets, NOW + DAY_MIN, "s")
        self.assertNotIn("confess:azong", self.a.state.eligible_since)

    def test_armed_they_go_looking_then_talk(self):
        d = self.engine.decisions
        d.arm_confession(self.a, self.b, NOW)
        self.assertEqual(self.a.state.pending_confession, "azong")
        self.a.state.location, self.b.state.location = "cafe", "market"
        self.a.state.current_action = self.b.state.current_action = "idle"
        dec = d._resume_heart(self.a, self.world, NOW)
        self.assertEqual((dec.action, dec.target_location, dec.narrative_verb), ("move", "market", "seek_out"))
        self.assertIsNone(d._resume_heart(self.a, self.world, NOW + 5))          # not again straight away
        self.b.state.location = "cafe"
        dec = d._resume_heart(self.a, self.world, NOW + 10)
        self.assertEqual((dec.action, dec.talk_partner), ("talk", "azong"))
        self.assertEqual(self.a.state.pending_confession, "azong")               # kept until it is said

    def test_the_answer_is_the_others_own_feelings(self):
        d = self.engine.decisions
        fond(self.a, self.b)
        self.a.state.pending_confession = "azong"
        self.b.rel("jiji").romance = romance_mod.ACCEPT_ROMANCE - 1
        self.assertFalse(d._heart_scene(self.a, self.b)["accepted"])
        self.b.rel("jiji").romance = romance_mod.ACCEPT_ROMANCE
        scene = d._heart_scene(self.a, self.b)
        self.assertTrue(scene["accepted"])
        fond(self.b, self.world.agents["oula"], stage="dating")                  # already with someone
        self.assertFalse(d._heart_scene(self.a, self.b)["accepted"])

    def test_the_one_sent_to_confess_is_not_told_they_are_not_ready(self):
        d = self.engine.decisions
        fond(self.a, self.b)
        self.a.rel("azong").romance_stage = self.b.rel("jiji").romance_stage = "crushing"
        self.a.state.pending_confession = "azong"
        self.a.state.location = self.b.state.location = "cafe"
        plan = asyncio.run(d.start_conversation(self.a, self.b, self.world, NOW))
        mine, theirs = plan.preview("jiji"), plan.preview("azong")
        self.assertIn("decided this is the moment to tell", mine)
        self.assertNotIn("not ready to say them out loud", mine)                  # the two lines must agree
        self.assertIn("not ready to say them out loud", theirs)                   # the other's crush stays private
        self.assertNotIn("decided this is the moment", theirs)

    def test_yes_makes_them_a_couple_and_writes_both_life_stories(self):
        d = self.engine.decisions
        fond(self.a, self.b)
        self.a.state.pending_confession = "azong"
        ev = d._settle_confession(self.world, {"kind": "confess", "from": "jiji", "to": "azong", "accepted": True}, NOW)
        self.assertEqual(ev["verb"], "romance_dating")
        self.assertEqual(self.a.rel("azong").romance_stage, "dating")
        self.assertEqual(self.b.rel("jiji").romance_stage, "dating")
        self.assertEqual(self.a.state.pending_confession, "")
        for x in (self.a, self.b):
            self.assertEqual(x.memory.items[-1].kind, "biography")

    def test_a_confession_overtaken_by_events_is_dropped(self):
        d = self.engine.decisions
        fond(self.a, self.b, stage="dating"); fond(self.b, self.a, stage="dating")
        self.b.state.pending_confession = "jiji"                                  # jiji got there first
        self.assertIsNone(d._heart_scene(self.a, self.b))
        self.assertEqual(self.b.state.pending_confession, "")


class Proposal(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()
        self.a, self.b = self.world.agents["jiji"], self.world.agents["azong"]
        for x, y in ((self.a, self.b), (self.b, self.a)):
            r = fond(x, y, romance=75, stage="dating")
            r.romance_stage_minute = NOW - (romance_mod.DATING_TO_PARTNER_DAYS + 1) * DAY_MIN

    def test_eligible_after_dating_long_enough(self):
        keys = [c.key for c in life_mod.candidates(self.a, self.world, self.engine.decisions.secrets, NOW)]
        self.assertIn("propose:azong", keys)
        self.a.rel("azong").romance_stage_minute = NOW - 5 * DAY_MIN
        self.assertEqual(life_mod.candidates(self.a, self.world, self.engine.decisions.secrets, NOW), [])

    def test_yes_and_not_yet(self):
        d = self.engine.decisions
        self.a.state.pending_proposal = "azong"
        self.b.rel("jiji").romance = 60
        scene = d._heart_scene(self.a, self.b)
        self.assertEqual((scene["kind"], scene["accepted"]), ("propose", False))
        ev = d._settle_proposal(self.world, scene, NOW)
        self.assertEqual(ev["verb"], "proposal_waits")
        self.assertEqual(self.a.rel("azong").romance_stage, "dating")            # nothing ended
        self.a.state.pending_proposal = "azong"
        self.b.rel("jiji").romance = 80
        ev = d._settle_proposal(self.world, d._heart_scene(self.a, self.b), NOW)
        self.assertEqual(ev["verb"], "romance_partners")
        self.assertEqual(self.b.rel("jiji").romance_stage, "partners")


class Minors(unittest.TestCase):
    """A minor is outside the romance line entirely."""

    def setUp(self):
        self.world, self.engine = make_world()
        self.kid, self.adult = self.world.agents["xixi"], self.world.agents["aisi"]
        self.kid.profile.age = 17
        self.adult.profile.age = 19

    def test_no_pair_with_a_minor_is_eligible(self):
        self.assertFalse(romance_mod.eligible_pair(self.kid, self.adult))
        self.assertFalse(romance_mod.eligible_pair(self.adult, self.kid))

    def test_a_minor_never_confesses_and_is_never_confessed_to(self):
        fond(self.kid, self.adult); fond(self.adult, self.kid)
        sec = self.engine.decisions.secrets
        self.assertEqual(life_mod.candidates(self.kid, self.world, sec, NOW), [])
        self.assertEqual(life_mod.candidates(self.adult, self.world, sec, NOW), [])

    def test_no_romance_grows_and_no_spark_lands(self):
        d = self.engine.decisions
        self.kid.rel("aisi").friendship = self.adult.rel("xixi").friendship = 90
        d._grow_romance(self.kid, self.adult, self.world, 0.95, True, NOW)
        self.assertEqual((self.kid.rel("aisi").romance, self.adult.rel("xixi").romance), (0.0, 0.0))
        self.kid.state.copresence["aisi"] = self.adult.state.copresence["xixi"] = 10 ** 6
        for day in range(60):
            d._maybe_ignite(self.kid, self.world, NOW + day * DAY_MIN)
            d._maybe_ignite(self.adult, self.world, NOW + day * DAY_MIN)
        self.assertEqual(self.kid.rel("aisi").romance, 0.0)
        self.assertEqual(self.adult.rel("xixi").romance, 0.0)

    def test_a_stale_confession_toward_a_minor_is_never_accepted(self):
        self.adult.state.pending_confession = "xixi"
        self.kid.rel("aisi").romance = 99
        self.assertFalse(self.engine.decisions._heart_scene(self.adult, self.kid)["accepted"])


class Transitions(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()
        self.xue = self.world.agents["xue"]
        self.sec = self.engine.decisions.secrets

    def test_maturity_is_built_from_state_and_xue_ripens_with_time(self):
        quit_ = transitions_mod.REGISTRY["quit_job"]
        early, _ = transitions_mod.maturity_of(quit_, self.xue, self.world, self.sec, 5 * DAY_MIN)
        self.assertLess(early, pacing.MATURITY_THRESHOLD)
        late, parts = transitions_mod.maturity_of(quit_, self.xue, self.world, self.sec, 68 * DAY_MIN)
        self.assertGreaterEqual(late, pacing.MATURITY_THRESHOLD)
        self.assertEqual(parts["chapter_days"], 60)          # the open "whether to quit" chapter, capped
        self.assertIn("secret_days", parts)                   # the Taipei interviews she kept to herself

    def test_someone_with_no_reason_to_quit_is_not_eligible(self):
        doc = self.world.agents["lengyue"]
        keys = [c.key for c in life_mod.candidates(doc, self.world, self.sec, 68 * DAY_MIN)]
        self.assertEqual(keys, [])

    def test_the_cooldown_still_holds(self):
        self.xue.state.last_transition_day = 66
        self.assertEqual(life_mod.transition_candidates(self.xue, self.world, self.sec, 68 * DAY_MIN), [])

    def test_a_hit_applies_at_that_settlement_as_a_major_event_and_a_biography_line(self):
        e = self.engine
        e.now = 68 * DAY_MIN
        orig = life_mod._roll
        life_mod._roll = lambda *parts: 0.0                    # the dice come up
        events = []
        e.bus.subscribers.append(events.append)
        async def settle():
            e._roll_life_events()
            e._apply_pending_transitions()
            await e.drain(e.now)                               # the chapter it closes

        try:
            asyncio.run(settle())
        finally:
            life_mod._roll = orig
        self.assertEqual(self.xue.profile.occupation, "job seeker")
        ev = next(x for x in events if x.verb == "transition")
        self.assertEqual((ev.actor, ev.text, ev.tier), ("xue", "quit_job", "major"))
        self.assertTrue(any(m.kind == "biography" for m in self.xue.memory.items))

    def test_low_mood_days_count_and_reset(self):
        self.xue.state.mood_valence = -0.5
        life_mod.note_mood(self.xue); life_mod.note_mood(self.xue)
        self.assertEqual(self.xue.state.low_mood_days, 2)
        self.xue.state.mood_valence = 0.2
        life_mod.note_mood(self.xue)
        self.assertEqual(self.xue.state.low_mood_days, 0)


class ReflectionNoLongerDecides(unittest.TestCase):
    def test_the_prompt_offers_no_life_decision(self):
        world, engine = make_world()
        blob = " ".join(m["content"] for m in builders.reflection_prompt(world.agents["xue"], ["a day"], []))
        self.assertNotIn("life_decision", blob)
        self.assertNotIn("Life changes you could choose", blob)

    def test_reflection_yields_insights_beliefs_secrets_only(self):
        world, engine = make_world()
        xue = world.agents["xue"]
        xue.rel("azong").romance, xue.rel("azong").friendship = 90, 90
        out = asyncio.run(engine.decisions.reflect(xue, world, NOW))
        self.assertEqual(len(out), 3)
        self.assertEqual(xue.state.pending_confession, "")
        self.assertEqual(xue.state.pending_transition, "")


class OldSnapshots(unittest.TestCase):
    def test_a_snapshot_without_the_new_fields_loads(self):
        world, engine = make_world()
        payload = snapshot_mod.capture(engine, world, engine.decisions)
        for a in payload["agents"].values():
            for k in ("eligible_since", "pending_proposal", "last_propose_day", "heart_seek", "low_mood_days"):
                a["state"].pop(k, None)
        world2, engine2 = make_world()
        snapshot_mod.restore(payload, engine2, world2, engine2.decisions)
        st = world2.agents["xue"].state
        self.assertEqual((st.eligible_since, st.pending_proposal, st.low_mood_days), ({}, "", 0))


if __name__ == "__main__":
    unittest.main()
