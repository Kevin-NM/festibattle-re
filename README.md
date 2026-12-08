# FestibattleRE

フェスバ+（Festibattle）官方服務於 2026-11-11 結束後的私人保存專案。在本機重建遊戲 API、存檔與自訂房大廳，讓既有 Android 客戶端在 MuMu 模擬器上離線遊玩，並支援兩位真人與 NPC 的區網對戰。

僅供私人保存與研究，不對外發佈遊戲資料。

## 需求

- Windows、Python 3.12，需安裝 `msgpack`
- MuMu Player（含 ADB），以及已安裝的 RE 客戶端
- 本機遊戲資料，放在 `data/`（見 [data/README.md](data/README.md)）
- 選用：儀表板的購買掛鉤需要 frida 16.7.19 的 Python 環境（位置見下方 `frida_python` 設定）

## 第一次設定

1. 依 [data/README.md](data/README.md) 放入遊戲資料與擷取回應。
2. 將 `server/account.example.json` 複製為 `server/account.local.json`，填入封存的帳號身分。沒有這個檔案時，伺服器會改用佔位身分啟動。
3. 確認 `server/certs/` 已放好本機憑證；Guest 至少需要房間服務憑證 `prizm_guest.crt`（舊建置用 `prizm_lan.crt`），見 [docs/guest-re-prototype.md](docs/guest-re-prototype.md)。
4. 模擬器或網路和預設不同時，將 `server/settings.example.json` 複製為 `server/settings.local.json`，只留下要改的項目。

`account.local.json`、`settings.local.json`、`certs/`、存檔與 log 都只留在本機，不會進入 Git。

### 本機設定

start.bat、遊戲伺服器、儀表板和購買掛鉤都讀同一份設定（`server/local_settings.py`）。順序是環境變數 → `server/settings.local.json` → 預設值。執行 `python server/local_settings.py` 可看到目前的值和來源。

| 項目 | 環境變數 | 預設 |
|---|---|---|
| `adb` | `DGS_ADB` | MuMu 內建的 `adb.exe` |
| `main_serial` | `DGS_SERIAL` | `127.0.0.1:16416` |
| `guest_serial` | `DGS_GUEST_SERIAL` | `127.0.0.1:16384` |
| `guest_host` | `DGS_GUEST_HOST` | `192.168.1.114` |
| `frida_python` | `DGS_FRIDA_PY` | `work/scratch_frida/venv16/Scripts/python.exe` |

舊名稱 `FESTIB_ADB`、`FESTIB_SERIAL`、`FESTIBATTLE_LAN_HOST` 仍可使用，但同時設定時以新名稱為準。`client/native_re/lab/` 的實驗腳本還沒有改用這份設定。

## 啟動

```powershell
.\start.bat
```

啟動器會開啟共用房間服務與儀表板（http://127.0.0.1:8090/）。儀表板右上角可切換繁體中文／日本語，預設依瀏覽器語言，選擇會記在瀏覽器裡；文字都在 `server/dashboard_page.html` 的 `i18n` 區塊，兩種語言的鍵必須一致（`server/test_dashboard_i18n.py` 會檢查）。已在執行的儀表板要重新啟動才會載入新頁面。加上 `game` 參數會一併重新啟動 MuMu 裡的遊戲：

```powershell
.\start.bat game
```

ADB 路徑、裝置序號和區網位址見上方〈本機設定〉。服務使用的連接埠：Main `443`、`7888`；Guest `4445`、`17888`；頭像 `4480`；儀表板 `8090`。

### 帳號與登入

伺服器依遊戲登入後取得的 token 決定使用哪個存檔，不看裝置 IP。尚未登入的裝置（新安裝或清除資料）在標題畫面有兩條路：

