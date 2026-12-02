# 隱私與安全（完整清單）

README 的「隱私與安全」是摘要；這份列出每個元件讀取的檔案與欄位、寫入的檔案與每一個網路請求（NFR-6）。

ADR 裡提到的 README「隱私與安全」「讀取的檔案」「寫入的檔案」「網路請求」「已知取捨」，現在都指這份文件。

## 原則

- 收集器**不讀取任何服務的 token**，token 只由各自的 CLI 在 Mac 上使用（NFR-1）。
- **離開這台 Mac 的使用者資料只有上傳到你自己中繼的用量快照**（方案名稱與各額度的百分比、重置時間，Codex 重置次數卷的張數與到期時間）。額度歷史、Token 統計、對話紀錄的任何內容、服務狀態都只留在本機。
  例外是你另外設定的[第二層](tier2-setup.md)：每台電腦把每日 Token 加總（日期、服務、模型名稱、各種 Token 數、任務秒數）上傳到你自己中繼的 D1，Mac 再下載其他電腦的；不上傳每小時資料、任務次數、路徑、檔名、對話內容與 ID。沒有設定時不會上傳。
- 中繼的讀取與寫入密鑰分開（NFR-2）。所有網路請求都是 HTTPS，各 App 沒有 ATS 例外。

## 讀取的檔案與欄位

