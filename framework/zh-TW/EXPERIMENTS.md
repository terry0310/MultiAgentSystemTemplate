# 改善循環第 1 輪：實驗報告

> 本文是 [../EXPERIMENTS.md](../EXPERIMENTS.md) 的繁體中文翻譯（2026-12-10）。兩者內容不一致時，以英文原文為準。

本輪於 2026-12-10 以試行專案的紀錄執行。所有結果檔都在 `framework/improvements/experiments/`；可用下方的指令重跑任一實驗（需設定 `COLLAB_IMPROVE_DIR=framework/improvements`）。

## 發現問題（自動）

`detect.py` 在 baseline snapshot 上觸發了 10 個偵測器中的 9 個，並依嚴重度起草了 3 份提案（每輪上限）；另外 2 份用手動觸發（`improve.py propose`）起草，之後開放提案上限（5 份）擋下了第 6 份（DET-FAIL-01），這是設計上的行為。

| IP | 偵測器 | 結果 |
| --- | --- | --- |
| IP-0001 | DET-CTX-01 orchestrator context | Conditional（估算） |
| IP-0002 | DET-REWORK-01 多輪任務 | Deferred（原因由 IP-0003 與派工前檢查處理）；2026-12-14 重開，Proposed；第 1 階段（依種類量測 Executor 執行，框架 1.2.6）已完成；第 2 階段（合約範圍預先檢查，在試點的 79 份合約上重播）：第 1 次嘗試 Accepted（38 個合約外檔案列到 27 個、16 份合約命中 11 份、每份清單最多 15 個檔案），工具在框架 1.2.7；連同合約規則在框架 1.2.8 發布（FD-0009） |
| IP-0003 | DET-Q-01 提問未附建議 | Proposed；政策部分需要 HUMAN_OWNER 決定 |
| IP-0004 | DET-OUT-01 命令輸出量 | 第 2 次嘗試 Accepted（第 1 次 Rejected）；評估器強化後因來源問題改為 **Conditional**；依 framework trial 1 的證據 **Released**（FD-0003） |
| IP-0005 | DET-BOOK-01 帳務 | Conditional（重播通過；缺 pilot 指標） |
| IP-0006 | 手動（使用者回饋）歸屬 | Conditional（4 個目標達成 2 個，護欄全過；第 1 次 Rejected）；依試行後兩個 job 的實測證據 **Released**（FD-0008，2026-12-14） |
| IP-0008 | 手動：合約偵察（IP-0002 的選項 F） | 延後（HUMAN_OWNER，2026-12-14），等 IP-0002 的範圍預先檢查在試點的兩個 job 上量測完；已合併的規格已撤回，做任何 candidate 之前必須換掉 |

## IP-0004 工具輸出摘要化（重播實測）

評估前已凍結規格（`b21721ed…`）：開發集與 holdout 的位元組都要減少 50%；護欄指標：兩組資料的失敗行召回率都要 100%，且失敗樣本 100% 完整保留；最少 100 個樣本；最多 2 次嘗試。「失敗行」的標準答案在基準腳本中以各工具專屬的規則定義，與摘要器本身的比對規則分開。

| 版本 | 開發集樣本 | 開發集位元組 | 開發集召回率 | Holdout（345 份未見過的 verifier log）位元組 | Holdout 召回率 | 判定 |
| --- | --- | --- | --- | --- | --- | --- |
| 原始輸出（baseline） | 835 | 4,517,699 | 1.000 | 18,904,050 | 1.000 | — |
| 通用的頭尾截斷 40 KB（參考） | 835 | — | 0.994 | — | — | — |
| 第 1 次：摘要器 v1（上限 120 行） | 835 | 1,508,479（−66.6%） | 0.976 | 1,475,549（−92.2%） | **0.706** | **Rejected** |
| 負對照：只留最後 20 行 | 835 | 838,328（−81.4%） | 0.489 | — | 0.226 | Rejected |
| 第 2 次：v2（失敗標頭不設上限；短輸出原樣保留） | 835 | 1,532,384（−66.1%） | **1.000** | 1,430,069（−92.4%） | **1.000** | Accepted，之後在強化的評估器下改為 **Conditional**（規格不在受信任的 ref 上） |

學到的事：holdout 抓到了開發集沒顯現的泛化失敗；對失敗輸出用行數設上限並不安全。注意事項：位元組是命令送出的量；agent 工具本身也會截斷長輸出，所以模型 token 的實際節省比位元組節省少，而且沒有量測。小型的 analyzer 輸出因為加了摘要標頭而略為變大（合計 65 KB -> 72 KB）。