- **新帳號**：點畫面開始，規約頁會警告「同意すると新しいアカウントが作成されます」，同意後伺服器建立一個「新帳號」存檔。
- **既有存檔**：在儀表板的存檔卡片按「引き継ぎコード → 発行」，再到裝置標題畫面右下「≡ → データ連携 → 引継ぎコードで連携」輸入番号和パスワード。代碼只能用一次，存檔會從原本的裝置移到新裝置。Guest RE 的 LINE／Google／Apple／Steam 按鈕也會開啟同一個引き継ぎ畫面；成功後顯示「データの引継ぎに成功しました」並重新啟動（`client/guest_re/build.py` 的原生修補）。代碼或密碼錯誤時顯示「ログインに失敗しました」，留在データ連携可重試（伺服器回 HTTP 422 的 ApiError）。

MuMu 上的 Main 照舊使用儀表板目前選擇的存檔。登入紀錄與引き継ぎコード存在 `server/accounts.json`（不進 Git）。

裝置的存檔正在 Main 上開著、登入資訊失效或 loginId 找不到存檔時，遊戲會先在「エラー」對話框顯示原因，再回到標題畫面（伺服器回 HTTP 422 的 ApiError type 0）。存檔在 Main 上開著時，標題畫面照常顯示，只有按下開始登入時才會提示；在儀表板改選別的存檔後即可登入。

### 遊戲文字語言

日文是原文，磁碟上的資料不會被改。選了繁體中文的客戶端會拿到套用譯文的主資料（fixed-data）；伺服器在 `check-version` 回傳譯文版的雜湊與資料版本，客戶端下次啟動時會重新下載。目前已翻 43 名英雄的名字、稱號、介紹與攻略說明（`101`），以及英雄服裝（ウェア）的名稱、說明與配色（`102`，Antigravity 翻譯，含諾亞）和服裝寶石名稱（`109`），其餘仍是日文。路徑可以指到列表裡的元素（`colors.10101.name` 是 id 10101 那個配色的名稱）；沒有 `id` 的列用第一個 `…Id` 欄位當鍵（例如 `charaSkinId`）。

UI 文字（`lang_ja/texts/` 下的文字包）另外處理：伺服器依 `i18n/<語言>/lang/<文字包路徑>.json` 重建有譯文的文字包與資產清單（manifest），輸出到 `data/i18n_assets/<語言>/`（不進 Git），並在 provision 回傳譯文版的 assetHash。客戶端不會從 CDN 下載資產，只讀本機快取 `Android/data/<套件>/files/cache/caches/`，所以文字包要直接放進快取：Main 由儀表板「套用」用 adb（root）複製，Guest RE 在啟動器按「連線」時下載（`/re/game-language` 回傳檔案清單，依 md5 跳過已有的檔案）。目前 46 個文字包（`texts/ui/*`、`texts/scenario/*` 教學）全部有譯文（3,401 條，Antigravity 翻譯、使用者抽驗）；畫面版型內建的文字與圖片字、APK 內建的標題文字表尚未處理。錯誤訊息包 `lang_ja/errormessage/errormessage`（鍵是錯誤代碼）也用同一套流程，譯文放 `i18n/<語言>/lang/errormessage/errormessage.json`。改了文字包的伺服器程式後，儀表板（`savedata_server.py`）也要重新啟動，否則它複製進遊戲的資產清單和伺服器宣告的不同，遊戲會在啟動時出錯。

- **Main**：儀表板「遊戲文字」選單，切換後按「套用」重新啟動遊戲（同時把該語言的 UI 文字包複製進遊戲快取）。
- **Guest RE**：啟動器（輸入 IP／埠的畫面）選「遊戲文字」日本語或繁體中文，按「連線」時以 `GET /re/game-language?lang=` 向伺服器登記該裝置 IP 的語言，成功後才啟動遊戲；未登記的裝置是日文。

