# ADR-0009：額度歷史與 Token 統計的存放、保留與隱私（Mac）

- 狀態：**已採用**（2026-10-23）
- 日期：2026-10-23
- 相關需求：FR-18、FR-19、FR-37、FR-40～FR-44、FR-46、NFR-1、NFR-6、NFR-8、NFR-9、NFR-10
- 回答 [ADR-0004](0004-usage-history.md) 中屬於 Mac 的部分（Q1、Q2、Q4、Q6）；iPhone 端的預測（Q3）不在本 ADR 決定
- 相關：[ADR-0006](0006-claude-usage-via-cli.md)、[ADR-0007](0007-codex-usage-via-app-server.md)（收集器不讀憑證）、[ADR-0011](0011-multi-device-usage.md)（多裝置）

## 背景

新的 Mac 面板（[ADR-0008](0008-mac-panel-layout.md)）需要兩種過去的資料：

| 資料 | 用途 | 來源 | 範圍 |
|---|---|---|---|
| 額度歷史 | 本週走勢、額度消耗熱力圖、每週預測、近期速度、重置時間軸 | 收集器每 5 分鐘取得的快照（`usage.json` 的內容） | **整個帳號**（含手機、網頁、其他電腦的使用） |
| Token 統計 | 本週 Token、單日最高、最長任務、連續天數、Token 活動、活動熱力圖、完整統計視窗 | 本機 Claude Code 與 Codex CLI 的對話紀錄 | **只有這台 Mac**（ADR-0011 第 4 節） |

Claude Code 預設清除 30 天前的對話紀錄（`cleanupPeriodDays`，可調整；桌面 App 的紀錄另有規則），所以 Token 統計不能每次都從紀錄重算，要累加存在本機。

## 決定

### 1. 誰寫、誰讀

- **收集器寫入**（launchd 每 5 分鐘）：額度歷史與 Token 統計都由收集器產生。理由：收集器已經在背景定時執行；選單列 App 關閉時也要繼續累積；之後的 Windows 收集器（ADR-0011）可以共用同一份 Python 程式。
- **選單列 App 只讀**，例外是使用者在設定中「清除歷史」或「縮短保留期間」時，由 App 立即刪除（第 5 節）。
- 存放位置：`~/Library/Application Support/AIUsageMonitor/history.sqlite3`（與 `usage.json` 同資料夾，同樣受 `AI_USAGE_MONITOR_HOME` 控制，設計 skill 第 5 節的共用路徑一併列入）。SQLite（WAL 模式、`busy_timeout` 5 秒）：Python 標準函式庫與 macOS 的 `libsqlite3` 都有，支援以鍵覆蓋寫入（upsert）與兩個程序同時存取。資料庫與 `-wal`／`-shm` 檔的權限 `0600`。
- **不上傳**：歷史與統計都只在本機，不送到中繼，不在 iPhone 與手錶顯示（回答 ADR-0004 Q4）。第二層多裝置（ADR-0011）只上傳每日 Token 加總，那時另行說明。
- **schema 版本**存在 `meta`；**只有收集器執行 migration**。App 宣告支援的版本範圍：檔案版本較新時唯讀並提示更新 App；較舊時（收集器尚未更新）顯示「請重新執行安裝腳本」，不自行改寫。

### 2. 資料表

