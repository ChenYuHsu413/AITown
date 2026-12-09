"""World text in the town's own language.

Two jobs, both keyed by the generation language (``builders.lang_is_zh()``):

1. **The rule-layer text catalogue.** Every memory, narrative and fallback line the
   rules write lives here once, in English and in Traditional Chinese. A zh-native
   town writes Chinese at the source -- nothing is translated afterwards -- while an
   English run (and every English test) gets byte-for-byte the text it always had.
   Placeholders ({agent:id}, {loc:id}, {landmark:id}) are structure, not language,
   and stay as they are in both.

2. **Language-aware word matching.** The rules match text by shared words (a theme,
   a worry, a goal). Chinese has no spaces, so ``text.split()`` sees a whole
   sentence as one word and every such match silently stops firing. ``word_set``
   keeps the old English behaviour exactly and adds CJK character bigrams (minus
   bigrams built on function characters), so the same ">= 2 shared words" rules
   work in both languages.
"""

from __future__ import annotations

import re

from ..llm.prompts import builders

_CJK = re.compile(r"[㐀-䶿一-鿿豈-﫿]")
_CJK_RUN = re.compile(r"[㐀-䶿一-鿿豈-﫿]+")
# Characters that carry grammar rather than topic: a bigram touching one says
# nothing about what a sentence is about ("我們", "的光", "了一").
_ZH_FUNCTION = set("的了是我你妳他她它們在和與跟也都就很不沒有這那個一著把被讓給對要會說想得地嗎呢吧啊呀喔哦嗯又還再才已經更最而且但或所以因為如果自己什麼怎麼")


def zh_native() -> bool:
    return builders.lang_is_zh()


def has_cjk(text: str) -> bool:
    return bool(_CJK.search(text or ""))


def cjk_bigrams(text: str) -> set[str]:
    out: set[str] = set()
    for run in _CJK_RUN.findall(text or ""):
        for i in range(len(run) - 1):
            bg = run[i:i + 2]
            if not (_ZH_FUNCTION & set(bg)):
                out.add(bg)
    return out


def word_set(text: str, strip: str = ".,;:!?'\"") -> set[str]:
    """Lower-case words of ``text`` (split on whitespace, ``strip`` trimmed -- exactly
    the old English matching) plus its CJK topic bigrams."""
    words = {w.strip(strip).lower() for w in (text or "").split()}
    return words | cjk_bigrams(text)


_PLACEHOLDER = re.compile(r"\{(?:agent|loc|landmark):([^}]+)\}")


def tokens(text: str) -> set[str]:
    """Search tokens for Chinese (or mixed) text: placeholder ids, latin words, CJK
    topic bigrams, and the id of every resident named by their zh name -- so "安哥",
    "{agent:ange}" and "Ange" all meet on "ange". (A one-character or bopomofo name
    like 雪 / ㄐㄐ yields no bigram; the roster pass is what makes it findable.)
    Callers use it only for text with CJK in it; pure English keeps its old matching."""
    t = text or ""
    out = {m.lower() for m in _PLACEHOLDER.findall(t)}
    rest = _PLACEHOLDER.sub(" ", t)
    out |= set(re.findall(r"[a-z0-9]{2,}", rest.lower()))
    out |= cjk_bigrams(rest)
    for en, zh in builders.roster_pairs():
        if zh and zh in rest:
            out.add(en.lower())
    return out


def name_query(agent_id: str) -> str:
    """A memory query for "things about this person": the capitalized pinyin, as it
    always was in English; the zh name beside it in a zh-native town."""
    q = (agent_id or "").capitalize()
    return f"{q} {display_name(agent_id)}" if zh_native() else q


def mentions(text: str, agent_id: str) -> bool:
    """Does ``text`` name this resident -- by id/pinyin, placeholder, or zh name?"""
    if not agent_id:
        return False
    t = text or ""
    if re.search(rf"\b{re.escape(agent_id)}\b", t, re.I):
        return True
    zh = display_name(agent_id)
    return bool(zh) and zh != agent_id and zh in t


def display_name(agent_id: str) -> str:
    """The name a resident is written with in this language: the zh name in a
    zh-native town, the capitalized pinyin otherwise."""
    if zh_native():
        for en, zh in builders.roster_pairs():
            if en.lower() == (agent_id or "").lower() and zh:
                return zh
    return (agent_id or "").capitalize()


# ---- the catalogue ------------------------------------------------------------
# key -> (English, Traditional Chinese). str.format fields; doubled braces are the
# literal placeholders the frontend resolves.

