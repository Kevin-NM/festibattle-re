# data/

本機遊戲資料。除了說明檔與空資料夾標記，這裡的內容都不進入 Git。

| 路徑 | 內容 | 執行時需要 |
|---|---|---|
| `assets/` | 遊戲資產包、固定資料、內容資源（見 [assets/README.md](assets/README.md)） | 是：伺服器、轉蛋、地圖、Guest 資產 |
| `cache_seed/` | 推送到裝置下載快取的資產副本 | 修補 AI 與介面資產時 |
| `capture/` | 擷取的官方 API 回應（見 [capture/README.md](capture/README.md)） | 是：`capture/raw/` 是伺服器回應的基底 |
| `chara_lib.json` | 由 `research/scripts/build_chara_lib.py` 產生的角色資料庫 | 是：自訂對戰 |
| `apk/` | 原始遊戲 APK 與拆分檔 | 建置客戶端時 |
| `extract/` | 從 APK 取出的 `libil2cpp.so`、`global-metadata.dat` 等 | 研究與修補時 |
| `dump/` | Cpp2IL 反組譯輸出、API 端點清單 | 研究時 |
| `device_backup/` | 模擬器存檔與內容快取的備份 | 回復時 |