```sql
-- 額度歷史：每次收集一列 × 每個額度（不含錯誤的服務）
CREATE TABLE quota_samples (
  ts          INTEGER NOT NULL,   -- 快照的 updated_at（Unix 秒，UTC）
  provider    TEXT    NOT NULL,   -- claude / codex
  window_id   TEXT    NOT NULL,   -- five_hour / weekly / weekly_fable …
  used_pct    REAL    NOT NULL,
  resets_at   INTEGER,            -- 可為 NULL
  PRIMARY KEY (provider, window_id, ts)
);

-- 收集器每次執行一列：分辨「沒有紀錄」（Mac 睡眠、收集器停止）與「沒有使用」的唯一依據
-- runs：這一列代表幾次執行（降採樣後為該小時的次數）；ok：其中成功的次數（v1.6 實作時加入 runs）
CREATE TABLE collector_runs (ts INTEGER PRIMARY KEY, ok INTEGER NOT NULL, runs INTEGER NOT NULL DEFAULT 1);

-- 每日 Token 加總：一列 = 某裝置、某天、某服務、某模型（欄位語意見第 4 節的正規化）
CREATE TABLE daily_tokens (
  device_id      TEXT    NOT NULL,  -- 第一階段固定為本機的 device_id（第 6 節）；預留給 ADR-0011
  day            TEXT    NOT NULL,  -- 紀錄當下本機時區的日期 YYYY-MM-DD
  provider       TEXT    NOT NULL,  -- 只允許 claude / codex
  model          TEXT    NOT NULL,  -- 正規化後的模型名稱（第 4 節）
  input_tokens          INTEGER NOT NULL DEFAULT 0,  -- 不含快取的輸入
  cache_write_tokens    INTEGER NOT NULL DEFAULT 0,
  cache_read_tokens     INTEGER NOT NULL DEFAULT 0,
  output_tokens         INTEGER NOT NULL DEFAULT 0,  -- 含推理
  reasoning_tokens      INTEGER NOT NULL DEFAULT 0,  -- 明細，已包含在 output_tokens 內，不另外加總
  task_count            INTEGER NOT NULL DEFAULT 0,
  task_seconds          INTEGER NOT NULL DEFAULT 0,  -- 當天開始的任務時間合計
  longest_task_seconds  INTEGER NOT NULL DEFAULT 0,
  updated_at     INTEGER NOT NULL,
  PRIMARY KEY (device_id, day, provider, model)
);

-- 每小時加總（給「一天中各時段」與熱力圖）：欄位同上，多 hour INTEGER（本機時間 0～23），PRIMARY KEY 加 hour
CREATE TABLE hourly_tokens (...);

-- 個人紀錄：不隨保留期間刪除（第 5 節）
CREATE TABLE records (key TEXT PRIMARY KEY, value INTEGER NOT NULL, day TEXT);
-- key：total_tokens（累計）、best_day_tokens、longest_task_seconds、longest_streak_days，
--      total_tokens_cached、best_day_tokens_cached（含 cache_read，FR-60），
-- 另有各服務的版本（鍵加上 :claude／:codex，給面板的「全部／Claude／Codex」切換）。同樣大時記最早的那天

-- 每天每個服務的主數字（第 4 節）：**不套用保留期間**（一年約 730 列）。單日最高與最長連續天數以它計算，
-- 保留期間較短、或首次掃描讀到超過保留期間的舊紀錄時，個人紀錄仍然正確；App 的目前連續天數也讀它
CREATE TABLE record_days (day TEXT NOT NULL, provider TEXT NOT NULL, tokens INTEGER NOT NULL, PRIMARY KEY (day, provider));
-- 同上，tokens 含 cache_read（FR-60；單日最高（含快取）以它計算）
CREATE TABLE record_days_cached (day TEXT NOT NULL, provider TEXT NOT NULL, tokens INTEGER NOT NULL, PRIMARY KEY (day, provider));
CREATE TABLE level_days (day TEXT PRIMARY KEY, tokens INTEGER NOT NULL);  -- ADR-0020：開檔時補建，不升版本

-- 掃描進度：每個紀錄檔讀到哪裡
CREATE TABLE scan_state (
  file_key   TEXT PRIMARY KEY,  -- 服務＋檔名中的 session／rollout UUID（不含任何資料夾名稱）
  inode      INTEGER NOT NULL,  -- (st_dev, st_ino)：檔案被搬移、改名時仍能對上
  device     INTEGER NOT NULL,
  size       INTEGER NOT NULL,
  mtime      INTEGER NOT NULL,
  offset     INTEGER NOT NULL,  -- 已處理到的位元組（只處理到最後一個完整的換行）
  source     TEXT,              -- Codex：record / token_count（第 4 節）
  last_total TEXT,              -- Codex 用 token_count 時，上一筆累計值（JSON 數字陣列）
  state      TEXT,              -- 跨次掃描要接著用的狀態（JSON）：Claude 進行中任務的開始時間、第一則回覆的 ID、模型、最後一筆回覆的時間與已扣掉的空檔；
                                -- Codex 目前的模型（turn_context）
  last_seen  INTEGER NOT NULL   -- 超過 90 天沒看到這個檔案就刪除該列
);

-- 去重：已計入的訊息或回應 ID 與當時計入的數值（只存 ID 與數字，不存內容）。只保留去重時間窗內的列（第 4 節「去重時間窗」，[ADR-0014](0014-long-term-operation.md)；2026-10-26 前為永久保留）
CREATE TABLE seen_ids (
  provider TEXT, id TEXT,
  day TEXT, hour INTEGER, model TEXT,   -- 第一次計入時的歸屬，之後的差額也記在這裡
  input_tokens INTEGER, cache_write_tokens INTEGER, cache_read_tokens INTEGER, output_tokens INTEGER, reasoning_tokens INTEGER,
  file_key TEXT,                        -- Codex：由哪個檔案計入；該檔重算（第 4 節）時一併移除，才能重新計入
  PRIMARY KEY (provider, id)
);

-- 已計入的任務與當時的秒數（Claude 以任務第一則回覆的 ID、Codex 以 turn_id）。任務跨兩次掃描時補差額；
-- 重掃、--resume 副本與 Codex 重算時任務不重複計算。與 seen_ids 一樣只保留時間窗內的列
CREATE TABLE seen_tasks (provider TEXT, id TEXT, day TEXT, hour INTEGER, model TEXT, seconds INTEGER, PRIMARY KEY (provider, id));

-- 每個 Codex 紀錄檔對加總的貢獻（只有數字），從頭重掃或換來源時先扣掉再重算（第 4、7 節）
CREATE TABLE file_tokens (
  file_key TEXT, day TEXT, hour INTEGER, model TEXT,
  input_tokens INTEGER, cache_write_tokens INTEGER, cache_read_tokens INTEGER, output_tokens INTEGER, reasoning_tokens INTEGER,
  PRIMARY KEY (file_key, day, hour, model)
);

CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
-- schema_version、device_id、device_name、retention_days、first_scan_progress、first_scan_done、
-- last_cleanup_day（每天第一次執行的判斷）、downsampled_before（降採樣做到哪裡）、
-- token_bad_lines／token_long_lines（無法解析、過長而略過的行數，第 9 節）、
-- token_days_from（App 寫入，第 5 節；收集器不讀寫）、upload_*（ADR-0011 第二層）
```

- 額度歷史只存 `quota_samples` 列出的欄位：不存方案名稱、錯誤訊息、額度顯示名稱。
- 只存數字、時間、服務與模型名稱。**沒有任何欄位存對話內容、提示詞、檔案或資料夾路徑、專案名稱、工作目錄、git 分支、session 標題或帳號資訊。** `file_key` 只用檔名中的 UUID（Claude 為 `<session>.jsonl`、Codex 為 `rollout-…-<uuid>.jsonl`），不含專案資料夾名稱，也不雜湊路徑（同一檔案中的鹽擋不了字典攻擊，沒有意義）。

### 3. 讀取對話紀錄的範圍與規則（NFR-9）

**紀錄資料夾**：以 `config.json` 的 `claude_config_dir`／`codex_home` 為準（安裝腳本在使用者的 shell 中讀 `CLAUDE_CONFIG_DIR`／`CODEX_HOME` 後寫入；launchd 不會傳入 shell 的環境變數，與 `claude_path`／`codex_path` 同理），其次是環境變數，最後是預設的 `~/.claude`、`~/.codex`。

**只讀這些檔案**（一般檔案，不跟隨符號連結）：

| 服務 | 路徑 |
|---|---|
| Claude Code | `<claude>/projects/*/<uuid>.jsonl` 與 `<claude>/projects/*/<uuid>/subagents/*.jsonl` |
| Codex CLI | `<codex>/sessions/YYYY/MM/DD/rollout-*.jsonl` 與 `<codex>/archived_sessions/rollout-*.jsonl`，以及兩處壓縮過的 `rollout-*.jsonl.zst`（見下方「壓縮過的 Codex 紀錄」） |