_CATALOGUE: dict[str, tuple[str, str]] = {
    # decision.py -- daily life
    "closed_reroute": ("{{loc:{shop}}} was closed today, went to {{loc:{went_to}}} instead.",
                       "{{loc:{shop}}}今天沒開,改去了{{loc:{went_to}}}。"),
    "saw_working": ("Saw {{agent:{worker}}} working on {{landmark:{lid}}} at {{loc:{loc}}}.",
                    "看到{{agent:{worker}}}在{{loc:{loc}}}忙著{{landmark:{lid}}}。"),
    "landmark_progress": ("{{landmark:{lid}}} at {{loc:{loc}}} has come along since I last saw it.",
                          "{{loc:{loc}}}的{{landmark:{lid}}}比我上次看到時又有進展了。"),
    "talked_with": ("Talked with {{agent:{other}}} at {{loc:{loc}}}.",
                    "在{{loc:{loc}}}和{{agent:{other}}}聊了聊。"),
    # a thing in the world, described by its age (see aged_name)
    "aged_today": ("{name}, finished just today", "今天剛完成的{name}"),
    "aged_fresh": ("the newly finished {name}", "新落成的{name}"),
    "aged_progress": ("{name}, {pct}% complete", "{name},完成了{pct}%"),
    # mood causes (agents/mood.py) and the morning plan (agents/dayplan.py)
    "note_talk_good": ("a warm talk with {{agent:{other}}}", "和{{agent:{other}}}聊得很愉快"),
    "note_talk_bad": ("the talk with {{agent:{other}}} went badly", "和{{agent:{other}}}的談話不太愉快"),
    "note_storm": ("walking away from {{agent:{other}}} on a sour note", "和{{agent:{other}}}不歡而散"),
    "note_promise_kept": ("{{agent:{other}}} kept their word", "{{agent:{other}}}守了約"),
    "note_promise_missed": ("a meeting with {{agent:{other}}} that never happened", "和{{agent:{other}}}說好的見面落空"),
    "note_wish_completed": ("something I set my heart on came true", "心裡想做的事做到了"),
    "note_wish_failed": ("something I hoped for didn't happen", "一個心願沒能實現"),
    "note_wish_abandoned": ("letting go of something I wanted", "放下了一個心願"),
    "note_revenue_low": ("a slow day at {{loc:{loc}}}", "{{loc:{loc}}}今天生意冷清"),
    "note_revenue_high": ("a busy day at {{loc:{loc}}}", "{{loc:{loc}}}今天生意很好"),
    "day_intent": ("This morning I decided: {text}", "今天早上我打定主意:{text}"),
    "skipped_work_self": ("I didn't go to work today.", "我今天沒去上班。"),
    "shop_shut_today": ("{{loc:{loc}}} was unexpectedly shut today.", "{{loc:{loc}}}今天臨時沒開。"),
    # free actions and public objects (agents/actions.py)
    "action_self": ("At {{loc:{loc}}}, I {what}.", "在{{loc:{loc}}},我{what}。"),
    "action_left": ("I left {what} at {{loc:{loc}}}.", "我在{{loc:{loc}}}留下了{what}。"),
    "action_seen": ("Saw {{agent:{who}}} at {{loc:{loc}}}: {what}.", "在{{loc:{loc}}}看到{{agent:{who}}}{what}。"),
    "action_failed": ("I wanted to {what} (at {{loc:{loc}}}), but couldn't: {reason}.",
                      "我本來想{what}(在{{loc:{loc}}}),但沒做成:{reason}。"),
    "object_noticed": ("At {{loc:{loc}}} there is {what}.", "在{{loc:{loc}}}看到了{what}。"),
    # A public object as a noun phrase: what the thing is, then what is written on it.
    "obj_written": ("{item} that reads \"{content}\"", "{item},上面寫著「{content}」"),
    "obj_new": ("newly left: {name}", "剛留下的{name}"),
    "obj_item_note": ("a note", "一張字條"),
    "obj_item_notice": ("a notice", "一張告示"),
    "obj_item_gift": ("a small gift", "一份小禮物"),
    "obj_item_craft": ("something handmade", "一件手作"),
    "obj_item_repair": ("a mended corner", "整理過的一角"),
    "obj_item_other": ("something", "一樣東西"),
    "found_for_me": ("At {{loc:{loc}}} I found {what}, left for me by {{agent:{who}}} ({note}).",
                     "在{{loc:{loc}}}發現{{agent:{who}}}留給我的{what}({note})。"),
    "action_seek": ("I went to {{loc:{loc}}} to find {{agent:{who}}} ({what}).",
                    "我到{{loc:{loc}}}去找{{agent:{who}}}({what})。"),
    "action_seek_seen": ("Saw {{agent:{actor}}} at {{loc:{loc}}}, looking for {{agent:{who}}}.",
                         "在{{loc:{loc}}}看到{{agent:{actor}}}在找{{agent:{who}}}。"),
    "fail_missed_person": ("{{agent:{who}}} wasn't there", "沒遇到{{agent:{who}}}"),
    "fail_money": ("not enough money", "錢不夠"),
    "fail_closed": ("the place wasn't open", "那裡沒開"),
    "fail_rain": ("it was raining", "下雨了"),
    "fail_tired": ("I was too tired", "太累了"),
    "fail_time": ("the hour slipped by", "時間錯過了"),
    # turn-by-turn dialogue consequences
    "answered": ("when I asked, the answer was: \"{text}\"", "我問了之後,得到的回答是:「{text}」"),
    "told_me": ("{{agent:{teller}}} told me: {text}", "{{agent:{teller}}}跟我說:{text}"),
    "i_told": ("I told {{agent:{listener}}}: {text}", "我跟{{agent:{listener}}}說了:{text}"),
    "stormed_off_self": ("Things went sour with {{agent:{other}}} at {{loc:{loc}}} and I walked away.",
                         "在{{loc:{loc}}}和{{agent:{other}}}話不投機,我轉身走了。"),
    "stormed_off_other": ("{{agent:{other}}} walked away from me mid-conversation at {{loc:{loc}}}.",
                          "在{{loc:{loc}}},{{agent:{other}}}話沒說完就轉身走了,不歡而散。"),
    # a day is stored as {day:N} and read relative to the moment it is read
    "day_today": ("today", "今天"),
    "day_tomorrow": ("tomorrow", "明天"),
    "day_yesterday": ("yesterday", "昨天"),
    "day_abs": ("on Day {n}", "第{n}天"),
    "promise_made": ("{{agent:{other}}} and I agreed to meet at {{loc:{loc}}} {{day:{day}}} around {hour}:00.",
                     "我和{{agent:{other}}}說好{{day:{day}}}{hour}點左右在{{loc:{loc}}}見。"),
    "promise_kept": ("{{agent:{other}}} kept our word and met me at {{loc:{loc}}}.",
                     "{{agent:{other}}}守約,真的來{{loc:{loc}}}見我了。"),
    "promise_missed": ("{{agent:{other}}} and I had agreed to meet at {{loc:{loc}}}, but it never happened.",
                       "我和{{agent:{other}}}說好在{{loc:{loc}}}見面,結果沒見成。"),
    # rumors & secrets
    "rumor_about_me": ("{{agent:{teller}}} told me people are saying: {text}",
                       "{{agent:{teller}}}跟我說,大家都在傳:{text}"),
    "heard_from": ("Heard from {{agent:{teller}}}: {text}", "聽{{agent:{teller}}}說:{text}"),
    "confided": ("{{agent:{owner}}} confided in me: {text}", "{{agent:{owner}}}私下跟我說了心事:{text}"),
    "leak_fallback": ("{owner} has been hiding something.", "{owner}好像在隱瞞什麼。"),
    "confront_opener": ("I heard people are saying: {heard}. Did this come from you?",
                        "我聽說大家在傳:{heard}。這是從你那裡傳出來的嗎?"),
    "goal_forward": ("That old worry is behind me now -- my focus is on the next chapter: {new}.",
                     "那件舊心事已經過去了,我現在的心思放在下一步:{new}。"),
    "goal_forward_teach": ("Keep learning {what} from {who}", "繼續跟{who}學{what}"),
    "goal_forward_generic": ("Keep building on things with {who}", "繼續和{who}把關係經營下去"),
    "secret_acted_on": ("{owner} acted on it and moved forward.", "{owner}付諸行動,往前走了。"),
    "secret_landmark_done": ("{owner} finished it -- the worry never came true.",
                             "{owner}把它完成了,擔心的事終究沒有發生。"),
    # confrontations
    "confront_leak_self": ("Confronted {{agent:{other}}} for leaking the secret I trusted them with. Betrayed.",
                           "我當面質問{{agent:{other}}},為什麼把我託付的秘密說出去。我被背叛了。"),
    "confront_leak_other": ("{{agent:{other}}} confronted me for leaking their secret.",
                            "{{agent:{other}}}當面質問我,說我洩漏了託付給我的秘密。"),
    "confront_rumor_admitted": ("Confronted {{agent:{other}}} about the rumor. They admitted it.",
                                "我為了那個傳言當面質問{{agent:{other}}}。對方承認了。"),
    "confront_rumor_denied": ("Confronted {{agent:{other}}} about the rumor. They denied it.",
                              "我為了那個傳言當面質問{{agent:{other}}}。對方否認了。"),
    "confronted_rumor_admitted": ("{{agent:{other}}} confronted me about the rumor I started.",
                                  "{{agent:{other}}}當面質問我那個由我起頭的傳言。"),
    "confronted_rumor_denied": ("{{agent:{other}}} confronted me about the rumor I was accused of starting.",
                                "{{agent:{other}}}當面質問我,說那個傳言是我起的頭。"),
    "confronted_detail": ('About the rumor "{rumor}" -> {{agent:{who}}} {outcome}',
                          "關於傳言「{rumor}」:{{agent:{who}}}{outcome}"),
    "confronted_detail_bare": ("{{agent:{who}}} {outcome}", "{{agent:{who}}}{outcome}"),
    "leak_detail": ('Secret: "{secret}"  ->  now spreading as: "{rumor}"',
                    "秘密:「{secret}」→ 現在流傳成:「{rumor}」"),
    "leak_detail_bare": ('Now spreading as: "{rumor}"', "現在流傳成:「{rumor}」"),
    "outcome_admitted": ("admitted it", "承認了"),
    "outcome_denied": ("denied it", "否認了"),
    # romance
    "confessed_yes": ("I confessed to {{agent:{other}}} -- and we're together now.",
                      "我向{{agent:{other}}}告白了,我們現在在一起了。"),
    "confessed_to_me_yes": ("{{agent:{other}}} confessed to me, and I said yes.",
                            "{{agent:{other}}}向我告白,我答應了。"),
    "confessed_no": ("I confessed to {{agent:{other}}}, but the feeling wasn't mutual.",
                     "我向{{agent:{other}}}告白了,但對方沒有同樣的感覺。"),
    "confessed_to_me_no": ("{{agent:{other}}} confessed to me; I had to turn them down as gently as I could.",
                           "{{agent:{other}}}向我告白,我只能盡量溫柔地拒絕。"),
    "partners": ("{{agent:{other}}} and I decided to make it permanent.", "我和{{agent:{other}}}決定要長長久久。"),
    # rule-triggered matters of the heart (agents/life.py)
    "resolved_confess": ("I've made up my mind: I'm going to find {{agent:{other}}} and say what I feel.",
                         "我下定決心了,要去找{{agent:{other}}},把心意說出口。"),
    "resolved_propose": ("I've made up my mind: I'm going to ask {{agent:{other}}} to make it permanent.",
                         "我下定決心了,要去問{{agent:{other}}}願不願意和我長長久久。"),
    "proposed_not_yet": ("I asked {{agent:{other}}} to make it permanent; the answer was not yet. We are still together.",
                         "我問{{agent:{other}}}願不願意長長久久,對方說還沒準備好。我們還是在一起。"),
    "proposed_to_me_not_yet": ("{{agent:{other}}} asked me to make it permanent; I said I wasn't ready yet.",
                               "{{agent:{other}}}問我願不願意長長久久,我說我還沒準備好。"),
    # the fact ledger (agents/facts.py): predicates with no subject -- they read after
    # a name on a page and after "I" in a prompt.
    "fact_line": ("Day {day}: I {text}", "第{day}天:我{text}"),
    "fact_wish_completed": ("completed a wish: \"{title}\"", "完成了心願「{title}」"),
    "fact_wish_failed": ("did not manage a wish: \"{title}\"", "沒能實現心願「{title}」"),
    "fact_wish_abandoned": ("let go of a wish: \"{title}\"", "放下了心願「{title}」"),
    "fact_chapter_completed": ("closed a chapter, seen through: \"{title}\"", "走完了人生的一章「{title}」"),
    "fact_chapter_failed": ("closed a chapter that did not work out: \"{title}\"", "人生的一章「{title}」沒有成功,結束了"),
    "fact_chapter_abandoned": ("closed a chapter by letting it go: \"{title}\"", "放下了人生的一章「{title}」"),
    "fact_landmark": ("finished {{landmark:{lid}}} at {{loc:{loc}}}", "完成了{{loc:{loc}}}的{{landmark:{lid}}}"),
    "fact_transition": ("{what}", "{what}"),
    "fact_dating_a": ("confessed to {{agent:{other}}}; the two are together now", "向{{agent:{other}}}告白,兩人在一起了"),
    "fact_dating_b": ("said yes when {{agent:{other}}} confessed; the two are together now",
                      "接受了{{agent:{other}}}的告白,兩人在一起了"),
    "fact_rejected_a": ("confessed to {{agent:{other}}} and was turned down", "向{{agent:{other}}}告白,被婉拒了"),
    "fact_rejected_b": ("turned down {{agent:{other}}}'s confession", "婉拒了{{agent:{other}}}的告白"),
    "fact_partners": ("decided with {{agent:{other}}} to make it permanent", "和{{agent:{other}}}決定長長久久"),
    "fact_proposal_waits": ("asked {{agent:{other}}} to make it permanent; the answer was not yet",
                            "問{{agent:{other}}}願不願意長長久久,對方說還沒準備好"),
    "fact_broke_up_a": ("ended things with {{agent:{other}}}", "向{{agent:{other}}}提了分手,兩人不再是一對"),
    "fact_broke_up_b": ("was left by {{agent:{other}}}; the two are no longer together",
                        "和{{agent:{other}}}分手了(是對方提的)"),
    "fact_estranged": ("fell out with {{agent:{other}}}", "和{{agent:{other}}}鬧僵了"),
    "fact_reconciled": ("talked it out with {{agent:{other}}}, face to face", "和{{agent:{other}}}當面把話說開了"),
    "fact_cohabit_a": ("moved in with {{agent:{other}}} at {{loc:{loc}}}", "搬進{{loc:{loc}}},和{{agent:{other}}}同住"),
    "fact_cohabit_b": ("began sharing a home with {{agent:{other}}} at {{loc:{loc}}}",
                       "開始和{{agent:{other}}}在{{loc:{loc}}}同住"),
    "fact_moved_apart": ("moved back to {{loc:{loc}}}", "搬回了{{loc:{loc}}}"),
    "fact_became_friends": ("became friends with {{agent:{other}}}", "和{{agent:{other}}}成了朋友"),
    "fact_became_close": ("became close friends with {{agent:{other}}}", "和{{agent:{other}}}成了親近的朋友"),
    "fact_drifted": ("drifted apart from {{agent:{other}}}", "和{{agent:{other}}}疏遠了"),
    "fact_redo_reject": ("this only repeats something already done (Day {day}: {text}). A new wish has to be "
                         "the next step after it, not the same thing again",
                         "這只是把已經做到的事再做一次(第{day}天:{text})。新的願望必須是它之後的下一步,不是重做"),
    # population (agents/population.py)
    "arrived_self": ("I moved to this town. {reason}", "我搬到這個小鎮來了。{reason}"),
    "arrived_seen": ("Someone new has moved to town: {{agent:{who}}}.", "鎮上搬來了一位新居民:{{agent:{who}}}。"),
    "left_self": ("I left the town.", "我離開了小鎮。"),
    "left_close": ("{{agent:{who}}} has moved away from town.", "{{agent:{who}}}搬離小鎮了。"),
    "note_left": ("{{agent:{who}}} moved away", "{{agent:{who}}}搬走了"),
    "back_self": ("I came back to the town.", "我回到小鎮來了。"),
    "back_close": ("{{agent:{who}}} has come back to town.", "{{agent:{who}}}回到小鎮來了。"),
    "ill_self": ("I have fallen ill and am staying home.", "我病了,待在家裡休息。"),
    "ill_serious_self": ("I have fallen seriously ill.", "我病得不輕,只能躺在家裡。"),
    "ill_seen_self": ("{{agent:{who}}} came to see me while I was ill.", "生病的時候{{agent:{who}}}來幫我看診。"),
    "recovered_self": ("I am well again.", "我的病好了。"),
    "death_mourn_self": ("{{agent:{who}}} has died. I will not see {{agent:{who}}} again.",
                         "{{agent:{who}}}過世了。我再也見不到{{agent:{who}}}了。"),
    "death_heard": ("{{agent:{who}}} has died.", "{{agent:{who}}}過世了。"),
    "note_mourning": ("mourning {{agent:{who}}}", "還在為{{agent:{who}}}的離去難過"),
    "wish_target_gone": ("the person it reached toward is no longer here", "想找的那個人已經不在這裡了"),
    "shop_closed_self": ("{{loc:{loc}}} lost money week after week. I had to close it.",
                         "{{loc:{loc}}}連著幾個星期都在賠錢,我只好把店收了。"),
    "shop_taken_self": ("I have taken over {{loc:{loc}}}. It is mine to run now.", "我接下了{{loc:{loc}}},現在由我來顧店。"),
    "laid_off_self": ("{{loc:{loc}}} could not keep paying me. I was let go.",
                      "{{loc:{loc}}}付不起我的薪水了,老闆請我先別來上班。"),
    "fact_laid_off": ("was let go from {{loc:{loc}}}", "被{{loc:{loc}}}請走,沒了工作"),
    "job_lost_self": ("{{loc:{loc}}} has closed; I am out of work.", "{{loc:{loc}}}收了,我沒有工作了。"),
    "child_born_self": ("We have a baby: {name}.", "我們有孩子了,取名叫{name}。"),
    "child_adopted_self": ("We have adopted a child, {{agent:{who}}}, who lives with us now.",
                           "我們收養了一個孩子,{{agent:{who}}},從今天起和我們一起住。"),
    "child_arrived_self": ("I have a home now. I live with {{agent:{a}}} and {{agent:{b}}}.",
                           "我有家了,現在和{{agent:{a}}}、{{agent:{b}}}一起住。"),
    "note_newlife": ("a child has come into the family", "家裡多了一個孩子"),
    "fact_arrived": ("moved to town", "搬來了小鎮"),
    "fact_left": ("moved away from town", "搬離了小鎮"),
    "fact_back": ("came back to town", "回到了小鎮"),
    "fact_ill": ("fell ill", "生了一場病"),
    "fact_ill_serious": ("fell seriously ill", "生了一場重病"),
    "fact_recovered": ("recovered from the illness", "病好了"),
    "fact_died_age": ("died of old age", "年老過世"),
    "fact_died_illness": ("died of illness", "因病過世"),
    "fact_lost": ("lost {{agent:{other}}}, who died", "失去了{{agent:{other}}}({{agent:{other}}}過世了)"),
    "fact_shop_closed": ("closed {{loc:{loc}}} after weeks of losses", "{{loc:{loc}}}連週虧損,把店收了"),
    "fact_shop_taken": ("took over {{loc:{loc}}}", "接手了{{loc:{loc}}}"),
    "fact_shop_opened": ("opened a shop at {{loc:{loc}}}", "在{{loc:{loc}}}開了自己的店"),
    "fact_child_born": ("had a baby with {{agent:{other}}}: {name}", "和{{agent:{other}}}有了孩子,取名{name}"),
    "fact_child_adopted": ("adopted {{agent:{child}}} with {{agent:{other}}}", "和{{agent:{other}}}收養了{{agent:{child}}}"),
    "fact_adopted_by": ("was adopted by {{agent:{a}}} and {{agent:{b}}}", "被{{agent:{a}}}和{{agent:{b}}}收養,有了家"),
    # works, making and skill (agents/works.py)
    "work_progress": ("\"{name}\" ({category}), at {{loc:{loc}}}, about {pct}% made",
                      "「{name}」({category}),在{{loc:{loc}}}做,大約做了{pct}%"),
    "skill_level": ("level {n}", "{n}級"),
    "work_started_self": ("I started making \"{name}\" at {{loc:{loc}}}.", "我在{{loc:{loc}}}開始做「{name}」了。"),
    "work_nostart_money": ("I wanted to start making \"{name}\", but I could not afford the materials.",
                           "我想開始做「{name}」,可是買不起材料,沒做成。"),
    "work_nostart_place": ("I wanted to start making \"{name}\", but there was nowhere I could make it.",
                           "我想開始做「{name}」,可是沒有能做的地方,沒做成。"),
    "work_done_self": ("I finished \"{name}\" at {{loc:{loc}}}. It is really done.",
                       "我在{{loc:{loc}}}把「{name}」做完了,真的做出來了。"),
    "work_done_seen": ("{{agent:{who}}} finished \"{name}\" at {{loc:{loc}}}; I was there.",
                       "{{agent:{who}}}在{{loc:{loc}}}把「{name}」做完了,我在場。"),
    "work_failed_self": ("I put the hours into \"{name}\" and it did not come out. It failed.",
                         "我花了那麼多時間做「{name}」,結果沒做成,失敗了。"),
    "work_derelict_self": ("I left \"{name}\" untouched for so long that it has gone to waste.",
                           "「{name}」被我擱著太久沒碰,荒廢掉了。"),
    "work_gift_got": ("{{agent:{who}}} made \"{name}\" and gave it to me.", "{{agent:{who}}}做了「{name}」送給我。"),
    "work_sold_self": ("{{agent:{who}}} bought \"{name}\", the thing I made.", "{{agent:{who}}}買下了我做的「{name}」。"),
    "work_bought_self": ("I bought \"{name}\", which {{agent:{who}}} made.", "我買下了{{agent:{who}}}做的「{name}」。"),
    "note_art": ("\"{name}\" is here to look at", "這裡擺著「{name}」,看了心情好一點"),
    "skill_taught_self": ("After several sessions with {{agent:{who}}}, I have really got better at {skill}.",
                          "跟{{agent:{who}}}學了好幾次,我的{skill}真的進步了。"),
    "collab_joined_lead": ("{{agent:{who}}} agreed to make \"{name}\" with me.", "{{agent:{who}}}答應和我一起做「{name}」。"),
    "collab_joined_other": ("I agreed to make \"{name}\" with {{agent:{who}}}.", "我答應和{{agent:{who}}}一起做「{name}」。"),
    "collab_declined_lead": ("I asked {{agent:{who}}} to make \"{name}\" with me; it was not a yes.",
                             "我問{{agent:{who}}}要不要一起做「{name}」,對方沒有答應。"),
    "collab_declined_other": ("{{agent:{who}}} asked me to make \"{name}\" together; I did not take it up.",
                              "{{agent:{who}}}問我要不要一起做「{name}」,我沒有答應。"),
    "fact_work_done": ("finished \"{name}\" ({category}) at {{loc:{loc}}}", "在{{loc:{loc}}}做出了「{name}」({category})"),
    "fact_work_done_with": ("finished \"{name}\" ({category}) at {{loc:{loc}}}, together with {{agent:{other}}}",
                            "和{{agent:{other}}}一起在{{loc:{loc}}}做出了「{name}」({category})"),
    "fact_work_failed": ("tried to make \"{name}\"; it did not come out", "做「{name}」沒有成功"),
    "fact_work_derelict": ("left \"{name}\" unfinished until it went to waste", "把「{name}」做到一半擱著,荒廢了"),
    "fact_work_nostart": ("could not start making \"{name}\"", "想做「{name}」,沒能開始"),
    "fact_skill": ("reached {skill} level {n}", "{skill}到了{n}級"),
    "fact_skill_taught": ("reached {skill} level {n}, taught by {{agent:{other}}}", "跟{{agent:{other}}}學,{skill}到了{n}級"),
    "fact_work_sold": ("sold \"{name}\" to {{agent:{other}}}", "把「{name}」賣給了{{agent:{other}}}"),
    "fact_work_gifted": ("gave \"{name}\" to {{agent:{other}}}", "把「{name}」送給了{{agent:{other}}}"),
    "fact_menu": ("put \"{name}\" on the menu at {{loc:{loc}}}", "把「{name}」放上了{{loc:{loc}}}的菜單"),
    # relationships break and change (agents/bonds.py)
    "moved_in_self": ("I moved in with {{agent:{other}}} at {{loc:{loc}}}.",
                      "我搬進{{loc:{loc}}},和{{agent:{other}}}住在一起了。"),
    "moved_in_host": ("{{agent:{other}}} moved in with me at {{loc:{loc}}}.",
                      "{{agent:{other}}}搬來{{loc:{loc}}}和我一起住了。"),
    "moved_apart_self": ("I moved back to {{loc:{loc}}}.", "我搬回{{loc:{loc}}}住了。"),
    "resolved_breakup": ("I've made up my mind: I have to tell {{agent:{other}}} that it's over between us.",
                         "我下定決心了,要去找{{agent:{other}}},把分手的話說出口。"),
    "broke_up_self": ("I ended things with {{agent:{other}}}. We are no longer together.",
                      "我向{{agent:{other}}}提了分手,我們不再是一對了。"),
    "broke_up_other": ("{{agent:{other}}} ended things with me. We are no longer together.",
                       "{{agent:{other}}}向我提了分手,我們不再是一對了。"),
    "note_breakup": ("{{agent:{other}}} and I broke up", "和{{agent:{other}}}分手了"),
    "jealous_seen": ("I saw {{agent:{a}}} and {{agent:{b}}} get together. It stung more than I expected.",
                     "我親眼看到{{agent:{a}}}和{{agent:{b}}}在一起了,心裡比想像中還難受。"),
    "jealous_heard": ("I heard {{agent:{a}}} and {{agent:{b}}} are together now. It stung more than I expected.",
                      "聽說{{agent:{a}}}和{{agent:{b}}}在一起了,心裡比想像中還難受。"),
    "note_jealous": ("{{agent:{a}}} and {{agent:{b}}} got together", "{{agent:{a}}}和{{agent:{b}}}在一起了"),
    "estranged_self": ("Things between {{agent:{other}}} and me have soured; I don't feel like seeking them out.",
                       "我和{{agent:{other}}}鬧僵了,現在不想主動找對方說話。"),
    "resolved_reconcile": ("I want to go and talk things out with {{agent:{other}}}, face to face.",
                           "我想去找{{agent:{other}}},當面把話說開。"),
    "reconciled": ("{{agent:{other}}} and I talked it out face to face. The knot has come loose.",
                   "我和{{agent:{other}}}當面把話說開了,心結鬆開了。"),
    "note_reconciled": ("{{agent:{other}}} and I talked it out", "和{{agent:{other}}}把話說開了"),
    "reconcile_failed": ("I tried to talk things out with {{agent:{other}}}, but it didn't work this time.",
                         "我試著和{{agent:{other}}}把話說開,這次沒有成功。"),
    "note_proposal_waits": ("{{agent:{other}}} wasn't ready to make it permanent",
                            "{{agent:{other}}}還沒準備好要長長久久"),
    "noticing": ("Lately I keep noticing {{agent:{other}}}'s presence more than I'd expect.",
                 "最近我總是不自覺地留意起{{agent:{other}}}。"),
    # ---- where two people stand (bonds.standing_lines): second person, one side ----
    "stand_with": ("With {{agent:{other}}}: ", "和{{agent:{other}}}:"),
    "stand_opener_me": ("you were the one who said it first", "當初是你先開的口"),
    "stand_opener_them": ("{{agent:{other}}} was the one who said it first", "當初是{{agent:{other}}}先開的口"),
    "stand_dating": ("You two are a couple -- together since Day {day}, {days} days now; {opener}. This is not a "
                     "friendship: you miss each other, want time alone together, care how the other's day went, "
                     "and can be tender or a little playful. Work and errands are not all there is to talk about.",
                     "你們是一對戀人——從第 {day} 天開始交往,到今天 {days} 天;{opener}。這不是朋友之間的距離:"
                     "你們會想念對方、想單獨相處、在意對方今天過得好不好,說話可以親暱、可以撒嬌。"
                     "你們之間的話題不只有工作和正事。"),
    "stand_partners": ("Since Day {day} you are partners for good.", "從第 {day} 天起,你們決定長長久久,是彼此的伴侶。"),
    "stand_cohabit": ("You live together.", "你們住在一起。"),
    "stand_broke_up_me": ("You two broke up on Day {day}; you were the one who ended it. Being around each other "
                          "is still hard -- fewer words, more care.",
                          "你們在第 {day} 天分手了,是你提的。見到對方還是很難自在,話會變少、會小心。"),
    "stand_broke_up_them": ("You two broke up on Day {day}; they ended it. It still hurts, and being around "
                            "them is hard.",
                            "你們在第 {day} 天分手了,是對方提的。你還在難受,和對方相處很難自在。"),
    "stand_rejected_me": ("On Day {day} you told them how you feel, and they turned you down. It still stings; "
                          "things are awkward between you, and you steer around it.",
                          "第 {day} 天你向對方告白,被婉拒了。這件事還讓你難受,兩人之間有點不自在,話題會繞開它。"),
    "stand_rejected_them": ("On Day {day} you turned down their confession. You know it still hurts them; things "
                            "are awkward between you, and you don't pretend otherwise.",
                            "第 {day} 天你婉拒了對方的告白。你知道對方還難受,兩人之間有點不自在,你不會裝作什麼都沒發生。"),
    "stand_jealous": ("They are with {{agent:{partner}}} now (since Day {day}). Your feelings for them are still "
                      "there; it hurts, and you keep it to yourself.",
                      "對方現在和{{agent:{partner}}}在一起(從第 {day} 天起)。你對對方的心意還在,這讓你難受,但你把它放在心裡。"),
    "stand_estranged": ("You two fell out on Day {day} and have not made it up. It is still tense between you; "
                        "don't act as if nothing happened.",
                        "你們在第 {day} 天鬧翻了,至今還沒和好。你們之間還很僵,別裝作什麼事都沒發生。"),
    "work_cancelled_repeat": ("I set down \"{name}\": I already made it on Day {day}. Next time I make something, it should build on that one.",
                              "我把「{name}」停下來了:第 {day} 天我已經做過一樣的東西。下次要做,就做建立在它之上的下一步。"),
    "project_repeat_refused": ("Your project was refused: \"{name}\" repeats something you {done} (\"{orig}\", Day {day}). "
                               "Propose the next step that builds on it -- something new it makes possible -- or no project.",
                               "你的製作計畫被退回了:「{name}」和你{done}的「{orig}」(第 {day} 天)是同一件事。"
                               "請提出建立在它之上的下一步——它讓你能做的新東西——或今天不做。"),
    "project_done": ("already made", "已經做好"),
    "project_making": ("are already making", "正在做"),
    "fact_work_redo": ("made \"{name}\"", "做了「{name}」"),
    "fact_talk_settled": ("talked \"{title}\" out with {{agent:{other}}}; it is settled",
                          "和{{agent:{other}}}把「{title}」談定了"),
    "fact_talk_broke_down": ("tried to talk \"{title}\" out with {{agent:{other}}}; it broke down",
                             "和{{agent:{other}}}談「{title}」,談崩了"),
    "talk_settled_note": ("I talked it out with {{agent:{other}}}: \"{title}\" is settled now.",
                          "我和{{agent:{other}}}把「{title}」談定了,這件事有了結果。"),
    "talk_broke_down_note": ("I tried to talk \"{title}\" out with {{agent:{other}}}, and it broke down.",
                             "我想和{{agent:{other}}}把「{title}」談開,結果談崩了。"),
    # the other side: a wish or a chapter is its owner's own wording, never theirs
    "fact_talk_settled_other": ("talked out something that was on {{agent:{other}}}'s mind; it is settled",
                                "和{{agent:{other}}}把對方放在心上的一件事談定了"),
    "fact_talk_broke_down_other": ("{{agent:{other}}} tried to talk something out with me; it broke down",
                                   "{{agent:{other}}}想和我談開一件事,談崩了"),
    "talk_settled_other_note": ("{{agent:{other}}} and I talked out something that was on their mind; it is settled.",
                                "我和{{agent:{other}}}把對方放在心上的一件事談定了。"),
    "talk_broke_down_other_note": ("{{agent:{other}}} tried to talk something out with me, and it broke down.",
                                   "{{agent:{other}}}想和我把一件事談開,結果談崩了。"),
    "wish_talked_out": ("talked it out with {{agent:{other}}}", "和{{agent:{other}}}把話談開了"),
    "promise_with": (" We mean to go and see {{agent:{who}}} together.", "我們說好要一起去找{{agent:{who}}}。"),
    "crush_answered": ("{{agent:{other}}} and I are together now; the feeling is no longer a secret.",
                       "我和{{agent:{other}}}在一起了,這份心意不再是秘密。"),
    "crush_secret": ("I think I'm developing feelings for {name}.", "我覺得我好像喜歡上{name}了。"),
    # relationships
    "grew_closer": ("I grew closer to {{agent:{other}}}.", "我和{{agent:{other}}}變得更親近了。"),
    "drifted_apart": ("I drifted apart from {{agent:{other}}}.", "我和{{agent:{other}}}漸漸疏遠了。"),
    # engine.py -- economy, repairs, transitions
    "revenue_today": ("{{loc:{loc}}} made ${amount} today.", "{{loc:{loc}}}今天賺了 ${amount}。"),
    "revenue_week": ("This week {{loc:{loc}}} made ${amount}.", "{{loc:{loc}}}這週賺了 ${amount}。"),
    "repaired_owner": ("{{agent:{tech}}} fixed the equipment at {{loc:{loc}}}. Cost me $15, but at least it works again.",
                       "{{agent:{tech}}}修好了{{loc:{loc}}}的設備。花了我 $15,但至少又能用了。"),
    "repaired_tech": ("Fixed the equipment at {{loc:{loc}}} -- whoever installed it did a sloppy job.",
                      "修好了{{loc:{loc}}}的設備,當初安裝的人做得很馬虎。"),
    "transition_self": ("I made a real change today: I {what}.", "我今天做了一個真正的改變:我{what}。"),
    "transition_heard": ("Heard {{agent:{who}}} {what}.", "聽說{{agent:{who}}}{what}。"),
    # world.py
    "landmark_finished_self": ("I finished {{landmark:{lid}}} at {{loc:{loc}}}. It's done at last.",
                               "我完成了{{loc:{loc}}}的{{landmark:{lid}}},終於做完了。"),
    "landmark_finished_seen": ("{{landmark:{lid}}} at {{loc:{loc}}} is finished — {{agent:{who}}}'s work. It looks wonderful.",
                               "{{loc:{loc}}}的{{landmark:{lid}}}完成了,是{{agent:{who}}}的作品。看起來真棒。"),
    "ate_at": ("Had a meal at {{loc:{loc}}}.", "在{{loc:{loc}}}吃了一頓飯。"),
    "couldnt_afford": ("Couldn't afford to eat at {{loc:{loc}}}.", "錢不夠,沒辦法在{{loc:{loc}}}吃飯。"),
    # chapters.py
    "ordinary_title": ("Ordinary days", "平常的日子"),
    "ordinary_narrative": ("Living an ordinary stretch of days as a {occupation}; nothing in "
                           "particular is pulling at me right now.",
                           "以{occupation}的身分過著平常的日子,眼下沒有什麼特別牽動我的事。"),
    "interlude_title": ("Between chapters", "章節之間"),
    "bio_completed": ("I set out to {what} -- and I did it. That part of my life is finished now.",
                      "我曾下定決心要{what},而我做到了。人生的這一段已經畫下句點。"),
    "bio_failed": ("I tried to {what}, and it didn't work out. I'm learning to carry that.",
                   "我試著{what},但沒能成功。我正在學著接受這件事。"),
    "bio_abandoned": ("I meant to {what}, but I chose to let it go. That was my call, and I stand by it.",
                      "我原本想{what},但我選擇放下。這是我自己的決定,我不後悔。"),
    "that_chapter": ("that chapter", "那一段"),
    # wishes.py
    "wish_frustration": ("Something I have been quietly working toward got blocked again today.",
                         "我一直默默努力的那件事,今天又卡住了。"),
    "wish_progress": ("I took a small real step toward something I have been keeping to myself.",
                      "我朝著一件放在心裡的事,踏出了實實在在的一小步。"),
    "minor_completed": ("A small thing I had set my mind on is done.", "一件我放在心上的小事,完成了。"),
    "minor_failed": ("A small thing I had set my mind on ran out of time.", "一件我放在心上的小事,時間到了還是沒做成。"),
    "minor_abandoned": ("I have quietly let go of a small thing I had set my mind on.",
                        "我悄悄放下了一件原本放在心上的小事。"),
}

