# FestibattleRE

フェスバ+（Festibattle）官方服務於 2026-11-11 結束後的私人保存專案。在本機重建遊戲 API、存檔與自訂房大廳，讓既有 Android 客戶端在 MuMu 模擬器上離線遊玩，並支援兩位真人與 NPC 的區網對戰。

僅供私人保存與研究，不對外發佈遊戲資料。

## 需求

- Windows、Python 3.12，需安裝 `msgpack`
- MuMu Player（含 ADB），以及已安裝的 RE 客戶端
- 本機遊戲資料，放在 `data/`（見 [data/README.md](data/README.md)）
- 選用：儀表板的購買掛鉤需要 `work/scratch_frida/venv16`（frida 16.7.19）

## 第一次設定

1. 依 [data/README.md](data/README.md) 放入遊戲資料與擷取回應。
2. 將 `server/account.example.json` 複製為 `server/account.local.json`，填入封存的帳號身分。沒有這個檔案時，伺服器會改用佔位身分啟動。
3. 確認 `server/certs/` 已放好本機憑證；Guest 至少需要 `prizm_lan.crt`。

`account.local.json`、`certs/`、存檔與 log 都只留在本機，不會進入 Git。

## 啟動

```powershell
.\start.bat
```

啟動器會開啟共用房間服務與儀表板（http://127.0.0.1:8090/）。加上 `game` 參數會一併重新啟動 MuMu 裡的遊戲：

```powershell
.\start.bat game
```

可用環境變數 `DGS_ADB`、`DGS_SERIAL`、`FESTIBATTLE_LAN_HOST` 覆寫 ADB 路徑、裝置序號和區網位址（預設 `192.168.1.114`）。服務使用的連接埠：Main `443`、`7888`；Guest `4445`、`17888`；頭像 `4480`；儀表板 `8090`。

## 目錄

| 目錄 | 內容 | Git |
|---|---|---|
| `server/` | 遊戲 API 模擬伺服器、存檔槽與儀表板、轉蛋、自訂對戰規則 | 原始碼 |
| `lobby/` | 區網共用房間、Prizm 大廳、DNS、原生對戰名單與房間設定 | 原始碼 |
| `client/` | 客戶端修補：Guest RE 與測試客戶端 APK 建置（`guest_re/`）、原生 DGS 建置與實驗腳本（`native_re/`）、購買掛鉤、資料包與 AI 修補 | 原始碼 |
| `research/` | 逆向分析用的 probe、Frida hook、反組譯工具、早期擷取腳本、Unity co-op 原型 | 原始碼 |
| `docs/` | 操作說明；`docs/history/` 是過去的交接與架構紀錄 | 文件 |
| `data/` | 遊戲資產、快取種子、擷取回應、原始 APK、反組譯輸出 | 只在本機 |
| `work/` | APK 建置產物、實驗執行副本（`work/guest-re/`）、暫存 | 只在本機 |
| `work_report/` | 每日工作紀錄 | 只在本機 |

## 測試

```powershell
python run_tests.py
```

依序執行 `server`、`lobby`、`client`、`research` 的單元測試；也可只指定其中幾個，例如 `python run_tests.py lobby`。

## 文件

- [區網房間與啟動](docs/local-room-lobby.md)
- [原生 RE 多人對戰（兩台 MuMu 與原生 DGS）](docs/native-re-multiplayer.md)
- [區網存取與 DNS](docs/lan-access.md)
- [Guest RE 客戶端](docs/guest-re-prototype.md)
- [過去的交接與架構紀錄](docs/history/)
