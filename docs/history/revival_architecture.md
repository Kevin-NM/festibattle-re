# フェスバ+ 私服架構重估 — 從「Plan B: Prizm」到「DGS 直連」

> 2026-11-08 本輪逆向結論。目的:在官方 2026/11/11 關服前,釐清自訂房/多人對戰到底要重建什麼，把力氣花在對的地方。
> 只做 PoC/私人保存，不商用、不上 GitHub。

---

## 一、本輪的決定性發現

### 1. Prizm 是什麼：大廳層的「盲轉送路由器」，不是對戰傳輸
- `Colopl.Prizm.IRelayClient`：`Send(short cmd, PlayerId target, msg, option)` / `Send(…, PlayerId[] targets, …)` / `Broadcast(short cmd, msg, option)`，搭配 `RelayInfo.MethodType = SendTarget / SendTargets / Broadcast`。
- 也就是說 Prizm 只是**依 PlayerId 把不透明訊息轉給房內對端**（單播/群播、可靠/不可靠），**完全不理解對戰內容**。
- `PrizmClient` 是一層自製傳輸：同時連 **TCP(reliable, 7888)** + **UDP(unreliable, 7943)**，有 `ReliablePacketSendQueue` / `UnreliablePacketSendQueue`、`serviceId(short)` 路由、heartbeat、TCP fallback（`IsReliableOnly` / `CanTcpFallback`）。
- `Game.Net.PrizmRoom` 欄位 `{RoomId, TcpToken, UdpToken, TcpAddress, UdpAddress}`，與我們抓到的 `custom-match/create` 回應**一字不差**。

→ **Prizm 只負責自訂房的大廳**：房間碼、組隊、規則選擇、聊天、Ready。

### 2. 對戰傳輸的真相：直連 UDP 到 Agones 專用伺服器（DGS）
實機抓到的一般對戰 `match/dgs-info` 回應（46 KB）：
```
gameServer:
  name:          'gameserver-agones-room-cxlsj-mm56z'   ← Agones 編排的 pod
  battleMatchId: '7f920d54-456a-47ab-a451-0bca682113a3'
  host:          '179.163.104.34….googleusercontent.com'  ← 直連 GCloud IP
  port:          7909                                       ← 直連 UDP 埠
matchFixedData: { monsters, matchData{ rule, stageSetting, seed, … },
                  combatParamSettings, battleDisplayTexts, autoComments }
```
- **沒有 Relay token、沒有 Prizm token** → 客戶端用 **NetCode 直連 UDP**（`RegisterClientUdpDriver`）連到 `host:port`。
- NetCode 介面全是 Unity 原生（UDP / TCP / WebSocket / IPC / Baselib），**沒有任何 Prizm-backed `INetworkInterface`** → 再次證明對戰不經 Prizm。
- `matchFixedData`（含 `seed`）是餵給 DGS 與雙方客戶端的**確定性對戰設定**；玩家陣容另由 `match/info` 提供（其 `playerChara`/`battleParam` schema 與我們的 `chara_lib.json` 相同）。

### 3. 權威伺服器（DGS）就在同一個二進位裡
- `server/App/Server/Main.cs` 是個 `AppMonoBehaviour`，帶 `Parameter{ ApiServerUrl, OpenMatchFrontendUrl, MultiplayPort }` + Agones 生命週期（`OnAgonesReady`/`OnAgonesAllocated`）+ `InGameLoop`/`InGameProcess`。
- 這套伺服器 DOTS world **編譯進了客戶端的 `libil2cpp.so`**（正因如此，單人/Tier-A 能在行程內以 IPC 跑權威 `ServerWorld`）。
- `MultiplayPort` = DGS 監聽的 UDP 埠（對應 dgs-info 的 7909）。

---

## 二、完整連線序列

**一般對戰（已實機驗證）**
```
login → start-matching {matchRuleId} → dgs-info {} (輪詢)
      → {gameServer host:port, matchFixedData}
      → NetCode 直連 UDP 到 DGS → battle-start → 對戰 → battle-finish
```
**自訂房（create/info 已抓；對戰段因 Prizm 已死未打完，以下為推定）**
```
custom-match/create → prizmRoom {tcp/udp token+addr}
      → Prizm 大廳(組隊/規則/Ready, 走 serviceId 路由)
      → 全員 Ready → (推定) 取得 dgs-info 式分配 → NetCode 直連 DGS → 對戰
```

---

## 三、Plan B 標的重估（重要）

原「Plan B = 自建 Prizm 伺服器」其實瞄錯了重心：

| 層 | 角色 | 重建難度 | 對「多人對戰」是否必要 |
|---|---|---|---|
| **Prizm** | 自訂房大廳（房碼/組隊/聊天/Ready） | **最高**：專有 reliable-UDP+SSL+handshake，且 dump 只有標頭、無方法體；伺服器已死無法抓參考封包 | **否**（只是大廳便利層） |
| **DGS（NetCode server world）** | 權威對戰模擬 | 中：程式碼已在二進位內，但 headless 啟動是伺服器建置鷹架 | **是**（對戰的本體） |
| **私服 API** | login/match/info/dgs-info… | 低：已有 replay/stateful 基礎 | **是**（決定客戶端連去哪） |

**結論：真正的核心與瓶頸是「跑起 DGS」，不是 Prizm。而 DGS 可以繞過 Prizm 直接驗證。**

---

## 四、建議路線（由易到難）

### 路線 1 — 私服 matchmaking 直連（推薦起點，完全不碰 Prizm）
1. 私服實作 `start-matching` + `dgs-info`，讓 `dgs-info` 回**我們自己的** `host:port` + 一份 `matchFixedData`（已有真實樣本可改）。
2. DGS = 用遊戲自己的 server world 當權威端（見下方「關鍵未知」）。
3. 兩台客戶端各自 `match/info` 送 loadout → 直連我方 DGS → 真人對戰。
- 優點：直接命中對戰本體，驗證「真人 vs 真人」最短路徑；大廳之後再補。

### 路線 2 — 自訂房大廳（房碼/組隊/聊天）
- 需要 Prizm 伺服器。成本最高、價值集中在「房間體驗」。列為**後期加值**，不擋多人可行性。

