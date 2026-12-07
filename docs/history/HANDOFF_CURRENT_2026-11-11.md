# 交接：自訂對戰現況（2026-11-11，含本輪後續驗證）

> 先讀第 0 節最上方的「續修更新」確認最新裝置狀態。下列為前輪穩定基線：`work/custom_battle/libil2cpp.exc4.so`，
> sha256 `cf0f71bf476519f555108328de6fa8b2bce7a5fff3a0699330f6c1fef83c8d25`，
> 下方原始紀錄中的 mtime、PID 5006 與 API PID 19948 已過期。
> 目前裝置為候選2 ready_registry2，未還原 exc4；詳見第 0 節最上方更新。
>
> `docs/HANDOFF_custom_home.md` 寫的「已安裝 11669dd4」**已經過期**。
> `libil2cpp.ui1.so` 是**从未裝機**的導航實驗，不要拿它覆蓋 exc4。

---

## 0. 本輪修正與仍未完成項目

### 2026-11-12 CPU 根因與開場逐格核對（優先於下方歷史判斷）

- 使用者已澄清：原本跳下後就能自由移動、施技、攻擊 BOT；平台站著不動才死亡。**不得再把這件事當已確認的出生／復活 BUG**，本輪優先 CPU 活躍及圖一開場缺口。這則接手訊息未實際附上可讀圖片，專案與工具暫存也未找到 `image.png`，沒有猜圖一內容，也未要求重貼舊圖。
- 完整舊錄影已按半秒檢視，派生圖 `work/custom_battle/evidence/ready2_opening_halfsecond.png`（原影片88–120秒）直接看到：Team Formed、隊伍列陣、VS、角色特寫動畫、平台 READY、START、HUD陸續出現。這證明這些原生階段存在，不代表未收到的圖一特定區域已修好，亦不代表所有HUD時序均完成驗收。
- **CPU根因已具體定位為資料選錯行為樹，不是 runner 沒更新。** 原 `charaAiId=1` 的 `cache_seed/character/ais/chr_bbt_001.ab.daa24626128d80bfa55f06b1c945b121` 是教學導航：根 selector31分支，第一分支 OnceExecute→Log(`Tutorial Test  Chara`)→SetTargetable(false)，其餘30分支全是 TutorialPhaseCondition，無一般對戰 fallback。不要把該樹裡存在攻擊節點誤解為競技AI。
- Live同場具名CPU例：Entity(7028,93)、evaluator `0x79aed8dc7780`，tick4615→5169；Entity(7099,11)、evaluator `0x79aed8ddc100`，tick4619→5173。與 `ready2_ai1_entities.json` 的AI角色對應。runner可更新但角色仍集中在固定地點，與教學階段門檻相符。這些是原生唯讀資料，沒有寫遊戲記憶體。
- 資源核對：201明確為「アンテナAI」，含攻守天線、territory status/move及InFight根門檻；但其外部戰鬥子樹為 `chr_bbt_401_AKAGAMI_RANK`，**不是已驗證的全角色通用AI**。203對應Charlotte子樹；與fixed-data101及完整preset核對，現可用角色1→201、3→203。002及其SecondHalf/MeleeCombat_Player子樹無英雄／固定技能ID，以Act/Ult/Draw槽操作，作其他角色的通用戰鬥候選；它沒有天線策略，不宣稱與專用AI等效。
- 本輪最終資料修補：`dgs/custom_battle.py` 新增明確角色對應 `{1:201,3:203}`，其他CPU使用設定 `charaAiId=2`；`dgs/custom_battle.json`同步改2。角色loadout/battleParam仍整組保留；只走custom local-start，未改練習場／一般matching。執行中HTTPS服務已重啟載入程式碼，process PID81800（managed id不變）；直接GET local-start已確認輸出角色1→201、其餘樣本→2，沒有human playerAi。
- 中間全201診斷場已錄取 `ready2_ai201_full_0542.mp4`（47,705,098 bytes）及contact圖：CPU開始場內移動、天線被占領，後續截圖 `ready2_ai201_now.png` 可見29%對44%、A/B/C紅方占領及技能特效；最後正常結算CPU得分超過一萬。這是**中間全201診斷場**，不能代替最後2/201/203配對版本驗收。
- `ready2_ai201_battle_entities.json` 出現一列競態不合理的combat identity（player entity version0）；**整份不作成功驗收證據**。已加強probe在讀完後重讀所有chunk metadata、Entity及Combat identity，改變即拒絕，亦拒絕非法AI byte或player version0。早期一次 `unstable chunk identity/count` 及離場後 stale trace均正確拒絕，沒有保存成功JSON。
- 新唯讀 `probe_battle_runtime.py --ai-runner [--ai-output <json>]` 驗證 `App.Server.BehaviourTreeRunner` metadata，列出World、Entity index/version、evaluator、tree、tick、context，重讀list版本及runner指標；標示非原子。`probe_ready_entities.py --output`增加`ai_component_presence`，只表示組件存在，**不等於enableable tag已啟用**。
- 已通過13項custom資料測試及9項native／probe離線測試，共22項，**不是22項遊玩測試**。native library本輪未替換：loaded-code31 patches/27 blocks仍符合ready_registry2 SHA `c1e4e20fa185fa43e4318f7ffa8e140615b5613868bebc3e634434e3f7684c00`，exc4回退檔未動、Burst未動。
- 最終2/201/203配對版本已從原生結果頁Home→確認→房間→Start完成一場，**CPU活躍已有本版本的原生實戰證據**：HTTPS native finish request本機時間13:58:43.931，188.111221秒、cause6=`AchieveNeedProgressCount`、winTeam1、原生progressCountA38/B100。該場roster於13:53:38.663回應`[47,47,4,3,34,41,1,36,14,47,1]`，CPU05為角色34、通用AI2；完整第一列stats有普攻ct195=14、總技能ct13=8（Draw4/Act3/Ult1）、傷害ct9/66=636、移動計數ct35=392，**不是單次非滿血快照或注入傷害**。缺少後續CPU完整stats，不推定為0或宣稱全員數值。派生保存 `ready2_mapped_native_result_summary.json`。
- 最終錄影已取回 `work/custom_battle/evidence/ready2_mapped_full_0554.mp4`（41,905,413 bytes、180.080344秒），已檢視contact圖，包含房間、載入、匹配、Team Formed、隊伍展示、VS、角色動畫、平台START及HUD。錄影180秒**不涵蓋整場結束**，原生結算另見 `ready2_mapped_final.png`（CPU的回復/支援/傷害/天線稱號），`ready2_mapped_native_inputs.png`另見CPU04占領天線A通知。
- 最終`ready2_mapped_verified_entities.json`已通過新增身分重讀，記錄5個當下存活CPU的有效位置/HP（非原子，不宣稱12名全存活）。`ready2_mapped_runner_start.json`是在戰鬥中讀到多個已建立evaluator；`runner_early`屬前置階段、`runner_combat`讀取時已清理成null，不能混作同一具名evaluator前後比較。
- **尚未整套宣稱完成**：圖一附件未取得，特定開場區域未定位；手動搖桿/普攻/技能輸入因跨工具延遲錯過平台時機，後續進入原生復歸點選擇，沒有取得新一輪人類移動→施技→命中CPU全流程成功證據。保留使用者已確認原本能操作與攻擊的事實，不將此次輸入當成功測試，不轉而宣稱出生/復活BUG。未錄製模式/地圖仍未支援。
- 已再用local recall核對原會話 `ses_e32f04652ffemiUXkbhUgfwhvP` 最後原始使用者訊息：確實只說「圖一這一塊還沒好」及CPU/開場，沒有文字指出具體區域；匯出沒有原附件URI/路徑/payload，`image.png`只出現在助理摘要。故不是把另一張本地開場圖當作使用者圖一，也不能靠轉讀舊對話補出該圖片。

