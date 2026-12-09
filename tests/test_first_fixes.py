"""The first round of fixes after the town came alive (docs/watch-reports/2026-12-10-first-fixes.md):
a closure that knows what just happened, a turned-down scene that keeps its
consequences, an occasional catchphrase, a project gate, a couple that reads as a
couple, talks that settle things, and an outing both sides hold."""
from __future__ import annotations

import asyncio
import os
import unittest
from types import SimpleNamespace
from unittest import mock

from backend.app.agents import bonds as bonds_mod
from backend.app.agents import chapters as chapters_mod
from backend.app.agents import dayplan as dayplan_mod
from backend.app.agents import facts as facts_mod
from backend.app.agents import romance as romance_mod
from backend.app.agents import texts
from backend.app.agents import wishes as wishes_mod
from backend.app.agents import works as works_mod
from backend.app.agents.wishes import Requirement, Wish
from backend.app.llm.prompts import builders
from backend.app.simulation.engine import DAY_MIN

from tests.test_life_events import NOW, fond, make_world

DAY = NOW // DAY_MIN + 1


def couple(world, engine, a="aisi", b="xixi", since_day=DAY - 4):
    x, y = world.agents[a], world.agents[b]
    for p, q in ((x, y), (y, x)):
        r = fond(p, q, romance=75, friendship=90, stage="dating")
        r.romance_stage_minute = (since_day - 1) * DAY_MIN
    ev = SimpleNamespace(verb="romance_dating", actor=b, target=a, location="park", minute=(since_day - 1) * DAY_MIN)
    for f in facts_mod.from_event(ev):
        engine.record_fact(f)
    return x, y


def ctx_text(engine, world, me, other):
    me.state.location = other.state.location = "park"
    plan = asyncio.run(engine.decisions.start_conversation(me, other, world, NOW))
    return plan, plan.preview(me.id)


class ClosureKnowsWhatHappened(unittest.TestCase):
    def test_the_closure_prompt_carries_the_event_that_closed_it(self):
        world, engine = make_world()
        xue = world.agents["xue"]
        engine.record_fact(facts_mod.make("transition", "xue", texts.T("fact_transition", what="辭掉了工作"),
                                          NOW - 30, source="transition:quit_job:x"))
        ch = chapters_mod.Chapter(id="c1", chapter_type="pursuit", title="決定要不要辭職", goal="想清楚要不要辭掉工作",
                                  narrative="", started_on=1)
        out = chapters_mod.closure_facts(xue, world, ch, NOW, "辭去了工作")
        self.assertTrue(any("辭掉了工作" in x for x in out["cause"]))
        material = {**chapters_mod.closure_material(xue, world, ch, NOW), **out}
        prompt = builders.chapter_closure_prompt(xue, material, "completed", [])[1]["content"]
        self.assertIn("What just happened", prompt)
        self.assertIn("辭掉了工作", prompt)
        self.assertIn("never say it is still undecided", prompt)

    def test_an_old_fact_is_record_not_cause(self):
        world, engine = make_world()
        xue = world.agents["xue"]
        engine.record_fact(facts_mod.make("wish_completed", "xue", "完成了心願「去市集」", NOW - 3 * DAY_MIN,
                                          source="wish:old"))
        ch = chapters_mod.Chapter(id="c1", chapter_type="pursuit", title="t", goal="g", narrative="", started_on=1)
        out = chapters_mod.closure_facts(xue, world, ch, NOW)
        self.assertEqual(out["cause"], [])
        self.assertTrue(any("去市集" in x for x in out["facts"]))


