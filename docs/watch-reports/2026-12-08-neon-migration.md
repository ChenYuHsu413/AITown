# 2026-12-08 資料庫搬到 Neon — 交付報告

**結果:搬家完成,驗證全過。** Neon 上是本機 `aitown-pg` 的完整副本(13 張表、193,106 筆),
`--check` 顯示會從 run `222a9a17…` 的 **Day 66 · 週三 22:08** 續跑。`.env` 沒有動,現在還沒有任何東西指向 Neon,
切換由開發者做(步驟見文末)。

有三件事需要你知道,細節在「與預期不符或有疑慮的地方」:

1. 續跑點是 **Day 66 22:08,不是任務寫的 Day 67**(搬家前已回報,你裁決照搬)。
2. **`.env.example` 沒有更新**:這個檔被權限設定擋住,我讀不到,沒有繞過。
3. 你問的那 3 筆 `llm_calls`:是 `wish_generation` 的時間戳記寫法多算了一天,不是快照之後真的有呼叫。

本報告中 Neon 主機名的端點代號以 `ep-****` 遮去;密碼與完整連線字串沒有出現在任何輸出、log、檔案或 commit。

---

## 1. 起飛前檢查

| # | 項目 | 結果 |
|---|---|---|
| 1 | git 在 main、HEAD `ecd4019`、工作目錄除 `CLAUDE.md` 與 `.claude/` 外乾淨 | 通過 |
| 2 | port 8010 沒有 server | 通過(無監聽;server log 最後一次寫入是 2026-11-07 17:30,標準 stop 收尾) |
| 3 | Neon:`select version()` 為 17.x | 通過:`PostgreSQL 17.12` |
| 3 | Neon:vector 擴充可建立 | 通過:`pg_available_extensions` 有 0.8.7(與本機同版);在交易內 `CREATE EXTENSION` 成功後 rollback,檢查本身沒留下寫入 |
| 3 | Neon:public 沒有本專案資料表 | 通過:public 為空(0 張表) |
| 4 | 既有測試全數通過 | 通過:**298** 個 |

連線是 direct(主機名不含 `-pooler`),區域 `ap-southeast-1`。

## 2. 最後採用的 asyncpg 連線寫法與依據

一次性探測(asyncpg 0.31.0、SQLAlchemy 2.0.51)對 `AI_TOWN_NEON_URL` 實測的結果:

| 寫法 | 結果 |
|---|---|
| SQLAlchemy,query 原樣保留(`?sslmode=require&channel_binding=require`) | **失敗**:`TypeError: connect() got an unexpected keyword argument 'sslmode'` |
| SQLAlchemy,拿掉兩個參數 + `connect_args={"ssl": "require"}` | 連通 |
| SQLAlchemy / asyncpg,`ssl="verify-full"`(字串) | **失敗**:asyncpg 照 libpq 語意去找 `~/.postgresql/root.crt`,這台機器沒有 |
| asyncpg,`ssl=ssl.create_default_context()` | 連通,TLSv1.3 / `TLS_AES_256_GCM_SHA384`,憑證鏈與主機名都有驗 |

`asyncpg.connect` 的參數裡沒有 channel binding 這一項(只有 `ssl`、`gsslib`),所以 `channel_binding=require` 無法照字面做到。

**落成的規則**(`backend/app/db/url.py` 的 `normalize()`,`Persistence.__init__` 是全專案唯一建 engine 的地方,已改走它):

- scheme:`postgresql://`、`postgres://`、`postgresql+asyncpg://` 都收,一律轉成 `postgresql+asyncpg://`。
- `sslmode`:從 query 拿掉,轉成 asyncpg 的 `ssl` 參數(`disable` → `False`,其餘原名傳入)。
- `channel_binding=require`:從 query 拿掉,改用**驗證過的 TLS 連線**(`ssl.create_default_context()`:系統信任庫 + 主機名檢查)。
  這是我的判斷:channel binding 要的保證是「中間沒有人」,asyncpg 給得出這個保證的方式就是驗憑證;
  這比單純的 `sslmode=require`(加密但不驗對方)嚴格。`channel_binding=require` 配 `sslmode=disable` 直接報錯。