### 05:02Z 續查：錄影已取回，正式展示有直接證據

- 先前25秒排程後未接續分析，不能把那段時間稱為持續測試。現在確認遊戲PID6566及兩個服務仍在，無pending wakeup；180秒錄影已正常完成並取回為 `work/custom_battle/evidence/ready_registry2_full_start.mp4`（48,005,324 bytes / 180.028389秒）。
- 已實際檢視 `ready2_full_start_contact.png`：影片依序出現匹配人數、**Team Formed、VS、START、上方平台與完整HUD**。因此候選2的非Solo matching展示分支不是卡死，也不是只靠靜態推論；尚需逐段確認READY/角色動畫及跳下時序，不能只憑8秒抽樣宣稱所有開場細節完成。
- 同片後段本機進入死亡/復活介面；**後續使用者已澄清平台站著不動才死亡，跳下後操作正常，這不是已確認的出生／復活BUG**。後續優先CPU活躍及開場特定缺口，不再據此盲追死亡原因。候選2仍安裝中，未還原exc4。

### 實際 registry 修補續修中（2026-11-12，優先於下方）

**目前裝置已不是 exc4。現在測試候選2，還不能當完成版本。**

- 已實作 `tools/patch_custom_battle.py --ready-flow`，由 `libil2cpp.before_custom.so` 配合 `--exc-entry` 產生候選。預設不帶 `--ready-flow` 的輸出仍逐byte符合原 exc4 SHA，沒有將實驗行為變成預設。
- 真正入口是 IL2CPP file **`0xF696AA0` / VA`0xF69AAA0`** 的 `SystemBaseRegistry.SelectBurstFn` 呼叫，原callee VA`0xF69A7C8`。接收 `x0=out function slot`、`x1=out GC defeat`、`x2=selected Burst fn`、`x3=managed ForwardingFunc`。先依 `ForwardingFunc+28 -> MethodInfo -> methodPointer` 比對 **Prepare的__codegen__OnUpdate VA`0xEB269FC`**，呼叫原selector，再只替換該slot、保存原Burst函式。不是猜typeHash/metaIndex，也沒有改普通 OnUpdate。原來設想的 AddSystemType hook 未採用。
- MethodInfo識別已在原exc4 live PID3784讀到精確VA`0xEB269FC`；候選1 live registry meta822的update slot確實是新增wrapper，registration counter=1。
- wrapper只有 custom_marker=1 且 Prepare step0 才檢查：provider的 `IsMaxPlayerCountFixed`、正的 `MaxPlayerCount`、同一 `state+B0` World 中index503正式出生系統的**+128角色query**人數等於expected，及+118出生點query非空；不足時保留request/step並下次重試，通過後仍呼叫原Burst更新。固定build index503有來源SHA保護；沒有在尾端假裝Complete。
- 配套在真正issuer file`0xEB1C5D4` custom-only覆寫 ResetPosition=1，保留SandBag高位後續打包。**issuer確有直接 TAIL B caller**：`InGameStateWaitClientReady.Start` VA`0xEB201E0` → `0xEB201E4`。只找BL而說沒有caller不正確。
- trace存於IL2CPP VA **`0x11BFEE10`**，可用 `python -B tools/probe_battle_runtime.py --serial emulator-5556 --ready-trace --manifest <candidate.json> [--verify-lib <candidate.so>]` 讀取。field +0原updateptr；+8 registrations；+12 custom_calls；+16 blocked；+20 passed；+24 expected；+28 roster；+32 spawns；+36最後進入的step byte；+40coordinator self；+48coordinator state；+56transform self；+64issuer_calls；+68原ResetPosition。

#### 候選1：已有實質效果，但未驗收完整開場

- 檔案 `work/custom_battle/libil2cpp.ready_registry1.so`，SHA **`73957387a669f2f7fba3d17854f4cf11ab94e1dfb8fd5567a80cb3cddc6af625`**。裝置PID10332，執行中31個patch sites / 27個blocks與fixed blocks均核對通過，沒有改Burst檔。
- 第一場實測 trace：registrations1、custom_calls41、blocked0、passed35、expected12、roster12、spawns12、issuer_calls1、**issuer_original_reset0**、step6（進入原更新前記錄）。本場角色在第一次呼叫前已到齊，**不能聲稱本場已測到阻擋等待分支**。
- Prepare實際self的step已7；正式出生系統變成 **last_version3617984 / flags9 / spawn cache非null**，與exc4的last_version0/cache null不同。正式出生點共12，兩隊X約±29..32、Y14.5、Z約±2。
- 新增唯讀 `tools/probe_ready_entities.py --serial emulator-5556 --manifest <candidate.json>` 讀原生chunk中的出生點、Entity index/version、HP及LocalTransform。已對SharedStatic type cells、世界owner、chunk identity/row、資料範圍、無filter/enableable的query做檢查；非原子快照，不呼叫遊戲方法、不寫記憶體。後續新增對active server World一致性檢查，會拒絕離場後的舊trace。
- 第一次慢速probe實讀角色HP **430/520、566/641、566/641**，以及其他滿血角色。此時沒有注入扣血或移除無敵Tag；至少已有多個非滿血角色。**尚未錄到人工攻擊同一具名CPU的前後HP變化，不能把單次快照冒充完整命中驗收。** 結算畫面顯示本機死亡1次；當時截圖是復活倒數，還需排除出生/落地異常，不能先宣稱全部正常。
- 第一版reader每個archetype單獨ADB讀取過慢。已改成最多48頁一批，`adb exec-out su 0 sh -c <commands>`，**commands不要再外加單引號**；加引號會把整段dd當命令名。修正後以2頁ELF記憶體實測8192bytes與普通reader完全一致。短讀/失敗一律拒絕快照。
- 已從原生結果頁返回房間、再次Start進入第二場；trace顯示不同World impl，證明不是直接沿用第一次World。未保存第二場早期完整計數；不可冒稱所有rearm測試通過。結果頁「再挑戰」會等房間玩家選擇，測試時改走Home/確認返回房間，再按Start，不可說直接rematch已可玩。
- 證據 `work/custom_battle/evidence/ready1_*.png`、`ready_registry1_start.mp4`。第一個錄影只有120秒，contact sheet證明絕大部分都還在MAP CREATING，**沒有完整開場證據**。裝置還有 `/sdcard/ready_registry1_repeat.mp4` 與 `/sdcard/ready_registry1_second_opening.mp4`（各180秒，尚未pull/檢視），可能涵蓋第二場或結果頁，須檢視後才可引用。