_RESIDUE_NARRATIVE_ZH = {
    "fulfilled": "我剛完成一件對我很重要的事,心裡踏實而滿足;眼下就這樣過著日子,還沒有下一件大事。",
    "relieved": "壓在心上很久的事終於結束了。我鬆了一口氣,也有點空,打算悠閒地過幾天,不做任何計畫。",
    "proud": "我把一件大事堅持到了最後,我為此感到驕傲;下一步要做什麼還沒決定,日子過得鬆散而沒有安排。",
    "wistful": "我人生的一個章節剛剛結束,我總忍不住回頭去看。現在有點漫無目的,還沒準備好開始新的事。",
    "restless": "我剛走過一件大事。手癢著想做下一件事,卻還沒找到,所以比平常更常到處晃、找人聊天。",
    "unmoored": "我圍繞著過日子的那件事沒有成功。我覺得失去了依靠,日子照常過,卻像在漂流,也比平常更想有人陪。",
}


_TALKED_WITH = (re.compile(r"^Talked with \{agent:([^}]+)\}"),
                re.compile(r"^在\{loc:[^}]+\}和\{agent:([^}]+)\}聊了聊"))


def talked_with_partner(text: str) -> str | None:
    """The other resident of a "talked with" memory, in either language, else None."""
    for pat in _TALKED_WITH:
        m = pat.match(text or "")
        if m:
            return m.group(1)
    return None


