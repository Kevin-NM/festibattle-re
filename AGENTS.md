# AGENTS.md

給接手這個 repo 的 AI 代理（Codex、Claude Code、Antigravity 等）的工作說明。專案介紹見 [README.md](README.md)；clone 後缺少的本機檔案見 [docs/local-files.md](docs/local-files.md)。

## 專案一句話

フェスバ+（Festibattle）2026-11-11 停服後的私人保存專案。內容包括：
- 本機重建的遊戲 API（`server/`）和共用房間服務（`lobby/`）。
- 修補過的 Android 客戶端 Guest RE（`client/guest_re/`，套件名 `re.fest.guest`）。
- 繁體中文譯文（`i18n/zh-TW/`）。

只支援客戶端 2.12.2。

## 溝通與文件

- 用**繁體中文**回覆，簡潔直接。程式碼註解、docstring、commit message 用英文。
- 文件（`docs/`、各 README）用繁體中文，風格跟現有文件一致：短句，先寫結論，指令放進 code block。
- 根目錄 README 只做介紹。操作細節寫進 `docs/`，Linux 主機部署寫進 `deploy/seedbox/README.md`。
- 使用者可能沒有技術背景，向他們說明時，少用術語，講清楚「能不能用、要做什麼」。

## 絕對不能做的事

- **不提交私人資料**：
  - 遊戲資料（`data/`）、APK、憑證與私鑰（`server/certs/`）。
  - 帳號、存檔、設定（`server/*.json`）、`work/`、`work_report/`。
  - 實際的 Tailscale／公網位址、主機名稱、雲端帳號 ID、使用者的姓名或 Email。
  - `.gitignore` 是白名單。新增根目錄檔案或新資料夾時，要在 `.gitignore` 明確開放，並確認內容。
- **不印出、不提交密碼和金鑰**：
  - Guest RE 簽章密碼只從環境變數 `GUEST_RE_KS_PASS` 讀取，密碼檔在 `work/guest-re/`，不讀出內容。
  - Dashboard 密碼、R2 金鑰存在 `settings.local.json`，`local_settings.py` 印出時遮蔽。
- **不代替使用者輸入密碼、API 金鑰、付款資料**：需要時，請使用者自己貼進隱藏輸入（例如 `getpass`）。
- **不提交 `docs/history/HANDOFF_RE_MULTIPLAYER_2026-12-02.md`**：使用者指定保留為未追蹤檔。
- **Git**：
  - 不 force-push、不改寫歷史、不推到其他 remote。
  - 推送失敗時停下來回報，不自動 pull、rebase。
- **遠端主機（seedbox）**：
  - 不刪除使用者的檔案。
  - 加 crontab 或其他常駐設定前，要先問過。
  - 不要用 `pkill -f`，可能連自己的 SSH 工作階段一起砍掉；用 `festi.sh stop`。
- **雲端**：不建立會收費的資源。

## Git 慣例

- Conventional Commits，例如 `feat(guest): …`、`fix(server): …`、`docs: …`。
- 一個 commit 一件事。只 stage 要提交的檔案，提交前看過 `git status` 和 staged diff。
- 有驗證過的有意義變更，可以直接提交，提交後 `git push`（一般推送）。
- `.sh` 檔固定用 LF（`.gitattributes`）。其他檔案出現的 CRLF 警告不用處理。

## 測試

```powershell
python run_tests.py            # 全部（server、lobby、client、research、i18n）
python run_tests.py server     # 只跑一區
```

- 缺少本機資料的測試會 skipped（`server/local_data.py`）。在使用者的機器上，應該是全部通過、0 skipped。
- 不要用 `| tail` 之類的方式蓋掉失敗的結束碼。要確認最後一行是 `All suites passed.`。
- 每個模組用「同層裸名稱」import（例如 `import game_language`），所以測試要從各區資料夾執行，`run_tests.py` 已經處理。
- 改 Dashboard 文字時，`server/dashboard_page.html` 的 `i18n` 兩種語言的鍵必須一致（`test_dashboard_i18n.py`）。

## 架構要點

| 檔案 | 作用 |
|---|---|
| `server/bootstrap_server.py` | 遊戲 API 主體（`H` handler、`response_for`）。大多數功能從這裡接 |
| `server/savedata_lib.py`、`account_lib.py` | 存檔槽、登入、引き継ぎコード |
| `server/game_language.py`、`ui_text.py`、`asset_text.py`、`text_dictionary.py` | 中文主資料、UI 文字包、劇情資產、整句字典 |
| `server/fixed_overrides.py` | 送出前修改主資料，對所有語言生效。改了輸出要遞增 `VERSION` |
| `server/chara_missions.py` | 依存檔產生英雄任務（只能看） |
| `server/savedata_server.py` + `dashboard_page.html` | 儀表板（8090）；設了 `dashboard_password` 時要用 HTTP Basic 登入 |
| `lobby/lan_room_server.py` | 共用房間服務。PC 模式有 Main、Guest；`--standalone` 是給 seedbox 的 Guest 專用模式，每種語言一個埠 |
| `lobby/local_room_lobby.py` | 房間、房碼、NPC、對戰設定 |
| `client/guest_re/build.py` | 從原版 APK 建 Guest RE：修補 `libil2cpp`、metadata、Java 啟動器、中文字型 |
| `client/guest_re/one_apk.py` | 單一 APK；資產包改成從 `/re/asset-url` 取得限時網址再下載 |
| `client/guest_re/GuestSettingsActivity.java` | 啟動器：位址、語言、資產準備、裝置轉接 |
| `client/guest_re/guest_network.c` | 原生連線導向；只接受私有位址、Tailscale `100.64/10`、`127/8` |
| `deploy/seedbox/` | Linux 主機：`festi.sh`（setup／start／stop／status）、`upload.bat`、`r2_keys.py` |

