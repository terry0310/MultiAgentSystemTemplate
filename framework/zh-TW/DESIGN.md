# 設計：協作框架的自我改善

> 本文是 [../DESIGN.md](../DESIGN.md) 的繁體中文翻譯（2026-12-10）。兩者內容不一致時，以英文原文為準。

2026-12-10 撰寫，讀者是維護者。動機與證據：[ANALYSIS.md](ANALYSIS.md)。操作手冊：[IMPROVE-README.md](IMPROVE-README.md)（原文 [.ai-collab/improve/README.md](../../.ai-collab/improve/README.md)）。

## 原則

1. 先量測再改動；每個數字都標示為實測、估算或判讀。
2. 凡是計數、比較或檢查，一律用確定性腳本；模型只用於診斷與建置候選方案。
3. 改善者永遠無法掌控自己的驗收：凍結的規格、以規則判定的評估器、受保護的閘門、由人核准的發布。
4. 教訓最後要落實成可執行的資產（腳本、hook、lint、條款），因為在試行專案中，文字教訓沒能防止重複發生。
5. 最小複雜度：不新增 agent、服務或資料庫。只新增一份角色合約（IMPROVER），任何既有 agent 都能在獨立的 session 中擔任。

## 架構

```
專案日常工作（角色不變）                                template repo
  events.ndjson、git、工具 log、transcript               framework/improvements/
          |                                                  （框架層級的 IP、
          v                                                   實驗、snapshot）
  metrics.py ──> snapshot（只有計數）──> detect.py ──> signals.ndjson
                                               |  （規則、上限、依簽章去重）
                                               v
                                         proposals/IP-####.md  (DRAFT)
                                               |  IMPROVER（模型）：根因、候選方案
                                               v
                       spec.json ──freeze（sha256 寫入提案）──> 在 improve/IP-#### 分支上的 candidate
                                               |
                            bench/*.py 或 pilot job -> attempt-N/{baseline,candidate}.json
                                               v
                     evaluate.py run（gate.json 規則）+ guard（受保護路徑）
                                               v
               Accepted / Conditional / Rejected / Deferred / Inconclusive
                                               | （發布需人核准）
                                               v
         FRAMEWORK.json + manifest + CHANGELOG ──fwversion.py upgrade──> 各專案
                                               |
                               LESSONS.md（F-###，隨框架發布）／ MEMORY.md（M-###，專案所有）
```

持久化狀態：`loop-state.json`（循環檢查點、狀態歷程）、提案檔（狀態列）、實驗資料夾、signals。每一步都是先寫檔再 commit，所以任何 session 都能用 `improve.py next` 接手。

## 元件

