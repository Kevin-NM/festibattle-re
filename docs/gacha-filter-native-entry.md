# 扭蛋篩選：入口與原生修補選項

扭蛋篩選讓扭蛋頁只顯示符合條件的卡池。目前只靠伺服器實作（方案 A），Main 和 Guest 都能用；客戶端原生修補（方案 B）還沒做。依據是 IL2CPP dump（`data/dump/cs`）和 2.12.2 版的 `libil2cpp.so`（SHA-256 `86afc9a5…`）的靜態分析。

## 目前的實作（方案 A）

- **入口**：扭蛋頁左下的「特定商取引法の表示／資金決済法の表示」。這顆按鈕離線後已經沒有用途，所以拿來重用。它開的是兩個分頁的 WebView 對話框：
  - 第一個分頁是篩選頁（`server/gacha_web.py`，日文或繁中，語言跟儀表板共用）。
  - 第二個分頁是目前條件的摘要和用法說明。
- **「ガチャ詳細」與「提供内容」分頁**恢復顯示卡池詳細，不再被篩選表單蓋掉。
- **套用**：`GET /web/gacha/filter/apply?ft=…`。
  - 產生頁面時，伺服器依 WebView 帶的登入 token 簽發一次性憑證 `ft`（HMAC，30 分鐘有效）。頁面裡的 JS 請求不帶 token，所以要靠 `ft`。
  - 用 `ft` 套用，Guest 也能操作。
  - 錯誤回應：過期回 403 `expired`；跨站請求回 403 `cross_site`；存檔已刪除回 409 `no_save`。
- **範圍**：每個存檔各有一份設定（`server/gacha_filter.py`）。0 件符合時，退回顯示全部。
- **刷新**：按「とじる」只會關閉對話框；要切到其他畫面（例如ホーム）再回到ガチャ，伺服器重新收到 `/api/gacha/top` 時才會更新清單。
- **測試**：`server/test_gacha_filter_entry.py`。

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

「ガチャ一覧」對話框（`GachaListViewModel`，prefab `Gacha/GachaListDialog`）只有 `OnClose`、`OnOpenGacha`、`OnGachaDetail`、`OnTicketDetail` 四個事件，沒有可重用的空按鈕。它的清單在建構時由場景快取的 `Gacha[]`（`GachaTopScene+0x98`）產生；`OpenGachaListAsync` 不呼叫 API。

### 特商法按鈕的對話框

- `OpenNotationOnLaw` 建立 `GachaCommercialWebViewModel`（`0x8367260`），prefab `Gacha/GachaCommercialWebViewUI`，兩個分頁：`Commercial`、`Fund`。
- 客戶端的 WebView 端點清單（`data/dump/web_endpoints.txt`）有 `/web/gacha/commercial`、`/web/tos/commercial`、`/web/tos/fund`。依類別名稱推定扭蛋頁用 `/web/gacha/commercial` 與 `/web/tos/fund`。`/web/tos/*` 是 `title_route()`，未登入也會回應。
- `JewelShopTopScene` 也使用 `GachaCommercialWebViewModel`，所以ジュエルショップ的同名按鈕會開同一組網址（見〈已知副作用〉）。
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
- 讓關閉回呼「設 `+0xD0 = 1` → 呼叫 `OnResumeSceneImpl`（`0x86EA030`）→ `set_IsInteractable(true)` → 關閉」，就能原地刷新（曾在 Main 上以修補驗證）。

### WebView 的 JS 回呼

WebView 是 gree unity-webview（`net.gree.unitywebview.CWebViewPlugin`）。頁面可用 `Unity.call(msg)` 或 `unity:` 網址把訊息送到 `SimpleWebViewDialogViewModel.OnJsCallBack`（`0x82F5828`），由 `<OnJsCallBack>g__MessageAction|30_0`（狀態機 `0x82F5C7C`）處理，其中至少有一條會呼叫 `/api/mission/click`。

它接受哪些指令還不知道：這個版本的 `global-metadata.dat`（v31）字串常值表的順序和程式碼裡的索引對不上，靜態解不出常值。若之後要讓頁面自己關閉對話框，需在 Guest 加執行期探針確認。本方案**不依賴**這條路。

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
- `OnResumeSceneImpl` 回傳的 `UniTask` 會被丟棄；先前在 Main 上的同類修補，這樣做沒有問題。
- `ガチャ一覧` 對話框若開著，它的清單不會跟著更新；從特商法按鈕進入時該對話框不會開著，所以不影響這個入口。
- ジュエルショップ也會用同一個顯示類別，但它的關閉回呼屬於 `JewelShopTopScene`，不是這兩個位址，不受影響。

### B2. 按鈕文字改成「絞り込み／篩選」（選用）

兩條路：

1. **原生改字**：沿用 `client/guest_re/guest_room_ui.c` 的作法（`unity_find` → `TextMeshProUGUI` → `unity_set_label`，並停用 `App.TextReplacer`），在扭蛋頁的某個每幀呼叫點掛勾。需先在 Guest 實機查出按鈕的物件路徑（例如以暫時的 logcat 探針列出 `GachaTopUI` 子物件）。只影響 Guest。
2. **文字包**：文字在 `data/assets/a/lang_ja/texts/ui/gacha_0f16bc72a288a471d655ad96f7eefd5d.ab`（鍵名結尾為 `…Mention`，內容「特定商取引法の表示\n資金決済法の表示」，LZ4 壓縮）。改它要重新壓縮、更新 ABBM 清單的 CRC；Guest 要重建資產分割 APK，Main 要讓快取重新下載。會連帶改到ジュエルショップ與其他使用同一鍵的地方。**不建議**。

### B3. 另外複製一顆新按鈕（不建議）

可以用 `unity_clone` 複製「ガチャ詳細」按鈕、指定新名稱與位置，點擊時改呼叫 `OpenNotationOnLaw`（`0x86EA7DC`，只需 `this`）。效果與「重用特商法按鈕＋改字」相同，卻多了版面、點擊掛勾與物件路徑的風險。若真的要在「ガチャ一覧」對話框裡加按鈕，也是同樣作法，風險更高（清單是可捲動的 prefab）。

## 尚未實機確認

1. 扭蛋頁實際請求的兩個網址：依類別名稱推定是 `/web/gacha/commercial` 和 `/web/tos/fund`。
2. 從ホーム切回ガチャ時，伺服器是否一定會收到新的 `/api/gacha/top`。
3. （B2 才需要）特商法按鈕在畫面上的物件路徑。

## 已知副作用

- **ジュエルショップ也會打開篩選頁**：它的特商法按鈕用的是同一個對話框類別。從商店套用時不會立即反映，要回到扭蛋頁才會更新。
- **Main 無法在關閉對話框時刷新清單**：要原地刷新，就得修補 Main 的 `libil2cpp.so`（B1 的作法）。但 Main 的函式庫版本和 Guest 不同，位址要重新核對，安裝後還要重新簽章，所以沒有做。
