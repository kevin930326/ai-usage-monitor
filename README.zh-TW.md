[English](README.md) | **繁體中文**

# AI Usage Monitor

[![CI](https://github.com/kevin930326/ai-usage-monitor/actions/workflows/ci.yml/badge.svg)](https://github.com/kevin930326/ai-usage-monitor/actions/workflows/ci.yml)

隨時查看 **Claude**、**Codex** 與 **Gemini** 還剩多少使用額度：Mac 選單列、iPhone 鎖定畫面與 Apple Watch。三個服務用哪幾個都可以。

<!-- 同一排的圖以寬度算成等高（SOURCES.tsv 的尺寸 × 寬度）；用 width 不用 height，窄螢幕時換行而不是壓扁 -->
<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/mac-panel-top-dark.png">
    <img src="docs/images/mac-panel-top-light.png" width="250" alt="Mac 選單列面板：剩最少的額度、建議接下來用的服務、各額度與速度標記">
  </picture>
  &nbsp;&nbsp;
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/iphone-app-dark.png">
    <img src="docs/images/iphone-app-light.png" width="262" alt="iPhone App：剩最少的額度，以及各服務的額度與重置倒數">
  </picture>
</p>

<p align="center">
  <img src="docs/images/iphone-island.png" width="486" alt="展開的動態島：剩最少的額度，以及剩最少的兩個服務">
  &nbsp;&nbsp;
  <img src="docs/images/watch-app.png" width="159" alt="Apple Watch App：剩最少的額度與各額度的進度條">
</p>

> 截圖都是示範資料。

## 功能

- **Mac 選單列**：5 小時與每週額度還剩多少、建議接下來用哪個服務、照目前速度何時用完、額度走勢與服務狀態；額度快用完或重置時通知。
- **Token 統計**：這台 Mac 每天、每個模型、每個時段用了多少 Token，連續天數與一整年的熱力圖。
- **瀏海角色**：游標移到瀏海就展開所有額度；旁邊的角色會跟著 AI 的狀態反應，用得越多等級越高。
- **iPhone 與 Apple Watch**：鎖定畫面與動態島的 Live Activity、主畫面與鎖定畫面小工具、手錶 App 與錶面複雜功能。
- **Windows**：PC 的 Token 統計，以及可以打開同樣卡片面板的浮動圓環或角色。

<p align="center">
  <img src="docs/images/mac-notch.png" width="580" alt="展開的瀏海：角色與它的等級、連續天數，以及各服務剩下的額度">
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/mac-stats-switch-dark.gif">
    <img src="docs/images/mac-stats-switch-light.gif" width="265" alt="統計卡片在全部、Claude、Codex 之間切換">
  </picture>
  &nbsp;&nbsp;
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/mac-stats-window-dark.png">
    <img src="docs/images/mac-stats-window-light.png" width="432" alt="完整統計視窗：一年的熱力圖、最近 30 天、各模型與各時段">
  </picture>
</p>

<details>
<summary>完整的 Mac 面板</summary>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/mac-panel-dark.png">
    <img src="docs/images/mac-panel-light.png" width="300" alt="完整的 Mac 選單列面板：額度、接下來的重置、本週走勢、額度消耗、Token 統計與服務狀態">
  </picture>
</p>

</details>

<details>
<summary>Windows 的浮動角色</summary>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/windows-mascot-dark.png">
    <img src="docs/images/windows-mascot-light.png" width="311" alt="展開的 Windows 浮動角色：等級與每週額度">
  </picture>
</p>

</details>

## 安裝

先登入要監看的服務：Claude Code 執行 `claude` 後 `/login`；Codex 執行 `codex login`（用 ChatGPT 帳號）；Gemini 登入 Antigravity（Antigravity 開著時才會更新額度）。Gemini 還沒有正式發布：1.0.0 只有 Claude 與 Codex，下一版之前要用 Gemini 請從原始碼安裝。

| 步驟 | 看得到 | 需要 | 時間 |
|---|---|---|---|
| [Mac](#mac) | 選單列、瀏海、Token 統計 | Apple 晶片的 Mac | 約 3 分鐘 |
| [iPhone 與 Apple Watch](#iphone-與-apple-watch) | 鎖定畫面、小工具、手錶 | 先完成 Mac、免費的 Cloudflare 帳號、Xcode、免費 Apple ID | 約 20 分鐘 |
| [Windows](#windows) | 這台 PC 的 Token 統計 | Windows 10／11 | 約 5 分鐘 |

不需要付費的 Apple Developer 帳號；資料只會送到你自己 Cloudflare 帳號上的中繼。

### Mac

從 [Releases](https://github.com/kevin930326/ai-usage-monitor/releases) 下載 `AIUsageMenuBar-<版本>.dmg`，拖到「應用程式」。App 沒有經過 Apple 公證，第一次打開時到「系統設定 › 隱私權與安全性」按「強制打開」。也可以用終端機安裝：

```bash
curl -fsSL https://github.com/kevin930326/ai-usage-monitor/releases/download/v1.0.0/install.sh | bash
```

腳本會比對下載檔的 SHA-256，但這個值和檔案來自同一個 Release，不能防止 Release 本身被替換（[ADR-0013](docs/adr/0013-download-and-install.md#1-mac-app-的發布格式)）。想先看過：`curl -fsSLO https://github.com/kevin930326/ai-usage-monitor/releases/download/v1.0.0/install.sh`，看完再 `bash install.sh`。之後的版本把網址裡的 `1.0.0` 換掉。

接著照設定精靈做完。App 會在背景每 5 分鐘收集一次。

從原始碼安裝（需要 Xcode 與 Python 3.10 以上）：先執行 `collector/scripts/install-launchd.sh`，再執行 `scripts/install-mac-app.sh`。

### iPhone 與 Apple Watch

iPhone 從一個小型 Cloudflare Worker 讀取用量，Mac 負責上傳（[原因](docs/adr/0001-cloudflare-worker-relay.md)）。在 clone 下來的 repo 裡執行：

```bash
scripts/setup-relay.sh                     # 把中繼部署到你的 Cloudflare 帳號
scripts/setup-iphone.sh --auto-reinstall   # 建置、安裝，每 6 天自動重裝（免費 Apple ID 的簽署 7 天失效）
scripts/setup-iphone.sh --pair-only qr     # 用 iPhone App 設定裡的「掃描 QR 碼」配對
```

要讓鎖定畫面的卡片整天顯示，照 [apple/iOSApp/README.md](apple/iOSApp/README.md#捷徑讓卡片整天顯示) 設定捷徑自動化。手錶 App 從 iPhone 取得設定（[apple/WatchApp](apple/WatchApp/README.md)）。

### Windows

在 PowerShell 執行：

```powershell
irm https://github.com/kevin930326/ai-usage-monitor/releases/download/v1.0.0/install.ps1 | iex
```

桌面 App 與額度顯示見 [docs/windows.md](docs/windows.md) 與 [windows/README.md](windows/README.md)；要在 Mac 上合計所有電腦的 Token，見 [docs/tier2-setup.md](docs/tier2-setup.md)。

移除方式見 [docs/uninstall.md](docs/uninstall.md)。

## 運作方式

```
收集器（每 5 分鐘）──▶ 你的 Cloudflare Worker ──▶ iPhone、小工具、Live Activity、Apple Watch
        │
        ▼
本機檔案 ──▶ Mac 選單列 App（不連網）
```

收集器向各服務自己的工具查詢：Claude Code 的 `/usage`（[ADR-0006](docs/adr/0006-claude-usage-via-cli.md)）、Codex CLI 的 `app-server`（[ADR-0007](docs/adr/0007-codex-usage-via-app-server.md)），Gemini 則是 Antigravity 的本機服務（[ADR-0022](docs/adr/0022-gemini-usage-via-antigravity.md)）。

## 隱私與安全

- 收集器不讀取任何服務的登入 token。從本機對話紀錄只取 Token 數、模型與時間，不保存也不上傳對話內容。
- 離開 Mac 的只有一份小小的用量快照（方案、各額度的百分比與重置時間），而且只送到你自己的中繼；歷史紀錄與 Token 統計都留在本機；只有另外設定[多台電腦合計](docs/tier2-setup.md)時，才會把每日 Token 加總上傳到同一個中繼。
- 中繼的讀取與寫入密鑰分開；Mac App 本身不連網。

讀寫的每個檔案與每個網路請求列在 [docs/privacy.md](docs/privacy.md)。

## 文件

[需求](docs/01-requirements.md)、[架構](docs/02-architecture.md)、[架構決策紀錄](docs/adr/)、[開發流程](docs/03-development-workflow.md)、[維運手冊](docs/runbook.md) 與 [CHANGELOG](CHANGELOG.md)。所有測試與建置用 `scripts/verify-all.sh` 一次跑完。

## 免責聲明

個人專案，與 Anthropic、OpenAI、Google 無關；服務圖示為原創。用量取自沒有文件保證的 CLI 輸出、內部介面與本機紀錄格式，對方改變時可能失效。Google 的 FAQ 禁止用第三方工具存取 Antigravity；本專案只讀額度，風險見 [ADR-0022](docs/adr/0022-gemini-usage-via-antigravity.md)。
