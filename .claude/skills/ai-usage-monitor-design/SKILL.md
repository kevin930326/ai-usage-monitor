---
name: ai-usage-monitor-design
description: AI Usage Monitor 的設計與識別規則：服務識別色、原創服務圖示（Claude 八芒星、Codex 六瓣雲）的精確定義、不收錄官方 logo、各平台資料過期門檻、不能更改的識別字（Bundle ID、App Group、小工具 kind、Keychain），Mac 選單列圖示（雙圓環）、卡片式面板與動畫原則，以及 UI 驗證方式。修改 apple/ 下任何畫面、顏色、圖示、Live Activity、小工具、錶面複雜功能、Info.plist／project.yml 識別字，或新增服務時先讀這份。
---

# AI Usage Monitor 設計規則

修改 iPhone、Live Activity、Mac、Apple Watch 任何畫面前先讀完。規則的程式來源寫在每節最後，兩邊不一致時以程式為準並回頭更新這份文件。

## 1. 顏色（FR-16）

| 用途 | 深色外觀 | 淺色外觀 |
|---|---|---|
| Claude 識別色 | `#D97757` | `#B4532F` |
| Codex 識別色 | `#5CC2B1` | `#237A6B` |
| Gemini 識別色（ADR-0022） | `#A78BFA` | `#6D4FC9` |
| 剩餘 < 20% 的進度條（critical） | `#FF453A` | `#D70015` |
| 提示文字（資料已過期、服務錯誤） | `#FF9F0A` | `#A65200` |
| 資料過期時的進度條 | 系統灰色 `Color.gray` | 同左 |

- 進度條：一般為服務識別色；剩餘 < 20% 改紅色；資料過期一律灰色（灰色優先於紅色）。
- **熱力圖**（Mac 面板的活動熱力圖與額度消耗、完整統計視窗）：「沒有使用」（primary 7%）之外分 5 階，一律用 `UsageColors.heatmap(level:tint:)`。「全部」用藍色系（不代表任何服務）：

  | 階 | 1 | 2 | 3 | 4 | 5 |
  |---|---|---|---|---|---|
  | 深色外觀（暗藍→亮藍） | `#24497A` | `#2D62A0` | `#3E7DC4` | `#5A98E0` | `#7FB2F0` |
  | 淺色外觀（淺藍→深藍） | `#B3CFF2` | `#80ADE6` | `#4D88CF` | `#2A64AD` | `#143F7A` |

  Claude、Codex 用識別色疊 30%／47%／64%／82%／100%；資料過期時改用 `UsageColors.heatmapStale`（淺色 `#636366`、深色 `#98989D`；淺色的系統灰色太淺，第 1 階會和「沒有使用」分不出來）。最淺一階對「沒有使用」≥ 1.25:1、相鄰兩階 ≥ 1.25:1、最多的一階對卡片底色（深色 `#272727`、淺色 `#F5F5F5`）≥ 3:1（`UsagePaletteTests`）。
- **文字一律 primary／secondary**，不用顏色表示狀態；顏色只用在進度條、服務圖示、熱力圖與提示文字。文字對比度 ≥ 4.5:1，圖形 ≥ 3:1（`UsagePaletteTests` 會檢查）。
- 黑底場合（動態島、手錶錶面）固定用深色值：`UsageColors.providerMark(_:)`。
- **外觀設定**（FR-51、FR-52）：跟隨系統（預設）／淺色／深色，`AppearanceChoice`（UsageKit，鍵 `app.appearance`）。只改 App 自己的視窗：Mac 用各視窗的 `NSWindow.appearance`（`followsAppearanceSetting()`，面板、設定、完整統計、設定精靈；自己顯示的 `NSSavePanel` 等設 `appearance = AppearanceChoice.nsAppearance`），**不設 `NSApp.appearance`**，選單列圖示跟隨選單列本身；iPhone 用視窗的 `overrideUserInterfaceStyle`（`windowAppearance(_:)`），Live Activity、動態島、小工具與手錶跟隨系統，設定不放 App Group。新視窗要加 `followsAppearanceSetting()`。畫面裡的顏色仍一律用動態色（`UsageColors`），不要依設定自己挑淺色或深色值。
- 不要在畫面裡寫死色碼，一律用 `UsageColors`（SwiftUI）或 `UsagePalette`（數值）。

來源：`apple/UsageKit/Sources/UsageKit/UsagePalette.swift`、`apple/UsageKit/Sources/UsageKitUI/UsageColors.swift`。

## 2. 服務圖示

動態島精簡版與圓形錶面複雜功能用圖示區分服務（空間不夠放名稱）。圖示都是**原創**，定義在 `viewBox 0 0 24 24`，實作為 UsageKitUI 的 `ProviderIcon`（`ClaudeIconShape`、`CodexIconShape`、`GeminiIconShape`），三個平台共用；Windows 是 `ProviderIcons`（`Drawing.cs`）。

### Claude：八芒星

長短交錯的八芒星，實心填色，另加 **0.7 寬、圓角接合（round join）** 的同色描邊：

```
M12.00 1.00 L13.65 8.03 L17.80 6.20 L15.97 10.35 L23.00 12.00 L15.97 13.65 L17.80 17.80 L13.65 15.97
L12.00 23.00 L10.35 15.97 L6.20 17.80 L8.03 13.65 L1.00 12.00 L8.03 10.35 L6.20 6.20 L10.35 8.03Z
```

### Codex：六瓣圓雲，中間鏤空 `>_`

- 實心形狀是 7 個圓的聯集：中心圓 (12,12) 半徑 8.0；6 個外圓半徑 4.0，圓心
  (12.00,5.00)、(18.06,8.50)、(18.06,15.50)、(12.00,19.00)、(5.94,15.50)、(5.94,8.50)。
- 以筆劃 `M8 9l3 3-3 3M12.6 15.2h3.8`（線寬 2.3、圓頭、圓角）挖空，**鏤空處透出背景**（不是畫上背景色）。