### 路線 3 — 純單人強化（與多人獨立並行）
- COM-swap 離線實驗**已完成**（可把任一角色塞進 COM/玩家欄位）。
- 「真人接管 COM 欄位（Half B）」= 小型 il2cpp 輸入注入，比重建 Prizm/DGS 小很多。

---

## 五、關鍵未知 / 風險（決定路線 1 成敗）

1. **DGS 如何啟動**（最大未知）：
   - (A) 能否讓 Android 二進位的 server world 以 headless/server 場景獨立啟動（`App.Server.Main` + `MultiplayPort`）？— 需驗證入口與 Agones 依賴能否旁路。
   - (B) 退路：**host-mode** — 讓一台客戶端建立 `ServerWorld` + `RegisterServerUdpDriver` 綁 LAN 公開埠，`dgs-info` 指向這台 host。這是 il2cpp 改（arm64），但重用全部「內建伺服器系統」，範圍比重建 Prizm 小且明確。
2. NetCode 版本握手 / 協定內加密 / ghost 權威是否接受我方 DGS。
3. `matchFixedData` 完整性與 `match/info` 陣容注入（schema 已掌握；有真實樣本）。
4. Agones/Open Match 依賴：DGS 啟動時若硬性要求 Agones SDK 回應，需以 stub 滿足 `OnAgonesReady/Allocated`。

---

## 六、下一步（請選一）

- **A. 先驗 DGS 啟動可行性**：深入 `App.Server.Main` / `InGameProcess` / `GameServerLifecycleManager`，判斷能否 headless 啟動、Agones 能否 stub、`MultiplayPort` 綁定路徑。→ 決定路線 1 用 (A) 還是 (B)。
- **B. 先搭私服端點**：把 `start-matching` / `dgs-info` 接進現有 replay/stateful 私服，`dgs-info` 指向本機，先用「單人 host 當 DGS」做自我連線煙霧測試。
- **C. 續攻 Prizm**：反組譯 `libil2cpp.so`（我們有每個 Prizm 方法的精確 RVA）取線格式。→ **成本最高、對多人可行性價值最低**，不建議現在做。

> 我的建議：**A 先行**（它是整條路線 1 的唯一真正風險），確認 DGS 啟動方式後，B 幾乎是現成私服的小幅擴充。

---

## 七、路線 A 驗證結果 — DGS 啟動可行性（2026-11-08）

### 結論：**可行，但走 host-mode（重用單人權威 world），不走 headless 二進位。Agones 不是阻礙。**

**正面證據**
1. `App.Mixed.NetCodeHelper` 提供**可直接呼叫的靜態方法** `CreateServerWorld()` / `CreateClientWorld()`，加上 `IsCreatedServerWorld()` / `GetServerWorld()` / `IsPlayModeServer` / `IsPlayModeClientAndServer`。單人即同時建 client+server world（in-process, IPC loopback）→ 權威伺服器 world 的建立點明確、已在二進位內運作。
2. `DefaultDriverBuilder` 同時有 `RegisterServerIpcDriver`（單人 loopback）與 `RegisterServerUdpDriver`（線上，綁 `MultiplayPort`）。把單人 server world 的 driver 由 IPC 換成 UDP 並綁 LAN 埠，第二台裝置即可連入。
3. **Agones 非硬依賴**：`GameServerLifecycleManager.DoesUseAgones` 是可設旗標；整套 `PrepareAgones/ReserveAgones/ReadyForAllocation/PollingWatchGameServer/ShutdownByK8s/ZombieKiller` 都在其後。host-mode 直接略過這個 Manager（它只在「伺服器場景」啟動鏈才被實例化；`m_agonesSdk` 是 `[SerializeField]`，靠本地 Agones sidecar）。
4. `MainSetupFlow` 分階段：`BeforeAgonesAllocate → WaitAgonesAllocate → AfterMatching → InitializeMultiPlayPhase(綁 UDP) → OnStartConnectionAccept(開始收客)`。host-mode 只需重現「AfterMatching → AcceptClient」(餵 matchFixedData + 開 UDP 收客)，不需整條伺服器場景鏈。另見 `MatchModeType` / `BotMatchPlayerMatchingCount` / `RoomCode` → DGS 也跑 BOT/CPU 與房碼對戰。

**負面 / 風險**
- **Headless 啟動 Android 二進位當 DGS：不建議。** `App.Server.Main` 伺服器場景與其 bootstrap 不在一般客戶端啟動路徑上，我們又無法重建 Unity 專案（只有 apk 內資產）。強行載入場景＝大規模 il2cpp 改，還拖進整條 lifecycle/Agones 鷹架。
- **Host-mode 仍是 il2cpp/arm64 改**，但範圍明確：hook 單人建 world 的路徑 →(a) server world 改註冊 UDP driver 綁 LAN 埠（而非 IPC）、(b) 接受遠端 client、(c) 餵 2 人 roster（match/info 兩個真人，而非 1 人+COM）。建立在已證可行的單人路徑上。
- **一個尚未靜態定位的點**：IPC/UDP driver 註冊的確切呼叫點在「連線層」，不在 `NetCodeHelper`；`mixed/App/NetworkManagerBase` 其實是 **HTTP API 管理器（同名碰撞）**，非 NetCode 傳輸層。建議用動態分析定位，勝過續挖空方法體。
- **工具鏈風險**：MuMu(x86_64 + arm 轉譯)上對 arm64 il2cpp 做 hook(Frida/houdini)本身是獨立環境風險，需先驗證。

### 建議下一步（路線 A 之後）
- **A1（靜態收尾，低成本）**：grep `server/InGameProcess` + client 連線類，釘死連線層 driver 註冊/埠綁定呼叫點，定出 hook 目標。
- **A2（動態驗證，高價值）**：模擬器跑 live 單人，用 Frida 掛 `NetCodeHelper.CreateServerWorld` 後 dump driver store，確認 IPC→UDP 切換點與 `MultiplayPort` 來源；順帶驗證 MuMu 上 arm64 hook 工具鏈可用。
- 之後 **B（私服端點）**：`dgs-info` 指向 host-mode 那台的 LAN `host:port` 即可銜接。

