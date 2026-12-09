# 讓高柏小鎮活起來 —— 交付報告

日期:2026-12-09 ・ 現行 run:`222a9a1748fe4fa783c8defe9aa62db6`(Era 3,Day 69)・ 未開新紀元

## 0. 結論

- 五站加前端全部完成並已 push 到 main(8 個 commit,`e2dc832` → `398fd4b`)。
- 測試:**320 → 461**,全綠(`python -m unittest discover tests`,不需 `.env`、不連網)。
- 現行快照(schema 16)在新程式(schema 17)下正常載入;30 天預演無例外,既有機制(願望、章節、對話、謠言)照常運作。
- 事實帳補登**已執行**:備份 `snapshot_archive id=17`,寫入 200 筆,複驗「已在帳上 200、待補 0」。
- 四條新自由文本路徑各以真實 provider 跑過一次,全部一次通過閘門;過程中抓到並修掉一個 prompt 自相矛盾(見 §6)。
- 沒有碰:單寫者鎖、端點認證、預算、速度與無人值守設定、embedding provider、`.env`、`.claude/`。沒有啟動或停止正式 server。
- 沒有觸發任何停手條件。

## 1. 各站做了什麼

| commit | 站 | 內容 | 主要檔案 |
|---|---|---|---|
| `e2dc832` | 0 | 修 `wish_generation` 的 `sim_minute` 差一天;`server_ctl` 在沒設資料庫時講清楚;CLAUDE.md 鐵律 | `agents/decision.py`、`scripts/server_ctl.py`、`CLAUDE.md` |
| `a60cf44` | 1 | 不可逆的事改由規則擲骰:告白、求長久、人生轉折(辭職、就職、接案);反思不再能決定這些事 | 新 `agents/life.py`;`transitions.py`、`romance.py`、`decision.py`、`engine.py`、`pacing.py`;新 `scripts/rehearse.py`;`tests/test_life_events.py` |
| `4368ffd` | 2 | 關係會變壞也會變:友誼遞減與淡化、同居、分手、吃醋、鬧翻、和解 | 新 `agents/bonds.py`;`agent.py`、`life.py`、`engine.py`;`tests/test_bonds.py` |
| `d1388a2` | 3 | 事實帳:發生過的事落成一筆事實,進 prompt,擋「重做一次」的願望;補登腳本 | 新 `agents/facts.py`、`scripts/backfill_facts.py`;`db/models.py`、`db/persistence.py`、`wishes.py`、`snapshot.py`、`server.py`;`tests/test_facts.py` |
| `8e58f92` | 4 | 作品、製作與技能:晨間計畫可以起一個專案,工時靠真的花時間累積,完成後一次模型呼叫寫內容;販售、贈送、菜單、教學、合作 | 新 `agents/works.py`;`dayplan.py`、`builders.py`、`engine.py`、`snapshot.py`;`tests/test_works.py` |
| `c6837f9` | 5 | 人口變動:搬走、回來、搬來(系統生成人設)、生病、死亡與悼念、出生與領養、店面歇業/接手/資遣 | 新 `agents/population.py`;`engine.py`、`snapshot.py`、`world.py`、`builders.py`、`mock.py`;`tests/test_population.py` |
| `5db466a` | 前端 | 新分頁「人生」、會變動的名單、關係分頁重排、3D 小鎮的作品標記/空店面/新居民外觀;API 帶出名單、家庭、店面、作品;7 天關係走向 | `frontend/js/views/lives.js`(新)、`town3d/looks.js`(新)、`names.js`、`store.js`、`relations.js`、`townmap.js`、`replay.js`、`css/app.css`;`server.py`、`narrative.py`;`docs/event-contract.md`、`docs/frontend.md` |
| `398fd4b` | 修正 | 告白者的關係句不再寫「還沒準備好說出口」 | `agents/decision.py`、`tests/test_life_events.py` |

合計 55 個程式/文件檔,+7129 / −263 行(不含截圖)。快照 `SCHEMA_VERSION` 16 → 17,新欄位全部容錯載入(`gone`、`family`、`facts`、`works`、每人 `profile_full`、地點 `owner/vacant/loss_weeks/name_zh`、`rel_trail`)。

## 2. 新規則:公式與常數

所有機率都走 `actions._roll`(以 run seed + 居民 + 事項 + 日期為種子,可重現);所有常數在 `backend/app/pacing.py`,可用 `AI_TOWN_PACE_<名稱>` 覆寫(戀愛門檻沿用 `agents/romance.py` 既有常數,未更動取向係數與 `romantic_inclination`)。

### 2.1 人生骰(第 1 站,`agents/life.py`)

每天結算時,列出每位居民「已符合條件的不可逆事項」,每項擲一次:

```
p = LIFE_BASE_P + LIFE_DAY_P × 已符合天數 + LIFE_MARGIN_P × (超出門檻的分數 / 10)     上限 LIFE_MAX_P
    0.15          0.05                       0.10                                      0.9
```

每人每天最多成一件(超出最多的先擲);人生轉折另有 7 天冷卻。以剛過門檻的事來說,第 0 天 15%、每天 +5%,累計到約第 5–6 天過半——對應「條件滿足後約一週」。

| 事項 | 條件 | 結果由誰定 |
|---|---|---|
| 告白 `confess` | 自己 romance ≥ 60、friendship ≥ 55,雙方成年且符合 `eligible_pair`,自己沒有對象,距上次告白 ≥ 14 天 | 對方自己的 romance ≥ 45 且沒有對象 → 交往;否則婉拒(告白者 romance −15,7 天尷尬期) |
| 求長久 `propose` | 交往 ≥ 30 天,自己 romance ≥ 70,距上次 ≥ `PROPOSE_COOLDOWN_DAYS` 14 | 對方 romance ≥ 70 → 伴侶;否則 `proposal_waits`(還沒準備好,不是分手) |
| 同居 `cohabit` | 在一起 ≥ `COHABIT_DATING_DAYS` 14,雙方 romance ≥ `COHABIT_ROMANCE` 65,都還沒同住 | 擲中的人搬進對方家 |
| 分手 `breakup` | 自己對伴侶 conflict ≥ `BREAKUP_CONFLICT` 45,或自己 romance < `BREAKUP_ROMANCE` 35 | 提的人單方面決定;對方怎麼接是對方的 |
| 人生轉折 | 模板前置條件成立,且成熟度 ≥ `MATURITY_THRESHOLD` 50 | 規則直接落地(職業、作息、雇主) |

擲中告白/求長久/分手後,居民當天去找對方(每天最多 `HEART_SEEK_TRIES` 2 次,間隔 `HEART_SEEK_GAP_MIN` 90 分鐘),見到面才演出;事情被別的事趕過(對方已有對象等)就作罷。模型只演那場戲,不能否決結果。

成熟度訊號(`agents/transitions.py`):

| 轉折 | 訊號(每日分數,上限) |
|---|---|
| 辭職 `quit_job` | 相關章節開著的天數 ×1.0(上限 60)+ 相關祕密存在天數 ×0.5(20)+ 連續低心情天數 ×3(30)+ 翹班 ×10(30) |
| 到店裡就職 `take_job_<shop>` | 求職天數 ×6(60)+ (對店主友誼 − 50)×0.4(20)+ 存款 < 200 加 20 |
| 接案 `freelance` | 求職天數 ×4(40)+ 相關章節天數 ×1(40)+ 低心情 ×3(30)+ 翹班 ×10(30)+ 開放性 ×10(10) |

低心情日:當天收盤 valence ≤ `LOW_MOOD_VALENCE` −0.15。

### 2.2 雪的成熟度

`quit_job`,以現行快照(Day 69)計算:

| 訊號 | 計算 | 分數 |
|---|---|---|
| chapter_days | 「要不要辭職」章節自 Day 1 開到現在,每天 1 分,上限 60 | 60.0 |
| secret_days | 與辭職相關的祕密已存在 31 天 × 0.5(上限 20) | 15.5 |
| low_mood_days / skipped_work | 目前沒有連續低心情、沒有翹班 | 0 |
| **合計** | | **75.5**(門檻 50,超出 25.5) |

`p = 0.15 + 0.05×0 + 0.10×2.55 = 0.405`,之後每天 +0.05。預演中她在第一次結算就擲中(roll 0.15),兩天後就職潮汐咖啡館。