重跑：`python scripts/collab/bench/tool_output.py --logs <project>/.ai-collab/logs --holdout <project>/.ai-collab/logs --out framework/improvements/experiments/IP-0004/attempt-2 && python scripts/collab/evaluate.py run IP-0004 --attempt 2`

## IP-0005 事件寫入工具（重播實測 + 待 pilot 指標）

| 指標 | Baseline | Candidate | 目標 | 達成 |
| --- | --- | --- | --- | --- |
| 每 100 筆事件的異常數（2,200 筆事件） | 3.32 | 0.59 | −70% | 是（−82%） |
| 遺失的事件 | 0 | 0 | 護欄 = 0 | 是 |
| 只用來修正帳務的 collab commit 比例 | 1.16% | 無資料 | −50% | 需要一次 pilot job |

判定 **Conditional**。剩下的 0.59 是 13 種只出現一次、以 `--allow-new` 寫入的型別；若不加這個參數就會被拒絕。

## IP-0001 Orchestrator session 提醒（估算）

在 24 個真實 session 上做反事實模擬（7,225 次呼叫、934 個 collab commit 邊界）：context 超過門檻後，在第一個邊界結束 session；新 session 從實測的恢復 context R = 71,974 tokens 開始，每次重啟另付 6 次恢復呼叫，加上 R tokens 的 cache write。

| 軟門檻 | 重啟次數 | Context tokens | 變化 |
| --- | --- | --- | --- |
| 無（實際） | 0 | 2,336,528,254 | — |
| 250 K | 47 | 1,252,513,958 | −46.4% |
| 150 K（採用） | 120 | 999,025,483 | −57.2% |
| 100 K | 283 | 947,407,170 | −59.5% |

門檻 150 K 時 orchestrator context 的參考成本：$467 -> $267（輸入側，Opus 5.5 價格；重啟的 cache write 以 1 小時快取費率計）。判定 **Conditional**：估算資料不能被接受。沒有建模的部分：重啟後重新理解狀況時犯的錯、使用者額外輸入「繼續」的次數。Pilot job 必須量測每次呼叫的 context、`state.reconciled` 事件與使用者的修正次數。Hook 本身已用一份真實的 39.8 萬 tokens transcript 測試（成功注入提醒；輸入錯誤或找不到 transcript 時都以 exit 0 結束）。

## IP-0006 Token 與時間的歸屬（實測，2026-12-10 新增）

使用者詢問「每個任務的 token 與耗時是否需要 ccusage 這類外部工具」後提出的手動提案。結論是不需要：資料都在本機，只是 `metrics.py` 缺少對應。規格在寫任何程式之前就已凍結並提交（`559d0bc`）。

| 指標 | 第 1 次 | 第 2 次 | 目標／護欄 |
| --- | --- | --- | --- |
| 子代理 token 歸屬到任務 | 0.896 | 0.896 | ≥ 0.9（未達成） |
| 主 session token 歸屬到 job | 0.980 | 0.980 | ≥ 0.7 |
| 任務有實測執行耗時 | 0.966 | 0.966 | ≥ 0.8 |
| Codex 執行辨識出模型 | 0.634 | 0.888 | ≥ 0.9（未達成） |
| 子代理歸屬與 meta.json 一致（194 組） | 1.000 | 1.000 | ≥ 0.95 |
| 主 session 呼叫與工具輸入中的任務編號一致（1,685 次） | 0.887 | 0.887 | ≥ 0.8 |
| Token 守恆誤差 | 0 | 0 | = 0 |
| 單元測試通過率 | 0.909 | 1.000 | = 1.0 |

第 1 次 Rejected（測試隔離缺陷：呼叫端的 `COLLAB_IMPROVE_DIR` 洩漏進測試）。第 2 次 Conditional。未歸屬的子代理是 job 層級的驗證與無關的雜事，刻意不硬塞到某個任務；這個目標記錄為定義不當。使用者核准修訂後的指標（任務或 job），且不再開新一輪實驗，改由正式功能量測（第一次量測值 0.9999），並由 DET-ATTR-01／02 持續監測。之後依 OpenAI 官方頁面查得 Codex 價格並寫入 `pricing.json`：gpt-6.1-sol 參考成本精確計價 $64.56（68 次）+ 下限 $34.92（50 次），16 次無法計價。在兩個來源都有資料的 68 次 Codex 執行中，任務合約宣告的模型與實際模型 68 次全部一致。