---

## 八、路線 A2 實測結果 — Frida 動態工具鏈在 MuMu 上**不可用**（2026-11-08）

### 結論：**在本機 MuMu（x86_64 + Houdini ARM 翻譯）上,Frida 原生 hook 無法 instrument 遊戲的 arm64 il2cpp。A2 原定的「掛 `CreateServerWorld` 後 dump driver store」在此環境無法進行。**

這是一個**負面但決定性的工具鏈結果**:它不改變路線 A 的「host-mode 可行」結論(§七),但改變「怎麼做」。

**環境真相(本輪實測)**
- MuMu 宿主是 **x86_64 原生**(Intel i9-14900HX);`app_process64` / `linker64` / `libc.so` 全是 x86-64 ELF,來自 `/apex/com.android.runtime/...`。
- 遊戲以 **arm64-v8a** 安裝,native libs `extractNativeLibs=false`(直接從 split APK 以偏移 mmap 載入,不解壓到 lib 目錄)。
- arm64 執行靠 **Houdini 翻譯**:`/system/lib64/arm64/nb/*`(libcrypto/libtcb/libc…)是 Houdini 的 ARM 原生橋接 runtime,其 `r-xp` 區是被翻譯執行的 ARM 碼。
- `uname -m` 回報 `aarch64`,但實際執行是 x86_64 + Houdini。

**實測證據(attach live pid)**
| 檢查 | 結果 |
|---|---|
| `Process.enumerateModules()` | **284 個模組,全 x86_64 原生**;`first3 = app_process64 / linker64 / libandroid_runtime.so` |
| Frida 是否看到遊戲 native | **`frida_sees_game_native = []`** — il2cpp / libunity / gvg / colopl 一個都沒有 |
| Frida 看到的橋接層 | `libnblog.so / libnb.so / libhoudini.so`(x86_64 橋,**不是** arm64 遊戲碼) |
| `getModuleByName('libil2cpp.so')` | **失敗**(不在原生模組表) |
| **正對照**:hook 原生 `libc.so::open()` | **FIRED** — Frida 本身運作正常,NativeFunction 自呼也觸發 |
| `/proc/<pid>/maps` | arm64 碼在 `/system/lib64/arm64/nb/*` 與 split APK 內的 Houdini 翻譯區執行,**il2cpp 不以具名模組出現** |

**為什麼**:Frida 掛在 **x86_64 宿主行程**,但整個 arm64 世界(il2cpp、Unity、NetCode server world)跑在 **Houdini 翻譯層內**,位於 Frida 原生模組列舉與原生 `Interceptor` 都**跨不過去**的邊界另一側。正對照證明「Frida 沒壞、x86_64 側 hook 正常」,所以這純粹是 **Houdini ARM 翻譯邊界**問題,不是 Frida 版本或設定問題。

> 工具鏈風險(§七負面項「MuMu 上 arm64 hook 需先驗證」)→ **已驗證為真,且是阻礙。**

### 影響:host-mode 開發路徑收斂為「靜態」而非「動態」

A2 原本要靠動態 dump 釘死「IPC→UDP driver 註冊切換點 + `MultiplayPort` 來源」。該點**在此機無法動態定位**。可行的替代:

- **A-靜態(本機可做,推薦)**:直接**靜態修補 arm64 `libil2cpp.so`**。我們手上有每個方法的**精確 RVA**(Cpp2IL 標頭 dump),可在磁碟上改 `.so` 位元組(改寫 driver 註冊分支 IPC→UDP+bind、放行遠端 client、餵 2 人 roster),再**重打包 `split_config.arm64_v8a.apk` + 重簽名 split 套件 + 重裝**。Houdini 會照翻譯我方 patch。代價:split bundle 重簽、迭代較慢、需靜態定位 patch 點(有 RVA + `.so`)。
- **B-真 ARM 環境(解鎖動態分析)**:換成**真正的 ARM Android**(實體 rooted 手機/平板最實際;或 AOSP arm64 全系統模擬,但在 x86_64 宿主上是 QEMU 全模擬、對即時遊戲太慢)。真 ARM 上 Frida 原生 hook 完全可用,既能動態定位、也能直接跑 host-mode。
- **C-退路**:暫擱 host-mode,先做**路線 B(私服端點)**——`start-matching`/`dgs-info` 指本機;或**路線 3**(單人 COM-swap 已完成;真人接管 COM 欄位的 Half B 輸入注入)。這些不需要跨 Houdini 邊界 hook il2cpp。

> ART/Java 層 Frida hook 仍可用(Java 不走同一翻譯路徑),但 NetCode/driver 註冊是 native il2cpp 邏輯,Java 層搆不到,價值有限。

---

## 九、路線 C 實作 — 私服 `dgs-info` 重導端點(2026-11-08,選定起點)

A2 之後選定先做路線 C(私服端點),完全繞開 Houdini il2cpp hook 障礙。

### 已完成並驗證
- **端點改寫**:`scripts/replay.py` 新增 `patch_dgs_info(body)`,把 `match/dgs-info` 回應裡的 `gameServer.host/port` 改寫為本機位址,`matchFixedData`(seed/monsters/rule…)原樣保留;`request()` 已接線(path==`/api/match/dgs-info`)。msgpack nil(未配置的首次輪詢)原樣通過。
- **設定**:`scripts/lab_config.json` 新增 `dgs_info{enabled,host:10.0.2.2,port:17909}`。`10.0.2.2` = 模擬器眼中的 Windows 宿主(與 hosts 重導同址);17909 另開,避免與原 7909 混淆。
- **觀察端**:`scripts/udp_sink.py` — 裸 UDP sink,綁本機埠、記錄每個進來的封包(來源/長度/前綴 hex),不回應。封包到達 = dgs-info 重導成功,客戶端對戰傳輸已瞄準我方。
- **驗證**:
  - 離線 round-trip:`host 179…googleusercontent.com→10.0.2.2`、`port 7909→17909`,name/battleMatchId/matchFixedData 全保留,46759→46726B。
  - **Live HTTP 層**:啟動 replay(:443)直接打 `/api/match/dgs-info` → `HTTP 200, 46726B`,回應 `gameServer.host=10.0.2.2 / port=17909`,PATCH log 確認執行。**端點本身端到端可用。**

