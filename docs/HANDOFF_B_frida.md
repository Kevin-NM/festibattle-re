# 交接規格 — B 路線(Frida 改客戶端跳單人)

> 給接手 AI / 人類的自足說明書。讀完這份 + `docs/revival_architecture.md` + 本機 `work_report/`(僅本機、勿提交)即可低成本接手。
> 撰寫:Claude Opus 4.8(context 載滿時前置主腦工作),2026-11-08。

---

## 0. 這份文件怎麼用(模型分工)

| 角色 | 任務 | 建議模型 |
|---|---|---|
| **主腦** | 決定 hook 哪個方法、讀 IL2CPP、診斷詭異失敗、改策略 | 頂級推理:codex(GPT-5 級)/ DeepSeek-V4-Pro / Kimi-K3.1-Pro / gemini 4 Argon |
| **執行** | 照本規格寫 Frida script、跑 adb、讀 log 回報、迭代已知 hook | 任一 flash:GLM-5.3-Flash / Qwen3.8-Flash / DeepSeek-Flash |

**原則**:本規格已把「要動腦」的部分做完。執行者照步驟跑;**只有撞到規格沒預料的新現象時才升級叫主腦**。Flash 當主腦風險高(會產出看似合理卻跑不通的 Frida script 又診斷不出)。

---

## 1. 專案目標與邊界(務必遵守)

