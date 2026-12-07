# 扭蛋篩選：原生入口方案

狀態：**方案 A 已實作（2026-12-07，只改伺服器）**；B1／B2 尚未實作。〈待驗證〉的實機確認仍未做。

方案 A 的實際落點：頁面在 `server/gacha_web.py`（zh-TW／ja-JP，語言與儀表板共用 `festibattle.dashboard.lang`），套用路由 `GET /web/gacha/filter/apply`，每存檔設定與 `ft` 簽章在 `server/gacha_filter.py`，`server/game_nav.py` 已刪除。測試：`server/test_gacha_filter_entry.py`。與下文提案的差異：A4 的提示文字只做了「切到其他畫面再回來」一種（B1 未做）；`ft` 過期、跨站、存檔已刪除分別回 403 `expired`、403 `cross_site`、409 `no_save`。
調查日期：2026-12-07。依據：`data/dump/cs`（IL2CPP dump）、`data/extract/libil2cpp.so`（SHA-256 `86afc9a5…`，即 Guest RE 的原始庫）、Main 模擬器實機唯讀檢查、`data/capture` 既有截圖。

## 結論

1. **扭蛋頁已經有一顆離線後沒用的原生按鈕可以重用**：左下角的「特定商取引法の表示／資金決済法の表示」（截圖 `data/capture/bug1_cabinet_ok.png`）。它開的是兩分頁 WebView 對話框 `Gacha/GachaCommercialWebViewUI`，內容由伺服器提供，目前只回預設的佔位頁。只改伺服器，就能讓這顆按鈕成為篩選入口，**Main 與 Guest 都適用、不用改客戶端**。
2. 這樣 `ガチャ詳細`（`/web/news/show/`）和 `提供内容`（`/web/gacha/detail/<id>`）兩個分頁就能恢復顯示卡池詳細。
3. 套用篩選改用**依登入 token 綁定的一次性簽章**，不經 `/web/savedata/`，Guest 也能套用；篩選設定改成**每個存檔一份**。
4. 移除 ADB 固定座標點擊。關閉對話框後要立即刷新扭蛋櫃，在 Guest RE 可用一個小的原生修補（把關閉回呼改成「設定刷新旗標＋`OnResumeSceneImpl`」，2026-11-09 已在 Main 上驗證過）；Main 不改客戶端時，改為切到其他分頁再回到扭蛋頁（場景重建時會重新拉 `/api/gacha/top`）。
5. 「真的新增一顆按鈕」或「把按鈕文字改成『絞り込み』」都可行，但只適用 Guest RE，且需要實機查出物件路徑。建議放在第二階段。

建議順序：**方案 A（只改伺服器）→ 方案 B1（Guest 關閉即刷新）→ 視需要做 B2（Guest 改按鈕文字）**。Main 維持不改客戶端。

## 現況（已確認）

| 項目 | 實際狀況 |
|---|---|
| 篩選頁位置 | `server/bootstrap_server.py` 的 `_gacha_detail_page()` 同時接管 `/web/gacha/detail/<id>`（提供内容）與 `/web/news/show/`（封存卡池的ガチャ詳細）。原本的卡池詳細被篩選表單蓋掉，頁面只有中文。 |
| 套用 | 表單呼叫 `/web/savedata/api/gacha_filter?...&navigate=1`。`_dispatch()` 對非本機一律回 403（`/web/savedata/` 屬於僅本機路徑），所以 Guest 看得到表單但無法套用。 |
| 設定範圍 | `server/gacha_filter.json` 全域一份，`gacha_lib.patch_gacha_top()` 在所有裝置、所有存檔的 `/api/gacha/top` 都套用。 |
| 刷新 | `server/game_nav.py` 的 `refresh_gacha()` 用 ADB 點畫面 (50%, 92.6%) 的「とじる」，再靠截圖判斷是否要重開「ガチャ一覧」。只對 Main 序號有效，依賴解析度與版面。 |
| **Main 的關閉回呼沒有修補** | `docs/history/HANDOFF_B_frida.md` §9 記載 `<OpenGachaDetail>b__2`（RVA `0x86EC5D4`）曾被靜態改寫成「刷新後關閉」。但 Main 目前安裝的 `libil2cpp.so`（SHA-256 `829b1701…`，295,291,736 B，2026-11-29）在該位址是**原始位元組**。依靜態分析，現在按「とじる」只會關閉對話框，**不會**重新拉 `/api/gacha/top`，畫面上的清單要等場景重建才更新。此結論尚未實機確認（見〈待驗證〉）。 |
| WebView 的身分 | `work_report/2026-12-07.md`：WebView 開頁時會帶 `Authorization: Bearer`，頁內 JS 的 `fetch` 不帶。所以伺服器在產生頁面時知道是哪個存檔，之後的 JS 請求要自己帶憑證。 |
| Frida | Main 上的 Frida 只能掛 Java 層。MuMu 以 ARM native bridge（Houdini）執行 il2cpp，原生 `Interceptor` 碰不到（`work_report/2026-11-08.md` 追記13、`2026-12-07.md`）。 |