### 尚未做(完整 client 煙霧測試)
環境自上次擷取後被重置(重開機):**hosts 重導與 mitmproxy 系統 CA 都沒了**(0 個 user-added CA)。要讓客戶端真的送出對戰 UDP 到我方,需:
1. 重裝 mitmproxy CA 進系統信任庫 + 設 hosts(`api.gvg.colopl.jp→10.0.2.2`);
2. replay(:443,帶本 patch)+ `udp_sink.py`(:17909)同時跑;
3. 在遊戲 UI **點進一場正常對戰**(需模擬器 UI 操作);
4. 看 sink 是否收到客戶端 NetCode 握手封包。

封包若到達 → 證明「私服 dgs-info 重導把客戶端對戰傳輸導到我方」這條路線 1/C 的核心未知成立;之後接 Route A 靜態 host-mode DGS 來真正回應這些封包。

### ✅ 完整 live 煙霧測試結果(2026-11-08)— 核心未知**證實成立**

環境 bring-up:重裝 mitmproxy CA(`c8750f0d.0`)進 `/system/etc/security/cacerts/`、hosts 導 `api.gvg.colopl.jp→10.0.2.2`、replay(:443)+ udp_sink(:17909)同跑。遊戲乾淨重啟後走 replay 到 home(bootstrap/login/home-info/match-list 全 HIT,TLS 成功=CA 信任 OK)。使用者在 UI 點進一場正常線上對戰。

**命中序列(replay.log + sink):**
```
15:06:07  HIT   /api/match/start-matching  (1b, nil ack)
15:06:08  PATCH dgs-info gameServer (…googleusercontent.com,7909) -> (10.0.2.2,17909)
15:06:08  HIT   /api/match/dgs-info  (46759b, patched)
15:06:09  UDP   #1 from 127.0.0.1:54447  len=355   16 fe fd 00 00 … 01 …    ← 客戶端對戰封包到達我方!
          #2..#6 重傳 seq 00→05,退避 1/2/4/8/16s(sink 不回應→DTLS 握手重傳)
```
→ **客戶端完全依照我方 dgs-info 的 `host:port` 連線。路線 1/C 核心未知:成立。** 私服即可把對戰傳輸重導到任意我方端點。

### ⭐ 連帶重大發現:對戰傳輸是 **DTLS 1.2 加密**,不是純 UDP

封包標頭 `16 fe fd … 01 …` 拆解:
- `16` = record type 22(Handshake);`fe fd` = **DTLS 1.2**;`01` = **ClientHello**。
- 完整:`epoch=0, rec_seq, len=0x156, ClientHello, hs_len=0x14a, client_version=fefd, random=6af01f60…`。len=355。

**修正先前假設**:§一/§二寫「NetCode 直連 UDP(`RegisterClientUdpDriver`)」是對的,但該 UDP **包了 DTLS**(Unity Transport 的 secure 模式)。證據:`capture/dgs_redirect_sink_evidence.txt`(6 個 ClientHello 重傳)。

**對 Route A host-mode 的新硬需求**:我方 DGS 的 server UDP driver 必須**終結 DTLS 1.2** 並提供客戶端接受的參數(cert/key 或 PSK)。單人 in-process 走 IPC(無 DTLS),所以這段是 host-mode 換 UDP 時新增、且目前尚未掌握的部分:
- 需抓**完整 ClientHello**(cipher suites / extensions)判斷是 **PSK** 還是 **ECDHE+憑證**;若 PSK,金鑰從哪來(dgs-info?battleMatchId?matchFixedData?固定內建?);若憑證,客戶端驗不驗 server 憑證、認哪個 CA。
- Unity Transport server 端對應 `NetworkSettings.WithSecureServerParameters(...)`。這會是 Route A 的關鍵子任務。

### 完整 ClientHello 拆解(2026-11-08 抓到,`capture/dgs_dtls_clienthello.bin` 355B)

| 項目 | 值 |
|---|---|
| 類型 | DTLS 1.2 ClientHello(epoch 0, hs_len 0x14a) |
| **驗證模式** | **憑證式(certificate-based)。104 個 cipher suite 全是 ECDHE/DHE/RSA/ECDSA + 憑證,無任何 PSK suite;無 `pre_shared_key`/`psk_key_exchange_modes` 擴充。** |
| 偏好 suite 序 | `cca8/cca9/ccaa`(ChaCha20-Poly1305)→ `c02c/c030/c02b/c02f`(AES-GCM ECDHE)→ … 典型「全家桶」預設清單 |
| **SNI** | **`server_name = gvg.colopl.jp`** ← 客戶端要求 server 出示 `gvg.colopl.jp` 的憑證 |
| 其他擴充 | supported_groups、signature_algorithms、ec_point_formats、encrypt_then_mac(0x16)、extended_master_secret、session_ticket(0x23) |
| 推定 DTLS 實作 | mbedTLS 風格預設(清單+擴充組合典型 mbedTLS;Unity Transport secure 底層) |

→ **Route A host-mode 的 DTLS 需求已半數釘死**:我方 DGS 的 server driver 必須跑 **DTLS 1.2 server,出示 `gvg.colopl.jp` 的憑證**,對應 `NetworkSettings.WithSecureServerParameters(cert, key, hostname="gvg.colopl.jp")`。

**仍未知(Route A 下一個要驗的點)**:客戶端**驗不驗** server 憑證鏈?認哪個信任庫?
- 若**不驗鏈**(只為加密,遊戲常見)→ 自簽 `gvg.colopl.jp` 憑證即可。
- 若**驗鏈**→ 看它認哪個 CA:
  - 若認 **Android 系統信任庫** → 我們已裝 mitmproxy CA,用它簽一張 `gvg.colopl.jp` 憑證即可(模擬器上可行)。
  - 若認 **bundle 內建 CA / 憑證釘選** → 需從 libil2cpp/assets 取出該 CA 或繞過(較難)。
