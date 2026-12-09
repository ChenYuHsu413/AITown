"""Relationships break and change (agents/bonds.py) -- station 2.

    python -m unittest tests.test_bonds -v
"""

from __future__ import annotations

import os
import unittest

os.environ["AI_TOWN_LIVE"] = "0"
os.environ["AI_TOWN_LANG"] = "en"
os.environ["AI_TOWN_DB_URL"] = ""

from backend.app import pacing
from backend.app.agents import bonds as bonds_mod
from backend.app.agents import life as life_mod
from backend.app.agents.agent import Relationship
from backend.app.agents.decision import DecisionEngine
from backend.app.llm.factory import build_router
from backend.app.simulation import snapshot as snapshot_mod
from backend.app.simulation.engine import DAY_MIN, SimulationEngine
from backend.app.world.world import World
from data.seed import build_agents, build_locations, seed_secrets

NOW = 40 * DAY_MIN + 10 * 60


def make_world():
    world = World(build_locations(), build_agents())
    engine = SimulationEngine(world, DecisionEngine(build_router(live=False)))
    seed_secrets(engine.decisions.secrets)
    engine.bootstrap(6 * 60)
    engine.now = NOW
    return world, engine


def couple(a, b, stage="dating", romance=80.0, days=20):
    for x, y in ((a, b), (b, a)):
        r = x.rel(y.id)
        r.romance, r.friendship, r.romance_stage = romance, 80.0, stage
        r.romance_stage_minute = NOW - days * DAY_MIN
        x.state.last_talk_minute[y.id] = NOW


