# 自我改善閉環

> 本文是 [.ai-collab/improve/README.md](../../.ai-collab/improve/README.md) 的繁體中文翻譯（2026-12-10）。兩者內容不一致時，以英文原文為準。文中的相對路徑以原文所在的 `.ai-collab/improve/` 為基準。

這個閉環讓系統根據自己的紀錄改善*開發的方式*：量測、找出問題、提出改動、在隔離環境測試、依它自己改不了的規則接受或拒絕，並把驗證過的結果變成可執行的資產。需求：Python 3.8 以上（只用標準函式庫）與 git。不需要任何服務、資料庫或模型 API。

閉環大部分是確定性腳本；模型只用來分析已起草的提案與建置候選方案。邊界：[SAFETY.md](../../.ai-collab/improve/SAFETY.md)。模型步驟的角色合約：[IMPROVER_PROMPT.md](../../.ai-collab/improve/IMPROVER_PROMPT.md)。

## 循環步驟

| 步驟 | 執行者 | 指令／檔案 |
| --- | --- | --- |
| 1 觀測 | 腳本 | `python scripts/collab/metrics.py collect` -> `metrics/snapshot-*.json` |
| 2 偵測 | 腳本 | `python scripts/collab/detect.py` -> `signals.ndjson`，起草 `proposals/IP-####.md` |
| 3 分析、研究、提案 | IMPROVER（模型） | 填寫提案；`improve.py set IP-#### PROPOSED` |
| 4 凍結規格 | IMPROVER，接著由腳本 | `experiments/IP-####/spec.json`；`python scripts/collab/evaluate.py freeze IP-####` |
| 5 排序優先、核准實驗 | 依 SAFETY.md 由 ORCHESTRATOR 或 HUMAN_OWNER | 在寫任何 candidate 程式碼**之前**，把凍結的規格與提案提交到受信任的 ref（`gate.json` `trusted_ref`，預設 `main`）；`improve.py set IP-#### APPROVED_FOR_EXPERIMENT`。沒有這一步，評估器最多只會判定 Conditional。 |
| 6 建置 candidate | IMPROVER | 分支 `improve/IP-####`，使用自己的 worktree |
| 7 量測 | 腳本（基準）或 pilot | `scripts/collab/bench/*.py` -> `attempt-N/{baseline,candidate}.json` |
| 8 評估 | 腳本 | `python scripts/collab/evaluate.py run IP-#### --attempt N`；`evaluate.py guard` |
| 9 判定 | `gate.json` 的規則 | Accepted / Conditional / Rejected / Deferred / Inconclusive |
| 10 發布 | HUMAN_OWNER | 一次變更完成（`release_mode` `on_merge`，FD-0006）：先 commit 寫出提案編號的決定紀錄（Conditional 的提案再加上 `experiments/IP-####/release-evidence.json`），再執行 `improve.py set IP-#### RELEASED --decision <編號>`，更新 `FRAMEWORK.json` 版本與 `CHANGELOG`；HUMAN_OWNER 合併即為發布。兩條路（SAFETY.md「Release routes」）：評估器判定 Accepted；或 Conditional 的提案依真實開發的實測證據由人核准（以 `evaluate.py release-check IP-#### --decision <編號>` 檢查）。合併後由 `improve.py verify` 在受信任的 ref 上重新檢查（CI：`.github/workflows/collab-checks.yml`）。 |
| 11 監測 | 腳本 | 之後各輪的 snapshot 與凍結的 baseline 比較 |
| 12 整合知識 | IMPROVER | `improve/LESSONS.md`（框架，`F-###`）或專案共用記憶的一筆條目（`memory.py add`），附 `Status`、`Evidence`、`Enforced by` |

`python scripts/collab/improve.py cycle` 執行步驟 1-2，並在 `loop-state.json` 存檢查點。`improve.py next` 列出每份開放提案的下一步，所以新的 session 不需要對話紀錄也能接手。`improve.py status` 列出所有提案及其狀態。

## 何時執行循環（觸發條件）

觸發條件都便宜且以規則判斷，不需要呼叫模型：

- 每次 job 結案時（結案檢查會執行 `improve.py cycle`）；
- 使用者對流程給出回饋時（例如「問太多了」、「這一直壞掉」）：執行一輪循環，若沒有偵測器涵蓋，就手寫一份提案；
- 出現 `loop.limit_reached`、`agent.failed` 或反覆出現 `state.reconciled` 事件時；
- 手動：`improve.py cycle`，或用 `improve.py propose DET-XXX-01` 讓某個偵測器的提案超過每輪上限也能起草。