### 2.3 關係(第 2 站,`agents/bonds.py`)

- **友誼遞減**:friendship 高於 `FRIEND_GAIN_TAPER_FROM` 50 時,一次暖談的增量 × (100 − f) / 50,所以越接近 100 越難再漲。
- **每日淡化**:高於所在階段地板的友誼每天 −`FRIEND_FADE_PER_DAY` 0.2;超過 `FRIEND_SILENT_DAYS` 14 天沒說話改為每天 −`FRIEND_DECAY_PER_DAY` 0.6。不會跌破該階段地板(點頭之交 35 / 朋友 55 / 親近 75),所以沉默不會讓朋友變陌生人。
- **放鴿子**:約好沒到,friendship −5、trust −4。**背叛**(吐露的祕密被洩漏且被發現):trust −30、friendship −20、conflict +25。
- **感情冷卻**:情侶 `ROMANCE_SILENT_DAYS` 10 天沒說話,各自每天 −2 romance。
- **吃醋**:一對新情侶成立時,對其中一人有好感的第三者,自己對兩人 conflict +12、心情 −0.3、留一筆記憶。只動他自己的狀態。
- **鬧翻**:任一方 conflict ≥ `ESTRANGE_CONFLICT` 60,兩人不再主動找對方。
- **和解**:每天去談的機率 = 0.05 + 0.20 × 自己的親和性 + 0.02 × 鬧翻天數(上限 0.6,失敗後冷卻 4 天)。談完雙方各自的 sentiment ≥ 0.5 且雙方 friction < 0.4 才算和好(conflict 降到 25);否則 `reconcile_failed`。
- **分手的代價**:friendship −30、trust −25,14 天互相迴避;提的人心情 −0.2,被分手的 −0.5;同住的搬回原處。

### 2.4 事實帳(第 3 站,`agents/facts.py`)

一筆事實 = 誰、哪一類、哪一天、一句話、來源。句子由規則用結構欄位組成,有原話的地方(願望標題、作品名)逐字引用,模型不改寫。來源去重(同一人 + 同一來源只記一次)。

- 進 prompt:每個決定「做什麼、說什麼」的 prompt 帶最近 `FACTS_PROMPT_CAP` 8 筆,與對話對象有關的優先。
- 擋重做:新願望與已完成的事比對。結構相同(同樣的 requirement 種類 + 對象)或文字相似度 ≥ `FACT_REDO_SIMILARITY` 0.75 → 直接視為重做;相似度 ≥ `FACT_SUSPECT_SIMILARITY` 0.35 → 交 `fact_redo`(smart)判一次是/否,判不了就不擋。
- 物件:對既有物件「做點什麼」的自由行動,名稱重疊 ≥ `OBJECT_TEND_OVERLAP` 0.6 才算作用在它身上,不再另生一個新物件。

### 2.5 作品(第 4 站,`agents/works.py`)

| 項目 | 規則 |
|---|---|
| 規模 | 小 1–3 天 / 中 4–10 天 / 大 11–20 天(範圍內擲骰);1 天 = `WORK_HOURS_PER_DAY` 2 小時製作 |
| 材料費 | 小 20 / 中 80 / 大 250,開工時付;付不起或沒有合法地點(公共場所、自己家、自己的店、工作的地方)就開不了工,記為失敗 |
| 技能加速 | 每級省 10% 工時,上限 50% |
| 進度 | 只有真的在作品所在地花時間製作才累積 |
| 成功率 | 小 0.95 / 中 0.85 / 大 0.75,每級技能 +0.05,上限 0.98;完工時擲 |
| 荒廢 | `WORK_DERELICT_DAYS` 10 天沒人碰 |
| 技能 | 完成小/中/大作品 +0.34 / 1.0 / 2.0,上限 5 級;教學:`TEACH_SESSIONS` 3 次真實對話升一級 |
| 販售 | 定價 40 / 160 / 500;待售品每天 15% 找到買家 |
| 菜單 | 店主在自己店裡做的食物飲品上菜單,每道讓每筆成交 +5%,上限 25% |
| 擺設 | 藝術品每天給待在附近的人心情 +0.03;建築/裝置成為地標 |
| 合作 | 被邀的人自己決定:對邀請者友誼 ≥ 50、剛才那場對話自己的感受 ≥ 0.5,再擲 0.40 + 0.50 × 自己的親和性 |

一次只做一個專案。完成後唯一一次模型呼叫寫「這是什麼」(`work_content`)。

### 2.6 人口(第 5 站,`agents/population.py`)

| 事件 | 規則 |
|---|---|
| 搬走 | 每個「鬆動理由」每天 `MOVE_OUT_P` 0.02,上限 0.08。理由:失業 ≥ 21 天、分手後 21 天內、連續低心情 ≥ 14 天、鎮上沒有友誼 ≥ 45 的人 |
| 回來 | 離開的人每週 `MOVE_BACK_WEEKLY_P` 0.03 |
| 搬來 | 成年居民少於 `TOWN_SIZE` 10 或有空店面時,每週 0.5;人設由模型生成、規則逐欄驗證,不過就帶理由重試 2 次,仍不過這週沒人來。年齡 18–70,帶 300 元 |
| 生病 | 每天 0.004 × (1 + (年齡/50)² × 1.5);其中重病比例 0.08 × (1 + max(0, 年齡−40)/15),上限 0.6。輕症 2–6 天、重病 7–16 天;鎮上有醫生時每天算 1.6 天;病中每天體力 −15、待在家 |
| 死亡(只有兩種) | **病**:重病結束時 0.03 × 2^((年齡−40)/15),上限 0.5。**老**:65 歲起,年機率 1.5%,每 8 年加倍,換算成每日(上限每日 1%) |
| 悼念 | 對逝者友誼 ≥ `CLOSE_FRIENDSHIP` 55 的人(以**悼念者自己**的感受為準):心情 −0.6 × 親近度,14 天內每天 −0.05,前 3 天放下工作;伴侶親近度算 1.0 |
| 新生命 | 伴侶 ≥ 30 天且同住;各自意願 = 0.35 + 0.5 × 親和性 − 0.3 × 神經質,各擲各的;雙方都願意後每週 0.15。能生育(母親 ≤ 42 歲)→ 出生;否則 → 領養 5–12 歲的孩子。兩個孩子間隔 ≥ 180 天。新生兒前 30 晚父母體力 −10 |
| 店面 | 一週營收 < `SHOP_WEEKLY_UPKEEP` 40 + 員工週薪 算虧損。連虧 2 週先資遣員工(計數重來),連虧 3 週歇業。空店面可由鎮上會料理(≥ 1 級)且沒有店的成年人接手,或由新居民開店 |

未成年人(< 18):是居民但完全在戀愛線之外——`eligible_pair` 要求雙方成年,告白、吃醋、戀愛相關 prompt 都不會出現他們(`test_life_events`、`test_population.Minors`)。十位原始居民沒有任何保護。

## 3. 上線後會先發生的事

以現行快照(Day 69,補登後)計算,第一次結算就符合條件的:

| 誰 | 事項 | 超出門檻 | 第一天機率 | 由什麼組成 |
|---|---|---|---|---|
| 雪 | 辭職 | 25.5 | 0.41 | 章節 60 + 祕密 15.5 |
| 歐拉 → ㄐㄐ | 告白 | 16.6 | 0.32 | romance 76.6、friendship 100 |
| 艾斯 → 希希 | 告白 | 6.3 | 0.21 | romance 66.3、friendship 100 |
| 希希 → 艾斯 | 告白 | 6.3 | 0.21 | romance 66.3、friendship 100 |

結果已可從現況推出:艾斯與希希互相都 ≥ 45,誰先開口都會交往;ㄐㄐ 對歐拉的 romance 不到 45,歐拉會被婉拒。另外瓏對歐拉的 conflict 已過 60,第一次結算就會標成鬧翻。友誼 100 的 25 對會開始回落。

## 4. 預演統計

`python scripts/rehearse.py --days 30`:唯讀載入現行最新快照,不掛資料庫、不寫入,mock provider。以下是補登後、最終程式的一次(Day 69 → Day 99,約 95 秒,無例外):

