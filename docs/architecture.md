# 架構：原本的服務和本專案怎麼取代

這份說明遊戲原本連到哪些服務、本專案用什麼取代，以及要讓客戶端接受這些替代服務，客戶端得改哪些地方。結論來自 IL2CPP dump、`libil2cpp.so` 的靜態分析，以及停服前擷取的封包。

## 原本的服務

| 服務 | 協定 | 作用 |
|---|---|---|
| API（`api.gvg.colopl.jp`） | HTTPS，內容是 MessagePack | 登入、存檔、主資料、轉蛋、商店、配對 |
| 資產（`asset`、`image`、`app.gvg.colopl.jp`） | HTTPS | 資產包、圖片、遊戲內網頁 |
| Prizm | TCP 7888（可靠）＋ UDP 7943（不可靠），TLS | 自訂房大廳：房碼、組隊、規則、準備狀態。它只依 PlayerId 轉送不透明訊息，不懂對戰內容 |
| DGS（對戰伺服器） | UDP，DTLS | 權威的對戰模擬，原本由 Agones 管理 |
| Open Match | API 內 | 配對票券，最後回傳 DGS 的位址（`match/dgs-info`） |

DGS 的程式（Unity DOTS 的 server world）其實編譯在客戶端自己的 `libil2cpp.so` 裡，單人練習就是在同一個程序內跑它。所以只要讓同一個二進位以伺服器身分啟動，就能重建對戰。

## 本專案的對應

| 原本 | 取代 | 位置 |
|---|---|---|
| API | 以停服前擷取的回應為底，加上存檔狀態，重新產生回應 | `server/bootstrap_server.py` 等 |
| 資產 | 伺服器提供 `data/assets/` 的資產。客戶端只讀本機快取，Main 用 adb 複製進去，Guest RE 由啟動器下載 | `server/ui_text.py`、`client/guest_re/GuestAssets.java` |
| Prizm | 相容 Prizm 的 TLS 大廳 | `lobby/lan_room_server.py`、`lobby/local_room_lobby.py` |
| DGS | 把客戶端二進位另外打包成伺服器套件（`re.fest.dgs*`），在 Android 模擬器上執行 | `client/native_re/` |
| Open Match | 大廳在開戰時分配 DGS、產生票券與名單 | `lobby/native_match_protocol.py` |

DGS 只能在 Android（ARM 或模擬器）上執行，所以要開戰，主機必須能跑 Android 模擬器。只有大廳的 Linux 主機（`--standalone`）不能開戰。

## 讓客戶端信任替代服務

客戶端有兩套信任機制：

1. **API 和網頁**：用 Android 的系統信任庫（BestHTTP、WebView）。
2. **對戰 DTLS 和 Prizm**：用 `global-metadata.dat` 裡內嵌的 CA，以及憑證指紋。

兩種客戶端的處理方式不同：

- **Main**（MuMu 上的原版客戶端）：
  - 在 root 模擬器上把本機 CA 裝進系統信任庫。
  - 把遊戲網域導到本機伺服器（模擬器的 `10.0.2.2`）。
  - 對戰用的 DTLS CA 要換掉。
- **Guest RE**（`client/guest_re/build.py` 重新打包的獨立套件 `re.fest.guest`）：
  - `--web-ca`：啟動器和 WebView 信任本機 CA。
  - `--dtls-ca`：替換內嵌的 DTLS CA。
  - `--prizm-cert`：寫入房間服務的憑證指紋。
  - `guest_network.c` 把遊戲的連線導向啟動器裡填的伺服器位址。只接受私有位址、Tailscale `100.64.0.0/10` 和 `127.0.0.0/8`。
  - 改用本機計費（`OfflineHelper.java`），不經 Google Play。

各憑證的產生方式見 [local-files.md](local-files.md)。

## 同一台伺服器服務多台裝置

- **PC 模式**：Main 從模擬器的迴路位址連入，Guest 依來源 IP 和儀表板綁定的存檔區分。同一台 PC 上的兩台 MuMu 共用一個來源位址，所以 Guest 埠也開啟裝置轉接（見下一項），NPC 按鈕的背景登入才能對到各自的存檔；語言仍依來源位址記住。
- **standalone 模式**：經 Tailscale userspace 轉進來的連線都是 `127.0.0.1`，無法靠位址區分，所以分成兩件事處理：
  - **語言**：每種語言各開一個 HTTPS 埠。
  - **裝置**：Guest RE 啟動器在手機上開一個本機轉接（`GuestRelay.java`），每條連線在 TLS 之前先送 `FESTI-DEVICE <金鑰>` 前導行，伺服器靠它記住每台裝置的存檔。

## 文字語言

日文是原文，磁碟上的資料不會被改。伺服器送出時，依裝置選的語言套用譯文：主資料、UI 文字包、劇情資產、錯誤訊息、整句字典。客戶端內建的字型和畫面文字，在建置時修補。詳見 [i18n.md](i18n.md)。
