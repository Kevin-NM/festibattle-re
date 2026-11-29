# RE 客戶端區網房間

`tools/lan_room_server.py` 在同一個程序執行 Main 和 Guest 的 HTTPS 與 Prizm TLS 入口。兩端共用 `tools/local_room_lobby.py` 的房間資料。任何一端都能開房，房主接上 Prizm 後，另一端可用六位房碼取得同一房間的一次性連線憑證，有效期為 90 秒。Prizm 廣播玩家加入、離開與準備狀態變更，HTTPS 房間資料提供兩個存檔對應的玩家名單。

## 啟動本機伺服器

先在 Dashboard 將 Guest 綁到獨立存檔，例如 `slot4`。預設使用 Main 的 `443`、`7888` 和 Guest 的 `4445`、`17888`。Guest 憑證必須符合已安裝 RE 客戶端的 Prizm 指紋。保留 Dashboard 服務，確認上述四個埠可用後執行以下命令。

```powershell
python tools/lan_room_server.py --guest-host 192.168.1.114 --guest-prizm-cert work/guest-re/prizm-lan-cn-test.crt
```

用 `--main-https`、`--main-prizm`、`--guest-https`、`--guest-prizm` 選擇隔離埠。用 `--state work/guest-re/isolated-lan-lobby` 在獨立目錄保留存檔與 Dashboard 綁定副本。Guest 的來源 IP 和伺服器位址不同時，用 `--guest-peer` 指定來源 IP。

## 自動驗證

HTTPS 與 Prizm TLS 整合測試使用暫存存檔及臨時埠，逐一驗證 Main 開房及 Guest 開房。TCP 測試預設經 Windows 回送介面直連。加上 MuMu 參數時，測試資料由兩台模擬器的 `toybox nc` 經 `10.0.2.2` 送出。

```powershell
python -m unittest discover -s tools -p test_shared_lan_room.py
python tools/test_local_room_lobby.py
python tools/test_local_room_lobby.py --adb 'C:/Program Files/Netease/MuMuPlayer/nx_main/adb.exe' --devices 127.0.0.1:16416 127.0.0.1:16384
```

原生畫面驗收需由兩端 RE 客戶端分別開房一次。用另一端輸入房碼，確認兩端畫面的房碼、兩位玩家及 `2/12` 一致。對戰與 AI 角色補位留待後續。