#### 候選2：正在測原生正式展示分支

- **目前已裝置安裝並啟動** `work/custom_battle/libil2cpp.ready_registry2.so`，SHA **`c1e4e20fa185fa43e4318f7ffa8e140615b5613868bebc3e634434e3f7684c00`**。除了候選1，`--ready-flow`時讓 `custom_local_matching_sequence` 的custom回傳由1變0，嘗試保留本地Server但走原生非Solo隊伍/VS/READY展示。這一項尚未驗證是否會等待不存在的matching事件，**若卡住只撤回此展示變更，別丟失已驗證的registry成果**。
- 實際matching hook在file **`0x85077B4`**，不是8D28EB0。VA`0x850B7B4`呼叫PlayMode.IsSoloMode並寫MatchingSequence+100；`0x8D28EB0`是MatchResult.Create裡的結果同步hook，不能混為同一入口。
- 當前來源 `matching_gate` 使用 `a.imm(0, 0 if ready_flow else 1)`；候選1是先前 `a.imm(0,1)` 的二進位。若要回到候選1語意需還原這一處，不要把candidate2冒當candidate1重建。
- 最新已截圖 `ready2_home.png`，在首頁，尚未進此候選自訂場。已核對裝置安裝SHA；**此PID的loaded-code verify與開場實測仍待做**。
- 目前7個native/工具測試與12個資料測試可跑；7項最新已PASS，12項先前已PASS，合計19項離線測試，並非19項遊戲驗收。`check_custom_battle_layout.py` 對候選1/2均PASS：4個LOAD保持原VA/data、31個宣告patch、無重疊、marker映射有效。
- **原exc4備份仍在裝置 `/data/local/tmp/festib_exc4_before_ready.so`**，不可覆寫成候選；本機 `libil2cpp.exc4.so` 也保留。候選1/2暫存分別 `/data/local/tmp/festib_ready_registry1.so`、`...registry2.so`。實際lib路徑仍為下方已記錄的`/data/app/.../lib/arm64/libil2cpp.so`，還原/替換前必須force-stop。
- 接下來：候選2首頁→右下battle menu→custom→建立房間→Start；MAP CREATING約99%或World已建立後再開180秒錄影，避免全片只有冷載入。檢視完整「隊伍展示→VS→動畫→平台READY→START/HUD→跳下」，並用快速batch probe做戰鬥前後HP比較。禁止用force HUD/force HP/移除保護Tag冒充原生流程修復。

### 重啟續修更新（2026-11-12，較下方紀錄新）

- 電腦重啟後 ADB 實際序號為 **`emulator-5556`**，不是舊的 `127.0.0.1:16416`。初查遊戲未執行、443/7888 無 listener；已啟動既有 Bootstrap 與 Prizm，沒有改其設定或資料。Bootstrap managed process `bgp_1cd12fd760018kk2lJmC4zJrTp` / PID34248；Prizm `bgp_1cd12fd80001LQxZuKvbPnUPaH` / PID85680。這些是本次執行值，後續仍須重查。
- hosts 的四個服務網域仍指向 `10.0.2.2`。裝置 `libil2cpp.so` 仍為 exc4 SHA `cf0f71bf476519f555108328de6fa8b2bce7a5fff3a0699330f6c1fef83c8d25`，Burst SHA `97f39de43fd8451469c897a0827908f63517ce17f58cfbb8e2cb5f80340fdb89`；**未部署任何原生候選**。冷啟動遊戲 PID3784，loaded-code verify 再次通過（含 fixed blocks）。
- `tools/probe_battle_runtime.py` 新增 **`--serial`**，在第一次裝置讀取前選定端點，預設保留原端點。新增離線測試確認覆寫在 pid/maps 讀取前生效且不連裝置。原資料測試12項 + native/唯讀工具測試5項，共 **17項 PASS**；不是17項遊玩測試。
- 遊戲冷啟動曾在暖機0%，之後已正常回首頁並進入自訂場，不是已確認卡死。入口截圖為 `work/custom_battle/evidence/resume_*_20261112.png`。`resume_battle_20261112.png` 為未修補 exc4，4:36 時已有完整 HUD，角色仍在保護區；**不能據此宣稱開場 HUD 時序、正式平台出生或 CPU 扣血已修好**。

#### 已接到具名 Burst 方法本體

本次從 live BSS/GOT 讀取，再與 baseline ELF `.dynsym` / `.rela.plt` 對照，地址皆為 **Burst ELF VA**：

| 系統 | 已確認的鏈 |
|---|---|
| Prepare | registry thunk `0x5FEBAB0` → BSS `0x61A93A0` → wrapper `0x23772A4` → PLT `0x6070EF0` → GOT `0x613A428` → **OnUpdate `0x23782DC`，1240 bytes** |
| 正式出生 | registry thunk `0x5FF673C` → BSS `0x61AF1D0` → wrapper `0x1DD64B8` → PLT `0x60691C0` → GOT `0x6136590` → **OnUpdate `0x1DD82B8`，5804 bytes** |

- 本次兩個 BSS 格**並非相同 target**。下方舊紀錄「兩格都指向1DD64B8」不能繼續當作通用事實。PID3784 的 Burst bias 為 `0x79AF09E00000`；這是當次值，不能跨程序沿用。這些是函式指標/靜態解碼證據，**仍不是完整PC trace**。
- Prepare 原生欄位：step **byte +0**、累積 timer float +4、waitTime float +8；singleton request query +100、PlayMode query +110、EndSimulation ECB query +120。沒有 roster 數量門檻。step0 等 `timer > waitTime` 才開啟 TeamDataUpdateRequest；1等其 disabled；2開啟角色準備；3等其 disabled；4讀 **ResetPosition**，僅 true 時啟用 transform request；5等 transform request disabled；6排入 DestroyEntity(request) 並停用自身；7Complete。不能把 step6 說成另送 ready event。
- waitTime 從3變0的條件是 PlayMode singleton 恰1個，且 mode在1..4（Tutorial/Training/HeroChallenge/Stroll），**不是 SoloMode**；Battle0仍等3秒。OnUpdate不重設step/timer，所以再次開戰的 rearm 路徑仍須驗證。
- 中間 `CombatCharacterPrepareTransformSystem.OnUpdate` 本體為 VA **`0x1E4D1F0` / 2604 bytes**，不是最終出生本體。它先排入每角色 request 建立job，設 `isCreatedinitRequests`，後續看到每角色 request query 為空即可關閉外層 request；空 query 本身不能證明曾處理完整角色名單。
- 最終出生系統只有在 self+0 spawn cache 為 null 時建快取，且先配置再枚舉出生點；太早跑可能留下空/不完整快取。這是靜態可見風險，**本場兩格快取皆null，未證明此風險已發生**。其query角色仍是+118出生點、+128角色/TeamData、+138 Random、+148 TeamCount；+158的count==1只控制team-order shuffle，不能當roster。

