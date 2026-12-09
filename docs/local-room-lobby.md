# 共用房間服務

`lobby/lan_room_server.py` 在同一個程序裡提供 Main 和 Guest 的 HTTPS 入口，以及 Prizm TLS 入口。兩端共用 `lobby/local_room_lobby.py` 的房間資料，任何一端都能開房：
- 房主接上 Prizm 後，另一端輸入六位數房碼，就能拿到同一房間的一次性連線憑證，效期 90 秒。
- Prizm 會廣播玩家加入、離開和準備狀態的變更。

## PC 模式（有 Main）

一般由 `start.bat` 啟動，見 [setup.md](setup.md)。

| 用途 | 連接埠 |
|---|---|
| Main | `443`、`7888` |
| Guest | `4445`、`17888` |
| Guest 頭像和個人檔案圖片 | `4480`（只對綁定的 Guest 來源提供） |
| 儀表板 | `8090` |

- 每台 Guest 要在儀表板綁到一個獨立的存檔。
- 房間只存在記憶體裡，服務重啟就會清除。

房間服務的憑證必須和 Guest RE 建置時寫入的指紋一致：
- 有 `server/certs/prizm_guest.crt`（用 `server/make_prizm_cert.py` 產生）就用它。
- 否則用舊的 `server/certs/prizm_lan.crt`。

直接執行服務：

```powershell
python lobby/lan_room_server.py --guest-host <這台電腦的區網位址> --guest-prizm-cert server/certs/prizm_guest.crt --guest-artwork-port 4480
```

| 參數 | 作用 |
|---|---|
| `--main-https`、`--main-prizm`、`--guest-https`、`--guest-prizm` | 改用其他埠 |
| `--state <資料夾>` | 在獨立資料夾保留存檔和儀表板綁定的副本，適合測試 |
| `--guest-peer` | Guest 的來源 IP 和伺服器位址不同時，指定來源 IP |

## standalone 模式（沒有 Main）

放在遠端主機（例如 seedbox）時，只服務 Guest RE。部署步驟見 [deploy/seedbox/README.md](../deploy/seedbox/README.md)。

```powershell
python lobby/lan_room_server.py --standalone --guest-host <手機連線用的位址> --bind-host 127.0.0.1 --guest-https 34445 --guest-prizm 37888 --guest-artwork-port 34480 --guest-prizm-cert server/certs/prizm_guest.crt
```

- **不開 Main 的入口，也不用 ADB 綁定。** 存檔只看登入身分（loginId 或 token）。
- **每種遊戲語言一個埠。** 經 Tailscale userspace 轉進來的連線都來自 `127.0.0.1`，無法依位址分語言：
  - 日本語用 `--guest-https` 的埠，繁體中文用下一個埠。
  - 啟動器呼叫 `/re/game-language` 時，伺服器回傳該語言的 `port`，啟動器就改用那個埠。
- **兩個位址參數不同。** `--guest-host` 是手機連線用的位址，會寫進房間服務的連線資訊和頭像網址；`--bind-host` 是實際監聽的位址。
- **裝置轉接。** 伺服器在 `/re/game-language` 回傳 `deviceRelay`。Guest 啟動器收到後，在手機上開一個本機轉接（`GuestRelay.java`），遊戲、遊戲內網頁和啟動器自己的請求都經過它：
  - 每條連線在 TLS 之前，先送一行 `FESTI-DEVICE <金鑰>`。金鑰在每次安裝時隨機產生。
  - TLS 仍然是遊戲和伺服器之間端對端加密。
  - 伺服器記住每個金鑰最近用的存檔，所以 NPC 按鈕和「対戦設定」的背景登入（不帶 loginId）能對到同一位玩家。
  - 直接連 TLS 的舊版客戶端照樣能用，只是沒有這兩個按鈕。
- **不能開戰**：原生 DGS 需要 Android。

## 自動測試

整合測試使用暫存存檔和臨時連接埠，逐一驗證 Main 開房和 Guest 開房：

```powershell
python run_tests.py lobby
```

要改用兩台模擬器送出 TCP 測試資料，加上 MuMu 的 ADB 和序號：

```powershell
python lobby/test_local_room_lobby.py --adb "C:/Program Files/Netease/MuMuPlayer/nx_main/adb.exe" --devices 127.0.0.1:16416 127.0.0.1:16384
```