| 事件 | 次數 | | 事件 | 次數 |
|---|---|---|---|---|
| chapter_started | 16 | | romance_rejected | 4 |
| work_started | 13 | | reconcile_failed | 4 |
| work_done | 11 | | work_sold | 4 |
| wish_closed | 10 | | transition | 3 |
| chapter_closed | 9 | | jealous | 3 |
| wish_born | 8 | | romance_dating | 1 |
| wish_frustrated | 7 | | moved_in / estranged / reconciled | 各 1 |
| milestone | 6 | | fell_ill / recovered / laid_off | 各 1 |
| confide 4、leak 3、confronted 3 | | | work_failed / skill_up | 各 1 |

擲中的人生骰:雪 辭職(第 0 天)→ 就職咖啡館的骰子擲中兩次(期間鎮上有一次資遣);歐拉→ㄐㄐ 告白兩次(都被拒);艾斯↔希希 告白 → 交往 → 希希搬去同住;阿總→歐拉、冷月→阿總 告白(被拒)。

- 友誼:平均 66.5 → 62.3;「100」那一格 25 → 0,70–99 從 18 → 41。
- 事實帳:200 → 266(新增章節 9、作品 11、願望 10、關係 22、轉折 4、售出 4、生病 2、同居 2、技能 1、失敗 1)。
- 作品:13 件(藝術 6、工藝 4、工具 2、寫作 1;完成 7、售出 4、失敗 1、進行中 1)。

對照工單的最低期待:告白與結果 ✓、人生轉折 ✓(3 次)、友誼分布下降 ✓、製作專案 ✓、事實帳成長 ✓。

**這一次沒出現的**:搬走、搬來、死亡、出生、歇業。原因是機率而不是壞掉:30 天內沒有人失業滿 21 天或連續低心情 14 天;十人滿額所以沒有搬來的名額;伴侶滿 30 天才談新生命;店面在「先資遣再算」之後沒有連虧 3 週。調校前(upkeep 60)的一次預演曾出現 歇業 → 新居民搬來 → 開店 的完整鏈。這些路徑由 `tests/test_population.py` 37 個測試覆蓋。

預演的限制:mock 的對話內容是罐頭,所以由對話訊號驅動的量(romance 成長、conflict)與真實 provider 會不同;mock 的「起專案」意願由 `AI_TOWN_MOCK_MAKING` 模擬,真實頻率要上線後才知道。

## 5. 事實帳補登

1. 確認 8010 沒有 server(腳本自己也會檢查,有就拒絕執行)。
2. dry-run:run `222a9a17…`,快照分鐘 98551,帳上 0、待補 **200**。

| 種類 | 筆數 | | 居民 | 筆數 |
|---|---|---|---|---|
| relationship(成為朋友/親近) | 84 | | ㄐㄐ 30、阿總 29、安哥 27 | |
| wish_completed | 80 | | 艾斯 23、希希 20、歐拉 20 | |
| wish_failed | 20 | | 冷月 19、瓏 13、蒯政 13 | |
| wish_abandoned | 8 | | 雪 6 | |
| chapter_closed | 7 | | | |
| work_completed(地標) | 1 | | | |

   判斷合理:願望 108 筆逐筆來自快照中已結束的願望(每筆帶 `wish:<id>` 來源),章節 7 筆對得上「只關了 7 章」,關係全部來自 milestone 事件且成對出現;沒有憑空推論的事實(沒有 romance 事實——還沒有人在一起過)。
3. 備份:`snapshot_archive id=17`。
4. `--execute`:`200 facts written; facts table now holds 200 rows for this run; snapshot carries 200.`
5. 複驗 dry-run:`already on the record: 200  to add: 0`。

這是工單明示核准的例外;除此之外沒有回填任何歷史(失業天數、7 天走向都從上線那天開始算)。

## 6. 新自由文本:真實 provider 樣本

在現行快照的記憶體副本上跑(修正前後各一輪,附錄收的是第二輪;`AI_TOWN_DB_URL` 強制為空,不寫回),兩輪全部由 `anthropic/claude-sonnet-5-5` 一次通過閘門。完整 prompt 與輸出見附錄 A–F。

| 路徑 | 結果摘要 |
|---|---|
| 告白場景 | 希希開口,艾斯依規則接受;7 句,繁中,代名詞與 roster 一致,沒有人替對方說話(附錄為修正後 prompt 的那一次) |
| 作品內容 | 「小幅水彩,畫的是螢火公園的夜景。深藍與墨綠暈染成樹影,幾點黃綠色螢光散在草叢間。筆觸生澀,邊緣有些水痕……」(雪的 art 技能 0,內容如實反映) |
| 新居民人設 | 鍾曼玉,57 歲,女,市場攤商;結構欄位全數通過 `validate_persona` |
| 死亡記憶 | 歐拉對蒯政(僅在副本中假設):「蒯政守時守約,是我最親近的人之一。他曾說被傳話悶了很久,我記著,可如今想道歉也來不及了。」 |

**樣本抓到的問題(已修,`398fd4b`)**:第一次跑時,告白者的 prompt 同時有兩句——關係句「你對他有好感,還沒準備好說出口」與意圖句「你決定現在就告訴他」。模型這次照意圖句演了,但兩句互相矛盾。現在規則派去告白的那一方,關係句改為「你對他有好感,還沒告訴他」;被告白的一方若也暗戀,仍維持原句(他的心事不外洩)。新增測試 `test_the_one_sent_to_confess_is_not_told_they_are_not_ready`。

## 7. 自由文本檢查清單(逐項)

清單七項:1 性別 roster + 代名詞提示;2 人稱閘門;3 繁中原生;4 性別閘門;5 止於他人的自由;6 拒收有記錄;7 fail-loud 不落罐頭。完整表格在 `docs/free-text-checklist.md`。

| 路徑 | 1 | 2 | 3 | 4 | 5 | 6 | 7 |
|---|---|---|---|---|---|---|---|
| 告白/求長久/分手/和解(沿用 `dialogue_turn_tense`,只多規則寫的意圖句) | ✓ | ✓ | ✓ | ✓ | ✓ 結果由對方自己的數值定,意圖句只寫「如果對方開口,你自己的感受是…」 | ✓ | ✓ |
| 作品內容 `work_content` | ✓ | —(描述物件) | ✓ | ✓ | ✓ | ✓ | ✓ 寫不出來停在 `finishing`,隔天再問 |
| 專案名稱(晨間計畫新欄位) | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ 不合格只丟專案 |
| 邀人合作(規則寫的意圖句) | ✓ | ✓ | ✓ | ✓ | ✓ 對方自己擲骰回答 | ✓ | ✓ |
| 新居民人設 `persona` | ✓ | ✓ 三段第一人稱,出現自己名字拒收 | ✓ | ✓ | ✓ | ✓ | ✓ 驗不過這週沒人來 |
| 悼念記憶 `mourning` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ 全部失敗時落規則組的平白句(不是模型罐頭) |
| 事實帳句子、人口事件其餘文字 | 不是模型輸出:`texts.T` 模板 + 當事人原話 | | | | | | |
| `fact_redo` | 只回 `{"redo": bool}`,無自由文本 | | | | | | |

## 8. 前端

技術不變(Vue 3 CDN、無 build、three.js),`start.bat` 不變。

- **人生**(新分頁):名單分「在鎮上 / 新生兒 / 搬走了 / 過世了」;每個人一頁——處境(就業、失業、生病、服喪、新來的、孩子)、進行中的專案與進度、完成的作品(點開讀內容)、技能、轉折時間線;「事實帳」可按人、按類別篩;「作品」列出全鎮作品。
- **關係**:在一起/分開/鬧翻、還沒說出口的好感、這一週的走向(7 天變化)、全鎮矩陣(含戀慕軸),可勾選顯示已離開與過世的人。
- **小鎮(3D)**:名單動態;離開的人下場;新居民由 `looks.js` 依 id、性別、年齡、職業生成外觀與頭像,有自己的卡片;空店面招牌劃線並標「空店面」、燈不亮;新居民改名的店顯示新名;作品在所在地有標記,點了跳到內容。
- **鎮誌 / 回放**:所有新事件有中文敘述與圖示;回放依當天事件決定誰在場。

### 驗證方式

正式 server 沒有動。另起暫時實例:mock provider、純記憶體、不設 `AI_TOWN_DB_URL`、不連 Neon、port 8023,驗完已關閉(8010、8023 確認皆無監聽)。