## 靜態分析

### 扭蛋頁（`App.Client.GachaTopScene` ／ `App.Client.Gacha.GachaTopViewModel`）

`GachaTopViewModel` 綁定的按鈕事件（`[EventMethod]`）與場景處理：

| 畫面上的按鈕 | EventMethod | 場景方法（RVA） | 離線後用途 |
|---|---|---|---|
| 特定商取引法の表示／資金決済法の表示 | `OnNotationOnLaw` | `OpenNotationOnLaw` `0x86EA7DC` | **沒用 → 建議重用** |
| ガチャ一覧（頂部藥丸） | `OnGachaList` | `OpenGachaList` `0x86EB0E4` → `OpenGachaListAsync` `0x86EB10C` | 卡池清單 |
| ガチャ詳細 | `OnGachaDetail` | `OpenGachaDetail()` `0x86EAA6C` | 卡池詳細 |
| ⓘ（推薦品） | `PickupInfo` | `OpenPickUpDetail` `0x86EB334` | 推薦品詳細 |
| エピソード圖示 | `ClickEpisode` | `OpenEpisodeDialog` `0x86EB290` | 劇情 |
| 履歴 | `OnGachaHistory` | `OpenGachaHistory` `0x86EA674` | 抽卡紀錄 |
| 票券 | `OnTicketDetail` | `OpenTicketDetail` `0x86EAE34` | 票券 |
| スタンプ | `OnGachaStamp` | `OpenGachaStamp` `0x86EA514` | 已由伺服器移除 stampCard |
| セレクトメダル | `OnSelectMedalShop` | `OpenSelectMedalShop` `0x86EB1A8` | 視卡池顯示 |

`ガチャ一覧` 對話框（`GachaListViewModel`，prefab `Gacha/GachaListDialog`）只有 `OnClose`、`OnOpenGacha`、`OnGachaDetail`、`OnTicketDetail` 四個事件，沒有可重用的空按鈕。它的清單在建構時由場景快取的 `Gacha[]`（`GachaTopScene+0x98`）產生；`OpenGachaListAsync` 不呼叫 API。

### 特商法按鈕的對話框

- `OpenNotationOnLaw` 建立 `GachaCommercialWebViewModel`（`0x8367260`），prefab `Gacha/GachaCommercialWebViewUI`，兩個分頁：`Commercial`、`Fund`。
- 客戶端的 WebView 端點清單（`data/dump/web_endpoints.txt`）有 `/web/gacha/commercial`、`/web/tos/commercial`、`/web/tos/fund`。依類別名稱推定扭蛋頁用 `/web/gacha/commercial` 與 `/web/tos/fund`。`/web/tos/*` 是 `title_route()`，未登入也會回應。
- `JewelShopTopScene` 也使用 `GachaCommercialWebViewModel`，所以ジュエルショップ的同名按鈕會開同一組網址（見〈風險〉）。
- 關閉回呼 `<>c__DisplayClass45_0.<OpenNotationOnLaw>b__2`（RVA `0x86EC444`，60 B）與 `<>c__DisplayClass48_0.<OpenGachaDetail>b__2`（`0x86EC5D4`，60 B）的指令完全相同，只差 `bl` 的相對位移：

```
stp  x30, x19, [sp, #-0x10]!
ldr  x8, [x0, #0x18]          ; GachaTopScene
cbz  x8, null
mov  x19, x0
ldr  x0, [x8, #0x88]          ; GachaTopViewModel
cbz  x0, null
mov  w1, #1 ; mov x2, xzr
bl   0x839FCC0                ; GachaTopViewModel.set_IsInteractable(true)
ldr  x0, [x19, #0x20]         ; UIInstance（對話框）
cbz  x0, null
mov  x1, xzr
ldp  x30, x19, [sp], #0x10
b    0x80892C0                ; UIInstance.Dispose()
null: bl 0x7E50410            ; NullReferenceException
```