class Friendship(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()
        self.a = self.world.agents["jiji"]

    def test_it_fades_a_little_every_day_and_faster_in_silence(self):
        r = self.a.rel("azong"); r.friendship = 90
        self.a.state.last_talk_minute["azong"] = NOW
        q = self.a.rel("long"); q.friendship = 90
        self.a.state.last_talk_minute["long"] = NOW - 20 * DAY_MIN
        bonds_mod.fade_friendships(self.world, NOW)
        self.assertAlmostEqual(r.friendship, 90 - pacing.FRIEND_FADE_PER_DAY)
        self.assertAlmostEqual(q.friendship, 90 - pacing.FRIEND_DECAY_PER_DAY)

    def test_it_never_falls_below_the_floor_of_its_stage(self):
        r = self.a.rel("long"); r.friendship = 75.3                    # close: floor 75
        q = self.a.rel("ange"); q.friendship = 56                      # friend: floor 55
        for d in range(100):
            bonds_mod.fade_friendships(self.world, NOW + d * DAY_MIN)
        self.assertEqual((r.friendship, q.friendship), (75.0, 55.0))

    def test_a_warm_talk_earns_less_near_the_top(self):
        low = self.a.rel("ange"); low.friendship = 40
        high = self.a.rel("azong"); high.friendship = 90
        self.a.apply_conversation_signals("ange", 0.8, 0, 0)
        self.a.apply_conversation_signals("azong", 0.8, 0, 0)
        self.assertAlmostEqual(low.friendship - 40, 2.0)
        self.assertAlmostEqual(high.friendship - 90, 2.0 * 0.2)
        full = self.a.rel("oula"); full.friendship = 100
        self.a.apply_conversation_signals("oula", 0.1, 0, 0)            # a bad talk still costs in full
        self.assertAlmostEqual(full.friendship, 98.5)

    def test_being_stood_up_costs_on_ones_own_side(self):
        r = self.a.rel("azong"); r.friendship, r.trust = 70, 70
        m = {"partner": "azong", "location": "cafe", "minute": NOW, "promised": True}
        self.engine.decisions._promise_missed(self.a, m, None, NOW)
        self.assertEqual((r.friendship, r.trust), (70 - pacing.STOOD_UP_FRIENDSHIP, 70 - pacing.STOOD_UP_TRUST))


class Estrangement(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()
        self.a, self.b = self.world.agents["long"], self.world.agents["oula"]
        self.a.rel("oula").conflict = pacing.ESTRANGE_CONFLICT + 4

    def settle(self):
        events = []
        self.engine.bus.subscribers.append(events.append)
        self.engine._settle_bonds()
        return events

    def test_high_conflict_turns_to_bad_blood_once_and_is_a_major_event(self):
        events = self.settle()
        self.assertTrue(self.a.rel("oula").estranged and self.b.rel("long").estranged)
        ev = [e for e in events if e.verb == "estranged"]
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0].tier, "major")
        self.assertEqual([e for e in self.settle() if e.verb == "estranged"], [])

    def test_neither_seeks_the_other_out(self):
        self.settle()
        d = self.engine.decisions
        self.a.rel("oula").friendship = self.b.rel("long").friendship = 100
        self.assertFalse(d._social_gate(self.a, "oula", NOW))
        self.assertFalse(d._social_gate(self.b, "long", NOW))

    def test_a_talk_that_goes_well_on_both_sides_ends_it(self):
        self.settle()
        d = self.engine.decisions
        self.a.state.pending_reconcile = "oula"
        scene = d._heart_scene(self.a, self.b)
        self.assertEqual(scene["kind"], "reconcile")
        self.assertNotIn("accepted", scene)                              # nobody's answer is decided for them
        bad = {"long": {"sentiment": 0.8, "conflict_signal": 0.0}, "oula": {"sentiment": 0.3, "conflict_signal": 0.0}}
        self.assertEqual(d._settle_reconcile(self.world, scene, bad, False, NOW)["verb"], "reconcile_failed")
        self.assertTrue(self.a.rel("oula").estranged)
        self.a.state.pending_reconcile = "oula"
        good = {"long": {"sentiment": 0.7, "conflict_signal": 0.1}, "oula": {"sentiment": 0.6, "conflict_signal": 0.0}}
        self.assertEqual(d._settle_reconcile(self.world, scene, good, False, NOW)["verb"], "reconciled")
        self.assertFalse(self.a.rel("oula").estranged or self.b.rel("long").estranged)
        self.assertLessEqual(self.a.rel("oula").conflict, pacing.RECONCILE_CONFLICT_TO)

    def test_a_walk_out_is_not_a_reconciliation(self):
        self.settle()
        d = self.engine.decisions
        self.a.state.pending_reconcile = "oula"
        good = {"long": {"sentiment": 0.9, "conflict_signal": 0.0}, "oula": {"sentiment": 0.9, "conflict_signal": 0.0}}
        out = d._settle_reconcile(self.world, d._heart_scene(self.a, self.b), good, True, NOW)
        self.assertEqual(out["verb"], "reconcile_failed")

    def test_the_other_side_is_told_nothing_about_how_to_answer(self):
        d = self.engine.decisions
        for kind in ("reconcile", "breakup"):
            _, theirs = d._heart_intents({"kind": kind}, self.a, self.b)
            self.assertIn("is yours", theirs)


