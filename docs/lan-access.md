# 讓原版客戶端從區網連進來（DNS 方式）

這份說明怎麼讓**原版 RE 客戶端**（第二台模擬器，或已信任本機 CA 的實體 Android）透過區網 DNS，把遊戲網域導到這台電腦。

一般手機建議改用 Guest RE：它在啟動器直接填伺服器位址，不需要改 DNS，見 [guest-re-prototype.md](guest-re-prototype.md)。

以下的 `<PC>` 換成這台電腦的區網 IPv4，`<路由器>` 換成路由器的位址。

## 啟動 DNS

在專案根目錄執行，按 Ctrl+C 結束：

```powershell
python lobby/lan_dns.py --address <PC>
```

- 在 UDP／TCP 53 監聽，只解析 `*.gvg.colopl.jp`：A 查詢回 `<PC>`，AAAA 回空答案，其他網域回 `REFUSED`。
- 要改監聽位址，加 `--bind`。
- 電腦的 IP 變了，DNS、伺服器設定和裝置的 DNS 都要一起改。

## 啟動伺服器

先在儀表板（`http://127.0.0.1:8090/`）把第二台裝置綁到獨立存檔。然後在同一個 PowerShell 設定環境變數，再啟動：

```powershell
$env:DGS_LAN_HOST = '<PC>'
$env:DGS_LAN_PEERS = '<PC>=127.0.0.1:16384'
.\start.bat
```

`start.bat` 會略過已經有程序在監聽的埠。改了變數，要從設定了變數的視窗重新啟動對應的服務。

| 變數 | 用途 |
| --- | --- |
| `DGS_LAN_HOST` | 區網 HTTPS 位址。已綁定的裝置從這個位址連入時，會收到區網版的 DGS／Prizm 端點 |
| `DGS_LAN_PEERS` | 以逗號分隔的 `來源IPv4=儀表板裝置序號` 配對。沒有配對、或沒綁獨立存檔的請求會被拒絕 |
| `DGS_BIND_HOST` | HTTPS 和 Prizm TCP 的監聽位址。沒有區網設定時預設 `127.0.0.1`；有 `DGS_LAN_HOST` 時預設 `0.0.0.0` |
| `DGS_MUMU_HOST` | 從 Windows 迴路連進來的客戶端，收到的 DGS／Prizm 位址，預設 `10.0.2.2` |
| `DGS_BATTLE_PORT` | `dgs-info` 回傳的對戰 UDP 埠，預設 `17909` |
| `DGS_DASHBOARD_BIND_HOST` | 儀表板監聽位址，預設 `127.0.0.1` |

存檔依連線的來源 IP 分流：
- 同一個 NAT 出口，只能對應一個區網存檔。
- 模擬器走 NAT 連進來時，Windows 看到的來源就是 `<PC>`。
- Main 透過 `10.0.2.2` 走 Windows 迴路，用的是儀表板目前選的存檔。

## Windows 防火牆

只開放給信任的區網網段（例如 `192.168.1.0/24`）。[Windows 防火牆規則說明](https://learn.microsoft.com/windows/security/operating-system-security/network-security/windows-firewall/configure)

| 入站埠 | 用途 |
| --- | --- |
| UDP 53、TCP 53 | 區網 DNS |
| TCP 443 | 啟動、登入、資產、首頁 |
| TCP 7888 | Prizm 房間連線 |
| TCP 7889、TCP 8090 | Prizm 內部 TLS 和儀表板，正常只走 Windows 迴路 |
| UDP 7943、UDP 17909（或設定值） | Prizm UDP、對戰 |

## 設定裝置的 DNS

1. 確認電腦已經啟動 DNS 和伺服器。裝置要用已信任本機 CA 的 RE 客戶端。
2. Android「設定 → 網路和網際網路 → 網際網路」：點 Wi‑Fi 旁的齒輪，再按鉛筆，「IP 設定」改成「靜態」。保留原本的 IP、閘道和網路前綴（MuMu NAT 是 `10.0.2.15`、`10.0.2.2`、`24`）。
3. DNS 1 填 `<PC>`。DNS 2 留空；如果一定要填，就填同一個 IP。
4. 「私人 DNS」選「關閉」。系統提示 Wi‑Fi 無法上網時，選擇保持連線。[私人 DNS 說明](https://support.google.com/android/answer/9654714?hl=zh-Hant)
5. 實體 Android 要用獨立存檔時：
   1. 先用 ADB 讓裝置出現在儀表板，並綁定存檔。
   2. 把手機的 Wi‑Fi IP 和 ADB 序號加進 `DGS_LAN_PEERS`，例如 `<PC>=127.0.0.1:16384,<手機IP>=<手機的ADB序號>`。
6. 重新啟動遊戲，確認已經通過停服畫面，顯示的是對應的存檔。

測完，把 IP 設定改回 DHCP，私人 DNS 也恢復原狀。

MuMu NAT 模式的 Wi‑Fi 進階設定只有 Proxy，沒有 IP 設定欄位。這時改用下一節的路由器方式。[MuMuPlayer 網路排查](https://www.mumuplayer.com/help/win/fix-network-error.html)

## 不改裝置，改路由器

路由器或區網 DNS 支援網域覆寫時，可以集中設定，裝置維持 DHCP 就能直接連：
- 設定 `*.gvg.colopl.jp → <PC>`，或把這個網域轉送到 `<PC>:53`。
- 只支援逐筆設定時，加入 `api`、`asset`、`image`、`app.gvg.colopl.jp` 四個完整名稱。

路由器能在 LAN DHCP 派發電腦的 IP 當 DNS 時，可以啟用上游轉送：遊戲網域由電腦回答，一般網域照常交給路由器解析。

```powershell
python lobby/lan_dns.py --address <PC> --upstream <路由器> --forward-from 192.168.1.0/24
```

使用這個方式要注意：
- 電腦要一直提供 DNS。先在路由器為電腦保留固定 IP。
- 路由器的 WAN DNS 保留原值，避免電腦和路由器互相轉送。
- 裝置重新取得租約後，確認 `api.gvg.colopl.jp` 解析到 `<PC>`，一般網域也還能解析。
- 要復原：先把路由器的 LAN DHCP DNS 改回原值，讓裝置重新取得租約，再關掉電腦上的 DNS。
