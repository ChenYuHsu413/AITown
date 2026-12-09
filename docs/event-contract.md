# Event Contract v1 — Structured Simulation Events

Audience: the frontend and the `events` DB table (with `AI_TOWN_DB_URL` set,
every event is also persisted there).
Backend guarantees this shape for every event delivered over WebSocket
(`type: "snapshot"` → `events[]`, and `type: "tick"` → `events[]`).

## Goal

Stop parsing English sentences with regex. Render every event from
structured fields using per-language templates. The old prerendered
sentence is still delivered in `text` (DEPRECATED) so nothing breaks
during migration — switch to structured rendering, then ignore `text`.

## Event JSON shape

```json
{
  "minute": 752,
  "clock": "Day 1 12:32",
  "kind": "action",            // action | dialogue | reflection | system
  "verb": "talk_start",        // see verb table below
  "actor": "jiji",             // agent id ("" if none)
  "actor_name": "ㄐㄐ",         // denormalized: the resident's name from data/seed.py
  "target": "ange",            // agent id (talk partner, confidant, ...; "" if none)
  "target_name": "安哥",
  "location": "cafe",          // location id ("" if none)
  "location_name": "Tide Cafe",  // the location's English name (zh: name_zh in the snapshot)
  "speech": "",                // generated free text ONLY (dialogue line / insight)
  "text": "ㄐㄐ started talking with 安哥 at Tide Cafe",  // DEPRECATED
  "tier": "notable",           // major | notable | ambient (narrative layer, see below)
  "detail": "",                // optional richer context for the chronicle
  "obj": null                  // optional structured payload (a left object, a work, a newborn, a new resident)
}
```

### Tiers (narrative layer, `backend/app/simulation/narrative.py`)

Every event is stamped by rule from its verb when it is published, and stored in
`events.tier` (NULL on rows written before the layer existed — never backfilled):

| tier | verbs |
|---|---|
| `major` | `wish_born`, `wish_seeded`, `wish_closed`, `chapter_closed`, `chapter_started`, `confronted`, `romance_dating`, `romance_rejected`, `romance_partners`, `proposal_waits`, `transition`, `moved_in`, `broke_up`, `estranged`, `reconciled`, `work_done`, `town_arrived`, `town_left`, `town_returned`, `died`, `shop_closed`, `shop_taken`, `shop_opened`, `child_born`, `child_adopted`, `laid_off` |
| `notable` | `wish_frustrated`, `milestone`, `jealous`, `moved_apart`, `reconcile_failed`, `fell_ill`, `recovered`, `work_started`, `work_failed`, `work_sold`, `work_gifted`, `menu_added`, `skill_up`, `collab_joined`, `collab_declined`, `confide`, `leak`, `landmark_done`, `stormed_off`, `promise_made`, `promise_missed`, `skipped_work`, `made_object`, and a pair's **first** `talk_start` of the run (seeded friends are not strangers) |
| `ambient` | everything else |

`wish_frustrated` is content-free (actor only): a wish's setback, surfaced at the
daily settlement at the minute its private memory was written. The day's
major/notable beats become one sentence in `daily_digests`
(`/api/digests`, `/api/day/{day}`); relationship moves land in
`relationship_deltas` (`/api/relationship_history`).

Notes:

- `actor` / `target` / `location` are stable IDs — join against the
  `locations` and `agents` arrays from the snapshot for localized names.
  (`*_name` fields are conveniences; the zh display layer maps IDs through
  its own table in `frontend/js/names.js`.)
- `speech` is generated content in the run's language (`AI_TOWN_LANG`; the
  mock provider writes Chinese too in a zh run). Never template-translate it.

## Verb table (core verbs)

