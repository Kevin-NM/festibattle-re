# FestibattleRE

フェスバ+（Festibattle）官方服務已於 2026-11-11 結束，這是私人保存專案。我們在本機重建了遊戲 API、存檔和自訂房大廳，讓原本的 Android 客戶端離線也能玩，還支援區網、Tailscale 的真人對戰和 NPC。

僅供私人保存與研究，與官方無關。本 repo 是原始碼、文件和譯文，**不含遊戲程式、資產、APK、憑證、帳號或存檔**，這些都留在本機。譯文檔裡有遊戲的日文原文，見〈[版權聲明](#版權聲明)〉。clone 下來後缺哪些、自己抓的檔案放哪裡，見 [docs/local-files.md](docs/local-files.md)。

## 能做什麼

| 功能 | PC 主機（MuMu） | 手機連 PC | 手機連 seedbox |
|---|---|---|---|
| 登入、主頁、劇情、轉蛋、商店 | ✅ | ✅ | ✅ |
| 存檔管理、引き継ぎコード（儀表板） | ✅ | ✅ | ✅（需密碼） |
| 日文／繁體中文 | ✅ | ✅ | ✅ |
| 自訂房、房碼加入 | ✅ | ✅ | ✅ |
| 對戰（真人、NPC） | ✅ | ✅ | ❌ |
| 頭像編輯器（含合作英雄 3D 模型） | ✅ | ✅ | ✅ |
| 英雄任務（只能看，不能領獎） | ✅ | ✅ | ✅ |

對戰要用遊戲原本的對戰伺服器（原生 DGS），它只能跑在 Android 上，所以要開戰，主機必須是有 MuMu 的 Windows PC。seedbox 這類 Linux 主機只能開大廳和房間，不能開戰。

PC 主機的對戰另外需要一套 Android 端的 DGS 環境，這部分還沒有自動化，見 [docs/native-re-multiplayer.md](docs/native-re-multiplayer.md)。

## 三種玩法

1. **PC 主機**：Windows PC 跑 MuMu 和 `start.bat`。Main 模擬器就是主機玩家。
2. **手機或第二台 MuMu 連 PC**：裝 Guest RE（獨立套件 `re.fest.guest`），在啟動器填 PC 的區網或 Tailscale 位址。
3. **手機連 seedbox**：Linux 主機以 `--standalone` 跑伺服器，手機透過 Tailscale 連線。見 [deploy/seedbox/README.md](deploy/seedbox/README.md)。

Guest RE 有兩種安裝檔：
- 分割安裝包 `.apks`，約 5.6 GB，用 SAI 安裝。
- 單一 APK，約 334 MB。第一次連線時，遊戲資料由伺服器簽發的限時網址下載，可以放在 Cloudflare R2 的私有儲存桶。

## 開始使用

- clone 後還缺的檔案和放置位置：[docs/local-files.md](docs/local-files.md)
- PC 主機的需求、第一次設定、啟動、帳號：[docs/setup.md](docs/setup.md)
- 建置 Guest RE（手機用的客戶端）：[docs/guest-re-prototype.md](docs/guest-re-prototype.md)
- Linux 主機、Tailscale、R2：[deploy/seedbox/README.md](deploy/seedbox/README.md)
- 給朋友的安裝步驟：[docs/friend-install.md](docs/friend-install.md)

## 已知限制

- **seedbox 不能對戰**：自訂房的 NPC 按鈕會出現，但按開始也打不起來。
- **英雄任務只能看**：遊戲沒有離線取得資源的玩法，任務進度依存檔的等級和絆計算；出戰、勝利類任務固定為 0。每位英雄專屬的第三個戰鬥任務，以及諾亞的第二組任務，都還沒做。
- **合作英雄的 3D 頭像一開始偏右下**：鏡頭位置是遊戲程式依模型算的，主資料裡沒有每位英雄的構圖設定。進編輯器後用雙指拖回來即可。
- **Main 的畫面內建文字**（`i18n/zh-TW/apk/builtin.json`）要重建 split 才會更新；Guest RE 的建置還沒套用這些文字。

## 目錄

| 目錄 | 內容 | Git |
|---|---|---|
| `server/` | 遊戲 API 模擬伺服器、存檔與儀表板、轉蛋、任務、自訂對戰規則 | 原始碼 |
| `lobby/` | 共用房間服務、Prizm 大廳、裝置轉接、原生對戰名單與房間設定 | 原始碼 |
| `client/` | 客戶端修補：Guest RE 建置（`guest_re/`）、原生 DGS（`native_re/`）、字型與文字修補、購買掛鉤 | 原始碼 |
| `deploy/seedbox/` | Linux 主機部署腳本、R2 金鑰設定 | 原始碼 |
| `i18n/` | 繁體中文譯文與匯入工具 | 原始碼 |
| `research/` | 逆向分析用的 probe、Frida hook、反組譯工具、Unity co-op 原型 | 原始碼 |
| `docs/` | 說明文件 | 文件 |
| `data/` | 遊戲資產、快取種子、擷取回應、原始 APK、IL2CPP dump | 只在本機 |
| `server/certs/`、`server/*.json` | 憑證、私鑰、帳號身分、存檔、設定 | 只在本機 |
| `work/` | APK 建置產物、實驗用副本、暫存 | 只在本機 |
| `work_report/` | 每日工作紀錄 | 只在本機 |

`.gitignore` 採白名單：只有列出的原始碼和文件會進 Git。新增檔案前，先確認它不含帳號、金鑰、位址或遊戲資料。

## 測試

```powershell
python run_tests.py
```

會依序執行 `server`、`lobby`、`client`、`research` 的單元測試，也可以只跑其中幾個，例如 `python run_tests.py lobby`。缺少本機遊戲資料或憑證時（例如剛 clone 下來），需要它們的測試會顯示為 skipped。

## 文件

- [Clone 之後還缺什麼](docs/local-files.md)
- [PC 主機設定與啟動](docs/setup.md)
- [共用房間服務（PC 模式、standalone 模式）](docs/local-room-lobby.md)
- [架構：原本的服務和本專案怎麼取代](docs/architecture.md)
- [對戰、NPC 與房內設定](docs/native-re-multiplayer.md)
- [讓原版客戶端從區網連進來（DNS）](docs/lan-access.md)
- [Guest RE 客戶端與建置](docs/guest-re-prototype.md)
- [遊戲文字語言與翻譯流程](docs/i18n.md)
- [放在 seedbox 上（Tailscale、R2、儀表板）](deploy/seedbox/README.md)
- [朋友安裝說明（範本）](docs/friend-install.md)
- [扭蛋篩選：入口與原生修補選項](docs/gacha-filter-native-entry.md)
- [給 AI 代理的工作說明](AGENTS.md)（Claude Code 讀 [CLAUDE.md](CLAUDE.md)，它會引入 AGENTS.md）

## 版權聲明

- フェスバ+（Festibattle）的遊戲程式、角色、文字、圖像、音樂、商標等，著作權和相關權利都屬於 COLOPL, Inc.。合作角色屬於各自的權利人。
- 本專案是玩家在官方服務結束後所做的保存與互通研究，**與 COLOPL, Inc. 及各權利人無關**，沒有取得授權或背書，也不用於商業目的。
- 本 repo 收錄的官方內容：
  - `i18n/` 譯文檔裡的日文原文，以及以它為基礎的繁體中文譯文。內容是 UI、劇情、主資料的文字，見 [i18n/README.md](i18n/README.md)。
  - 程式碼和文件裡為了互通而引用的類別名稱、API 路徑、位址和少量反組譯片段。
- 本 repo **不收錄**遊戲的程式、資產包、圖像、音樂、主資料檔或擷取的 API 回應。要執行，必須自己合法取得這些檔案（見 [docs/local-files.md](docs/local-files.md)）。
- 權利人如果要求移除任何內容，會配合處理。
- 本專案自己撰寫的程式碼和文件，目前沒有指定開源授權條款。