**資料來源要講清楚**:畫面資料 = 30 天 mock 預演的結果 + **人為擺設**的人口事件。預演 30 天沒有擲出搬走/搬來/死亡/出生/歇業,為了讓這些畫面可驗,我呼叫引擎自己的規則函式並強制骰面,擺出:瓏搬走、新居民搬來(其中宋嶼幾天後又搬走)、蒯政過世、小禾出生、林晴被領養、烘焙坊連虧歇業、有人生病。這些截圖證明的是「畫面顯示得出來」,不是「30 天內會發生」;統計請以 §4 為準。

| 項目 | 截圖 |
|---|---|
| 一個人的一生(雪):處境、專案、作品、技能 | ![](img/living-town/01-life-xue.png) ![](img/living-town/02-life-xue-works-skills.png) |
| 作品內容可讀 | ![](img/living-town/03-work-content-open.png) |
| 轉折時間線 | ![](img/living-town/04-life-timeline.png) |
| 生病 / 服喪 | ![](img/living-town/05-life-ill.png) ![](img/living-town/06-life-mourning.png) |
| 新居民(頁面與卡片) | ![](img/living-town/07-life-newcomer.png) ![](img/living-town/08-newcomer-card.png) |
| 孩子 | ![](img/living-town/09-life-child.png) |
| 搬走的人 / 過世的人 | ![](img/living-town/10-life-departed.png) ![](img/living-town/11-life-deceased.png) |
| 事實帳:全部 / 按類別 / 按人 | ![](img/living-town/12-ledger-all.png) ![](img/living-town/13-ledger-relationships.png) ![](img/living-town/14-ledger-by-person.png) |
| 全鎮作品 | ![](img/living-town/15-works-all.png) |
| 關係:階段與走向 / 矩陣 / 含已離開者 | ![](img/living-town/16-relations-bonds.png) ![](img/living-town/17-relations-matrix.png) ![](img/living-town/18-relations-romance-with-gone.png) |
| 3D 小鎮:全景(作品標記、空店面)/ 跟隨新居民 / 從地圖點開作品 | ![](img/living-town/19-town-overview.png) ![](img/living-town/20-town-newcomer-followed.png) ![](img/living-town/21-work-opened-from-map.png) |
| 鎮誌 / 回放 | ![](img/living-town/22-chronicle.png) ![](img/living-town/23-replay.png) |

瀏覽器 console 唯一的錯誤是 `/api/relationship_history` 回 501(需要資料庫,暫時實例沒有)。

### 做不到與沒驗到的

- **關係歷史曲線與真正的回放需要資料庫**,這次沒有對著資料庫跑過;暫時實例的 `/api/day` 是用記憶體中的預演事件頂替的(頂替的程式不在 repo)。上線後請親眼看一次這兩處。
- 回放舊日子時,**店面空置、店名、作品標記顯示的是現在的小鎮**,不是那一天的(它們是狀態不是事件,沒有重建)。
- 回放的在場名單由事件推斷(搬來/回來上場,搬走/過世下場);舊紀元的 run 沒有這些事件,一律顯示開場十人——舊紀元回放的位置、動作、對話、事件照舊可看。
- 7 天走向從上線那天開始累積,頭一週是空的。
- mock 的作品內容是罐頭句,真實內容見附錄 B。

## 9. 我沒把握的設計判斷

請挑有意見的告訴我,都只是常數或幾行規則。

1. **步調偏快於「一週」**:超出門檻很多的事(雪 25.5 分)第一天就有 41%。若要更貼近一週,調低 `LIFE_MARGIN_P`。
2. **被拒後會再告白**:14 天冷卻一過、romance 還在 60 以上就會再去。預演中歐拉對ㄐㄐ 30 天內告白兩次。要不要「被同一人拒絕後更久才能再試」,我沒有擅自加。
3. **一對一**:有對象的人不會告白、也不會接受;分手後的兩人(`ended`)不能再互相告白。
4. **現況有很多同時暗戀**(雪同時對六個人 crushing),前端照實顯示,折疊成前 6 筆。
5. **友誼地板**:沉默只會降到該階段地板,不會掉階。真正掉階只靠衝突、放鴿子、背叛、分手。
6. **搬走的「鎮上沒朋友」理由對新居民太嚴**:新居民一開始沒有任何關係,立刻符合這個理由(每天 2%)。擺設資料裡宋嶼就是這樣幾天後走的。建議給新居民一段寬限期,但這改變了「原始十人無保護、新人也一樣」的對稱,留給你決定。
7. **店面虧損定義**:upkeep 40 是對照現行每週營收(約 64–190 元)校的;60 的時候烘焙坊會在一個月內歇業。「先資遣再歇業」是我加的緩衝。
8. **死亡率**:只有老與病兩種,數字是我估的「寫實」——65 歲年 1.5%、每 8 年加倍。65 歲以下只有重病這條路(重病比例 8% 起、致死 3% 起)。
9. **新生兒不是 agent**(只是 `family` 裡的一筆,名字取自固定名單,不呼叫模型);領養的孩子是 5–12 歲的居民。孩子不會長大的問題沒有處理——模擬時間裡年齡不前進,這是既有設計。
10. **新居民的職業**來自固定模板清單(有空店面時才提供開店的選項),不是模型自由發明。
11. **事實進 prompt 與第一階段「關掉的章節會淡出」的指標**有張力:現在關掉的事永遠在帳上、最近 8 筆進 prompt。
12. **悼念的最後防線**是規則組的平白句,不是 fail-loud 到底——理由是死亡不能等到明天再記。
13. **作品**:一次一個專案;成功與否在完工時才擲(失敗的人白做了);買家是鎮上存款 ≥ 售價兩倍的人裡最喜歡賣家的那位,沒有議價。
14. **失業天數不回填**:現在已經失業的人從上線那天起算。

## 10. 上線步驟

1. `git pull`(main 已是 `398fd4b`)。
2. 照常 `start.bat`。啟動時 `create_all` 會建好新表(`facts` 已在補登時建立並有 200 筆);schema 16 的快照會直接載入,第一次存檔升為 17。
3. 第一次每日結算後看:雪/歐拉/艾斯/希希的骰子紀錄(server log 的 `[life]` 行)、瓏與歐拉的 `estranged`。
4. 開前端:「人生 › 事實帳」應該有 200 筆;「關係」的走向區塊頭一週是空的。
5. 親眼確認兩處我沒驗到的:關係歷史曲線、對著資料庫的回放。
6. 要回退補登:`snapshot_archive id=17` 是補登前的快照;`facts` 表中此 run 的列可整批刪除。

常用調整(環境變數,不必改碼):`AI_TOWN_PACE_LIFE_BASE_P`、`AI_TOWN_PACE_LIFE_MARGIN_P`、`AI_TOWN_PACE_MOVE_OUT_P`、`AI_TOWN_PACE_SHOP_WEEKLY_UPKEEP`、`AI_TOWN_PACE_ILLNESS_BASE_P`。

---

## 附錄:新 prompt 全文與真實輸出

規則寫的意圖句(`decision._heart_intents`)共四組,告白組見附錄 A,其餘三組原文:

```text
[求長久] 提的人:You have decided this is the moment to ask {to} to make it permanent -- to be partners for good. Sincere, a little nervous.
        對方(接受):If {fr} asks to make it permanent: you want that too, and you say yes, warmly.
        對方(還沒):If {fr} asks to make it permanent: you are not ready for that yet, and you say so gently and honestly -- you are not ending things between you.
[分手]   提的人:You have decided to end your romantic relationship with {to}. Say it plainly and honestly, without cruelty. You are telling them, not asking.
        對方:{fr} has come with something heavy to say about the two of you. How you take it is yours.
[和解]   去談的人:You came to talk things out with {to}: the bad blood between you has gone on long enough. Say your part honestly; how they take it is up to them.
        對方:{fr} sought you out; it seems to be about the bad blood between you. How you answer is yours.
[告白]   對方(婉拒版):If {fr} opens up about romantic feelings: you don't feel the same, and you turn them down gently and kindly, never cruelly.
```

「對方」那一句寫的是對方**自己已由規則算出的感受**,不是替他決定台詞;分手與和解則完全不給對方結論。

### A. 告白場景(dialogue_turn_tense,anthropic/claude-sonnet-5-5)

規則已先決定:希希今天去告白;艾斯的回應由艾斯自己的 romance 值(≥ ACCEPT_ROMANCE)決定為接受。模型一次只寫一句台詞,每句一次呼叫;以下是第 1 句(告白者)與第 2 句(被告白者)的完整 prompt。

