"""Who lives here (agents/population.py) -- station 5.

    python -m unittest tests.test_population -v
"""

from __future__ import annotations

import asyncio
import os
import re
import unittest
import unittest.mock

os.environ["AI_TOWN_LIVE"] = "0"
os.environ["AI_TOWN_LANG"] = "en"
os.environ["AI_TOWN_DB_URL"] = ""

from backend.app import pacing
from backend.app.agents import facts as facts_mod
from backend.app.agents import life as life_mod
from backend.app.agents import population as pop
from backend.app.agents import romance as romance_mod
from backend.app.agents import wishes as wishes_mod
from backend.app.agents.decision import DecisionEngine, gender_ok
from backend.app.agents.routine import Routine, RoutineEntry
from backend.app.llm.factory import build_router
from backend.app.llm.prompts import builders
from backend.app.simulation import snapshot as snapshot_mod
from backend.app.simulation.engine import DAY_MIN, SimulationEngine
from backend.app.world.world import World
from data.seed import build_agents, build_locations, seed_secrets

DAY = 41
NOW = (DAY - 1) * DAY_MIN + 6 * 60
ENGINE_ROLL = "backend.app.simulation.engine.actions_mod._roll"
GONE_REASON = "the person it reached toward is no longer here"


def make_world():
    world = World(build_locations(), build_agents())
    engine = SimulationEngine(world, DecisionEngine(build_router(live=False)))
    seed_secrets(engine.decisions.secrets)
    engine.bootstrap(6 * 60)
    engine.now = NOW
    engine._last_day = DAY - 1
    return world, engine


def run(engine, fn):
    async def go():
        out = fn()
        if asyncio.iscoroutine(out):
            out = await out
        await engine.drain(engine.now)
        return out
    return asyncio.run(go())


def persona(**kw):
    base = {"name": "林晴", "roman": "linqing", "gender": "female", "age": 33, "occupation": "office_worker",
            "personality": {k: 0.5 for k in pop.PERSONALITY_KEYS}, "romantic_inclination": 0.4,
            "orientation": {"same": 0.1, "other": 0.8}, "traits": ["quiet"], "speech_style": "speaks slowly",
            "self_description": "I have just arrived.", "reason": "I wanted somewhere quiet."}
    return {**base, **kw}


def only(kind, who=None):
    """Dice that come up for one kind of roll (and one resident), and miss otherwise."""
    def roll(*parts):
        return 0.0 if parts[0] == kind and (who is None or who in parts) else 0.999999
    return unittest.mock.patch(ENGINE_ROLL, side_effect=roll)


def no_dice():
    return unittest.mock.patch(ENGINE_ROLL, return_value=0.999999)


