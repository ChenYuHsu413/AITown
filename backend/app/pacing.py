"""The town's tempo, in one place.

Each value can be overridden from the environment (``AI_TOWN_PACE_<NAME>``), so a
run can be retuned without a code change. Only the speed of the life-cycle lives
here: how often a wish can surface, how long one is given, how long the pause
after a chapter lasts, how many conversations a day can hold. The weight of a
life -- abandonment friction, blocked days, frustration -- is deliberately NOT
here and stays where it is: a faster turnover must not make wishes lighter.

2026-11 (zh-native era): one notch faster than the formal era --
ordinary cadence 5 -> 3 days, generation decay 0.65 -> 0.75 (base unchanged),
deadline guidance major 21 -> 14 / minor 10 -> 7 days, interlude 3-7 -> 2-4 days,
daily dialogue cap -> 20.
"""

from __future__ import annotations

import os


def _num(name: str, default, cast=float):
    raw = os.environ.get(f"AI_TOWN_PACE_{name}", "").strip()
    if not raw:
        return default
    try:
        return cast(raw)
    except ValueError:
        return default


# ---- wish generation -------------------------------------------------------------
GENERATION_BASE_P = _num("GENERATION_BASE_P", 0.80)          # attempt probability, no active major
GENERATION_DECAY = _num("GENERATION_DECAY", 0.75)            # multiplied per active major town-wide
GENERATION_ORDINARY_EVERY = _num("ORDINARY_EVERY", 3, int)   # min sim-days between two attempts
# Deadline guidance: the default span, and what the generation prompt suggests.
SPAN_DAYS = {"major": _num("SPAN_MAJOR", 14, int), "minor": _num("SPAN_MINOR", 7, int)}

# ---- the pause after a chapter -----------------------------------------------------
INTERLUDE_MIN_DAYS = _num("INTERLUDE_MIN", 2, int)
INTERLUDE_MAX_DAYS = _num("INTERLUDE_MAX", 4, int)
# Base interlude length per emotional residue (personality then moves it +-1 and the
# range above clamps it). The formal era's 3-7 table, scaled into 2-4.
RESIDUE_DAYS = {"fulfilled": 3, "relieved": 2, "proud": 3, "wistful": 4, "restless": 3, "unmoored": 4}

# ---- conversations --------------------------------------------------------------
DIALOGUE_CAP = _num("DIALOGUE_CAP", 20, int)                 # per sim-day, live runs only
DIALOGUE_MAX_TURNS = _num("DIALOGUE_MAX_TURNS", 8, int)      # hard cap, one LLM call per line
DIALOGUE_INTIMATE_MIN_TURNS = _num("DIALOGUE_INTIMATE_MIN_TURNS", 4, int)   # confide/confront/confession
DIALOGUE_TELLS_MAX = _num("DIALOGUE_TELLS_MAX", 2, int)      # distinct news kept per speaker per conversation;
                                                             # answers to the listener's own question always land
DIALOGUE_TENSE_TRUST_MARGIN = _num("DIALOGUE_TENSE_TRUST_MARGIN", 5.0)   # trust this close to a confide bar -> smart tier
DIALOGUE_STORM_OFF_FRIENDSHIP = _num("DIALOGUE_STORM_OFF_FRIENDSHIP", 8.0)   # a walk-out costs both sides this
DIALOGUE_STORM_OFF_TRUST = _num("DIALOGUE_STORM_OFF_TRUST", 6.0)

# ---- mood (agents/mood.py) -----------------------------------------------------------
MOOD_TALK_WEIGHT = _num("MOOD_TALK_WEIGHT", 0.4)             # (own sentiment - 0.5) x this
MOOD_CONFLICT_WEIGHT = _num("MOOD_CONFLICT_WEIGHT", 0.3)     # own friction x this, downward
MOOD_DAILY_DECAY = _num("MOOD_DAILY_DECAY", 0.5)             # overnight: valence x this
MOOD_STORM_OFF = _num("MOOD_STORM_OFF", 0.3)
MOOD_PROMISE_KEPT = _num("MOOD_PROMISE_KEPT", 0.2)
MOOD_PROMISE_MISSED = _num("MOOD_PROMISE_MISSED", 0.15)
MOOD_WISH = {"completed": _num("MOOD_WISH_COMPLETED", 0.4), "failed": -_num("MOOD_WISH_FAILED", 0.3),
             "abandoned": -_num("MOOD_WISH_ABANDONED", 0.05)}
MOOD_REVENUE = _num("MOOD_REVENUE", 0.15)                    # a slow / busy day at one's own shop