已經確定的限制（不要再花時間重查）：
- **對戰需要原生 DGS，只能在 Android 上跑**：seedbox 和 Linux 主機不能開戰。Oracle 免費 ARM 主機（東京）試過，沒有容量。
- **合作英雄 3D 頭像的初始構圖**：由原生 `UGCChara.RepositionCamera` 依模型計算，主資料裡沒有可調的欄位。
- **Tailscale userspace 模式下，所有連線的來源都是 127.0.0.1**：standalone 模式靠啟動器的裝置轉接（`GuestRelay`，`FESTI-DEVICE <64hex>\r\n` 前導行）分辨手機。
- **伺服器啟動時會在背景準備各語言的文字**：seedbox 上中文約 13 秒，這段時間內的第一次連線會比較慢。

## 常用操作

- **PC 主機**：`start.bat`（或 `start.bat game`）。
- **模擬器（MuMu）**：
  - 實例 0 是 Guest（`127.0.0.1:16384`），實例 1 是 Main（`127.0.0.1:16416`，root）。
  - 啟動：`MuMuManager.exe control -v <0|1> launch`。
  - 在模擬器上測多點觸控：用 `sendevent` 對觸控裝置送 Type B 事件，不要只靠 `input swipe`。
- **Guest RE 完整建置**（輸出放 `work/guest-re/<新資料夾>`）：

  ```powershell
  python client/guest_re/build.py <原版APK資料夾> <輸出資料夾> --build-tools <BuildTools> --android-jar <android.jar> --webkit-aar <webkit.aar> --keystore <金鑰> --web-ca server/certs/apica.crt --dtls-ca server/certs/guest_dtls_ca.crt --prizm-cert server/certs/prizm_guest.crt --npc-room-button
  ```

  接著視需要執行 `one_apk.py`。
  - 資產索引沒變，就不用重傳 R2。
  - APK 簽章不變，使用者可以直接覆蓋安裝。
- **更新 seedbox**：
  - 只更新程式：`deploy\seedbox\upload.bat <user@host> code`，或用 scp 傳改過的檔案。
  - 然後在主機上依序執行 `sh deploy/seedbox/festi.sh stop` 和 `start`，再看 `run/server.log`。
  - `upload.bat` 不加 `code` 會連存檔一起覆蓋，使用者沒說就不要用。
- **給玩家存檔**：在儀表板發「引き継ぎコード」，或在主機上用 `account_lib.issue_code`。產生的代碼和密碼只告訴使用者，不寫進 repo 或文件。

## Windows 環境的坑

- 主要 shell 是 PowerShell，也可以用 Git Bash。
- **Bash heredoc 會吃掉反斜線**：`\n`、`\r\n`、Windows 路徑會被破壞。含反斜線的內容，用編輯工具或寫成 Python 腳本處理。
- `/tmp` 在 Python 裡不等於 Git Bash 的 `/tmp`。暫存檔用 session 的 scratchpad，或 `work/` 底下的資料夾。

## 工作紀錄

- 有意義的開發變更做完後，更新 `work_report/YYYY-MM-DD.md`（只留本機，不提交）。內容寫目標、改了哪些檔案、決定、實際測試結果、未完成事項、commit hash。
- 開始較大的修改前，先讀最近的 `work_report/`。但以 repo 現況和實際測試結果為準。
- 想讓之後的人知道的長期資訊，寫進 `docs/`，不要只留在 `work_report/`。

## 目前狀態與待辦（2026-12-09）

已完成並在實機驗證：
- 單一 APK 從 R2 下載資產。
- Tailscale 連 seedbox。
- 中文。
- 儀表板密碼登入。
- 引き継ぎコード。
- 頭像編輯器手勢。
- 英雄任務顯示。

還沒在實機驗證：
- 09a 版 APK 的裝置轉接，以及自訂房的 NPC 按鈕。按鈕在 seedbox 只會出現，不能開戰。

待辦（等使用者決定）：
- seedbox 開機自動啟動（crontab，要先徵求同意）。
- Main 模擬器的畫面內建文字要重建 split。
- 英雄任務缺少的系列：每位英雄專屬的第三個戰鬥任務、諾亞的第二組任務。
- 如果使用者要讓朋友自己開伺服器：準備私下傳遞的主機包。內容包含 CA 私鑰，要先向使用者說明風險。