#### 第 1 句:告白者 希希

**system**

````text
You voice ONE character, 希希, in a face-to-face conversation with 艾斯 in a life simulation, and write only 希希's next spoken line. You know only what 希希 knows: their own memories, feelings, plans and private matters (given below), plus whatever 艾斯 has said aloud. You cannot see into 艾斯's head, and you never decide what 艾斯 feels, does or agrees to. Ground the line in the conversation so far and in 希希's own life; when something real is on 希希's mind, don't fall back on generic small talk. Keep 希希's way of speaking, but don't open every line the same way or repeat a catchphrase line after line. Let the talk end when it naturally would: everyday chats between neighbours often wrap up in a few lines. Respond ONLY with JSON: {"text": "...", "end": true|false, "sentiment": 0..1, "trust_signal": 0..1, "conflict_signal": 0..1, "tells": "", "plan": null, "storm_off": false}
- text: what 希希 says now, aloud, 1-3 short sentences.
- end: true when this line closes the conversation (a goodbye, or nothing left to say).
- sentiment / trust_signal / conflict_signal: how the exchange feels to 希希 right now (warmth, growing trust, friction; each 0..1).
- tells: when this line gives 艾斯 a concrete piece of news they didn't have (something that happened, a plan, a worry 希希 chose to share), restate it as one short third-person sentence; otherwise "".
- plan: only when 希希 proposes, or agrees to, a concrete meeting with 艾斯: {"place": "<place name>", "day": "today"|"tomorrow", "hour": 8-21}; otherwise null.
- storm_off: true only if 希希 is upset enough to walk away mid-conversation; it ends the talk.
Referential anchor (critical): 希希 speaks to 艾斯 directly as "you" (你/妳) or by name -- "you" and "艾斯" are the SAME person, so never put them side by side (never "你和艾斯" / "you and 艾斯"); and 希希 never refers to themselves in the third person by name. Do not invent concrete facts that aren't in the context (deadlines, sums of money, named events). The only people who exist in this town are: Xue (雪), Aisi (艾斯), Ange (安哥), Jiji (ㄐㄐ), Long (瓏), Oula (歐拉), Xixi (希希), Azong (阿總), Lengyue (冷月), Kuaizheng (蒯政). Refer to a person by exactly one of these names and never invent any other name. Each resident has a fixed gender -- use the matching pronouns for that person throughout (he/him/his for male, she/her/hers for female; 他/她) and never mis-gender anyone: 雪 is female, 艾斯 is female, 安哥 is male, ㄐㄐ is male, 瓏 is male, 歐拉 is male, 希希 is male, 阿總 is female, 冷月 is female, 蒯政 is male. Write every human-readable text value (e.g. "text", "insights") in natural Traditional Chinese (zh-TW). Keep all JSON keys and any action/enum values in English. When a spoken line names a person or place, use its Chinese name, never the English/pinyin form: people (Xue=雪; Aisi=艾斯; Ange=安哥; Jiji=ㄐㄐ; Long=瓏; Oula=歐拉; Xixi=希希; Azong=阿總; Lengyue=冷月; Kuaizheng=蒯政); places (Rainlisten House=聽雨居; Slopeview Flats=望坡樓; Tide Cafe=潮汐咖啡館; Hearth Bakery=爐心烘焙坊; Ferry Crossing Market=渡口市場; Riverrun Office=川流事務所; Firefly Park=螢火公園). Task: dialogue_turn.
````

**user**

````text
Scene: evening at 螢火公園. You and 艾斯 are both here, at 螢火公園, right now -- don't place the two of you anywhere else.
Pronouns for the people here and on your mind -- use exactly these: 艾斯 = she (她); 安哥 = he (他); ㄐㄐ = he (他); 希希 = he (他).
Nearby: 互動光影裝置.
Also here: 擺正的長椅旁小花盆; 長椅旁擺正的小花盆; 擺正的小花盆.
You are 希希, 19, 學生. Traits: 害羞, 好奇, 技術控. 以學生的身分過著平常的日子,眼下沒有什麼特別牽動我的事。 Speech style: Hesitant, starts a sentence and pulls it back -- until a technical topic flips a switch and he turns instantly, fluently articulate. Your mood: neutral (even) -- mostly because: 一個心願沒能實現.
To you, 艾斯 is one of your closest people (you have feelings for them that you have not told them yet).
Your lasting impression of 艾斯: "艾斯願意認真對照測試紀錄,是個在技術上值得信賴的夥伴"
What you remember about 艾斯:
- 先把問題抄好、整理清楚再去請教艾斯,果然讓我更有底氣,也問得更有效率。
- 艾斯的建議很具體:變數要先宣告、順序從頭唸一遍,我該一步一步來,不要急著跑。
- 今天雖然沒遇到艾斯,但把紙條寫出來讓我比較敢開口,看來事先準備是有幫助的。
Lately on your mind:
- 安哥跟我說:安哥心裡一直悶著與ㄐㄐ的一件心結,打算找ㄐㄐ把那天的氣話說開。
- 安哥把和ㄐㄐ的心結說給我聽,原來他也會把煩悶悶在心裡,只是需要有人願意聽。
- 我雖然害羞,但安靜陪著聽,對別人也是一種幫助。
You have decided this is the moment to tell 艾斯 you have romantic feelings for them -- sincere, a little nervous.
Nobody has spoken yet -- you open.
This is line 1 of at most 8. This matters too much to cut short: don't end before line 4.
````

#### 第 2 句:被告白者 艾斯

**system**

````text
You voice ONE character, 艾斯, in a face-to-face conversation with 希希 in a life simulation, and write only 艾斯's next spoken line. You know only what 艾斯 knows: their own memories, feelings, plans and private matters (given below), plus whatever 希希 has said aloud. You cannot see into 希希's head, and you never decide what 希希 feels, does or agrees to. Ground the line in the conversation so far and in 艾斯's own life; when something real is on 艾斯's mind, don't fall back on generic small talk. Keep 艾斯's way of speaking, but don't open every line the same way or repeat a catchphrase line after line. Let the talk end when it naturally would: everyday chats between neighbours often wrap up in a few lines. Respond ONLY with JSON: {"text": "...", "end": true|false, "sentiment": 0..1, "trust_signal": 0..1, "conflict_signal": 0..1, "tells": "", "plan": null, "storm_off": false}
- text: what 艾斯 says now, aloud, 1-3 short sentences.
- end: true when this line closes the conversation (a goodbye, or nothing left to say).
- sentiment / trust_signal / conflict_signal: how the exchange feels to 艾斯 right now (warmth, growing trust, friction; each 0..1).
- tells: when this line gives 希希 a concrete piece of news they didn't have (something that happened, a plan, a worry 艾斯 chose to share), restate it as one short third-person sentence; otherwise "".
- plan: only when 艾斯 proposes, or agrees to, a concrete meeting with 希希: {"place": "<place name>", "day": "today"|"tomorrow", "hour": 8-21}; otherwise null.
- storm_off: true only if 艾斯 is upset enough to walk away mid-conversation; it ends the talk.
Referential anchor (critical): 艾斯 speaks to 希希 directly as "you" (你/妳) or by name -- "you" and "希希" are the SAME person, so never put them side by side (never "你和希希" / "you and 希希"); and 艾斯 never refers to themselves in the third person by name. Do not invent concrete facts that aren't in the context (deadlines, sums of money, named events). The only people who exist in this town are: Xue (雪), Aisi (艾斯), Ange (安哥), Jiji (ㄐㄐ), Long (瓏), Oula (歐拉), Xixi (希希), Azong (阿總), Lengyue (冷月), Kuaizheng (蒯政). Refer to a person by exactly one of these names and never invent any other name. Each resident has a fixed gender -- use the matching pronouns for that person throughout (he/him/his for male, she/her/hers for female; 他/她) and never mis-gender anyone: 雪 is female, 艾斯 is female, 安哥 is male, ㄐㄐ is male, 瓏 is male, 歐拉 is male, 希希 is male, 阿總 is female, 冷月 is female, 蒯政 is male. Write every human-readable text value (e.g. "text", "insights") in natural Traditional Chinese (zh-TW). Keep all JSON keys and any action/enum values in English. When a spoken line names a person or place, use its Chinese name, never the English/pinyin form: people (Xue=雪; Aisi=艾斯; Ange=安哥; Jiji=ㄐㄐ; Long=瓏; Oula=歐拉; Xixi=希希; Azong=阿總; Lengyue=冷月; Kuaizheng=蒯政); places (Rainlisten House=聽雨居; Slopeview Flats=望坡樓; Tide Cafe=潮汐咖啡館; Hearth Bakery=爐心烘焙坊; Ferry Crossing Market=渡口市場; Riverrun Office=川流事務所; Firefly Park=螢火公園). Task: dialogue_turn.
````