### Gemini：四芒星（ADR-0022）

- 尖端 (12,1)、(23,12)、(12,23)、(1,12)；四邊是向內凹的二次曲線，控制點依序 (14.2,9.8)、(14.2,14.2)、(9.8,14.2)、(9.8,9.8)（從中心往外 2.2，腰身飽滿）。實心加 0.7 寬、圓角接合的同色描邊（同 Claude）。
- 單色、依服務色填滿，和其他圖示一樣跟著錶面 tint 與過期的灰色。
- 這是原創造型，**不是** Google Gemini 的標誌：不要把控制點移到中心 (12,12)（細腰）、不要加漸層或四色、不要做成上下比左右長的不對稱星形。

### 繪製規則

- 圖示是單一 `Shape`，以目前的 `foregroundStyle` 填色（template）。全彩時套 `UsageColors.providerMark`，資料過期時套灰色。
- 錶面上加 `.widgetAccentable()`，讓單色／主題色錶面由系統換色；鏤空要維持透明。
- 只有圖示、沒有文字的地方要有 `accessibilityLabel`（「Claude」「Codex」）。`ProviderIcon` 已內建，不要拿掉。
- 目前尺寸：動態島精簡版 18pt、圓形複雜功能 13pt。縮小前要重新驗證（見第 8 節）。
- 新增服務時要設計新的原創圖示並寫進本節；`ProviderIcon` 對未知服務暫時畫圓形。

### App 圖示

兩個服務圖示沿對角線分開。座標用 100×100 畫布；輸出 1024×1024，**不透明、不加圓角**（系統自己裁圓角）。

| | 一般 | 深色（iOS 18） | 主題色（iOS 18） |
|---|---|---|---|
| 背景 | 青綠 `#5CC2B1`；左上三角 (0,0)-(100,0)-(0,100) 珊瑚橘 `#D97757` | `#000` | `#000` |
| 分隔線 (100,0)→(0,100)，寬 2.5 | 白色 | `#2A2A2C` | `#3A3A3A` |
| 八芒星 `ClaudeIconShape`，translate(8,8) scale(1.95) | 白色 | `#D97757` | `#E6E6E6` |
| 六瓣雲 `CodexIconShape`，translate(48,48) scale(1.85) | 白色 | `#5CC2B1` | `#A8A8A8` |
| 陰影（兩個圖示） | 向下 1.5、模糊半徑 1.6、黑色 28% | 無 | 無 |

- 雲朵的 `>_` 鏤空透出底下的背景（一般為青綠，深色與主題色為黑色）。
- Mac 選單列 App 用一般外觀：1024 畫布中置中 824×824、連續圓角半徑 22.5%（約 185），加向下 10、模糊 10、黑色 30% 的陰影，四周透明；輸出 16～1024 各尺寸。
- 手錶 App 用一般外觀，單一 1024×1024（watchOS 沒有深色、主題色版本），與 iPhone 的一般版相同。
- **不要手改 PNG**：改 `scripts/render-app-icon.swift` 後執行 `scripts/render-app-icon.sh`，它直接用 UsageKitUI 的兩個 Shape，圖示會和 App 內一致。

來源：`scripts/render-app-icon.swift`、`apple/iOSApp/AIUsageMonitor/Assets.xcassets/AppIcon.appiconset`、`apple/WatchApp/AIUsageWatch/Assets.xcassets/AppIcon.appiconset`、`apple/MacMenuBar/AIUsageMenuBar/Assets.xcassets/AppIcon.appiconset`、`apple/iOSApp/project.yml`、`apple/WatchApp/project.yml`、`apple/MacMenuBar/project.yml` 的 `ASSETCATALOG_COMPILER_APPICON_NAME`。

## 3. 不收錄官方 logo

repo 內**不收錄** Anthropic、Claude、OpenAI、Codex、Google、Gemini、Antigravity 的官方 logo、商標圖或其描摹，包括 SVG、PNG、SF Symbols 以外的圖片資源。上面的圖示是原創造型，不要改成接近官方 logo 的形狀。

## 4. 資料過期門檻（FR-11）

| 平台 | 門檻 | 常數 |
|---|---|---|
| iPhone App、Live Activity、iPhone 主畫面／鎖定畫面小工具、Mac 選單列與面板 | 30 分鐘 | `UsageSnapshot.staleAfter` |
| Apple Watch App 與錶面複雜功能 | 45 分鐘 | `UsageSnapshot.watchStaleAfter` |

手錶較長是因為背景重新整理約每 30 分鐘一次，且時間由 watchOS 決定（見 `apple/WatchApp/README.md`）。Timeline 的重新整理時間點要用和畫面相同的門檻。

## 5. 不能更改的識別字

改了會讓已安裝的 App 失去資料、Keychain 中的密鑰、使用者已加入的小工具與錶面複雜功能，或讓收集器找不到密鑰。