- `*.orphaned-*.jsonl`、`*.superseded-*.jsonl` 等同一 session 的舊副本也會讀，靠 `seen_ids` 去重（不另外判斷是否為副本）。
- 同一個 Codex rollout 同時出現在 `sessions/` 與 `archived_sessions/`（被複製而不是搬移）時只讀先列到的那份（`sessions/` 優先）：`token_count` 來源沒有跨檔的 ID，兩份都讀會重複計入。原檔不見後改讀複本，等同該檔被替換（第 7 節），先扣再重算。Claude 的複本仍兩份都讀（以訊息 ID 去重）。
- **壓縮過的 Codex 紀錄**（2026-11-26 補充）：Codex 會把舊的 rollout 壓縮成同一資料夾、同名的 `rollout-*.jsonl.zst`，再刪掉原檔（`~/.codex/state_5.sqlite` 的 `rollout_migration_state` 有 `legacy_to_paginated_v1`）。之前只列 `.jsonl`，在收集器讀到之前就被壓縮的檔案整個漏掉（本機 2026-11-26：451 個壓縮檔中有 18 個，9 月中到 10 月中的 74 個 Codex 任務與它們的 Token）。改為也讀 `.jsonl.zst`，`file_key` 一樣只用檔名中的 UUID。
  - **解壓方式**，依序：(1) Python 3.14 以上標準函式庫的 `compression.zstd`；(2) `zstd` 指令：`config.json` 的 `zstd_path`、PATH，再試 `/opt/homebrew/bin`、`/usr/local/bin`、`/opt/local/bin`（launchd 的 PATH 只有系統目錄）；Windows 只找 PATH；(3) 都沒有時**不列舉**壓縮檔：已讀過的原檔被壓縮後帳本與數字都留著，之後有了解壓方式再先扣再重算；日誌只在沒讀的個數改變時提示一次（個數記在 `meta.codex_zst_unread`）。
  - 不採用第三方套件 `zstandard`：收集器只用標準函式庫；Homebrew 的 Python 不允許直接 `pip install`（PEP 668），App 內嵌的 Python 也不帶 pip。也不自己寫 zstd 解碼器：程式碼多、純 Python 解 1 GB 太慢。內嵌的 Python 升到 3.14 後，App 版本不需要 `zstd` 指令。
  - **隱私**：檔案仍由收集器以不跟隨連結的方式開啟、確認是列舉到的那一個（`(device, inode)`）後，標準函式庫直接讀這個檔案物件，或把同一個 fd 當成 `zstd -d -c -q` 的標準輸入——`zstd` 拿不到路徑、不寫任何檔案、輸出只經過管線。解壓後的內容與 `.jsonl` 一樣在記憶體中逐行處理（同樣的位元組篩選、白名單、4 MB 上限）；日誌只記 `ZstdError` 等類別名稱。
  - **讀法**：壓縮檔不會附加，也不能從某個位置接著解壓，每次都從頭串流解壓。`scan_state.offset` 只記是否讀完（讀完時等於壓縮檔大小，否則 0）；超過第 7 節的預算、讀到一半時，解壓後的位置記在 `state.zpos`，下一輪從頭解壓並丟掉這一段（丟掉的部分不扣位元組預算，但遵守時間上限：時間用完時位置不變、這一輪不讀。本機最大的檔解壓後 30 MB，丟掉只要 0.03 秒）。大小改變、`(device, inode)` 不同或 `mtime` 倒退時視為改寫。最後一行沒有換行也照常處理。解壓失敗（損毀、被截斷、`zstd` 以非 0 結束）丟出例外：這個檔案的交易整個回復，其他檔案照常，下一輪再試。
  - **不重複計入**：原檔換成壓縮檔是不同的 inode，走第 7 節的「改寫」：先扣掉該檔在 `file_tokens` 中 D 以後的貢獻、清掉它計入的回應 ID，再從頭重算；D 以前的日子扣與補都略過（數字維持原樣），任務以 `seen_tasks` 的 `turn_id` 去重。所以已讀過的檔案重算後數字不變，只補上讀之前就被壓縮、或讀過之後才寫入的部分。壓縮到一半、兩份並存時只讀原檔（同一資料夾中 `.jsonl` 排在 `.jsonl.zst` 前面）。
  - 量：本機的 451 個壓縮檔約 190 MB，解壓後約 1 GB；升級後會全部重算一次，依第 7 節的預算分成多輪完成。重算的檔案在讀完之前，該檔的數字暫時只有已重讀的部分。以本機資料庫的副本實測（2026-11-26，`zstd` 指令）：9 輪讀完（每輪 2～8 秒），Codex 只在 9 月 12 日到 10 月 12 日之間的 9 天多出數字、任務 +74（727 → 801），Codex 其他日子的每日資料完全相同。
- **不讀**：`<session>/tool-results/` 與其他子資料夾、`~/.codex/auth.json`、`~/.claude/.credentials.json`、Keychain、`~/.codex/*.sqlite`、`config.toml`、`settings.json`、`history.jsonl`、`~/.claude.json`、`stats-cache.json` 與上表以外的任何檔案。收集器已有測試掃描原始碼確認不讀憑證，新模組要加入；另加測試確認檔案列舉只回傳上表的檔案。

**逐行處理，只取白名單欄位**：

1. 先以位元組比對篩選，其他行不解析：Claude 只處理同時含 `"assistant"` 與 `"usage"`，或含 `"user"` 的行（後者只用於任務時間）；這只是保守的候選篩選，是否真的是 assistant／user 行以解析後的 `type` 欄位判斷，不依空白或欄位順序（以 `"type": "assistant"` 等不同的合法 JSON 格式測試結果相同）；Codex 只處理含 `"token_usage_record"`、`"token_count"`、`"task_started"`、`"task_complete"`、`"turn_context"` 的行。
2. 解析成 JSON 後**立刻**只取下表的欄位，其餘丟棄；不保留原始行、不保留整個物件。
3. 單行超過 4 MB 直接跳過（只記錄「略過一行過長的紀錄」的次數）。

