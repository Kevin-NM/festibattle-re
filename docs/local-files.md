# Clone 之後還缺什麼

GitHub 上只有原始碼和文件。要跑伺服器、建置 APK，還需要下面這些檔案。它們都被 `.gitignore` 排除，不會進 Git。

執行 `python run_tests.py`：缺少必要檔案時，需要它們的測試會顯示為 skipped，並列出缺了哪一項（清單在 `server/local_data.py`）。

本專案只支援一個版本：客戶端 **2.12.2**、資產清單 `manifest_193c75084c49f19c927aefc9762f3655.abbm`、`libil2cpp.so` 的 SHA-256 為 `86afc9a5…`。其他版本的檔案放進來，雜湊或偏移對不上，伺服器和建置工具會拒絕。

## 1. 遊戲原始檔案（自己抓的放這裡）

| 檔案 | 放在 | 用途 | 需要嗎 |
|---|---|---|---|
| 原版 APK：`base.apk`、`split_config.arm64_v8a.apk`、`split_UnityDataAssetPack.apk` | `data/apk/` | 建置 Guest RE、字型與文字修補 | 建置時需要 |
| 遊戲資產包與資產清單 | `data/assets/a/`（例如 `a/__manifests/manifest_<雜湊>.abbm`、`a/character/…_<版本>.ab`） | 伺服器提供資產、轉蛋、地圖、譯文重建、Guest 資產分割檔 | **必要** |
| 固定資料（主資料）`101.msgpack` 等 | `data/assets/api/fixed-data/load/` | 英雄、道具、任務等主資料 | **必要** |
| 內容資源 | `data/assets/contents/` | 內容下載 | **必要** |
| 從 APK 取出的 `libil2cpp.so`、`global-metadata.dat` | `data/extract/` | 研究、原生修補 | 選用 |
| IL2CPP dump（Il2CppDumper／Cpp2IL 輸出） | `data/dump/` | 研究用 | 選用 |

資產用 CDN 的路徑格式，就是 `a/<路徑>_<版本>.ab`。手機快取裡的檔名是 `<路徑>.ab.<版本>`，從手機備份拿出來的檔案要先改名，對應規則見 `server/ui_text.py` 的 `cache_name`。各資料夾的細節見 [data/assets/README.md](../data/assets/README.md)。

## 2. 停服後已經抓不到的

| 檔案 | 放在 | 說明 |
|---|---|---|
| 官方 API 回應擷取 | `data/capture/raw/`（`*.json` 和同名的 `*.res.bin`、`*.req.bin`） | **必要**。伺服器的回應都以這些擷取為底，例如 `0004_api_user_top.res.bin`。只能在官方服務還在時用 mitmproxy 抓。格式和匯出方法見 [data/capture/README.md](../data/capture/README.md) |
| 封存的帳號身分 | `server/account.local.json` | 從擷取裡的 register／login／top 回應取出 loginId、token、userId，格式照 `server/account.example.json`。沒有這個檔案，伺服器會用佔位身分啟動 |
| 角色資料庫 | `data/chara_lib.json` | 用 `python research/scripts/build_chara_lib.py` 從擷取產生，自訂對戰會用到 |

沒有擷取，伺服器就無法回應遊戲。這是最難補的一項。

## 3. 自己產生的

| 檔案 | 放在 | 怎麼產生 |
|---|---|---|
| API 的 CA：`apica.crt`、`apica.key` | `server/certs/` | 自己用 OpenSSL 建一個 CA，見下方範例 |
| API 伺服器憑證：`all_leaf.key`、`all_fullchain.crt`（葉憑證加上 CA） | `server/certs/` | 用 CA 簽發，SAN 要涵蓋 `*.gvg.colopl.jp`。設定檔是 `server/certs/ext_all.cnf`，它也被排除在 Git 外，內容見下方 |
| 房間服務金鑰：`prizm.key`、`prizm.crt` | `server/certs/` | 自簽一組即可，`prizm.crt` 也是測試檢查的必要檔 |
| Guest 用房間服務憑證：`prizm_guest.crt` | `server/certs/` | `python server/make_prizm_cert.py server/certs/prizm_guest.crt <區網位址> <Tailscale 位址…>` |
| 對戰 DTLS 的 CA：`guest_dtls_ca.crt` | `server/certs/` | 從已安裝的客戶端取出，見 [native-re-multiplayer.md](native-re-multiplayer.md)〈憑證〉 |
| Guest RE 簽章金鑰 | 自訂，建議放 `work/guest-re/` | `keytool -genkeypair -alias guest-re …`；密碼用環境變數 `GUEST_RE_KS_PASS` 提供 |
| 本機設定 | `server/settings.local.json` | 照 `server/settings.example.json`，只留要改的項目 |
| 存檔、轉蛋狀態、登入紀錄、語言設定（`slots.json`、`gacha_state.json`、`accounts.json`、`game_language.json`） | `server/` | 伺服器第一次執行時自動建立 |
| 譯文版資產 | `data/i18n_assets/` | 伺服器自動重建 |

API 憑證範例（在 `server/certs/` 執行）：

```sh
openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -keyout apica.key -out apica.crt -subj "/CN=Festibattle Revival API CA/O=local/C=JP"
openssl req -newkey rsa:2048 -nodes -keyout all_leaf.key -out all_leaf.csr -config ext_all.cnf
openssl x509 -req -in all_leaf.csr -CA apica.crt -CAkey apica.key -CAcreateserial -days 3650 -extfile ext_all.cnf -extensions v3_req -out all_leaf.crt
cat all_leaf.crt apica.crt > all_fullchain.crt
openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -keyout prizm.key -out prizm.crt -subj "/CN=10.0.2.2"
```

`ext_all.cnf` 的內容：

```ini
[req]
distinguished_name=dn
prompt=no
[dn]
CN=gvg.colopl.jp
[v3_req]
subjectAltName = DNS:api.gvg.colopl.jp,DNS:asset.gvg.colopl.jp,DNS:image.gvg.colopl.jp,DNS:app.gvg.colopl.jp,DNS:*.gvg.colopl.jp,DNS:gvg.colopl.jp
keyUsage = critical,digitalSignature,keyEncipherment
extendedKeyUsage = serverAuth
```

**換了 CA，就要重建 Guest RE**：建置時 `--web-ca` 指向新的 `apica.crt`，`--prizm-cert` 指向新的 `prizm_guest.crt`。用別組 CA 建的 APK 連不上你的伺服器，反過來也一樣。要讓朋友直接用你建好的 APK、改連他自己開的伺服器，他就需要你的 CA 私鑰。

## 4. Main 模擬器（PC 主機才需要）

Main 是 MuMu 裡的原版客戶端，要對戰也需要原生 DGS。準備步驟目前沒有自動化腳本：
- 需要 root 的 MuMu，把 `apica.crt` 裝進系統信任庫，並把遊戲網域導到本機伺服器。
- 要裝替換過 DTLS CA 的客戶端。
- 過程記錄在 [native-re-multiplayer.md](native-re-multiplayer.md) 和 [history/revival_architecture.md](history/revival_architecture.md)。

只開大廳、不對戰的話，不需要 Main，見 [deploy/seedbox/README.md](../deploy/seedbox/README.md)。

## 5. 建置產物

`python client/guest_re/build.py …` 和 `one_apk.py` 產生的 APK、`.apks`、資產包，都輸出到 `work/`（不進 Git）。指令和參數見 [guest-re-prototype.md](guest-re-prototype.md)。
