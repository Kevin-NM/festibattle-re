# FestibattleRE 區網連線

目前 Windows Wi‑Fi IPv4 是 **192.168.1.114**。MuMu 的 **Device 2** 是 Main（ADB **127.0.0.1:16416**），**Device** 是第二台（ADB **127.0.0.1:16384**）。Main 的 Wi‑Fi Proxy 用於 Fiddler 抓包。第二台預設由 MuMu NAT 取得 DNS `192.168.1.1`，需要一條指向本機伺服器的解析路徑。

## 啟動

在專案根目錄執行 DNS。結束時可按 Ctrl+C。

~~~powershell
python lobby/lan_dns.py --address 192.168.1.114
~~~

DNS 在同一個 IP 的 UDP/TCP 53 監聽。它只解析 `*.gvg.colopl.jp`，A 查詢回 Windows IPv4，AAAA 回空答案，其他網域回 `REFUSED`。如需使用不同的本機監聽位址，可指定 `--bind`。Windows Wi‑Fi IP 變更後，DNS、伺服器設定和裝置的 DNS 要一併更新。

先在本機 Dashboard `http://127.0.0.1:8090/` 把第二台綁到獨立存檔，再從同一個設定環境變數的 PowerShell 啟動本機伺服器。第二台走 NAT 連至 Windows Wi‑Fi IP，Windows 看到的來源也是 `192.168.1.114`。

~~~powershell
$env:DGS_LAN_HOST = '192.168.1.114'
$env:DGS_LAN_PEERS = '192.168.1.114=127.0.0.1:16384'
.\start.bat
~~~

`start.bat` 會略過已有程序監聽的埠。改動啟動變數後，需從設定了變數的視窗重啟對應服務。

| 變數 | 用途 |
| --- | --- |
| `DGS_LAN_HOST` | 區網 HTTPS 位址。已綁定裝置從這個位址連入時，會收到區網版 DGS/Prizm 端點。 |
| `DGS_LAN_PEERS` | 以逗號分隔的 `Windows看到的來源IPv4=Dashboard裝置序號` 配對。未配對或未綁獨立存檔的請求會被拒絕。 |
| `DGS_BIND_HOST` | HTTPS 與 Prizm TCP 監聽位址。無區網設定時預設 `127.0.0.1`，有 `DGS_LAN_HOST` 時預設 `0.0.0.0`，同時接受 Main 的迴路連線。 |
| `DGS_MUMU_HOST` | 從 Windows 迴路進來的客戶端收到的 DGS/Prizm 位址，預設 `10.0.2.2`。 |
| `DGS_BATTLE_PORT` | `dgs-info` 回傳的對戰 UDP 埠，預設 `17909`。 |
| `DGS_DASHBOARD_BIND_HOST` | Dashboard 監聽位址，預設 `127.0.0.1`。裝置綁定由電腦上的本機 Dashboard 管理。 |

`DGS_LAN_PEERS` 使用連線來源 IP 分流存檔。同一個 NAT 出口只能對應一個區網存檔。Main 透過既有 `10.0.2.2` 走 Windows 迴路，適用 Dashboard 目前存檔。

## Windows 防火牆