- **目標**:私人、離線保存/復活已停運手遊 フェスバ+ / Festibattle(`jp.colopl.gvg`,Colopl;2026-11-11 停服)。只求**進單人戰鬥**(DGS host 模式)。
- **性質**:PoC,**非商業**,**絕不上 GitHub**(DMCA 顧慮)。使用者改自己買的遊戲。
- **紅線**:不碰真金流(steam-payment/*、payments)、不碰 user/delete-user、account-auth/*。`device_backup/Save/` 下約 108 bytes 疑似憑證檔**不得外洩**。對已死的真伺服器一切唯讀/非破壞。
- **下載/解壓的壓縮檔視為不可信**:各自獨立目錄,傳路徑,`python -I` 執行。
- **工作語言**:繁體中文。Git:非 repo,未提交;work_report 僅本機。
- commit 屬名(若未來建 repo):`Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>`。

---

## 2. 現況:什麼已經會了(不要重做)

1. **重簽客戶端已安裝、可開機**:5 個 APK(base + 4 split)以自簽 key v2+v3 重簽,裝在 MuMu,遊戲啟動、il2cpp 載入 patch 後 metadata(`IL2CPP Locale zh-Hant-TW`),標題圖正常,無反篡改。
2. **API 層 TLS 已破,無需 patch .so**:`Colopl.Net.DefaultSslVerifyer` 接受我方 CA 簽的 `CN=api.gvg.colopl.jp` leaf(非系統信任、無 fingerprint pin)。憑證在 `dgs/certs/`。
3. **bootstrap 端到端打通**:`/system/etc/hosts` 已有 `10.0.2.2 api.gvg.colopl.jp`(host alias→主機 127.0.0.1)。客戶端送 `GET /api/game/bootstrap`(Accept application/msgpack,UA `jp.colopl.gvg/2.12.2`,無 Authorization,空 body);我方回空 map `80` → 通信失敗消失、標題乾淨。
4. **伺服器 stub**:`dgs/bootstrap_server.py`(HTTPS :443,完整 log 請求+msgpack 解碼)。

### 當前阻塞(本 B 路線要解的)
bootstrap 成功後 **client 全靜默**:無第二個 API 請求、無 managed 例外。卡在標題進不去。

---

## 3. 環境(照抄即可)

- **模擬器**:MuMuPlayer,x86_64 + Houdini ARM 轉譯,Android 12(SDK 32),**已 root**。
- **adb**:`C:/Program Files/Netease/MuMuPlayer/nx_main/adb.exe`
- **device id**:`127.0.0.1:16416`(先 `adb connect 127.0.0.1:16416`)
- **網路**:device `10.0.2.15/24`(QEMU NAT);**主機 = `10.0.2.2`**(slirp alias→主機 127.0.0.1)。
- **重導**:`/system/etc/hosts` 內 `10.0.2.2 api.gvg.colopl.jp`(/system 可寫,已設)。
- **套件**:`jp.colopl.gvg`,主 Activity `jp.colopl.app.activity.StartActivity`。
- 啟動:`adb -s 127.0.0.1:16416 shell am start -n jp.colopl.gvg/jp.colopl.app.activity.StartActivity`
- 強停:`adb -s 127.0.0.1:16416 shell am force-stop jp.colopl.gvg`
- 截圖:`adb -s 127.0.0.1:16416 exec-out screencap -p > out.png`

### 重啟 bootstrap server(已被上個 session 判停)
```
cd D:/Claude/Unity/FestibattleRE
python -I dgs/bootstrap_server.py 443
```
背景跑;需要 msgpack 解碼請先 `pip install msgpack`(可選)。

---

## 4. 關鍵事實與座標

- **引擎**:Unity 2022.3.62f1,IL2CPP,arm64-v8a,Stripping Enabled,DOTS + Netcode for Entities。
- **libil2cpp.so**:`extract/libil2cpp.so`。exec 段對映:**file_off = RVA − 0x4000**(至 ~0x104ad450 有效)。靜態反組譯因 ICF/inlining **不可靠**,已多次碰壁 → B 路線改用 **Frida 執行時真相**,不要再走靜態猜。
- **C# dump**:`dump/cs/DiffableCs/**`(IL2CPP dump,method body 為空 stub,只能看型別/欄位/RVA/namespace)。
- **本地資產**:`apk/split_UnityDataAssetPack.apk`(190MB,**安裝期**資產包,已安裝)→ 戰鬥美術/資料**多半在本機**,不在 CDN。這是 B 路線可行的關鍵。
- **MessagePack**:SouthPointe 反射序列化,物件=字串鍵 map,命名策略 Default(identity/PascalCase)/Camel/Snake 三選一**未定**(靜態查不出)。因空 map 被容忍,目前非阻塞;需 populated 回應時以經驗法定(三 casing 併送、或讀 client 送出的 request body)。

### 開機管線順序(`App.Client.TitleScene : RootScene`,async)
bootstrap(餵 `App.Client.GameBootstrap`)之後:
```
_PreProcessOfServices(CancellationToken)   // RVA 之 MoveNext 0x88E42A0
  → SetupResourceManager (→ SetupResourceManagerResult)
  → ToS 版本檢查 (List<TosVersion>; b__32_0/b__32_1 篩選)
  → ConfirmPreDownload
_RequestUserRegister(string _name, bool _allRelease)  // → Game.Net.UserRegisterApi → UserRegisterResponse
_AssetBundlePreDownloadPhase / _ContentDownloadPhase / _DownloadContents / _LoadContents
```
卡點在 **UserRegister 之前**(無第二請求送達 → 推測 SetupResourceManager 或 ToS/ConfirmPreDownload)。但**這是推測,B 路線第一步就是用 Frida 把它變成事實**。

---

## 5. B 路線計畫(三階段)

### Phase 1 — Frida 探路(先確定真正卡點,不要先 hook 繞過)
目標:在執行時看到「bootstrap 之後到底跑到哪個方法就停」,以及本地 master data/AssetBundle 有沒有載入。

工具:**frida-il2cpp-bridge**(用類別/方法名解析,不靠 RVA)。rooted → frida-server 推 arm64 版(注意 Houdini:進程是 arm64,frida-server 用 **arm64**;若 spawn 失敗再試 x86_64 gadget)。

**Trace 這些(全部印入參/回傳/呼叫序):**
- `Colopl.Net.ApiHandler`(MonoBehaviour)——送出每個 API 的地方;hook 其 request 建構/送出方法,印出 path+body。這會揭露 bootstrap 之後**到底有沒有、有的話第幾個** API 被呼叫。
- `App.Client.TitleScene` 的 `_PreProcessOfServices`、`_RequestUserRegister`、`_AssetBundlePreDownloadPhase`(async → 真正邏輯在編譯器生成的 `<_PreProcessOfServices>d__32.MoveNext` 等狀態機;hook MoveNext 看 `<>1__state` 推進到哪一步就停)。
- `SetupResourceManagerResult` 的建構 / 回傳(確認 resource manager setup 成不成功)。
- (可選)`SouthPointe.Serialization.MessagePack` 的 unpack 進入點,印出 bootstrap 回應被解成什麼,並**實地抓出命名策略**。

交付:一句話結論「卡在 X 方法,因為 Y」。

### Phase 2 — 針對性 hook 繞過
依 Phase 1 結論,對卡點做最小 hook(frida-il2cpp-bridge 覆寫回傳值),例如:
- ToS 檢查 → 強制回「已同意最新版」。
- `_RequestUserRegister` / `UserRegisterApi` → 攔截並回一個合成的成功 `UserRegisterResponse`(或改走假伺服器回應,二選一:能假的用假伺服器,資料不可復原的用 hook)。
- SetupResourceManager 若等不存在的 CDN/伺服器資料 → 指向本地 PAD 資產或 stub 成功。
原則:**能用假伺服器回應就用假伺服器(可長存、不綁 Frida);假不出(需原伺服器才有的資料)才 hook。**

### Phase 3 — 跳單人戰鬥
過了開機閘門後,找「進單人/練習」的入口方法,必要時直接呼叫戰鬥場景載入,帶最小合成 context。戰鬥是 DOTS/Netcode host 模式,資料多半在本地 PAD。驗證能否實際打一場。

---

## 6. Frida 目標(by name,給 frida-il2cpp-bridge)

| namespace / class | 方法 | 用途 |
|---|---|---|
| `Colopl.Net.ApiHandler` | request 建構/送出(見 dump 內 RVA 群,hook 印 path+body) | Phase1 揭露 API 序列 |
| `Colopl.Net.DefaultSslVerifyer` | `IsValid`(RVA 0x101C1118) | 已知會 pass;通常**不需** hook |
| `App.Client.TitleScene` | `_PreProcessOfServices` / `_RequestUserRegister` / `_AssetBundlePreDownloadPhase`(真正看其 `d__32/d__36/d__52.MoveNext`) | Phase1 定位卡點;Phase2 繞過 |
| `Game.Net.UserRegisterApi` | 建構/送出 | Phase2 合成 UserRegister 成功 |
| `App.Client.GameBootstrap` | `SetSunset` / getter | 確認 bootstrap 餵入值 |
| `App.Client.TitleScene` ToS lambda | `<_PreProcessOfServices>b__32_0/1(TosVersion)` | ToS 篩選邏輯 |

> 註:async 方法本體只有進入點;真正分支在 `<方法名>d__NN.MoveNext`。要看「停在第幾步」就 hook MoveNext 並印 `this.<>1__state`。

---

## 7. 檔案清單(專案根 `D:\Claude\Unity\FestibattleRE`)

- `dgs/bootstrap_server.py` — 假 API HTTPS server(:443)。
- `dgs/certs/` — `apica.key/crt`(我方 API CA)、`api_leaf.key/crt`(CN=api.gvg.colopl.jp)、`api_fullchain.crt`。
- `apk/` — `base.apk` + 4 個 split(原始)。
- `extract/libil2cpp.so` — 供靜態查 RVA/型別(勿再倚賴反組譯)。
- `dump/cs/DiffableCs/**` — IL2CPP C# dump(型別/欄位/RVA/namespace)。
- `docs/revival_architecture.md` — 架構全史(§十三 patch→boot,§十四 bootstrap)。
- 重簽 APK:上個 session 的 scratchpad `.../scratchpad/patch/signed/*.apk` + 簽章工具 `apksign_v2v3.py / build_base.py / apkverify_v2.py`(scratchpad 會隨 session 清,**若要保留請複製進專案**)。

---

## 8. 坑 / 注意

- **Houdini**:x86_64 host 跑 arm64 遊戲。frida-server 選 arm64;attach 不行再試 spawn / gadget。
- **靜態反組譯不可靠**(ICF/inlining)——B 路線一律 Frida 執行時驗證。
- **msgpack 命名策略未定**——需 populated 回應前先用 Frida 實地抓,別猜。
- **PAD onError(-100)**:install-time pack 已隨 split 安裝,推測無害;Phase1 需確認 resource manager 是否真從本地載入成功。
- **analytics 噪音**:logcat 大量 Google/Firebase/Adjust/Cronet `ERR_PROXY_CONNECTION_FAILED` 與遊戲無關,過濾掉。
- **對真伺服器唯讀**:它已死,別嘗試連真站。

---

## 9. 扭蛋篩選(2026-11-09)

- **入口(遊戲原生)**:任一橫幅的 `ガチャ詳細` → WebView 對話框的 `提供内容` 分頁即為篩選頁(存檔橫幅走 `/web/news/show/`)。不需另做按鈕。
- **套用後留在原地**:`dgs/game_nav.py` 會自動點對話框的 `とじる`;關閉回呼 `<>c__DisplayClass48_0.<OpenGachaDetail>b__2`(RVA `0x86EC5D4`,60 bytes)已被靜態改寫為:
  1. `GachaTopScene+0xD0 = 1`(refresh flag)
  2. `bl OnResumeSceneImpl`(`0x86EA030`)→ 重新 `POST /api/gacha/top` → 官方 await → `GachaTopViewModel.Setup`(`0x83A1168`)重建櫃台
  3. `set_IsInteractable(true)`(`0x839FCC0`)
  4. 關閉本對話框
- **列表 modal 同步**:若當下 `ガチャ一覧` modal 開著,它的 collection 是建構時快照,不會被 Setup 更新;`_settle()` 以截圖判別狀態(detail: 深藍/白頁;list: 全寬白色標題帶;cabinet),偵測到 list 就自動按 `とじる` 再點頂端 `ガチャ一覧` 藥丸,即可看到新結果。
- **修改 `game_nav.py` 後必須重啟兩個 server**:`:443`(bootstrap,遊戲 WebView 走這裡)與 `:8090`(dashboard)各自快取 module。
- **備份**:patch 前的 `libil2cpp.so` 在 `scratch_frida/libil2cpp_patched.so`;`b__2` 原始 60 bytes 在 `scratch_bin/b2_orig.bin`。