#### 本場唯讀證據與精確後續入口

- 自訂場讀到獨立 server/client World、SoloMode1、PlayMode0、custom_marker1、registry1527 entries。server World `0x79AEDCE1F120`，Prepare meta822、出生meta1083。targeted read 見 Prepare **step7 / flags0x8 / last_version3248437**，出生 **flags0x1 / last_version0 / self+0及+8均null**；World impl 前後一致。
- 後段 query+118有12個出生點，+128有12名角色，+138/+148各1個singleton。這是**未套enabled/filter的計數、非原子快照**，不能代替正式 `CalculateEntityCount()` 的門檻。一次全盤點加 query-details 超過120秒而被終止，其部分輸出不可當完整快照；後續改以server/已知索引縮小唯讀範圍。
- 預期人數有原生來源：`IInGameDataProvider.get_IsMaxPlayerCountFixed` IL2CPP VA **`0xE11377C`** 檢查 Data及MatchRule非null；`get_MaxPlayerCount` VA **`0xE1135EC`** 在Solo時回傳 **Data+10C（己方）+Data+110（敵方）**，非Solo時為 MatchRule.TeamCount * TeamPlayerCount。本次實讀6+6=12，Data+48 的PlayerInfos邏輯長度也為12。不是寫死12，也不是用TeamCount singleton的個數。
- 精確 Data 鏈：IL2CPP base+`0x10FB40B8` → metadata indirect → klass → static_fields(+B8) → database(+0) → **Data(database+10)**。不要漏掉database這層。`Data+48`是PlayerInfos list，+108 SoloMode，+10C/+110為Solo計數。
- **下一步先在新場step0等待窗口讀到有效request的ResetPosition，並對齊當時角色query及issuer呼叫路徑。** step7的request可能已被刪，空query不可解讀為ResetPosition=false。已解碼 accessor VA`0x23787B4`，它的cache-miss路徑會寫lookup，**不要為診斷直接呼叫**；應只讀既有 ECS chunk/type/offset並驗證entity版本、query/filter與前後一致性。
- 後續若修準備門檻，應在**發出request前或真正Burst step0之前**等待正確World的完整roster及出生點就緒，保留原team→character→transform→drain順序。只在step6阻擋太晚；同步issuer只return會丟失request，必須確認retry/await或保留pending。`ResetPosition=true`也必須限定custom且驗證真正執行的issuer，**不可把舊候選改名重跑當作新修復**。
- 本輪保留的程式變更只有探針序號選項及其離線測試；HUD開場、正式出生、CPU命中扣血仍未修復。未錄製地圖/模式與完整正式開場流程仍維持下方必要範圍，沒有用其他模式冒充已可玩。

### 續修更新：候選已否決並恢復 exc4（較下方紀錄新）

- 初始核對裝置 `127.0.0.1:16416`、443 Bootstrap PID `27324`、7888 Prizm PID `27764`。exc4 磁碟 SHA 正確；亦用 `/proc/<pid>/mem` 比對執行中的 29 個 patch sites、24 個 code blocks，確認不是「只恢復檔案但仍跑舊程式」。原 12 項資料回歸繼續通過，英雄/皮膚、完整 preset、每場 CPU 隨機選角未更動。
- **不要把 ServerWorld=null 視為所有場次的前提。** 本輪未改 exc4 的兩場實測都有獨立 `NetCodeServerWorld` / `NetCodeClientWorld`，五個準備系統皆存在，coordinator 已為 Complete(7)，但 `CombatCharacterSetInitialTransformSystem.last_version=0`。
- 第二場前段，正式 transform 所需的角色/TeamData query 為 0 實體，後段同一場變成 12，coordinator 仍停在 Complete。這支持準備可能在角色到齊前空跑完成，不能只憑 Complete 宣稱全員已準備。實讀 SoloMode=1、PlayMode=Battle(0)、有效 random seed，正式出生點有 12 個。
- issuer file `0xEB1C1E4` / ELF VA `0xEB201E4` 在 file `0xEB1C5D4` / VA `0xEB205D4` 算出 `ResetPosition=!SoloMode`，所以 local solo lifecycle 不會要求正式出生點重設。
- `tools/probe_battle_runtime.py` 新增 `--systems`、`--system-filter`、`--query-details`、`--verify-lib`，無需診斷 SO 即可唯讀盤點 World/system/query。verify 比對 manifest patches/blocks/fixed_blocks，並非整個 process memory 的 SHA。運行中逐頁讀不是原子快照；負數 count、dispose、前後 World 變動要排除。
- 關鍵佈局：`SystemState.m_WorldUnmanaged` 在 **+0xB0**，不是 +0x10。但 **IL2CPP 與實際 unmanaged struct query 配置不同**：IL2CPP `__AssignQueries` 看似 +148 為角色 query；實讀 +118=SpawnPoint、**+128=CombatCharacter/TeamData**、+138=Random、**+148=TeamCount singleton**。不要再用 IL2CPP 欄位推定實際 Burst 配置；required-query 陣列順序也不等於 struct 欄位順序。
- 已測試並**否決** `libil2cpp.prepare_barrier_candidate.so`（SHA **59a59d88326b5695634f132b9d9993dc4a1ee40974638247ce897c5e0b7d2efa**）：普通 IL2CPP `PrepareCharacterToReadySystem.OnUpdate` entry 加 guard、issuer 要求 ResetPosition=true，但實際 coordinator 仍無阻礙到7，正式 transform 未執行。其 +148 讀的是 singleton，不是 roster；**不可重跑當作修復版**。候選選項/行為已從 patcher 移除，產物僅保留供追溯。
- **裝置已恢復 exc4 並冷啟動 PID13691**；磁碟 hash `cf0f71bf476519f555108328de6fa8b2bce7a5fff3a0699330f6c1fef83c8d25`，執行中的 29 sites、24 blocks 及2 fixed blocks 已再次核對。沒有 World alias、沒有解除無敵、沒有強迫 AI。預設建置仍 bit-identical。
- `tools/test_custom_battle_native.py` 已改為4項**基線/唯讀檢查工具**測試：預設 SHA與來源不變、ELF VA/file offset翻譯及所有區塊比對、loaded code mismatch拒絕、不可信manifest拒絕且不讀裝置。不要把先前候選的離線 invariant PASS 當作候選有效。
- 保存候選開場影片 `work/custom_battle/evidence/prepare_candidate_start.mp4`，以及 `prepare_candidate_*.png`，結果未證明修復。正常配對誤入的斷線錯誤 custom_marker=0，不是此 custom-only 候選的遊玩驗證，已退出。
- 下一個精確追查點是 **實際 unmanaged/Burst dispatcher 與函式指標**，不要再只改普通 OnUpdate。新增探針 `--systems --dispatch`。registry cell ELF VA `0x10F68A38` → SystemBaseRegistry.static_fields → SharedStatic buffer；delegate UnsafeList在buffer+10，stride **0x98** 已由native `GetDelegates`確認；SystemState meta index+C8，OnUpdate Burst pointer+8、managed handle+38、GCDefeat+68、present bits+90、burst bits+92。
- 還有 generated DirectCall bypass：Prepare `Invoke` file EB23398/VA EB27398 在 Burst enabled且 pointer非null時直接br x2，否則才跳普通OnUpdate VA EB26AEC。Prepare nested class cell VA10FF6A40，transform VA10FF8EC8。僅看 BurstCompile attribute 或registry managed lane不夠，須讀 live target並歸屬模組。尚未宣稱已證明 live選擇；首頁可看到registry1527entries、兩個DirectCall.Pointer=0，戰鬥中仍需核對。
- **後續 live registry 證據（exc4 / PID13691 自訂場）**：Prepare system index242、meta822，present=0x23、burst=0x3，OnUpdate pointer落在 `lib_burst_generated.so` **file offset0x5FE7AB0 / ELF VA0x5FEBAB0**；正式transform index503、meta1083，present=0x27、burst=0x6，OnUpdate pointer為同模組 **file0x5FF273C / VA0x5FF673C**。同一場見 coordinator由0變7、last_version1241157，而transform仍0。`BurstCompiler._IsEnabled=1`、`BurstCompilerHelper.IsBurstGenerated=1`；兩個generated DirectCall.Pointer仍0。這證明registry登錄/啟用位元及目標模組，**不是完整PC trace，最終body仍須繼續跟**。
- 未修改的Burst原檔已從裝置拉到 `work/custom_battle/lib_burst_generated.baseline.so`，SHA256 **97f39de43fd8451469c897a0827908f63517ce17f58cfbb8e2cb5f80340fdb89**。`tools/disasm.py` 可直接 `--lib` 使用；`--virtual` 是將輸入**file offset**轉成顯示VA，不是將輸入改為VA。
- 兩個Burst入口是小thunk：前者讀BSS函式表VA61A93A0，後者讀VA61AF1D0；該次兩格實讀都指向VA1DD64B8/file1DD24B8，後者再branch VA60691C0。**不要把此共同target直接命名為準備/出生方法body**；可能還有dispatch/init層。BSS表不在file-backed範圍，`scripts/peek_reg.py` 不能以file讀它，要用當次module bias及runtime read。這段尚未完成解碼，不宜再做新行為修補。
- 最終驗證：原資料回歸12項 + 新增native基線/唯讀工具4項，共16項PASS；執行中的exc4再次verify通過。HUD開場、正式平台出生、CPU命中扣血 **仍未修復**。目前保留的實作變更是唯讀探針/驗證測試及本交接，沒有保留已否決候選的原生行為選項。

