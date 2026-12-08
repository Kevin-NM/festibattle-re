# Guest RE 區網連線原型

Guest RE 使用獨立的 Android 套件 `re.fest.guest`。開啟後輸入電腦的區網 IPv4 和 HTTPS 埠，再按「連線」。位址儲存在 Guest RE 的設定。遊戲 API 與內嵌 WebView 的遊戲網頁保留原 HTTPS 主機名稱及憑證驗證，使用所選的區網位址。Wi‑Fi 可維持 DHCP。

## 以本機備份建置

需要原型支援的 RE 客戶端分割 APK 備份、Python 3.12 與 pyelftools、JDK 17、支援 AArch64 的 LLVM、Android SDK Build Tools、Android 平台的 `android.jar` 和 AndroidX WebKit 1.11.0 AAR。使用 Guest RE 專用的本機金鑰，金鑰別名為 `guest-re`，密碼由目前程序的 `GUEST_RE_KS_PASS` 提供。[AndroidX WebKit](https://developer.android.com/jetpack/androidx/releases/webkit)

~~~powershell
python client/guest_re/build.py <備份目錄> <新輸出目錄> --build-tools <BuildTools目錄> --android-jar <android.jar> --webkit-aar <webkit.aar> --web-ca <本機CA公開憑證.crt> --keystore <Guest簽章金鑰>
~~~

建置工具檢查支援的 ARM64 函式庫雜湊，驗證每個輸出分割 APK 的簽章。備份 APK、輸出 APK 和簽章金鑰保留在本機。

搭配本專案的共用伺服器（`start.bat`、`--standalone`）時，三個憑證要對上伺服器：

| 參數 | 用這個 | 用途 |
|---|---|---|
| `--web-ca` | `server/certs/apica.crt` | 啟動器與遊戲內網頁信任伺服器的 HTTPS（伺服器憑證由這個 CA 簽） |
| `--dtls-ca` | `server/certs/guest_dtls_ca.crt` | 對戰 DTLS 的信任錨（2026-12-08 從已安裝的 Guest 取出，保持與之前相同） |
| `--prizm-cert` | `server/certs/prizm_guest.crt` | 房間服務憑證指紋（`server/make_prizm_cert.py` 產生） |

輸入目錄只放原版 `base.apk`、`split_config.arm64_v8a.apk`、`split_UnityDataAssetPack.apk` 三個檔（目錄裡的每個 `.apk` 都會被重新打包）。另加 `--npc-room-button`。`--web-ca` 給錯時，啟動器按「連線」會顯示無法連到伺服器（logcat：Trust anchor for certification path not found）。

建置時會用 `client/patch_zh_font.py` 把 Windows 內建的 Noto Sans TC（`--zh-font-donor` 可指定其他字型）缺的繁體中文字補進遊戲字型；加 `--no-zh-font` 保留原本的日文字型。啟動器的「遊戲文字」可選日本語或繁體中文，按「連線」時向伺服器登記語言（`/re/game-language`），伺服器依裝置 IP 提供對應的固定資料，並回傳該語言的 UI 文字包清單；啟動器把清單裡的檔案（資產清單與文字包，依 md5 跳過已有的）下載到 `files/cache/caches/` 後才啟動遊戲。遊戲只讀這個快取、不會自己從 CDN 下載資產。選擇存在 Guest RE 的設定。

### 單一 APK（不需要 SAI）

`python client/guest_re/one_apk.py <build.py 輸出> <新資料夾> --build-tools <BuildTools目錄> --keystore <Guest簽章金鑰>` 把 base、arm64 程式庫與 Unity 資料合成一個約 350 MB 的 APK（清空 manifest 的 `requiredSplitTypes`，任何安裝程式都能裝），並把資產分割檔另存為 `packs/GuestCacheAssetsNN.zip`。啟動器準備資產時，缺的資產包若沒有對應的已安裝分割檔，就向伺服器的 `/re/asset-url?pack=GuestCacheAssetsNN` 取得該包的下載網址（`server/asset_url.py`：設定了 `guest_asset_key_id`／`guest_asset_secret` 時，對私有儲存桶簽一條 12 小時後失效的 SigV4 網址；否則直接用 `guest_asset_base` 加檔名），下載（可續傳；每包重新要網址），用 APK 內的索引驗證後解開，再刪掉下載檔。資產包可以放在 Cloudflare R2 等不計下載流量的地方，見 [deploy/seedbox/README.md](../deploy/seedbox/README.md)。

完整的遊戲資產會從 `data/assets/a/` 依版本清單驗證後裝入 `split_GuestCacheAssets*.apk`。基礎 APK、既有分割檔與資產分割檔是同一套安裝包，Android 安裝後只顯示一個 Guest RE。單一超過 4 GB 的 APK 需要 ZIP64，Android 的 APK 簽章驗證不支援該格式。[AOSP APK 簽章驗證](https://github.com/aosp-mirror/platform_frameworks_base/blob/master/core/java/android/util/apk/ApkSigningBlockUtils.java), [Android 分割 APK](https://developer.android.com/guide/app-bundle/app-bundle-format)

Guest RE 的 `BuildConfig` 提供 Android 版本代碼 `99` 與版本名稱 `2.12.2`。遊戲會依目前的套件名稱讀取這些欄位，再決定如何載入本機固定資料。

`--web-ca` 指定 WebView 對遊戲網域驗證 HTTPS 所用的本機 CA 公開憑證。遊戲 API 仍使用 RE 客戶端原有的信任設定。使用同一台本機伺服器時，兩者需信任該服務的憑證。WebView 只允許 `api`、`app`、`asset`、`image` 四個遊戲子網域的 HTTPS 連線。這條路徑由 Guest RE 自己設定，Wi‑Fi Proxy 和其他 App 無需修改。[WebView ProxyController](https://developer.android.com/reference/androidx/webkit/ProxyController)

Guest RE 不經過 Google Play 計費（模擬器與重簽 APK 都會回報「In-app billing API version 3 is not supported」）。原本登入時 `TitleScene._InitializeBilling`（標題「確認」）和進首頁後 `HomeScene.CheckIncompletePurchase`（標題「接続失敗」）會顯示「ストアへ接続できませんでした。」，按 OK 後流程照常。`build.py` 的 `skip_billing_failure_dialogs` 把這兩處的判斷改成直接走沒有錯誤的分支：計費初始化與未完成購買檢查照常呼叫，失敗時只是不再跳框。現在 Guest 有本機計費後，這兩個對話框正常不會出現，修補留作備援。

遊戲內寶石商店在 Guest 上走本機計費，效果和 Main 的 Frida 鉤子（`client/billing_hook.js`）相同，但不需要 Frida：

- 遊戲從 `"jp.colopl.libs"` 加上 metadata 字串常值 `billing.BillingHelper` 組出 Java 類別名稱。`build.py` 的 `redirect_billing_helper` 把這個常值換成等長的 `billing.OfflineHelper`。
- `client/guest_re/OfflineHelper.java` 保留原本的靜態 API，全部在本機回應，不啟動 Google Play：
  - 初始化回報成功。
  - 商品資料由本機合成。
  - 購買時合成一筆購買紀錄，C# 端接著照常呼叫 `/api/payments/android-deposit`，伺服器把寶石加到這台裝置綁定的存檔。
  - 待處理檢查回 `onCheckedPending(false, true)` 再呼叫 `onFinished()`，這是原控制器的 `finishBillingRunning`。C# 的 `HandleCheckedPending` 是空方法，只等 `onFinished`；少了這一步，畫面會被看不見的遮罩擋住。
- `client/guest_re/stubs/` 只用來編譯，不會打包。
- Unity 第一次啟動時，會把 `global-metadata.dat` 複製到外部儲存的 `files/il2cpp/`，之後只要 `unity.ver` 的 build GUID 沒變就沿用舊檔。所以啟動器在「連線」時，若 APK 更新時間晚於 `unity.ver`，會刪掉 `unity.ver`，讓 Unity 重新複製。

自訂房測試可加上 `--prizm-cert <Prizm 伺服器公開憑證.pem>`。Guest RE 的原生 Prizm 會比對該憑證的 SHA‑256 指紋。Prizm 服務要提供與打包時相同的葉憑證，並在憑證的主體替代名稱中包含服務回傳的 TCP 位址。更換測試憑證時，需重建 Guest RE 的 ARM64 分割 APK。`python server/make_prizm_cert.py <輸出.crt> <位址…>` 以本機 API CA 簽發房間服務憑證，可同時列出多個位址（例如區網位址和 Tailscale 位址），一份 Guest 就能連這些伺服器；效期到 CA 到期為止。舊的 `server/certs/prizm_lan.crt` 只到 2026-12-29。

啟動器的文字是日文與繁體中文並列。伺服器位址接受區網私有位址和 Tailscale 的 `100.64.0.0/10`。

## 在區網測試

1. 啟動使用 RE 客戶端已信任憑證的測試 HTTPS 服務，確認監聽電腦的區網 IPv4。要測登入時，該服務需將裝置綁到 Dashboard 的獨立存檔。
2. 將整組輸出的 APK 一起安裝到測試 Android 裝置。開啟 Guest RE，輸入本機伺服器的 IPv4 和 HTTPS 埠。首次按「連線」會先從已安裝的分割 APK 準備本機資產，完成後才啟動遊戲。已完成的資產分割檔可在下次啟動重用。裝置須同時容納安裝包和解出的資產快取。[ADB 安裝分割 APK](https://developer.android.com/tools/adb#move)
3. 在服務端確認收到 `GET /api/game/bootstrap`。本機伺服器對有獨立存檔綁定的 Guest RE 回覆 `bootType=1`、`sunsetTexts=[]`，開啟「TAP TO START」。點擊後應收到 `GET /api/game/provision`。新裝置先顯示本機使用說明和資料儲存說明。驗收時確認登入後可以用安裝包內建的資產顯示首頁，並在服務端檢查沒有大量資產下載請求。區網 DNS 埠 53 僅用於原 RE 客戶端的 DNS 方案。

目前原型使用手動輸入與既有 RE 客戶端的憑證信任。QR Code 配對及不同電腦的憑證註冊由後續交付流程處理。

## 手機加入多人房間的驗收計畫

手機只安裝 Guest RE。電腦啟動本機伺服器、Dashboard 和對戰需要的主機程序。先讓兩位玩家各自進首頁。接著由手機輸入 Main 建立的六位房碼，核對雙端均顯示 `2/12`，再驗證兩位真人與補位的 AI 角色同場對戰。主機程序能否全程在背景運作需另行驗證。