# Occupations are structural ids (rules compare them, e.g. "job seeker"); this is
# only how one is written in a zh-native town's prose.
_OCCUPATION_ZH = {   # the wording the UI already used (frontend OCCS)
    "cafe owner": "咖啡館老闆", "baker": "烘焙師", "postman": "郵差", "doctor": "醫生",
    "freelance designer": "自由設計師", "student": "學生", "engineer": "工程師",
    "office worker": "上班族", "repair technician": "修理師傅", "retired": "退休",
    "job seeker": "求職中", "cafe staff": "咖啡館員工", "bakery staff": "烘焙坊員工",
    "freelancer": "自由接案者", "market vendor": "市場攤商", "gardener": "園丁", "shop owner": "店主",
    "bakery owner": "烘焙坊老闆", "child": "孩子",
}

# Traits are structural too ("gossipy" moves the gossip odds); this is their prose.
# The UI's wording (frontend TRAITS), plus the three it never needed.
_TRAIT_ZH = {
    "curious": "好奇", "friendly": "友善", "gossipy": "八卦", "quiet": "安靜", "loyal": "忠誠",
    "stressed": "焦慮", "calm": "冷靜", "observant": "敏銳", "helpful": "樂於助人",
    "creative": "有創意", "night-owl": "夜貓子", "hardworking": "勤奮", "proud": "自豪",
    "competitive": "好勝", "cheerful": "開朗", "restless": "閒不住", "shy": "害羞",
    "kind": "善良", "private": "內斂", "technical": "技術控", "focused": "專注",
    "easygoing": "隨和", "sociable": "善交際",
    "blunt": "直率", "self-assured": "自信", "abrasive": "說話帶刺",
}