- pooler:主機名含 `pooler.supabase.com` 或 `-pooler` → `statement_cache_size=0`;direct 連線維持開啟。
  判斷改看主機名,不再看整條字串(密碼或庫名裡出現 `-pooler` 不會誤判)。
- 本機 `127.0.0.1:5433`:沒有 query、不是 pooler → 字串原樣、`connect_args={}`,和改之前傳給 `create_async_engine` 的東西完全相同(有測試釘住)。

`scripts/*.py` 沒有任何一支自己建 engine,全部經由 `Persistence(db_url)`,所以不必逐支修改。

附帶觀察:在 Neon 上查 `pg_stat_ssl` 會看到 `ssl = false`,那是 Neon 的 proxy 先把 TLS 終結掉了,後端看不到;用戶端這一側確實是 TLS 1.3。

## 3. 逐表筆數比對

來源 `127.0.0.1:5433/aitown`(Postgres 17.11、vector 0.8.7、67 MB)→ 目標 `ep-****.c-5.ap-southeast-1.aws.neon.tech/neondb`(Postgres 17.12、vector 0.8.7)。
搬完後又用 dry-run 唯讀重比了一次,結果相同。

| 資料表 | 來源 | 目標 | |
|---|---:|---:|---|
| chapters | 79 | 79 | 一致 |
| daily_digests | 114 | 114 | 一致 |
| events | 115,444 | 115,444 | 一致 |
| llm_calls | 37,957 | 37,957 | 一致 |
| memories | 34,385 | 34,385 | 一致 |
| public_objects | 141 | 141 | 一致 |
| relationship_deltas | 2,954 | 2,954 | 一致 |
| simulation_runs | 5 | 5 | 一致 |
| snapshot_archive | 16 | 16 | 一致 |
| translation_cache | 1,428 | 1,428 | 一致 |
| wish_attempts | 395 | 395 | 一致 |
| wishes | 183 | 183 | 一致 |
| world_snapshots | 5 | 5 | 一致 |
| **合計** | **193,106** | **193,106** | 一致 |

其他比對項目:

- **每個 run 的最新快照**(`run_id`、`minute`,另加 `md5(payload::text)`):5 筆,完全相同。
- **`simulation_runs.archived`**:5 筆,完全相同(`f2024443…`、`7b977300…` 為封存;其餘三個未封存)。
- **序列位置**(`pg_sequences.last_value`,6 個):完全相同。這一項是我加的 —— 序列沒跟上的話,搬完第一筆 insert 就會撞主鍵。

各 run 的最新快照(來源與目標相同):

| run | minute | 時間 | 封存 |
|---|---:|---|---|
| `222a9a17…` | 94928 | Day 66 · 週三 22:08 | 否(現役;`created_at` 最新,server 會續跑這一個) |
| `7b977300…` | 70920 | Day 50 · 週一 06:00 | 是 |
| `f2024443…` | 188670 | Day 132 · 週六 00:30 | 是 |
| `e6afdde6…` | 152366 | Day 106 · 週一 19:26 | 否(Beta 紀元,只以 note 標記結束) |
| `a2c194e4…` | 33851 | Day 24 · 週三 12:11 | 否 |

## 4. `--check` 的輸出

```
=== migrate_db --check  AI_TOWN_NEON_URL = ep-****.c-5.ap-southeast-1.aws.neon.tech/neondb (read-only) ===
[live] mock-only (AI_TOWN_LIVE='0') | lang=zh-tw
latest snapshot: run 222a9a1748fe4fa783c8defe9aa62db6, minute 94928, schema v16
snapshot loads: 10 residents restored, clock at Day 66 · 週三 22:08
a server on this database would resume run 222a9a1748fe4fa783c8defe9aa62db6 at Day 66 · 週三 22:08
```

`--check` 走 `Persistence`(不呼叫 `.start()`,所以沒有 DDL、不會開新 run)讀最新快照與封存旗標,
再用 server 開機時同一支 `snapshot.restore` 把快照載進一個 seed 世界。它強制 `AI_TOWN_LIVE=0`,不會碰任何模型。