class Leaving(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()
        self.xue, self.jiji = self.world.agents["xue"], self.world.agents["jiji"]

    def test_what_loosens_a_hold_on_the_town(self):
        for o in self.world.agents:
            self.xue.rel(o).friendship = 80
        self.assertEqual(pop.leave_reasons(self.xue, self.world, NOW), [])
        for o in self.world.agents:
            self.xue.rel(o).friendship = 30
        self.xue.state.low_mood_days = pacing.MOVE_OUT_LOW_MOOD_DAYS
        self.xue.profile.occupation, self.xue.state.jobless_since = "Job Seeker", DAY - pacing.MOVE_OUT_JOBLESS_DAYS
        r = self.xue.rel("oula")
        r.romance_stage, r.romance_stage_minute = "ended", NOW - 2 * DAY_MIN
        reasons = pop.leave_reasons(self.xue, self.world, NOW)
        self.assertEqual(sorted(reasons), ["breakup", "jobless", "low_mood", "no_friends"])
        self.assertEqual(pop.leave_chance(reasons), min(pacing.MOVE_OUT_MAX_P, 4 * pacing.MOVE_OUT_P))
        self.assertEqual(pop.leave_chance([]), 0.0)

    def test_a_newcomer_has_30_days_before_friendlessness_counts(self):
        for o in self.world.agents:
            self.xue.rel(o).friendship = 30
        day = NOW // DAY_MIN + 1
        self.xue.state.arrived_day = day - 10
        self.xue.state.low_mood_days = pacing.MOVE_OUT_LOW_MOOD_DAYS
        self.assertEqual(pop.leave_reasons(self.xue, self.world, NOW), ["low_mood"])   # the rest still apply
        self.xue.state.arrived_day = day - pacing.NEWCOMER_GRACE_DAYS
        self.assertIn("no_friends", pop.leave_reasons(self.xue, self.world, NOW))

    def test_out_of_work_since_follows_the_occupation_whoever_changed_it(self):
        from backend.app.agents import transitions as transitions_mod
        transitions_mod._eff_quit(self.xue, self.world)                 # a job quit by the life rules
        self.assertEqual(self.xue.state.jobless_since, 0)
        with no_dice():
            self.engine._settle_population(False, {})
        self.assertEqual(self.xue.state.jobless_since, DAY)
        self.xue.profile.occupation = "cafe staff"                      # ...and a job taken
        pop.sync_jobless(self.world, DAY + 3)
        self.assertEqual(self.xue.state.jobless_since, 0)
        self.assertNotIn("jobless", self.engine and pop.leave_reasons(self.xue, self.world, NOW + 40 * DAY_MIN))

    def test_leaving_keeps_everything_and_lets_go_of_everyone(self):
        self.jiji.rel("xue").friendship = 90
        self.xue.rel("jiji").friendship = 70
        self.jiji.state.pending_meetup = {"partner": "xue", "location": "park", "minute": NOW + 60}
        self.jiji.state.pending_confession = "xue"
        self.jiji.rel("xue").romance_stage = "crushing"
        wish = wishes_mod.Wish(id="w1", owner="jiji", scale="minor", status="active", created_on=30, title="t",
                               requirements=[wishes_mod.Requirement("talk_count", "xue", 3)])
        self.jiji.wishes.append(wish)
        memories = len(self.xue.memory.items)
        self.engine._leave_town(self.xue, ["no_friends"])
        self.assertNotIn("xue", self.world.agents)
        gone = self.world.gone["xue"]
        self.assertEqual((gone.state.status, gone.state.away_since), ("away", DAY))
        self.assertGreater(len(gone.memory.items), memories)            # kept, and a last line added
        self.assertIn("jiji", gone.relationships)
        self.assertIsNone(self.jiji.state.pending_meetup)
        self.assertEqual(self.jiji.state.pending_confession, "")
        self.assertEqual(self.jiji.rel("xue").romance_stage, "ended")
        self.assertEqual((wish.status, wish.outcome_reason), ("failed", GONE_REASON))
        self.assertTrue(any("moved away" in m.text for m in self.jiji.memory.items))
        self.assertEqual([f["kind"] for f in facts_mod.of(self.world, "xue")], ["moved_out"])
        self.assertIn("Xue", builders.roster_directive())               # still a known name
        self.assertIn("town_left", [e.verb for e in self.engine.bus.events])

    def test_a_scheduled_turn_of_someone_gone_is_simply_dropped(self):
        self.engine._leave_town(self.xue, ["no_friends"])
        self.engine.scheduler.schedule("xue", NOW)
        asyncio.run(self.engine.tick())                                # no KeyError

    def test_they_may_come_back(self):
        self.engine._leave_town(self.xue, ["no_friends"])
        self.engine._return_to_town(self.xue)
        self.assertIn("xue", self.world.agents)
        self.assertEqual((self.xue.state.status, self.xue.state.location), ("here", self.xue.home))
        self.assertEqual([f["kind"] for f in facts_mod.of(self.world, "xue")], ["moved_out", "moved_in"])

    def test_the_daily_roll_decides(self):
        for o in self.world.agents:
            self.xue.rel(o).friendship = 10
        with only("leave", "xue"):
            self.engine._settle_population(False, {})
        self.assertEqual(list(self.world.gone), ["xue"])


class Arriving(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()

    def test_the_rules_refuse_a_persona_that_cannot_exist(self):
        bad = [("name", "ㄐㄐ", "name"), ("name", "Lin", "name"), ("name", "螢火", "name"),
               ("roman", "jiji", "roman"), ("roman", "Lin Qing", "roman"), ("roman", "park", "roman"),
               ("gender", "other", "gender"), ("age", 17, "age"), ("age", 71, "age"), ("age", "old", "age"),
               ("occupation", "astronaut", "occupation"), ("occupation", "shop_owner", "occupation"),
               ("personality", {"extraversion": 1.4}, "personality"),
               ("romantic_inclination", 2, "romantic_inclination"),
               ("orientation", {"same": -1, "other": 0.5}, "orientation"),
               ("reason", "", "reason"), ("traits", [], "traits")]
        for key, value, word in bad:
            clean, problems = pop.validate_persona(persona(**{key: value}), self.world)
            self.assertIsNone(clean, (key, value))
            self.assertTrue(any(word in p for p in problems), (key, value, problems))
        clean, problems = pop.validate_persona(persona(), self.world)
        self.assertEqual(problems, [])
        self.assertEqual(clean["roman"], "linqing")

    def test_a_newcomer_is_a_whole_resident_from_the_first_minute(self):
        before = set(self.world.agents)
        run(self.engine, self.engine._arrival_task)
        (new_id,) = set(self.world.agents) - before
        a = self.world.agents[new_id]
        self.assertTrue(pacing.NEWCOMER_AGE[0] <= a.profile.age <= pacing.NEWCOMER_AGE[1])
        self.assertEqual(a.relationships, {})                           # nobody knows them yet
        self.assertIn(a.home, pop.homes(self.world))
        self.assertEqual(a.state.location, a.home)
        self.assertTrue(any(e.action == "sleep" for e in a.routine.entries))
        self.assertTrue(any(m.kind == "biography" and "moved to this town" in m.text for m in a.memory.items))
        self.assertEqual([f["kind"] for f in facts_mod.of(self.world, new_id)], ["moved_in"])
        self.assertIn("town_arrived", [e.verb for e in self.engine.bus.events])
        self.assertIn(new_id, self.engine.scheduler._pending)

    def test_every_gender_defence_knows_the_new_name_at_once(self):
        run(self.engine, self.engine._arrival_task)
        a = next(x for x in self.world.agents.values() if x.state.arrived_day)
        self.assertIn(f"{a.id.capitalize()} ({a.name})", builders.roster_directive())
        self.assertIn(f"{a.name} is {a.profile.gender}", builders.roster_gender_directive())
        wrong = "he" if a.profile.gender == "female" else "she"
        right = "she" if a.profile.gender == "female" else "he"
        self.assertFalse(gender_ok(f"{a.id.capitalize()} said {wrong} would come by."))
        self.assertTrue(gender_ok(f"{a.id.capitalize()} said {right} would come by."))
        other = self.world.agents["jiji"]
        a.state.location = other.state.location = "park"
        plan = asyncio.run(self.engine.decisions.start_conversation(other, a, self.world, NOW))
        self.assertIn(a.id.capitalize(), plan.preview("jiji"))

    def test_a_rejected_persona_is_retried_with_the_reasons_and_nobody_stands_in(self):
        prompts = []

        class Res:
            parsed = persona(name="ㄐㄐ")

        async def generate(**kw):
            prompts.append(kw["messages"][-1]["content"])
            return Res()
        with unittest.mock.patch.object(self.engine.decisions.router, "generate", generate):
            clean = asyncio.run(self.engine.decisions.generate_persona(self.world, NOW))
        self.assertIsNone(clean)
        self.assertEqual(len(prompts), 1 + pacing.PERSONA_RETRIES)
        self.assertNotIn("REJECTED", prompts[0])
        self.assertIn("collides with an existing resident", prompts[1])

    def test_the_persona_text_goes_through_the_defences(self):
        seen = {}

        class Res:
            parsed = persona()

        async def generate(**kw):
            seen.update(kw)
            return Res()
        with unittest.mock.patch.object(self.engine.decisions.router, "generate", generate):
            asyncio.run(self.engine.decisions.generate_persona(self.world, NOW))
        system = seen["messages"][0]["content"]
        self.assertIn("Task: persona.", system)
        self.assertIn("is male", system)                       # the roster, so no name collides blind
        self.assertTrue(seen["no_floor"])

        class R:
            provider = "t"

            def __init__(self, **kw):
                self.parsed = persona(**kw)
        ok = seen["validate"]
        self.assertTrue(ok(R()))
        self.assertFalse(ok(R(reason="")))
        self.assertFalse(ok(R(self_description="林晴 has just arrived.")))      # themself by name
        before = builders.GATE_REJECTS.get("generation_gender", 0)
        self.assertFalse(ok(R(reason="I came because Jiji said she would hire me.")))   # Jiji is male
        self.assertEqual(builders.GATE_REJECTS.get("generation_gender", 0), before + 1)
        with unittest.mock.patch.object(builders, "_ROSTER", []):
            with self.assertRaises(builders.RosterNotLoadedError):
                ok(R())

    def test_the_weekly_roll_brings_someone_only_when_there_is_room(self):
        with only("arrive"):
            run(self.engine, lambda: self.engine._settle_population(True, {}))
        self.assertEqual(len(self.world.agents), 10)                     # ten adults, no empty shop: full
        self.engine._leave_town(self.world.agents["xue"], ["no_friends"])
        self.assertEqual(len(self.world.agents), 9)
        with only("arrive"):
            run(self.engine, lambda: self.engine._settle_population(True, {}))
        self.assertEqual(len(self.world.agents), 10)


class Shops(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()
        self.cafe = self.world.locations["cafe"]
        self.jiji = self.world.agents["jiji"]

    def test_weeks_of_loss_close_it_and_a_good_week_clears_the_count(self):
        for _ in range(pacing.SHOP_LOSS_WEEKS - 1):
            self.assertEqual(pop.book_week(self.world, {"cafe": 0.0, "bakery": 999.0}), ([], []))
        self.assertEqual(pop.book_week(self.world, {"cafe": 999.0, "bakery": 999.0}), ([], []))
        self.assertEqual(self.cafe.loss_weeks, 0)
        with no_dice():
            for _ in range(pacing.SHOP_LOSS_WEEKS):
                self.engine._settle_population(True, {"cafe": 0.0, "bakery": 999.0})
        self.assertTrue(self.cafe.vacant)
        self.assertEqual((self.cafe.owner, self.jiji.profile.occupation), ("", "Job Seeker"))
        self.assertIn("shop_closed", [f["kind"] for f in facts_mod.of(self.world, "jiji")])
        self.assertTrue(any("had to close" in m.text for m in self.jiji.memory.items))

    def test_staff_are_let_go_before_the_shop_itself_closes(self):
        xue = self.world.agents["xue"]
        xue.state.employer, xue.profile.daily_wage, xue.profile.occupation = "jiji", 30.0, "Cafe Staff"
        takings = pacing.SHOP_WEEKLY_UPKEEP + 100.0           # fine alone, a loss with a wage of 210 a week
        with no_dice():
            for _ in range(pacing.SHOP_LAYOFF_WEEKS):
                self.engine._settle_population(True, {"cafe": takings, "bakery": 999.0})
        self.assertEqual((xue.state.employer, xue.profile.occupation), ("", "Job Seeker"))
        self.assertEqual((self.cafe.vacant, self.cafe.owner, self.cafe.loss_weeks), (False, "jiji", 0))
        self.assertIn("laid_off", [e.verb for e in self.engine.bus.events])
        self.assertIn("transition", [f["kind"] for f in facts_mod.of(self.world, "xue")])
        with no_dice():
            for _ in range(pacing.SHOP_LOSS_WEEKS + 1):
                self.engine._settle_population(True, {"cafe": takings, "bakery": 999.0})
        self.assertFalse(self.cafe.vacant)                    # without the wage it is no longer losing

    def test_an_owner_who_goes_leaves_it_to_someone_who_can_cook_or_to_nobody(self):
        self.engine._leave_town(self.jiji, ["no_friends"])
        self.assertTrue(self.cafe.vacant)                               # nobody in town knows how
        world, engine = make_world()
        world.agents["xue"].state.skills["cooking"] = 2.0
        engine._leave_town(world.agents["jiji"], ["no_friends"])
        cafe = world.locations["cafe"]
        self.assertEqual((cafe.owner, cafe.vacant), ("xue", False))
        self.assertEqual(world.agents["xue"].profile.occupation, "Cafe Owner")
        self.assertTrue(any(e.action == "work" and e.location == "cafe" for e in world.agents["xue"].routine.entries))
        self.assertIn("shop_taken", [f["kind"] for f in facts_mod.of(world, "xue")])

    def test_a_newcomer_may_open_their_own_in_an_empty_one(self):
        self.engine._leave_town(self.jiji, ["no_friends"])
        self.assertIn("shop_owner", pop.offers(self.world))
        run(self.engine, self.engine._arrival_task)
        new = next(a for a in self.world.agents.values() if a.state.arrived_day)
        self.assertEqual((self.cafe.owner, self.cafe.vacant), (new.id, False))
        self.assertIn("shop_opened", [f["kind"] for f in facts_mod.of(self.world, new.id)])

    def test_an_empty_shop_serves_nobody(self):
        pop.vacate(self.world, self.cafe, NOW)
        eater = self.world.agents["azong"]
        home = eater.home
        eater.routine = Routine([RoutineEntry(0, "eat", "cafe"), RoutineEntry(23 * 60, "sleep", home)])
        eater.state.location = home
        now = NOW + 6 * 60
        obs = self.world.observe(eater, since_minute=now - 1, now=now)
        d = asyncio.run(self.engine.decisions.decide(eater, self.world, obs, now))
        self.assertNotEqual(d.target_location, "cafe")


class Illness(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()
        self.a = self.world.agents["azong"]
        self.doctor = self.world.agents["lengyue"]

    def test_small_and_rising_with_age(self):
        self.assertLess(pop.illness_chance(25), 0.01)
        self.assertGreater(pop.illness_chance(75), 2 * pop.illness_chance(25))
        self.assertGreater(pop.serious_chance(75), pop.serious_chance(30))
        self.assertGreater(pop.illness_death_chance(80), pop.illness_death_chance(30))

    def test_the_sick_stay_home_and_tire(self):
        pop.fall_ill(self.a, DAY, "s")
        work = RoutineEntry(9 * 60, "work", "office")
        over = pop.entry_override(self.a, work, DAY)
        self.assertEqual((over.action, over.location), ("rest", self.a.home))
        self.assertIsNone(pop.entry_override(self.a, RoutineEntry(23 * 60, "sleep", self.a.home), DAY))
        self.a.state.location = "market"
        now = NOW + 4 * 60
        obs = self.world.observe(self.a, since_minute=now - 1, now=now)
        d = asyncio.run(self.engine.decisions.decide(self.a, self.world, obs, now))
        self.assertEqual((d.action, d.target_location), ("move", self.a.home))
        energy = self.a.state.energy
        pop.sick_day(self.world, self.a)
        self.assertEqual(self.a.state.energy, energy - pacing.ILLNESS_ENERGY)

    def test_a_doctor_shortens_it_unless_the_doctor_is_ill_or_away(self):
        def days_ill(world, who):
            who.state.ill = {"since": DAY, "left": 8.0, "serious": False, "seen": False}
            n = 1
            while not pop.sick_day(world, who):
                n += 1
            return n
        with_doctor = days_ill(self.world, self.a)
        self.doctor.state.ill = {"since": DAY, "left": 99.0, "serious": False, "seen": False}
        without = days_ill(self.world, self.a)
        self.assertEqual((with_doctor, without), (5, 8))
        self.doctor.state.ill = {}
        pop.depart(self.world, self.doctor, "away", NOW)
        self.assertEqual(days_ill(self.world, self.a), 8)

    def test_the_daily_settlement_runs_an_illness_to_its_end(self):
        with only("ill", "azong"), unittest.mock.patch("backend.app.agents.population._roll", return_value=0.999999):
            self.engine._settle_population(False, {})
        self.assertTrue(self.a.state.ill)
        with no_dice():
            for _ in range(20):
                self.engine._settle_population(False, {})
        self.assertEqual(self.a.state.ill, {})
        verbs = [e.verb for e in self.engine.bus.events]
        self.assertEqual((verbs.count("fell_ill"), verbs.count("recovered")), (1, 1))
        self.assertEqual([f["kind"] for f in facts_mod.of(self.world, "azong")], ["illness", "illness"])


class Death(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()
        self.old = self.world.agents["kuaizheng"]
        self.friend = self.world.agents["oula"]
        self.friend.rel("kuaizheng").friendship = 85

    def test_only_age_and_serious_illness_at_realistic_rates(self):
        self.assertEqual(pop.age_death_chance(64), 0.0)
        yearly = lambda age: 1 - (1 - pop.age_death_chance(age)) ** 365   # noqa: E731
        self.assertAlmostEqual(yearly(65), pacing.DEATH_AGE_YEARLY_P, delta=0.002)
        self.assertAlmostEqual(yearly(81), 4 * pacing.DEATH_AGE_YEARLY_P, delta=0.01)
        self.assertLess(pop.illness_death_chance(30), 0.05)
        here = os.path.dirname(pop.__file__)
        src = open(os.path.join(here, "..", "simulation", "engine.py"), encoding="utf-8").read()
        self.assertEqual(sorted(set(re.findall(r'self\._die\(\w+, "(\w+)"\)', src))), ["age", "illness"])

    def test_a_death_and_what_it_leaves(self):
        self.old.state.money = 500
        work = self.engine._start_work(self.old, {"name": "a carved box", "category": "craft", "size": "small",
                                                  "location": "park", "with": "", "for": ""})
        work["status"] = "completed"
        wish = wishes_mod.Wish(id="w1", owner="oula", scale="minor", status="active", created_on=30, title="t",
                               requirements=[wishes_mod.Requirement("talk_count", "kuaizheng", 3)])
        self.friend.wishes.append(wish)
        mood = self.friend.state.mood_valence
        run(self.engine, lambda: self.engine._die(self.old, "age"))
        dead = self.world.gone["kuaizheng"]
        self.assertEqual((dead.state.status, dead.state.death_cause), ("dead", "age"))
        self.assertNotIn("kuaizheng", self.world.agents)                 # no longer acts
        self.assertIn(work, self.world.works)                            # what they made remains
        self.assertIn(f"{dead.name} is male", builders.roster_gender_directive())   # name + gender kept
        self.assertEqual((wish.status, wish.outcome_reason), ("failed", GONE_REASON))
        self.assertEqual(self.friend.state.mourning["for"], "kuaizheng")
        self.assertLess(self.friend.state.mood_valence, mood)
        grief = [m for m in self.friend.memory.items if m.kind == "biography" and "death" in (m.tags or [])]
        self.assertEqual(len(grief), 1)
        self.assertEqual([f["kind"] for f in facts_mod.of(self.world, "kuaizheng")][-1], "death")
        self.assertIn("death", [f["kind"] for f in facts_mod.of(self.world, "oula")])
        self.assertIn("died", [e.verb for e in self.engine.bus.events])

    def test_mourning_sets_the_work_down_for_a_few_days_and_then_lifts(self):
        run(self.engine, lambda: self.engine._die(self.old, "illness"))
        work = RoutineEntry(9 * 60, "work", "office")
        self.assertEqual(pop.entry_override(self.friend, work, DAY + 1).action, "rest")
        self.assertIsNone(pop.entry_override(self.friend, work, DAY + pacing.MOURNING_HOME_DAYS + 1))
        with no_dice():
            self.engine.now = NOW + (pacing.MOURNING_DAYS + 1) * DAY_MIN
            self.engine._settle_population(False, {})
        self.assertEqual(self.friend.state.mourning, {})

    def test_the_mourning_memory_goes_through_the_defences_and_falls_back_plainly(self):
        seen = {}

        async def generate(**kw):
            seen.update(kw)
            raise RuntimeError("all providers down")
        with unittest.mock.patch.object(self.engine.decisions.router, "generate", generate):
            run(self.engine, lambda: self.engine._die(self.old, "age"))
        system = seen["messages"][0]["content"]
        self.assertIn("is male", system)
        self.assertIn("Task: mourning.", system)
        self.assertTrue(seen["no_floor"])

        class R:
            provider = "t"

            def __init__(self, text):
                self.parsed = {"memory": text}
        ok = seen["validate"]
        self.assertTrue(ok(R("Kuaizheng is gone. He always had time for me.")))
        before = builders.GATE_REJECTS.get("generation_gender", 0)
        self.assertFalse(ok(R("Kuaizheng is gone. She always had time for me.")))
        self.assertEqual(builders.GATE_REJECTS.get("generation_gender", 0), before + 1)
        self.assertFalse(ok(R(f"{self.friend.name} will miss him.")))        # never themself by name
        self.assertFalse(ok(R("")))
        grief = [m for m in self.friend.memory.items if "death" in (m.tags or [])]
        self.assertEqual(len(grief), 1)                                      # the plain rule-built line
        self.assertIn("has died", grief[0].text)
        with unittest.mock.patch.object(builders, "_ROSTER", []):
            with self.assertRaises(builders.RosterNotLoadedError):
                asyncio.run(self.engine.decisions.write_mourning(self.friend, self.world, self.old, "age", NOW))


class NewLife(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()
        self.a, self.b = self.world.agents["xixi"], self.world.agents["aisi"]
        self.a.profile.age, self.b.profile.age = 30, 29
        for x, y in ((self.a, self.b), (self.b, self.a)):
            r = x.rel(y.id)
            r.romance, r.friendship, r.romance_stage = 90, 90, "partners"
            r.romance_stage_minute = NOW - (pacing.NEWLIFE_PARTNER_DAYS + 1) * DAY_MIN

    def test_only_long_standing_partners_who_share_a_home(self):
        self.assertEqual(self.a.home, self.b.home)
        self.assertEqual([{x.id, y.id} for x, y in pop.couples(self.world, NOW)], [{"xixi", "aisi"}])
        self.a.rel("aisi").romance_stage_minute = NOW - DAY_MIN
        self.b.rel("xixi").romance_stage_minute = NOW - DAY_MIN
        self.assertEqual(pop.couples(self.world, NOW), [])

    def test_each_ones_willingness_is_their_own(self):
        self.a.profile.personality.update(agreeableness=1.0, neuroticism=0.0)
        self.b.profile.personality.update(agreeableness=0.0, neuroticism=1.0)
        yes = sum(pop.willing(self.a, "s", p) for p in range(200))
        no = sum(pop.willing(self.b, "s", p) for p in range(200))
        self.assertGreater(yes, 140)
        self.assertLess(no, 30)

    def test_a_birth_is_a_family_member_not_a_resident(self):
        self.assertTrue(pop.can_bear(self.a, self.b))
        residents = set(self.world.agents)
        self.engine._birth(self.a, self.b)
        (baby,) = self.world.family
        self.assertEqual(baby["parents"], ["xixi", "aisi"])
        self.assertEqual(set(self.world.agents), residents)              # nobody new acts
        self.assertEqual(self.a.state.newborn_until, DAY + pacing.NEWBORN_DAYS)
        for who in ("xixi", "aisi"):
            self.assertEqual([f["kind"] for f in facts_mod.of(self.world, who)], ["new_life"])
        self.assertIn("child_born", [e.verb for e in self.engine.bus.events])
        energy = self.a.state.energy
        with no_dice():
            self.engine._settle_population(False, {})
        self.assertEqual(self.a.state.energy, energy - pacing.NEWBORN_ENERGY)

    def test_a_couple_past_bearing_adopt_and_the_child_is_a_resident(self):
        woman = self.a if self.a.profile.gender == "female" else self.b
        woman.profile.age = pacing.NEWLIFE_BIRTH_MAX_AGE + 5
        self.assertFalse(pop.can_bear(self.a, self.b))
        run(self.engine, lambda: self.engine._arrival_task(("xixi", "aisi")))
        child = next(a for a in self.world.agents.values() if a.state.guardians)
        self.assertTrue(pacing.CHILD_AGE[0] <= child.profile.age <= pacing.CHILD_AGE[1])
        self.assertEqual((child.home, child.state.money, child.profile.daily_wage), (self.a.home, 0.0, 0.0))
        self.assertFalse(any(e.action == "work" for e in child.routine.entries))
        self.assertEqual(child.state.guardians, ["xixi", "aisi"])
        self.assertIn("new_life", [f["kind"] for f in facts_mod.of(self.world, "xixi")])
        self.assertIn("child_adopted", [e.verb for e in self.engine.bus.events])

    def test_the_weekly_roll_needs_both_willing(self):
        for wa, wb, expect in ((True, False, 0), (True, True, 1)):
            self.world.family.clear()
            with only("newlife"), unittest.mock.patch.object(
                    pop, "willing", side_effect=lambda ag, s, p: wa if ag.id == "xixi" else wb):
                run(self.engine, lambda: self.engine._settle_population(True, {}))
            self.assertEqual(len(self.world.family), expect)


class Minors(unittest.TestCase):
    """A child is never in the romance line: not as the one who feels, not as the one
    felt for, not in an option, not in a prompt section."""

    def setUp(self):
        self.world, self.engine = make_world()
        run(self.engine, lambda: self.engine._arrival_task(("xixi", "aisi")))
        self.child = next(a for a in self.world.agents.values() if a.state.guardians)
        self.adult = self.world.agents["jiji"]

    def test_never_an_eligible_pair_whatever_the_numbers_say(self):
        self.assertEqual(self.child.profile.romantic_inclination, 0.0)
        self.assertEqual(self.child.profile.orientation_bias, {"same": 0.0, "other": 0.0})
        self.child.profile.romantic_inclination = 1.0                     # even if a bug set it
        for x, y in ((self.child, self.adult), (self.adult, self.child)):
            self.assertFalse(romance_mod.eligible_pair(x, y))

    def test_no_romance_option_names_or_comes_from_a_child(self):
        self.child.profile.romantic_inclination = 1.0
        for x, y in ((self.child, self.adult), (self.adult, self.child)):
            r = x.rel(y.id)
            r.romance, r.friendship, r.romance_stage = 99, 99, "crushing"
        self.assertEqual(life_mod.romance_candidates(self.child, self.world, NOW), [])
        for a in self.world.agents.values():
            self.assertFalse(any(c.target == self.child.id
                                 for c in life_mod.romance_candidates(a, self.world, NOW)), a.id)

    def test_romance_never_grows_toward_or_from_a_child(self):
        self.child.profile.romantic_inclination = 1.0
        self.child.rel("jiji").friendship = self.adult.rel(self.child.id).friendship = 95
        for _ in range(20):
            self.engine.decisions._grow_romance(self.adult, self.child, self.world, 1.0, True, NOW)
        self.assertEqual((self.adult.rel(self.child.id).romance, self.child.rel("jiji").romance), (0.0, 0.0))

    def test_no_romance_wording_reaches_a_prompt_with_a_child_in_it(self):
        for x, y in ((self.child, self.adult), (self.adult, self.child)):
            x.rel(y.id).romance_stage, x.rel(y.id).romance = "crushing", 99
        self.child.state.location = self.adult.state.location = "park"
        plan = asyncio.run(self.engine.decisions.start_conversation(self.adult, self.child, self.world, NOW))
        for seat in ("jiji", self.child.id):
            user = plan.preview(seat).lower()
            for word in ("feelings for", "dating", "romantic", "you two are partners", "a couple"):
                self.assertNotIn(word, user, (seat, word))

    def test_a_child_does_not_leave_town_run_a_shop_or_get_rolled_for_old_age(self):
        self.assertNotIn(self.child, pop.adults(self.world))
        self.assertEqual(pop.age_death_chance(self.child.profile.age), 0.0)
        self.child.state.skills["cooking"] = 5.0
        pop.vacate(self.world, self.world.locations["cafe"], NOW)
        self.assertIsNone(pop.takeover_candidate(self.world, self.world.locations["cafe"]))


class Persisting(unittest.TestCase):
    def test_population_rides_the_snapshot(self):
        world, engine = make_world()
        run(engine, engine._arrival_task)
        new = next(a for a in world.agents.values() if a.state.arrived_day)
        engine._leave_town(world.agents["jiji"], ["no_friends"])
        run(engine, lambda: engine._die(world.agents["kuaizheng"], "age"))
        world.family.append({"name": "小禾", "gender": "female", "born_day": DAY, "parents": ["xixi", "aisi"]})
        payload = snapshot_mod.capture(engine, world, engine.decisions)

        world2, engine2 = make_world()                       # a fresh process: the seed's ten on the roster
        self.assertNotIn(new.name, builders.roster_gender_directive())
        snapshot_mod.restore(payload, engine2, world2, engine2.decisions)
        self.assertEqual(set(world2.agents), set(world.agents))
        self.assertEqual({k: v.state.status for k, v in world2.gone.items()}, {"jiji": "away", "kuaizheng": "dead"})
        again = world2.agents[new.id]
        self.assertEqual((again.name, again.profile.gender, again.profile.age, again.home),
                         (new.name, new.profile.gender, new.profile.age, new.home))
        self.assertEqual(again.profile.personality, new.profile.personality)
        self.assertEqual(world2.family, world.family)
        self.assertTrue(world2.locations["cafe"].vacant)
        self.assertIn(f"{new.name} is {new.profile.gender}", builders.roster_gender_directive())
        self.assertIn("Jiji", builders.roster_directive())   # gone, still a known name

    def test_an_old_snapshot_is_the_seeded_ten_all_here(self):
        world, engine = make_world()
        payload = snapshot_mod.capture(engine, world, engine.decisions)
        old = dict(payload, schema_version=16)
        for k in ("gone", "family", "facts", "works"):
            old.pop(k)
        for a in old["agents"].values():
            a.pop("profile_full")
            for k in ("ill", "mourning", "away_since", "guardians", "status"):
                a["state"].pop(k, None)
        for loc in old["locations"].values():
            for k in ("owner", "vacant", "loss_weeks", "name_zh"):
                loc.pop(k)
        world2, engine2 = make_world()
        snapshot_mod.restore(old, engine2, world2, engine2.decisions)
        self.assertEqual(len(world2.agents), 10)
        self.assertEqual((world2.gone, world2.family), ({}, []))
        self.assertEqual(world2.locations["cafe"].owner, "jiji")
        self.assertTrue(all(a.state.status == "here" for a in world2.agents.values()))


if __name__ == "__main__":
    unittest.main()