## 新 session 重用知識（實測，在 pilot worktree 中執行 3 個無介面的 Haiku session）

1. Executor 角色，修正前：依角色合約正確使用 `summarize.py` 與 `event.py`，但看不到新的框架教訓：`MEMORY.md` 屬於專案所有，升級永遠不會帶入框架教訓。**這個缺陷是閉環自己的驗證找到的。**
2. 修正：框架教訓移到 `improve/LESSONS.md`（`F-###`，框架所有），`memory.py` 同時搜尋兩個檔案。
3. Orchestrator 角色，修正後：透過 `memory.py` 從 `LESSONS.md` 引用 F-001、引用相關的專案教訓，並依 `WORKFLOW_ROUTING.md` 選擇 lane。

## 試行相容性（worktree `<project>.fw-pilot`，分支 `trial/fw-1.1.0-rc.1`）

- `fwversion.py status`：53 個相同、5 個過時、25 個缺少、4 個由專案自行修改（保持不動）、2 個專案獨有腳本（可回饋上游的候選）。
- 執行 `upgrade --apply` 後：24／24 個單元測試通過，`collab-lint.sh` 乾淨，`memory.py lint` 對專案 12 條教訓回報 0 個問題，`improve.py cycle` 跑了兩次（具冪等性：第二次只記錄重複發生，沒有產生重複提案）。試行專案的 `main` 未被動到。
- 試行期間找到並修正的錯誤：同一分鐘內產生的 snapshot 檔名會互相覆蓋。

## 獨立審查與評估器強化

Codex CLI（不同的模型家族，唯讀沙箱）審查了 commit `839d0b2`，回報 8 項發現，其中 7 項是改善者能在未核准的情況下取得 Accepted 或修改受保護檔案的途徑（`framework/improvements/REVIEW-839d0b2-codex.md`）。全部接受並已修正：受保護路徑改從 base ref 加上內建清單讀取；git 錯誤時 fail closed；核准需要一列精確的 HUMAN_OWNER／accepted 紀錄並列出路徑；即使規格漏列，gate 的護欄指標仍會套用；未知的資料類型直接拒絕；沒有護欄指標的規格不能被接受；凍結的規格必須在 candidate 之前提交到受信任的 ref（`gate.json` `trusted_ref`），否則最多 Conditional；`improve.py set ACCEPTED` 改為重新計算判定，不再信任 `result.json`；問題去重會考慮各 session 自己的編號。新增 7 個回歸測試（共 31 個，全部通過）。

以強化後的評估器重新評估：IP-0004 Conditional（來源問題）、IP-0005 Conditional、IP-0001 Conditional。結果資料都沒有變動。仍存在的已知缺口：baseline／candidate 檔案由改善者可執行的基準腳本產生，有心的改善者仍可能偽造。SAFETY.md 禁止這麼做；補上這個缺口的是發布步驟，由人（或第二個評估者從乾淨的 checkout 重跑基準）把關。

來源先後順序（framework 1.1.2，HUMAN_OWNER 決策 FD-0005）：上述檢查只問凍結的規格「現在」是否在受信任的 ref 上。1.1.0 發布時把開發歷史 squash 成一個 commit，使 IP-0004 的規格和它的結果在同一個 commit 進入 `main`（`d870328`，由 `09239ed` 合併），評估器因此重算出 Accepted，但規格其實從未在 candidate 建立之前被核准。評估器現在另外要求：每一個加入 candidate 檔案的 commit，都必須是受信任 ref 的 first-parent 歷史中第一個含有凍結規格的 commit 的嚴格後代（從分支合併進來的規格，以合併 commit 為準）。尚未提交的 candidate 視為在核准之後才建立，可以通過；git 錯誤時 fail closed。重新評估：IP-0004 Conditional（candidate `d870328` 不在 `09239ed` 之後）；IP-0001、IP-0005、IP-0006 不變（Conditional）。新增 4 個回歸測試（共 47 個，全部通過），其中 2 個在 1.1.1 的評估器上會失敗。

## 本輪改善的成本（實測）

本 session（Opus 5.5）：117 次 API 呼叫、3,080 萬 cache read、39 萬 cache write、19 萬 output tokens；量測當下的參考成本 $12.96（訂閱方案：不是實際支出）。探測 session：13 次 Haiku 呼叫。所有基準與評估：0 個模型 token。分析用的 session 本身平均 context 為 26.7 萬，也就是說它本身就呈現了 IP-0001 要處理的問題。