## 5. dump 檔

- 路徑:`C:\Users\jolen\Documents\AITown-backups\aitown-20261208-0957.dump`
- 大小:**17,937,425 bytes**(約 17.1 MiB;custom format,含壓縮)
- 內容:整個來源資料庫;`pg_restore --list` 確認有 13 張 public 表的 TABLE DATA。
- 取法:`pgvector/pgvector:pg17` 映像的 `pg_dump -Fc`(17.11),session 設 `default_transaction_read_only=on`;
  連線字串經環境變數 `DBURL` 傳入容器,不出現在命令列。還原只取 `public`,帶 `--no-owner --no-acl --exit-on-error`。

## 6. 改了哪些檔

**程式**
- `backend/app/db/url.py`(新):`normalize` / `is_pooler` / `libpq_url` / `describe` / `is_local_container`,只用標準庫。
- `backend/app/db/persistence.py`:建 engine 改走 `normalize()`(3 行)。
- `tests/test_db_url.py`(新,16 個測試):不讀 `.env`、不連網。

**腳本**
- `scripts/server_ctl.py`:`ensure_db()` 依 `AI_TOWN_DB_URL` 分流 —— 遠端只確認連得上,不碰 Docker;本機容器走原本的 Docker 流程。
  stop 的快照驗證從 `docker exec psql` 改成呼叫 `db_check.py`,本機與遠端同一套。關機語意沒變。
- `scripts/db_check.py`(新):`kind` / `ping` / `snapshot` 三個唯讀子命令,走專案連線程式,`server_ctl.py` 以子行程呼叫(它自己維持只用標準庫)。
- `scripts/migrate_db.py`(新):dry-run / `--execute` / `--check`,`--from` / `--to` 指定環境變數名稱。
- `tests/test_server_ctl.py`(新,6 個測試):子行程與 HTTP 全部用假的,不需要 server、DB、Docker。

**文件**
- `docs/deploy.md`:新增 Neon 一節與搬家腳本說明;「Local Postgres」改寫為冷備份;紀元表更正(`7b977300…` 已封存、`222a9a17…` 現役);Supabase 與「Adding Postgres later」兩處關於 scheme 的說法對齊新行為。
- `README.md`:快速開始第 2 節改為 Neon 優先並補「第二台機器怎麼接上」;`start.bat` / `stop.bat` 說明、環境變數表、腳本清單、歷史一節對齊。
- `backend/app/llm/env.py`:docstring 的 key 清單對齊程式實際讀取的變數。
- `CLAUDE.md`:依指示更新並納入版控(`.claude/` 未加)。
- 本報告。

**測試數量:298 → 320**(新增 22 個),全數通過。

## 7. 與預期不符或有疑慮的地方

### 7.1 續跑點是 Day 66 22:08,不是 Day 67

任務背景寫「剛進 Day 67」,但來源 DB 裡 run `222a9a17…` 的快照是 minute 94928 = **Day 66 · 週三 22:08**。
來源本身是完整的:server log 最後一次啟動在 2026-11-07 12:33,同日 17:30 以 `pause → 讀 state → 停` 收尾,
快照的 `created_at`(09:30:30 UTC)與 log 最後寫入時間(17:30:31 本地)吻合,log 最後一筆 pace 是 Day 66 21:53,
整份 log 沒有出現過 Day 67。該 run 最後一筆事件在 minute 94921。
這個落差在 `--execute` 之前就回報了,你裁決照搬並把預期改為 Day 66 22:08;搬完後 `--check` 的結果與此相符。

### 7.2 你問的 3 筆 `llm_calls`(`sim_minute >= 95040`)

唯讀查詢結果(只查不改):

| id | sim_minute | task_type | agent_id | provider / model |
|---:|---:|---|---|---|
| 37879 | 95040(Day 67 00:00) | wish_generation | lengyue | anthropic / claude-sonnet-5-5 |
| 37886 | 95040 | wish_generation | lengyue | anthropic / claude-sonnet-5-5 |
| 37887 | 95040 | wish_generation | lengyue | anthropic / claude-sonnet-5-5 |