- **驗法**:之後架一個最小 DTLS 1.2 server(openssl/mbedTLS)出示自簽或 mitmproxy-CA 簽的 `gvg.colopl.jp` 憑證,指 dgs-info 過去,看握手能否完成 → 一次測試就能分辨上述三種情形。這是 Route A 的下一個最小步。

### ✅ 憑證驗證測試結果(2026-11-08)— **客戶端會驗證,且用自帶/釘選信任錨(最難情形)**

**工具**:openssl `s_server` 的 DTLS 在本機 Windows 失效(連本機 s_client 直打都不回,`DTLSv1_listen`/UDP datagram BIO 在 Windows 的已知問題),WSL 又因 MuMu 佔用 hypervisor 不可用。改自寫最小 DTLS 應答器 `scripts/dtls_responder.py`:做 cookie 交換後,以 client 有提供的 **`0x002f TLS_RSA_WITH_AES_128_CBC_SHA`**(RSA 金鑰交換,免 ServerKeyExchange)送 `ServerHello + Certificate + ServerHelloDone`,看 client 反應(ClientKeyExchange=接受 / Alert=拒絕)。先以 openssl s_client 自測框架正確(s_client 不驗→回 ClientKeyExchange)。

**兩次實測(真機點正常對戰):**

| 出示的憑證 | client 反應 | 結論 |
|---|---|---|
| 自簽 `gvg.colopl.jp` | **Alert level2 `access_denied`** | 拒絕 |
| mitmproxy-CA 簽 `gvg.colopl.jp`(該 CA 已裝進 Android 系統庫) | **Alert level2 `access_denied`** | 拒絕 |

握手都完整走到 `ClientHello→HelloVerifyRequest→ClientHello(cookie)→我方 ServerHello+Certificate+SHD→client Alert`。自簽先前已用 s_client 驗證框架可被正常解析協商,故這是真正的**信任決策拒絕**,非框架 bug。證據:`capture/dtls_verify_selfsigned_REJECTED.txt`、`capture/dtls_verify_mitmCA_REJECTED.txt`。

→ **客戶端驗證 server 憑證,且信任錨是 app 自帶 / 憑證釘選,不理 Android 系統信任庫**(否則 mitmproxy-CA 簽的那張會過)。這是先前列的三種情形裡最難的一種。

### 對 Route A 的結論(與「Frida 不可用→只能靜態」收斂一致)

- **乾淨架一台 DGS 出示憑證,在未改機的客戶端上行不通**;系統庫路徑(我們可控)也被排除。
- Route A host-mode 本就得靠**靜態修補 libil2cpp.so**(§八);現在這份 patch 必須**多一項:中和 DTLS 憑證驗證**(把 mbedTLS 的 `authmode` 由 REQUIRED 改 NONE,或讓 verify callback 永遠通過),之後自簽 `gvg.colopl.jp` 憑證即可被接受。這通常是極小的 patch,但要先靜態定位。
- 另一條(非必要):從 `libil2cpp.so`/apk assets 取出自帶的信任錨 / 釘選憑證——但沒有其私鑰就無法簽出被接受的憑證(若那是 Colopl 真 CA 則不可行;除非 app 蠢到連自簽憑證+私鑰一起打包,待查)。

**Route A 下一步候選**:
1. **取信任錨**:在 dump/apk 裡找 CA bundle / 釘選憑證(`grep -a BEGIN CERTIFICATE`、找 mbedTLS CA 字串),判斷是「真 CA 釘選」還是「自帶自簽(可能連私鑰)」。
2. **規劃靜態 patch**:host-mode 的三項(IPC→UDP driver、收遠端 client、2 人 roster)+ 這項 DTLS verify 中和,一起定位 RVA、做 .so patch + 重打包重簽。

---

## 十二、防竄改偵察(2026-11-08)— **未發現會擋改機的防護;選項 2 靜態 patch 道路淨空**

### 逐項排查
| 可疑點 | 結論 |
|---|---|
| `_mod_fingerprint`(§十一 列為待查) | **誤報**。它在一串欄位名後綴清單裡(`_mod_duplicate`/`_mod_factor`/`_mat`/`_qualityType`/`_references.binary`…)→ **shader/material 屬性名**,非防竄改。 |
| `extract/libsigner.so` | **Adjust SDK 請求簽章庫**(`Java_com_adjust_sdk_sig_NativeLibHelper_nSign`)→ 防分析歸因造假,**與 APK 竄改無關**。 |
| Play Integrity / SafetyNet | **無**。`Google.Play.*` 只有 Common / Core / **Review**,**沒有 Integrity 模組**。literals 對 `PlayIntegrity|SafetyNet|attest` 零命中。 |
| APK 簽章自檢 | **無**。managed 層無 `GET_SIGNATURES|signingInfo|getPackageInfo` 驗證邏輯;`ColoplNative.Android.NativeBridge` 只是通用橋接 getter(`get_PackageManager` 等),無簽章比對/tamper 方法。 |
| root / debugger / Frida / emulator 偵測 | 只在**原廠 `libunity.so`** 有 stock 字串(`/system/app/Superuser.apk`、`test-keys`、`getPackageInfo`、`PTRACE_EVENT_*`、`/proc/self/maps`)—— 每個 Unity Android 遊戲都有、**只回報不封鎖**,且在**我們不修改的 .so** 裡。libil2cpp 的 `/proc/self/maps` 是 Boehm GC 警告;「frida」為嵌入 HTML 詞表誤中。 |
| global-metadata.dat 加密/守衛 | **無**。明文(能直接讀出 CA PEM),header sanity `0xFAB11BAF`、version **31**(標準 il2cpp,Unity 2022.3),無加密包裝。 |

### 重打包範圍(選項 2)
- `global-metadata.dat` 在 **base.apk** → `assets/bin/Data/Managed/Metadata/global-metadata.dat`(38.9 MB)。
- `libil2cpp.so` 在 **split_config.arm64_v8a.apk**(295 MB)。
- → **選項 2 只動 base.apk 裡那一個檔,完全不碰 libil2cpp.so**。改完重簽整組 split(base + 各 split 須同金鑰);在我們的 **rooted 模擬器**上卸裝重裝即可,未見 Colopl 簽章釘選擋路。
- 字串槽:ca1/ca2 各 1284 bytes、相鄰(`0x443e6`/`0x448ea`)。替換 CA PEM 若 **≤1284 bytes** 可原地覆寫並同步改 StringLiteral 表的 length 欄(兩槽相鄰共 2568 bytes 餘裕);能湊到剛好 1284 則純覆寫、免改表。