選擇存在 `server/game_language.json`（不進 Git）。譯文放在 `i18n/<語言>/fixed-data/<dataType>.json`，每個欄位同時記錄日文原文；原文改變時該欄位保留日文並在伺服器 log 提示。校對過的角色譯稿（Markdown）可用 `python i18n/import_chara_md.py <譯稿>` 轉成 JSON，服裝譯稿用 `python i18n/import_skin_md.py <譯稿.md 或 .json>`（同一段日文套用同一個譯文，空白的譯文不匯入）。UI 文字用 `python i18n/import_ui_json.py <texts.ui.outgame.json …>`：檔名是文字包路徑（點代替斜線），內容 `{"鍵": "譯文"}`；日文原文從原始文字包讀，佔位符（`{0}` 等）或標籤不一致的條目會被拒絕並列出，其餘照常匯入。`i18n/<語言>/claude_draft.json` 記錄 Claude 自己翻的 UI 鍵與服裝日文：匯入的檔案若列出其中某條卻沒有確認（留空、照抄日文或被拒絕），Claude 的譯文會被刪除改回日文；確認過的就從清單移除。

其餘遊戲資料（技能、能力、飾品、稱號⋯）和伺服器回應裡的文字用整句字典：`i18n/<語言>/dictionary/*.json` 是 `{"日文": "譯文"}`，只翻完全相同的整句（玩家名、留言不受影響）；句中的英雄名以 `{chara}` 代替，顯示時換回已校對的中文名（`server/text_dictionary.py`；新條目只認前後沒有接其他片假名的英雄名，避免ジュエル裡的「エル」被當成英雄）。伺服器把它套用到所有翻譯版的 fixed-data 與 msgpack 回應。`python i18n/dictionary.py export <資料夾>` 匯出待譯日文（每句一次），`python i18n/dictionary.py import <檔案…>` 檢查佔位符與標籤後匯入。`export <資料夾> --missing --blank <交回資料夾>` 只匯出目前字典還翻不到的句子（略過譯者刻意留空或保留原文的）。目前字典約 1 萬條（Antigravity 翻譯）。已校對的英雄、服裝表（101、102、109）只匯出它們譯文以外仍含假名的文字（例如技能等級說明；聲優名不翻），伺服器自己產生的劇情標題（プロローグ）也會匯出。

劇情與教學說明視窗在資產包裡：`scenario/data/<編號>.ab`（劇本開頭是字串表，指令用索引引用，只換字串不影響指令）和 `tutorial/dialogdata/`、`tutorial/commentatordialogdata/`（MonoBehaviour）。譯文放 `i18n/<語言>/assets/<資產包路徑>.json`，內容是該資產包的 `{"日文": "譯文"}`，和 UI 文字包走同一套流程（重建資產包、換資產清單、複製進遊戲快取；`server/asset_text.py`）。`python i18n/assets.py export <資料夾> [--missing]` 依每份約 4 萬字分成 `batch_NN/` 匯出（只有角色名的條目預填已校對譯名），`python i18n/assets.py import <檔案…>` 檢查後匯入。目前 576 個資產包全部有譯文（約 2.2 萬條，Antigravity 翻譯，2026-12-08 匯入）；檔名有空白的 `tutorial_item_weargemfragment _dialog.ab` 也照常處理（下載網址以 %20 編碼）。結算畫面 `result/*.ab` 與對戰活動提示 `ui/battleevent/*.ab` 是畫面 prefab，只換 TextMesh Pro 元件的 m_text，一樣走這套流程（譯文 Claude 依既有 UI 用語翻譯，共約 10 句）。附圖的教學視窗資產包另有 `.resS` 圖片檔，資產清單的 CRC 是資產包內所有檔案依序串接後的 CRC32。Guest RE 的啟動器（`client/guest_re/GuestUiText.java`）已接受這些路徑，但要重新建置 Guest APK 才會生效。

儀表板同步遊戲快取的 adb 呼叫次數固定：一個指令比對所有譯文檔的 md5，有差異的檔案放進一個暫存資料夾一次 push，再用一個指令複製進快取，最後再比對一次 md5。第一次複製全部劇情約 30 秒，之後啟動不到 1 秒。

