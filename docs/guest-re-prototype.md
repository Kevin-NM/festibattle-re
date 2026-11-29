# Guest RE 區網連線原型

Guest RE 使用獨立的 Android 套件 `re.fest.guest`。開啟後輸入電腦的區網 IPv4 和 HTTPS 埠，再按「連線」。位址儲存在 Guest RE 的設定。遊戲連線保留原 HTTPS 主機名稱及憑證驗證，使用所選的區網位址。Wi‑Fi 可維持 DHCP。

## 以本機備份建置

需要原型支援的 RE 客戶端分割 APK 備份、Python 3.12 與 pyelftools、JDK 17、支援 AArch64 的 LLVM、Android SDK Build Tools 和 Android 平台的 `android.jar`。使用 Guest RE 專用的本機金鑰，金鑰別名為 `guest-re`，密碼由目前程序的 `GUEST_RE_KS_PASS` 提供。

~~~powershell
python tools/guest_re/build.py <備份目錄> <新輸出目錄> --build-tools <BuildTools目錄> --android-jar <android.jar> --keystore <Guest簽章金鑰>
~~~

建置工具檢查支援的 ARM64 函式庫雜湊，驗證每個輸出分割 APK 的簽章。備份 APK、輸出 APK 和簽章金鑰保留在本機。

Guest RE 的 `BuildConfig` 提供 Android 版本代碼 `99` 與版本名稱 `2.12.2`。遊戲會依目前的套件名稱讀取這些欄位，再決定如何載入本機固定資料。

## 在區網測試

1. 啟動使用 RE 客戶端已信任憑證的測試 HTTPS 服務，確認監聽電腦的區網 IPv4。要測登入時，該服務需將裝置綁到 Dashboard 的獨立存檔。
2. 將整組輸出的 APK 一起安裝到測試 Android 裝置，開啟 Guest RE，輸入該服務的 IPv4 和 HTTPS 埠。切換伺服器時，可先關閉 Guest RE 再重新開啟設定頁。
3. 在服務端確認收到 `GET /api/game/bootstrap`。本機伺服器對有獨立存檔綁定的 Guest RE 回覆 `bootType=1`、`sunsetTexts=[]`，開啟「TAP TO START」。點擊後應收到 `GET /api/game/provision`，再從裝置核對登入、資產下載和首頁。區網 DNS 埠 53 僅用於原 RE 客戶端的 DNS 方案。

目前原型使用手動輸入與既有 RE 客戶端的憑證信任。QR Code 配對及不同電腦的憑證註冊由後續交付流程處理。
