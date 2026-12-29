# 多代理人協作協定（Multi-Agent Collaboration Protocol）

[English](README.md) | **繁體中文**

![framework](https://img.shields.io/badge/framework-1.5.1-blue)
![python](https://img.shields.io/badge/python-3.8%2B%20stdlib-informational)
![agents](https://img.shields.io/badge/agents-Claude%20Code%20%7C%20Codex%20%7C%20Gemini%20CLI%20%7C%20Ollama-lightgrey)

> 本文是 [README.md](README.md) 的繁體中文版。兩者內容不一致時，以英文版為準。

一套以檔案為基礎的協定，讓多個 AI agent（Claude Code、Codex CLI、Gemini CLI、Cursor、透過 Ollama 執行的本機模型，或任意組合）在同一個程式碼庫上協作，並且有清楚的權限邊界、能長久保存的記憶，以及可驗證的結果。這套協定也會量測自己的開發過程，依據這些證據改善自己，而且要通過一道它自己改不了的驗收關卡。

不需要伺服器、SDK、資料庫或模型 API。整套協定就是 Markdown 合約、git worktree、只能追加的事件紀錄，再加上一組只用 Python 標準函式庫的腳本。只要 agent 能在資料夾裡讀檔、寫檔、執行指令，就能參與。

## 內容一覽

| 面向 | 提供什麼 |
| --- | --- |
| **角色協定** | Orchestrator、Executor、Reviewer、Verifier、Scribe 各有分立的權限；每個任務都是一份書面合約，在自己的 git worktree 裡執行。 |
| **不怕中斷的狀態** | `STATE.md`、`CONTEXT.md` 與 `events.ndjson` 在每次階段轉換時 commit；任何 session 都能接手，最多只損失一個步驟。 |
| **任務分流** | QUICK、Standard、UI、HIGH_RISK 四種分流與派工前檢查（[`WORKFLOW_ROUTING.md`](.ai-collab/WORKFLOW_ROUTING.md)），每份合約確認前還有範圍預檢（`contract_check.py`）。 |
| **Context guard** | 給 Claude Code、Codex 與 Gemini CLI 用的 hook，在 orchestrator 的 session 太長時，提醒它存好進度並告訴你可以換新 session；門檻可由各專案自訂（[`context-limits.json`](.ai-collab/context-limits.json)）。 |
| **自我改善閉環** | 指標、偵測器、改善提案、凍結規格的實驗、驗收關卡，以及由人核准的發布（[`improve/`](.ai-collab/improve/README.md)）。 |
| **UI 工作流程** | 設計與互動工作的選用授權：`UD-####` 決策帳本、逐一缺陷計算修復次數、定期檢查點，以及選用的 VMware 虛擬機執行器。 |
| **共用技能與記憶** | 與工具無關的技能放在 [`.ai-collab/skills/`](.ai-collab/skills/README.md)；所有 agent 工具共用同一份記憶：使用者的偏好、專案事實與經驗，一筆一個 Markdown 檔，用 `memory.py recall` 查詢（[`memory/`](.ai-collab/memory/README.md)）。 |
| **版本化的框架** | `FRAMEWORK.json` 加上每個檔案的雜湊、一行指令完成安裝與升級，以及守護受保護檔案並重新驗證每次發布的 CI。 |

## 為什麼需要它

只叫一個 AI agent 在大型任務上「繼續做」，它會逐漸偏離：自己定義什麼叫「完成」、自己審查自己的成果、context 重置後忘記之前的決定，還會擴大範圍。這套協定把工作拆成權限分立的角色：

| 角色 | 負責 | 不可以 |
| --- | --- | --- |
| **Human Owner（人類擁有者）** | 設定方向，接受最終行為與風險，核准框架發布 | — |
| **Orchestrator（協調者）** | 釐清需求、切出範圍窄的任務、裁決審查意見、控制範圍 | 跳過驗證、沒有證據就結案 |
| **Executor（執行者）** | 在隔離的 git worktree 裡實作一個任務 | 定義「完成」、合併、擴大範圍 |
| **Reviewer（審查者）** | 用證據與嚴重程度找出真正的 bug | 決定要修什麼、指揮 executor |
| **Verifier（驗證者）** | 執行測試、建置、smoke test；只有實際觀察到的結果才算數 | 把沒執行的檢查標成 PASS |
| **Scribe（記錄者）** | 讓狀態、決定與交接紀錄能長久保存 | 更改決定 |
| **Improver（改善者）** | 分析已起草的改善提案並建置候選方案 | 修改驗收關卡、預算或安全規則，發布自己的成果 |

審查者可以質疑但不能裁決；執行者可以修正但不能結案；協調者可以決定但必須驗證；最後由人類擁有者接受結果。

每一輪都是同樣的形狀：
**目標 → 限制 → diff → 測試 → 審查 → 裁決 → 結案。**

## 如何撐過中斷

所有協調都存在 [`.ai-collab/`](.ai-collab/) 底下的檔案裡，並在每次階段轉換時 commit 進 git。對話 context 被視為可以拋棄的東西：

- `STATE.md` 記錄目前階段與下一個預期動作；`CONTEXT.md` 是工作的壓縮摘要，接手時讀它而不是整個封存。
- `events.ndjson` 是只能追加、機器可讀的事件流，用 `scripts/collab/event.py` 寫入（會檢查事件類型並標記由工具寫入的行）。
- 每個新 session 都從復原程序開始：讀狀態、重播最近的事件、和 `git status` / `git worktree list` 對照——檔案和儲存庫不一致時，以儲存庫為準。
- Agent 遵守分層閱讀規則，接手的 session 只載入目前步驟需要的檔案。

Session 隨時可能中斷，下一個 session 接手時最多只損失一個步驟。Context guard（`scripts/collab/context_guard.py`）會讀取 session 自己的對話紀錄，在快要用滿模型的 context window 之前，隨著 session 變大持續提醒 orchestrator 存好進度。要不要換新 session 由你決定。

## 快速開始

需求：git、Python 3.8 以上（只用標準函式庫）、bash（Windows 可用 Git for Windows），以及至少一個 agentic CLI。

1. **從這個範本的 checkout 設定你的儲存庫：**

   ```bash
   cd your-project
   python <template>/scripts/collab/init.py
   ```

   它會先檢查環境（git、Python、bash，以及 PATH 上有哪些 agent CLI），每個步驟列一行，只問一次，然後做出變更；完成後把結果 commit。你原本就有的內容會保留：你的入口檔（`CLAUDE.md`、`AGENTS.md`、`GEMINI.md`）會在原文之後加上協定，agent 工具的設定檔會加上框架的 hook。儲存庫以外的檔案，只有在你回答「是」它自己的問題後才會更動。再次執行只會補上還缺的部分；`--yes` 會跳過詢問，方便腳本使用。同一個指令也用來把專案升級到新版框架。

   如果你是用 GitHub 的「Use this template」建立儲存庫，之後請刪除 `framework/`：那是這個範本自己的歷史，在它刪除之前（或設定 `COLLAB_IMPROVE_DIR` 之前）改善腳本會停止運作。
2. **在儲存庫根目錄開啟你偏好的 agentic CLI**，說出你的需求。入口檔會把 agent 帶進協定：需求受理 → 確認工作 → 切出窄任務 → 隔離的 worktree → 驗證 → 審查 → 裁決 → 結案。
3. **把 agent 指派到角色**：用一句話（「用 codex 當 executor，ollama 當 reviewer」）或預設組合名稱——`solo`、`standard` 或 `offline`。什麼都不說就是 `solo`。每個角色的模型與思考強度來自 [`MODELS.md`](.ai-collab/MODELS.md)。詳見 [`AGENT_REGISTRY.md`](.ai-collab/AGENT_REGISTRY.md)。

設計與互動相關的任務，請在需求受理時授權 [UI 工作流程](.ai-collab/UI-POLICY.md)。它沿用既有的角色與 worktree，使用共用的 [UI 決策帳本](.ai-collab/UI-DECISIONS.md)（`UD-####` 編號），逐一缺陷計算修復次數，並以每隔幾輪一次的檢查點取代輪數上限。UI 檢查可以在 VMware Workstation 的 Windows 虛擬機裡執行（`scripts/vm/vm-ui.ps1`），所以主機螢幕關閉時也能跑，而且不會移動操作者的滑鼠。

## 銜接不同的 Agent

| 層級 | 對象 | 如何加入 |
| --- | --- | --- |
| 1 | Agentic CLI（Claude Code、Codex、Gemini CLI、Cursor、aider/opencode/goose + Ollama） | 在正確的 worktree 裡用一行啟動提示開啟，其餘由入口檔處理。無介面派工：`claude -p` / `codex exec` / `gemini -p`，每個角色有自己的沙箱設定（[`RUNBOOK.md`](.ai-collab/RUNBOOK.md)）。 |
| 2 | 只能處理文字的模型（直接呼叫 Ollama、聊天介面） | 由轉接腳本收集輸入、呼叫模型一次、寫出合約檔。例如：`scripts/ollama-review.sh TASK-001 qwen2.5-coder`。適合 REVIEWER／SCRIBE。 |
| 3 | 確定性工具（終端機、CI、pytest） | 擔任 VERIFIER；指令輸出就是整份合約。 |

機器上有哪些 agent，是在需求受理時偵測的（`command -v claude codex gemini ollama`），從不寫死在儲存庫裡。

## 自我改善

協定會量測自己的開發過程，並依據這些證據改善自己：

1. **觀測**——`metrics.py collect` 對事件、git 歷史、executor 執行紀錄，以及分攤到工作、任務、階段與模型的 token 和時間做快照。
2. **偵測**——`detect.py` 把快照和門檻比較，起草改善提案（`IP-####`）。
3. **實驗**——改善者先凍結規格，在自己的分支建置候選方案，再由 bench 量測基準與候選。
4. **判定**——`evaluate.py` 套用 `gate.json` 的規則（改善者無法修改）：Accepted、Conditional、Rejected、Deferred 或 Inconclusive。
5. **發布**——只有人類擁有者的決定能發布提案；每次推送到 `main` 時，CI 都會重新驗證每一次發布。

目前的提案：IP-0001、IP-0002、IP-0004、IP-0006 已發布；IP-0005、IP-0007 為 Conditional（等待真實開發的證據）；IP-0003 已提出；IP-0008 延後。詳見 [自我改善閉環（中文）](framework/zh-TW/IMPROVE-README.md)、[`framework/CHANGELOG.md`](framework/CHANGELOG.md)，以及促成這個閉環的 [分析（中文）](framework/zh-TW/ANALYSIS.md)。

## 工具

所有腳本都在 `scripts/collab/`（Python 3.8 以上，只用標準函式庫）：

| 腳本 | 用途 |
| --- | --- |
| `init.py` | 從範本設定或升級專案。 |
| `fwversion.py` | 框架版本、manifest 雜湊、偏移檢查、升級計畫。 |
| `context_guard.py` | 給 Claude Code、Codex 與 Gemini CLI 的 context 大小 hook；`--check` 會顯示目前 session 的大小，以及 hook 是否在這個 session 運作。 |
| `event.py` | 在 `events.ndjson` 追加並檢查事件。 |
| `contract_check.py` | 範圍預檢：列出提到合約允許檔案、但本身不在允許範圍內的檔案。 |
| `merge_check.py` | 合併前：檢查任務分支有沒有帶入 Job 狀態檔、其他任務的檔案或其他 Job 的事件。合併後：確認受測的工作區包含每個任務。 |
| `memory.py` | 共用記憶：查詢、新增、更新、檢查使用者層與專案的條目；搜尋框架教訓（`LESSONS.md`）與決策帳本。 |
| `summarize.py` | 執行輸出很多的指令，完整紀錄存檔，只印出忠實的摘要。 |
| `metrics.py`、`attribution.py`、`detect.py` | 觀測過程並起草提案。 |
| `improve.py`、`evaluate.py`、`release_evidence.py` | 執行閉環、判定實驗、驗證發布。 |
| `ignored_diff.py` | 列出新 worktree 會缺少的、被 git 忽略的本機資料。 |

CI（[`.github/workflows/collab-checks.yml`](.github/workflows/collab-checks.yml)）在每個 pull request 與每次推送到 `main` 時，執行單元測試、受保護路徑檢查與發布驗證。

## 目錄結構

```
CLAUDE.md / AGENTS.md / GEMINI.md   入口檔（把任何 agent 帶進協定）
.claude/ .codex/ .gemini/            各 agent 工具的 hook 設定（context guard）
.ai-collab/
  README.md          完整工作流程參考
  ONBOARDING.md      第一次接觸時的簡介
  INTAKE.md          原始需求 -> 確認的工作
  ROLES.md           角色權限與限制
  *_PROMPT.md        可派工的角色合約
  AGENT_REGISTRY.md  agent 類型、層級、預設組合
  MODELS.md          每個角色的模型與思考強度
  ASSIGNMENT.md      每項工作的角色指派與可用性
  RUNBOOK.md         環境相關的工具對應（唯一知道具體工具的檔案）
  WORKTREES.md       worktree／分支政策與指令
  WORKFLOW_ROUTING.md 任務分流與派工前檢查
  UI-POLICY.md UI-DECISIONS.md   選用的 UI 工作流程與決策帳本
  STATE.md CONTEXT.md BOARD.md DECISIONS.md events.ndjson   即時狀態
  memory/            共用記憶的規則（專案條目預設放在 repo 外，除非專案選擇放在 repo 裡）
  context-limits.json  各 agent 工具的 context guard 門檻（歸專案所有）
  FRAMEWORK.json     框架版本（+ framework-manifest.json 雜湊）
  improve/           自我改善閉環：設定、關卡、預算、範本
  skills/            與工具無關的自訂技能
  templates/         工作／任務／報告／審查／驗證／交接範本
scripts/             第 2 層轉接腳本（如 ollama-review.sh）、preflight、lint
  collab/            確定性工具（見「工具」）、bench 與測試
  vm/                UI 檢查用的 VMware 虛擬機執行器（螢幕關閉、不動主機滑鼠）
framework/           範本自己的歷史（不會複製到專案）：
  CHANGELOG.md、ANALYSIS.md、DESIGN.md、EXPERIMENTS.md、
  improvements/（提案、實驗、證據）、zh-TW/（中文翻譯）
```

## 文件

- 完整工作流程：[`.ai-collab/README.md`](.ai-collab/README.md)
- 版本紀錄：[`framework/CHANGELOG.md`](framework/CHANGELOG.md)
- 中文翻譯（英文版為準）：[分析](framework/zh-TW/ANALYSIS.md)、[設計](framework/zh-TW/DESIGN.md)、[實驗報告](framework/zh-TW/EXPERIMENTS.md)、[自我改善閉環](framework/zh-TW/IMPROVE-README.md)、[改善提案](framework/zh-TW/proposals/)

## 授權

[MIT](LICENSE)。內附的 [`.ai-collab/skills/interaction-design/`](.ai-collab/skills/interaction-design/)
與 [`.ai-collab/skills/design-critique/`](.ai-collab/skills/design-critique/)
沿用其上游原本的 MIT 授權。
