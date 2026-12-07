# 放置 HTTP 抓包匯出檔

這裡是本機測試與回放工具使用的 HTTP 抓包資料位置。請依[官方資產與資料說明](../assets/README.md)將遊戲資產和固定資料放入 `data/assets/`。

如果已有這個專案格式的匯出檔，將 `*.json` 和同名前綴的 `*.res.bin`、`*.req.bin`（若有）直接放入 `data/capture/raw/`。保留原檔名與配對關係，檔案放在 `raw/` 這一層。本機讀取工具會使用這個路徑。

如果手上只有 mitmproxy 的 `.mitm` 封存檔，將它放在 `data/capture/flows.mitm`。在 `data/capture/raw/` 尚未放入其他抓包資料的工作副本中，從專案根目錄執行下列指令。它會離線讀取封存並把匯出檔寫入 `data/capture/raw/`。

```sh
mitmdump -n -r data/capture/flows.mitm -s research/scripts/cap.py
```

需要本機角色資料庫時，在專案根目錄執行 `python research/scripts/build_chara_lib.py`，用 `data/capture/raw/` 裡的對戰資料產生 `data/chara_lib.json`。這個指令需要 Python 的 `msgpack` 套件。

Git 只追蹤此說明及 `raw/` 的空目錄佔位檔。抓包封存、匯出檔與產生的角色資料庫會留在本機。
