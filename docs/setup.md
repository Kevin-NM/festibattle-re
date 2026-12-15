# PC 主機設定與啟動

在 Windows PC 上用 MuMu 當主機：Main 模擬器是主機玩家，手機和第二台 MuMu 用 Guest RE 連進來。只開大廳、不對戰的 Linux 主機見 [deploy/seedbox/README.md](../deploy/seedbox/README.md)。

## 需求

- Windows、Python 3.12（`msgpack`、`UnityPy`；產生憑證的 `server/make_prizm_cert.py` 另外需要 `cryptography`）。
- MuMu Player（含 ADB），以及已安裝的 RE 客戶端。
- 本機遊戲資料，放在 `data/`（見 [data/README.md](../data/README.md)）。
- 建置 Guest RE 另外需要：JDK 17、Android SDK Build Tools、LLVM，見 [docs/guest-re-prototype.md](guest-re-prototype.md)。
- 選用：儀表板的購買掛鉤需要 frida 16.7.19 的 Python 環境（`frida_python` 設定）。

## 第一次設定

每個檔案的來源與產生方式見 [local-files.md](local-files.md)。

1. 依 [data/README.md](../data/README.md) 放入遊戲資料與擷取回應。
2. 封存的帳號身分：把 `server/account.example.json` 複製成 `server/account.local.json` 再填入。沒有這個檔案時，伺服器會用佔位身分啟動。
3. 本機憑證放在 `server/certs/`。Guest 至少需要房間服務憑證 `prizm_guest.crt`，用 `server/make_prizm_cert.py` 產生。
4. 把 `server/settings.example.json` 複製成 `server/settings.local.json`，至少填 `guest_host`（這台電腦的區網位址），其他項目和預設相同就刪掉。沒有 `guest_host` 時，`start.bat` 會停下來提示。

### 本機設定

start.bat、遊戲伺服器、儀表板和購買掛鉤都讀同一份設定（`server/local_settings.py`）。
- 讀取順序：環境變數 → `server/settings.local.json` → 預設值。
- 執行 `python server/local_settings.py` 可以看到目前的值和來源；密碼類設定只會顯示「(set)」。

| 項目 | 環境變數 | 預設 |
|---|---|---|
| `adb` | `DGS_ADB` | MuMu 內建的 `adb.exe` |
| `main_serial` | `DGS_SERIAL` | `127.0.0.1:16416` |
| `guest_serial` | `DGS_GUEST_SERIAL` | `127.0.0.1:16384` |
| `guest_host` | `DGS_GUEST_HOST` | 無，**必填**：這台電腦的區網位址，例如 `192.168.1.20` |
| `frida_python` | `DGS_FRIDA_PY` | `work/scratch_frida/venv16/Scripts/python.exe` |
| `dashboard_password` | `DGS_DASHBOARD_PASSWORD` | 未設定（儀表板只接受本機連線） |
| `guest_asset_base`、`guest_asset_key_id`、`guest_asset_secret` | — | 未設定（單一 APK 的資料下載位置與 R2 金鑰） |

舊名稱 `FESTIB_ADB`、`FESTIB_SERIAL`、`FESTIBATTLE_LAN_HOST` 仍然有效；新舊名稱同時設定時，以新名稱為準。

## 啟動

```powershell
.\start.bat
```

會開啟共用房間服務和儀表板（http://127.0.0.1:8090/）。
- 加上 `game` 參數，會一併重新啟動 MuMu 裡的遊戲：`.\start.bat game`。
- 使用的連接埠：Main `443`、`7888`；Guest `4445`、`17888`；頭像 `4480`；儀表板 `8090`。
- 伺服器啟動後會先在背景準備好各語言的文字。在慢的主機上，中文要十幾秒才準備好。

儀表板右上角可以切換繁體中文和日本語。頁面文字在 `server/dashboard_page.html` 的 `i18n` 區塊，兩種語言的鍵必須一致（`server/test_dashboard_i18n.py` 會檢查）。

### 帳號與登入

伺服器依遊戲登入後拿到的 token 決定用哪個存檔。還沒登入過的裝置，在標題畫面有兩條路：

- **新帳號**：點畫面開始，同意規約，伺服器就會建立一個「新帳號」存檔。
- **既有存檔**：
  1. 在儀表板的存檔卡片按「引き継ぎコード → 発行」。
  2. 到裝置標題畫面，按右下「≡ → データ連携 → 引継ぎコードで連携」，輸入番号和パスワード。
  3. 代碼只能用一次，存檔會從原本的裝置移到新裝置。

MuMu 上的 Main 用儀表板目前選擇的存檔。登入紀錄和引き継ぎコード存在 `server/accounts.json`（不進 Git）。

連 seedbox 時，所有連線看起來都來自同一個位址；PC 上的兩台 MuMu 也共用一個位址。所以 Guest RE 啟動器會開一個本機轉接，在每條連線前送出這台裝置的隨機金鑰，伺服器靠它分辨裝置，自訂房的 NPC 按鈕才找得到你的存檔（見 [docs/local-room-lobby.md](local-room-lobby.md)）。PC 主機和 seedbox 都會開啟轉接。

### 遊戲文字語言

日文是原文。選繁體中文的裝置，會收到伺服器套用譯文的主資料、UI 文字包、劇情和錯誤訊息。
- Main：在儀表板「遊戲文字」切換。
- Guest RE：在啟動器選擇。

譯文放在 `i18n/zh-TW/`。格式、匯入工具和字型修補見 [docs/i18n.md](i18n.md)。

### 伺服器端的資料修改

`server/fixed_overrides.py` 會修改送出的主資料，日文和中文都套用。目前只開放 12 位合作英雄當頭像的 3D 模型。英雄任務由 `server/chara_missions.py` 依存檔產生。