| kind       | verb        | fields used                    | EN template                                  | zh-TW template（建議）              |
|------------|-------------|--------------------------------|----------------------------------------------|-------------------------------------|
| action     | sleep       | actor, location                | {actor} went to sleep at {loc}               | {actor} 在 {loc} 就寢               |
| action     | eat         | actor, location                | {actor} is eating at {loc}                   | {actor} 在 {loc} 用餐               |
| action     | work        | actor, location                | {actor} is working at {loc}                  | {actor} 在 {loc} 工作               |
| action     | rest        | actor, location                | {actor} is resting at {loc}                  | {actor} 在 {loc} 休息               |
| action     | idle        | actor, location                | {actor} is idling at {loc}                   | {actor} 在 {loc} 閒晃               |
| action     | arrive      | actor, location (destination)  | {actor} → {loc}                              | {actor} 前往 {loc}                  |
| action     | talk_start  | actor, target, location        | {actor} started talking with {target} at {loc} | {actor} 在 {loc} 開始與 {target} 交談 |
| dialogue   | say         | actor, target, speech          | 💬 {actor}: {speech}                          | 💬 {actor}：{speech}                |
| reflection | insight     | actor, speech                  | 💭 {actor}: {speech}                          | 💭 {actor}：{speech}                |
| system     | chapter_closed  | actor, location, speech (biography line), detail (`outcome · title[ · reason]`) | 📖 {actor} closed a chapter — {speech} | 📖 {actor} 翻過了人生的一頁——{speech} |
| system     | chapter_started | actor, location, speech (chapter title), detail (narrative) | 📗 {actor} began a new chapter: {speech} | 📗 {actor} 展開了新章節：{speech} |
| system     | (reserved)  | —                              | —                                            | —                                   |