| 服務 | 取用的欄位 | 不取用（舉例，會在同一行出現） |
|---|---|---|
| Claude | assistant 行：`timestamp`、`message.id`、`requestId`、`message.model`、`message.usage` 的 `input_tokens`／`cache_creation_input_tokens`／`cache_read_input_tokens`／`output_tokens`、`isSidechain`；user 行：`timestamp`、`isMeta`、`isSidechain`，以及 `message.content` **是否為 `tool_result`**（只判斷型別，不讀文字） | `message.content` 的文字、`cwd`、`gitBranch`、附件（含 `userEmail`、`gitStatus`）、檔案快照、`lastPrompt`、`customTitle` |
| Codex | `token_usage_record` 的 `response_id`、`usage`、`timestamp`；`token_count` 的 `info.total_token_usage`、`timestamp`（`info` 為 null 時略過）；`turn_context` 的 `model`；`task_complete` 的 `turn_id`、`started_at`、`completed_at`、`duration_ms`（`task_started` 只在第 1 步的位元組篩選中，解析後不取任何欄位） | `task_complete.last_agent_message`、`turn_context.cwd`、`workspace_roots`、`response_item` 的一切、`rate_limits` |

> 限制：JSON 無法只解析部分欄位，篩選過的行仍會整行載入記憶體再丟棄（例如 user 行的提示文字）。規則是「載入後只取白名單、不保留、不輸出」，不是「完全不讀到」。測試在假紀錄的每一種行放入假的內容、路徑與 email，確認資料庫、CSV、日誌、stdout 都沒有出現。

**錯誤與日誌**：例外只記錄類別名稱與檔案序號（第幾個檔案），不記錄檔名、路徑、行內容或例外訊息（`json.JSONDecodeError` 的訊息會帶出原文片段）。日誌與 `usage.json` 不出現任何對話紀錄的內容。

### 4. 計算規則

**Token 的正規化**（兩家語意不同，各自換算成第 2 節的欄位）：

| 欄位 | Claude（Anthropic：`input_tokens` 不含快取） | Codex（OpenAI：快取是輸入的子集、推理是輸出的子集） |
|---|---|---|
| `input_tokens` | `input_tokens` | `input_tokens − cached_input_tokens − cache_write_input_tokens`（不小於 0） |
| `cache_write_tokens` | `cache_creation_input_tokens` | `cache_write_input_tokens` |
| `cache_read_tokens` | `cache_read_input_tokens` | `cached_input_tokens` |
| `output_tokens` | `output_tokens`（已含 thinking） | `output_tokens`（已含推理） |
| `reasoning_tokens` | 不填（thinking 明細不另存） | `reasoning_output_tokens`（明細） |

- **四個欄位分開存**：資料庫（`daily_tokens`、`hourly_tokens`、`seen_ids`、`file_tokens`、`records`）與第二層的上傳格式都分別保存 `input`、`cache_write`、`cache_read`、`output`（另有 `reasoning` 明細），不預先加總，之後改顯示方式不必重算。
- **顯示的「Token」主數字 = `input + cache_write + output`**（不含 `cache_read`、不加 `reasoning`）。快取讀取是重複送出的上下文，數量常是其他三項的數十倍，算進主數字會蓋過實際的用量變化。滑鼠移上去的說明顯示四項明細，其中 `cache_read` 單獨一行（「快取讀取 N（不計入上方數字）」）。單日最高、Token 活動、熱力圖與個人紀錄的「累計 Token」都用同一個主數字定義。
  - 補充（FR-60）：統計卡片與完整統計視窗可切換「含快取讀取」（預設關閉），打開時以上全部改用 `input + cache_write + cache_read + output`。收集器另外記含快取的 `record_days_cached` 與 `records` 的 `best_day_tokens_cached`、`total_tokens_cached`（各加 `:claude`／`:codex`），累加、取最大、改寫時先扣再加的方式與主數字相同，也不套用保留期間；schema 版本不變（舊版 App 不讀）。既有檔案在收集器第一次連線時算出初始值（只做一次）：`record_days` 加上已計入的 `cache_read`——Claude 取 `seen_ids`（只算 `record_days` 有的日子，排除「清除歷史」後留下的）、Codex 取 `file_tokens`（與改寫時扣除的帳本一致），不用會過期的每日資料。連續天數仍只看主數字。App 找不到含快取的紀錄（舊版收集器）時，單日最高與累計改由面板讀取的每日資料（最近一年）計算。