| 讀取者 | 檔案或來源 | 取用的內容 | 不取用（舉例） |
|---|---|---|---|
| 收集器 | `claude -p /usage`、`claude auth status` 的輸出 | 各額度的已用 %、重置時間；方案名稱 | email 等其餘輸出直接丟棄 |
| 收集器 | Antigravity 本機服務的 `RetrieveUserQuotaSummary` 回應；`~/.gemini/antigravity/daemon/hub_*.json` | 各額度的剩餘比例與重置時間；本機服務的 pid、埠與 csrfToken（只用來呼叫本機服務，不記錄、不上傳） | 各分組與額度的說明文字。不呼叫會回傳 email 與姓名的 `GetUserStatus` |
| 收集器 | `codex app-server` 的 `account/rateLimits/read` 回應 | 各額度的已用 %、重置時間、方案名稱；重置次數卷的可用張數與各張到期時間 | 帳號 ID、點數餘額、重置卷的 id／標題／說明／取得時間等其餘欄位。收集器只讀、不使用重置卷（程式裡沒有使用卷的方法，測試會掃描確認） |
| 收集器 | `~/Library/Application Support/AIUsageMonitor/config.json` | 中繼網址、`claude`／`codex` 路徑、啟用的服務、對話紀錄資料夾 | — |
| 收集器 | Keychain `AIUsageMonitor-relay-write` | 中繼寫入密鑰（上傳時使用） | — |
| 收集器（只在設定第二層後） | Keychain `AIUsageMonitor-device-key`、`AIUsageMonitor-relay-read`（Windows：認證管理員 `AIUsageMonitor/device-key`，`set-tier2.ps1 -ReadKey` 時另有 `AIUsageMonitor/relay-read`） | 這台電腦的寫入密鑰；下載其他電腦資料用的讀取密鑰 | — |
| 收集器 | Claude Code 對話紀錄 `<claude>/projects/*/<uuid>.jsonl`、`…/<uuid>/subagents/*.jsonl` | assistant 行：`timestamp`、`message.id`、`requestId`、`message.model`、`message.usage` 的四種 Token 數、`isSidechain`；user 行：`timestamp`、`isMeta`、`isSidechain`、`message.content` **是否為** `tool_result`（只判斷型別） | 對話文字、`cwd`、`gitBranch`、附件、檔案快照、`lastPrompt`、`customTitle` |
| 收集器 | Codex 對話紀錄 `<codex>/sessions/YYYY/MM/DD/rollout-*.jsonl`、`<codex>/archived_sessions/rollout-*.jsonl`（兩處也包含壓縮的 `rollout-*.jsonl.zst`，以 Python 3.14 以上或 `zstd` 指令在記憶體中解壓） | `token_usage_record` 的 `response_id`、`usage`、`timestamp`；`token_count` 的 `info.total_token_usage`、`timestamp`；`turn_context` 的 `model`；`task_complete` 的 `turn_id`、開始與結束時間、`duration_ms` | `last_agent_message`、`cwd`、`workspace_roots`、`response_item` 的一切、`rate_limits` |
| 收集器 | Antigravity 對話資料庫 `~/.gemini/antigravity/conversations/<uuid>.db`（只在啟用 Gemini 時；唯讀） | 每次生成的 Token 數字、模型名稱與最後一個步驟的編號（`gen_metadata`）；那個步驟的建立時間（`steps`） | 提示、回覆、工具輸出、檔案路徑與其他所有欄位（ADR-0023） |
| 收集器 | `https://status.claude.com/api/v2/summary.json`、`https://status.openai.com/api/v2/summary.json`、`https://status.claude.com/api/v2/incidents/unresolved.json`、`https://status.openai.com/api/v2/incidents.json`、`https://status.cloud.google.com/incidents.json`（公開，不帶任何密鑰或 cookie） | 整體狀態、異常元件的名稱與狀態、未解決事件的名稱與影響程度（各最多 8 項、120 字）；影響這個服務的進行中事故另取事故頁連結（`https://status.claude.com/incidents/<id>`／`https://status.openai.com/incidents/<id>`／`https://status.cloud.google.com/incidents/<id>`）與開始時間（[ADR-0018](adr/0018-quota-forecast-and-service-incidents.md) 第 4 節） | 事件內文與更新、其他連結 |
| Mac 選單列 App | `usage.json`、`history.sqlite3`、`service-status.json`（同一個資料夾） | 全部（都是收集器寫的、不含帳號資訊） | — |
| Mac／Windows App（只在設定「AI 狀態」按「連接」「修好」「移除」，以及 App 啟動、打開設定檢查狀態時；[ADR-0017](adr/0017-agent-hooks.md) 第 3 節） | Claude Code 的 `settings.json`、Codex 的 `hooks.json`（預設 `~/.claude/`、`~/.codex/`；資料夾照收集器的規則，`config.json` 的 `claude_config_dir`／`codex_home` 優先，再來是環境變數）；Codex 的 `config.toml` | `hooks` 底下的項目（認出我們自己的 hook：指令含 `aum-hook`）；`config.toml` 只逐行看 `[features]` 的 `hooks`／`codex_hooks` 是不是 false | 其他鍵與別人的 hook 不解讀，原樣保留 |
| hook 程式（Mac `aum-hook`、Windows `aum-hook.exe`；只在連接後，由 Claude Code／Codex 在每個 hook 事件執行） | 標準輸入的事件 JSON（最多 1 MB）；父程序的名稱 | `hook_event_name`（白名單）；需要你的種類（Claude 的 `notification_type`，問問題與批准計畫只記種類、不記工具名稱）；有沒有 `agent_id`；`session_id`（只用來算加鹽雜湊的前 16 字）；`cwd` 的最後一段（只在 Mac，給畫面用）；父程序是不是 shell | `prompt`、`tool_input`、`tool_response`、`message`、`last_assistant_message`、`transcript_path`、完整的 `cwd` |
| Mac／Windows App | `agent/hook.sock` 收到的事件（Mac）、`agent\inbox\` 的事件檔（Windows） | 上一列 hook 程式送出的欄位；只接受同一個使用者的連線 | 格式不對或不在白名單的一律丟掉 |
| Mac／Windows App（只在打開跨裝置同步後） | `agent-remote.json` | 其他電腦的名稱、每個 AI 的狀態與時間（30 分鐘內的才顯示） | — |
| 收集器（只在打開跨裝置同步後） | `agent-state.json` | 這台每個 AI 的最高狀態、工作階段數與進入時間（上傳用） | — |
| iPhone、小工具、手錶 | 你的中繼 `GET /usage` | 用量快照 | — |
| iPhone App | 相機（只在按「掃描 QR 碼」時，VisionKit） | 只認 `aiusage-pair:v1:` 開頭的配對 QR 碼（中繼網址與讀取密鑰） | 其他 QR 碼與畫面內容 |

對話紀錄的規則（[ADR-0009](adr/0009-local-history-and-token-stats.md) 第 3 節）：只列舉上表的一般檔案，不跟隨符號連結；每一行先以位元組比對篩選，解析成 JSON 後**立刻**只取白名單欄位、不保留原始行；超過 4 MB 的行略過。資料庫的 `file_key` 只用檔名中的 UUID，不含專案資料夾名稱；模型名稱只收 `claude-`、`gpt-`、`codex-`、`gemini-`、`o` 加數字開頭的，其他記為 `other`。例外只記錄類別名稱與檔案序號，不記錄檔名、路徑或行內容。限制：JSON 無法只解析部分欄位，篩選過的行仍會整行載入記憶體再丟棄。

**收集器從不讀取**：`~/.codex/auth.json`、`~/.claude/.credentials.json`、Keychain 的 `Claude Code-credentials`、瀏覽器 cookie、`~/.claude.json`、`settings.json`、`config.toml`、`history.jsonl`、`tool-results/`、`~/.codex/*.sqlite`，以及上表以外的任何檔案。收集器有測試掃描原始碼確認不讀憑證，並確認檔案列舉只回傳上表的檔案。（App 的「連接」會讀寫 `settings.json`、`hooks.json` 並看 `config.toml` 的一行設定，見上表。）

## 寫入的檔案

| 寫入者 | 位置 | 內容 |
|---|---|---|
| 收集器 | `~/Library/Application Support/AIUsageMonitor/usage.json` | 最新快照（與上傳的內容相同，另有 `local_status`：只在本機顯示的提醒，例如損壞的歷史檔已改名、磁碟空間不足） |
| 收集器 | `~/Library/Application Support/AIUsageMonitor/history.sqlite3`（含 `-wal`、`-shm`，權限 `0600`） | 額度歷史：每 5 分鐘每個額度一筆「時間、服務、額度 id、已用 %、重置時間」與每次收集是否成功；Token 統計：每天／每小時 × 服務 × 模型的四種 Token 數（Codex 另有推理明細）、任務數與任務時間、個人紀錄、各紀錄檔讀到哪裡（以 UUID 識別）、已計入的訊息與任務 ID；隨機裝置 ID、裝置名稱固定為「這台 Mac」、保留期間。**不存**方案名稱、錯誤訊息、帳號資訊、對話內容、路徑或專案名稱。預設保留 1 年，35 天前的額度歷史降為每小時一筆 |
| 收集器 | `~/Library/Application Support/AIUsageMonitor/service-status.json`（`0600`） | 三家狀態頁的精簡結果（見上表） |
| 收集器的安裝腳本 | `config.json`、`~/Library/LaunchAgents/io.github.kevin930326.ai-usage-monitor.plist` | 設定；launchd 排程 |
| App 內建的收集器（`usage_collector.setup`） | `config.json` | `claude`／`codex` 路徑、啟用的服務；在 App 註冊收集器或設定精靈按「重新檢查」時（內建收集器執行中）寫入，保留其他欄位 |
| `setup-relay.sh` | Keychain `AIUsageMonitor-relay-write`、`config.json`、`relay/wrangler.local.toml`（不進版控） | 中繼寫入密鑰；中繼網址；KV 的 id 與 Worker 名稱 |
| `set-relay.sh` | Keychain `AIUsageMonitor-relay-write`、`config.json` | 中繼寫入密鑰；中繼網址（不含密鑰） |
| 收集器 | `~/Library/Logs/AIUsageMonitor/collector.log`、`collector.log*.repeats.json`（Windows：`%LOCALAPPDATA%\AIUsageMonitor\collector.log`、`collector.log.repeats.json`） | 錯誤訊息（不含 token、Claude Code 的輸出或對話紀錄的內容）；`.repeats.json` 是同樣的訊息與時間，用來讓重複的錯誤每小時只記一行 |
| Mac 選單列 App | App 的 UserDefaults | 選單列圖示樣式與顯示的額度（`menuBar.*`）、面板設定（`panel.*`：卡片順序、收合、走勢與統計的範圍、統計是否含快取讀取）、通知開關（`notify.low`／`notify.tooFast`／`notify.reset`）、啟動時是否已詢問過通知權限（`notify.askedAtLaunch`）與已通知的事件鍵（`notify.sent`，保留 8 天）、快捷鍵（`hotKey.panel`）、「更新」觸發收集器的時間（`collector.kicks`）、外觀（`app.appearance`）、設定精靈是否已完成（`wizard.completed`） |
| Mac 選單列 App | `~/Library/Application Support/AIUsageMonitor/level.json`（`0600`；壞掉時改名為 `level.corrupt.json` 保留，只留最近一份） | 角色等級：每天的 Token 主數字（日期與數字，只增不減）、經驗值與等級。瀏海展開時與「清除歷史」之前更新；清除歷史不刪它，等級不會變低；存不進去時不清除（[ADR-0020](adr/0020-mascot-level.md) 第 1 節） |
| Mac／Windows App（只在按「連接」「修好」「移除」時） | Claude Code 的 `settings.json`、Codex 的 `hooks.json`，以及旁邊的備份 `<檔名>.aum-backup-<年月日-時分秒>` | 只加入或刪除我們自己的 hook 項目，其他內容與鍵的順序不動；修改前先備份（沿用原檔權限，每個檔只留最新 3 份）；檔案不是合法 JSON 時不改 |
| Mac 選單列 App | `~/Library/Application Support/AIUsageMonitor/agent/`（資料夾 `0700`）：`salt`（`0600`）、`hook.sock`（`0600`） | 32 個隨機位元組的鹽（工作階段 ID 加鹽雜湊用）；hook 程式送事件的 Unix socket（App 結束時移除）。事件只在記憶體，不寫磁碟 |
| Mac／Windows App（只在打開跨裝置同步後才有用；App 都會寫） | `agent-state.json`（Mac 在 `~/Library/Application Support/AIUsageMonitor/`，Windows 在 `%LOCALAPPDATA%\AIUsageMonitor\`） | 每個 AI 的最高狀態、工作階段數與進入時間；沒有資料夾名稱、工作階段 ID 或任何內容。狀態改變時寫，另外每 5 分鐘重寫一次 |
| Mac 選單列 App | `history.sqlite3` | 只在設定中改保留期間（`meta.retention_days`；延長時另記 `meta.token_days_from`，即還有每日 Token 的第一天），或確認「清除歷史」「縮短保留期間」「清除並重新掃描」後寫入；開啟資料庫時把檔案與 `-wal`、`-shm` 改回 `0600` |
| Mac 選單列 App | 你選擇的位置 | 「匯出額度 CSV」：每小時的額度歷史；「匯出 Token CSV」：每日 Token（日期、服務、模型、四種 Token、任務數與秒數） |
| Mac 選單列 App | 通知中心 | 通知內容（服務、額度名稱與剩餘 %）。「剩不到 20%」預設開，第一次打開 App 時由系統詢問是否允許；另外兩種只在你打開開關後 |
| Mac 選單列 App | 系統的登入項目（`SMAppService`） | 只在你打開「登入時自動打開」後；關掉開關即移除 |
| Mac 選單列 App | 系統的背景項目（`SMAppService.agent`） | App 內的 LaunchAgent `io.github.kevin930326.AIUsageMenuBar.collector`（內建收集器）。發布版第一次打開、沒有 `install-launchd.sh` 的舊收集器時註冊；有舊的時只在你按「改用內建收集器」後註冊並把舊的 plist 移到垃圾桶。開發版不註冊 |
| Mac 選單列 App | 標準錯誤輸出（stderr，不寫入檔案） | 讀取的資料夾路徑、資料時間、送出的通知種類與服務／額度 id、觸發收集器的結束碼；不含用量數字或帳號資訊 |
| 中繼（Cloudflare） | Worker KV `latest`、`pair`、`pair-fail:<雜湊前 16 字>`；secrets `READ_TOKEN`、`WRITE_TOKEN` | 最新一筆快照；配對短碼的 SHA-256 與到期時間、錯誤次數（10 分鐘後到期）；兩把密鑰 |
| iPhone | Keychain（`AfterFirstUnlockThisDeviceOnly`，不同步到 iCloud） | 中繼**讀取**密鑰；App 與小工具以 Keychain 群組共用同一個項目 |
| iPhone | App Group `group.io.github.kevin930326.AIUsageMonitor`：UserDefaults（`relayURL`、`displayMode`）與 `usage.json` | 中繼網址、顯示已用／剩餘；最後一份快照（小工具抓不到中繼時顯示） |
| iPhone | App 自己的 UserDefaults（`app.appearance`） | 外觀設定（不放 App Group、不同步到手錶） |
| iPhone | Live Activity 與小工具 | 各額度百分比、重置時間、方案、錯誤訊息；**鎖定時也看得到** |
| Apple Watch | Keychain（`AfterFirstUnlockThisDeviceOnly`）、UserDefaults（`relayURL`）、App Group 的 `usage.json` | 讀取密鑰、中繼網址、最新快照（給複雜功能，**錶面上隨時看得到**百分比） |
| Windows App | `%LOCALAPPDATA%\AIUsageMonitor\windows-app.json`、`logs\windows-app.log` | 顯示方式、圓環的額度／大小／透明度與每個螢幕的位置、外觀、「立即更新」觸發收集器的時間；錯誤的類型與位置（不含用量數字） |
| Windows App | `%LOCALAPPDATA%\AIUsageMonitor\level.json`（壞掉時改名為 `level.corrupt.json`，只留最近一份） | 角色等級（只算這台電腦）：每天的 Token 主數字、經驗值與等級；面板打開時讀 `history.sqlite3` 的 `record_days`（唯讀）後更新 |
| Windows App 與 `aum-hook.exe` | `%LOCALAPPDATA%\AIUsageMonitor\agent\`：`salt`、`inbox\` 的事件檔 | 鹽同 Mac；hook 一個事件寫一個小檔（內容同 Mac 送到 socket 的那一行，資料夾名稱一律空白），App 處理完就刪掉，最多 256 個 |
| Windows App | `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` 的 `AIUsageMonitor` | 開機自動啟動（安裝時預設開；設定關掉即移除） |
| 收集器（只在打開跨裝置同步後） | `agent-remote.json`（同 `agent-state.json` 的資料夾，`0600`） | 從中繼下載的其他電腦 AI 狀態：電腦名稱、每個 AI 的狀態與時間；已拿掉這台與裝置 ID |

iPhone 以 WatchConnectivity `sendMessage` 把中繼網址與讀取密鑰傳給開著的手錶 App，系統不保存訊息（FR-30）。寫入密鑰只存在 Mac 的 Keychain 與 Cloudflare，不會傳到 iPhone 或手錶。

## 網路請求

| 發出者 | 目的地 | 認證 | 傳送／取得的內容 | 時機 |
|---|---|---|---|---|
| Claude Code（由收集器執行） | Anthropic | Claude Code 自己處理，收集器不讀取、不持有 token | 取得 Claude 額度與方案名稱 | launchd 每 5 分鐘 |
| Codex CLI（由收集器執行） | OpenAI | Codex CLI 自己處理，收集器不讀取 `~/.codex/auth.json` | 取得 Codex 額度與方案名稱 | launchd 每 5 分鐘 |
| Mac／PC 收集器（只在啟用 Gemini、Antigravity 開著時；PC 要以 `-WithQuota` 安裝） | Antigravity 的本機服務 `http://127.0.0.1:<埠>`（`POST …/RetrieveUserQuotaSummary`，埠來自 `hub_*.json`） | `hub_*.json` 裡的 csrfToken（放在標頭，只送到 127.0.0.1；不用代理伺服器、不跟隨重新導向） | 取得 Gemini 的額度；只送 `{"forceRefresh": true}` | 每 5 分鐘 |
| Mac 收集器 | 你的 Cloudflare Worker `POST /usage` | 寫入密鑰 | 用量快照（見下方） | 每 5 分鐘，有設定中繼時 |
| Mac／PC 收集器（只在設定第二層後） | 你的 Worker `POST /tokens/daily`、`GET /tokens/daily`（只在存了讀取密鑰的電腦：Mac，或以 `set-tier2.ps1 -ReadKey` 設定的 PC） | 這台電腦的寫入密鑰；讀取密鑰 | 上傳每日 Token 加總；下載其他電腦的（見 [docs/tier2-setup.md](tier2-setup.md)） | 有變動時每小時一次＋日期改變後的第一輪；下載每小時一次 |
| Mac／PC 收集器（只在 `set-tier2.sh --agent-sync`／`set-tier2.ps1 -AgentSync` 打開後） | 你的 Worker `POST /agents/state`、`GET /agents/state`（[ADR-0019](adr/0019-windows-agent-state-and-sync.md) 第 2 節） | 這台電腦的寫入密鑰；讀取密鑰 | 上傳每個 AI 的狀態、工作階段數與進入狀態的時間（沒有資料夾名稱、工作階段 ID 或任何內容）；下載其他電腦的，寫成 `agent-remote.json` | App 的彙總改變時（最短 1 分鐘一次）、沒變時每 10 分鐘，以及每 5 分鐘一輪 |
| Mac 收集器 | `status.claude.com`、`status.openai.com`、`status.cloud.google.com` | 無（只有固定的 User-Agent） | 取得公開的服務狀態，不送出任何使用者資料 | 至少間隔 4 分鐘 |
| iPhone App（含 Live Activity 的「更新」按鈕與捷徑） | 你的 Worker `GET /usage` | 讀取密鑰 | 取得快照 | 打開 App、回到前景、下拉、按卡片上的「更新」、捷徑自動化 |
| iPhone App | 你的 Worker `GET /agents/state` | 讀取密鑰 | 取得其他電腦的 AI 狀態（中繼設定 `AGENT_SYNC=on` 時才有） | 打開 App、回到前景、下拉更新 |
| iPhone 主畫面／鎖定畫面小工具 | 你的 Worker `GET /usage` | 讀取密鑰 | 取得快照 | 約每 25 分鐘（資料過期時每小時），受 WidgetKit 每日次數限制；按小工具上的「更新」 |
| iPhone App | 你的 Worker `POST /pair/claim` | 不需要密鑰（一次性短碼） | 送出短碼、取得讀取密鑰 | 只在你按「輸入短碼」時 |
| `setup-iphone.sh --pair code`（Mac） | 你的 Worker `POST /pair` | 寫入密鑰（從 Keychain 經標準輸入交給 curl） | 取得一次性短碼 | 只在你執行時 |
| `setup-relay.sh`（Mac） | Cloudflare（以 wrangler） | 你登入 Cloudflare 的 wrangler 帳號 | 建 KV、部署 Worker、設定兩把密鑰；確認網址回應 | 只在你執行時 |
| Apple Watch App | 你的 Worker `GET /usage` | 讀取密鑰 | 取得快照 | 打開 App、回到前景、背景重新整理（約每 30 分鐘） |
| Mac 選單列 App | App 本身不連網；按服務狀態的「狀態頁」時以預設瀏覽器打開 status.claude.com／status.openai.com／status.cloud.google.com，按「更新」時執行 `launchctl kickstart` 讓收集器立即執行 | — | — | 只在你按下時 |
| Windows App | 不連網、不持有密鑰（CI 以 `windows/tools/check-no-network.py` 檢查原始碼）；按「立即更新」時執行 `schtasks /Run` 讓收集器立即執行；點面板上的事故時用預設瀏覽器打開事故頁（只接受 `https://status.claude.com/incidents/…`、`https://status.openai.com/incidents/…`、`https://status.cloud.google.com/incidents/…`，App 本身不連線） | — | — | 只在你按下時 |
| Mac 選單列 App（只在你點 AI 工作階段或它的通知時，[ADR-0017](adr/0017-agent-hooks.md) 第 10 節） | 工作階段在 tmux 裡時執行 `tmux`（`/opt/homebrew/bin` 或 `/usr/local/bin`、預設 socket、環境只留 `PATH`）；對 Terminal 或 iTerm2 送固定的 AppleScript | — | 只讀終端機裝置名稱（`/dev/ttysNNN`）與 tmux 的數字 ID，用來找到並選取分頁或窗格；不讀工作階段、視窗、分頁名稱或任何內容；輸出不記錄 | 只在你點的時候 |
| Live Activity 畫面、錶面複雜功能 | 不連網 | — | 只讀 App 傳來的資料 | — |

上傳到 Worker 的快照只有：`schema_version`、`updated_at`，以及每個服務的方案名稱（如 Max、Team）、錯誤訊息（不含 token）、各額度的 id／名稱／已用 %／重置時間／是否隱藏與預測（`forecast`：預計用完的時間、是否不到 1 小時、比平常快幾倍）、公開狀態頁的進行中事故（`incidents`：最多 3 項，名稱／影響程度／事故頁連結／開始時間），以及 Codex 重置次數卷的張數與各張到期時間。不含 token、email、帳號 ID、對話內容、Token 統計或額度歷史（第二層的每日 Token 加總另存在 D1，欄位見 [docs/tier2-setup.md](tier2-setup.md)）。Worker 會驗證格式並只保存上述欄位，其他欄位一律移除；只保存最新一筆（KV 的 `latest`），回應帶 `Cache-Control: no-store`。

Debug 版本的示範模式、截圖工具與環境變數覆寫（`AUM_*`）都以 `#if DEBUG` 排除，Release 版本不包含（`scripts/verify-all.sh` 會檢查 Release 執行檔中沒有這些字串；Swift 把 15 個位元組以內的字串直接編進指令、`strings` 看不到，所以另外以 `scripts/check-debug-env.py` 檢查原始碼：`"AUM_…"` 只能出現在 `#if DEBUG` 裡，`AUM_TESTING` 例外）。`AI_USAGE_MONITOR_HOME` 在 Release 也有效，與收集器相同，只影響讀取本機檔案的位置。

## 已知取捨

- 手錶的設定只在手錶 App 開啟、且 iPhone 在附近時同步。在 iPhone 改了網址或密鑰後，要打開一次手錶 App 才會套用。
- Mac 選單列 App 不開沙盒（需要讀取 `~/Library/Application Support`），以 Sign to Run Locally 簽署、未開 Hardened Runtime。它不連網，也不讀任何 token 或對話紀錄。
- Token 統計只算這台 Mac 的 Claude Code、Codex CLI 與 Antigravity；網頁、手機 App、其他電腦與雲端 session 不在內（面板標「這台 Mac」）。
- **「背景執行中」是從行程樹猜的**：一輪結束時，AI 這一輪啟動的子行程還在（例如 `gh run watch`、背景 shell），角色會顯示「背景執行中」而不是睡著。只用行程 ID、父行程 ID 與啟動時間，不讀指令列或內容。這一輪第一次啟動的伺服器（MCP、開發伺服器）也算，最多 30 分鐘；自己脫離 AI 的指令（`nohup … &`、`setsid`、`start`）會漏掉。見 [ADR-0017](adr/0017-agent-hooks.md) 第 7 節。
- **切到終端機或編輯器會把兩個 AI 的「完成」都標成已看**：App 只知道哪個程式在前面（bundle ID 或檔名，不讀視窗標題），不知道終端機裡跑的是哪個 AI，所以切過去 3 秒就會清掉 Claude Code 與 Codex 未看的「完成」。「需要你」與錯誤不會這樣被清掉。見 ADR-0017 第 8 節。
- **角色跟著所有電腦，會晚幾分鐘**：開了跨裝置同步時，其他電腦上的 AI 也會讓角色舉手、難過或醒著；只有別台在工作時，角色泡泡旁邊會多一台小電腦。狀態經過中繼，可能晚約 6 分鐘；中繼 20 分鐘沒收到那台電腦的消息後，它的「工作中」「需要你」就不再算。這台電腦另一個資料夾的舊收集器還在跑（或 `history.sqlite3` 重建過）時，舊裝置會以「另一台電腦」出現，可能讓角色一直醒著。見 [ADR-0019](adr/0019-windows-agent-state-and-sync.md) 第 2 節。
- **跳回工作階段只能在 Terminal、iTerm2 與 tmux 選到分頁**：在瀏海（或通知）點工作階段會把它的宿主 App 帶到前面；其他終端機與編輯器（Ghostty、Warp、VS Code…）只帶到前面，Windows Terminal 不切分頁。tmux 只支援預設 socket（不支援 `tmux -L`／`-S` 與 `screen`）。選分頁會詢問一次 macOS 的「自動化」權限；App 是 ad-hoc 簽署，**每次重裝後 macOS 會再問一次**，「系統設定 → 隱私權與安全性 → 自動化」可能留下舊的項目。拒絕時只帶 App 到前面。
- **WSL 裡的 AI 不會被偵測**：在 Windows 的 WSL（或虛擬機、容器）裡執行的 Claude Code、Codex 用的是 Linux 那側的設定檔與對話紀錄。設定裡的「連接」只改 Windows（或 Mac）本身的設定檔，App 也不去 WSL 裡偵測，所以 WSL 裡的 AI 不會出現在瀏海、圓環的 AI 狀態，預設也不算進 Token 統計；額度不受影響（額度以帳號計算）。見 [ADR-0019](adr/0019-windows-agent-state-and-sync.md) 第 1 節。
- Spotlight：資料夾 `~/Library/Application Support/AIUsageMonitor`（`usage.json`、`history.sqlite3`）只有數字，但不需要被搜尋。建置資料夾（`build/`、`~/Library/Caches/AIUsageMonitor/DerivedData`）由各腳本放 `.metadata_never_index`，新版 macOS 不一定採用這個檔案；要確實排除，在「系統設定 → Spotlight → 搜尋隱私權」（或「Spotlight 隱私權」）加入 repo 的 `build/` 與上面兩個資料夾。