| 類別 | 值 |
|---|---|
| iOS App Bundle ID | `io.github.kevin930326.AIUsageMonitor` |
| Live Activity 擴充 | `io.github.kevin930326.AIUsageMonitor.UsageWidget` |
| Mac 選單列 App | `io.github.kevin930326.AIUsageMenuBar` |
| watchOS App | `io.github.kevin930326.AIUsageMonitor.watchkitapp` |
| 錶面複雜功能 | `io.github.kevin930326.AIUsageMonitor.watchkitapp.UsageComplications` |
| App Group | `group.io.github.kevin930326.AIUsageMonitor` |
| 小工具 kind | 手錶 `UsageComplication`、iPhone 主畫面／鎖定畫面 `UsageHomeWidget`（Mac 桌面小工具 `UsageDesktopWidget` 已移除，FR-24 不做） |
| iOS／watchOS Keychain | service `io.github.kevin930326.AIUsageMonitor`，account `relay-read-token` |
| Mac Keychain（收集器） | 寫入密鑰 service `AIUsageMonitor-relay-write`，account `default`；讀取密鑰 service `AIUsageMonitor-relay-read` |
| Windows 認證管理員（收集器） | 目標 `AIUsageMonitor/device-key`（裝置密鑰）、`AIUsageMonitor/relay-read`（讀取密鑰，`set-tier2.ps1 -ReadKey`） |
| Windows App（ADR-0015） | 執行檔 `AIUsageMonitor.exe`；AppUserModelID `io.github.kevin930326.AIUsageMonitor.Windows`；單一執行個體 Mutex `Local\io.github.kevin930326.AIUsageMonitor.Windows`，具名事件加 `.show`／`.hide`／`.quit`；設定檔 `%LOCALAPPDATA%\AIUsageMonitor\windows-app.json`；安裝資料夾 `%LOCALAPPDATA%\AIUsageMonitor\WindowsApp`；開機自動啟動 `HKCU\…\CurrentVersion\Run` 的值 `AIUsageMonitor`；系統匣圖示 `uID = 1`（不用 GUID） |

另外：本機快照路徑 `~/Library/Application Support/AIUsageMonitor/usage.json` 與環境變數 `AI_USAGE_MONITOR_HOME` 由收集器與 `UsageFileLocator` 共用，兩邊要一起改；同資料夾的 `history.sqlite3`（ADR-0009）也是收集器與 App 共用。Windows 的資料夾是 `%LOCALAPPDATA%\AIUsageMonitor`（收集器的 `paths.py`、Windows App 的資料讀取一起改）。

## 6. 資訊排列

所有平台（iPhone App、Live Activity、Mac 選單列與面板、手錶 App 與複雜功能）都遵守：

- **剩餘最少的額度永遠放在最顯眼的位置**（FR-15）：所有服務的可見額度中剩餘最少的一項；畫面上**不加「剩餘最少」之類的標題**，用服務圖示＋服務名稱＋額度名稱（「Claude 每週」，`ProviderWindow.displayName`）表達；VoiceOver 仍說完整的「剩餘最少的額度：Claude 每週，剩 67%」（`leastRemainingAccessibilityLabel(mode:at:)`）；排除 `hidden` 額度與有錯誤的服務；同分時取較早重置的；已重置的額度視為剩餘 100%。一律用 `UsageSnapshot.tightestWindow(at:)`（Live Activity 用 `UsageActivityState.tightest(at:)`），不要自己挑。
  來源：`apple/UsageKit/Sources/UsageKit/UsageWindow+Reset.swift`（`tightestWindow(at:)`）、`UsageActivityState.swift`（`tightest(at:)`）。
- **服務順序固定**：Claude、Codex、Gemini，其他服務依名稱排序。用 `orderedProviderKeys`，不要直接走訪 `providers` 字典（字典沒有順序）。
  來源：`apple/UsageKit/Sources/UsageKit/UsageSnapshot+Display.swift`（`knownProviderOrder`、`orderedProviderKeys`）。
- **每個額度顯示**：名稱、剩餘或已用 %、進度條、依 `resets_at` 計算的重置倒數（用 `Text(date, style: .relative)` 讓系統自己倒數，不必重新抓資料）。**例外：手錶 App 的 `List`** 裡不能放 `Text(date, style: .relative)`（重置倒數、頁尾更新時間都一樣），它每秒更新會讓 watchOS 版面不斷重算、CPU 吃滿；改用 `ResetCountdown.text(until:now:)`／`updatedText(since:now:)`，由 `TimelineView(.everyMinute)` 每分鐘更新。**例外：動態島展開版面**只顯示剩餘最少的額度的倒數，各額度只有 % 與細進度條（高度上限約 160pt，第 7 節）；鎖定畫面卡片仍每個額度都有倒數。
  來源：`apple/UsageKit/Sources/UsageKitUI/UsageWindowRow.swift`、`UsageWindow+Reset.swift`（`UsageDisplayMode`、`displayedPct`、`ResetCountdown`）、`apple/WatchApp/AIUsageWatch/UsageListView.swift`。
- **已用／剩餘設定只在 iPhone**（FR-17，預設剩餘）：iPhone App、Live Activity（含手錶智慧型堆疊的版面）與 iPhone 主畫面／鎖定畫面小工具依設定，用 `displayedPct(mode, at:)`。Mac 選單列、面板、桌面小工具，以及手錶 App 與錶面複雜功能**固定顯示剩餘 %**（`effectiveRemainingPct`；`ComplicationView` 用預設的 `.remaining`），設定不會同步到 Mac 或手錶。
- **重置時間已過**（FR-26）：顯示「已重置」，百分比顯示剩餘 100%（已用模式為 0%）。Mac 離線時資料停在重置前，舊數字已不正確。
  來源：`UsageWindow+Reset.swift`（`isReset`、`effectiveUsedPct`）、`UsageWindowRow.swift`。
- **只有一個服務是正常狀態**：收集器只收集 Mac 上登入過的服務（`config.json` 的 `enabled_providers`），沒用的服務不會出現在 `providers`，也不是錯誤。畫面不要為缺少的服務留空位；空間大的版面（iPhone 大型小工具）改放大剩餘最少的額度、額度改單欄。`providers` 為空時顯示 `NoProvidersNotice`（`UsageSnapshot.hasNoProviders`），提示到 Mac 登入後重新執行安裝腳本。
  來源：`collector/usage_collector/providers/__init__.py`（`enabled_providers`）、`apple/UsageKit/Sources/UsageKitUI/NoProvidersNotice.swift`、`apple/iOSApp/UsageWidget/UsageHomeWidget.swift`（`LargeUsageView`）。