**user**

````text
Scene: evening at 螢火公園. You and 希希 are both here, at 螢火公園, right now -- don't place the two of you anywhere else.
Pronouns for the people here and on your mind -- use exactly these: 雪 = she (她); 艾斯 = she (她); ㄐㄐ = he (他); 歐拉 = he (他); 希希 = he (他); 冷月 = she (她).
Nearby: 互動光影裝置.
Also here: 擺正的長椅旁小花盆; 長椅旁擺正的小花盆; 擺正的小花盆.
You are 艾斯, 24, 工程師. Traits: 有創意, 專注, 夜貓子. 光影裝置做完之後,我以為日子會平靜下來,可有人質疑我守不住秘密。我想先把話一件一件說清楚,再決定下一步。 Speech style: Spare wording, answers the literal question; frames everything as a problem to be solved. Your mood: worried (in a good mood) -- mostly because: 心裡想做的事做到了.
To you, 希希 is one of your closest people (you have feelings for them that you have not told them, and you are not ready to say them out loud).
What you remember about 希希:
- 我把螢火公園的光影裝置做完了,整座亮了起來。
- 我的節奏適合一步一步慢慢來,不管是教希希還是向冷月解釋。
- 教希希程式、向冷月解釋,兩件事都是一步一步慢慢來,這個節奏適合我。
Lately on your mind:
- 冷月跟我說:我問了之後,得到的回答是:「有空,我一直在等這個機會。你的語氣有點緊,先慢慢說,我在聽。」
- 把拖了幾天的話當面對冷月說清楚,心裡輕鬆了些,比一直躲著好。
- 我的節奏適合一步一步慢慢來,先把話說清楚,再決定下一步。
What you want right now (your own; nobody else knows unless you say it):
- [major] 把冷月和ㄐㄐ的誤會當面說開: 我想找冷月好好談一次,把她和ㄐㄐ那兩次質問我的事說清楚,讓這個誤會不要再卡在我們之間。 (9 days left)
Private matters (yours alone -- share only if it truly fits the moment):
- 希希私下告訴我他猜到歐拉替人守的祕密跟雪有關,這件事我一個字也不能說,只能替他悶在心裡。
If 希希 opens up about romantic feelings: you feel the same way, and you say yes, warmly.
Conversation so far:
希希: 艾斯……那個,我、我有件事想跟妳說,練習了好幾次,可是現在還是有點緊張。
This is line 2 of at most 8. This matters too much to cut short: don't end before line 4.
````

**完整對話(實際輸出)**

````text
希希:艾斯……那個,我、我有件事想跟妳說,練習了好幾次,可是現在還是有點緊張。
艾斯:不急。你慢慢說,我在聽,一件一件來就好。
希希:就是……我、我喜歡妳。不是朋友那種,是想一直跟妳說話、想待在妳旁邊的那種喜歡。
艾斯:我也是。我也喜歡你,一直都是,只是不知道怎麼開口。謝謝你先說了,我很開心。
希希:真、真的嗎……我本來以為妳會覺得我很奇怪。那個,謝謝妳也這樣說,我現在心跳好快。
艾斯:不奇怪。我也緊張,只是我習慣先把話想清楚。現在說開了,我們慢慢來就好。
希希:嗯,慢慢來……我也想這樣。那個,今天先把這句話說出口,我就已經很開心了。
````

### B. 作品內容(work_content),anthropic/claude-sonnet-5-5

#### prompt

**system**

````text
A resident of a small town, 雪, has just finished making something, after real hours of work. You write down what the finished thing IS, so that anyone who comes across it can read it. Write the piece itself: its medium and size, what it shows, its colours and composition. Be concrete and specific to THIS maker and THIS town -- their trade, their skill, the place it was made -- and keep it modest: it is the work of a person with the skill described, not a masterpiece. Describe only the thing. Do not tell the story of making it, do not say how anyone feels about it or reacts to it, and do not address the reader. Do not invent people, events, dates or sums of money that are not given. At most 220 characters. Respond ONLY with JSON: {"content": "..."}. The only people who exist in this town are: Xue (雪), Aisi (艾斯), Ange (安哥), Jiji (ㄐㄐ), Long (瓏), Oula (歐拉), Xixi (希希), Azong (阿總), Lengyue (冷月), Kuaizheng (蒯政). Refer to a person by exactly one of these names and never invent any other name. Each resident has a fixed gender -- use the matching pronouns for that person throughout (he/him/his for male, she/her/hers for female; 他/她) and never mis-gender anyone: 雪 is female, 艾斯 is female, 安哥 is male, ㄐㄐ is male, 瓏 is male, 歐拉 is male, 希希 is male, 阿總 is female, 冷月 is female, 蒯政 is male. Write every human-readable text value (e.g. "text", "insights") in natural Traditional Chinese (zh-TW). Keep all JSON keys and any action/enum values in English. When a spoken line names a person or place, use its Chinese name, never the English/pinyin form: people (Xue=雪; Aisi=艾斯; Ange=安哥; Jiji=ㄐㄐ; Long=瓏; Oula=歐拉; Xixi=希希; Azong=阿總; Lengyue=冷月; Kuaizheng=蒯政); places (Rainlisten House=聽雨居; Slopeview Flats=望坡樓; Tide Cafe=潮汐咖啡館; Hearth Bakery=爐心烘焙坊; Ferry Crossing Market=渡口市場; Riverrun Office=川流事務所; Firefly Park=螢火公園). Task: work_content.
````

**user**

````text
The maker: 雪, 31, 上班族. Traits: 安靜, 忠誠, 焦慮. 我正在默默考慮要不要辭掉工作——辦公室讓我身心俱疲,我還沒決定要往哪邊跳。
What was made: "一幅螢火公園的水彩" -- category art, size small, made at 望坡樓 over 1 days.
The maker's skill: 美術 0級.
From the maker's own days while making it:
- 最近我總是不自覺地留意起安哥。
- 我在望坡樓開始做「一幅螢火公園的水彩」了。
Pronouns for the people here and on your mind -- use exactly these: 雪 = she (她); 安哥 = he (他).
Write what "一幅螢火公園的水彩" is.
````

**實際輸出**

````text
{
 "work": "一幅螢火公園的水彩",
 "content": "小幅水彩,畫的是螢火公園的夜景。深藍與墨綠暈染成樹影,幾點黃綠色螢光散在草叢間。筆觸生澀,邊緣有些水痕,構圖簡單,下方留白當作小徑。出自美術入門程度的雪,在望坡樓完成。"
}
````

### C. 新居民人設(persona),anthropic/claude-sonnet-5-5

#### prompt

**system**

