# 自建雙人對戰

這版使用原創的雙人同步關卡。兩位玩家進入同一間房後，各自移動到同色平台，一起維持兩秒即可過關。伺服器決定出生位置、移動、時間與結果。Unity 客戶端提交方向輸入並呈現伺服器回傳的場況。

## 啟動

1. 從專案根目錄執行 `python research/unity-coop-prototype/server.py`。預設位址是 `http://127.0.0.1:17891`。
2. 用 Unity `6000.3.27f1` 開啟 `research/unity-coop-prototype/unity`，進入 `Assets/Arena.unity` 後按 Play。桌面版也可用 Unity 的 `Lan Co-op > Build Windows Player` 選單打包。
3. 第一端選 **Create room**，第二端填入房碼並選 **Join**。用方向鍵或 WASD 移動。

兩台電腦在同一個區網時，以 `python research/unity-coop-prototype/server.py --bind 0.0.0.0` 啟動，並在兩端填伺服器電腦的區網位址，例如 `http://192.168.1.114:17891`。這版的 HTTP 介面供信任的本機與區網環境使用。

## 場次與同步

- 使用 Python 標準函式庫執行專用伺服器，沿用工作區的 Python 後端環境。新 Unity 測試客戶端使用 `UnityWebRequest` 直連，執行期間無須外部配對、Relay 或官方服務。
- `server.py` 的 `TICK_RATE` 為每秒 20。`LanCoopClient` 約每秒 10 次提交含序號的方向並接收場況。位置、倒數與過關判定皆來自伺服器。
- `POST /v1/rooms` 建房。`POST /v1/rooms/{code}/join` 加入。`POST /v1/rooms/{code}/state` 交換輸入與場況。`POST /v1/rooms/{code}/leave` 離開並結束該房。
- 每個客戶端使用獨立的隨機房間權杖。房碼用於找到房間，只有已入房的權杖能操作自己的角色。斷開連線後，伺服器會停止套用逾時輸入。
- 工作區內的既有 RE Android 客戶端仍無法直接使用這個介面。這版可用新 Unity 客戶端驗證建房、同場、移動與結算。