- **單一服務失敗只影響該服務**（FR-12）：該服務顯示錯誤訊息，其他服務照常顯示；剩餘最少的額度從正常的服務中挑。Live Activity 的錯誤訊息截短到 60 字以控制大小。
  來源：`collector/usage_collector/__main__.py`（`collect()`）、`apple/iOSApp/Shared/ActivityViews.swift`、`apple/MacMenuBar/AIUsageMenuBar/PanelCards.swift`（`provider.error`）、`UsageActivityState.swift`（`maxErrorLength`、`hasPartialFailure`）。
- **一律顯示最後更新時間**；過期時改為「資料已過期 · HH:mm 更新」（門檻見第 4 節）。錶面空間不足的複雜功能以灰色表示過期。
  來源：`ActivityViews.swift`（`ActivityFooter`）、`apple/MacMenuBar/AIUsageMenuBar/PanelView.swift`（`UpdatedStatus`）、`apple/iOSApp/AIUsageMonitor/Views/HomeView.swift`（`UpdatedFooter`）、`apple/WatchApp/AIUsageWatch/UsageListView.swift`。
- **「更新」按鈕抓不到新資料**：卡片與小工具保留舊資料，頁尾改為「HH:mm 更新 · 更新失敗：原因」（提示色，單行截斷），下次成功就清掉。不能按了沒反應：使用者分不出是網路、密鑰還是中繼的問題。小工具的按鈕要自己呼叫 `WidgetCenter.reloadTimelines`，按鈕執行完系統不一定會重新整理時間軸。
  來源：`UsageActivityState.swift`（`refreshError`、`withRefreshError`）、`ActivityViews.swift`（`ActivityFooter`）、`LiveActivityController.refresh()`、`UsageHomeWidget.swift`（`ReloadUsageWidgetIntent`、`HomeEntry.refreshError`）。

## 7. 平台限制

| 限制 | 規則 | 來源 |
|---|---|---|
| Live Activity ContentState < 4KB | 只放畫面需要的欄位（可見額度、錯誤、更新時間、顯示模式），錯誤訊息截短；新增欄位要跑大小測試 | `UsageActivityState.swift`（`maxEncodedBytes`、`encodedSize()`）；`UsageActivityStateTests`、`FixtureTests`、`EdgeCaseTests` 檢查 < 4096 bytes（最壞情況留 512 bytes 餘裕） |
| 鎖定畫面卡片高度約 160pt | 超過會被系統截掉；標題維持單行，新增列之前先確認高度。服務最多列兩個（`compactProviders`，剩餘最少的兩個，ADR-0022），動態島相同 | `apple/iOSApp/Shared/ActivityViews.swift` |
| 動態島展開版面高度約 160pt | 只放剩餘最少的額度（名稱一行＋大數字）、各服務一行的 % 與 3pt 細進度條、一行更新時間；更新按鈕在右上、下面是剩餘最少的額度的重置倒數；**各額度不放重置時間**。左上、右上與底部另加內距（`IslandLayout`），文字不能碰到圓角。鎖定畫面卡片是另一套元件（`ProviderActivityRow`），兩邊不共用列 | `apple/iOSApp/Shared/ActivityViews.swift`（`IslandLeading`、`IslandTrailing`、`IslandBottom`、`IslandBar`）、`UsageLiveActivity.swift`；`AUM_RENDER=1` 輸出近似版面與高度（`IslandRender.swift`） |
| `staleDate` 只會重繪一次、不可落在過去 | 每份內容只在 `staleDate` 重繪一次，App 也不在背景更新卡片：資料過期時間未到時一律給過期時間（過期前的重置在那次重繪一併顯示，最多晚 30 分鐘），已過期才給下一個重置時間，都過去就給 `nil`。給過去的時間，系統會直接把卡片從鎖定畫面移除 | `UsageActivityState.staleDate(now:)`、`apple/iOSApp/Shared/LiveActivityController.swift` |
| Widget 擴充最低 iOS 18 | `supplementalActivityFamilies([.small])`（手錶智慧型堆疊，FR-27）需要 iOS 18；App 本身仍支援 iOS 17，不要拉高 App 的部署目標 | `apple/iOSApp/project.yml`（UsageWidget 的 `IPHONEOS_DEPLOYMENT_TARGET`）、`apple/iOSApp/UsageWidget/UsageLiveActivity.swift` |
| iPhone 主畫面小工具 reload 25 分鐘 | 小工具自己抓中繼，每 25 分鐘（資料過期時 60 分鐘）；App 背景取得新資料時另外 reload（約 5 次／天），前景與按鈕 Intent 不扣次數。一般約 51 次／天、最多約 63 次 | `apple/iOSApp/UsageWidget/UsageHomeWidget.swift`（`refreshInterval`）、`apple/iOSApp/Shared/SharedStore.swift`（`publish`）、`apple/iOSApp/README.md`「重新整理次數」 |
| 手錶背景更新約 30 分鐘 | 每次背景更新 reload 一次複雜功能，約 48 次／天；實際時間由 watchOS 決定，過期門檻因此是 45 分鐘 | `apple/WatchApp/AIUsageWatch/AIUsageWatchApp.swift`（`backgroundInterval`） |
| WidgetKit 每日預算約 40～70 次 | **新增任何 reload 邏輯都要先估算每日次數**，連同既有的次數對照預算，寫進 PR；超過時系統會延後更新。Timeline 的時間點（重置、過期）不扣預算，優先用 timeline 而不是 reload | `apple/UsageKit/Sources/UsageKit/WidgetSupport.swift`（`UsageTimelineSchedule.entryDates`）、`UsageHomeWidget.swift`（`refreshInterval` 註解） |
| Mac 動畫只在面板或統計視窗開啟時執行 | 面板關閉時不能佔 CPU／GPU；選單列圖示不得有持續動畫；計時器允許系統合併喚醒；規則與量測方法見第 9 節（FR-25、NFR-8、NFR-10） | `docs/adr/0010-mac-animation-principles.md`、`apple/MacMenuBar/AIUsageMenuBar/UsageStore.swift`（計時器容許誤差） |
| 介面語言為繁體中文（zh-Hant） | 所有使用者看得到的文字用繁體中文；開發區域設為 zh-Hant | `apple/UsageKit/Package.swift`（`defaultLocalization`）、三個 `project.yml` 的 `CFBundleDevelopmentRegion` |

