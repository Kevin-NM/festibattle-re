# AGENTS.md

在這個 repo 工作的 AI 代理（Codex、Claude Code、Antigravity 等）的工作說明。
- 專案介紹：[README.md](README.md)
- clone 後缺少的本機檔案：[docs/local-files.md](docs/local-files.md)

如果根目錄有 `AGENTS.local.md`（不進 Git），也要讀。那是這台機器的環境和擁有者偏好，兩者衝突時以它為準。

## 專案一句話

フェスバ+（Festibattle）2026-11-11 停服後的私人保存專案：
- 本機重建的遊戲 API（`server/`）和共用房間服務（`lobby/`）
- 修補過的 Android 客戶端 Guest RE（`client/guest_re/`，套件名 `re.fest.guest`）
- 繁體中文譯文（`i18n/zh-TW/`）

只支援客戶端 2.12.2。

## 語言與文件

- 程式碼註解、docstring、commit message 用英文。
- 文件（`docs/`、各 README）用繁體中文，風格要跟現有文件一致：短句，先寫結論，指令放進 code block。
- 根目錄 README 只做介紹；操作細節放 `docs/`，Linux 主機部署放 `deploy/seedbox/README.md`。
- 文件是寫給任何 clone 的人看的：不要寫進某台機器的位址、主機名稱、帳號或個人狀態。

## 絕對不能提交的東西

`.gitignore` 是白名單。新增根目錄檔案或新資料夾時，要在 `.gitignore` 明確開放，並確認內容。

以下都不能提交：
- 遊戲資料（`data/`）、APK、建置產物（`work/`）
- 憑證與私鑰（`server/certs/`）
- 帳號身分、存檔、本機設定（`server/*.json`），以及 `*.local.*` 檔
- 實際的 IP、主機名稱、雲端帳號 ID、任何人的姓名或 Email
- 密碼和金鑰：簽章密碼只從環境變數 `GUEST_RE_KS_PASS` 讀；Dashboard 密碼和 R2 金鑰存在 `server/settings.local.json`（`local_settings.py` 印出時會遮蔽）。不要印出或寫進文件。

不要代替人輸入密碼、API 金鑰或付款資料；需要時，請對方自己貼進隱藏輸入（例如 `getpass`）。

## Git

- 用 Conventional Commits，例如 `feat(guest): …`、`fix(server): …`、`docs: …`。
- 一個 commit 只做一件事。只 stage 要提交的檔案，提交前先看過 staged diff。
- 不 force-push、不改寫歷史。推送失敗就停下來回報。
- `.sh` 檔固定用 LF（見 `.gitattributes`）。

## 測試

```powershell
python run_tests.py            # 全部（server、lobby、client、research、i18n）
python run_tests.py server     # 只跑一區
```

- 缺少本機資料的測試會 skipped（`server/local_data.py`）。資料齊全時，應該全部通過、0 skipped。
- 確認最後一行是 `All suites passed.`，不要用 `| tail` 之類的方式蓋掉失敗的結束碼。
- 模組彼此用同層的裸名稱 import（例如 `import game_language`），所以各區要在自己的資料夾跑；`run_tests.py` 已經處理好。
- 改 Dashboard 文字時，`server/dashboard_page.html` 裡 `i18n` 的兩種語言鍵要一致（`test_dashboard_i18n.py` 會檢查）。

## 架構要點

| 檔案 | 作用 |
|---|---|
| `server/bootstrap_server.py` | 遊戲 API 主體（`H` handler、`response_for`），大多數功能從這裡接 |
| `server/savedata_lib.py`、`account_lib.py` | 存檔槽、登入、引き継ぎコード |
| `server/game_language.py`、`ui_text.py`、`asset_text.py`、`text_dictionary.py` | 中文主資料、UI 文字包、劇情資產、整句字典 |
| `server/fixed_overrides.py` | 送出前修改主資料，對所有語言生效；改了輸出就要遞增 `VERSION` |
| `server/chara_missions.py` | 依存檔產生英雄任務（只能看） |
| `server/savedata_server.py` + `dashboard_page.html` | 儀表板；設了 `dashboard_password` 就要用 HTTP Basic 登入 |
| `server/local_settings.py` | 本機設定，讀取順序：環境變數 → `settings.local.json` → 預設值 |
| `lobby/lan_room_server.py` | 共用房間服務。PC 模式同時服務 Main 和 Guest；`--standalone` 只服務 Guest，每種語言一個埠 |
| `lobby/local_room_lobby.py` | 房間、房碼、NPC、對戰設定 |
| `client/guest_re/build.py` | 從原版 APK 建 Guest RE：修補 `libil2cpp`、metadata、Java 啟動器、中文字型 |
| `client/guest_re/one_apk.py` | 單一 APK；資產包從 `/re/asset-url` 取得限時網址再下載 |
| `client/guest_re/GuestSettingsActivity.java` | 啟動器：伺服器位址、語言、資產準備、裝置轉接 |
| `client/guest_re/guest_network.c` | 原生連線導向，只接受私有位址、Tailscale `100.64/10`、`127/8` |
| `deploy/seedbox/` | Linux 主機用的 `festi.sh`（setup／start／stop／status）、`upload.bat`、`r2_keys.py` |

已經確定的限制，不用再重查：
- **對戰需要原生 DGS，只能在 Android 上跑**：Linux 主機不能開戰。
- **合作英雄 3D 頭像的初始構圖**：由原生 `UGCChara.RepositionCamera` 依模型計算，主資料裡沒有可以調的欄位。
- **Tailscale userspace 模式下，所有連線的來源都是 127.0.0.1**：standalone 模式靠啟動器的裝置轉接分辨手機。轉接是 `GuestRelay`，每條連線先送 `FESTI-DEVICE <64hex>\r\n` 前導行。
- **伺服器啟動時會在背景準備各語言的文字**：慢的主機要十幾秒，這段時間內的第一次連線會比較慢。

## 常用操作

- **PC 主機**：執行 `start.bat`，見 [docs/setup.md](docs/setup.md)。
- **Guest RE 建置**：見 [docs/guest-re-prototype.md](docs/guest-re-prototype.md)。三個憑證參數（`--web-ca`、`--dtls-ca`、`--prizm-cert`）都要對上伺服器的憑證。只要 APK 簽章不變，玩家就能直接覆蓋安裝。
- **Linux 主機**：見 [deploy/seedbox/README.md](deploy/seedbox/README.md)。`upload.bat` 不加 `code` 時，會連主機上的存檔一起覆蓋。

## Windows 環境的坑

- Bash heredoc 會破壞反斜線（`\n`、`\r\n`、Windows 路徑）。內容有反斜線時，改用編輯工具或 Python 腳本。
- Git Bash 的 `/tmp` 和 Python 看到的 `/tmp` 不是同一個地方。暫存檔放在 `work/` 底下。

## 工作紀錄

- 本機進度寫在 `work_report/YYYY-MM-DD.md`，不提交。
- 要讓之後的人知道的長期資訊，寫進 `docs/`。
