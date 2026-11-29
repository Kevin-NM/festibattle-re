# 本機房碼與雙玩家測試

`tools/local_room_lobby.py` 提供隔離的自訂房間。房主建立後端房間並接上 Prizm 後，訪客可用六位房碼查詢同一個房間。每個本機帳號有自己的存取憑證，查得房間後取得 90 秒內有效的一次性連線憑證。房間服務指派玩家 ID、隊伍與房主權限，並通知房主有玩家加入或離開。

測試使用本機 `dgs/prizm_server.py` 的 TCP 格式，啟動臨時伺服器並使用獨立的測試帳號。預設從 Windows 回送介面測試。加上 MuMu 參數時，測試資料由兩台模擬器內的 `toybox nc` 經 `10.0.2.2` 送出。兩種方式使用相同的房間測試流程。

```powershell
python tools/test_local_room_lobby.py
python tools/test_local_room_lobby.py --adb 'C:/Program Files/Netease/MuMuPlayer/nx_main/adb.exe' --devices 127.0.0.1:16416 127.0.0.1:16384
```

測試服務會在結束時關閉，不會重啟現有 HTTPS、Prizm 或 Dashboard，也不會修改 APK、存檔或快取。測試走本機 HTTP 與 TCP，不包含 Android 遊戲畫面、裝置配對或完整的原生登入。房間服務尚未接上實際遊戲客戶端與對戰主機。