## 8. UI 驗證方式

改了畫面就要實際看過，不能只靠編譯通過。

1. **一次跑完測試與建置**：`scripts/verify-all.sh`（含 Release 不含 Debug 字串的檢查，以及示範用環境變數 `"AUM_…"` 只出現在 `#if DEBUG` 裡的原始碼檢查 `scripts/check-debug-env.py`）。
2. **iPhone／動態島**：在 iPhone Pro 模擬器（有動態島）安裝 Debug 版，以示範模式啟動：
   ```bash
   SIMCTL_CHILD_AUM_DEMO=normal xcrun simctl launch booted io.github.kevin930326.AIUsageMonitor
   ```
   回到主畫面，卡片會縮成動態島精簡版。情境：`normal`（Claude 剩最少）、`codex`（Codex 剩最少）、`stale`、`error`、`reset`、`used`，以及只有一個服務的 `claude-only`、`codex-only` 與沒有服務的 `none`（見第 6 節「只有一個服務」）。
   - `xcrun simctl io screenshot` **拍不到動態島內容**，要用模擬器控制工具的截圖。
   - 深色、淺色各拍一次：`xcrun simctl ui booted appearance dark|light`。
   - **主畫面小工具**：示範情境會經由 App Group 傳給小工具。回到主畫面長按「AI 用量」圖示選尺寸（或編輯 →「加入小工具」），用 `xcrun simctl io booted screenshot` 截圖（主畫面拍得到）；長按小工具可直接換尺寸。
3. **手錶複雜功能**：錶面無法以程式設定，改用 Debug 的 `AUM_RENDER=1` 以 ImageRenderer 輸出：
   ```bash
   SIMCTL_CHILD_AUM_DEMO=normal SIMCTL_CHILD_AUM_RENDER=1 xcrun simctl launch <手錶 UDID> io.github.kevin930326.AIUsageMonitor.watchkitapp
   xcrun simctl get_app_container <手錶 UDID> io.github.kevin930326.AIUsageMonitor.watchkitapp data
   ```
   `Documents/` 下有 `complication-circular.png`（深色）、`-circular-light.png`（淺色背景）、`-circular-tinted.png`（模擬單色／主題色：只用 alpha 再套主題色）。
4. **Mac**：`AUM_DEMO_PANEL=1` 把面板放進一般視窗；`AUM_RENDER_DIR=<資料夾>` 輸出 PNG（見 `apple/MacMenuBar/README.md`）。面板、選單列圖示與動畫的截圖一律用 `ImageRenderer`（螢幕關閉也能產生），動畫輸出成 PNG 序列再組成 GIF，淺色、深色各一份。
5. **檢查重點**：在實際尺寸（不是放大圖）下確認八芒星八個角都看得到、雲朵中間的 `>_` 可辨認；主題色模擬中鏤空處透出背景；深色與淺色都清楚。
6. 截圖放在 `docs/screenshots/`，PR 描述附上前後對照。截圖前確認畫面上沒有中繼網址或密鑰。
7. 示範模式、截圖工具與 `AUM_*` 環境變數都要包在 `#if DEBUG` 裡。
8. **截圖比對**：`scripts/snapshots.sh`（verify-all 會跑）以固定時間（`AUM_RENDER_NOW` → `RenderClock`）、時區與假資料產生 Mac 面板、完整統計、設定、選單列圖示、設定精靈與 iPhone 小工具、鎖定畫面 Live Activity、動態島，和 `apple/Snapshots/` 比對；畫面有意改變時 `scripts/update-snapshots.sh`。畫面上的「現在」一律用 `RenderClock.now`（不要寫 `Date.now`），自動更新的相對時間用 `Text.relative(to:)`（不要直接寫 `Text(date, style: .relative)`），否則截圖每次都不同。iOS 的 `ProgressView` 在 ImageRenderer 中畫成黃色佔位符，比對只涵蓋其餘版面與文字。

## 9. Mac 選單列圖示與面板（ADR-0008、ADR-0010）

Windows App（`windows/`，ADR-0015）的懸浮圓環與面板沿用本節的圓環、四種狀態、預期進度、卡片與動畫規則；差異（懸浮窗行為、Acrylic 材質、`SystemParameters.ClientAreaAnimation` 關閉時直接顯示、`Get-Process` 量測）見 ADR-0015 第 1、6、7 節。計算一律用 `UsageCore`（與 UsageKit 以 golden 比對），不要在畫面裡自己算。

**Windows 懸浮圓環（ring2，ADR-0015 第 6 節「懸浮圓環設計」）**：毛玻璃圓底（上淺下深半透明漸層、頂部淡光澤、上亮下暗 1px 漸層邊框、柔和陰影）；外圈剩餘額度（細、圓頭、淡漸層、末端白點）、內圈距離重置；中間圖示在上、% 在下（% 縮小變淡）。狀態：太快＝右上角橘色徽章點（白邊）、< 20%＝紅色＋淡柔光、過期＝灰色虛線＋「過期」。滑鼠移上去同一塊玻璃往畫面內側展開成膠囊（兩行：剩最少的額度、另一個服務最吃緊的額度），貼左右邊緣時往下展開、可收成半圓標籤；**不加服務色的光暈**；展開 0.18～0.25 秒、離開 0.4 秒後收起、系統關閉動畫時直接切換、閒置不留計時器與動畫。圓環面是可替換的 `IRingFace`（之後的角色只換這個）。尺寸一律用 `UsageCore` 的 `RingShape`，不要在畫面裡另訂。

### 選單列圖示