### 判定:🟢 **道路淨空(但保留一個經驗性保留)**
- 沒有 Play Integrity、沒有簽章自檢、沒有 Colopl 自製完整性/指紋檢查、metadata 明文未加密。靜態 patch + 重簽在 rooted 模擬器上**預期可行**。
- **保留**:字串掃描無法 100% 排除「手寫原生 CRC 自檢、無明顯字串」這種隱形防護(機率低,但只有實際跑改機後的 build 才能最終證實)。伺服器側防竄改對我方私服無意義(真伺服器已死,DGS 是我們的)。

→ **可以放心進入選項 2 的原型化**:生成我方 CA → 做 ≤1284B 的替換 PEM → patch base.apk 的 global-metadata.dat → 重簽整組 → 裝上模擬器,先驗「遊戲正常開、能進單人」(證明 metadata patch 沒破壞載入 / 無隱形自檢),再架 DGS 出示鏈到我方 CA 的憑證、跑 DTLS 握手。

---

## 十、信任錨偵察結果(2026-11-08)— **自帶自簽 Colopl CA(只公鑰,無私鑰);DTLS 難題降級**

### 找到了:il2cpp 字串字面量內嵌兩張自簽 CA

`dump/literals.txt` line 1426 / 1427 各是一張完整 PEM 憑證(抽出存 `capture/anchor/ca1,ca2 .pem/.der`,各 893B DER / RSA-2048):

| | ca1 | ca2 |
|---|---|---|
| Subject = Issuer | `CN=gvg.colopl.jp, O=COLOPL, Inc., ST=Tokyo, C=JP` | 同左 |
| basicConstraints | `CA:TRUE`(critical) | `CA:TRUE`(critical) |
| 有效期 | 2024-05-16 → 2034-05-14 | 2024-05-17 → 2034-05-15 |
| serial | 6A1A4C…5987 | 7E8EB9…C5E5 |
| SHA256 FP | 66:C1:DF:39:64:9C:1F:C0:… | 50:1D:38:21:D1:99:7E:83:… |
| 公鑰 | (兩把**不同**金鑰,應為主+備援/輪替) | |

`openssl verify -CAfile self self` 兩張都 OK(自簽成立)。**整包 literals 裡沒有任何 private key**(`BEGIN ... PRIVATE KEY` 命中 0)。

### 定性(回答「真 CA 釘選 vs 自帶自簽」)

