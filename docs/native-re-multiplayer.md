# RE Android 原生雙人對戰實測

這份流程使用既有 RE Android 遊戲、原生 DGS 和兩台 MuMu。它依賴本機保留的遊戲資料、`dgs/`、擷取回覆、已安裝旁裝套件及 `work/guest-re/live-re-run/session.json`，不是可由空白 checkout 直接發布的套件。

## 已修正的交接

- 在客戶端完成場景暖機、送出 Prizm 4053 時才分配原生 DGS，並等候真正的 `match-ready`。
- Open Match 票券帶本次 UTC `create_time`，避免載入期間被判定逾時。建立與確認補位使用原生請求的內容和對應 ID。
- 配對中只發布實際入場、尚未分隊的玩家。原生 `finish-matching` 後才發布最終隊伍；過早回傳 `team` 會讓客戶端一直等待暖機。
- Android 原生場景和中繼資料使用數字 IPv4 迴路位址。ADB 通道為兩個實際客戶端各保留一個 UDP socket，重啟時可重新接上 Windows。
- 原生完賽回報原子保存為 MessagePack，檢查場次及兩位玩家身分，再按已驗證登入者產生個別結算。
- Prizm 交接期間保留房間參與者及隊伍，完賽後提供新的單次重連票券並處理 `JoinCustomMatchAfterBattle`（4006）。保留期 15 分鐘，明確離房仍會清除房間。

`tools/native_match_protocol.py` 處理名單階段與結果身分檢查；`tools/local_room_lobby.py` 處理重連。`tools/native_re/lab/` 保留實際測試的隔離服務與 Android 探針原始碼。`bootstrap_patch.py` 只保存本機 bootstrap 的結算修正，避免把整個含本機帳密的檔案加入 Git。

## 憑證

`tools/guest_re/build.py --dtls-ca <public-ca.crt>` 可替換這個已知版本中兩個相同的內嵌 DTLS CA 槽位，維持 metadata 長度。輸入必須為 CA 公開憑證，正規化後長度必須符合 1284 bytes；不適用於任意版本。未指定參數時保持原行為。

已安裝測試客戶端的 metadata 與此函式產出的內容逐位元組相同。伺服器私鑰在 Android 應用程式沙箱內產生，Windows 只接收公開金鑰並回傳簽發的公開憑證。CA 私鑰、APK、存檔和擷取資料均留在忽略路徑。

## 目前本機環境

| 用途 | 裝置／位置 |
| --- | --- |
| Main 客戶端 | `emulator-5556`、日文按鈕測試版 `re.fest.tst05` |
| Guest 客戶端 | `emulator-5554`、日文按鈕測試版 `re.fest.tst05` |
| 原生 DGS | Guest 的 `re.fest.dgs11`，虛擬顯示器 |
| 測試 HTTPS | `192.168.1.114:4446`、`:4447` |
| 測試 Prizm | `:17889`、`:17890` |
| 對戰通道 | Windows UDP `17910` → ADB TCP `17912` → Android UDP `7979` |
| 隔離存檔 | `work/guest-re/lan-battle-client-state/` |

新房預設為 Cannon Escort、0 個 NPC。房主在房間名單下方按「NPC追加」，每次把一個 NPC 放進 Team A 或 Team B 的空位。主客端都會在原生房間名單看到 `NPC 1` 等名稱及更新後的「メンバー」人數。按同一顆按鈕右側的箭頭切換為「一括追加」，再按主區補滿空位。滿編時主區顯示「NPC解除」。房主也可長按主區清除目前的 NPC。按鈕使用房間原生的日文字型與「チーム編集」的字級。

NPC 的房間身分由伺服器產生，無需註冊或登入。開戰配置沿用房間內的 NPC 與隊伍，原生 DGS 執行該模式的 AI，排名和結算包含實際入場的參與者。完賽回房會載入同一份房間名單。

房間沿用 `randomCpuCharacters` 設定。開啟時，兩隊的 NPC 共用角色池，優先隨機分配有 Cannon Escort 專用 AI 的角色，再從其他角色補足。同一房間的 NPC 角色不重複，已入座的角色會保留。關閉時依 `cpuCharaIds` 順序加入，清單用完時從頭接續。房間右側頭像與對戰都使用 NPC 入座時分配的角色。

NPC 按鈕固定在「チーム編集」左側，同一列的兩顆按鈕由 Unity 一起繪製、捲動及裁切。從按鈕上開始向上或向下拖動也能捲動名單。

房主可在「チーム編集」移動真人或 NPC 到另一隊或「観戦」，也可交換不同隊的成員。兩端會同步更新，NPC 移動時保留原有的名稱及角色。雙人參戰時兩隊皆須有人，隊伍人數最多相差一個。兩位真人都在「観戦」時，按「一括追加」補滿兩隊各六位 NPC，客端按「準備完了にする」後由房主開戰。觀戰席上的 NPC 只留在房間名單。

全 NPC 對局仍以 Open Match 票券配置原生 DGS。票券中的參賽玩家清單為空，DGS 透過原生 NPC 入場流程建立 12 位參賽者。兩台客戶端使用觀戰專用的連線、名單與結算 API，讀取同一場 DGS 結算。觀戰帳號保留原房的重連資格。