class TurnedDownKeepsItsConsequences(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()
        self.d = self.engine.decisions
        self.oula, self.jiji = self.world.agents["oula"], self.world.agents["jiji"]
        fond(self.oula, self.jiji, romance=70)
        self.jiji.rel("oula").romance = 20                      # jiji does not feel the same
        self.oula.state.pending_confession = "jiji"

    def test_both_sides_know_what_comes_after_and_no_plans_are_made(self):
        plan, mine = ctx_text(self.engine, self.world, self.oula, self.jiji)
        theirs = plan.preview("jiji")
        self.assertFalse(plan.confession["accepted"])
        self.assertIn("awkward between you two for a while", mine)
        self.assertIn("this conversation makes no plans", theirs)
        self.assertIn("don't say it brings you closer", theirs)
        turns = [{"speaker_id": "oula", "text": "x", "plan": {"place": "潮汐咖啡館", "day": "tomorrow", "hour": 10}},
                 {"speaker_id": "jiji", "text": "y", "plan": {"place": "潮汐咖啡館", "day": "tomorrow", "hour": 10}}]
        self.assertIsNone(self.d._promise_from(plan, self.world, turns, NOW))

    def test_afterwards_the_two_know_where_they_stand(self):
        self.d._settle_confession(self.world, {"kind": "confess", "from": "oula", "to": "jiji", "accepted": False}, NOW)
        ev = SimpleNamespace(verb="romance_rejected", actor="oula", target="jiji", location="cafe", minute=NOW)
        for f in facts_mod.from_event(ev):
            self.engine.record_fact(f)
        later = NOW + DAY_MIN
        a = bonds_mod.standing_lines(self.oula, self.jiji, self.world, later)
        b = bonds_mod.standing_lines(self.jiji, self.oula, self.world, later)
        self.assertIn(texts.T("stand_rejected_me", day=DAY), a)
        self.assertIn(texts.T("stand_rejected_them", day=DAY), b)
        self.assertEqual(bonds_mod.standing_lines(self.oula, self.jiji, self.world, NOW + 8 * DAY_MIN), [])

    def test_a_breakup_scene_makes_no_plans_either(self):
        x, y = couple(self.world, self.engine, "oula", "lengyue")
        x.state.pending_breakup = "lengyue"
        plan, _ = ctx_text(self.engine, self.world, x, y)
        self.assertEqual(plan.confession["kind"], "breakup")
        self.assertTrue(self.d._no_plans_scene(plan))


    def test_a_falling_out_that_did_not_mend_makes_no_plans(self):
        plan, _ = ctx_text(self.engine, self.world, self.oula, self.jiji)
        plan.confession = {"kind": "reconcile", "from": "oula", "to": "jiji", "failed": True}
        self.assertTrue(self.d._no_plans_scene(plan))
        plan.confession["failed"] = False                           # made up: they may plan again
        self.assertFalse(self.d._no_plans_scene(plan))


class Catchphrase(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()
        self.d = self.engine.decisions
        self.oula, self.jiji = self.world.agents["oula"], self.world.agents["jiji"]
        self.oula.state.location = self.jiji.state.location = "cafe"

    def test_it_is_data_not_part_of_the_style(self):
        self.assertEqual(self.oula.profile.catchphrase, "跟你說——")
        self.assertNotIn("跟你說", self.oula.profile.speech_style)

    def test_once_at_most_and_only_in_the_speakers_opening_line(self):
        plan = asyncio.run(self.d.start_conversation(self.oula, self.jiji, self.world, NOW))
        self.assertTrue(self.d._catchphrase_ok(plan, self.oula))
        self.assertFalse(self.d._catchphrase_ok(plan, self.jiji))           # no tic of his own
        plan.turns.append({"speaker_id": "oula", "text": "嗨"})
        self.assertFalse(self.d._catchphrase_ok(plan, self.oula))           # past his first line
        text, used = self.d._keep_catchphrase("跟你說——今天好熱。跟你說——真的。", "跟你說——", True)
        self.assertEqual(text.count("跟你說"), 1)
        self.assertTrue(used)
        text, used = self.d._keep_catchphrase("跟你說——今天好熱。", "跟你說——", False)
        self.assertEqual(text, "今天好熱。")
        self.assertFalse(used)
        # the same words inside an ordinary sentence are not the tic
        self.assertEqual(self.d._keep_catchphrase("我跟你說過這件事。", "跟你說——", False)[0], "我跟你說過這件事。")

    def test_never_in_a_scene_that_matters(self):
        fond(self.oula, self.jiji, romance=70)
        self.oula.state.pending_confession = "jiji"
        plan = asyncio.run(self.d.start_conversation(self.oula, self.jiji, self.world, NOW))
        self.assertFalse(self.d._catchphrase_ok(plan, self.oula))
        self.assertIn("is not for this line", builders.dialogue_turn_prompt(
            {**plan.ctx["oula"], "catchphrase_ok": False}, [], 1, 8, 4)[1]["content"])

    def test_not_while_in_mourning(self):
        plan = asyncio.run(self.d.start_conversation(self.oula, self.jiji, self.world, NOW))
        self.jiji.state.mourning = {"for": "x", "until": DAY + 5, "home_until": DAY}
        self.assertFalse(self.d._catchphrase_ok(plan, self.oula))


class ProjectsAlreadyMade(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()
        self.xixi = self.world.agents["xixi"]
        self.xixi.state.money = 500
        self.done, _ = works_mod.new(self.world, self.xixi, {"name": "感測器讀取小程式", "category": "program",
                                                           "size": "small", "location": "park"}, NOW)
        self.done["status"], self.done["completed_day"] = "completed", DAY - 1

    def test_the_same_name_is_a_repeat_a_new_step_is_not(self):
        hit, score = works_mod.duplicate_of(self.world, "xixi", "感測器讀取小程式")
        self.assertIs(hit, self.done)
        self.assertEqual(score, 1.0)
        _, score = works_mod.duplicate_of(self.world, "xixi", "給公園長椅的木頭書架")
        self.assertLess(score, 0.35)
        self.done["status"] = "failed"                                  # trying again is not a repeat
        self.assertIsNone(works_mod.duplicate_of(self.world, "xixi", "感測器讀取小程式")[0])

    def test_the_morning_plan_sends_a_repeat_back_with_the_original(self):
        d = self.engine.decisions
        calls = []

        async def fake_generate(**kw):
            calls.append(kw["messages"][-1]["content"])
            name = "感測器讀取小程式" if len(calls) == 1 else "感測器資料的圖表網頁"
            return SimpleNamespace(parsed={"intent": "想做點東西", "nothing_special": False, "slots": [],
                                           "project": {"from": 14, "to": 16, "name": name, "category": "program",
                                                       "size": "small", "place": "螢火公園"}, "actions": []},
                                   provider="t", model="t")
        d.router.generate = fake_generate
        with mock.patch.dict(os.environ, {"AI_TOWN_LANG": "zh-TW"}):   # zh names are the native case
            plan = asyncio.run(d.plan_day(self.xixi, self.world, DAY + 1, NOW + DAY_MIN))
        self.assertEqual(len(calls), 2)
        self.assertIn("感測器讀取小程式", calls[1].split("refused", 1)[1])   # the original, fed back
        self.assertEqual(plan["project"]["new"]["name"], "感測器資料的圖表網頁")
        self.assertEqual(d.gate_stats["repeat_projects"], 1)

    def test_a_repeat_under_way_is_cancelled_with_a_memory(self):
        dup, _ = works_mod.new(self.world, self.xixi, {"name": "感測器讀取小程式", "category": "program",
                                                      "size": "small", "location": "park"}, NOW)
        works_mod.cancel(self.world, dup, self.done, NOW)
        self.assertEqual(dup["status"], "cancelled")
        self.assertIn(dup, self.world.works)                            # kept on the record
        self.assertIn("感測器讀取小程式", self.xixi.memory.items[-1].text)
        self.assertIsNone(works_mod.current(self.world, "xixi"))


class ACoupleReadsAsACouple(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()
        self.aisi, self.xixi = couple(self.world, self.engine)

    def test_the_dialogue_has_its_own_section_with_day_and_who_spoke_first(self):
        _, mine = ctx_text(self.engine, self.world, self.aisi, self.xixi)
        self.assertIn("Where you and", mine)
        self.assertIn("Where you and", mine)
        self.assertTrue("said it first" in mine or "先開的口" in mine)
        self.assertTrue(f"Day {DAY - 4}" in mine or f"第 {DAY - 4} 天" in mine)

    def test_morning_wishes_and_reflection_see_it(self):
        mat = dayplan_mod.material(self.aisi, self.world, self.engine.decisions, DAY)
        self.assertEqual(mat["partner"], self.xixi.name)
        self.assertIn("are together", builders.day_plan_prompt(self.aisi, mat)[1]["content"])
        wm = wishes_mod.generation_material(self.aisi, self.world, DAY)
        self.assertTrue(wm["standing"])
        p = builders.reflection_prompt(self.aisi, ["x"], [], ["和希希:你們是一對戀人"])[1]["content"]
        self.assertIn("Where you stand with people", p)

    def test_a_minor_never_gets_a_romance_line(self):
        kid = self.world.agents["long"]
        kid.profile.age = 15
        fond(kid, self.aisi, stage="crushing")
        self.assertEqual(bonds_mod.standing_lines(kid, self.aisi, self.world, NOW), [])


class TalksThatSettleThings(unittest.TestCase):
    def setUp(self):
        self.world, self.engine = make_world()
        self.d = self.engine.decisions
        self.aisi, self.lengyue = self.world.agents["aisi"], self.world.agents["lengyue"]
        self.wish = Wish(id="w1", owner="aisi", title="把冷月和ㄐㄐ的誤會當面說開", statement="我想當面把誤會說開",
                         motivation="", scale="minor", status="active", created_on=DAY - 9, expires_on=DAY + 5,
                         requirements=[Requirement(kind="meetups_kept", target="lengyue", threshold=1)])
        self.aisi.wishes.append(self.wish)

    def test_seeking_them_for_a_wish_and_talking_is_a_meeting_kept(self):
        self.aisi.state.seek_wish = {"wish": "w1", "who": "lengyue", "minute": NOW}
        self.d._count_sought_meeting(self.aisi, self.lengyue, NOW + 20)
        self.assertEqual(self.wish.requirements[0].progress, 1)
        self.assertIsNone(self.aisi.state.seek_wish)
        self.d._count_sought_meeting(self.aisi, self.lengyue, NOW + 30)       # once per seeking
        self.assertEqual(self.wish.requirements[0].progress, 1)

    def test_a_talk_at_stake_is_judged_and_a_settled_talk_out_completes_the_wish(self):
        self.aisi.state.location = self.lengyue.state.location = "park"
        plan = asyncio.run(self.d.start_conversation(self.aisi, self.lengyue, self.world, NOW))
        self.assertEqual([m["ref"] for m in plan.matters], ["w1"])
        self.assertTrue(plan.matters[0]["talk_out"])
        plan.turns = [{"speaker": "艾斯", "text": "a"}, {"speaker": "冷月", "text": "b"}]

        async def fake(**kw):
            self.assertIn("把冷月和ㄐㄐ的誤會當面說開", kw["messages"][1]["content"])
            return SimpleNamespace(parsed={"matter": "w1", "result": "settled"}, provider="t", model="t")
        self.d.router.generate = fake
        out = asyncio.run(self.d.judge_talk(plan, self.world))
        self.engine._apply_talk_outcome(plan, out, NOW + 30)
        self.assertEqual(self.wish.status, "completed")
        for who, other in (("aisi", "lengyue"), ("lengyue", "aisi")):
            f = facts_mod.of(self.world, who, ("talk",))
            self.assertEqual(len(f), 1)
            self.assertEqual(f[0]["other"], other)
        # the wish's wording is Aisi's own: Lengyue's record does not carry it
        self.assertIn("誤會", facts_mod.of(self.world, "aisi", ("talk",))[0]["text"])
        self.assertNotIn("誤會", facts_mod.of(self.world, "lengyue", ("talk",))[0]["text"])
        self.assertNotIn("誤會", self.lengyue.memory.items[-1].text)
        verbs = [e.verb for e in self.engine.bus.events]
        self.assertIn("talk_settled", verbs)
        ev = next(e for e in self.engine.bus.events if e.verb == "talk_settled")
        self.assertEqual(ev.text, "")                                          # the matter stays private
        # the next time they talk, it is known to be settled
        _, again = ctx_text(self.engine, self.world, self.aisi, self.lengyue)
        self.assertIn("Already talked out with", again)

    def test_a_settled_matter_is_not_at_stake_again(self):
        self.wish.title, self.wish.statement = "和冷月一起去市集", "想和冷月一起去市集"   # not a talk-out wish
        self.aisi.state.location = self.lengyue.state.location = "park"
        plan = asyncio.run(self.d.start_conversation(self.aisi, self.lengyue, self.world, NOW))
        self.engine._apply_talk_outcome(plan, {**plan.matters[0], "result": "settled"}, NOW + 30)
        self.assertEqual(self.wish.status, "active")                           # settled, but not a talk-out wish
        again = asyncio.run(self.d.start_conversation(self.aisi, self.lengyue, self.world, NOW + 120))
        self.assertEqual(again.matters, [])

    def test_a_breakdown_is_a_setback_not_a_completion(self):
        self.aisi.state.location = self.lengyue.state.location = "park"
        plan = asyncio.run(self.d.start_conversation(self.aisi, self.lengyue, self.world, NOW))
        out = {**plan.matters[0], "result": "broke_down"}
        self.engine._apply_talk_outcome(plan, out, NOW + 30)
        self.assertEqual(self.wish.status, "active")
        self.assertTrue(facts_mod.of(self.world, "lengyue", ("talk",)))
        self.assertIn("talk_broke_down", [e.verb for e in self.engine.bus.events])

    def test_nothing_at_stake_means_no_judgement(self):
        jiji, ange = self.world.agents["jiji"], self.world.agents["ange"]
        jiji.wishes.clear(); ange.wishes.clear()
        jiji.chapter = ange.chapter = None
        jiji.state.location = ange.state.location = "cafe"
        plan = asyncio.run(self.d.start_conversation(jiji, ange, self.world, NOW))
        self.assertEqual(plan.matters, [])
        self.assertIsNone(asyncio.run(self.d.judge_talk(plan, self.world)))


class AnOutingBothHold(unittest.TestCase):
    def test_a_clear_yes_makes_it_both_sides_and_names_who_they_go_to_see(self):
        world, engine = make_world()
        d = engine.decisions
        aisi, xixi = world.agents["aisi"], world.agents["xixi"]
        aisi.state.location = xixi.state.location = "park"
        plan = asyncio.run(d.start_conversation(aisi, xixi, world, NOW))
        turns = [{"speaker_id": "aisi", "text": "明天一起去找冷月?",
                  "plan": {"place": "潮汐咖啡館", "day": "tomorrow", "hour": 10, "with": "冷月"}},
                 {"speaker_id": "xixi", "text": "好,一起去。", "plan": None, "accepts": True}]
        beat = d._promise_from(plan, world, turns, NOW)
        self.assertIsNotNone(beat)
        for x in (aisi, xixi):
            self.assertEqual(x.state.pending_meetup["with"], "lengyue")
            self.assertIn("{agent:lengyue}", x.memory.items[-1].text)

    def test_no_yes_no_outing(self):
        world, engine = make_world()
        d = engine.decisions
        aisi, xixi = world.agents["aisi"], world.agents["xixi"]
        aisi.state.location = xixi.state.location = "park"
        plan = asyncio.run(d.start_conversation(aisi, xixi, world, NOW))
        turns = [{"speaker_id": "aisi", "text": "a", "plan": {"place": "潮汐咖啡館", "day": "tomorrow", "hour": 10}},
                 {"speaker_id": "xixi", "text": "再說吧", "plan": None, "accepts": False}]
        self.assertIsNone(d._promise_from(plan, world, turns, NOW))
        self.assertIsNone(xixi.state.pending_meetup)


if __name__ == "__main__":
    unittest.main()