### 遊戲內建的刷新機制

- `GachaTopScene.RequireRefresh`（`0x86EBA84`，場景事件 `RequireRefresh = 2`）只做一件事：`GachaTopScene+0xD0 = 1`。
- `OnResumeSceneImpl` 的狀態機（`0x86EED7C`）讀 `+0xD0`，為 1 時清零、呼叫 `RequestGachaListApi`（`0x86EB578`，即 `POST /api/gacha/top`）與 `GachaTopViewModel.Setup`（`0x83A1168`）重建扭蛋櫃。
- 場景建立時的 `Open`（`0x86EA30C`，狀態機 `0x86EF8B4`）也會呼叫 `RequestGachaListApi`，所以**離開扭蛋頁再回來**一定會拿到新清單。
- 2026-11-09 的修補就是讓關閉回呼「設 `+0xD0 = 1` → 呼叫 `OnResumeSceneImpl`（`0x86EA030`）→ `set_IsInteractable(true)` → 關閉」，當時在 Main 實機驗證可原地刷新。

### WebView 的 JS 回呼

WebView 是 gree unity-webview（`net.gree.unitywebview.CWebViewPlugin`）。頁面可用 `Unity.call(msg)` 或 `unity:` 網址把訊息送到 `SimpleWebViewDialogViewModel.OnJsCallBack`（`0x82F5828`），由 `<OnJsCallBack>g__MessageAction|30_0`（狀態機 `0x82F5C7C`）處理，其中至少有一條會呼叫 `/api/mission/click`。

它接受哪些指令還不知道：這個版本的 `global-metadata.dat`（v31）字串常值表的順序和程式碼裡的索引對不上，靜態解不出常值。若之後要讓頁面自己關閉對話框，需在 Guest 加執行期探針確認。本方案**不依賴**這條路。

## 方案 A：只改伺服器（Main、Guest 都適用）

### A1. 分頁歸位

| 網址 | 由誰開啟 | 改成 |
|---|---|---|
| `/web/gacha/detail/<id>` | ガチャ詳細 對話框的「提供内容」分頁 | 卡池提供割合與本池 ★5〜★2 陣容（沿用 `_gacha_detail_page()` 現有的 `prob_html`／`pool_note`），拿掉篩選表單 |
| `/web/news/show/`（無 id） | 封存卡池的「ガチャ詳細」分頁 | 卡池名稱、期間、說明（`gacha_archive` 的 meta 與 `infoText`） |
| 以上兩頁底部 | — | 一行提示：「篩選請按扭蛋頁左下的『特定商取引法の表示』」 |
| `/web/gacha/commercial` | 扭蛋頁左下按鈕的第一個分頁 | **篩選頁**（現有表單，改日文＋中文雙語） |
| `/web/tos/fund` | 同一對話框的第二分頁 | 目前條件摘要與用法說明（顯示幾件／共幾件、如何刷新） |

`/web/tos/commercial` 維持現狀，避免影響標題畫面等其他入口。

### A2. 依 token 綁定的套用

1. 產生篩選頁時，`_dispatch()` 已經依 `Authorization` 決定 `binding`（`MAIN` 或存檔）。伺服器據此簽發一次性憑證：`ft = save_id . expiry . HMAC(accounts.json 的 secret, "gacha-filter|save_id|expiry")`，有效 30 分鐘，嵌進頁面。
2. 新路由 `GET /web/gacha/filter/apply?ft=...&query=...`（**不在** `/web/savedata/` 底下）：
   - 加進「免 bearer、由 handler 自行驗證」的集合，否則 LAN 請求會在 `_dispatch()` 先被 401 擋下。
   - 驗證 `ft`、沿用 `sdsrv.cross_site()` 拒絕跨站請求，再寫入該存檔的設定，回傳 `{ok, shown, total, fallback}`。
   - 不再接受 `navigate=1`，也不呼叫 `game_nav`。
3. 不帶 token 的 `/web/savedata/` 仍維持僅本機；儀表板 `/api/gacha_filter` 改成可指定存檔（預設 Main 目前的存檔）。

### A3. 每個存檔一份設定

