"""Works, making and skill (agents/works.py) -- station 4.

    python -m unittest tests.test_works -v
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
from backend.app.agents import dayplan as dayplan_mod
from backend.app.agents import facts as facts_mod
from backend.app.agents import wishes as wishes_mod
from backend.app.agents import works as works_mod
from backend.app.agents.decision import DecisionEngine, gender_ok
from backend.app.llm.factory import build_router
from backend.app.llm.prompts import builders
from backend.app.simulation import snapshot as snapshot_mod
from backend.app.simulation.engine import DAY_MIN, SimulationEngine
from backend.app.world.world import World
from data.seed import build_agents, build_locations, seed_secrets

DAY = 41
NOW = (DAY - 1) * DAY_MIN + 6 * 60


def make_world():
    world = World(build_locations(), build_agents())
    engine = SimulationEngine(world, DecisionEngine(build_router(live=False)))
    seed_secrets(engine.decisions.secrets)
    engine.bootstrap(6 * 60)
    engine.now = NOW
    engine._last_day = DAY - 1
    return world, engine


def spec(name="a small wooden stool", category="craft", size="small", location="park", **kw):
    return {"name": name, "category": category, "size": size, "location": location, "with": "", "for": "", **kw}


def run(engine, coro):
    async def go():
        out = await coro
        await engine.drain(engine.now)
        return out
    return asyncio.run(go())


def finish(engine, world, agent, work):
    """Put the hours in at the place, and let the content be written."""
    agent.state.location = work["location"]

    async def go():
        ready = works_mod.advance(world, agent, int(work["hours_needed"] * 60) + 60, engine.now)
        if ready is not None:
            engine._finish_work(ready)
        await engine.drain(engine.now)
    asyncio.run(go())


class Starting(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()
        self.a = self.world.agents["long"]
        self.a.state.money = 500

    def test_the_rules_size_it_and_take_the_materials(self):
        w = self.engine._start_work(self.a, spec(size="medium"))
        lo, hi = pacing.WORK_DAYS["medium"]
        self.assertTrue(lo <= w["days"] <= hi)
        self.assertEqual(w["hours_needed"], w["days"] * pacing.WORK_HOURS_PER_DAY)
        self.assertEqual(self.a.state.money, 500 - pacing.WORK_COST["medium"])
        self.assertEqual((w["status"], w["authors"], w["holder"]), ("in_progress", ["long"], "long"))
        self.assertIn("work_started", [e.verb for e in self.engine.bus.events])

    def test_skill_makes_it_quicker_and_likelier(self):
        _, plain = works_mod.hours_needed("large", 0, "s", "k")
        _, skilled = works_mod.hours_needed("large", 3, "s", "k")
        self.assertAlmostEqual(skilled, round(plain * (1 - 3 * pacing.WORK_SKILL_SPEED), 1))
        self.assertGreater(works_mod.success_chance("large", 3), works_mod.success_chance("large", 0))
        self.assertLessEqual(works_mod.success_chance("small", 9), pacing.WORK_SUCCESS_MAX)

    def test_no_money_no_start_and_it_is_remembered_and_recorded(self):
        self.a.state.money = 5
        self.assertIsNone(self.engine._start_work(self.a, spec(size="large")))
        self.assertEqual((self.world.works, self.a.state.money), ([], 5))
        self.assertTrue(any("could not afford" in m.text for m in self.a.memory.items))
        self.assertEqual([f["kind"] for f in facts_mod.of(self.world, "long")], ["work_failed"])

    def test_not_in_someone_elses_home_or_shop(self):
        other_home = next(l.id for l in self.world.locations.values() if l.kind == "home" and l.id != self.a.home)
        shop = next(l.id for l in self.world.locations.values()
                    if l.owner and l.owner != "long" and self.a.state.employer != l.owner)
        self.assertFalse(works_mod.place_ok(self.world, self.a, other_home))
        self.assertFalse(works_mod.place_ok(self.world, self.a, shop))
        self.assertTrue(works_mod.place_ok(self.world, self.a, self.a.home))
        self.assertTrue(works_mod.place_ok(self.world, self.a, "park"))

    def test_one_of_your_own_at_a_time(self):
        self.engine._start_work(self.a, spec())
        self.assertIsNone(self.engine._start_work(self.a, spec(name="another thing")))
        self.assertEqual(len(self.world.works), 1)


class Making(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()
        self.a = self.world.agents["long"]
        self.a.state.money = 500
        self.w = self.engine._start_work(self.a, spec())

    def test_only_hours_at_the_place_count(self):
        self.a.state.location = "market"
        self.assertIsNone(works_mod.advance(self.world, self.a, 600, NOW))
        self.assertEqual(self.w["hours_done"], 0)
        self.a.state.location = "park"
        works_mod.advance(self.world, self.a, 30, NOW)
        self.assertEqual(self.w["hours_done"], 0.5)

    def test_finished_it_gets_content_a_fact_a_memory_and_skill(self):
        with unittest.mock.patch.object(works_mod, "came_out", return_value=True):
            finish(self.engine, self.world, self.a, self.w)
        self.assertEqual(self.w["status"], "completed")
        self.assertIn("a small wooden stool", self.w["content"])
        self.assertGreater(len(self.w["content"]), 20)
        (f,) = facts_mod.of(self.world, "long", ("work_completed",))
        self.assertEqual(f["source"], f"work:{self.w['id']}")
        self.assertTrue(any(m.kind == "biography" and "wooden stool" in m.text for m in self.a.memory.items))
        self.assertAlmostEqual(self.a.state.skills["crafting"], pacing.SKILL_GAIN["small"])
        self.assertEqual(self.w["effects"], ["teachable", "for_sale"])
        self.assertEqual([c.task_type for c in self.engine.decisions.router.usage.calls
                          if c.task_type == "work_content"], ["work_content"])

    def test_it_may_not_come_out(self):
        with unittest.mock.patch.object(works_mod, "came_out", return_value=False):
            finish(self.engine, self.world, self.a, self.w)
        self.assertEqual((self.w["status"], self.w["content"]), ("failed", ""))
        self.assertEqual([f["kind"] for f in facts_mod.of(self.world, "long")], ["work_failed"])
        self.assertTrue(any("did not come out" in m.text for m in self.a.memory.items))
        self.assertNotIn("crafting", self.a.state.skills)

    def test_no_acceptable_content_leaves_it_finishing_never_a_stock_line(self):
        async def down(*a, **kw):
            raise RuntimeError("all providers down")
        with unittest.mock.patch.object(works_mod, "came_out", return_value=True), \
                unittest.mock.patch.object(self.engine.decisions, "write_work", down):
            finish(self.engine, self.world, self.a, self.w)
        self.assertEqual((self.w["status"], self.w["content"]), ("finishing", ""))
        async def again():                                   # asked again at the next settlement
            self.engine._settle_works()
            await self.engine.drain(self.engine.now)
        asyncio.run(again())
        self.assertEqual(self.w["status"], "completed")

    def test_left_untouched_it_goes_derelict(self):
        self.engine.now = NOW + (pacing.WORK_DERELICT_DAYS + 1) * DAY_MIN
        self.engine._settle_works()
        self.assertEqual(self.w["status"], "derelict")
        self.assertEqual([f["kind"] for f in facts_mod.of(self.world, "long")], ["work_failed"])
        self.assertTrue(any("gone to waste" in m.text for m in self.a.memory.items))

    def test_a_make_stretch_in_the_plan_is_what_moves_it(self):
        raw = {"intent": "More time on the stool.", "project": {"from": 14, "to": 16}}
        plan = dayplan_mod.validate(raw, self.a, self.world, DAY)
        self.assertEqual(plan["project"], {"work": self.w["id"]})
        self.assertEqual(plan["slots"], [{"from": 14 * 60, "to": 16 * 60, "location": "park", "action": "make"}])
        self.engine.apply_day_plan(self.a, plan)
        self.a.state.location = "park"
        self.engine.now = NOW - 6 * 60 + 14 * 60
        obs = self.world.observe(self.a, since_minute=self.engine.now - 1, now=self.engine.now)
        d = asyncio.run(self.engine.decisions.decide(self.a, self.world, obs, self.engine.now))
        self.assertEqual(d.action, "make")

    def test_the_free_action_limits_do_not_apply(self):
        raw = {"intent": "A full day of it.", "project": {"from": 9, "to": 13},
               "actions": [{"hour": 15, "place": "Firefly Park", "what": "sweep the path", "leaves": None, "cost": 0},
                           {"hour": 16, "place": "Firefly Park", "what": "water the flowers", "leaves": None, "cost": 0}]}
        plan = dayplan_mod.validate(raw, self.a, self.world, DAY)
        self.assertIsNotNone(plan["project"])
        self.assertEqual(len(plan["actions"]), pacing.FREE_ACTIONS_PER_DAY)
        self.assertGreater(pacing.WORK_COST["large"], pacing.FREE_ACTION_MAX_COST)


class Proposal(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()
        self.a = self.world.agents["long"]

    def plan(self, **project):
        base = {"from": 19, "to": 21, "name": "a drying rack", "category": "tool", "size": "small", "place": "home"}
        return dayplan_mod.validate({"intent": "I want to make something.", "project": {**base, **project}},
                                    self.a, self.world, DAY)

    def test_a_new_one_is_validated_into_a_spec(self):
        new = self.plan(**{"with": "Aisi"})["project"]["new"]
        self.assertEqual((new["name"], new["category"], new["size"], new["location"], new["with"]),
                         ("a drying rack", "tool", "small", self.a.home, "aisi"))

    def test_bad_hours_place_or_name_drop_only_the_project(self):
        for bad, why in (({"from": 3, "to": 5}, "hours"), ({"from": 9, "to": 20}, "hours"),
                         ({"place": "Nowhere Hall"}, "place"), ({"name": ""}, "name")):
            plan = self.plan(**bad)
            self.assertIsNone(plan["project"], bad)
            self.assertTrue(any(why in d for d in plan["dropped"]), plan["dropped"])
            self.assertEqual(plan["intent"], "I want to make something.")

    def test_unknown_category_and_size_fall_back(self):
        new = self.plan(category="spaceship", size="colossal")["project"]["new"]
        self.assertEqual((new["category"], new["size"]), ("other", "small"))

    def test_the_prompt_offers_making_and_lists_project_and_skills(self):
        self.a.state.money = 500
        self.a.state.skills["crafting"] = 2.0
        system, user = (m["content"] for m in builders.day_plan_prompt(
            self.a, dayplan_mod.material(self.a, self.world, self.engine.decisions, DAY)))
        self.assertIn('"project": null | {"from"', system)
        self.assertIn("whether that person joins is that person's own decision", system)
        self.assertNotIn("small things they want to DO", system)
        self.assertIn("You are not making anything at the moment", user)
        self.assertIn("crafting level 2", user)
        self.engine._start_work(self.a, spec())
        user = builders.day_plan_prompt(
            self.a, dayplan_mod.material(self.a, self.world, self.engine.decisions, DAY))[1]["content"]
        self.assertIn('Your project under way: "a small wooden stool"', user)


class Consequences(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()
        for a in self.world.agents.values():
            a.state.money = 1000

    def make(self, who, **kw):
        a = self.world.agents[who]
        w = self.engine._start_work(a, spec(**kw))
        with unittest.mock.patch.object(works_mod, "came_out", return_value=True):
            finish(self.engine, self.world, a, w)
        return a, w

    def test_a_shop_owners_dish_goes_on_the_menu_and_lifts_each_sale(self):
        shop = next(l for l in self.world.locations.values() if l.owner and l.price > 0)
        owner, w = self.make(shop.owner, name="a walnut loaf", category="food", location=shop.id)
        self.assertEqual(w["effects"], ["menu"])
        self.assertAlmostEqual(works_mod.menu_bonus(self.world, shop.id), pacing.MENU_BONUS)
        self.assertIn("shop_menu", [f["kind"] for f in facts_mod.of(self.world, owner.id)])
        eater = next(a for a in self.world.agents.values() if a.id != owner.id)
        eater.state.location, before = shop.id, shop.revenue
        open_day = next(d for d in range(7) if d not in shop.closed_days)
        self.world.execute(eater, "eat", None, open_day * DAY_MIN + 12 * 60 + 14 * 7 * DAY_MIN, 30)
        self.assertAlmostEqual(shop.revenue - before, round(shop.price * (1 + pacing.MENU_BONUS), 2))

    def test_someone_elses_dish_in_a_public_place_is_not_a_menu_item(self):
        _, w = self.make("long", name="a pot of stew", category="food", location="park")
        self.assertEqual(w["effects"], [])

    def test_a_tool_can_be_sold_and_the_money_really_moves(self):
        seller, w = self.make("long", name="a drying rack", category="tool")
        with unittest.mock.patch.object(pacing, "WORK_SALE_DAILY_P", 1.0):
            self.engine._settle_works()
        buyer = self.world.agents[w["holder"]]
        price = pacing.WORK_PRICE["small"]
        self.assertEqual(w["status"], "sold")
        self.assertNotEqual(buyer.id, "long")
        self.assertEqual((seller.state.money, buyer.state.money),
                         (1000 - pacing.WORK_COST["small"] + price, 1000 - price))
        self.assertIn("work_sold", [f["kind"] for f in facts_mod.of(self.world, "long")])

    def test_art_is_placed_lifts_the_place_or_goes_to_whom_it_was_for(self):
        _, w = self.make("long", name="a watercolour of the pond", category="art")
        self.assertEqual(w["effects"], ["placed"])
        visitor = self.world.agents["jiji"]
        visitor.state.location, before = "park", visitor.state.mood_valence
        self.engine._settle_works()
        self.assertAlmostEqual(visitor.state.mood_valence, before + pacing.ART_MOOD)
        _, g = self.make("oula", name="a carved frame", category="decoration", **{"for": "jiji"})
        self.assertEqual((g["status"], g["holder"]), ("gifted", "jiji"))
        self.assertTrue(any("carved frame" in m.text for m in visitor.memory.items))

    def test_something_built_becomes_a_landmark_of_its_place(self):
        _, w = self.make("long", name="a bench by the pond", category="building")
        lm = self.world.locations["park"].landmarks[-1]
        self.assertEqual((lm["name"], lm["state"], lm["created_by"], lm["work"]),
                         ("a bench by the pond", "completed", "long", w["id"]))

    def test_the_registry_is_what_decides_and_can_be_extended(self):
        seen = []
        with unittest.mock.patch.dict(works_mod.EFFECTS, {"other": lambda world, work, now: seen.append(work["id"]) or []}):
            _, w = self.make("long", name="a kite", category="other")
        self.assertEqual(seen, [w["id"]])


class Skills(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()
        self.xixi, self.aisi = self.world.agents["xixi"], self.world.agents["aisi"]
        self.aisi.state.skills["coding"] = 3.0
        self.xixi.wishes.append(wishes_mod.Wish(
            id="w1", owner="xixi", scale="minor", status="active", created_on=30, title="learn to code",
            statement="learn to code", requirements=[wishes_mod.Requirement("skill_level", "coding", 1)]))

    def test_being_taught_takes_several_real_meetings_one_a_day(self):
        beats = []
        for d in range(pacing.TEACH_SESSIONS):
            beats += works_mod.lesson(self.world, self.xixi, self.aisi, DAY + d)
            beats += works_mod.lesson(self.world, self.xixi, self.aisi, DAY + d)     # twice a day counts once
            if d < pacing.TEACH_SESSIONS - 1:
                self.assertEqual(works_mod.level(self.xixi, "coding"), 0)
        self.assertEqual(works_mod.level(self.xixi, "coding"), 1)
        self.assertEqual([(b["verb"], b["actor"], b["target"]) for b in beats], [("skill_up", "xixi", "aisi")])
        self.engine._work_beats(beats)
        (f,) = facts_mod.of(self.world, "xixi", ("skill_learned",))
        self.assertEqual(f["other"], "aisi")

    def test_no_lesson_from_someone_no_better_or_in_something_not_sought(self):
        self.aisi.state.skills["coding"] = 0.0
        for d in range(5):
            works_mod.lesson(self.world, self.xixi, self.aisi, DAY + d)
        self.assertEqual(works_mod.level(self.xixi, "coding"), 0)
        self.aisi.state.skills["art"] = 4.0
        for d in range(5):
            works_mod.lesson(self.world, self.xixi, self.aisi, DAY + 10 + d)
        self.assertEqual(works_mod.level(self.xixi, "art"), 0)

    def test_the_skill_wish_reads_the_real_level(self):
        w = self.xixi.wishes[0]
        self.assertFalse(wishes_mod.update_from_state(w, self.xixi))
        self.xixi.state.skills["coding"] = 1.0
        self.assertTrue(wishes_mod.update_from_state(w, self.xixi))
        self.assertTrue(w.requirements[0].completed)


class WishKinds(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()
        self.a = self.world.agents["long"]
        self.a.state.money = 500

    def test_feasibility(self):
        ok = lambda k, t, n=1: wishes_mod.requirement_feasible(   # noqa: E731
            self.a, self.world, wishes_mod.Requirement(k, t, n))[0]
        self.assertTrue(ok("work_made", "craft"))
        self.assertTrue(ok("work_made", ""))
        self.assertFalse(ok("work_made", "spaceship"))
        self.assertTrue(ok("work_together", "aisi"))
        self.assertFalse(ok("work_together", "long"))
        self.assertFalse(ok("work_together", "nobody"))
        self.assertTrue(ok("skill_level", "crafting", 2))
        self.assertFalse(ok("skill_level", "juggling", 2))
        self.assertFalse(ok("skill_level", "crafting", pacing.SKILL_MAX + 1))

    def test_they_are_a_departure_and_the_plans_business_not_the_drives(self):
        for kind, target in (("work_made", "craft"), ("work_together", "aisi"), ("skill_level", "crafting")):
            req = wishes_mod.Requirement(kind, target, 1)
            self.assertFalse(wishes_mod.routine_supplies(self.a, self.world, req))
            self.assertTrue(wishes_mod.requirement_actionable(self.a, self.world, req))
            self.assertIn(kind, wishes_mod.PLAN_KINDS)

    def test_finishing_a_work_counts_for_the_maker_and_the_pair(self):
        aisi = self.world.agents["aisi"]
        wish = wishes_mod.Wish(id="w1", owner="long", scale="minor", status="active", created_on=30,
                               requirements=[wishes_mod.Requirement("work_made", "craft", 1),
                                             wishes_mod.Requirement("work_together", "aisi", 1),
                                             wishes_mod.Requirement("work_made", "food", 1)])
        self.a.wishes.append(wish)
        w = self.engine._start_work(self.a, spec())
        w["authors"].append("aisi")
        with unittest.mock.patch.object(works_mod, "came_out", return_value=True):
            finish(self.engine, self.world, self.a, w)
        self.assertEqual([r.completed for r in wish.requirements], [True, True, False])
        self.assertEqual([f["other"] for f in facts_mod.of(self.world, "aisi", ("work_completed",))], ["long"])
        self.assertGreater(aisi.state.skills["crafting"], 0)

    def test_the_wish_prompt_names_the_new_kinds(self):
        material = wishes_mod.generation_material(self.a, self.world, DAY)
        system = builders.wish_generation_prompt(self.a, material)[0]["content"]
        for k in ("work_made", "work_together", "skill_level", "Wanting to MAKE or LEARN"):
            self.assertIn(k, system)


class Together(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()
        self.long, self.aisi = self.world.agents["long"], self.world.agents["aisi"]
        self.long.state.money = 500
        self.w = self.engine._start_work(self.long, spec(**{"with": "aisi"}))

    def settle(self, friendship, sentiment, roll):
        self.aisi.rel("long").friendship = friendship
        with unittest.mock.patch.object(works_mod, "_roll", return_value=roll):
            return works_mod.settle_invite(self.world, self.long, self.aisi, {"aisi": sentiment, "long": 0.9},
                                           "seed", NOW)

    def test_the_asker_only_asks_the_prompt_never_decides(self):
        self.long.state.location = self.aisi.state.location = "park"
        plan = asyncio.run(self.engine.decisions.start_conversation(self.long, self.aisi, self.world, NOW))
        self.assertIn("Whether they join is entirely up to them", plan.preview("long"))
        self.assertNotIn("a small wooden stool", plan.preview("aisi"))      # nothing is put in their head

    def test_the_one_asked_joins_by_their_own_terms(self):
        (beat,) = self.settle(friendship=70, sentiment=0.8, roll=0.0)
        self.assertEqual((beat["verb"], beat["actor"], beat["target"]), ("collab_joined", "aisi", "long"))
        self.assertEqual(self.w["authors"], ["long", "aisi"])
        self.assertIs(works_mod.current(self.world, "aisi"), self.w)

    def test_or_does_not_and_the_asking_is_over(self):
        for friendship, sentiment, roll in ((20, 0.9, 0.0), (70, 0.2, 0.0), (70, 0.9, 0.999)):
            self.w["invited"], self.w["authors"] = "aisi", ["long"]
            (beat,) = self.settle(friendship, sentiment, roll)
            self.assertEqual(beat["verb"], "collab_declined")
            self.assertEqual((self.w["authors"], self.w["invited"]), (["long"], ""))
        self.assertEqual(self.settle(70, 0.9, 0.0), [])                      # nothing left to answer

    def test_the_asker_feeling_good_about_it_decides_nothing(self):
        (beat,) = works_mod.settle_invite(self.world, self.long, self.aisi, {"long": 1.0, "aisi": 0.1}, "s", NOW)
        self.assertEqual(beat["verb"], "collab_declined")


class Defences(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()
        self.a = self.world.agents["long"]
        self.a.state.money = 500
        self.w = self.engine._start_work(self.a, spec())

    def test_the_content_prompt_carries_the_roster_and_the_work(self):
        seen = {}

        async def generate(**kw):
            seen.update(kw)
            raise RuntimeError("stop here")
        with unittest.mock.patch.object(self.engine.decisions.router, "generate", generate):
            with self.assertRaises(RuntimeError):
                asyncio.run(self.engine.decisions.write_work(self.a, self.world, self.w, NOW))
        system, user = (m["content"] for m in seen["messages"])
        self.assertIn("is male", system + user)                 # the gender roster
        self.assertIn("Task: work_content.", system)
        self.assertIn('"a small wooden stool"', user)
        self.assertTrue(seen["no_floor"])
        self.assertEqual(seen["task"], "work_content")

    def test_the_gate_refuses_a_wrong_pronoun_an_empty_answer_and_the_wrong_language(self):
        seen = {}

        async def generate(**kw):
            seen.update(kw)
            raise RuntimeError("stop here")
        with unittest.mock.patch.object(self.engine.decisions.router, "generate", generate):
            with self.assertRaises(RuntimeError):
                asyncio.run(self.engine.decisions.write_work(self.a, self.world, self.w, NOW))

        class R:
            provider = "t"

            def __init__(self, parsed):
                self.parsed = parsed
        ok = seen["validate"]
        self.assertTrue(ok(R({"content": "A low stool of pale pine, three legs, sanded smooth."})))
        self.assertFalse(ok(R({"content": ""})))
        self.assertFalse(ok(R("not a dict")))
        self.assertFalse(ok(R({"content": "一張松木小凳,三支腳,打磨得很光滑,放在公園裡。"})))    # zh in an en town
        male = next(a for a in self.world.agents.values() if a.profile.gender == "male")
        wrong = f"A stool {male.name} made; she sanded it smooth."
        self.assertFalse(gender_ok(wrong))
        before = builders.GATE_REJECTS.get("generation_gender", 0)
        self.assertFalse(ok(R({"content": wrong})))
        self.assertEqual(builders.GATE_REJECTS.get("generation_gender", 0), before + 1)

    def test_a_bare_roster_fails_loud(self):
        with unittest.mock.patch.object(builders, "_ROSTER", []):
            with self.assertRaises(builders.RosterNotLoadedError):
                asyncio.run(self.engine.decisions.write_work(self.a, self.world, self.w, NOW))


class Persisting(unittest.TestCase):
    def test_works_and_skills_ride_the_snapshot_and_an_old_one_has_none(self):
        world, engine = make_world()
        a = world.agents["long"]
        a.state.money = 500
        a.state.skills["crafting"] = 1.5
        w = engine._start_work(a, spec())
        payload = snapshot_mod.capture(engine, world, engine.decisions)
        world2, engine2 = make_world()
        snapshot_mod.restore(payload, engine2, world2, engine2.decisions)
        self.assertEqual(world2.works, [w])
        self.assertEqual(world2.agents["long"].state.skills, {"crafting": 1.5})
        old = dict(payload, schema_version=16)
        del old["works"]
        for ag in old["agents"].values():
            ag["state"].pop("skills", None)
            ag["state"].pop("lessons", None)
        world3, engine3 = make_world()
        snapshot_mod.restore(old, engine3, world3, engine3.decisions)
        self.assertEqual((world3.works, world3.agents["long"].state.skills), ([], {}))

    def test_every_change_is_handed_to_the_ledger(self):
        world, engine = make_world()
        seen = []
        engine.on_work = seen.append
        a = world.agents["long"]
        a.state.money = 500
        w = engine._start_work(a, spec())
        with unittest.mock.patch.object(works_mod, "came_out", return_value=True):
            finish(engine, world, a, w)
        self.assertEqual([x["status"] for x in seen], ["in_progress", "completed"])


if __name__ == "__main__":
    unittest.main()