# ---- the morning micro-decision (agents/dayplan.py) ------------------------------------
DAYPLAN_MAX_SLOTS = _num("DAYPLAN_MAX_SLOTS", 3, int)        # changes to the usual day
DAYPLAN_MAX_SLOT_HOURS = _num("DAYPLAN_MAX_SLOT_HOURS", 4, int)
DAYPLAN_STUCK_DAYS = _num("DAYPLAN_STUCK_DAYS", 3, int)      # a pursuit this old with nothing moving reads as stuck

# ---- the world's things ------------------------------------------------------------
FRESH_DAYS = _num("FRESH_DAYS", 7, int)                      # a finished thing reads as "new" this long

# ---- free actions and public objects (agents/dayplan.py, agents/actions.py) ---------------
FREE_ACTIONS_PER_DAY = _num("FREE_ACTIONS_PER_DAY", 2, int)  # small doings a morning may plan
FREE_ACTION_MAX_COST = _num("FREE_ACTION_MAX_COST", 30, int) # money one doing may spend
ACTION_WITNESS_P = _num("ACTION_WITNESS_P", 0.5)             # someone present notices the doing
OBJECT_NOTICE_P = _num("OBJECT_NOTICE_P", 0.6)               # a passer-by takes in a public object
OBJECTS_PER_PLACE = _num("OBJECTS_PER_PLACE", 8, int)        # older objects beyond this fade from the scene


# ---- life events: irreversible things are rolled by rule (agents/life.py) ----
# Once a thing is eligible it is rolled once a day:
#   p = LIFE_BASE_P + LIFE_DAY_P * days_eligible + LIFE_MARGIN_P * (margin / 10), capped.
# So something just over its threshold happens about a week after it became possible.
LIFE_BASE_P = _num("LIFE_BASE_P", 0.15, float)
LIFE_DAY_P = _num("LIFE_DAY_P", 0.05, float)
LIFE_MARGIN_P = _num("LIFE_MARGIN_P", 0.10, float)       # per 10 points above the threshold
LIFE_MAX_P = _num("LIFE_MAX_P", 0.9, float)
MATURITY_THRESHOLD = _num("MATURITY_THRESHOLD", 50.0, float)   # a life change is ripe at this many points
LOW_MOOD_VALENCE = _num("LOW_MOOD_VALENCE", -0.15, float)      # a day that closes at/below this was a low day
HEART_SEEK_TRIES = _num("HEART_SEEK_TRIES", 2, int)            # times a day one goes looking to confess / propose
HEART_SEEK_GAP_MIN = _num("HEART_SEEK_GAP_MIN", 90, int)       # minutes between two such tries
PROPOSE_COOLDOWN_DAYS = _num("PROPOSE_COOLDOWN_DAYS", 14, int)


# ---- relationships break and change (agents/bonds.py) ----
FRIEND_GAIN_TAPER_FROM = _num("FRIEND_GAIN_TAPER_FROM", 50.0)   # above this a warm talk earns x (100-f)/(100-this)
FRIEND_FADE_PER_DAY = _num("FRIEND_FADE_PER_DAY", 0.2)          # every day, down to the stage's floor
FRIEND_SILENT_DAYS = _num("FRIEND_SILENT_DAYS", 14, int)        # no talk this long ->
FRIEND_DECAY_PER_DAY = _num("FRIEND_DECAY_PER_DAY", 0.6)        # ... this much a day instead
STOOD_UP_FRIENDSHIP = _num("STOOD_UP_FRIENDSHIP", 5.0)          # a promised meeting that never happened
STOOD_UP_TRUST = _num("STOOD_UP_TRUST", 4.0)
BETRAYAL_TRUST = _num("BETRAYAL_TRUST", 30.0)                   # a confided secret leaked, found out
BETRAYAL_FRIENDSHIP = _num("BETRAYAL_FRIENDSHIP", 20.0)
BETRAYAL_CONFLICT = _num("BETRAYAL_CONFLICT", 25.0)
ROMANCE_SILENT_DAYS = _num("ROMANCE_SILENT_DAYS", 10, int)      # a couple not speaking this long ->
ROMANCE_DECAY_PER_DAY = _num("ROMANCE_DECAY_PER_DAY", 2.0)      # ... loses this much romance a day
COHABIT_DATING_DAYS = _num("COHABIT_DATING_DAYS", 14, int)
COHABIT_ROMANCE = _num("COHABIT_ROMANCE", 65.0)                 # both sides at/above this
BREAKUP_CONFLICT = _num("BREAKUP_CONFLICT", 45.0)               # own conflict toward the partner at/above this
BREAKUP_ROMANCE = _num("BREAKUP_ROMANCE", 35.0)                 # ... or own romance below this
BREAKUP_FRIEND_HIT = _num("BREAKUP_FRIEND_HIT", 30.0)
BREAKUP_TRUST_HIT = _num("BREAKUP_TRUST_HIT", 25.0)
BREAKUP_AVOID_DAYS = _num("BREAKUP_AVOID_DAYS", 14, int)
BREAKUP_MOOD_LEAVER = _num("BREAKUP_MOOD_LEAVER", 0.2)
BREAKUP_MOOD_LEFT = _num("BREAKUP_MOOD_LEFT", 0.5)
JEALOUSY_CONFLICT = _num("JEALOUSY_CONFLICT", 12.0)
JEALOUSY_MOOD = _num("JEALOUSY_MOOD", 0.3)
ESTRANGE_CONFLICT = _num("ESTRANGE_CONFLICT", 60.0)
RECONCILE_CONFLICT_TO = _num("RECONCILE_CONFLICT_TO", 25.0)     # a talk that goes well brings conflict down to this
RECONCILE_BASE_P = _num("RECONCILE_BASE_P", 0.05)               # daily chance of going to talk it out:
RECONCILE_AGREEABLE_P = _num("RECONCILE_AGREEABLE_P", 0.20)     #   + this x own agreeableness
RECONCILE_DAY_P = _num("RECONCILE_DAY_P", 0.02)                 #   + this per day estranged
RECONCILE_MAX_P = _num("RECONCILE_MAX_P", 0.6)
RECONCILE_COOLDOWN_DAYS = _num("RECONCILE_COOLDOWN_DAYS", 4, int)
RECONCILE_SENTIMENT = _num("RECONCILE_SENTIMENT", 0.5)          # both sides' own sentiment at/above this
RECONCILE_CONFLICT_SIGNAL = _num("RECONCILE_CONFLICT_SIGNAL", 0.4)   # and neither side's friction at/above this