需要讓其他裝置跨 Wi‑Fi 連入時，可核對 Windows 入站規則，將來源限制在信任的區網（目前 `192.168.1.0/24`）。[Microsoft 的 Windows 防火牆規則文件](https://learn.microsoft.com/windows/security/operating-system-security/network-security/windows-firewall/configure)

| 入站埠 | 用途 |
| --- | --- |
| UDP 53、TCP 53 | 區網 DNS。 |
| TCP 443 | RE 客戶端啟動、登入、素材和首頁。 |
| TCP 7888 | Prizm 房間連線。 |
| TCP 7889、TCP 8090 | Prizm 內部 TLS 和本機 Dashboard，正常流程在 Windows 迴路使用。 |
| UDP 7943、UDP 17909 或設定值 | Prizm UDP 和對戰 DGS 規劃使用。本階段只有端點資訊，等對應服務上線再開。 |

## 第二台 MuMu 和實體 Android

1. 確認 Windows 已啟動區網 DNS 和本機伺服器。實體手機加入同一個 Wi‑Fi，並使用已信任本機 CA 的 RE 客戶端。
2. 開啟 Android「設定 → 網路和網際網路 → 網際網路」，點正在使用的 Wi‑Fi 旁的齒輪，再按鉛筆。「進階選項」中的「IP 設定」改為「靜態」，保留該裝置原本適用的 IP、閘道和網路前綴。第二台 MuMu NAT 的原始值是 `10.0.2.15`、`10.0.2.2`、`24`。實體手機可使用路由器為它保留的 IP，避免和其他裝置衝突。
3. DNS 1 填 `192.168.1.114`。DNS 2 留空，若 UI 必填則填同一個 IP，讓遊戲網域使用同一份 DNS 回應。Proxy 保留裝置原本的值。
4. 在「設定 → 網路和網際網路 → 私人 DNS」選「關閉」。如果 Android 因區網 DNS 拒絕其他網域而提示 Wi‑Fi 無法上網，選擇保持這個 Wi‑Fi 連線。測完可把 IP 設定恢復 DHCP，並恢復原來的私人 DNS。[Android 的私人 DNS 說明](https://support.google.com/android/answer/9654714?hl=zh-Hant)
5. 實體 Android 要用獨立存檔時，先用 ADB 讓裝置出現在 Dashboard 並綁定，再把手機 Wi‑Fi IP 與該 ADB 序號加入 `DGS_LAN_PEERS`，例如 `192.168.1.114=127.0.0.1:16384,192.168.1.120=<手機的 ADB 序號>`。
6. 重新啟動該裝置的遊戲，核對已通過停服畫面並顯示對應 Dashboard 存檔。第二台的序號是 `127.0.0.1:16384`。

本次實測第二台可直接向 `192.168.1.114:53` 查詢，但 MuMu NAT 的 Wi‑Fi 進階頁只提供 Proxy，沒有實體 Android 可用的 IP 設定欄位。可評估只給第二台用的本機代理，或該版本橋接模式的靜態 DNS。希望第二台維持原設定時，可由目前派發的 DNS `192.168.1.1` 在區網內提供遊戲網域覆寫。Windows hosts 只有在實際透過 Windows 解析的路徑才有效，且只支援逐筆寫入主機名稱。上述方法都需另行確認。[MuMuPlayer 網路排查](https://www.mumuplayer.com/help/win/fix-network-error.html)

### 讓手機使用原本的 Wi‑Fi 設定

若路由器或區網 DNS 支援網域覆寫，可在那裡集中設定 `*.gvg.colopl.jp → 192.168.1.114`，或僅把這個網域轉送到 `192.168.1.114:53`。只支援個別名稱時，可新增 `api`、`asset`、`image`、`app.gvg.colopl.jp` 的完整名稱。其他網域繼續使用路由器原本的解析路徑。手機維持 DHCP 和 Wi‑Fi 預設，直接加入同一個 Wi‑Fi。若手機已指定外部私人 DNS，仍需確認它會使用區網 resolver。獨立存檔照常由 Windows 上的 Dashboard 綁定，轉接時使用手機的 Wi‑Fi IP。

若路由器可在 **LAN 的 DHCP DNS** 派發電腦 IP，可啟用選用的上游，讓遊戲網域在電腦回答、一般網域沿用路由器解析。若有按裝置派發 DNS 的功能，可先只對測試裝置啟用。

~~~powershell
python lobby/lan_dns.py --address 192.168.1.114 --upstream 192.168.1.1 --forward-from 192.168.1.0/24
~~~

此方式需要電腦持續提供 DNS。使用前應先固定 DHCP 保留給電腦的位址，並核對路由器仍能獨立解析一般網域。路由器的 WAN DNS 要保留原值，避免電腦與路由器互相轉送。對參與測試的裝置，DHCP 派發的 DNS 都應提供相同的遊戲網域覆寫，避免裝置改用其他 DNS 時收到公開位址。裝置重新取得租約後，先核對 `api.gvg.colopl.jp` 回 `192.168.1.114`，以及一般網域仍能解析。若需復原，先將路由器的 LAN DHCP DNS 恢復原值，讓裝置重新取得租約，再關閉電腦上的 DNS。

## 下一階段

1. 將現有房碼試作接到兩台 RE 客戶端的原生建房及輸入房碼流程。Main 建房後讓第二台以獨立存檔輸入同一個六位房碼，確認兩邊各顯示 `2/12`。
2. 將同房的兩個真人分配到同一場對戰與不同玩家位置，讓空位由 AI 角色補滿，從兩端核對連線、名單和比賽結果。