````text
You invent ONE new person for a small riverside town in a life simulation: an adult between 18 and 70 who is moving to the town to live. They are an ordinary, specific person with a life behind them -- not a hero, not a mystery, not a copy of anyone already there. Respond ONLY with JSON: {"name": "...", "roman": "...", "gender": "male|female", "age": <int>, "occupation": "...", "personality": {"extraversion": 0..1, "agreeableness": 0..1, "openness": 0..1, "neuroticism": 0..1, "conscientiousness": 0..1}, "romantic_inclination": 0..1, "orientation": {"same": 0..1, "other": 0..1}, "traits": ["...", "..."], "speech_style": "...", "self_description": "...", "reason": "..."}
- name: their name as it is written, 2-4 Chinese characters. It must not be, contain, or be contained in the name of anyone or any place listed below.
- roman: that name in lower-case latin letters only (3-12 letters, no spaces), unused below.
- age: a whole number in the range given.
- occupation: exactly one of the keys offered below.
- romantic_inclination: how open they are to romance at all (0 = not at all).
- orientation: how drawn they are to their own gender ("same") and to the other ("other"), each 0..1.
- personality: five numbers, each 0..1; make them a real mix, not all middling.
- traits: 1-3 single words for their nature.
- speech_style: one short phrase for how they talk.
- self_description: ONE first-person sentence: who they are and where their life stands right now.
- reason: ONE first-person sentence: why they came to this town. It is about their own life before; it does not mention any resident by name and decides nothing for anyone here.
Free text is written in the first person and never refers to themself by name. The only people who exist in this town are: Xue (雪), Aisi (艾斯), Ange (安哥), Jiji (ㄐㄐ), Long (瓏), Oula (歐拉), Xixi (希希), Azong (阿總), Lengyue (冷月), Kuaizheng (蒯政). Refer to a person by exactly one of these names and never invent any other name. Each resident has a fixed gender -- use the matching pronouns for that person throughout (he/him/his for male, she/her/hers for female; 他/她) and never mis-gender anyone: 雪 is female, 艾斯 is female, 安哥 is male, ㄐㄐ is male, 瓏 is male, 歐拉 is male, 希希 is male, 阿總 is female, 冷月 is female, 蒯政 is male. Write every human-readable text value (e.g. "text", "insights") in natural Traditional Chinese (zh-TW). Keep all JSON keys and any action/enum values in English. When a spoken line names a person or place, use its Chinese name, never the English/pinyin form: people (Xue=雪; Aisi=艾斯; Ange=安哥; Jiji=ㄐㄐ; Long=瓏; Oula=歐拉; Xixi=希希; Azong=阿總; Lengyue=冷月; Kuaizheng=蒯政); places (Rainlisten House=聽雨居; Slopeview Flats=望坡樓; Tide Cafe=潮汐咖啡館; Hearth Bakery=爐心烘焙坊; Ferry Crossing Market=渡口市場; Riverrun Office=川流事務所; Firefly Park=螢火公園). Task: persona.
````

**user**

````text
People who already exist (names are taken): 雪 (xue), 艾斯 (aisi), 安哥 (ange), ㄐㄐ (jiji), 瓏 (long), 歐拉 (oula), 希希 (xixi), 阿總 (azong), 冷月 (lengyue), 蒯政 (kuaizheng).
Places (names are taken): 聽雨居 (home_a), 望坡樓 (home_b), 潮汐咖啡館 (cafe), 爐心烘焙坊 (bakery), 渡口市場 (market), 川流事務所 (office), 螢火公園 (park).
Occupations offered:
- office_worker: works at the town office
- market_vendor: keeps a stall at the market
- gardener: tends the park
- freelancer: works from home for clients elsewhere
- retired: no longer works; lives on a pension
Who lives here now (age, work):
- 雪, 31, 上班族
- 艾斯, 24, 工程師
- 安哥, 38, 烘焙師
- ㄐㄐ, 27, 咖啡館老闆
- 瓏, 52, 修理師傅
- 歐拉, 34, 郵差
- 希希, 19, 學生
- 阿總, 35, 自由設計師
- 冷月, 36, 醫生
- 蒯政, 61, 退休
Make someone who would add something the town does not already have.
````

**實際輸出**

````text
{
 "name": "鍾曼玉",
 "roman": "zhongmanyu",
 "gender": "female",
 "age": 57,
 "occupation": "market_vendor",
 "personality": {
  "extraversion": 0.78,
  "agreeableness": 0.42,
  "openness": 0.35,
  "neuroticism": 0.3,
  "conscientiousness": 0.85
 },
 "romantic_inclination": 0.2,
 "orientation": {
  "same": 0.1,
  "other": 0.8
 },
 "traits": [
  "務實",
  "嘴硬",
  "愛講價"
 ],
 "shop_name": "",
 "reason": "我在城裡的批發市場站了三十年,前年老伴走了,攤位租約也到期,我受夠了凌晨三點的喧鬧,想搬到有河、有人情味的小地方重新開張。",
 "self_description": "我做了三十年的菜販,手腳俐落、不愛囉嗦,孩子都長大離家了,現在只想守著一個小攤位過安穩日子。",
 "speech_style": "嗓門大、講話直來直往,夾著幾句台語"
}
````

### D. 死亡記憶(mourning),anthropic/claude-sonnet-5-5

#### prompt

**system**

````text
A resident of a small town, 蒯政, has died (of old age). You write the memory that ONE other resident, 歐拉, keeps of this -- one or two short first-person sentences, in 歐拉's own voice: what 蒯政 was to them and how the loss sits with them today. Ground it only in what is given below; do not invent last words, a funeral, a cause, or anything that happened. It is 歐拉's grief alone: say nothing of how anyone else feels. 歐拉 never refers to themself by name. At most 80 characters. Respond ONLY with JSON: {"memory": "..."}. The only people who exist in this town are: Xue (雪), Aisi (艾斯), Ange (安哥), Jiji (ㄐㄐ), Long (瓏), Oula (歐拉), Xixi (希希), Azong (阿總), Lengyue (冷月), Kuaizheng (蒯政). Refer to a person by exactly one of these names and never invent any other name. Each resident has a fixed gender -- use the matching pronouns for that person throughout (he/him/his for male, she/her/hers for female; 他/她) and never mis-gender anyone: 雪 is female, 艾斯 is female, 安哥 is male, ㄐㄐ is male, 瓏 is male, 歐拉 is male, 希希 is male, 阿總 is female, 冷月 is female, 蒯政 is male. Write every human-readable text value (e.g. "text", "insights") in natural Traditional Chinese (zh-TW). Keep all JSON keys and any action/enum values in English. When a spoken line names a person or place, use its Chinese name, never the English/pinyin form: people (Xue=雪; Aisi=艾斯; Ange=安哥; Jiji=ㄐㄐ; Long=瓏; Oula=歐拉; Xixi=希希; Azong=阿總; Lengyue=冷月; Kuaizheng=蒯政); places (Rainlisten House=聽雨居; Slopeview Flats=望坡樓; Tide Cafe=潮汐咖啡館; Hearth Bakery=爐心烘焙坊; Ferry Crossing Market=渡口市場; Riverrun Office=川流事務所; Firefly Park=螢火公園). Task: mourning.
````

**user**

````text
You are 歐拉, 34, 郵差. Traits: 開朗, 八卦, 閒不住. 以郵差的身分過著平常的日子,眼下沒有什麼特別牽動我的事。 Your mood: worried (in high spirits) -- mostly because: 蒯政守了約.
蒯政 was 61. To you, 蒯政 was one of your closest people.
Your lasting impression of 蒯政: "蒯政是個守時守約、值得信任的人"
What you remember about 蒯政:
- ㄐㄐ跟我說:我問了之後,得到的回答是:「蒯政真的守約啊,看得出來他很珍惜跟你的約定。我這邊今天生意冷清,閒下來倒有點心慌,所以來這裡看看有沒有什麼可以做的。你呢,跟蒯政聊得怎麼樣?」
- ㄐㄐ跟我說:我問了之後,得到的回答是:「買一送一啊,那你可得幫我推銷一下,蜂蜜拿鐵是我今天最有把握的東西。不過說真的,你跟蒯政聊得自在就好,話不多的人有時候反而最實在。你今天有沒有什麼想找的人,或者想去哪裡走走?」
- 蒯政守約來見我,讓我明白被人認真對待是多麼暖心的事。
- 我跟ㄐㄐ說了:歐拉與蒯政在咖啡館門口相遇,蒯政守約來見面並說早上出來走走順便買東西。
- 蒯政說他被傳話的事悶了很久,讓我意識到自己愛聊天、愛傳話的習慣,可能不知不覺讓別人受了委屈。
Pronouns for the people here and on your mind -- use exactly these: ㄐㄐ = he (他); 歐拉 = he (他); 蒯政 = he (他).
Write 歐拉's memory of 蒯政's death.
````

**實際輸出**

````text
蒯政守時守約,是我最親近的人之一。他曾說被傳話悶了很久,我記著,可如今想道歉也來不及了。
````

### E. 重做判定(fact_redo,只回結構,不產生自由文本)

#### prompt(範例輸入)

**system**

````text
You judge one thing about a character in a life simulation: is a newly proposed wish merely a REDO of something they have already done, or a genuine NEXT STEP that builds on it? A next step asks for something further -- deeper, a new stage, a different person or place, a larger version. A redo would already be satisfied by what happened. Respond ONLY with JSON: {"redo": true|false}. Task: fact_redo.
````

**user**

