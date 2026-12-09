# 新自由文本路徑上線前的防線清單

**適用範圍**:任何把模型輸出變成居民說出口的話、記住的事、或其他居民看得見的文字的路徑。這包括新的 task、舊 task 新增的文字欄位,以及新的落地點(記憶、事件、物件描述)。

**為什麼要制度化**:同一類坑已經踩了兩次。
- **第一次(D53)**:性別 roster 只接在對話上,反思這條路徑把寫錯代名詞的英文寫進了記憶。根修 `b816652` 把 roster 接進所有生成點。
- **第二次(第三紀元 Day 2)**:逐輪對話上線時,prompt 帶了 roster,但每一句的落地點沒有掛 `gender_ok`。舊的一次性對話也沒掛,新管線延續了同一個缺口。結果「她」指希希(男性)的台詞直接上了畫面,閘門計數器是 0。

## 上線前逐項打勾

| # | 防線 | 怎麼做 | 怎麼驗 |
|---|---|---|---|
| 1 | **名字 + 性別 roster 進 prompt** | system 裡加 `roster_directive()` + `roster_gender_directive()`(英文輸出用 `english_only=True`) | 測試斷言 prompt 含「希希 is male」之類的句子 |
| 2 | **說話者身分錨點**(有「我」的文本) | 明說這是誰的第一人稱,禁止用名字自稱(見 `dialogue_turn_prompt` 的 referential anchor) | prompt 斷言 |
| 3 | **zh 品質閘門** | `_zh_reject_reason` / `_knowledge_lang_ok`(結構化文字用後者) | 餵一段英文或亂碼,斷言拒收 |
| 4 | **代名詞閘門** | `_note_gender_gate(gender_ok(text))`,**每一個**會落地的文字欄位都要過(例如台詞的 `text` 和 `tells` 要各自檢查) | 餵真實的錯誤案例,斷言拒收,且 `GATE_REJECTS["generation_gender"]` +1 |
| 5 | **roster fail-loud** | `gender_ok` 內建 `require_roster`,不要用 try/except 吞掉它 | 測試在 `_ROSTER` 為空時斷言 `RosterNotLoadedError` |
| 6 | **GATE_DIAG 診斷 log** | 拒收時印 `[gender-reject]` / `[gate-reject]` / `[ref-reject]`,帶 provider 和文字片段 | 開 `AI_TOWN_GATE_DIAG=1` 跑一次,log 裡看得到 |
| 7 | **拒收後的去處** | 由 router 換 provider 或重試;不能落 mock 罐頭,也不能讓錯的文字落地 | `no_floor=True`,或丟棄並記錄原因(例如行動的 `dropped`) |

**測試**:每條路徑在 `tests/test_free_text_checklist.py` 都要有對應的案例,而且要用真實踩到的那一句。新路徑沒有加進這支測試,就不算完成。

## 目前的路徑盤點(2026-11-01)

| 路徑 | task | 落地點 | 1 | 2 | 3 | 4 | 5 | 6 |
|---|---|---|---|---|---|---|---|---|
| 逐輪台詞 | `dialogue_turn(_tense)` | 事件(say)、聽者記憶 | ✓ | ✓ | ✓ | ✓ text + tells | ✓ | ✓ |
| 晨間意圖 | `day_plan` | 本人記憶 | ✓ | ✓(第一人稱) | ✓ | ✓ intent | ✓ | ✓ |
| 自由行動文字 / 物件 | `day_plan.actions` | 記憶、事件、`public_objects` | ✓ | ✓ | ✓ | ✓ what + leaves(item、words) | ✓ | 記入 `dropped`;物件存 kind / item / content,所有句子都由 `actions.object_phrase` 組 |
| 反思 / 信念 / 秘密 | `reflection` | 記憶、信念 | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| 願望 | `wish_generation` | 願望 | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| 收束傳記句 | `chapter_closure` | 傳記記憶 | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| 謠言轉述 / 洩漏 | `distort` / `leak` | 謠言、記憶 | ✓ | — | ✓ | ✓(這次補上:錯了就保留前一版,或改用中性句) | ✓ | ✓ |

### 活起來的小鎮(2026-12-09)新增盤點