# ---- the fact ledger (agents/facts.py) ----
FACTS_PROMPT_CAP = _num("FACTS_PROMPT_CAP", 8, int)             # settled facts carried into one prompt
FACT_SUSPECT_SIMILARITY = _num("FACT_SUSPECT_SIMILARITY", 0.35)  # a proposed wish this close to a done thing is judged
FACT_REDO_SIMILARITY = _num("FACT_REDO_SIMILARITY", 0.75)        # ... and this close is a redo even with no judge
OBJECT_TEND_OVERLAP = _num("OBJECT_TEND_OVERLAP", 0.6)           # share of a thing's name an action must contain to be done TO it


# ---- works, making and skill (agents/works.py) ----
WORK_DAYS = {"small": (1, 3), "medium": (4, 10), "large": (11, 20)}   # the days a work is sized at
WORK_HOURS_PER_DAY = _num("WORK_HOURS_PER_DAY", 2.0)            # hours of making one sized day stands for
WORK_COST = {"small": 20, "medium": 80, "large": 250}           # materials, paid when it starts
WORK_SKILL_SPEED = _num("WORK_SKILL_SPEED", 0.10)               # hours saved per skill level ...
WORK_SKILL_SPEED_MAX = _num("WORK_SKILL_SPEED_MAX", 0.50)       # ... up to half
WORK_SUCCESS = {"small": 0.95, "medium": 0.85, "large": 0.75}   # chance it comes out, unskilled
WORK_SUCCESS_PER_LEVEL = _num("WORK_SUCCESS_PER_LEVEL", 0.05)
WORK_SUCCESS_MAX = _num("WORK_SUCCESS_MAX", 0.98)
WORK_DERELICT_DAYS = _num("WORK_DERELICT_DAYS", 10, int)        # untouched this long -> derelict
WORK_SLOT_MAX_HOURS = _num("WORK_SLOT_MAX_HOURS", 4, int)       # a making stretch in one day's plan
WORK_PRICE = {"small": 40, "medium": 160, "large": 500}         # what a sellable work goes for
WORK_SALE_DAILY_P = _num("WORK_SALE_DAILY_P", 0.15)             # a thing for sale finds a buyer, per day
SKILL_GAIN = {"small": 0.34, "medium": 1.0, "large": 2.0}       # skill from finishing a work of that size
SKILL_MAX = _num("SKILL_MAX", 5, int)
TEACH_SESSIONS = _num("TEACH_SESSIONS", 3, int)                 # real talks together per level taught
COLLAB_FRIENDSHIP = _num("COLLAB_FRIENDSHIP", 50.0)             # the invited one's friendship toward the maker
COLLAB_SENTIMENT = _num("COLLAB_SENTIMENT", 0.5)                # how the asking talk felt to them
COLLAB_BASE_P = _num("COLLAB_BASE_P", 0.40)
COLLAB_AGREEABLE_P = _num("COLLAB_AGREEABLE_P", 0.50)           # + this x their agreeableness
MENU_BONUS = _num("MENU_BONUS", 0.05)                           # each dish of the shop's own adds this to a sale
MENU_BONUS_MAX = _num("MENU_BONUS_MAX", 0.25)
ART_MOOD = _num("ART_MOOD", 0.03)                               # daily lift for whoever is around a placed piece