def trait_text(trait: str) -> str:
    return _TRAIT_ZH.get(trait, trait) if zh_native() else trait


def landmark_name(lm: dict) -> str:
    return (lm.get("name_zh") or lm.get("name", "")) if zh_native() else lm.get("name", "")


_SKILL_ZH = {"cooking": "料理", "coding": "寫程式", "crafting": "手作", "art": "美術", "building": "營造",
             "writing": "寫作"}
_CATEGORY_ZH = {"food": "食物", "drink": "飲品", "program": "程式", "tool": "工具", "craft": "手作品",
                "art": "美術作品", "decoration": "裝飾", "building": "建物", "installation": "裝置",
                "writing": "文字作品", "other": "其他"}


def skill_name(skill: str) -> str:
    return _SKILL_ZH.get(skill, skill) if zh_native() else skill


def category_name(category: str) -> str:
    return _CATEGORY_ZH.get(category, category) if zh_native() else category


def occupation_text(occupation: str) -> str:
    if zh_native():
        return _OCCUPATION_ZH.get((occupation or "").lower(), occupation)
    return occupation


def goal_clause(goal: str) -> str:
    """A zh goal as the object of "set out to ...": no leading 我想/我要/我希望,
    no closing full stop."""
    return re.sub(r"^我(?:想要|想|要|希望)", "", (goal or "").strip()).rstrip("。")


def T(key: str, **kw) -> str:
    en, zh = _CATALOGUE[key]
    return (zh if zh_native() else en).format(**kw)


def aged_name(name: str, age_days: int | None, fresh_days: int) -> str:
    """How a finished thing reads in a scene, by its age: "finished just today" on
    its first day, "newly finished" for ``fresh_days``, then simply its name -- an
    old thing is part of the scenery, not news. ``None`` (age unknown: a snapshot
    from before ages were stamped) reads as old."""
    if age_days is None or age_days >= fresh_days:
        return name
    return T("aged_today" if age_days < 1 else "aged_fresh", name=name)


def residue_narrative(residue: str, english: dict[str, str]) -> str:
    """Interlude self-description for a residue -- ``english`` is the caller's own
    table, so the English wording stays where it has always lived."""
    if zh_native():
        return _RESIDUE_NARRATIVE_ZH.get(residue, _RESIDUE_NARRATIVE_ZH["fulfilled"])
    return english.get(residue, english["fulfilled"])
