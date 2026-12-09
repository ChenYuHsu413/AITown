"""The fact ledger (agents/facts.py) -- station 3.

    python -m unittest tests.test_facts -v
"""

from __future__ import annotations

import asyncio
import os
import unittest
import unittest.mock

os.environ["AI_TOWN_LIVE"] = "0"
os.environ["AI_TOWN_LANG"] = "en"
os.environ["AI_TOWN_DB_URL"] = ""

from backend.app import pacing
from backend.app.agents import actions as actions_mod
from backend.app.agents import dayplan as dayplan_mod
from backend.app.agents import facts as facts_mod
from backend.app.agents import texts
from backend.app.agents import wishes as wishes_mod
from backend.app.agents.decision import DecisionEngine
from backend.app.llm.factory import build_router
from backend.app.llm.prompts import builders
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


def wish(owner="xixi", title="Have Aisi teach me my first lines of code", target="aisi"):
    return wishes_mod.Wish(id="w1", owner=owner, scale="minor", status="active", created_on=30, title=title,
                           statement=title, requirements=[wishes_mod.Requirement("talk_count", target, 3)])


class Recording(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()
        self.xixi, self.aisi = self.world.agents["xixi"], self.world.agents["aisi"]

    def test_a_wish_that_ends_becomes_a_fact_in_its_owners_words(self):
        w = wish()
        self.xixi.wishes.append(w)
        self.engine._close_wish(self.xixi, w, "completed", "done")
        (f,) = facts_mod.of(self.world, "xixi")
        self.assertEqual((f["kind"], f["source"], f["day"]), ("wish_completed", "wish:w1", NOW // DAY_MIN + 1))
        self.assertIn(w.title, f["text"])                      # verbatim, no rewrite
        self.assertEqual(f["meta"]["requirements"], [["talk_count", "aisi"]])

    def test_a_stage_change_is_a_fact_for_both_and_only_once(self):
        seen = []
        self.engine.on_fact = seen.append
        for _ in range(2):                                     # the same event again adds nothing
            self.engine._publish("romance", "romance_dating", actor=self.xixi, target=self.aisi, minute=NOW)
        mine, theirs = facts_mod.of(self.world, "xixi"), facts_mod.of(self.world, "aisi")
        self.assertEqual((len(mine), len(theirs), len(seen)), (1, 1, 2))
        self.assertEqual((mine[0]["kind"], mine[0]["other"]), ("relationship", "aisi"))
        self.assertNotEqual(mine[0]["text"], theirs[0]["text"])   # who confessed, who said yes

    def test_an_ordinary_event_is_not_a_fact(self):
        self.engine._publish("social", "talk", actor=self.xixi, target=self.aisi)
        self.assertEqual(self.world.facts, [])

    def test_a_failing_ledger_write_never_breaks_the_event(self):
        def boom(_):
            raise RuntimeError("db down")
        self.engine.on_fact = boom
        self.engine._publish("romance", "broke_up", actor=self.xixi, target=self.aisi)
        self.assertEqual(len(self.world.facts), 2)

    def test_it_survives_a_snapshot_and_an_old_snapshot_has_none(self):
        self.engine._publish("romance", "romance_dating", actor=self.xixi, target=self.aisi, minute=NOW)
        payload = snapshot_mod.capture(self.engine, self.world, self.engine.decisions)
        self.assertEqual(payload["schema_version"], snapshot_mod.SCHEMA_VERSION)
        world2, engine2 = make_world()
        snapshot_mod.restore(payload, engine2, world2, engine2.decisions)
        self.assertEqual(world2.facts, self.world.facts)
        old = dict(payload, schema_version=16)
        del old["facts"]
        world3, engine3 = make_world()
        snapshot_mod.restore(old, engine3, world3, engine3.decisions)
        self.assertEqual(world3.facts, [])


class InPrompts(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()
        self.xixi, self.aisi = self.world.agents["xixi"], self.world.agents["aisi"]
        # twelve distinct things done (distinct topics: one slot per topic)
        topics = ["kite", "garden", "radio", "bread", "poem", "bench", "lamp", "map", "song", "clock", "boat", "quilt"]
        for d in range(1, 13):
            self.engine.record_fact(facts_mod.make("wish_completed", "xixi",
                                                   f"completed a wish: \"thing {d} {topics[d - 1]}\"",
                                                   d * DAY_MIN, source=f"wish:{d}"))
        self.engine.record_fact(facts_mod.make("relationship", "xixi", texts.T("fact_became_friends", other="long"),
                                               2 * DAY_MIN, other="long", source="event:milestone:1"))

    def test_capped_newest_kept_and_the_partner_comes_first(self):
        plain = facts_mod.for_prompt(self.world, "xixi")
        self.assertEqual(len(plain), pacing.FACTS_PROMPT_CAP)
        self.assertIn("thing 12", plain[-1])
        self.assertTrue(any("{agent:long}" in x for x in plain))     # a bond's change outranks the everyday record
        self.assertFalse(any("thing 1 kite" in x for x in plain))      # ...so the oldest everyday thing drops
        about = facts_mod.for_prompt(self.world, "xixi", about=("long",))
        self.assertEqual(len(about), pacing.FACTS_PROMPT_CAP)
        self.assertTrue(any("{agent:long}" in x for x in about))
        self.assertEqual(facts_mod.for_prompt(self.world, "aisi"), [])   # nobody else's record

    def test_bond_changes_first_and_one_slot_per_topic(self):
        for i, t in enumerate(["和希希一起看紅外線感測器", "把感測器的數據對完", "校正感測器參數"]):
            self.engine.record_fact(facts_mod.make("wish_completed", "aisi", f"完成了心願「{t}」",
                                                   (20 + i) * DAY_MIN, source=f"wish:s{i}"))
        self.engine.record_fact(facts_mod.make("relationship", "aisi", texts.T("fact_became_friends", other="xixi"),
                                               10 * DAY_MIN, other="xixi", source="event:milestone:9"))
        self.engine.record_fact(facts_mod.make("relationship", "aisi", texts.T("fact_dating_b", other="xixi"),
                                               22 * DAY_MIN, other="xixi", source="event:romance_dating:9"))
        got = facts_mod.for_prompt(self.world, "aisi")
        self.assertEqual(len(got), 2)                                   # one bond, one sensor topic
        self.assertIn(texts.T("fact_dating_b", other="xixi"), got[0])  # the bond's latest shape, first
        self.assertIn("校正感測器參數", got[1])                         # the sensor, once (its latest)

    def test_the_dialogue_prompt_carries_my_facts_and_not_theirs(self):
        self.xixi.state.location = self.aisi.state.location = "park"
        self.engine.record_fact(facts_mod.make("transition", "aisi", "went freelance", NOW, source="transition:x"))
        plan = asyncio.run(self.engine.decisions.start_conversation(self.xixi, self.aisi, self.world, NOW))
        mine, theirs = plan.preview("xixi"), plan.preview("aisi")
        self.assertIn("Already settled in your life", mine)
        self.assertIn("thing 12", mine)
        self.assertNotIn("{agent:", mine)
        self.assertNotIn("went freelance", mine)
        self.assertIn("went freelance", theirs)
        self.assertNotIn("thing 12", theirs)

    def test_the_morning_plan_and_the_wish_prompt_carry_them(self):
        mat = dayplan_mod.material(self.xixi, self.world, self.engine.decisions, NOW // DAY_MIN + 1)
        day = builders.day_plan_prompt(self.xixi, mat)[1]["content"]
        self.assertIn("Already settled in your life", day)
        self.assertIn("thing 12", day)
        material = wishes_mod.generation_material(self.xixi, self.world, NOW // DAY_MIN + 1)
        system, user = (m["content"] for m in builders.wish_generation_prompt(self.xixi, material))
        self.assertIn("It redoes something already established", system)
        self.assertIn("the next step after it", system)
        self.assertIn("thing 12", user)


class EstablishedGate(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()
        self.xixi = self.world.agents["xixi"]
        self.engine.record_fact(facts_mod.wish_fact("xixi", wish(), "completed", 20 * DAY_MIN))

    def clean(self, title, target="aisi", kind="talk_count"):
        return {"title": title, "statement": title, "requirements": [wishes_mod.Requirement(kind, target, 3)]}

    def redo(self, clean):
        return asyncio.run(self.engine.decisions._established_redo(self.xixi, self.world, clean, NOW))

    def test_the_same_thing_in_the_same_words_is_refused_without_a_judge(self):
        with unittest.mock.patch.object(self.engine.decisions.router, "generate") as judge:
            hit = self.redo(self.clean("Have Aisi teach me my first lines of code"))
        self.assertEqual(hit["source"], "wish:w1")
        judge.assert_not_called()

    def test_a_resemblance_goes_to_one_judgement(self):
        clean = self.clean("Have Aisi teach me to write my first little program")
        _, score = facts_mod.wish_collision(self.world, "xixi", clean["title"], clean["statement"],
                                            clean["requirements"])
        self.assertGreaterEqual(score, pacing.FACT_SUSPECT_SIMILARITY)
        self.assertLess(score, pacing.FACT_REDO_SIMILARITY)
        self.assertIsNotNone(self.redo(clean))                         # the mock judge says: a redo
        calls = [c for c in self.engine.decisions.router.usage.calls if c.task_type == "fact_redo"]
        self.assertEqual(len(calls), 1)

    def test_the_judge_may_call_it_a_next_step(self):
        class Says:
            parsed = {"redo": False}

        async def generate(**kw):
            return Says()
        with unittest.mock.patch.object(self.engine.decisions.router, "generate", generate):
            self.assertIsNone(self.redo(self.clean("Have Aisi teach me to write my first little program")))

    def test_an_unreachable_judge_leaves_only_the_near_copy_rule(self):
        async def down(**kw):
            raise RuntimeError("all providers down")
        with unittest.mock.patch.object(self.engine.decisions.router, "generate", down):
            self.assertIsNone(self.redo(self.clean("Have Aisi teach me to write my first little program")))

    def test_something_else_entirely_passes_untouched(self):
        with unittest.mock.patch.object(self.engine.decisions.router, "generate") as judge:
            self.assertIsNone(self.redo(self.clean("Walk the river path at dawn", "park", "location_visits")))
        judge.assert_not_called()

    def test_a_failed_wish_is_not_established_and_may_be_tried_again(self):
        world, engine = make_world()
        engine.record_fact(facts_mod.wish_fact("xixi", wish(), "failed", 20 * DAY_MIN))
        hit, _ = facts_mod.wish_collision(world, "xixi", "Have Aisi teach me my first lines of code", "", [])
        self.assertIsNone(hit)

    def test_the_rejection_names_the_fact_it_ran_into(self):
        f = facts_mod.of(self.world, "xixi")[0]
        why = texts.T("fact_redo_reject", day=f["day"], text=f["text"])
        self.assertIn("first lines of code", why)
        self.assertIn("next step", why)


class Objects(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()
        self.oula, self.long = self.world.agents["oula"], self.world.agents["long"]
        self.oula.state.location = self.long.state.location = "park"
        self.pot = {"id": "pot", "location": "park", "creator": "jiji", "kind": "other",
                    "item": "a small flower pot by the bench", "content": "", "born_minute": NOW - 30 * DAY_MIN,
                    "recipient": "", "note": ""}
        self.world.objects.append(self.pot)

    def test_news_is_news_until_you_have_seen_it_however_old_it_is(self):
        fresh = texts.T("obj_new", name=actions_mod.object_phrase(self.pot))
        self.assertEqual(actions_mod.scene_lines(self.world, "park", NOW, self.oula), [fresh])   # a month old
        actions_mod.notice_objects(self.oula, self.world, NOW)
        self.assertEqual(actions_mod.scene_lines(self.world, "park", NOW + 60, self.oula), [fresh])
        self.assertEqual(actions_mod.scene_lines(self.world, "park", NOW + DAY_MIN, self.oula),
                         [actions_mod.object_phrase(self.pot)])
        self.assertEqual(actions_mod.scene_lines(self.world, "park", NOW + DAY_MIN, self.long), [fresh])

    def test_something_seen_before_timestamps_were_kept_is_old(self):
        self.oula.state.seen_objects.append("pot")             # a v16 snapshot: an id, no minute
        self.assertEqual(actions_mod.scene_lines(self.world, "park", NOW, self.oula),
                         [actions_mod.object_phrase(self.pot)])

    def test_tending_a_thing_updates_it_instead_of_making_another(self):
        seen = []
        self.engine.on_public_object = seen.append
        for who in (self.oula, self.long):
            act = {"what": "straighten the small flower pot by the bench and water it", "location": "park",
                   "cost": 0, "leaves": {"kind": "other", "item": "a small flower pot by the bench, watered"}}
            beat, obj = actions_mod.land(who, self.world, act, NOW)
            self.assertIsNone(obj)
            self.assertEqual(beat["verb"], "free_action")
            self.assertEqual(beat["tended"]["id"], "pot")
        self.assertEqual(len(self.world.objects), 1)
        self.assertEqual([t["by"] for t in self.pot["tended"]], ["oula", "long"])

    def test_a_different_thing_is_still_made(self):
        act = {"what": "chalk a sketch of the pond", "location": "park", "cost": 0,
               "leaves": {"kind": "craft", "item": "a chalk sketch of the pond"}}
        _, obj = actions_mod.land(self.oula, self.world, act, NOW)
        self.assertIsNotNone(obj)
        self.assertEqual(len(self.world.objects), 2)

    def test_a_note_about_a_thing_is_a_note_not_tending(self):
        note = dict(self.pot, id="n1", kind="note", item="a note about the flower pot by the bench")
        self.world.objects[:] = [note]
        act = {"what": "leave a note about the flower pot by the bench", "location": "park", "cost": 0,
               "leaves": {"kind": "note", "item": "a note about the flower pot by the bench", "words": "water me"}}
        _, obj = actions_mod.land(self.oula, self.world, act, NOW)
        self.assertIsNotNone(obj)


class Backfill(unittest.TestCase):
    def test_it_rebuilds_facts_from_what_a_run_already_holds_and_is_stable(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "backfill_facts", os.path.join(os.path.dirname(__file__), "..", "scripts", "backfill_facts.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        world, engine = make_world()
        xixi = world.agents["xixi"]
        w = wish()
        w.status, w.ended_on = "completed", 20
        xixi.wishes.append(w)
        active = wish(title="still wanting")
        active.id = "w2"
        xixi.wishes.append(active)
        payload = snapshot_mod.capture(engine, world, engine.decisions)
        events = [{"minute": 5 * DAY_MIN, "verb": "milestone", "actor": "xixi", "target": "aisi",
                   "location": "park", "speech": "friend"},
                  {"minute": 6 * DAY_MIN, "verb": "transition", "actor": "xue", "target": "",
                   "location": "cafe", "speech": "quit_job"}]
        facts = mod.build_facts(payload, events)
        kinds = sorted(f["kind"] for f in facts)
        self.assertEqual(kinds, ["relationship", "relationship", "transition", "wish_completed"])
        self.assertEqual([f["day"] for f in facts if f["kind"] == "wish_completed"], [20])
        self.assertEqual([f["id"] for f in facts], [f["id"] for f in mod.build_facts(payload, events)])


if __name__ == "__main__":
    unittest.main()