- `gacha_filter.json` 改成 `{"version": 2, "saves": {"<save_id>": {...}}}`。讀到舊的扁平格式時，視為 Main 目前存檔的設定（遷移，不丟資料）。
- `gacha_filter.load_filter(save_id)`／`save_filter(save_id, cfg)`；`gacha_lib.patch_gacha_top()` 用 `sd.get_active_slot()["id"]`（已依 `REQUEST_SLOT` 解析）取對應設定。
- 0 件命中時退回全部的保護（`apply_filter`）保留。

### A4. 刷新方式

- 刪除 `game_nav.refresh_gacha()` 與 `savedata_server._gacha_filter_api()` 的 `navigate` 分支，不再用 ADB 點擊或截圖判斷。
- 頁面套用後顯示：「已套用。按「とじる」後，切到其他分頁（例如ホーム）再回到ガチャ，即可看到新的扭蛋清單。」裝了 B1 的 Guest 則顯示「按「とじる」即更新」（頁面可依 `App-User-Agent` 或固定由 Guest 修補版本判斷，實作時擇一）。

### 方案 A 需要改的檔案

| 檔案 | 變更 |
|---|---|
| `server/bootstrap_server.py` | `web_page()` 分流（詳細頁、篩選頁、說明頁）；拆 `_gacha_detail_page()`；新增套用路由與免 bearer 例外；頁面改雙語 |
| `server/gacha_filter.py` | 每存檔設定、舊格式遷移、`ft` 簽發與驗證（或放在 `account_lib`） |
| `server/gacha_lib.py` | `patch_gacha_top()` 依存檔取設定 |
| `server/savedata_server.py` | 移除 `navigate`／`game_nav`；`/api/gacha_filter` 加存檔參數 |
| `server/dashboard_page.html` | 篩選卡片加存檔選擇（zh-TW／ja-JP 兩組 i18n 鍵） |
| `server/game_nav.py` | 刪除（確認無其他呼叫者後） |
| 測試 | `server/test_gacha_and_shop.py`、`server/test_gacha_nav_fixes.py` 更新；新增 token 驗證、跨站拒絕、Guest 存檔隔離、舊格式遷移的測試 |

## 方案 B：Guest RE 原生修補（`client/guest_re/build.py`）

### B1. 關閉即刷新（建議）

把兩個關閉回呼的第一個指令改成跳到程式碼洞裡的新函式：

| 位址 | 原始首指令 | 用途 |
|---|---|---|
| `0x86EC444` `<OpenNotationOnLaw>b__2` | `0xA9BF4FFE`（`stp x30, x19, [sp, #-0x10]!`） | 篩選入口關閉後刷新 |
| `0x86EC5D4` `<OpenGachaDetail>b__2` | `0xA9BF4FFE` | 詳細頁關閉後刷新（選用） |

新函式（約 19 個指令，60 B 放不下，所以放在 `NATIVE_PATCHES` 的程式碼洞 `0xFF152A0`，若空間不足則放到 `append_executable_tail()` 的可執行尾段）：

```
stp  x30, x19, [sp, #-0x10]!
mov  x19, x0
ldr  x0, [x19, #0x18]         ; GachaTopScene
cbz  x0, null
mov  w8, #1
strb w8, [x0, #0xD0]          ; 與 RequireRefresh 相同的旗標
mov  x1, xzr
bl   0x86EA030                ; OnResumeSceneImpl → /api/gacha/top → Setup
ldr  x8, [x19, #0x18]
ldr  x0, [x8, #0x88]
cbz  x0, null
mov  w1, #1 ; mov x2, xzr
bl   0x839FCC0                ; set_IsInteractable(true)
ldr  x0, [x19, #0x20]
cbz  x0, null
mov  x1, xzr
ldp  x30, x19, [sp], #0x10
b    0x80892C0                ; UIInstance.Dispose()
null: bl 0x7E50410
```

依 `build.py` 既有慣例：修補前核對首指令、`bl` 目標與 `NATIVE_PATCHES` 的 SHA-256，不符就中止建置；在 `client/test_guest_*.py` 加對應的位元組測試。

注意：
- `OnResumeSceneImpl` 回傳的 `UniTask` 被丟棄（與 2026-11-09 的修補相同，當時實機正常）。
- `ガチャ一覧` 對話框若開著，它的清單不會跟著更新；從特商法按鈕進入時該對話框不會開著，所以不影響這個入口。
- ジュエルショップ也會用同一個顯示類別，但它的關閉回呼屬於 `JewelShopTopScene`，不是這兩個位址，不受影響。

### B2. 按鈕文字改成「絞り込み／篩選」（選用）

兩條路：