### 使用者補充的必要範圍與正式流程

- **未錄製的所有地圖與模式也是必要目標，不只是可行性調查。** 先修共用準備/出生/戰鬥，再逐個補齊完整 seed 與驗證目標、分數、結束、結算。
- 使用者回憶：開戰前有 1/16 類型人數 UI、逐步加入、實體虛擬牆限制離開，BOT 可受擊；出生地未確認。16先當回憶值，不要因此把現有 Antenna 6v6 改成16人。
- 使用者影片截圖確認：**隊伍展示 → VS 名單 → 角色動畫 → 上方平台 READY → START/完整 HUD → 從平台跳下**。等待區不是正式起點；不能僅補 HUD 或硬移地面。
- 原生已有 `MatchingSequenceViewModel.JoinPlayerNum/MaxPlayerNum`、matching warmup、`MatchingPlayerSpawnPointComponent`、`CombatCharacterInitializeTransformForMatchingSystem`、matching-only NoEntryWall spawn/delete request。等待區與正式 PlayerSpawnPoint 是不同路徑；目前 custom 是否正確啟用/移除牆、展示動畫仍未實證。
- 房間 catalogue 有 **27 presets、4模式、12個不同stage**，不是27個已可玩設定。1=クリスタルハンター/RuneHunt；2=アンテナハック/TerritorySuppression；3=チームサバイバル/BattleRoyale；4=キャノンエスコート/TankEscort。原生另有type5 SoloBattleRoyale，但無 captured custom preset，不可編造正式日文名或rule ID。
- catalogue：`capture/raw/0126_api_custom-match_info.json`、`0422_api_custom-match_info.json`；完整 competitive seed 仍僅 `0216_api_match_dgs-info.json`（Antenna/stage16）。其餘需重建 MatchStageSetting、spawn/event/objective/respawn 等完整資料，不可複製stage16 placements。
- `custom_battle.py` 仍只接受12016001；Prizm 401/4051仍拒絕其他rule、4053尚無backend。沒有為了顯示模式就移除資料驗證。

### 以下保留前輪記錄

- `dgs/custom_battle.py`：`local_start(..., account=...)` 讀取 `_merged_top()` 的目前角色、皮膚、色號、配件與表情；不再強制使用歸檔 preset 的 401/40101。角色的技能與戰鬥數值仍使用該角色的完整 preset，不會混用另一角色技能。
- `dgs/bootstrap_server.py`：local-start 傳入目前帳號資料，並在路由日誌列出英雄、皮膚與 CPU 名單。Bootstrap 已透過受管理的 persistent process 重啟，最後 PID 79728，process ID `bgp_1cadf0510001H9aHReJu9NxNs6`；本輪輸出在該 process 的 logs，不是舊 `bootstrap.log`。Prizm 未變動。
- `dgs/custom_battle.json`：`randomCpuCharacters=true`，每場隨機抽 11 名 CPU，從具完整 preset 的角色中選取，允許重複；`false` 可回用原本固定名單。`gameTime` 從除錯用 60 恢復 300 秒，方便完整觀察開場與戰鬥。
- 本輪實際 `_merged_top()` 選角是英雄 4、404/40401，不是舊交接假定的 403/40302。未擅改存檔為 403。HTTPS 回應已驗證為 404/40401，實拍 `diag_custom_entry.png`、`diag_active.png` 與首頁 `nav_confirm.png` 為相同服裝；CPU portrait 與模型名單也確實隨機。
- 回歸測試：`python -B -m unittest discover -s dgs -p test_custom_battle.py`，12 項 PASS。涵蓋目前帳號選角/外觀、同英雄優先選中持有紀錄、不交叉套用其他英雄皮膚、深拷貝、隨機完整 preset、固定名單開關、無效設定及原訓練資料不變。已重啟的 HTTPS API 亦驗證通過。
- `tools/disasm.py` 新增 `--lib <path>` 與 `--virtual`，可檢查實際 baseline/修補版並正確顯示 ELF VA。預設仍保留舊的檔案 offset 輸出。此工具不改 SO。