- **可以關**（「顯示選單列圖示」，預設開，ADR-0008 第 9 節）：和瀏海面板不能同時關（擋下並說明）；關掉後完整面板從瀏海分頁「完整面板」（圖示 `list.bullet.rectangle`；**不要用 `rectangle.portrait.and.arrow.forward` 這類登出／離開的符號表示「打開」**，滑鼠提示與 VoiceOver 是「打開完整面板（⌥⌘U）」，右鍵選單同一項用同一個圖示）、快捷鍵（預設 ⌥⌘U）或「點瀏海直接打開完整面板」打開，開在滑鼠所在螢幕的瀏海正下方，重用同一個 `PanelView`（`FullPanelController`）。
- 預設**雙圓環**：外圈＝剩餘 %（顏色同進度條，第 1 節），內圈＝距離重置的剩餘時間占額度長度的比例（中性 `secondary`；額度長度不明時不畫）。另有橫條、只有 %、圓環＋% 三種樣式，由設定選擇；顯示的額度預設「自動（剩最少的）」＝`tightestWindow(at:)`。
- 四種狀態**不能只靠顏色區分**：正常；用得太快＝右上角提示色小點；剩 < 20%＝外圈轉紅；資料過期＝整個轉灰且外圈改為虛線（橫條為虛線外框；灰色優先）。「只有 %」樣式以符號區分：`↑` 太快、`!` 剩 < 20%、`–` 過期（只顯示優先的一個）。`accessibilityLabel` 用完整句子（自動時「剩餘最少的額度：Claude 5 小時，剩 27%，用得較快」；指定額度時不加前綴）。
- 以非範本點陣圖繪製（選單列會把 SF Symbol 與文字轉成單色）；每分鐘最多重繪一次，只在內容改變時換圖。
- **不得有持續或循環的動畫**；數值改變時最多 0.3 秒的轉場，「減少動態效果」時直接換圖。

### 預期進度與用量節奏

- 額度長度由 `id` 推得：`five_hour` 5 小時、`weekly`／`weekly_*` 7 天、`<n>h`、`<n>m`；其他為不明，不畫預期標記、不判斷節奏。一律用 UsageKit 的共用函式，不要在畫面裡自己算。
- 預期剩餘 = `100 × (1 − 經過比例)`，在額度卡片的進度條上以標記表示；標記滑鼠移上去顯示「照時間比例，現在應剩 N%」，VoiceOver 讀同一句（`expectedRemainingDescription(at:)`）。用得太快 = 照目前速度會在重置前用完（經過 ≥ 10% 才判斷，資料過期或已重置時不判斷）；面板有歷史時用近期速度（5 小時額度至少 4 筆且跨 30 分鐘、每週額度跨 12 小時），不足時與選單列圖示（面板關著不讀資料庫）用本額度開始至今的平均速度。「約 N 分鐘後用完」「可撐到星期幾」用同一規則。
- 「約 N 分鐘後用完」只在早於重置時間時顯示（FR-18）。文字用提示色（第 1 節），不用紅色。

### 面板

- 單一長版、**卡片式**：寬 360pt；卡片圓角 12pt、半透明填色（primary 4.5%）加細邊框，不疊材質（面板視窗本身已是系統材質；`ImageRenderer` 畫不出材質）；深淺色依設定「外觀」（預設跟隨系統，第 1 節）。
- 按鈕、開關等控制項自己畫（`ButtonStyle`／`ToggleStyle`），不用 AppKit 實作的控制項，`ImageRenderer` 才能截圖。
- 預設順序（ADR-0008 第 2 節）：主圓環 → 建議接下來用 → 額度 → 接下來的重置 → 本週額度走勢 → 額度消耗 →（之後的統計、服務狀態）。「建議接下來用」是一行提示（沒有收合箭頭），兩個服務都充足或其中一個也快用完時不顯示。重置時間軸：重置時間已過但還沒有新時間的額度畫在「現在」、標「剛重置」（此時不另寫「現在」）；沒有重置時間且已用 0% 的額度在時間軸下方列「Codex 5h：已重置，下次使用時開始計時」。頁首（標題、更新時間、更新、設定、結束）與頁尾不能關閉或移動。
- 區塊以穩定的字串 `id` 識別，順序與開關存在 `UserDefaults`；新區塊依預設順序插入、預設開啟；不認得的 id 保留但不顯示。
- 卡片可以收合，收合時不建立內容視圖（不計算、不播動畫）。
- **保留現有資訊**：剩餘最少的額度、所有可見額度、方案、重置倒數或「已重置」、服務錯誤、`NoProvidersNotice`、更新時間與「資料已過期」、讀檔錯誤與路徑。
- 歷史類卡片（走勢、額度消耗）只在面板看得見時讀 `history.sqlite3`；少於 2 筆時顯示骨架畫面與「正在收集，幾小時後開始會有資料」。沒有紀錄的時段（Mac 睡眠、關機或還沒開始收集）一律畫**斜線**，圖例只寫「沒有紀錄」不寫原因，不畫成 0；額度消耗把空檔前後的差平均分到空檔的每一小時，色塊上加斜線表示「估計」，空檔中有重置時不分配。
- 圖表用 `Canvas` 畫（不用 Swift Charts），寬度以卡片內容寬 300pt（面板 360 − 兩側 16 − 卡片 14）為上限；超過會把整個面板撐寬、左邊被裁掉。
- 統計類卡片標示範圍：Token 統計＝「這台 Mac」（滑鼠移上去說明不含網頁、手機 App、其他電腦與雲端 session）；額度相關＝「整個帳號」（ADR-0011 第 4 節）。

### 動畫原則（ADR-0010）

