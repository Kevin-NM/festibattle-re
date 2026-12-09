# CLAUDE.md

共用規則在 AGENTS.md，這份只補 Claude Code 專用的事項。這台機器的環境和擁有者偏好放在 `CLAUDE.local.md`，它會引入 `AGENTS.local.md`，兩個檔案都不進 Git。

@AGENTS.md

## Claude Code 補充

- 長時間的工作放到背景執行，不要輪詢。例如 `build.py` 要跑幾分鐘，`.apks` 有數 GB。
- 要等遠端條件成立時，用 `until <條件>; do sleep 1; done`，不要單獨 `sleep`。
- 跨 session 的使用者偏好寫進 Claude 的 memory，專案進度寫進 `work_report/`，長期說明寫進 `docs/`。
