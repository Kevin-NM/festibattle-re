# 放置官方資產與資料

手上已有專案使用的官方資料時，把備份的 `assets/` 內容複製到這裡。請保留原檔名和相對路徑，讓 `a/`、`api/`、`contents/` 位於這個資料夾下。

| 目錄 | 檔案 |
| --- | --- |
| `data/assets/a/` | 遊戲資產包和 manifest，保留原有子目錄 |
| `data/assets/api/fixed-data/load/` | 固定資料的 `.msgpack` 檔 |
| `data/assets/contents/` | 內容資源，保留原有子目錄 |

Git 只追蹤本說明和各目錄的佔位檔。HTTP 抓包匯出檔的放置方式見[抓包資料說明](../capture/README.md)。

## Guest RE 離線資料包

```powershell
python -B client/build_re_data_pack.py work/re-dist/Festibattle-Guest-Data-RE.zip
```

工具依現行 manifest 核對遊戲資產包的版本檔名和大小，並保留 ZIP 內的 `assets/` 相對路徑。ZIP 另含固定資料與內容資源，也會保留備份中已套用的專案資產調整。建置完會檢查 ZIP 內每一個檔案的 CRC。資料包供本機使用，留在 Git 忽略的 `work/`。

這份 ZIP64 資料包供電腦整理備份。Guest RE 的建置流程另外把遊戲資產封裝成同一組 Android 安裝分割檔，由 App 首次啟動時準備本機快取。[Guest RE 建置說明](../docs/guest-re-prototype.md)