1. 只在面板或視窗開啟時執行；關閉後停止所有動畫與為面板而設的 `TimelineView`／計時器（唯一例外：`UsageStore` 每 60 秒的計時器，負責選單列圖示，只更新資料、不啟動動畫）。選單列面板關閉時視圖仍在，以視窗的 occlusion／key 狀態判斷；看不見時把 `Text(date, style: .relative)` 換成固定文字（它在收起的視窗裡仍會定時重算）。
2. `accessibilityReduceMotion` 時改為直接顯示（只允許 ≤ 0.15 秒淡入淡出）。
3. 一次性、有終點：單次 ≤ 1.2 秒（多數 0.2～0.6 秒），重複類最多 3 次、總長 ≤ 4 秒。
4. 由資料改變或使用者操作觸發，不為動畫輪詢。
5. 以 SwiftUI 內建動畫為主（`withAnimation`、`.contentTransition(.numericText())`、`PhaseAnimator`／`KeyframeAnimator`），不用 Metal／SceneKit。
6. **每個動畫都量測效能**：`scripts/measure-panel-perf.sh`（`ps -o %cpu=,rss=`）記錄面板開啟靜止（≤ 2%）、播放中（記錄最大值）、關閉後 1 分鐘（≤ 0.3%）、第二次開關後記憶體不累積（≤ +5 MB），結果寫進 PR。
7. 每個動畫寫成 0…1 的進度值，執行時由 `withAnimation` 驅動，截圖工具以相同曲線逐格指定，輸出 PNG 序列與 GIF。
8. 第二階段的動畫（v1.6）：走勢曲線由左往右描繪 0.6 秒、最後的圓點輕彈；切換額度時新舊曲線交叉淡入 0.3 秒並重新描繪；「建議接下來用」從上方滑入 0.3 秒；時間軸圓點依序滑到位置 0.5 秒，額度重置時該圓點在「現在」放大淡出 0.5 秒；骨架掃光每次 1.2 秒、三次後停止，且只在有骨架時播放。

## 10. 角色與瀏海面板（ADR-0016）