### UI、錯位與 CPU 傷害：尚未修好

- 本輪沒有提交任何新的原生行為修補。暫裝 `libil2cpp.combat_diag.so`（由現有 patcher `--diagnostics --exc-entry` 建立，hash `12c5056205307c6ed844521f0f760fd102f7298c28934ac82392fea022f2d882`，layout PASS）觀察完，已恢復 exc4 並冷啟動 PID 14338，最後裝置 hash 仍為 `cf0f71bf...`；診斷檔與 manifest 留在 `work/custom_battle/`，不代表正式修復版。
- `diag_custom_entry.png` 無 HUD；後續 `diag_active.png` 在沒有額外點擊的情況下出現完整 HUD，故不能繼續宣稱是 idle 隱藏或點擊修復。沒有證據支持永久 canvas 錯位；開場時序仍須處理。
- 診斷時 client `InGameBattleState` 與 server `InGameStateBattle` 同時 active，兩個 Prepare 都完成 (-2)。角色依然在帶有保護效果的區域，雷達多名角色集中中央，實際攻擊沒有證明扣血，分數仍 0-0。`diag_attack.png` 為攻擊後證據，不能宣稱已恢復 CPU 戰鬥。
- Runtime double-deref ELF VA `base+0x10F53AA0` -> TypeInfo cell -> NetCodeHelper class -> static_fields(+0xB8)：ServerWorld(+8) 為 null，ClientWorld(+0x10) 非 null。不要全域把 ServerWorld 指向 ClientWorld。
- BEFORE_CUSTOM 的 server `InGameStateWaitClientSetup._OnReadyCheck` 在 file `0xEB1D460` 檢查 IsCreatedServerWorld；false 時跳過正式場準備路徑。候選修法是本機專用且有順序保障的角色準備流程，不是解除無敵或強迫 AI 分支。
- 可重用候選 issuer：`InGameStateWaitClientReady.PrepareCharacterToReady` file `0xEB1C1E4`，VA `0xEB201E4`；file `0xEB1C370` 硬讀 ServerWorld，直接呼叫會因 null 拋錯。若重用，必須限定這個呼叫的 world 選擇，且等待 `PrepareCharacterToReadySystem` 完成後才送出本機開戰標記。該 system 處理 team -> character prepare -> transform prepare -> ready，不能只加 AI tag。
- 下一個精確探針：泛型 MethodInfo cells VA `0x10FF6668`（issuer request）、`0x10FF6A48`（system RequireForUpdate）、`0x10F79170/178`（本機開戰的兩個 component）。本輪 `0x10FF6A48` 的間接值仍為未解析 token `0xC0100871`，需確認 combined world 是否建立了該準備 system，不能假設它會自動執行。
- 還未修：HUD 開場時序、開場位置、CPU 命中/扣血。4039 handler 本輪沒有變動。
- 已確認正常的導航：首頁右側「バトルメニュー」約 (910,1619) -> 底部 Custom (946,1694) -> 建房 (757,333) -> Start (540,1717)。首頁中央大 Battle 按鈕不是自訂房入口，會走普通線上配對。

## 1. 目前版本

### 已安裝檔案

| 項目 | 值 |
|---|---|
| 裝置路徑 | `/data/app/~~rieZ4smY2E1_XrM_WHiAwA==/jp.colopl.gvg-2kbdyb0T6biQKvLfXO1Syw==/lib/arm64/libil2cpp.so` |
| sha256 | `cf0f71bf476519f555108328de6fa8b2bce7a5fff3a0699330f6c1fef83c8d25` |
| 本地同檔 | `work/custom_battle/libil2cpp.exc4.so` |
| 建置輸入 | `work/custom_battle/libil2cpp.before_custom.so`（sha256 `56f4ff6086b2504275fb1a10e6a4a200e9bb71c9a819cc08301c9e2c9059c758`，295,275,352 B） |
| Manifest | `work/custom_battle/libil2cpp.exc4.json`、建置輸出 `work/custom_battle/exc4_build.json` |
| 狀態 | experimental；runtime 診斷探針已裝但**沒有命中過** |

### 建置指令

```bash
cd /d/Claude/Unity/FestibattleRE
python tools/patch_custom_battle.py \
  work/custom_battle/libil2cpp.before_custom.so \
  work/custom_battle/libil2cpp.exc4.so \
  --exc-entry > work/custom_battle/exc4_build.json 2>&1
python tools/check_custom_battle_layout.py \
  work/custom_battle/libil2cpp.before_custom.so \
  work/custom_battle/libil2cpp.exc4.so
```

`check_custom_battle_layout.py` PASS 只代表 ELF／頁面／原指令完整性，**不代表遊戲可玩**。
`exc4_build.json` 產生後即為現行 manifest 的來源。

### 部署指令

adb：`C:/Program Files/Netease/MuMuPlayer/nx_main/adb.exe`，序號 `127.0.0.1:16416`。

```bash
ADB="C:/Program Files/Netease/MuMuPlayer/nx_main/adb.exe"
PKG_PATH="/data/app/~~rieZ4smY2E1_XrM_WHiAwA==/jp.colopl.gvg-2kbdyb0T6biQKvLfXO1Syw==/lib/arm64/libil2cpp.so"

"$ADB" -s 127.0.0.1:16416 shell am force-stop jp.colopl.gvg
"$ADB" -s 127.0.0.1:16416 push work/custom_battle/libil2cpp.exc4.so /data/local/tmp/libil2cpp.exc4.so
"$ADB" -s 127.0.0.1:16416 shell "su -c 'cp /data/local/tmp/libil2cpp.exc4.so $PKG_PATH && chown system:system $PKG_PATH && chmod 644 $PKG_PATH && restorecon $PKG_PATH && sha256sum $PKG_PATH'"
```

注意：套件更新後 `/data/app/~~...==` 這段會變，換版前先用
`pm path jp.colopl.gvg` 重新確認。安裝後必須**冷啟動**（force-stop 後由桌面啟動），
native library 才會重新載入。

---

## 2. 最近修改

### 原始碼／資料

