**English** | [繁體中文](README.zh-TW.md)

# AI Usage Monitor

[![CI](https://github.com/kevin930326/ai-usage-monitor/actions/workflows/ci.yml/badge.svg)](https://github.com/kevin930326/ai-usage-monitor/actions/workflows/ci.yml)

See how much of your **Claude**, **Codex** and **Gemini** usage limits is left — in the Mac menu bar, on the iPhone Lock Screen and on Apple Watch. Use any one of the three, or all of them.

<!-- 同一排的圖以寬度算成等高（SOURCES.tsv 的尺寸 × 寬度）；用 width 不用 height，窄螢幕時換行而不是壓扁 -->
<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/mac-panel-top-dark.png">
    <img src="docs/images/mac-panel-top-light.png" width="250" alt="Mac menu bar panel: the lowest remaining limit, the suggested service to use next, and each limit with its pace marker">
  </picture>
  &nbsp;&nbsp;
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/iphone-app-dark.png">
    <img src="docs/images/iphone-app-light.png" width="262" alt="iPhone app: the lowest remaining limit and each service's limits with reset countdowns">
  </picture>
</p>

<p align="center">
  <img src="docs/images/iphone-island.png" width="486" alt="Expanded Dynamic Island: the lowest remaining limit and the two services with the least left">
  &nbsp;&nbsp;
  <img src="docs/images/watch-app.png" width="159" alt="Apple Watch app: the lowest remaining limit and a progress bar for each limit">
</p>

> The apps are in Traditional Chinese. Screenshots use demo data.

## Features

- **Mac menu bar** — remaining 5-hour and weekly limits, which service to use next, a pace forecast ("runs out at 12:20"), limit trends and service status. Notifications when a limit runs low or resets.
- **Token statistics** — tokens used on this Mac per day, model and hour, with streaks and a one-year heatmap.
- **Notch character** — hover over the notch to see every limit next to a character that reacts to your AI sessions and levels up as you use them.
- **iPhone and Apple Watch** — Live Activity on the Lock Screen and in the Dynamic Island, Home and Lock Screen widgets, a watch app and complications.
- **Windows** — token statistics for a PC, plus a floating ring or character that opens the same card panel.

<p align="center">
  <img src="docs/images/mac-notch.png" width="580" alt="The expanded notch: the character with its level and streak, and the remaining limits for each service">
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/mac-stats-switch-dark.gif">
    <img src="docs/images/mac-stats-switch-light.gif" width="265" alt="The statistics card switching between All and each service">
  </picture>
  &nbsp;&nbsp;
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/mac-stats-window-dark.png">
    <img src="docs/images/mac-stats-window-light.png" width="432" alt="Full Statistics window: a one-year heatmap, the last 30 days, each model and time of day">
  </picture>
</p>

<details>
<summary>The full Mac panel</summary>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/mac-panel-dark.png">
    <img src="docs/images/mac-panel-light.png" width="300" alt="The full Mac menu bar panel: limits, upcoming resets, this week's trend, limit consumption, token statistics and service status">
  </picture>
</p>

</details>

<details>
<summary>Windows floating character</summary>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/windows-mascot-dark.png">
    <img src="docs/images/windows-mascot-light.png" width="311" alt="The Windows floating character expanded: its level and the remaining weekly limits">
  </picture>
</p>

</details>

## Installation

Sign in to the services you want to watch first: `claude` then `/login` for Claude Code, `codex login` for Codex (with a ChatGPT account), and Antigravity for Gemini (its limits update only while Antigravity is open). Gemini support is not in a release yet: 1.0.0 covers Claude and Codex, so install from source for Gemini until the next release.

| Step | Gives you | Needs | Time |
|---|---|---|---|
| [Mac](#mac) | Menu bar, notch, token statistics | Apple silicon Mac | ~3 min |
| [iPhone and Apple Watch](#iphone-and-apple-watch) | Lock Screen, widgets, watch | The Mac step, a free Cloudflare account, Xcode, a free Apple ID | ~20 min |
| [Windows](#windows) | That PC's token statistics and limits | Windows 10 / 11 | ~5 min |

No paid Apple Developer account is needed, and your data only goes to a relay on your own Cloudflare account.

### Mac

Download `AIUsageMenuBar-<version>.dmg` from [Releases](https://github.com/kevin930326/ai-usage-monitor/releases) and drag it into Applications. The app isn't notarized, so the first time, go to System Settings › Privacy & Security and click **Open Anyway**. Or install from the terminal:

```bash
curl -fsSL https://github.com/kevin930326/ai-usage-monitor/releases/download/v1.0.0/install.sh | bash
```

The script checks the download's SHA-256, but the checksum comes from the same Release, so it can't protect against the Release itself being replaced ([ADR-0013](docs/adr/0013-download-and-install.md#1-mac-app-的發布格式)). To read it first: `curl -fsSLO https://github.com/kevin930326/ai-usage-monitor/releases/download/v1.0.0/install.sh`, then `bash install.sh`. For a later version, change `1.0.0` in the URL.

A setup wizard walks you through the rest. The app collects usage in the background every 5 minutes.

From source (needs Xcode and Python 3.10+): `collector/scripts/install-launchd.sh`, then `scripts/install-mac-app.sh`.

### iPhone and Apple Watch

The iPhone reads your usage from a small Cloudflare Worker that the Mac uploads to ([why](docs/adr/0001-cloudflare-worker-relay.md)). From a clone of this repo:

```bash
scripts/setup-relay.sh                     # deploy the relay to your Cloudflare account
scripts/setup-iphone.sh --auto-reinstall   # build, install, and reinstall every 6 days (free Apple ID signing lasts 7)
scripts/setup-iphone.sh --pair-only qr     # scan the QR code from the iPhone app's settings
```

To keep the Lock Screen card up all day, set up the Shortcuts automation in [apple/iOSApp/README.md](apple/iOSApp/README.md#捷徑讓卡片整天顯示). The watch app gets its settings from the iPhone ([apple/WatchApp](apple/WatchApp/README.md)).

### Windows

In PowerShell:

```powershell
irm https://github.com/kevin930326/ai-usage-monitor/releases/download/v1.0.0/install.ps1 | iex
```

For the desktop app and its limit display, see [docs/windows.md](docs/windows.md) and [windows/README.md](windows/README.md). To add every computer's tokens up on the Mac, see [docs/tier2-setup.md](docs/tier2-setup.md).

To remove anything, see [docs/uninstall.md](docs/uninstall.md).

## How it works

```
Collector (every 5 min) ──▶ your Cloudflare Worker ──▶ iPhone, widgets, Live Activity, Apple Watch
        │
        ▼
Local files ──▶ Mac menu bar app (no network access)
```

The collector asks each service's own tool for the numbers: Claude Code's `/usage` ([ADR-0006](docs/adr/0006-claude-usage-via-cli.md)), Codex CLI's `app-server` ([ADR-0007](docs/adr/0007-codex-usage-via-app-server.md)), and Antigravity's local service for Gemini ([ADR-0022](docs/adr/0022-gemini-usage-via-antigravity.md)).

## Privacy

- The collector never reads any service's sign-in token. From local conversation logs it takes only token counts, model names and times; it never stores or uploads what was said.
- Only a small usage snapshot (plan, each limit's % and reset time) leaves your Mac, and it goes to your own relay. History and token statistics stay local, unless you set up [combining computers](docs/tier2-setup.md), which uploads daily token totals to the same relay.
- The relay uses separate read and write keys; the Mac app makes no network requests.

Every file read and written and every network request is listed in [docs/privacy.md](docs/privacy.md) (in Chinese).

## Documentation

Design and development docs are in Traditional Chinese: [requirements](docs/01-requirements.md), [architecture](docs/02-architecture.md), [decision records](docs/adr/), [development workflow](docs/03-development-workflow.md), [runbook](docs/runbook.md) and the [CHANGELOG](CHANGELOG.md). Run every test and build with `scripts/verify-all.sh`.

## Disclaimer

A personal project, not affiliated with Anthropic, OpenAI or Google. The service icons are original. Usage comes from undocumented CLI output, internal interfaces and local log formats, so it may break whenever those change. Google's FAQ prohibits accessing Antigravity with third-party tools; this project only reads the quota, but see [ADR-0022](docs/adr/0022-gemini-usage-via-antigravity.md) for the risk.