- 以測試驗證 Codex 的 `input + cache_write + cache_read + output == total_tokens`（確認正規化正確）；`cache_write_input_tokens` 是否包含在 `input_tokens` 內要在實作時以實際紀錄再確認（本機 363 筆中 362 筆 `total == input + output`）。
- **Claude 去重**：串流時同一則回應會寫成多行（每個內容區塊一行），以 `message.id`（沒有時用 `requestId`）去重，取同一 ID 最後一行的 `usage`；`--resume`、分支與舊副本會在別的檔案出現相同的 ID，以 `seen_ids` 跨檔去重（只保留時間窗內的列；比時間窗舊的訊息不計算，所以去重列刪掉之後舊副本再出現也不會重算，見下方「去重時間窗」）。收集器每 5 分鐘執行，串流中的回應可能被切在兩次掃描之間，所以 `seen_ids` 保存**已計入的數值**：之後（同一次或之後的掃描、其他檔案）再看到同一 ID 時，若每個欄位都不小於已計入值，就把差額加到第一次計入的日期、小時與模型，並更新 `seen_ids`；任一欄位較小的（舊副本或較早的串流行）忽略。以測試驗證：同一 ID 的多行分散在不同掃描批次與不同檔案時，最終加總與一次讀完相同，重掃不增加。
- **去重時間窗**（2026-10-26 修訂，[ADR-0014](0014-long-term-operation.md) LT-01）：去重表原本永久保留，10 年約 0.3～0.7 GB。改為略過界 D（`meta.seen_cutoff_day`，本機日期）：
  - 本機日期早於 D 的訊息、回應、任務（以開始時間）與 Codex 累計差額**不計算也不記錄**（不查、不寫去重表；Codex `token_count` 只接上累計值）。
  - D 在每次掃描的最後一個交易前進到「今天往前 90 天」（`SEEN_DAYS`），**每個本機日期最多前進兩天、只進不退**（`meta.seen_cutoff_stepped` 記上次前進的日期）：時鐘被設到未來時，不論那段時間跑了幾輪，每個錯的日期只多縮兩天、改回後就停；收集器停擺後的落差每天縮小一天。首次設定（一次到位）不超過去重表裡最新的日期：訊息的時間來自寫紀錄時的時鐘，那一輪時鐘錯了 D 也不會跑過真實的今天（ADR-0014 總檢查 F-01）。不往回退：退回會讓去重列已刪掉的舊訊息副本再計入一次（審查 C-01）；D 仍跑到今天之後（時鐘錯了一個半月以上，或首次設定時紀錄的時間也是錯的）時每天記一行日誌，「清除並重新掃描」可以恢復；時鐘倒退或往西改時區時不動；收集器停擺後恢復，停擺期間的訊息都在 D 之後，全部計入。
  - 首次掃描完成前不設 D（首次掃描與「清除並重新掃描」照舊讀完整歷史，個人紀錄的累計不變）；完成那一輪一次設到 90 天前。「清除並重新掃描」也刪 D（舊版 App 沒刪時，收集器看到首次掃描未完成且去重表、掃描進度都是空的就刪）。
  - 去重表（`seen_ids`、`seen_tasks`、`file_tokens`，以及組合 Claude 任務的 `claude_spans`、`claude_segments`、`claude_merged`）刪 `day < D − 1` 的列：多留一天，吸收改時區後同一時間戳算出不同日期。每次最多刪 2 萬列，刪不完下次接著刪（升級時的一次大量刪除不會讓單次執行超過 1 秒）。Codex 重算只扣 `day ≥ D` 的帳本：更早的事件重讀時會被略過、不會加回來。重算開始時的 D 凍結在該檔的 `scan_state.state.cutoff`，直到讀到檔尾：扣帳本與重讀用同一個值，所以重讀分成幾輪、期間 D 前進（含升級那一輪 D 從無到有）都與一次讀完相同（審查 C-01）。
  - D 在每個檔案的交易內重讀、在最後一個交易內以資料庫目前的值前進：兩個收集器同時執行時，用的都是拿到寫入鎖當下的 D，也不會把 D 寫回較早的日期（審查 C-02）。
  - **不重複計算**：D 單調不減；一筆只在 `day ≥ D` 且不在表中時計入；只有 `day < D − 1` 的列會被刪。被刪的訊息再出現（`--resume` 副本保留原始時間戳，本機紀錄實測 311 個跨檔重複 ID 的時間差只有串流的秒差）時 `day < D − 1 < D`，必定略過。這與時鐘、分批讀、重掃無關。
  - **N 與 `cleanupPeriodDays` 無關**：被 Claude Code 清掉的檔案沒有東西可讀；舊訊息只會以副本重現，副本不是略過就是去重。90 天與每小時資料、掃描進度的期限相同。會漏算的只有「超過 90 天、以前從未掃到」的紀錄（還原備份、搬回舊的歸檔）。
  - D 以前的每日資料不再被加或扣，第二層的雜湊不變，不會重傳（ADR-0011 不變）。
  - 限制：Codex 帳本只記當時時區的日期，改時區後重算一個含 D 前後幾小時事件的 Codex 檔，那幾小時可能多算或少算（扣與補用的日期換算不同）。需要「改時區＋Codex 改寫 90 天前的紀錄」同時發生，Codex 只附加、不改寫 rollout，實際極少（`test_timezone_change_then_codex_rewrite` 以 expectedFailure 記錄）。
  - 限制：升級到有時間窗的收集器時，舊收集器正在分輪重算的 Codex 檔沒有凍結的 D（舊版不記）；升級後下一輪起 D 已設定，該檔剩下、早於 D 的事件不會加回來。需要「Codex 改寫一個檔、重算跨兩輪以上（> 64 MB 或超過 15 秒）、剛好卡在升級時」同時發生，實際幾乎不會（ADR-0014 總檢查 F-07）。