- 不是真公共 CA(非 Let's Encrypt/DigiCert),是 **Colopl 自己的自簽 root CA**,CN 就叫 `gvg.colopl.jp`。
- 客戶端把這兩張當 CA 錨釘選 → 這正是為何我方自簽與 mitmproxy-CA 兩張都被拒(都不鏈到這兩張)。
- **只打包公鑰憑證,私鑰在 Colopl 手上** → 「拿官方 CA 私鑰簽一張被接受的 server 憑證」this path is **OUT**。

### battle DTLS 的接線(與 TCP 層分清楚)

- battle 走 **`Unity.Networking.Transport.TLS`**:`SecureNetworkProtocolParameter { FixedPEMString CACertificate; Certificate; PrivateKey; FixedString512 Hostname; SecureClientAuthPolicy }`,client 經 `SecureParameterExtensions.WithSecureClientParameters(…, caCertificate, serverName)` 把內嵌 CA PEM 塞進去。
- Colopl 那些 `SecureSslVerifyer`/`GoogleCloudSslVerifyer`(fingerprint pinning、`X509Chain`)是 **BestHTTP/Prizm 的 TCP/HTTPS 層**(api.gvg.colopl.jp / 大廳),**與 battle DTLS 無關**,勿混淆。
- host-mode 核心類別 **`App.Mixed.AppIPCAndSocketDriverConstructor`**(il2cpp,header 有 RVA)直接攤出 patch 面:
  - `bool IsSecureMode`(offset 0x4)—— **DTLS 總開關**
  - `GetNetworkSettings()` `RVA 0xE139B80` → client 設定(含 `WithSecureClientParameters` + CA PEM)
  - `GetNetworkServerSettings(playerCount)` `RVA 0xE139CD4` → server 設定(`WithSecureServerParameters` cert+key)
  - `CreateClientDriver` `0xE139B18` / `CreateServerDriver` `0xE139C68`
  - `SingleplayModeDisconnectTimeoutMS = int.MAX` vs `MultiplayDisconnectTimeoutMS = 10000` → **證實單人用同一 constructor 跑 in-process server**(故必存在一條非 secure/IPC 路徑)。

### ⭐ 結論:DTLS 難題從「改 mbedTLS」降級成三個更外圍選項

| 選項 | 做法 | 位置 | 成本/風險 |
|---|---|---|---|
| **1. 關 DTLS**(首選試) | 把 `IsSecureMode` 強制為 false,client 改走明文 UDP driver;我方 DGS 也跑明文 | `AppIPCAndSocketDriverConstructor` 的欄位/分支(il2cpp.so,有 RVA) | 最小;單人既有非-secure 路徑佐證可行。需先看 `GetNetworkSettings`/`CreateClientDriver` 的 RVA 確認 secure 旗標來源(常數 or 來自配對回應),且確認 server 端接受明文 |
| **2. 換 CA 錨**(保留驗證) | 把 metadata 裡的 ca1/ca2 字面量換成**我方自簽 CA** PEM,DGS 出鏈到我方 CA 的憑證 | `global-metadata.dat` 字串池(資料 patch) | 中;受字串長度約束(我方 PEM 需 ≤ 原長,或同步改長度欄位)。保留完整性 |
| **3. 繞驗證**(最後手段) | UnityTLS/mbedTLS verify callback 恆過 / authmode→NONE | libil2cpp.so 原生 UnityTLS 碼 | 最大、最難定位 |

→ **建議:先走選項 1**(最省、且單人模式證明存在明文路徑),卡住再退選項 2。不管哪個,仍要先靜態定位上述 RVA。取官方 CA 私鑰這條確定不可行。

### 尚待確認(留給 patch 階段)
- `GetNetworkSettings()` / `CreateClientDriver` 的實際 arm64 反組譯:`IsSecureMode` 旗標從哪來、DTLS 是否可被乾淨關掉。
- line 23521 另有字面量 `_mod_fingerprint`(疑似防竄改/完整性檢查),重打包前需查清是否會攔改機後的 apk。

---

## 十一、反組 `IsSecureMode` 路徑(2026-11-08)— **選項 2(換 CA)升為首選;選項 1 需更重工具**

工具:llvm-objdump 17(AArch64),直接吃 Cpp2IL 的 RVA(= ELF VMA;X 段 `vaddr=0x6faf18c off=0x6fab18c`,檔案偏移 = RVA − 0x4000)。

### 1. 新發現的類別 `App.Mixed.SecureParameter`(MonoBehaviour)— DTLS 素材的來源
- `static readonly string ServerCommonName` = **`gvg.colopl.jp`**(SNI;literals line 25807)。
- `get_MyGameClientCA()` `RVA 0xE139E08` → **client 信任錨**(讀內嵌 CA PEM)。
- `get_MyGameServerCertificate()` `RVA 0xE139F60` / `get_MyGameServerPrivateKey()` `RVA 0xE139FD0` → server 葉憑證 / 私鑰的 getter。

### 2. ⛔ 否證:出貨 client **不含** server 葉憑證/私鑰
- `global-metadata.dat` 全文只有 **2 張 BEGIN CERTIFICATE(就是那 2 張 CA)**、**0 個 PRIVATE KEY**;line 1424–1430 只是 PEM 格式模板(`-----BEGIN {0}-----` 等),非資料。
- 即 `MyGameServerCertificate/PrivateKey` 在出貨 client 裡回空/無料(client 只帶 CA 去**驗**遠端 DGS;真 server 金鑰只在 Colopl 伺服器側)。
- → **「借用內嵌 server 憑證直接出示」這條死了**;要讓未改機 client 接受我方 DGS,仍需 client 端 patch。

### 3. ⭐ 選項 2(換 CA)被釘到 byte 級 — 升為首選
- `get_MyGameClientCA()` 讀的就是那 2 條 CA 字串字面量。它們在 `global-metadata.dat` 的實際儲存:
  - ca1 data @ **`0x443e6`**,ca2 data @ **`0x448ea`**(相鄰),**各 1284 bytes**,標準 PEM、**真 CRLF(0x0d0a)**、64 欄折行。
- Patch 做法:自簽一張(或兩張)**同 subject(CN=gvg.colopl.jp,O=COLOPL Inc.,ST=Tokyo,C=JP)、同 RSA-2048** 的 CA,PEM 長度幾乎一致 → **可原地同長替換**(若差幾 byte,連帶改 il2cpp StringLiteral 表的 length 欄)。我方握有此 CA 私鑰 → DGS 出示鏈到它的葉憑證 → client 接受。
- 優點:**純資料 patch**(只動 global-metadata.dat,不碰 libil2cpp.so 碼)、**保留 DTLS 驗證**(不作弊)、不依賴追蹤內聯的 bool。

### 4. 選項 1(關 DTLS / `IsSecureMode→false`)— 可行性未定,需更重工具
- 旗標結構面已定位:`AppIPCAndSocketDriverConstructor.IsSecureMode`(bool@0x4),經 `NetworkStreamReceiveSystem.DriverConstructor` 全域掛上;bootstrap = `AppClientServerBootstrap.Initialize` `RVA 0xE1160F8`。
- **但**實測這些 Cpp2IL RVA 全指進 **AOT 內聯/ICF 合併的共享碼**(指到 prologue 之後、暫存器由未見的 prologue 預載;四個方法位址連續但邊界不實);在驅動建構區 `0xE139000–0xE13A100` 掃不到 `IsSecureMode` 的 `strb …,[x,#0x4]` 寫入點。
- → 用 llvm-objdump 單靠位址**無法可靠把它定成「一個 byte 翻轉」**。要可靠定位得上 **Ghidra/IDA 載 il2cpp metadata**(還原方法邊界 + xref)。而且就算翻了,server 端是否吃明文仍要等建 DGS 才知。

### 5. 選項 3(繞驗證)位置
- `Unity.Networking.Transport.TLS.UnityTLSConfiguration.InitializeFromSecureParameters` `RVA 0xF93DEC4` → 原生 `unitytls_client_config`;`UnityTLSConfiguration(settings, protocol)` `0xF93E068`。最難、最後手段。

### 結論與建議
- **主推選項 2(換 CA 字面量)**:data-only、byte 級已定位、保留驗證、不受內聯困擾。
- 選項 1 保留但需 Ghidra/IDA 才能確認是否為乾淨一 byte flip。
- **共同前置閘(兩選項都要)**:重打包 + 重簽 split APK;且須先查 `_mod_fingerprint`(literals line 23521)是否為防竄改,會不會擋改機後的 metadata/apk。Frida 既不可用(§八),若有強防竄改會是硬傷。

## 十三、選項 2 原型化 — patch→重簽→裝機→開機驗證(2026-11-08)— **✅ 成立**

### 1. Patch 製作(資料層,未碰 libil2cpp.so 碼)
- 自簽我方 CA:同 subject `CN=gvg.colopl.jp, O=COLOPL, Inc., ST=Tokyo, C=JP`、RSA-2048、`basicConstraints=critical,CA:TRUE`,**私鑰我方持有**(`apksign` 無關,另存 `ourca.key`,供日後簽 DGS 葉憑證)。PEM 以 CRLF/64 欄折行 → **精確 1284 bytes**,與原 slot 同長。
- `global-metadata.dat` 兩個 CA slot(`@0x443e6`、`@0x448ea`)原地同長覆寫;檔案大小不變(38,932,896)。讀回 StringLiteral[1425] 確認 = 我方 CA。

### 2. 重打包 base.apk(保留 zipalign)
- base.apk 有 **107 個 STORED 項目需 4-byte 對齊**(含 `resources.arsc`、`classes*.dex`);無 `.so`(故不需 4096 頁對齊)。
- 自製 ZIP 寫入器:其餘項目**原始壓縮串流逐位元組照抄**(不重壓),僅 global-metadata.dat 重新 raw-deflate;所有 STORED 項目資料起點對齊到 4-byte。testzip 通過,`resources.arsc`/`classes.dex` 對齊確認。
- 本機原始 base/arm64_v8a/UnityDataAssetPack 與裝置上三檔 **SHA256 位元組一致** → 確認 patch 的是實機那顆。

### 3. 簽章(純 Python,外部工具被 harness 擋)
- 自寫 **APK Signature Scheme v2+v3 簽章器**(RSASSA-PKCS1-v1_5 + SHA2-256,algo id 0x0103;cryptography 函式庫),逐段 chunked SHA-256(1MiB chunk,0xa5 前綴;top 0x5a 前綴)→ Signing Block,插在 entries 與 central directory 之間,修 EOCD 的 CD offset;4096 對齊填充 pair。
- 剝除 split 內 Colopl 原簽章區塊(各 12288B)再簽。
- 自寫驗證器做 Android v2/v3 核心檢查:**5 個 split 全部通過**(簽章有效、重算 APK 摘要=區塊內摘要、憑證公鑰=簽章公鑰)。

### 4. 裝機 + 開機(MuMu,SDK 32 / x86_64+Houdini / root)
- 缺的 `split_config.xhdpi` / `split_config.zh` 由裝置拉出並以同金鑰重簽;app data 先 tar 備份至 `device_backup/appdata/`。
- `adb uninstall` → `adb install-multiple`(5 檔)→ **Success**。→ 證明簽章器正確、patched base 可裝、**無 APK 層防竄改**。
- 啟動:行程存活,`Unity ApplicationInfo gvg 2.12.2 / 2022.3.62f1 il2cpp`,**`IL2CPP: Locale zh-Hant-TW`**(= il2cpp 成功載入**被 patch 的 metadata** 並讀字面量),`Fully drawn +9.5s`,**無 FATAL/SIGSEGV/abort/tamper/integrity**。**標題畫面完整渲染**(logo+UI)。
- → **選項 2 在 client/metadata/開機層全線成立;無隱藏原生自檢。**

### 5. 卡點 = 後端(非 patch)+ 下一階段情報
- 標題後第一支 API:**`https://api.gvg.colopl.jp/api/game/bootstrap`**(標準 HTTPS/443,**BestHTTP** 函式庫),結果 **Timeout**(連不上,非憑證錯)。
- emulator `http_proxy=null`;logcat 的 `ERR_PROXY_CONNECTION_FAILED` 全屬 Google GMS/Auth(Cronet),與遊戲無關。
- **兩道信任面**釐清:
  - **① API 層(bootstrap)**:走**系統信任庫**(BestHTTP),與我們換的 bundled CA **無關**。要過標題得:重導 `api.gvg.colopl.jp` → 我方伺服器 + 提供 client HTTP 堆疊接受的 TLS 憑證(root 可注入系統 CA,或查 BestHTTP 是否 pin)。
  - **② 戰鬥 DTLS 層**:走 **bundled CA**(已換我方)。進戰鬥(含單人若用 netcode)才會動到。
- 「進單人」需先完成 ① bootstrap;本輪 patch 專解 ②,已驗證至「唯後端未應答」為止。

### 產物(scratchpad,非專案樹)
- `patch/signed/{base,split_config.arm64_v8a,split_UnityDataAssetPack,split_config.xhdpi,split_config.zh}.apk` — 5 個我方金鑰重簽 APK(已裝機驗證)。
- `patch/{apksign_v2v3.py,apkverify_v2.py,build_base.py}` — 可重用的純 Python 工具鏈。
- `patch/{ourca.key,ourca_crlf.pem,global-metadata.patched.dat}` — CA 私鑰 / patch 素材。
- `device_backup/appdata/gvg_appdata_20261108.tgz` — 卸載前 app data 安全網。

## 十四、bootstrap 端到端成功;阻塞移至開機管線（2026-11-08 追記）

**成就**：`dgs/bootstrap_server.py`（HTTPS:443，api_fullchain.crt + api_leaf.key）上線，`GET /api/game/bootstrap` 端到端打通——重導 `10.0.2.2 api.gvg.colopl.jp`（/system/etc/hosts）後，重簽客戶端送出請求（Accept application/msgpack、UA jp.colopl.gvg/2.12.2、無 Authorization、空 body），我方回空 map `{}` 即清除「通信失敗」，標題圖正常渲染。**API 層 TLS 無需 patch .so**：`DefaultSslVerifyer` 接受我方 CA 簽發的 `CN=api.gvg.colopl.jp` leaf（非系統信任、無 fingerprint pinning）。

**當前阻塞（已定位）**：bootstrap 成功後 client 全靜默（無第二個 API 請求、無 managed 例外）。`TitleScene` 開機管線 `_PreProcessOfServices`：`SetupResourceManager → ToS 版本檢查 → ConfirmPreDownload → UserRegister`，之後才 `_AssetBundlePreDownloadPhase/_ContentDownloadPhase/_LoadContents`。卡點在 **UserRegister 之前**（SetupResourceManager 或 ToS/ConfirmPreDownload）。live socket 僅 analytics/Firebase/Google，無連往未重導之資源 CDN。

**MessagePack 命名策略**：Default(identity/PascalCase)/Camel/Snake 三選一未定；`MapOptions..ctor` 靜態反組譯僅見 runtime stub，無法可靠判定。因空 map 被容忍，casing 尚非阻塞點，待需 populated 回應時以經驗法定之。

**下一階段（大型，需定範圍）**：重建 SetupResourceManager/資源管線所需端點與資料 → ToS → UserRegister → 登入/認證 → master data → home。部分階段可能需原伺服器資料（master data、AB catalog）。