遊戲字型 Rodin 是日文字型，約一成常用繁體字（絕、她、您⋯）會變成方框。`client/patch_zh_font.py` 把 Noto Sans TC（Windows 內建，wght 650）缺的 CJK 字補進 Rodin，原有字形不動，並開啟動態字型的多張圖集，輸出新的 `split_UnityDataAssetPack.apk`；Main 和標題選單修補一樣，在 root 模擬器上覆寫已安裝的 split（先備份原檔）；Guest RE 的 `build.py` 建置時預設就會套用（`--no-zh-font` 可略過）：

```powershell
python client/patch_zh_font.py <已安裝的 split> work/zh_font/split_UnityDataAssetPack.apk
```

直接寫在畫面元件裡的文字（選項畫面、關閉按鈕、下方選單⋯）不在文字表，而在同一個 split 的 MonoBehaviour 裡（約 2,200 條）。正式版沒有 type tree，`client/patch_zh_text.py` 直接改物件的原始資料：只換和已校對日文完全相同的字串欄位（4 位元組長度＋UTF-8＋補齊），物件名稱 m_Name 不動，其餘位元組照抄。`export <split> <資料夾>` 匯出待譯文字、`import <檔案…>` 檢查後併入 `i18n/<語言>/apk/builtin.json`、`patch <split> <輸出>` 產生譯文版。split 是整個安裝共用的，所以 Main 的儀表板啟動前依「遊戲文字」語言換 split（`server/apk_split.py`）：日文用 `work/zh_font/` 的字型版，中文用以它為底、自動重建到 `work/zh_text/<語言>/` 的譯文版；兩份都存在裝置的 `/data/local/tmp/festi-split/`，切換只是本機複製（約 2 秒），沒變時只多兩個 adb 指令。Guest RE 的建置尚未套用畫面文字。

## 目錄

| 目錄 | 內容 | Git |
|---|---|---|
| `server/` | 遊戲 API 模擬伺服器、存檔槽與儀表板、轉蛋、自訂對戰規則 | 原始碼 |
| `lobby/` | 區網共用房間、Prizm 大廳、DNS、原生對戰名單與房間設定 | 原始碼 |
| `client/` | 客戶端修補：Guest RE 與測試客戶端 APK 建置（`guest_re/`）、原生 DGS 建置與實驗腳本（`native_re/`）、購買掛鉤、資料包與 AI 修補 | 原始碼 |
| `research/` | 逆向分析用的 probe、Frida hook、反組譯工具、早期擷取腳本、Unity co-op 原型 | 原始碼 |
| `docs/` | 操作說明；`docs/history/` 是過去的交接與架構紀錄 | 文件 |
| `i18n/` | 遊戲文字譯文（目前繁體中文）與匯入工具 | 原始碼 |
| `data/` | 遊戲資產、快取種子、擷取回應、原始 APK、反組譯輸出 | 只在本機 |
| `work/` | APK 建置產物、實驗執行副本（`work/guest-re/`）、暫存 | 只在本機 |
| `work_report/` | 每日工作紀錄 | 只在本機 |

## 測試

```powershell
python run_tests.py
```

依序執行 `server`、`lobby`、`client`、`research` 的單元測試；也可只指定其中幾個，例如 `python run_tests.py lobby`。需要本機遊戲資料、擷取回應或憑證的測試，在缺少這些檔案時（例如剛 clone 下來）會顯示為 skipped，結尾會印出總數與跳過數。

## 文件

- [區網房間與啟動](docs/local-room-lobby.md)
- [原生 RE 多人對戰（兩台 MuMu 與原生 DGS）](docs/native-re-multiplayer.md)
- [區網存取與 DNS](docs/lan-access.md)
- [Guest RE 客戶端](docs/guest-re-prototype.md)
- [放在 seedbox 上（沒有 Main、透過 Tailscale）](deploy/seedbox/README.md)
- [過去的交接與架構紀錄](docs/history/)