| 元件 | 檔案 | 說明 |
| --- | --- | --- |
| 可觀測性 | `scripts/collab/metrics.py` | 事件、git、Codex JSONL 用量、Claude transcript（依 message id 去重；分開計算 cache read／write）、帳本、每個 lane 的統計、問題協定、參考成本、依種類區分的 Executor 執行（澄清停下、第一次實作、返工）與依原因代碼區分的停下。不複製任何內容。 |
| 事件寫入 | `scripts/collab/event.py` | 系統時鐘、標準詞彙（`improve/event-types.json`）、別名對應、檢查模式；澄清停下沒有原因代碼時拒絕寫入。 |
| 偵測 | `scripts/collab/detect.py`、`improve/detectors.json` | 針對 snapshot 路徑的門檻規則（`len:`、`max:`、`ratio:`）；依嚴重度排序；每輪與開放提案的數量上限；依簽章去重；被拒後的冷卻期。 |
| 提案格式 | `improve/templates/PROPOSAL_TEMPLATE.md` | 狀態、簽章、證據（自動填入）、根因、假設、四個面向的候選方案表、影響與成本、計畫、驗收、回滾、結果。 |
| 循環驅動 | `scripts/collab/improve.py` | `cycle`、`next`、`status`、`set`（檢查狀態轉換；ACCEPTED 需要 Accepted 的結果）、`propose`（手動觸發）、`pause/resume`。 |
| 評估 | `scripts/collab/evaluate.py`、`improve/gate.json` | `freeze`、`run --attempt N`、`guard`。凍結的規格必須在 candidate 之前就放在受信任的 ref 上（每個加入 candidate 的 commit 都必須是該 ref first-parent 歷史中第一個含有規格的 commit 的嚴格後代，FD-0005）；受保護路徑取自 base ref 加上內建清單；git 錯誤時 fail closed；即使規格漏列，gate 的護欄指標也會套用；未知的資料類型直接拒絕。護欄指標可用絕對值或相對 baseline；目標指標可用相對或絕對變化；最少樣本數；資料類型上限（估算最多 Conditional）；最多嘗試次數；部分達標 -> Conditional。 |
| 基準 | `scripts/collab/bench/` | 用真實 log 產生 baseline／candidate 檔案的重播工具。 |
| Token 衛生 | `summarize.py`、`context_guard.py` | 工具輸出摘要器（絕不丟棄失敗標頭）；orchestrator context 的 PostToolUse hook。 |
| 知識 | `memory.py`、`improve/LESSONS.md`、`MEMORY.md` | 狀態生命週期、`Enforced by`、以搜尋取代整份讀取、lint（缺欄位、重複、過期、已驗證卻沒有強制機制）。 |
| 自適應工作流程 | `WORKFLOW_ROUTING.md` | QUICK／Standard／UI／HIGH_RISK 四種 lane、依返工分析制定的派工前檢查、確定性優先清單；每個任務記錄 lane 並加以量測。 |
| 決策委派 | `ASSIGNMENT.md`「Decision Delegation」、ORCHESTRATOR「Asking The Human Owner」 | strict／standard／broad；問題格式附分類與建議；記錄回答；DET-DELEG-01 提議擴大委派，由擁有者決定。 |
| 版本管理 | `FRAMEWORK.json`、`framework-manifest.json`、`fwversion.py`、`framework/CHANGELOG.md` | 區分框架所有與 seed（專案所有）的檔案；status／upgrade／差異檢查；沒有 manifest 的專案改用 git 歷史判斷。 |
| 安全 | `improve/SAFETY.md`、`gate.json` 的受保護路徑、`budgets.json` | 改善者可以改與不可以改的範圍；核准層級；停止規則。 |
| 發布路徑 | `gate.json` `release_routes`、`evaluate.py release-check`、`improve.py set RELEASED --decision` | 兩條路：評估器判定 Accepted；或 Conditional 的提案由 HUMAN_OWNER 依真實開發的實測證據核准發布（FD-0001）。兩條路都需要一列明確寫出提案編號的 HUMAN_OWNER 決定紀錄。 |
| 合併即發布、CI | `gate.json` `release_mode`、`improve.py verify`、`evaluate.py guard --approved auto`、`.github/workflows/collab-checks.yml` | FD-0006：決定紀錄、證據與 `RELEASED` 放在同一次變更，從 `HEAD` 讀取；HUMAN_OWNER 合併即為發布；`verify` 在受信任的 ref 上重新檢查每一個已發布的提案，並拒絕被改動的決定紀錄；CI 在 pull request 與推送到 `main` 時執行測試、guard（受保護檔案的變更需要同一次變更新增、且寫出該檔案的 HUMAN_OWNER 紀錄）與 `verify`。`two_step` 保留舊的順序。 |

## 多目標驗收

護欄指標（必須守住，任何退步即拒絕）：失敗訊號召回率、測試通過率、驗收條件、安全規則違反次數，以及規格自訂的項目。目標指標（必須達到凍結時訂下的最小變化）。判定規則在 `evaluate.py judge()`。沒有加權總分：不同單位的指標絕不相加。規格無法表達的取捨（例如多花一些 token 換取更少的人工提問）寫在提案的候選方案表中，於發布時由人決定。