| 路徑 | 模型寫了什麼 | 落地點 | 結論 |
|---|---|---|---|
| 告白 / 求長久 / 分手 / 和解的場面(第 1、2 站) | 沒有新 task:沿用 `dialogue_turn_tense`,只多了規則寫的意圖句(`decision._heart_intents`) | 事件(say)、聽者記憶 | 1–7 全部沿用逐輪台詞的防線;結果(接受、婉拒、還沒)由規則定,不由台詞定 |
| 事實帳句子(第 3 站) | **沒有**:`agents/facts.py` 用結構欄位 + 當事人原話(願望標題、章節標題)照模板組 | `facts` 表、快照、三個 prompt 的「已成定局」段 | 不是模型輸出,不需閘門;原話在出生時已過 3、4 |
| 作品內容(第 4 站) | `work_content`(smart):`{"content"}`,作品是什麼 | 作品的 `content`、`works` 表、事實帳 meta | 1 ✓ roster + 性別 + 代名詞提示;2 —(描述物件,沒有「我」;`writing` 類是作品本文);3 ✓ `_knowledge_lang_ok`;4 ✓ `gender_ok`(先跑,roster 空就 fail-loud);5 ✓;6 ✓ `[gender-reject]`;7 ✓ `no_floor`,寫不出來作品停在 `finishing`,隔天結算再問,不落罐頭。測試:`test_free_text_checklist.WorkContent`、`test_works.Defences` |
| 專案名稱(第 4 站) | `day_plan.project.name`(晨間計畫的新欄位) | 作品 `name`、記憶、事件、事實帳 | 沿用晨間計畫的 1、2、5、6;3 ✓ `_knowledge_lang_ok`;4 ✓ `gender_ok`;7 不合格只丟掉 project(記入 `dropped`),其餘計畫照常 |
| 邀人一起做的意圖句(第 4 站) | 沒有新 task:規則寫的意圖句進 `dialogue_turn` | 事件(say) | 沿用逐輪台詞;對方答不答應由 `works.invite_answer`(對方自己的友誼、感受、親和性骰)決定 |
| 新居民人設(第 5 站) | `persona`(smart):結構欄位 + `reason` / `self_description` / `speech_style` | 新居民的 profile、第一筆 biography 記憶、roster、快照 `profile_full` | 1 ✓ roster + 性別(也讓名字不撞);2 ✓ 三段自由文本是本人第一人稱,出現自己的名字就拒收(`self_third_person`);3 ✓ `_knowledge_lang_ok`(三段各自過);4 ✓ `gender_ok`(三段各自過,先跑);5 ✓;6 ✓;7 ✓ `no_floor`;結構欄位另由 `population.validate_persona` 規則驗(名字不撞居民/離開者/過世者/新生兒/地點、數值範圍、年齡、職業在提供清單內),不過就帶著理由重試 `PERSONA_RETRIES` 次,仍不過這週沒有人搬來,不落罐頭人。落地當下 `engine.refresh_roster()`,所有性別防線立刻認得新名字。測試:`test_population.Arriving` |
| 悼念記憶(第 5 站) | `mourning`(smart):`{"memory"}`,親近的人對一場死亡的第一人稱記憶 | 悼念者的 biography 記憶 | 1 ✓ roster + 性別 + 代名詞提示;2 ✓ 第一人稱,出現自己的名字就拒收;3 ✓;4 ✓(先跑);5 ✓;6 ✓ `[gender-reject]`;7 ✓ `no_floor`;全部 provider 都寫不出來時落規則組的平白句(`texts.death_mourn_self`:誰走了、怎麼走的),不是模型罐頭——死亡不等人。過世者留在 roster(名字 + 性別),之後提到他的句子照常受閘門管。測試:`test_population.Death` |
| 人口事件的其餘文字(第 5 站) | **沒有**:搬走、回來、生病、康復、歇業、接手、開店、資遣、出生、領養的記憶與事實句全由 `texts.T` 模板組;新生兒名字取自固定名單 | 記憶、事件、事實帳 | 不是模型輸出 |
| 願望的「已成定局」閘門(第 3 站) | `fact_redo`:只回 `{"redo": true|false}` | 不落地(只決定收不收) | 無自由文本;判不了就只留結構規則,不擋 |

**已知限制**:`gender_ok` 只判斷「只點名一位居民」的句子,同時點名兩人以上的句子不猜代名詞歸屬,一律放行。例如「等歐拉,她說…安哥」會漏掉。要不要放寬,等開發者裁決。