兩台客戶端需安裝以 `--npc-room-button` 建置的新版 ARM64 拆分。觀戰時由原生觀戰流程處理轉場，結算會以中立隊伍處理沒有參戰隊伍的觀戰者。兩端從結算選「ホーム」並確認，即可回到同一個私人房。

此控制位於 Cannon Escort 的 Astra Island 規則。「一括追加」會補滿 Team A 和 Team B 目前的參戰空位。兩位真人都參戰時可補 10 個 NPC，一位真人觀戰時可補 11 個，兩位都觀戰時可補 12 個。既有觀戰席成員會保留。規則選單沿用原有的 5 個分類、19 張不同地圖與 49 個規則項目。換規則會把 NPC 數量歸零。一般測試預設對戰 300 秒，可設定 `FESTI_LIVE_GAME_SECONDS=60` 驗收結算。

## 恢復已準備的測試環境

先啟動兩台 MuMu 並停止上一個隔離 Windows 服務。以下命令從專案根目錄執行，需保有公開憑證和前述本機資料。

```powershell
python tools/native_re/install_lab.py
python tools/native_re/install_lab.py --write
$env:FESTI_LIVE_CLIENT_PACKAGE = 're.fest.tst05'
python work/guest-re/prepare-live-round.py
python -u work/guest-re/launch-live-re-test.py
```

第一個命令只檢查，第二個還原受版本控制的實測腳本並套用本機結算修正。`prepare-live-round.py` 會使用已建置的 `work/guest-re/live-re-run/bridge.jar` 檢查或恢復虛擬顯示器與 ADB 轉送，再啟動 DGS 等待對局分配。若 Java fixture 改動，先以 Android 35 jar 編譯 `DgsLoopbackProbe.java`、`DgsDtlsProbe.java`，再以既有 D8 產生 `work/guest-re/live-re-run/dgs/probe.jar`。 `restart-live-re-dgs.py` 會推送建置好的 jar。

用 `tools/native_re/build_dgs_room_size.py --npc-spectators` 搭配 `work/guest-re/server-scene-smoke-live/` 的五個數字迴路版 DGS 拆分檔建置隔離版 `re.fest.dgs11`。安裝後在該套件沙箱產生伺服器私鑰，用同一張本機 CA 簽發公開葉憑證，再於 `session.json` 設定 `"server_package": "re.fest.dgs11"`。每局開始前，大廳將本場配置寫入 DGS 的 app 私有目錄。單數參賽者的對局保留一個空席，客戶端由當局的隔離分配資料讀取同一人數。全 NPC 對局使用專屬值，讓原生暖機在零真人參賽時仍呼叫 NPC 入場。安裝在兩台 MuMu 的客戶端仍使用 `re.fest.tst05`。

兩端測試設定分別連到 4446、4447，進入私人房，一端建立、另一端輸入房碼，客端準備後房主開始。完賽後在結果頁選「ホーム」並確認返回房間，兩端都確認後會準備下一場的 DGS。客端若遇到旁裝版的商店連線提示，關閉後便可進入原房。建置新 APK 時可在 `tools/guest_re/build.py` 加上 `--npc-room-button` 啟用房間畫面接點。按鈕的房間狀態與權限由隔離大廳提供。

正式 APK 的私人房地圖清單由連線的大廳回傳。發版前，用正式大廳和候選 APK 核對「ルール選択」的各分類，並以共用 LAN 整合測試核對完整清單。

## 驗證與證據

```powershell
python -m unittest discover -s tools -p 'test_native*.py' -v
python -m unittest discover -s tools -p test_room_reconnect.py -v
python -m unittest discover -s tools -p test_shared_lan_room.py -v
python -m unittest discover -s tools -p test_guest_asset_splits.py -v
python -m unittest discover -s dgs -p 'test_*.py' -v
```

原生雙機開戰、同倒數、雙向移動與復活已實測。房間 `585114` 的五分鐘開戰錄影為本機 `work/guest-re/live-re-run/main-five-minute-start.mp4`、`guest-five-minute-start.mp4`。房間 `408635` 確認兩份原生結算成功，但暴露完賽重連缺口；後續房間 `808075` 用於驗收重連修正。詳細結果與影片路徑另記於本機 `work_report/2026-12-01.md`。

2026-12-02 實測中，房間 `898611` 完成 0 NPC 對局與原生結算。房間 `093084` 完成兩位真人加兩個 NPC 的對局，比分 30 比 32。原生結果記錄兩個 NPC 都有移動、攻擊與修理戰車。主客端顯示各自的勝負與同一份四人排名，並回到原房。房間 `519675` 驗證從含 NPC 的對局回房，再開一場零 NPC 對局並完賽。交接前的測試歷程保存在本機 `docs/HANDOFF_RE_MULTIPLAYER_2026-12-02.md`。

日文按鈕最終版在房間 `242456` 先逐隻加入 1 個 NPC，以 2 對 1 完賽，再從同一房一鍵補滿 10 個 NPC，以 6 對 6 完賽。兩場都無斷線，兩端均收到各自的原生結算。原生名單與結算、兩端畫面和完整地圖清單的檢查記錄在本機 `work_report/2026-12-02.md`。
