# CLAUDE.md

共用規則都在 AGENTS.md，這裡只放 Claude Code 專用的補充。兩份有衝突時，以 AGENTS.md 為準。

@AGENTS.md

## Claude Code 補充

- 使用者常透過 Remote Control 從手機操作。回覆要自成一段、能直接讀懂，不要寫「見上方」。
- 需要瀏覽器時（Cloudflare、Oracle 等主控台），用 Claude in Chrome。登入、付款、貼金鑰都交給使用者自己做。
- 長時間的建置或下載（`build.py` 約數分鐘、`.apks` 約 5.6 GB）放到背景執行，不要輪詢。
- 遠端指令要等待時，用 `until <條件>; do sleep 1; done` 的方式，不要單獨 `sleep`。
- 要記住的跨 session 偏好，寫進 Claude 的 memory；專案進度寫進 `work_report/`；長期說明寫進 `docs/`。
