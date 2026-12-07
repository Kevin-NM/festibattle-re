# 交接：自訂戰鬥打完回主畫面仍跳出再起動框

寫給下一個接手的人。使用者要換人做。不要再假設頭像下載就是原因，下面那一連串 `TextureLoader` 補丁已經裝上，框還在。

## 現在要解決的事

`jp.colopl.gvg`（フェスバ+ / Festibattle）在 MuMu 上打一場本機自訂戰鬥，結算畫面可以出來，接著回主畫面時蓋著：

> エラー
> エラーが発生しました。再起動します。
> OK

框下面是主畫面底圖。這不是 native 閃退。按 OK 會重走 bootstrap。使用者要的是打完能留在主畫面。

最後一次實測（庫 `11669dd4`，2026-11-11）：

- 17:23:53 `POST /api/custom-match/create`
- 17:24:09 `GET /api/custom-match/local-start?playerCharaType=1&charaId=4`
- 17:27:03 `POST /internal/dgs/battle-finish`
- 17:27:05 `POST /api/match/battle-finish`
- 17:27:46 `POST /api/home/info`、`home/notifications`、`battle-pass/top`、`GET /api/match/list` 都是 200
- 之後每 15 秒仍有 `GET /api/user/notifications`，程序還活著，框蓋在主畫面上

冷啟動進主畫面是好的（17:22 登入，17:23 主畫面，帳號 Noah-Test）。壞的是「這一場打完再回去」。

## 先做這件事，不要先改 so

Release 版不把 managed exception 印到 logcat。框還在時程序沒死，例外物件還在。

去讀 `AppGameScene.<RunAsync>b__96_0`（RVA `0x82909F8`，收到 `Exception`）和 `AppGameScene.<ProcessException>d__97.MoveNext`（RVA `0x8291378`，長 `0x4F0`）。框就是這條路開的。把例外的類名、Message、stack trace 字串讀出來再決定補哪裡。

沒有這份字串之前，不要再改 `TextureLoader`。

## 已經試過、沒有消掉這個框

時間線在 `work_report/2026-11-11.md`。和這個框有關的結論：

1. 結算資料本身後來是對的。`dgs/bootstrap_server.py` 的 `_apply_this_match` 用這一場的 `playerResults` 重排 rank / MVP / members。`commonData.homeResume = False`，並清掉舊的 `userPersistentData`，否則客戶端會被舊帳號打回 `/api/game/bootstrap`。
2. 14:41 的 Unity 堆疊曾經是 `TextureLoader._LoadImpl`：結果畫面去抓 `image.gvg.colopl.jp` 的 `userIconPath`，連線失敗後例外沒被接住。出場名單裡的 `userIconPath` 已在 `dgs/custom_battle.py` 拿掉。
3. 15:16 拿掉之後框還在。當時認為剩下的是帳號自己的頭像 `ugc/icons/….png`。登入主畫面時同一個失敗只被記下來；從戰鬥回去時會把場景任務判死。
4. 之後三版 so 都在吞這個失敗，框都還在：
   - `319e246c`：只改 `Future<string>.GetResult`。實際失敗在後面的 `UnityWebRequest`。
   - `470f651a`：自訂房 marker 為 1 時，UWR 失敗改空貼圖，`Load` 不再對空貼圖丟 `NullReferenceException`。冷啟動直接 SIGABRT。
   - `0bfa45cd`：`GetResult` 改成 tail call，冷啟動能進主畫面。17:10 打完，`home/info` 200，框還在。回主畫面時 `custom_timeout` 會先把 marker 清 0，所以 marker 閘門根本沒蓋到這次載入。
   - `11669dd4`（現在裝在模擬器上）：不再看 marker。`__cxa_begin_catch` 之後改呼叫 `__cxa_end_catch`，再走 `_LoadImpl` 的 `SetResult(null)`；`Load` 拿到空貼圖就交回空 holder。17:27 打完，`home/info` 200，框還在。

所以「頭像下載失敗」不是這個框的充分原因，或至少不是現在還在丟的那一個例外。可能是回家流程裡另一個任務失敗，只是框的文案一樣。

## 環境

