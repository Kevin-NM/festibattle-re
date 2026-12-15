# 對戰、NPC 與房內設定

自訂房開戰要用原生 DGS，也就是遊戲二進位裡內建的對戰伺服器，見 [architecture.md](architecture.md)。DGS 只能在 Android 上執行，所以對戰需要一台能跑 Android 模擬器的 Windows PC。

## 對戰怎麼接起來

1. 房主按開始時，大廳（`lobby/`）先分配一個 DGS，再產生 Open Match 票券、參戰名單和隊伍。
2. DGS 是用 `client/native_re/build_dgs_room_size.py` 從客戶端拆分檔另外打包的伺服器套件（`re.fest.dgs*`），在 Android 模擬器上執行。
3. 對戰流量走這條路：Windows UDP `17910` → ADB TCP `17912` → Android UDP `7979`。
4. 完賽後，DGS 回報結果。伺服器檢查場次與玩家身分，再替每位玩家產生結算。
5. 玩家在結算畫面選「ホーム」，會回到同一個私人房。

實作重點：
- 客戶端完成場景暖機、送出 Prizm 4053 之後，才分配 DGS，並等待真正的 `match-ready`。
- Open Match 票券帶這次的 UTC `create_time`，避免載入期間被判定逾時。
- 配對中只發布已入場、尚未分隊的玩家；原生 `finish-matching` 之後，才發布最終隊伍。太早回傳 `team`，客戶端會一直等暖機。
- 完賽後保留房間參與者和隊伍 15 分鐘，並發一張新的單次重連票券，處理 `JoinCustomMatchAfterBattle`（4006）。明確離房會清除房間。

相關程式：
- `lobby/native_match_protocol.py`：名單階段、結果身分檢查。
- `lobby/local_room_lobby.py`：房間、NPC、重連。

## NPC

要用 `client/guest_re/build.py --npc-room-button` 建置的客戶端，房間名單下方才會有 NPC 按鈕。

| 操作 | 效果 |
|---|---|
| 「NPC追加」 | 把一個 NPC 放進 Team A 或 Team B 的空位 |
| 按鈕右側的箭頭 | 切換成「一括追加」，再按一次會補滿參戰空位 |
| 滿編時 | 按鈕變成「NPC解除」 |
| 長按 | 清除目前的 NPC |

- NPC 的房間身分由伺服器產生，不需要註冊或登入。DGS 會執行該模式的 AI。排名和結算包含實際入場的所有參與者。
- `randomCpuCharacters` 開啟時：兩隊 NPC 共用角色池，優先分配有該模式專用 AI 的角色，同一房間不重複。
- `randomCpuCharacters` 關閉時：依 `cpuCharaIds` 的順序加入。
- 容納人數：四種團隊模式最多 12 位參戰者，Last Hero 最多 6 位，每位參戰者各自一隊。
- 從原生規則選單換規則，會清空 NPC 和場地預設。

## 隊伍與觀戰

- 房主可以在「チーム編集」把真人或 NPC 移到另一隊或「観戦」，也可以交換不同隊的成員，兩端會同步。
- 開戰條件：每隊至少一位參戰者，兩隊人數最多相差一位。
- 開始流程：客端先按「準備完了にする」，房主再按開始。
- 觀戰席上的 NPC 只留在房間名單，不會參戰。
- 觀戰者走原生觀戰流程；沒有參戰隊伍的觀戰者，結算會以中立隊伍處理。

## 房內對戰設定

用 `--npc-room-button` 建置的客戶端，在自訂房「現在のルール」區塊會出現「対戦設定」。

房主可以設定：
- 模式、地圖
- 時限：既定，或 1 至 5 分鐘
- 場地預設
- NPC 人數

房客打開同一頁，只能查看目前的設定。

| 選項 | 說明 |
|---|---|
| 「適用する」 | 寫入這個房間，從下一局開始生效。開戰分配鎖定後只能查看 |
| 「とじる」 | 放棄還沒套用的編輯 |
| 「既定値に戻す」 | 表單回到預設規則和時間、標準場地、0 個 NPC，再按「適用する」才會生效 |
| 「宝箱の再出現が早い」 | 地圖既有的中立技能寶箱，刷新間隔減半 |
| 「モンスター少なめ」 | 減少野怪數量，保留種類和波次 |

- 團隊生存模式指定時限時，準備階段和復活截止會依時限調整。
- 只有該規則有對應的場地資料時，選單才會出現「宝箱の再出現が早い」「モンスター少なめ」。
- 完賽回到同一個房間時，設定保留；新開的房間用預設值。
- 服務重啟會清除記憶體裡的房間和設定。

## 實驗環境（尚未自動化）

用兩台模擬器、原生 DGS 測對戰的腳本，放在 `client/native_re/lab/`：
- `python client/native_re/install_lab.py` 只做檢查。
- 加上 `--write`，會把腳本複製到 `work/guest-re/`，並套用結算修正（`bootstrap_patch.py`）。

這套環境需要事先準備：
- 兩台模擬器，各裝一個測試用客戶端，套件名用 `FESTI_LIVE_CLIENT_PACKAGE` 指定。
- DGS 伺服器套件：在它的沙箱裡產生私鑰，再用本機 CA 簽發葉憑證。
- `work/guest-re/live-re-run/session.json`。

這些準備步驟目前沒有腳本，也還沒寫成能從零重現的流程。腳本裡的 ADB 序號是 MuMu 的預設值，伺服器位址讀 `local_settings`（`guest_host`）。

對戰憑證要對得上，否則開戰後兩邊都會顯示連線中斷：
- 測試用客戶端的 `--dtls-ca`，要用簽發 DGS 葉憑證的那個 CA（私鑰在手上的那一個）。
- DGS 葉憑證只簽 3 天。過期後用 `test-dgs-guest-loopback.py` 的 `provision_device_certificate` 重簽，沙箱裡已有的私鑰會沿用。
- 實驗大廳兩個埠都開裝置轉接，存檔依登入 token 決定，所以可以直接用一般的 Guest RE（`re.fest.guest`）測試。

## 測試

```powershell
python run_tests.py lobby
```

會檢查原生名單、結果身分、重連、NPC 配置和房內設定，不需要模擬器。
