# 放置官方資產與資料

手上已有專案使用的官方資料時，把備份的 `assets/` 內容複製到這裡。請保留原檔名和相對路徑，讓 `a/`、`api/`、`contents/` 位於這個資料夾下。

| 目錄 | 檔案 |
| --- | --- |
| `assets/a/` | 遊戲資產包和 manifest，保留原有子目錄 |
| `assets/api/fixed-data/load/` | 固定資料的 `.msgpack` 檔 |
| `assets/contents/` | 內容資源，保留原有子目錄 |

Git 只追蹤本說明和各目錄的佔位檔。HTTP 抓包匯出檔的放置方式見[抓包資料說明](../capture/README.md)。