- 裝置：MuMu，`C:\Program Files\Netease\MuMuPlayer\nx_main\adb.exe -s 127.0.0.1:16416`
- 套件：`jp.colopl.gvg`，Unity `2022.3.62f1`，IL2CPP，arm64
- 已裝 so：`/data/app/~~rieZ4smY2E1_XrM_WHiAwA==/jp.colopl.gvg-2kbdyb0T6biQKvLfXO1Syw==/lib/arm64/libil2cpp.so`
- 雜湊：`11669dd4362c9af0eba1f5911f541ff6901929d39a3940ba203362d8a6c423a4`
- 換 so 後要 `am force-stop` 再冷啟動。執行中的程序不會載入新檔。
- 本機 API：`dgs/bootstrap_server.py`，日誌 `dgs/bootstrap.log`。檔案後半是 UTF-16（PowerShell `>>` 寫的），用 utf-16-le 解。
- 產生補丁：`python -I tools/patch_custom_battle.py work/custom_battle/libil2cpp.before_custom.so work/custom_battle/libil2cpp.debug.so`
- 檢查：`python -I tools/check_custom_battle_layout.py` 對這兩個檔。PASS 只代表 ELF 沒被改壞，不代表遊戲對。
- 輸入庫 sha256 `56f4ff6086b2504275fb1a10e6a4a200e9bb71c9a819cc08301c9e2c9059c758`。不要拿 `extract/libil2cpp.so` 當輸入，那是更早的原版。
- 清單在 `work/custom_battle/libil2cpp.debug.json`，反組譯在同名 `.asm`。

## 位址規則

dump / script 裡的 RVA 是檔案偏移，不是 ELF VA。RX 段的 ELF VA = 檔案偏移 + `0x4000`。`tools/patch_custom_battle.py` 的 `va()` 會換。

新程式掛在原本 RX LOAD 的尾巴，後面的檔案偏移各加 16K，原本的 runtime VA 不變。這個遊戲的 native bridge 拒過另外加一個 LOAD。每個補丁點只能換一條指令（4 bytes）。stub 裡若 `bl` 一個會丟例外的函式，又沒有 unwind info，開機會 `std::terminate`（16:26 的暖機 0% SIGABRT 就是這樣）。要呼叫原本會丟例外的函式就用 tail branch，讓 LR 留在有 LSDA 的原函式裡。

custom marker 是 1 byte BSS，VA `0x11BFED60`（`297790816`）。`custom_timeout` 在每個場景一開始先寫 0，只有 custom Battle 再寫 1。回家的場景不會是 1。

## 目前 so 裡和頭像有關的補丁

都在 `TextureLoader`，檔案偏移：

| 位址 | 原指令 | 現在 |
| --- | --- | --- |
| `0xE55ACB4` | `bl FutureAwaiter<string>.GetResult` | marker 為 0 或 future 成功：tail call 原 `GetResult`（`0xB797938`）。marker 為 1 且 future 失敗：`x20=x21=0, w24=9`，跳 `0xE55AE18` |
| `0xE55B11C` | `b` 到把例外寫進 UniTask 的路徑 | 直接 `SetResult(null)` |
| `0xE55B120` | `mov w0, #8` 然後 `__cxa_allocate_exception` / `__cxa_throw` | 先 `bl __cxa_end_catch`（PLT 檔案偏移 `0x104A7040`），再 `SetResult(null)` |
| `0xE55A7F4` | `cbz x0` 到 `NullReferenceException` | `x0==0` 跳 `0xE55A7FC`，交回空 holder；非空才 `ret` 回 `TextureHolderRoot.Duplicate` |

`_LoadImpl.MoveNext` 檔案偏移 `0xE55AAD8`，長 `0x694`。`Load.MoveNext` 是 `0xE55A514`。完成點 `0xE55AE18` 在 `w24==9` 且 `x21==0` 時用 `x20` 當貼圖呼叫 `SetResult`，函式結尾會從 `[sp,#0x20]` 還原 `x30`。

## 已經能玩的部分，不要退掉

- 自訂房可以進地圖、計時、12 人生成。client `InGameBattleState`，server `InGameStateBattle`。
- 結算畫面出得來，名次用的是這一場的分數。
- 攻擊打不中，只是人顯示在場上。戰鬥 HUD 的技能仍是「未取得」。這兩件這次沒改，也不要為了回家的框順手改。
- 練習場必須維持 marker 0 走原指令。`tools/patch_custom_battle.py` 開頭寫了這條限制。

## 相關檔

- `tools/patch_custom_battle.py`：全部 native gate
- `dgs/bootstrap_server.py`：`client_battle_finish_body`、`_apply_this_match`
- `dgs/custom_battle.py`：房間資料，已 `pop('userIconPath')`
- `dump/cs/DiffableCs/client/App/AppGameScene.cs`
- `dump/cs/DiffableCs/mixed/App/Mixed/TextureLoader.cs`
- `work_report/2026-11-11.md`：當天每一版的實測
