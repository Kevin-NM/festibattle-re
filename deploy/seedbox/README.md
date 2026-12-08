# 放在 seedbox 上（沒有 Main、沒有 root）

在一台 Linux 主機（例如共用的 seedbox）上跑只給 Guest RE 用的伺服器，手機透過 Tailscale 連線。可以登入、看劇情、逛主頁、轉蛋、看資料；**不能打對戰**（原生 DGS 需要 Android）。

伺服器的運作方式見 [docs/local-room-lobby.md](../../docs/local-room-lobby.md) 的〈沒有 Main 的伺服器〉。

## 需要

- 主機：Linux、Python 3.10 以上、可以長時間執行程式（`nohup`、`crontab`）、約 6 GB 空間。
- 你的 Tailscale 帳號；主機和手機都登入同一個帳號。
- 電腦：Windows 內建的 `ssh` 與 `tar`。

## 步驟

以下 `user@host` 換成你的 SSH 帳號與主機。

1. **上傳（在電腦上）**：想在手機上繼續用現有的存檔，先在電腦的儀表板對那個存檔按「引き継ぎコード → 発行」，記下號碼和密碼（上傳後在手機的標題畫面輸入）。然後在專案資料夾的 PowerShell 執行，SSH 會問一次密碼。第一次會上傳程式、遊戲資料、存檔與憑證（含 `server/certs/` 的私鑰），約 6 GB。

   ```powershell
   deploy\seedbox\upload.bat user@host
   ```

   之後只更新程式時加 `code`，主機上的存檔不會被覆蓋：

   ```powershell
   deploy\seedbox\upload.bat user@host code
   ```

2. **登入主機，安裝 Python 套件**（裝在自己的帳號下）：

   ```bash
   cd ~/festibattle && sh deploy/seedbox/festi.sh setup
   ```

3. **安裝 Tailscale（免 root 版）**：從 Tailscale 官方下載靜態程式，放在專案資料夾裡：

   ```bash
   cd ~/festibattle && mkdir -p tailscale && curl -fsSL https://pkgs.tailscale.com/stable/tailscale_latest_amd64.tgz | tar -xz -C tailscale --strip-components=1
   sh deploy/seedbox/festi.sh tailscale
   ```

   第一次會印出一個登入網址，在瀏覽器打開並用你的 Tailscale 帳號登入。完成後會印出主機的 Tailscale 位址（`100.x.x.x`）。

4. **產生房間服務憑證（在電腦上）**：把區網位址和上一步的 Tailscale 位址都寫進去，再把這個檔案複製到主機（SSH 會問密碼）：

   ```powershell
   python server/make_prizm_cert.py server/certs/prizm_guest.crt 192.168.1.114 100.x.x.x
   ```

   ```powershell
   scp server/certs/prizm_guest.crt user@host:festibattle/server/certs/
   ```

   Guest RE 要用同一張憑證打包（`client/guest_re/build.py --prizm-cert server/certs/prizm_guest.crt`）。

5. **啟動伺服器（在主機上）**：

   ```bash
   cd ~/festibattle && sh deploy/seedbox/festi.sh start
   sh deploy/seedbox/festi.sh status
   ```

   主機重開後自動啟動（加一行 crontab，只加不刪）：

   ```bash
   (crontab -l 2>/dev/null; echo "@reboot sh $HOME/festibattle/deploy/seedbox/festi.sh start") | crontab -
   ```

6. **手機**：安裝 Tailscale App 並登入同一個帳號；打開 Guest RE，位址填主機的 Tailscale 位址，埠填 `34445`，選語言後按「接続（連線）」。選繁體中文時啟動器會自動改用下一個埠。

## 注意

- 埠開在主機的 `127.0.0.1`，共用主機上的其他使用者也連得到（遊戲 API 仍需要登入）。埠被占用時，複製 `festi.env.example` 為 `festi.env` 改埠號。
- 停止：`sh deploy/seedbox/festi.sh stop`。紀錄在 `~/festibattle/run/`。
- 主機上的存檔是獨立的一份：之後在電腦上玩的進度不會自動同步過去，反之亦然。

## 單一 APK：遊戲資料放 Cloudflare R2

單一 APK（`client/guest_re/one_apk.py`，約 350 MB）不含遊戲資料。第一次開啟時，啟動器向伺服器問資料包的位址，再從那裡下載 13 個資料包（共 5.4 GB）。資料包放在 Cloudflare R2：R2 不收下載流量費，也不吃 seedbox 的流量。

1. 註冊 Cloudflare，開通 R2（需要綁付款方式；10 GB 以內免費）。
2. 建一個儲存桶（bucket），在它的設定裡開啟 **Public access → r2.dev subdomain**，記下 `https://pub-….r2.dev` 位址。`r2.dev` 有速度限制，少數人下載夠用；人多時改接自己的網域。
3. 在 R2 建一組 **API token**（權限：該儲存桶的 Object Read & Write），記下 Access Key ID、Secret Access Key 和 endpoint。這些只填在你自己電腦的 rclone 設定裡。
4. 安裝 [rclone](https://rclone.org/downloads/)，執行 `rclone config` 新增一個 S3 遠端（provider 選 Cloudflare），名稱例如 `r2`，填入上一步的值。
5. 上傳資料包到儲存桶裡一個隨機名稱的資料夾（只有拿到完整網址的人找得到）：

   ```powershell
   rclone copy work\guest-re\one-apk-2026-12-08\packs r2:<儲存桶>/<隨機資料夾> --progress
   ```

6. 在伺服器的 `server/settings.local.json` 設定位址（結尾要有 `/`），重啟伺服器：

   ```json
   {"guest_asset_base": "https://pub-….r2.dev/<隨機資料夾>/"}
   ```

APK 本身也可以放同一個儲存桶，或任何雲端硬碟。
