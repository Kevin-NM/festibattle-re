# RE 客戶端區網房間

`lobby/lan_room_server.py` 在同一個程序執行 Main 和 Guest 的 HTTPS 與 Prizm TLS 入口。兩端共用 `lobby/local_room_lobby.py` 的房間資料。任何一端都能開房，房主接上 Prizm 後，另一端可用六位房碼取得同一房間的一次性連線憑證，有效期為 90 秒。Prizm 廣播玩家加入、離開與準備狀態變更，HTTPS 房間資料提供兩個存檔對應的玩家名單。

## 啟動本機伺服器

Windows 重開後，雙擊專案根目錄的 `start.bat`。啟動器會確認共用本機伺服器就緒，再開啟 Dashboard。Dashboard 的 Guest 應綁到獨立存檔，例如 `slot4`。Windows 關機會清除臨時房間，重開後請建立新房。

共用服務使用 Main 的 `443`、`7888` 和 Guest 的 `4445`、`17888`。根目錄啟動器另開 `4480`，僅向綁定的 Guest 來源提供本機 PNG 頭像及個人檔案圖片。Guest 的登入、房碼和 Prizm 仍使用 TLS。若有舊版 Bootstrap、Prizm 或 Guest 隔離測試程序佔用埠，關閉相應的舊服務視窗，再執行 `start.bat`。現有 Dashboard `8090` 可以繼續運作。

根目錄啟動器使用 `server/certs/prizm_lan.crt` 的 Guest 公開憑證鏈，指紋須符合已安裝的 RE 客戶端。現有環境已放置此檔。若需補回，可從先前本機驗收的 `work/guest-re/prizm-lan-cn-test.crt` 複製。預設區網位址為 `192.168.1.114`，啟用其他位址前須確認兩端 RE 客戶端的連線設定。直接執行服務的命令如下。

```powershell
python lobby/lan_room_server.py --guest-host 192.168.1.114 --guest-prizm-cert server/certs/prizm_lan.crt --guest-artwork-port 4480
```

用 `--main-https`、`--main-prizm`、`--guest-https`、`--guest-prizm` 選擇隔離埠。用 `--state work/guest-re/isolated-lan-lobby` 在獨立目錄保留存檔與 Dashboard 綁定副本。Guest 的來源 IP 和伺服器位址不同時，用 `--guest-peer` 指定來源 IP。

## 自動驗證

HTTPS 與 Prizm TLS 整合測試使用暫存存檔及臨時埠，逐一驗證 Main 開房及 Guest 開房。TCP 測試預設經 Windows 回送介面直連。加上 MuMu 參數時，測試資料由兩台模擬器的 `toybox nc` 經 `10.0.2.2` 送出。

```powershell
python -m unittest discover -s tools -p test_shared_lan_room.py
python lobby/test_local_room_lobby.py
python lobby/test_local_room_lobby.py --adb 'C:/Program Files/Netease/MuMuPlayer/nx_main/adb.exe' --devices 127.0.0.1:16416 127.0.0.1:16384
```

原生畫面驗收需由兩端 RE 客戶端分別開房一次。用另一端輸入房碼，確認兩端畫面的房碼、兩位玩家及 `2/12` 一致。對戰與 AI 角色補位留待後續。