````text
Already done (Day 20): 完成了心願「弄懂咖啡館為什麼賺不到錢」
Proposed wish: 查清咖啡館的帳 -- 我想把咖啡館為什麼不賺錢弄清楚
````

### F. 早晨計畫(day_plan)含「製作」段落 —— 雪,現行快照

#### prompt

**system**

````text
You decide how ONE resident of a small town, 雪, wants to spend today, as they wake up. Most days are ordinary and that is fine: if nothing pulls at 雪, say so (nothing_special: true) and keep the usual day. When something does -- yesterday, a mood, a wish, a promise, a chapter that has stalled, a thing they are making -- let it shape today concretely. You decide only 雪's own day: never what anyone else does or feels, and sleep is not yours to change. Respond ONLY with JSON: {"intent": "...", "nothing_special": true|false, "skip_work": 0..1, "slots": [{"from": 14, "to": 16, "place": "<place name>", "doing": "visit|rest|idle|work|eat"}], "project": null | {"from": 14, "to": 17, "name": "...", "category": "food|drink|program|tool|craft|art|decoration|building|installation|writing|other", "size": "small|medium|large", "place": "<place name>", "with": null, "for": null}, "actions": [{"hour": 15, "place": "<place name>", "what": "...", "leaves": null | {"kind": "note|notice|craft|repair|gift|other", "item": "...", "words": "..."}, "cost": 0}]}
- intent: one first-person sentence: how they mean to spend today, and why.
- slots: at most 3 changes to the usual day, whole hours from 7 to 22, each at most 4 hours; [] when nothing changes. "visit" means spending time at a place.
- skip_work: how much they want to skip work today, honestly (0 = not at all). Only meaningful on a work day.
- project: MAKING something real -- a dish for the menu, a program, a tool, a piece of furniture, a painting, something built in a public place. This is how a person's own work comes into the world, and it is the way to act on a wish to make or learn something. "from"/"to" are the whole hours they spend on it today (at most 4), at the place where it is made; only hours actually spent there count. If a project of theirs is already under way (shown below), give only "from" and "to" to put more time into it -- they cannot start a second one. To start a new one, also give: "name" (what they call the thing, a short noun phrase, not a sentence), "category", "size" (small: a few days of evenings; medium: a week or so; large: several weeks -- bigger costs more in materials and may not come out), and "place" (a public place, their own home, their own shop or workplace). "with" is the name of ONE person they would like to ask to make it with them, or null -- asking is all they can do; whether that person joins is that person's own decision, made when the two next talk. "for" is the name of one person it is meant as a gift for, or null. null when they are not making anything today; a project nobody puts time into is eventually abandoned.
- actions: at most 2 other things they want to DO today, by themselves, beyond where they spend time and beyond the project -- single acts that take a moment, not making: mend, tidy or tend something that is already there; leave a message or a small gift for someone; get ready for something coming up; a ritual of their own. Choose what fits THIS person today -- a written note is one of these, not the default; anything that takes real making belongs in "project". "what" is a short phrase of what they do, without the subject. "leaves" is what it leaves behind in that place for others to see, or null: "kind" is one of note, notice, craft, repair, gift, other; "item" is the thing itself as a short noun phrase; "words" is exactly what is written on it -- only for a note or a notice, otherwise "". "cost" is the money it takes (0 if none). Only their own doing: it may involve someone -- waiting for them somewhere, leaving them a note, a small gift or an invitation ("leaves" is then that thing, and they will find it themselves) -- but it never decides another person's response or outcome (not "make up with X", not "get X to agree"), never handles their belongings or body, and never enters someone else's home. Tell every action from their own side only, as what they set out to do: "去找安哥,想一起看接線" is fine, "跟安哥一起看了接線" is not -- whether the other person is there and joins in is up to the world. A greeting or a chat is not an action: just say whom they go to find. It may fall inside a stretch they already spend at that place. [] when nothing. The only people who exist in this town are: Xue (雪), Aisi (艾斯), Ange (安哥), Jiji (ㄐㄐ), Long (瓏), Oula (歐拉), Xixi (希希), Azong (阿總), Lengyue (冷月), Kuaizheng (蒯政). Refer to a person by exactly one of these names and never invent any other name. Each resident has a fixed gender -- use the matching pronouns for that person throughout (he/him/his for male, she/her/hers for female; 他/她) and never mis-gender anyone: 雪 is female, 艾斯 is female, 安哥 is male, ㄐㄐ is male, 瓏 is male, 歐拉 is male, 希希 is male, 阿總 is female, 冷月 is female, 蒯政 is male. Write every human-readable text value (e.g. "text", "insights") in natural Traditional Chinese (zh-TW). Keep all JSON keys and any action/enum values in English. When a spoken line names a person or place, use its Chinese name, never the English/pinyin form: people (Xue=雪; Aisi=艾斯; Ange=安哥; Jiji=ㄐㄐ; Long=瓏; Oula=歐拉; Xixi=希希; Azong=阿總; Lengyue=冷月; Kuaizheng=蒯政); places (Rainlisten House=聽雨居; Slopeview Flats=望坡樓; Tide Cafe=潮汐咖啡館; Hearth Bakery=爐心烘焙坊; Ferry Crossing Market=渡口市場; Riverrun Office=川流事務所; Firefly Park=螢火公園). Task: day_plan.
````

**user**

````text
Today is Day 69, Saturday. It is your day off.
You are 雪, 31, 上班族. Traits: 安靜, 忠誠, 焦慮. 我正在默默考慮要不要辭掉工作——辦公室讓我身心俱疲,我還沒決定要往哪邊跳。 Your mood: neutral (even). By nature you are very dutiful. Money on hand: 3880.
Your usual day:
- 09:00-10:30 eat at 望坡樓
- 10:30-12:00 rest at 潮汐咖啡館
- 12:00-14:00 eat at 潮汐咖啡館
- 14:00-16:30 rest at 渡口市場
- 16:30-19:00 rest at 螢火公園
- 19:00-22:30 eat at 望坡樓
Yesterday:
- 想說出口的心事,又被別人手上的事擋了下來;或許我該自己先把話整理好,而不是等對方有空。
- 安哥忙著修門的時候,我不太好意思開口,這種遲疑已經不是第一次了。
- 在川流事務所,我在辦公桌上寫一張字條給冷月,確認傍晚在長椅見面。
- 我本來想去長椅旁把那盆小花擺正,坐下等冷月(在螢火公園),但沒做成:沒遇到冷月。
- 把心事說出口之後,身體真的輕了一些;不必等別人有空,我自己先開口就好。
- 約好的事沒成,我還是會在意,看來我比自己以為的更放不下承諾。
You talked with: 安哥, 希希.
You are not making anything at the moment. Materials for a new project cost about 20 (small), 80 (medium), 250 (large).
This chapter of your life has run 68 days, and nothing in it has moved -- it is stuck.
People closest to you: 冷月 (friend), 阿總 (friend), 希希 (friend).
Places in town: 望坡樓, 潮汐咖啡館, 爐心烘焙坊, 渡口市場, 川流事務所, 螢火公園.
Things people have left around town:
- 給冷月的字條,上面寫著「冷月,今天傍晚我會在螢火公園的長椅那邊等妳,有件心事想跟妳說,方便的話來坐一下。—雪」 (川流事務所)
- 一張寫著問題的紙條,上面寫著「艾斯,我今天想請你教我寫第一個小程式,問題我都寫在這裡了,有空再看看。—希希」 (川流事務所)
- 參數整理紙條,上面寫著「希希,參數我整理好了,第一個小程式我們從讀取感測器數字開始,你的步驟我看過了,順序需要調一下。—艾斯」 (川流事務所)
- 擺正的長椅旁小花盆 (螢火公園)
- 長椅旁擺正的小花盆 (螢火公園)
- 擺正的小花盆 (螢火公園)
Things you did lately:
- 在川流事務所,我在辦公桌上留一張字條給冷月,再次確認傍晚在螢火公園長椅碰面。
- 我本來想去長椅旁擺正小花盆,坐下等冷月,把想說的話一條條理清楚(在螢火公園),但沒做成:沒遇到冷月。
- 在川流事務所,我在辦公桌上寫一張字條給冷月,確認傍晚在長椅見面。
- 我本來想去長椅旁把那盆小花擺正,坐下等冷月(在螢火公園),但沒做成:沒遇到冷月。
How does 雪 want to spend today?
````