| 檔案 | 內容 | 狀態 |
|---|---|---|
| `dgs/prizm_server.py` | 新增 service 401 `cmd 4043 VoteRematchForCustomMatch`、`cmd 4011 LeaveCustomMatch` handler | **已驗證有效**，prizm 已重啟（PID 27764） |
| `dgs/bootstrap_server.py` | 結算改用本場 `playerResults` 重建排名／MVP／成員；`homeResume=False`；移除舊個人檔與 `userIconPath` | 已生效，bootstrap 已重啟（PID 19948） |
| `dgs/custom_battle.py` | 產生本機自訂房資料；規則 12016001、stage 16、6v6；CPU 帶 `playerAi` | 運作中 |
| `dgs/custom_battle.json` | `playerCharaId=4`、固定 11 個 CPU id、`gameTime=60` | 目前設定 |
| `tools/patch_custom_battle.py` | 29 patches、24 個 appended blocks、2 個 fixed blocks | exc4 由它生成 |
| `tools/check_custom_battle_layout.py` | ELF／layout 完整性檢查 | 只證明檔案結構 |
| `docs/HANDOFF_custom_home.md` | 舊交接，安裝 hash 已過期 | 讀歷史用，不要照抄現況 |
| `work_report/2026-11-11.md` | 10:15–17:27 的實驗與實測 | 最後一筆是舊的 11669dd4 狀態 |

### 修補位址 → 方法（exc4，29 筆）

| 位址（file offset） | 目標 | 作用 |
|---|---|---|
| `0x8789814` `0x8789e70` `0x8792130` `0x87895b0` | `InGameMainScene.MoveNext` | 自訂房本機流程 gate |
| `0x8798394` | `InGameProcess.MoveNext` | 同上 |
| `0x87c89e4` | `InGameSetupFlowImpl.MoveNext` | 同上 |
| `0x85077b4` | `MatchingSequence.MoveNext` | 本機配對 |
| `0xeefc5e4` | `MainSetupFlowImpl.MoveNext` | PlayMode getter gate（第 8 gate） |
| `0xeb8aba4` | `CombatCharacterSpawnSystem.OnUpdate` | spawn getter gate（第 9 gate） |
| `0xea9b86c` `0xea9c028` `0xea9bafc` | `BattleResultCalculateSystem.MoveNext` | 本機結算 |
| `0xeb1bf94` `0xeb1c018` | `InGameStateResult.Update` | 空 server World 時不丟例外 |
| `0x89376bc` `0x8938618` `0x893be30` | `InGameBattleGameSetState.MoveNext` | 本地結束路徑 |
| `0x8d28eb0` `0x8d2df90` `0x8d35fec` | `MatchResult.MoveNext` | 不等隊友／不彈確認框 |
| `0x8d6a514` `0x8d6af5c` | `StateMatchResultGameSet.MoveNext` | 同上 |
| `0x8d6f6fc` | `StateMatchResultStart.MoveNext` | 同上 |
| `0xe55acb4` `0xe55b11c` `0xe55b120` `0xe55a7f4` | `TextureLoader.MoveNext` | 頭像下載失敗軟處理 |
| `0x8290334` | `AppGameScene.ProcessException`（entry） | 例外探針，**從未命中** |
| `0x82909f8` | `AppGameScene.<RunAsync>b__96_0`（entry） | 例外探針，**從未命中** |

`fixed_blocks`：

- `exception_entry_dump` @ file `0xff112a0` / VA `0xFF152A0`，815 B
- `process_exception_probe` @ file `0xff115d0` / VA `0xFF155D0`，201 B

附錄 block 24 個（`custom_timeout` … `custom_load_null_holder`），VA 從
`0x104AD450` 到 `0x104AD9A0`，是自訂流程的 stub；marker 每次 OnCreate 清零，
只在 custom Battle 設 1。`custom_marker_va=297790816`（0x11BFED60），
`diagnostic_va=null`。

### 尚未完成／不要覆蓋

- **`libil2cpp.exc4.so` 是現行可跑版**：不要用 `libil2cpp.ui1.so`、`exc2`、`exc3`、
  `debug`、`exclog`、`custom` 直接蓋掉。要改就從 `before_custom.so` 重新生成新名字。
- `libil2cpp.ui1.so`（sha `07c4a17f…`）：只比 exc4 多 8 bytes，
  在 `0x87277EC`（`HomeScene.OnBattle`）把 `ffc303d1fe570da9` 改成
  `01008052bd050014`（`mov w1,#0; b 0x872CEE4`），是「點戰鬥跳到規則選擇」的導航除錯；
  安裝 `cp` 被拒，**從未實際執行**。`ui1_boot.png` 的「ゲームサーバーから切断されました」
  與它無關。
- `libil2cpp.exc2.so`（`3acab5c6…`）、`exc3.so`（`c00eb80f…`）：例外探針的前兩版，
  已被 exc4 取代。
- `libil2cpp.before_custom.so` 是乾淨母檔，任何重建都以它為輸入，不要原地改。

---

## 3. 實測狀況

### UI

- **自訂房畫面正常**：21:37 實拍 `work/custom_battle/evidence/handoff_now.png`
  顯示房間 420339、1/12、Team A/B、規則「アンテナハック／古代遺跡：コロッセオ」、
  スタート／退出都在；頭像顯示「ノア色」。
- **戰鬥 HUD**：較早的正式場 `formal_battle_436.png`、`formal_timer_and_move.png`
  （2:45）、`formal_after_move_skill.png`（3:24）有完整 HUD、計時、雙方 6 人頭像。
  最新 21:02 的 `verify_05/06` 看不到 HUD，**最可能是閒置自動隱藏，尚未用點擊喚回驗證**；
  不能據此宣告 UI 修好或壞掉。
- **錯位**：使用者說的「戰鬥開始時錯位」在最新一輪沒有做逐幀對照，無法確認已修；
  已確認的是橫幅文字被裁切（不是整套 UI 沒載入）。native 版沒有 UI 排版修補，
  UI 是遊戲自己的 prefab／流程。
- 技能鈕右下仍是「未取得」；分數 0%–0%。

### 皮膚

- 玩家 preset（captured 0280）與 `scripts/chara_lib.json` 的 chara 4 都是
  `equipSkinId=401`、`equipSkinColorId=40101`。
- 最新主畫面／房間／戰鬥截圖都是同一套藍紫衣裝；若預期是 `403/40302`，
  **目前沒有套用**。`dgs/slots.json` 只覆寫 name／jewel／level／playerCharaId，
  沒有 skin 欄位，所以皮膚不是由 slots 控制。
- 結論：皮膚「不正確」在最新這輪沒有重現成不同圖；但也沒有主動改成 403/40302。

### CPU

- CPU 名單是固定的 11 個 id（`1,3,14,4,47,34,41,34,14,39,36`），**不是隨機**。
- 場上 CPU 會出現、有名字、血條、鎖定框，會移動／播動作。
- 較早 10:15 的觀察：**攻擊打不中**，傷害與目標計分未被證實（0–0）。
  最新 build 沒有針對命中／傷害做任何修補，所以不能宣稱已恢復 CPU 戰鬥。
- 12 人生成 gate（第 9 gate）只保證 spawn 流程走完，不保證 AI 命中判定。

---

## 4. 診斷資料

### 已驗證的根因與修法（4043）

`dgs/prizm_live.log`：

```
2610 [prizm 20:53:34] RPC service=401 cmd=4043 req=4 body=810101 (no handler)
3192 [prizm 21:04:53] RPC VoteRematchForCustomMatch req=4 type=1
3255 [prizm 21:05:52] RPC LeaveCustomMatch req=5 body=8101aa4e6f6168c2b754657374
```

