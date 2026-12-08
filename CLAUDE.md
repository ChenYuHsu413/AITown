# AI Town — Agent 工作準則

## 語言
- 回報與對話一律使用繁體中文
- 程式碼、commit message 維持英文
- 自由文本繁中原生,結構層(id、kind、verb)英文;翻譯管線已退役

## 鐵律
- 寧慢勿假:不編造事實、不罐頭回應;數字必須有依據
- 破壞性資料操作預設 dry-run,`--execute` 才真跑,執行前備份 snapshot_archive
- 居民的主觀設定(性別、性向、感情傾向)需開發者確認;例外:系統自長的願望/章節完全放生,不審核
- 舊 snapshot 缺新欄位必須容錯載入
- LLM 是最後手段:新功能不得增加日常路徑的 LLM 呼叫;罕見大事件(收束、願望生成)允許 smart tier
- 放生:自長內容不審核、不否決、不催生
- 接地:行動與物件必須落成真實狀態
- 止於他人的自由
- 修系統的錯,不回填歷史
- 無導演:不做事件引擎
- commit 到 main 後直接 push(不攢本地)
- 不碰 `.claude/`;git 歷史中 tag `phase2-reverted-do-not-restore` 指向的四個 commit 勿 un-revert

## 慣例
- 新的自由文本 prompt 落地前,先印全文人眼過一遍
- 修自我矛盾,不修他者誤記(居民記錯別人的事是合法歷史)
- 關機前先 pause 凍時鐘、確認快照落盤再停 server
- 新的自由文本路徑上線前逐項打勾:性別 roster / 代名詞提示、閘門、fail-loud、繁中原生(清單見 `docs/free-text-checklist.md`)
- server 由開發者開關,Agent 不代管(不啟動、不停止)
- 正式交付一律寫檔(`docs/watch-reports/<date>-*.md`),對話只回路徑與摘要