Life-chapter events (see `backend/app/agents/chapters.py`): `chapter_closed` fires
once per closed *pursuit* chapter with the first-person biography line in `speech`
(written in the run's language) and `outcome ∈ completed | failed | abandoned` at the
head of `detail`. `chapter_started` fires when a new non-interlude chapter opens:
the interlude lapsing into ordinary days, or a grown / seeded major wish opening a
pursuit (then `speech` is the neutral "a private chapter", never the wish's wording).
Both are chronicle beats and land in the `events` table; the queryable ledger is the
`chapters` table.

### Other verbs

The engine emits more verbs than the core table above; most of their English fallback
templates live in `_EN_TEMPLATES` in `backend/app/simulation/engine.py` and their zh
phrasing in `frontend/js/names.js`:

- movement and world: `move`, `seek_out`, `broke`, `rain_start`, `rain_end`,
  `festival_start`, `festival_end`, `breakdown`, `repaired`, `landmark_done`,
  `week_close`, `day_summary`
- social: `share_rumor`, `confide`, `leak`, `secret_born`, `confronted`, `belief`,
  `milestone`, `transition`
- meetups: `meetup_arranged`, `meetup_declined`, `met_up`
- romance: `romance_dating`, `romance_rejected`, `romance_partners` (and the table below)
- wishes (content-free; the intention itself is private): `wish_seeded`,
  `wish_born`, `wish_frustrated`, `wish_closed`

### The living town (2026-12): rule-rolled life, bonds, works, population

Every one of these is a *result the rules settled*; none carries model-decided
structure. `speech` is free text only where noted.

| verb | actor / target | location | `speech` | `detail` | `obj` |
|---|---|---|---|---|---|
| `romance_dating` / `romance_rejected` | who confessed / to whom | where | - | - | - |
| `romance_partners` / `proposal_waits` | who asked / whom | where | - | - | - |
| `moved_in` | who moved / the partner they joined | the shared home | - | - | - |
| `moved_apart` | who moved back | their old home | - | - | - |
| `broke_up` | who ended it / the other | - | - | - | - |
| `jealous` | who took it hard / the one they care for | - | - | - | - |
| `estranged` / `reconciled` / `reconcile_failed` | the pair (actor = who moved first) | - | - | - | - |
| `transition` | whose life turned | - | the transition key (`quit_job`, `take_job_cafe`, ...) | the zh line | - |
| `make` (ambient) | who is working on their project | where | - | - | - |
| `work_started` | the maker | where it is made | the work's name | - | `{work, category, size}` |
| `work_done` | the maker | where it stands | the work's name | - | `{work, category, authors}` |
| `work_failed` | the maker | - | the work's name | `failed` / `derelict` / `nostart:<why>` | `{work, authors}` |
| `work_sold` / `work_gifted` | seller or giver / buyer or receiver | - | the work's name | price (sold) | `{work}` |
| `menu_added` | the shop's owner | the shop | the dish's name | - | `{work}` |
| `skill_up` | who improved / who taught them (if a lesson) | - | the skill key (`cooking`, `coding`, `crafting`, `art`, `building`, `writing`) | new level | - |
| `collab_joined` / `collab_declined` | the one invited / the inviter | - | the work's name | - | `{work}` |
| `town_arrived` | the newcomer | their home | - | their occupation title | `{resident}` |
| `town_left` | who moved away | where they were | - | comma-joined reasons: `jobless`, `breakup`, `low_mood`, `no_friends` | - |
| `town_returned` | who came back | their home | - | - | - |
| `fell_ill` | who | their home | - | `serious` or empty | - |
| `recovered` | who | where | - | `seen by a doctor` or empty | - |
| `died` | who | where | - | `age` or `illness` (the only two causes) | - |
| `shop_closed` | the owner (empty if the owner is gone) | the shop | - | `losses` or `owner gone` | - |
| `shop_taken` / `shop_opened` | the new owner | the shop | - | - | - |
| `laid_off` | the staff member let go | the shop | - | - | - |
| `child_born` | parent / parent | their home | the baby's name | - | `{name, gender}` |
| `child_adopted` | parent / parent | their home | the child's name | - | `{child}` (the new resident's id) |

| `talk_settled` / `talk_broke_down` | the owner of the matter (whose wish or chapter it was) / the other | where they talked | - (the matter is private; the fact ledger holds it) | - | - |

A work's `status` may also be `cancelled`: a repeat of a work the maker already
finished, stopped and kept on the record (the maker gets a memory saying why).
A `promise_made` from a joint outing carries the third person in both sides'
memories; the turn field `accepts` (a clear yes to the other's plan) and the plan's
`with` are dialogue-turn fields, not event fields.

A newborn is a family member (`family[]` in the snapshot), not an agent, and never an
event actor. An adopted child is a resident (age 5-12) and is never part of any
romance event, option or prompt.

## State beside the events (snapshot and tick)

Population changes, so the frontend must not assume a fixed cast. Both the
`snapshot` and every `tick` message carry:

| field | what |
|---|---|
| `agents[]` | residents **in town** (as before) plus `situation[]`: `ill`, `seriously_ill`, `mourning`, `jobless`, `newborn`, `child`, `new` |
| `people[]` | everyone the town has ever had: `id, name, gender, age, occupation, status` (`here` / `away` / `dead`), `home, situation, arrived_day, away_since, death_cause, guardians, ill, mourning, employer, jobless_since` |
| `family[]` | newborns: `name, gender, born_day, parents` |
| `shops[]` | `id, owner, vacant, loss_weeks, name_zh` (a shop can empty, change hands, or be renamed by a newcomer) |
| `works[]` | every work without its content: `id, name, category, size, authors, location, holder, status, started_day, completed_day, hours_needed, hours_done, effects` |

`locations[]` (snapshot only) gains `vacant`. An event's `actor` may be someone no
longer in `agents[]`; resolve names through `people[]`.

REST: `GET /api/facts?subject=&kind=` (the fact ledger), `GET /api/works?author=&status=`
(works with content), `GET /api/agents/{id}` (also answers for the departed and the
dead; adds `status, situation, skills, learning, works, facts, family, children,
self_description, ...`), `GET /api/relationships` (nodes include the gone; each edge
adds `stage_ab`, `stage_ba`, `stage_day`, `estranged`, `estranged_day`, `bond_ab`,
`bond_ba`, `cohabit`, and `trend_ab` / `trend_ba` = the change in
`[friendship, trust, conflict]` over the last 7 settled days).

New verbs may still be added. **Frontend must fall back gracefully**: if a
verb has no template, render the deprecated `text` field as-is.

## Rendering rules for a frontend

The current UI (`frontend/js/names.js`) already follows these:

1. Render from `ev.verb` with per-language templates keyed by the
   `ev.location` / `ev.actor` IDs; never regex-parse `ev.text`.
2. Speech bubbles: trigger on `kind === "dialogue"`, position by
   `ev.actor` (an agent ID), content from `ev.speech`.
3. Reflection styling: trigger on `kind === "reflection"`.
4. Keep the unknown-verb fallback to `ev.text` (the only remaining use of
   `text`; it is still delivered for that reason).

## Stability promise

- v1 fields will not be renamed or removed without a version bump.
- New verbs and new optional fields MAY be added at any time — hence the
  fallback rule.