偵測器只負責*起草*；每輪上限、開放提案上限與簽章去重（`budgets.json`）避免閉環用大量提案淹沒團隊。

## 檔案位置

| 內容 | 路徑 | 擁有者 |
| --- | --- | --- |
| 驗收規則、受保護路徑 | `gate.json` | HUMAN_OWNER（受保護） |
| 預算、停止規則、session 上限 | `budgets.json` | HUMAN_OWNER（受保護） |
| 偵測器與門檻 | `detectors.json` | 透過提案修改 |
| 事件詞彙 | `event-types.json` | 透過提案修改 |
| 參考價格 | `pricing.json` | HUMAN_OWNER；僅供參考，不是實際支出 |
| 提案、實驗、snapshot、signals、循環狀態 | `proposals/`、`experiments/`、`metrics/`、`signals.ndjson`、`loop-state.json` | 專案資料；絕不複製到其他專案 |

Template repository 把自己的框架歷史存在 `framework/improvements/`（`COLLAB_IMPROVE_DIR=framework/improvements`），因此不會被複製到各專案。當 repository 裡有 `framework/improvements/`、卻沒有設定這個變數時，腳本會停下來而不是自行猜測：如果是在 template 裡，代表忘了設定變數（否則提案會寫進會發布出去的 `.ai-collab/improve/`）；如果是用「Use this template」建立的專案，這個資料夾是 template 的歷史，應該移除。

## 查看結果

- `python scripts/collab/metrics.py show`：最新的 snapshot，包含工作流程、自主性、帳務、token、參考成本。
- `python scripts/collab/bench/run_kinds.py --repo <project> [--since D] [--until D] [--runs]`：依種類區分的 Executor 執行（澄清停下、第一次實作、返工）、依原因代碼（`scope`、`spec`、`other`）區分的停下，以及各種類的 input token。每個 snapshot 的 `executor_runs` 區段是同一組數字。執行的種類依它的結束方式決定：做完實作之後才以 `NEEDS_CLARIFICATION` 或 `BLOCKED` 結束的執行，算停下或 blocked，不算實作。
- `python scripts/collab/contract_check.py TASK-### [--rev REV] [--limit N] [--all]`：合約範圍預先檢查（IP-0002 選項 E）：列出提到 Allowed Files 裡檔案的檔名、自己卻不在允許範圍內的已追蹤檔案，測試檔優先，最多 15 個。Orchestrator 在確認合約之前執行（`ORCHESTRATOR_PROMPT.md`「Contract Writing Rules」）。`python scripts/collab/bench/contract_replay.py --repo <project>` 會在過去的合約上重播它。
- `experiments/IP-####/result.md`：判定結果與每一項檢查。
- Token 與成本：snapshot 記錄依工具與模型量測到的 token。`reference_cost` 用 `pricing.json` 換算 Claude 的用量；這是按量計費的等值金額，**不是**訂閱方案的實際花費。Codex 只報 token，不附價格。

## 發布、版本與回滾

- 框架版本記在 `.ai-collab/FRAMEWORK.json`；`framework-manifest.json` 保存每個框架所有檔案的雜湊值。
- 專案用 `python scripts/collab/fwversion.py upgrade --template <template checkout>` 升級（先 dry run，再加 `--apply`，最後一個 commit）。專案自己改過的檔案絕不會被覆寫；它們會被列出來供審閱，也是回饋上游的候選（`fwversion.py status`）。
- 進行中的 job 維持原框架：在 job 之間升級，並在 job 的第一個事件記錄版本。
- 回滾：在專案中 `git revert` 升級的 commit；在 template 中 revert 發布的合併，並提升 patch 版本號。
- 在真實專案上試行候選框架時，使用該專案的獨立 worktree（`../<project>.fw-pilot`，分支 `trial/fw-<version>`），絕不使用專案的主 checkout。

## 暫停與恢復

`python scripts/collab/improve.py pause --note "原因"`／`resume`。狀態都在檔案裡，不會遺失任何東西。

## 加入其他專案

在該 repo 裡執行 `python <template>/scripts/collab/init.py` 安裝框架（它會列出要改的內容並問一次；給腳本用時加 `--yes`；不要保留 template 的 `framework/` 資料夾）。該專案自己的帳本會從 `.ai-collab/improve/` 下的空資料開始。其中 `Scope: framework` 的改善提案，以在 template 的 `framework/improvements/` 開一份提案的方式回饋上游，並引用該專案的 snapshot 與結果檔。