class Couples(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()
        self.a, self.b = self.world.agents["jiji"], self.world.agents["azong"]     # home_a / home_b
        couple(self.a, self.b)
        self.sec = self.engine.decisions.secrets

    def keys(self, agent):
        return [c.key for c in life_mod.candidates(agent, self.world, self.sec, NOW)]

    def test_cohabitation_needs_time_and_both_hearts(self):
        self.assertIn("cohabit:azong", self.keys(self.a))
        self.b.rel("jiji").romance = pacing.COHABIT_ROMANCE - 1
        self.assertNotIn("cohabit:azong", self.keys(self.a))
        couple(self.a, self.b, days=3)
        self.assertNotIn("cohabit:azong", self.keys(self.a))

    def test_moving_in_changes_home_and_routine_and_back_again(self):
        self.assertEqual((self.a.home, self.b.home), ("home_a", "home_b"))
        bonds_mod.move_in(self.a, self.b, NOW)
        self.assertEqual(self.a.home, "home_b")
        self.assertFalse(any(e.location == "home_a" for e in self.a.routine.entries))
        self.assertEqual((self.a.state.lives_with, self.b.state.lives_with), ("azong", "jiji"))
        self.assertNotIn("cohabit:azong", self.keys(self.a))
        moved = bonds_mod.move_apart(self.b, self.a, NOW)
        self.assertEqual((moved[0].id, moved[1]), ("jiji", "home_a"))
        self.assertEqual(self.a.home, "home_a")

    def test_breakup_becomes_possible_on_ones_own_conflict_or_faded_feeling(self):
        self.assertNotIn("breakup:azong", self.keys(self.a))
        self.a.rel("azong").conflict = pacing.BREAKUP_CONFLICT
        self.assertIn("breakup:azong", self.keys(self.a))
        self.assertNotIn("breakup:jiji", self.keys(self.b))                 # her own side is fine
        self.a.rel("azong").conflict = 0
        self.a.rel("azong").romance = pacing.BREAKUP_ROMANCE - 1
        self.assertIn("breakup:azong", self.keys(self.a))

    def test_a_silent_couple_cools(self):
        for x, y in ((self.a, self.b), (self.b, self.a)):
            x.state.last_talk_minute[y.id] = NOW - (pacing.ROMANCE_SILENT_DAYS + 2) * DAY_MIN
        bonds_mod.fade_romance(self.world, NOW)
        self.assertEqual(self.a.rel("azong").romance, 80 - pacing.ROMANCE_DECAY_PER_DAY)

    def test_a_breakup_ends_the_stage_hits_hard_and_sends_the_mover_home(self):
        bonds_mod.move_in(self.a, self.b, NOW)
        d = self.engine.decisions
        d.arm_breakup(self.b, self.a, NOW)
        scene = d._heart_scene(self.a, self.b)
        self.assertEqual((scene["kind"], scene["from"]), ("breakup", "azong"))
        out = d._settle_breakup(self.world, scene, NOW)
        self.assertEqual([e["verb"] for e in out], ["broke_up", "moved_apart"])
        for x, y in ((self.a, self.b), (self.b, self.a)):
            r = x.rel(y.id)
            self.assertEqual(r.romance_stage, "ended")
            self.assertEqual(r.friendship, 80 - pacing.BREAKUP_FRIEND_HIT)
            self.assertGreater(x.state.awkward_until[y.id], NOW // DAY_MIN)
            self.assertEqual(x.memory.items[-1 if x is self.b else -2].kind, "biography")
        self.assertEqual(self.a.home, "home_a")
        self.assertEqual(self.keys(self.a), [])                              # no confessing to an ex

    def test_a_new_couple_hurts_whoever_had_feelings_on_their_own_side_only(self):
        x = self.world.agents["oula"]
        x.rel("jiji").romance = 70
        before = (self.a.rel("oula").conflict, self.b.rel("oula").conflict, self.a.state.mood_valence)
        events = []
        self.engine.bus.subscribers.append(events.append)
        self.engine._publish_romance({"verb": "romance_dating", "a": "jiji", "b": "azong"})
        self.assertEqual(x.rel("jiji").conflict, pacing.JEALOUSY_CONFLICT)
        self.assertEqual(x.rel("azong").conflict, pacing.JEALOUSY_CONFLICT)
        self.assertLess(x.state.mood_valence, 0)
        self.assertEqual((self.a.rel("oula").conflict, self.b.rel("oula").conflict, self.a.state.mood_valence), before)
        j = [e for e in events if e.verb == "jealous"]
        self.assertEqual([(e.actor, e.target, e.tier) for e in j], [("oula", "jiji", "notable")])


class OldSnapshots(unittest.TestCase):
    def test_relationships_and_state_without_the_new_fields_load(self):
        world, engine = make_world()
        payload = snapshot_mod.capture(engine, world, engine.decisions)
        for a in payload["agents"].values():
            for k in ("pending_breakup", "pending_reconcile", "lives_with", "home_before", "status"):
                a["state"].pop(k, None)
            for r in a["relationships"].values():
                r.pop("estranged", None); r.pop("estranged_day", None)
        world2, engine2 = make_world()
        snapshot_mod.restore(payload, engine2, world2, engine2.decisions)
        a = world2.agents["lengyue"]
        self.assertEqual((a.state.status, a.state.lives_with), ("here", ""))
        self.assertFalse(a.rel("oula").estranged)
        self.assertFalse(Relationship().estranged)


if __name__ == "__main__":
    unittest.main()