- 舊行為：ホーム →「ルームに戻りますか？」送 `VoteType Negative(1)`，
  prizm 沒有 4043 handler → 6 秒 RPC timeout → networkerror → 再起動。
- 修好後：21:04:53 回 `type=1`，回房超過 20 秒無對話框（`verify_12/13`）；
  按退出送 4011，乾淨回主畫面（`verify_14/15`）。
- **這是目前唯一從頭到尾證實有效的 recent fix。**

### 新增的未處理 RPC（21:30）

```
4249 [prizm 21:30:08] RPC service=401 cmd=4039 req=5 body=8101c2 (no handler)
4256 [prizm 21:30:08] RPC service=401 cmd=4039 req=6 body=8101c2 (no handler)
```

`4039 ChangeInfoOpen` 目前也沒有 handler；這次沒有造成斷線（ping 持續），
但屬於下一個要補的 RPC。`8101c2` = `{1: false}`。

### Runtime probe

- `exception_entry_dump`：debug VA `0x11BFED10`，magic `0x4239`，hit counter。
- `process_exception_probe`：debug VA `0x11BFEDB0`，magic `0x5045`。
- exc4 實機讀取兩個 buffer **全為 0**，logcat 沒有 `FESTIB_EXC`。
  → 「再起動對話框」不是走 `AppGameScene.ProcessException` / `b__96_0`；
  這條診斷路徑**已確認無效**（探針本身無害，可留著）。
- 20:53 之前的 4043 `(no handler)` 才是對話框的真正來源。

### 已確認無效的修法

1. `TextureLoader` 頭像軟處理四版：`319e246c`、`470f651a`、`0bfa45cd`、`11669dd4`
   — 都還是在回主畫面跳再起動框；`470f651a` 甚至暖機 SIGABRT。
   `11669dd4` 被舊交接誤記為現行版。
2. `AppGameScene.ProcessException` / `b__96_0` entry 探針 — 零命中，與此 bug 無關。
3. `libil2cpp.ui1.so` 的 `HomeScene.OnBattle` 8-byte redirect — 安裝被拒，從未生效。
4. 手動跳過 DGS 等待、`ABZFR` 改 false、直接清 static World 等 10:44–13:57 版本
   — 有的閃退，有的停在計分；已被 14:24 之後的本地結算路線取代。
5. 只改 `_LoadImpl` 的 `GetResult`／`Load` 而不處理 `UnityWebRequest` 失敗
   — 例外仍在別處，無效。

### 截圖索引（`work/custom_battle/evidence/`）

| 檔案 | 內容 |
|---|---|
| `handoff_now.png` | 21:37 現況：自訂房 420339，1/12，無錯誤 |
| `verify_00`–`verify_04` | 主畫面 → 規則 → 自訂 tab → 房間 → 戰鬥 intro |
| `verify_05/06` | 21:02 戰鬥，HUD 未見（疑似 idle 隱藏） |
| `verify_07/08/09` | DRAW 結算、MVP/TOP6、按鈕 |
| `verify_10`–`verify_13` | ホーム確認 → 轉場 → 回房 → 20 秒後無錯誤 |
| `verify_14/15` | 退出確認 → 回主畫面 |
| `formal_battle_436.png` | 完整 HUD、計時 4:36 |
| `formal_timer_and_move.png` | 計時 2:45、移動中 |
| `formal_after_move_skill.png` | 計時 3:24、技能後 |
| `ui1_boot.png` | 伺服器斷線框，與 ui1 無關 |
| `logcat_repro.txt`、`logcat_live.txt`、`logcat_exc3.log` | logcat |

---

## 5. 執行環境

| 項目 | 值 |
|---|---|
| 模擬器 | MuMu Player（Netease），Android 12 / API-32，arm64-v8a |
| adb | `C:/Program Files/Netease/MuMuPlayer/nx_main/adb.exe` |
| 裝置序號 | `127.0.0.1:16416` |
| 解析度／dpi | 1080×1920 / 280 |
| 套件 | `jp.colopl.gvg` 2.12.2（versionCode 99），PID 5006 |
| 專案根 | `D:\Claude\Unity\FestibattleRE` |

### 執行中的服務（主機 Windows）

| 服務 | PID | 位址 | 指令 |
|---|---|---|---|
| Bootstrap API | 19948 | `0.0.0.0:443` | `python -u dgs\bootstrap_server.py` |
| Prizm realtime | 27764 | `0.0.0.0:7888` | `python -u dgs/prizm_server.py` |

日誌：`dgs/bootstrap.log`（UTF-16LE，看最新請求與 `/internal/dgs/battle-finish`）、
`dgs/prizm_live.log`（RPC 與 ping）、`dgs/prizm_live_err.log`（目前空）。

### 模擬器 hosts（`/system/etc/hosts`）

```
10.0.2.2 api.gvg.colopl.jp
10.0.2.2 asset.gvg.colopl.jp
10.0.2.2 image.gvg.colopl.jp
10.0.2.2 app.gvg.colopl.jp
```

MuMu 的 `10.0.2.2` 指向主機；443/7888 由上面兩個 Python 服務接收。
目前沒有殘留 iptables NAT。重開機／重啟模擬器後需確認 hosts 仍在、
兩個服務已啟動，再冷啟動遊戲。

### 冷啟動節奏

1. 確認 hosts 與 443/7888 監聽。
2. `adb shell am force-stop jp.colopl.gvg`。
3. 從桌面啟動遊戲（必須新程序才會載入新 `libil2cpp.so`）。
4. 進カスタムマッチ → 房間 420339 → スタート。
5. 戰鬥結束後回房／退出，觀察 prizm log 是否有新的 `(no handler)`。

---

## 接手時的第一件事

先跑這三條確認「還是同一個版本」：

```bash
"$ADB" -s 127.0.0.1:16416 shell "su -c 'sha256sum /data/app/~~rieZ4smY2E1_XrM_WHiAwA==/jp.colopl.gvg-2kbdyb0T6biQKvLfXO1Syw==/lib/arm64/libil2cpp.so'"
"$ADB" -s 127.0.0.1:16416 shell pidof jp.colopl.gvg
tail -c 3000 dgs/prizm_live.log
```

sha 應為 `cf0f71bf…`；若不是，先確認誰換了 library，再決定要不要重建 exc4。

目前**尚未**完成、也不要宣稱完成的需求：

1. 戰鬥 UI 消失（需先驗證是否只是 idle 自動隱藏）。
2. 戰鬥開始錯位（未逐幀驗證）。
3. 英雄皮膚改成預期版本（目前 401/40101）。
4. CPU 攻擊命中與扣血（目前打不中、0–0）。
5. CPU 出角隨機（目前固定 11 個 id）。
6. `4039 ChangeInfoOpen` 尚無 handler。