**它們不是在快照之後發生的,是戳記多算了一天。** 依據:

- `id` 是寫入順序。這三筆夾在 Day 66 換日時的晨間 `day_plan`(id 37875–37885,`sim_minute` 93600–93604)之間,
  之後才是 Day 66 白天的呼叫(該 run 最後一筆 id 38111 是 minute 94769)。所以它們實際發生在 **Day 66 00:00 的換日結算**,
  是冷月那一次願望生成的三次嘗試(首次 + 閘門退回後的重試)。
- 成因在 `backend/app/agents/decision.py:1551`:`grow_wish` 記帳時傳 `sim_minute=day * 24 * 60`,而這裡的 `day` 是 1-based
  (同函式第 1537 行用 `(day - 1) * 24 * 60` 當「那一天的起點」)。Day 66 × 1440 = 95040,正好是 Day 67 00:00。
- 這是系統性的,不只這三筆:該 run 全部 260 筆 `wish_generation` 的 `sim_minute` 都落在整日邊界、且都比實際晚一天
  (例如標 93600 的那幾筆其實是 Day 65 換日時的)。這三筆之所以顯眼,只因為它們是最後一天的,戳記跑到了快照時間之後。

影響只在 `llm_calls` 這本帳的時間欄:依 `sim_minute` 分日統計時,願望生成的花費會被算到隔天。事件、記憶、快照、願望帳本都不受影響。
我**沒有修**:這不在本次範圍,而且照 CLAUDE.md「修系統的錯,不回填歷史」,要不要修、舊資料動不動都該由你決定。

### 7.3 `.env.example` 沒有更新(未完成項)

讀 `.env.example` 時被權限設定拒絕(讀 `.env` 也是)。這看起來是刻意的保護,所以我沒有改用 `git show` 之類的方式繞過,
也就沒辦法在看不到現有內容的情況下去「對齊」它。這一項**沒做**。要做的話,請放行這個檔的讀取,或由你自己補;該補的內容是:

- `ANTHROPIC_API_KEY=`(假值)與 `AI_TOWN_NEON_URL=postgresql://<user>:<password>@ep-<name>.<region>.aws.neon.tech/<dbname>?sslmode=require&channel_binding=require`。
- 預算:程式的實際行為是 `AI_TOWN_BUDGET_USD` 預設 `10.0`、`<=0` 不設上限、無法解析時回到 10.0;
  累計花費達到上限後,每條鏈只剩最後一個 provider(mock)。經由 `start.bat` 啟動時 `server_ctl.py` 會帶預設 `30`(環境已有值時以環境為準)。
- 移除「全免費層」的敘述(我沒看到原文,無法確認目前怎麼寫)。

### 7.4 CLAUDE.md「LLM 是最後手段」與現行逐輪對話的落差(等你裁決)

這一條原文照指示保留不動:「LLM 是最後手段:新功能不得增加日常路徑的 LLM 呼叫;罕見大事件(收束、願望生成)允許 smart tier」。
它和現況的落差,以現役 run `222a9a17…` 的 `llm_calls`(不含 cache hit)為據:

| task_type | 呼叫數 | 估計花費 (USD) |
|---|---:|---:|
| dialogue_turn | 6,419 | 2.11 |
| dialogue_turn_tense | 3,203 | 20.80 |
| reflection | 2,199 | 11.26 |
| should_talk | 883 | 0.09 |
| day_plan | 650 | 0.28 |
| wish_generation | 260 | 2.30 |
| 其他(distort / chapter_closure / decision / leak) | 34 | 0.03 |
| **合計** | **13,648** | **36.87** |

- **逐輪對話**(一句一次呼叫)佔 9,622 次,是全部呼叫的 70.5%、花費的 62%(22.91 / 36.87)。這是日常路徑,不是罕見事件。
- **晨間 `day_plan`** 650 次 = 10 位居民 × 65 個換日,每人每天固定一次,也是日常路徑。
- 另外,`dialogue_turn_tense` 走 Sonnet(smart tier),3,203 次,超出條文列舉的「收束、願望生成」。