- **Codex 來源**：每個檔案只採用一種來源，記在 `scan_state.source`。檔案中出現過 `token_usage_record` 就只用它（以 `response_id` 去重，忽略同檔的 `token_count`）；否則用 `token_count`，以**同檔相鄰兩筆 `total_token_usage` 的正差值**計算（自動吸收重送的相同事件；差值為負時視為 compaction，以新值重新起算、不計入）。第一次看到某檔時若還沒有任何 token 事件，延到下次執行再決定。
- **Codex 的重算**：每個檔案計入的數字同時記在 `file_tokens`。累計差值只在「從上次的位置接著讀」時正確，所以以下兩種情況都**先從 `daily_tokens`／`hourly_tokens` 扣掉該檔在 `file_tokens` 的貢獻、清空該檔的 `file_tokens` 與 `last_total`，再從頭重掃該檔**（同一個交易內完成）：(1) 檔案被改寫（第 7 節）；(2) 已用 `token_count` 的檔案之後出現 `token_usage_record`（來源改為 record）。來源一旦是 record 就不再改回。以測試驗證：截斷、改寫、compaction 後重掃、先只有 `token_count` 再追加重疊或不重疊的 record，結果都與一次讀完整個檔案相同，重複執行不改變統計。
- **日期與時區**：以紀錄的 `timestamp` 換算成**掃描當下**的本機時區取日期與小時；之後改時區不回頭重算。限制：旅行或另一台電腦在不同時區時，第二層合併的「同一天」不是同一個 24 小時（ADR-0011 第 1 節）。
- **模型名稱**：前綴白名單 `claude-`、`gpt-`、`codex-`、`o` 加數字（例如 `o4-mini`），且只含 `[a-z0-9._-]`、最長 64 字；其他（自訂別名、proxy、`<synthetic>`）一律記為 `other`。第二層會上傳模型名稱，所以用白名單而不是字元集。
- **任務時間**：Codex 用 `task_complete.duration_ms`（沒有時用 `completed_at − started_at`）。Claude：同一檔、非 sidechain，從一個「真人提示」（`type == "user"`、不是 `tool_result`、不是 `isMeta`、不是對話壓縮的摘要 `isCompactSummary`，而且來源 `origin.kind`（沒有時用 `turnOrigin`）沒有或是 `human`：背景工作完成通知、其他工作階段的事件等自動送出的訊息不算；2026-11-26 修正，之前一個長任務會在每次壓縮與通知時被切開，壓縮摘要的時間戳還可能是好幾小時前的）到下一個真人提示之前最後一筆 assistant 行的時間差，扣掉其間任何超過 1 小時沒有動靜的空檔（提示到第一筆回覆、兩筆回覆之間都算；等你核准、等背景工作、離開電腦；整段不算，剛好 1 小時的照算）；不設上限（使用者 2026-11-26 決定，取代原本「超過 6 小時以 6 小時計」）。**子代理**（使用者 2026-12-20 決定）：同一個工作階段的子代理（`<工作階段>/subagents/agent-*.jsonl` 與主檔裡的 sidechain 行）有回覆的時間也算動靜，不算空檔；一則真人訊息送出時，有子代理在它之前就在跑、之後還在跑（子代理相鄰兩筆回覆不超過 1 小時算同一段，這一段的開始早於訊息、結束晚於訊息），這則訊息是在背景工作進行中「插話」，不開始新任務，它之後的回覆併進前一個任務（之前一個 25 小時的工作會因為中途問一句話被切成兩半，子代理在跑的那一個多小時還被當成空檔扣掉）；訊息之後才開始的子代理（它開的）不算。做法：每個紀錄檔讀完時把有回覆的時段寫進 `claude_spans`、每則真人訊息開始的一段（訊息時間、第一則回覆 ID、模型、最後一筆回覆）寫進 `claude_segments`，並把工作階段記在 `claude_dirty`；每輪掃描最後，每個有變動的工作階段在一個交易內由這些材料重新組合任務，段落以第一則回覆 ID 識別（時間只到秒，同一秒的兩則訊息也是兩段），併掉的段落與它併進的任務記在 `claude_merged`（副本從併掉的段落開始時不另算任務，比原檔多出來的回覆延長併進的那個任務；已算成獨立任務的那筆從 `seen_tasks` 與每日／每小時扣掉，那裡的最長任務以 `seen_tasks` 重算）。子代理的活動只會增加，所以任務只會合併、變長，主檔與子代理檔誰先讀到、子代理檔晚一輪才寫出來，結果都和一次讀完相同；這幾張表只有時間與 ID，和去重表一樣只留時間窗內的列，App 的「清除並重新掃描」後由收集器一起清掉重建。規則改變時以 `meta.task_rules` 記版本，收集器以新規則重算一次：範圍是開始時的略過界 D 以後（`meta.task_recount_from`，重算期間 D 不前進），Claude 的主紀錄檔與子代理檔從頭重讀（Token 以 `seen_ids` 去重不變；組合任務要子代理的活動時段，2026-12-20 起），新規則的任務先記在暫存表 `task_recount`、重讀到的舊任務開頭記在 `task_recount_seen`，全部讀完才在一個交易內換上：只取代重讀到的舊任務（紀錄檔已被刪除的照舊保留），每日／每小時的列以差額更新（任務改歸到沒有列的日期、小時或模型時新增只有任務的列，但不新增保留期間以外或 `meta.token_days_from` 以前的日子），最長任務的個人紀錄保留範圍以前的舊值，也不從 `meta.token_days_from` 以前的任務算回「清除歷史」清掉的紀錄；重算中有 Claude 紀錄檔打不開、被換掉、處理失敗或工作階段組合失敗時先不換上、下一輪再試，最多等 1 小時（`meta.task_recount_waiting`），之後照樣換上，那個檔案的舊任務和已刪除的一樣保留；換上前顯示的數字不變（審查 C-01、C-02、C-04，第 2、3 輪）；子代理不另算任務，它的活動時間只用在主對話的任務上（見上）。任務歸到**開始**那天。
- **連續使用天數**：當天任一服務的 Token > 0 即算使用。
- **「本週」與「上週」**：本機時間星期一 00:00 起算的日曆週（Token 統計）；額度相關的「本週走勢」則對齊各額度自己的重置時間。
- **額度消耗**（ADR-0011 第一層）：同一額度相鄰兩筆 `used_pct` 的正差值；`resets_at` 改變（超過 10 分鐘，或一筆有、一筆沒有），或 `used_pct` 下降到舊值的一半以下（含一半）時視為重置，該段以新值計。其他的下降是服務小幅下修（例如 Claude 的整數 % 四捨五入改變），不算重置、該段的消耗記 0、近期速度不從那裡重新起算（使用者 2026-10-24 決定，night3 的 F-02 選項 (b)；小幅下修後又用回原值以上時，回升的部分照算，可能略為高估）。兩次收集之間沒有 `collector_runs` 紀錄超過 15 分鐘的時段標記為「沒有紀錄」。限制：Claude 的 `used_pct` 是整數（ADR-0006），每小時的消耗多數為 0 或 1 個百分點，熱力圖解析度較粗。
- **近期速度**（「用得太快」、「約 N 分鐘後用完」與「可撐到星期幾」）：5 小時額度用最近 60 分鐘的樣本，至少 4 筆且跨度 ≥ 30 分鐘；每週額度用最近 24 小時的樣本，至少 4 筆且跨度 ≥ 12 小時（v1.6 修訂：剛開始收集時幾十分鐘的密集使用不能代表一整週）；不足時退回「本額度開始至今的平均速度」（ADR-0008 第 4 節）。速度＝回看範圍內相鄰兩筆正差值的總和 ÷ 第一筆到最後一筆的時間，與「額度消耗」的算法一致：小幅下修那一段記 0，不會抵銷前後的用量（使用者 2026-10-24 決定，night4 Fable F-04；之前用兩端相減，回看範圍內有一次大幅下修時速度變成 0，「用得太快」不會出現）。