成本效益：提案記錄實作、評估與維護成本，以及預期的長期效益；以節省 token 為主的提案報告改動前後的參考成本（輸入側），不耗模型成本的腳本則立即回本。以品質或自主性為主的提案用各自的指標判斷，不要求 token 回本。

## 閉環本身的自我改善

偵測器、門檻、基準腳本、事件詞彙與提案範本，都能像其他框架檔案一樣透過提案修改（本輪的新 session 測試就是用這種方式找出並修正了知識分發的缺陷：框架教訓移到 `LESSONS.md`）。閘門、預算、安全檔、評估器與角色硬性規則屬於受保護路徑，只能經 HUMAN_OWNER 決定才能改。不會無限遞迴：有嘗試次數上限、提案數量上限、冷卻期，以及每輪的 token 預算。

## 隔離與發布

| 環境 | 位置 |
| --- | --- |
| 產品開發 | 專案的主 checkout 與其任務 worktree（不變） |
| 框架開發 | 同層 worktree 中的 template 分支（`../MultiAgentSystemTemplate.<name>`） |
| 改善實驗 | 各自 worktree 中的 `improve/IP-####` 分支；基準以唯讀方式讀取 log |
| 在真實專案上試行 | `../<project>.fw-pilot` worktree，分支 `trial/fw-<version>`；絕不使用專案的主 checkout |

發布：Accepted 的提案 + guard 通過 + HUMAN_OWNER 決定 -> 合併到 template 的 `main`，把 `FRAMEWORK.json` 的 channel 設為 `stable`，打上 `fw-v<version>` tag，更新 CHANGELOG。各專案在 job 之間用 `fwversion.py upgrade` 升級（一個 commit；`git revert` 就是回滾）。進行中的 job 維持原版本。專案在地的改良（`fwversion.py status` 回報為 `local`／`project-only` 的檔案）以提案形式回饋到 `framework/improvements/`。

## 實作計畫與狀態

| # | 階段 | 交付物 | 驗收 | 狀態 |
| --- | --- | --- | --- | --- |
| 1 | 分析 | ANALYSIS.md | 每個問題都有標示性質的證據 | 完成 |
| 2 | 可觀測性 + baseline | metrics.py、baseline snapshot | 可在試行專案上重跑 | 完成 |
| 3 | 事件衛生 | event.py、詞彙 | 重播異常 −70%，無遺失 | 完成（Conditional：pilot 的 commit 指標） |
| 4 | 偵測 + 提案 | detect.py、偵測器、範本 | 在 baseline 上觸發，上限與去重有測試 | 完成 |
| 5 | 評估 + 閘門 | evaluate.py、gate.json、guard | 能拒絕不合格的 candidate 與事後改標準 | 完成（有測試，也拒絕過一次真實嘗試） |
| 6 | 循環狀態 | improve.py、loop-state.json | 可用 `next` 接手；循環具冪等性 | 完成 |
| 7 | Token 改善 | summarize.py、context_guard.py | IP-0004 與 IP-0001 已 Released（FD-0003，trial 1 證據） | 完成 |
| 8 | 知識 | memory.py、LESSONS.md、MEMORY 欄位 | 新 session 能找到已驗證的教訓 | 完成（已用新 session 驗證） |
| 9 | 版本管理 | FRAMEWORK.json、manifest、fwversion.py | 在試行專案上完成差異檢查與升級 | 完成 |
| 10 | 自適應工作流程、委派 | WORKFLOW_ROUTING.md、ASSIGNMENT | Lane 指標；問題記錄 | 完成（效果需 pilot 資料） |
| 11 | 試行專案 | `<project>.fw-pilot`、`trial/fw-1.1.0-rc.1` | 測試、lint、循環都通過 | 完成 |
| 12 | 長期監測 | 結案時執行循環 | 下一個 pilot job 量測 IP-0001／0003／0005 | 待辦（需要擁有者的下一個 job） |

風險：agent 必須能執行 Python（備案：手寫的事件仍會通過 lint）；context 提醒 hook 只在 Claude Code 有效；委派變更需要擁有者決定；估算（IP-0001）在實務上未必成立。