也就是說,活化層上線後,這條鐵律照字面已經不成立。要改寫條文(例如把逐輪對話與晨間決策列為已核准的日常呼叫、
規則只約束「再往上加」),還是要回頭壓對話成本,需要你裁決;我沒有動這一條。

### 7.5 其他要留意的

- **沒有單寫者鎖**(本次明確不做)。桌機和筆電若同時各開一個 server,兩邊會寫同一個 run,後寫快照的那一方蓋掉另一方。
  文件裡已寫明「同一時間只開一台」,但目前只靠人守。
- **切換前不要再用本機 DB 開 server。** `.env` 還指向本機;現在跑 `start.bat` 會讓本機往前走,Neon 那份就舊了,
  要重搬得先把 Neon 清空(`migrate_db.py` 不會覆蓋非空的目標)。
- **start / stop 對 Neon 的整段流程我沒有實跑**,因為 server 不由我開關。已實測的部分:`db_check.py` 的 `kind` / `ping` / `snapshot`
  對 Neon 都正確(`snapshot` 回 94928),對本機也正確;`server_ctl.py` 的分流與「沒過就保持 pause」由測試覆蓋(假的子行程)。
  第一次用 Neon 開關時請留意輸出。
- **`AI_TOWN_DB_URL` 未設時**,`start.bat` 仍走原本的 Docker 流程(我沒有改這個行為)。筆電上如果忘了放 `.env`,
  看到的會是「Docker is not running」,而不是「沒設資料庫」,訊息有點誤導。要不要改成直接報錯,你決定。
- **Neon 免費層的數字**(閒置 5 分鐘縮到零、每月 100 CU-hours)是照任務說明寫進文件的,我沒有另外查證。
  server 開著時會一直握著連線,資料庫不會縮到零,額度是照 server 開著的時數在算。
- **`sslmode=verify-full` / `verify-ca`** 若日後寫在字串裡,會原名傳給 asyncpg,而它會去找 `~/.postgresql/root.crt`。
  Neon 給的字串(`require` + `channel_binding=require`)不會走到這條路。
- `migrate_db.py` 的 dump / restore 需要 Docker(用 pg17 映像的 client 工具);dry-run 與 `--check` 不需要。筆電沒有 Docker 就不能在筆電上搬家,但可以開關 server。

## 8. 開發者接下來的切換步驟

1. 確認 8010 沒有 server(現在沒有)。
2. 編輯 `.env`:把 `AI_TOWN_DB_URL` 改成 Neon 的字串 —— 和 `AI_TOWN_NEON_URL` 同一個值,原樣貼上即可,不必改 scheme、不必刪參數。
   原本的本機那一行建議註解留著,方便日後回頭。`AI_TOWN_NEON_URL` 可以留著(只有 `migrate_db.py` 會讀)。
3. (建議)切換後先確認一次:

   ```
   python scripts\db_check.py kind        →  remote ep-….neon.tech/neondb
   python scripts\db_check.py snapshot    →  94928
   python scripts\migrate_db.py --check   →  … would resume run 222a9a17… at Day 66 · 週三 22:08
   ```

4. `scripts\start.bat`。預期先印 `database: <host>/neondb`,接著 `resumed at Day 66 · 週三 22:08`。
   不是這個時間就先 `scripts\stop.bat`,不要讓它跑下去。
5. 跑一小段後 `scripts\stop.bat`,確認印出 `snapshot confirmed at …` 與 `server stopped.` —— 這是 stop 第一次對遠端 DB 驗證快照。
6. 筆電:clone、`pip install -r requirements.txt`、把同一份 `.env` 放到 repo 根目錄、`scripts\start.bat`。不需要 Docker。
   開筆電之前,桌機那邊先 `stop.bat`。
7. 本機 `aitown-pg` 容器與 `aitown-20261208-0957.dump` 留著當冷備份,不要刪。之後要備份現役資料,是對 Neon 做 dump。