### 5. 保留、匯出與清除（FR-37）

| 項目 | 規則 |
|---|---|
| 保留期間 | 設定中選 7 天／30 天／90 天／1 年／永久，**預設 1 年**；存在 `history.sqlite3` 的 `meta.retention_days`（`0`＝永久），不寫 `config.json`（避免與安裝腳本的寫入互相覆蓋）。套用到 `quota_samples`、`collector_runs`、`daily_tokens`、`hourly_tokens`。**不套用**到 `records`、`record_days`、`record_days_cached`（個人紀錄）、`level_days`（角色等級，ADR-0020）與 `seen_ids`、`seen_tasks`、`file_tokens`（這三張由去重時間窗管理）。首次掃描讀到已超過保留期間（或每小時資料 90 天）的紀錄時不寫進 `daily_tokens`／`hourly_tokens`，只計入個人紀錄 |
| 檔案大小 | 刪除只把頁面放回 freelist；收集器每天清理後，到期（30 天，或可回收的空間超過 20% 且至少 1 MB）且磁碟剩餘空間夠（資料庫大小的 2 倍＋64 MB）時 `VACUUM` 並 `wal_checkpoint(TRUNCATE)`（2026-10-26 修訂，[ADR-0014](0014-long-term-operation.md) LT-14） |
| 延長保留期間 | 已刪除的日子不能畫成 0：App 寫入 `meta.token_days_from`（`YYYY-MM-DD`，實際還有每日 Token 的第一天），取舊期間的起點與 `daily_tokens` 最早一天較早的一個（收集器停過時實際刪到的地方比舊期間的起點早，還在的資料不能藏起來）；只往後移。App 以它與目前保留期間起點較晚的一個作為「保留期間以前」的邊界 |
| 縮短保留期間 | App 立即刪除超出的資料；收集器每天第一次執行時也會依 `meta` 再刪一次 |
| 降採樣 | `quota_samples` 與 `collector_runs` 超過 35 天的資料降為每小時一筆（`quota_samples` 保留該小時最後一筆；`collector_runs` 保留該小時的執行次數），讓最近 4 週的額度消耗與「沒有紀錄」判斷維持 5 分鐘解析度；`hourly_tokens` 超過 90 天刪除（`daily_tokens` 已有同樣的加總） |
| 完整統計視窗 | 一年熱力圖需要 ≥ 1 年的保留期間；較短時只畫保留範圍內的部分並註明「保留期間 N 天」。累計 Token、單日最高、最長任務、最長連續天數讀 `records`，不受保留期間影響 |
| 匯出 CSV | 設定中按「匯出額度 CSV」或「匯出 Token CSV」→ 系統儲存對話框，由使用者選位置。額度：每小時的額度歷史（`ts,provider,window_id,used_pct,resets_at`）；Token：這台電腦的 `daily_tokens`（`day,provider,model,input_tokens,cache_write_tokens,cache_read_tokens,output_tokens,reasoning_tokens,task_count,task_seconds,longest_task_seconds`，四種 Token 分開，`day` 是本機日期）。不含 `device_id`、`scan_state`、`seen_ids`、`file_tokens`、`meta` |
| 清除歷史 | 確認對話框後刪除 `quota_samples`、`collector_runs`、`daily_tokens`、`hourly_tokens`、`records`、`record_days`、`record_days_cached`、`level_days`（ADR-0020：清除前 App 先把它併進獨立的 `level.json`，角色等級不變低），`meta.token_days_from` 記為今天，執行 `VACUUM`；**保留** `scan_state`、`seen_ids`、`seen_tasks` 與 `file_tokens`（`file_tokens` 對應的加總已清除，重算時改為只清空不扣除），避免下次收集把仍在對話紀錄中的舊資料重新算回來。若收集器正在寫入，該次寫入的列可能在清除後出現（接受）。另提供「清除並重新掃描」：連同掃描進度與去重表（`scan_state`、`seen_ids`、`seen_tasks`、`file_tokens`）一起清除、刪除 `meta.token_days_from`，從現有對話紀錄重建（清除剛好落在收集器一輪中間時，那一輪在交易外判斷沒變而略過的檔案已沒有掃描進度，收集器不標記首次掃描完成、不設略過界，下一輪照常完整重建；ADR-0014 總檢查 F-02） |
| 解除安裝 | `collector/scripts/uninstall-launchd.sh` 詢問是否一併刪除 `history.sqlite3`（含 `-wal`、`-shm`，預設不刪）；README 的隱私章節列出所有檔案：`history.sqlite3*`、App 的 UserDefaults（面板設定、通知狀態）、第二層的裝置寫入密鑰（Keychain） |

估計大小：額度歷史 4 個額度 × 288 筆／天，35 天後降為每小時，一年約 8 萬列；Token 統計每年數千列；`seen_ids` 只留 90 天的時間窗（ADR-0014 LT-01，約 10 萬列）；10 年的總佔用與實測數字見 ADR-0014「10 年總佔用」。

### 6. 裝置識別

第一次建立資料庫時產生隨機 UUID 存在 `meta.device_id`，顯示名稱預設「這台 Mac」，可在設定中修改（不用電腦名稱，避免把使用者名稱帶進資料）。第一階段所有列都是本機的 `device_id`；欄位為了 ADR-0011 第二層預留。

### 7. 效能（NFR-8、NFR-10）

- 增量掃描：只讀 `offset` 之後新增的位元組（Codex 的 `.jsonl.zst` 例外：每次從頭解壓，見第 3 節）；同一個 `(device, inode)` 的檔案變小或 `mtime` 倒退時（被改寫）從頭重掃該檔，Claude 以 `seen_ids` 避免重複計入；Codex 先扣掉 `file_tokens` 中該檔的貢獻再重算（第 4 節）。
- **首次掃描分段**：每次執行最多處理 64 MB 或 15 秒（先到者為準），其餘留給下次；以 `nice` 執行。以本機約 520 MB 的紀錄估計，首次約需 9 次執行（45 分鐘）。
- 一般情況每次執行增加的時間 < 1 秒，須以測試量測並寫進 PR。
- App 只在面板或統計視窗開啟時查詢資料庫；查詢結果在面板開啟期間快取，收到 `usage.json` 變更時才重新查詢。面板關閉時關閉資料庫連線。