1. **原生改字**：沿用 `client/guest_re/guest_room_ui.c` 的作法（`unity_find` → `TextMeshProUGUI` → `unity_set_label`，並停用 `App.TextReplacer`），在扭蛋頁的某個每幀呼叫點掛勾。需先在 Guest 實機查出按鈕的物件路徑（例如以暫時的 logcat 探針列出 `GachaTopUI` 子物件）。只影響 Guest。
2. **文字包**：文字在 `data/assets/a/lang_ja/texts/ui/gacha_0f16bc72a288a471d655ad96f7eefd5d.ab`（鍵名結尾為 `…Mention`，內容「特定商取引法の表示\n資金決済法の表示」，LZ4 壓縮）。改它要重新壓縮、更新 ABBM 清單的 CRC；Guest 要重建資產分割 APK，Main 要讓快取重新下載。會連帶改到ジュエルショップ與其他使用同一鍵的地方。**不建議**。

### B3. 另外複製一顆新按鈕（不建議）

可以用 `unity_clone` 複製「ガチャ詳細」按鈕、指定新名稱與位置，點擊時改呼叫 `OpenNotationOnLaw`（`0x86EA7DC`，只需 `this`）。效果與「重用特商法按鈕＋改字」相同，卻多了版面、點擊掛勾與物件路徑的風險。若真的要在「ガチャ一覧」對話框裡加按鈕，也是同樣作法，風險更高（清單是可捲動的 prefab）。

## Main 的選項

| 選項 | 可行性 | 建議 |
|---|---|---|
| M0：只用方案 A | 可行；刷新要靠切換分頁 | **建議** |
| M1：靜態修補 Main 的 `libil2cpp.so`（同 B1） | 技術上可行，但要重新簽章並更新安裝 Main（現有 lib 為 `829b1701…`，與 Guest 的原始庫不同，需重新核對位址），有影響 Main 資料與既有修補的風險；專案近期一直維持「Main 未改動」 | 使用者明確同意後才做 |
| M2：PC 端 Frida | Java 層看得到 WebView，但呼叫不到 il2cpp，無法設刷新旗標或關閉對話框 | 不可行 |
| 保留 ADB 點擊 | 依賴解析度與版面，而且 Main 的關閉回呼目前沒有修補，點了也不會原地刷新 | 移除 |

## 風險

| 風險 | 影響 | 對策 |
|---|---|---|
| ジュエルショップ的特商法按鈕也會顯示篩選頁 | 從商店開啟時套用不會立即反映 | 頁面文字說明「回到扭蛋頁才會更新」；必要時改把篩選放在 `Fund` 分頁、`Commercial` 分頁保留法律說明 |
| 扭蛋頁實際使用的網址未經實機確認 | 篩選頁放錯分頁 | 實作前在伺服器 log 確認一次（見下） |
| `ft` 外洩 | 他人可改該存檔的篩選條件（只影響清單顯示） | 30 分鐘有效、HMAC、拒絕跨站請求、只接受篩選欄位 |
| Main 不會原地刷新 | 需要多一步操作 | 頁面明確說明；或使用者另行同意 M1 |
| B1 呼叫 `OnResumeSceneImpl` 與其他流程同時進行 | 理論上可能重複建置扭蛋櫃 | 修補只在關閉回呼觸發；實機測試連續開關、0 件命中、從清單開啟 |
| 舊 `gacha_filter.json` 遷移 | 設定遺失 | 讀到舊格式時保留為 Main 目前存檔的設定，寫回前先備份 |

## 待驗證（實作前，一次性實機確認）

1. 在 Main 與 Guest 各按一次扭蛋頁左下的特商法按鈕，看伺服器 log 的兩個分頁實際請求哪兩個網址。
2. 在 Main 上用現行流程套用一次篩選，確認按「とじる」後扭蛋櫃是否沒有更新（驗證「Main 關閉回呼未修補」的推論）。
3. 確認從ホーム切回ガチャ時，伺服器有收到新的 `/api/gacha/top`。
4. （B2 才需要）在 Guest 查出特商法按鈕的物件路徑。

## 建議實施順序

1. **方案 A**：只改伺服器，Main 與 Guest 立即可用；同時移除 ADB 點擊。附完整測試。
2. **B1**：Guest RE 關閉即刷新，重建 Guest APK 後實機驗證。
3. **B2-1**（選用）：Guest 改按鈕文字。
4. M1 只有在使用者明確要求 Main 也要原地刷新時才評估。