- 角色是一顆球（Claude 珊瑚橘、Codex 青綠，用服務識別色），兩眼是直立的膠囊，眼睛中心距約直徑 30%（`hero.eye.yaw` = 0.3 rad，投影後 29.6%；使用者確認，不要改成更近，最少 27%）。選單列 16pt 的靜態角色圖示用 27%（差 0.2pt，看不出來）。**沒有狀態點**（使用者覺得醜，第二輪拿掉）：額度用表情（`MascotMood`）＝正常膠囊眼、偏高（剩不到 20%）小圓點眼＋擔心的眉毛、用完 ×、過期或讀取失敗閉眼，瀏海與選單列一致；表情只取代膠囊眼，動畫自己的眼睛照動畫。另有開心、難過、生病（半閉眼＋擔心的眉毛＋冷汗）、驚訝，給右鍵選單與之後的 AI 狀態、服務異常用。
- **不能出現**：轉一圈、太重的光影、眼睛雙高光、眼睛靠太近、往中間收的波浪、揮手時手前後穿過身體（`MascotDirectorTests.waveKeepsHandInFront`）、狀態點、只有滑鼠在面板裡才看滑鼠、看滑鼠決定睡覺。
- 畫面是「狀態＋時間＋種子」的純函式：`MascotDirector`（UsageKit）算姿勢，Mac 的 `MascotPainter` 在 `TimelineView`＋`Canvas` 畫；換段時從當下的姿勢接著走，不跳格。數字（彈簧、時間、粒子數）只放 `shared/mascot-anim.json`，關鍵影格寫在 `MascotScripts`／`MascotExpressions`。
- 瀏海面板：收合寬 = max(250, 瀏海寬 + 120)，高 = 瀏海高（至少 32）；迷你角色在瀏海左邊 30pt、迷你圓環在右邊 12pt，百分比接在圓環右邊、靠左對齊。展開 580×180、下緣圓角 30。展開用彈簧 190／阻尼比 .74，收合 230／1，以遮罩變形、不改版面；滑鼠離開 350 ms 才收合，內容淡入 0.12 秒。
- 沒有瀏海的螢幕：在選單列中間畫一個假瀏海（中間留 130 給「相機」）。
- 展開後上緣分頁列（順序固定：總覽、AI 工作階段、完整面板、歷史、設定）的圖示：自訂 symbol `notch.face`（角色的臉：圓框加兩顆膠囊眼，`scripts/make-face-symbol.py` 產生，改形狀改這支腳本，不要手改 SVG）、`terminal`、`list.bullet.rectangle`、`chart.line.uptrend.xyaxis`、`gearshape`（ADR-0008 第 9 節）。總覽不要再用 `house.fill`；自訂圖示一律做成 Asset Catalog 的 symbol image（可隨字重縮放、跟著文字顏色），不用點陣圖。
- 過場約 4.7 秒，邊緣亮光每次只亮 0.32 秒；設定「每次／只有第一次（預設）／關閉」，「減少動態效果」時不播。
- 重畫頻率：收合或畫面靜止時 0（不重畫，到下一次眨眼才再畫）、展開待著（眨眼、看滑鼠、工作）30 fps、睡著 10 fps、動畫中 60 fps；收合時清掉粒子。
- **收合時的動態**（ADR-0021 第 4 節，ADR-0010 的例外）：AI 工作中所有外觀都動（一般配色是敲鍵盤：低頭、小手上下、身體輕晃，加淺灰鍵盤；特效外觀照特效動），所有外觀右上方加思考泡泡（三個小點約每 250 ms 多亮一顆，亮的用角色淺色、特效外觀用主色，暗的 22% 白），而且不看滑鼠（`followsPointer`：展開一律看、收合醒著沒事照舊看、工作中與睡著不看；動畫「簡單」「關閉」不偵測這兩種模式，收合照舊看），每秒 12 格；睡著時慢慢呼吸（約 4.4 秒一次）加一個飄起的小 z，每秒 4 格，特效外觀的特效停住。做法是預先畫好一輪、交給 Core Animation 循環播放（`MascotEffectLoop`），App 不重畫；表情、服務、外觀、版面、動畫程度改變時重建（`EffectLoopKey`）。動畫「簡單」「關閉」與減少動態效果時收合一律靜態。門檻：收合工作中 ≤ 1%、睡著 ≤ 0.5%、閒置 ≤ 0.3%（`scripts/measure-look-perf.sh`，包含每分鐘的更新）。
- **外觀**（ADR-0021）：跟著服務色（預設），或 `shared/mascot-looks.json` 裡定案的配色與特效（LED、霓虹、線框、ASCII、像素、漸層）；新增外觀只改這份 JSON 與 `MascotLookRenderer`。選單列：格子特效（LED、像素、ASCII）改畫主色三階實心球加一般眼睛與表情（`MascotLook.Style.isGrid`、`effectTint`），霓虹、線框先鋪深色圓底，淺色選單列也看得見；瀏海與完整面板照畫特效。
- 互動只在瀏海面板自己的視窗裡偵測（`NotchHostingView` 的 mouseDown/Up/rightMouseDown、容器的 tracking area），不裝全域滑鼠監聽。手勢門檻照 demo（`gestures`），但換算成 60 Hz 一格（`MascotGestureDetector`），120 Hz 的滑鼠手感相同。單擊從六個短反應（跳一下、揮手、點頭、歪頭、偷笑、東張西望）平均挑一個。
- **看滑鼠是整個螢幕**（展開與收合）：只讀 `NSEvent.mouseLocation`（沒在動時每秒約 12 次，停住 1 秒後 4 次；看到移動後每一格讀一次，展開跟著螢幕更新率、收合 30 格（超標時自動降幀：展開最少 30、收合最少 15；看不出差別的格不重畫），停下約 1 秒、轉到位就停止重畫，ADR-0016 第 6 節），高幀率期間角色改由 `MascotHeroLayerView` 用 CoreGraphics 畫（瀏海的 SwiftUI 畫布只留光暈），身體只會平移時拆成固定的身體圖＋每格重畫的臉；改角色的畫法要讓 `DebugHeroParity`（截圖時一起跑）維持全部相符；設定「眼睛跟著游標」可關。
- **右鍵選單**（`NotchMenu`）：所有動作與表情（點了就照按鈕規則播）、保持展開（滑鼠離開不收，再點一次、上緣的圖釘或 Esc 才收）、靜音 1 小時、勿擾到明天早上 8 點、打開完整面板、設定…、結束；靜音與勿擾擋掉提醒動畫（之後也擋通知）。第一次展開時角色卡下方顯示一次「右鍵點我有更多動作」。
- 「工作中」與睡覺：連接了 hook（ADR-0017）時照 hook 的事件（工作中、需要你、完成、出錯、等你；等你超過設定的分鐘數（預設 20）＝閒置，Claude 與 Codex 都閒置才睡；回合結束後 AI 底下還有程序在跑＝背景執行中（模式 `think`：收合時呼吸加慢速思考泡泡、不看游標、不睡，ADR-0017 第 7 節）；切回 AI 的宿主程式（`shared/agent-hosts.json`）完成未看算看過（第 8 節））。沒連接時退回只列資料夾看 `.jsonl` 的修改時間（`MascotActivityProbe`：45 秒內改過＝工作中），展開時每 5 秒、收著時每 60 秒一次；介面 `MascotDirectoryLister` 沒有讀檔的方法。睡覺不看滑鼠、動滑鼠不叫醒；收著時迷你角色閉眼低頭、慢慢呼吸加飄起的小 z（上一條）。
- 角色動畫：完整／簡單（使用者確認的定義：身體不動、只有眼睛眨與看滑鼠，不要加回「狀態改變時動一下」；不播過場、反應、光環，不偵測手勢，面板展開不回彈）／關閉（完全靜止、展開待著也不重畫）；三種都用表情（眼睛的形狀）顯示額度；「減少動態效果」時完整當成簡單，設定頁會明確寫出「目前以簡單顯示」。
- 選單列「角色」「角色＋%」：靜止的迷你角色（不動），畫顯示的額度所屬服務的角色（百分比與角色同一個服務），沒有狀態點；眼睛形狀跟著狀態變，不只靠顏色：正常是膠囊、剩不到 20% 縮成小圓點、用完是 ×、過期轉灰並閉上眼睛。
- 效能：`scripts/measure-notch-perf.sh`（展開待著 ≤ 4%、收合後 1 分鐘 ≤ 0.3%、收合時游標一直移動 ≤ 1%、展開時游標一直移動 ≤ 2%（停下後 ≤ 1%；看滑鼠的窗口每秒實際更新的格數 ≥ 要的八成，展開不能被自動降幀、要跟著螢幕，螢幕關著時不算數；實機把關量 -O 建置，腳本沒給 App 時自己建）、游標停住或睡著 ≤ 0.3%、重複開關 RSS ≤ +5 MB）。
- **點工作階段跳回去**（ADR-0017 第 10 節）：「AI 工作階段」清單這台電腦的列可以點（`NotchJumpRow`：滑鼠移上去底色變亮、`NSCursor.pointingHand`，VoiceOver 動作「切到這個工作階段」）；其他電腦的列不顯示可點的樣子，點了在那一列原地顯示「在<電腦名稱>上」。找不到宿主時那一列換成「找不到這個工作階段的視窗」2 秒（同時播報），暫時的、不進截圖基準。Info.plist 的 `NSAppleEventsUsageDescription` 是「自動化」詢問的說明，改字要同步 ADR；AppleScript 只送 Terminal、iTerm2，腳本寫死、tty 以參數傳入，不要改成拼字串。
- 截圖：`DebugMascot` 以 ImageRenderer 產生 `notch-collapsed`、`notch-intro`、`notch-expressions`、`notch-menubar-light/dark`、`notch-menu-light/dark`、`notch-agents`、`notch-forecast`、`notch-level`、`notch-gemini`（三個服務）、`notch-looks-collapsed`、`notch-looks-expanded`、`notch-collapsed-motion`（收合循環的分格）與 `fullpanel-light/dark`，列在 `scripts/snapshots.sh` 的基準裡；不截整個螢幕。