### 8. 第一次使用（FR-46）

| 狀態 | 顯示 |
|---|---|
| 首次掃描進行中 | Token 統計：「正在整理過去的紀錄（N%）」骨架畫面；完成後當天就有過去的資料 |
| 額度歷史不足 | 走勢、額度消耗：「正在收集，幾小時後開始會有資料」骨架畫面；有 ≥ 2 筆後開始畫 |
| 沒有任何對話紀錄 | Token 統計：「這台 Mac 還沒有 Claude Code 或 Codex CLI 的紀錄」 |

### 9. 已知限制

- 不寫對話紀錄的 session 不會被統計：`claude -p --no-session-persistence`（收集器自己的 `/usage` 查詢就是這樣，正好不會被算進去）、設定為不保存紀錄的 session。
- 手機 App、claude.ai 網頁、雲端 session 沒有本機紀錄（ADR-0011）。
- 對話紀錄的格式不是公開介面，可能隨版本改變；認不得的行略過並計數，面板顯示「部分紀錄無法解析」。
- **格式改變的偵測**（night4）：收集器每次掃描記下讀了多少位元組、多少行通過第 3 節的位元組篩選（候選行）、其中多少行無法解析、多少行計入了 Token（`meta.token_format_scan`，只有數字）。以下任一成立就把 `meta.token_format_suspect` 設為 `1`，統計卡片與完整統計視窗顯示「紀錄格式可能已改變，統計可能不完整」：
  - 候選行 ≥ 100，且無法解析的 ≥ 20%；
  - 新讀了 ≥ 4 MB，卻沒有任何一行計入 Token（欄位改名後所有行都通不過篩選的情況）。被丟棄的過長行（第 3 點，例如貼上的圖片寫成 base64 的 `user` 行）不算進讀取量：回覆還沒寫進檔案時，這樣一行就會誤報。

  清除需要的證據較少：候選行 ≥ 20、有計入 Token、無法解析的 < 20% 就改回 `0`、提示消失（或上面任一條件的證據足夠而不成立）。都不足時沿用上一次的判斷。門檻刻意保守（寧可晚報、不要誤報）：本機首次掃描的無法解析行數是 0。

## 回答 ADR-0004 的問題（Mac 部分）

| # | 問題 | 回答 |
|---|---|---|
| Q1 | FR-19 的通知由誰發出 | **Mac 選單列 App**（macOS 通知），App 關閉時不通知；「上次通知的狀態」存在 App 的 `UserDefaults`。iPhone 端通知不在本 ADR 範圍（免費帳號沒有推播） |
| Q2 | 歷史要保留多久 | 使用者設定，預設 1 年；35 天後降採樣 |
| Q4 | 是否接受時間序列放在 Cloudflare | 本 ADR 不放；額度消耗（第一層）只用本機歷史即可涵蓋所有裝置，不需要上傳 |
| Q6 | 預測要有多少資料才顯示 | 第 4 節「近期速度」：至少 4 筆，跨度 5 小時額度 ≥ 30 分鐘、每週額度 ≥ 12 小時；不足時用平均速度（**2026-10-29 修訂（ADR-0018）**：「約幾點用完」的預測不足時不顯示、不退回平均速度；選單列的「太快」小點照舊） |
| Q3 | 快照是否新增 `exhausts_at` | **不在本 ADR 決定**：Mac 自己算，不需要；iPhone 是否顯示預測另案處理 |

## 考慮過的選項

| 選項 | 不採用的原因 |
|---|---|
| JSONL 檔（ADR-0004 選項 A 的原案） | Token 統計需要以（裝置、日期、服務、模型）覆蓋寫入，JSONL 要整檔重寫；兩個程序同時讀寫要自己處理鎖 |
| 由選單列 App 掃描對話紀錄 | App 沒開時不累積，Claude Code 30 天清除後資料就沒了；Windows 收集器無法共用 |
| 用 `ccusage` 等第三方工具計算 | 多一個 Node 相依；無法保證它不讀取或輸出其他欄位 |
| 存每則訊息（而不是每日／每小時加總） | 資料量大、保留期間難控制；面板與統計視窗都不需要單則訊息 |
| `scan_state` 以雜湊後的完整路徑當鍵 | 鹽與雜湊在同一個檔案，擋不了以專案名稱試出路徑；檔案搬移、改名後也對不上 |
| 讀 `~/.claude/stats-cache.json` | 格式沒有保證；只在開發時拿來交叉比對 |

## 影響

- 收集器新增 `history` 與 `token_stats` 模組（只用標準函式庫），測試以假的紀錄檔確認：Claude 串流重複、跨檔重複、Codex 兩種來源與重送、compaction、增量、改寫、改名、過長行、白名單（假內容不外洩）、Token 等式。
- 安裝腳本把 `claude_config_dir`／`codex_home` 寫入 `config.json`。
- 選單列 App 新增唯讀的資料庫讀取層；設定視窗加入「歷史資料」分頁。
- README 的隱私章節（NFR-6）列出新讀取的檔案、取用的欄位與 `history.sqlite3` 的位置。

## 決定（使用者於 2026-10-23 決定）

1. 保留期間預設 1 年；保留期間不套用到 `records`（個人紀錄）與 `seen_ids`（去重表）（第 5 節）。
2. Token：資料庫與上傳格式分開存 `input`、`cache_write`、`cache_read`、`output`；「本週 Token」等主數字 = `input + cache_write + output`，滑鼠移上去顯示 `cache_read`（第 4 節）。
3. Claude 任務時間：同一檔、非 sidechain，從真人提示（不含壓縮摘要與自動送出的訊息）到下一個真人提示之前最後一筆 assistant 行，扣掉其間超過 1 小時的空檔（含提示到第一筆回覆），不設上限（第 4 節）。
