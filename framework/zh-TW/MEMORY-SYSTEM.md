# 跨 agent 的共用記憶（框架 1.3.0）

> 本文是 [../MEMORY-SYSTEM.md](../MEMORY-SYSTEM.md) 的繁體中文翻譯（2026-12-15）。兩者內容不一致時，以英文原文為準。

說明共用記憶為什麼存在、為什麼做成這樣。agent 要遵守的規則在 `.ai-collab/memory/README.md`；改了哪些東西寫在 `framework/CHANGELOG.md`。HUMAN_OWNER 在 2026-12-15 要求把這項功能做進框架（不是偵測器起草的；沒有提案、規格或裁決）。

## 為什麼要做

用某一個 agent 開發時累積的知識（這個人的偏好、專案事實、犯過的錯與修法、環境上的陷阱），原本只存在那個 agent 自己的記憶裡，而且是依工具、帳號、資料夾分開存的。換一個 agent 工具、換一個帳號，就看不到這些知識，只好再問一次或再摸索一次；有的工具會讓同一個 repository 的各個 worktree 共用它自己的記憶，但別的工具還是看不到。

## 原本有什麼、缺什麼

| 知識的種類 | 原本已有的單一來源 | 缺口 |
| --- | --- | --- |
| 決策 | `DECISIONS.md`、`UI-DECISIONS.md` | 檔案太大無法整份打開；沒有搜尋 |
| 工作狀態、交接 | `STATE.md`、`CONTEXT.md`、任務檔 | 無 |
| 工具對應 | `RUNBOOK.md` | 無 |
| 教訓 | `MEMORY.md`（M-###）、`improve/LESSONS.md`（F-###） | 全部寫在一個檔案、共用一個流水號，不同 worktree 會撞號；偏好、專案事實、環境注意事項沒有地方放 |
| 這個人的偏好 | 單一工具自己的記憶與全域設定 | 沒有共用的存放處 |
| 入口指示 | `AGENTS.md`、`CLAUDE.md`、`GEMINI.md`，內容已經不一致 | 沒有任何檢查確保三份相同 |

## 設計與每個選擇的理由

| 選擇 | 理由 |
| --- | --- |
| 決策與工作狀態不複製進記憶；用 `memory.py decisions` 搜尋決策紀錄 | 每一種知識只有一個來源 |
| 一筆條目一個 Markdown 檔，id 用字詞組成，沒有流水號，repository 裡不存索引 | 兩個 worktree 或兩個 agent 可以同時新增條目而不會撞在一起 |
| 這個人跨專案的那一層放在 `~/.ai-collab/memory/`，在所有 repository 之外 | 它適用於每個專案，不屬於任何一個 repository |
| 專案的條目預設放在 repository 之外（`~/.ai-collab/projects/<project id>/memory/`）；`memory.py location repo` 可以改放在 `.ai-collab/memory/` | 範本開放給其他人使用：公開 repository 裡的條目資料夾，會把 agent 記下的東西公開出去，包括這個人說的話與路徑 |
| project id 是主 checkout 的資料夾名稱，加上 repository 第一個 commit 的前 8 碼，例如 `my-app-1a2b3c4d` | 那個 commit 是每個 worktree 與 clone 都共有的，不需要任何設定，而從範本複製出來的專案會不一樣（如果把 id 提交進去，則會繼承同一個 id）；只用名稱的話，兩個資料夾同名的專案會混在一起，資料夾改名也會找不到條目，所以名稱只是給看資料夾的人辨認用的 |
| 使用者層的條目不可以提到專案名稱，也不可以引用任務、決策、問題編號 | 每個專案都會讀到那一層 |
| `AGENTS.md`、`CLAUDE.md`、`GEMINI.md` 各自寫著完整的規則，由 `scripts/collab-lint.sh` 檢查三份相同 | 每個工具只載入自己的那一份；一份指向另一份的入口檔，等於只照顧一種工具而犧牲其他工具 |
| 不使用資料庫、embedding、服務或 hook | 這些會把機制綁在單一工具或單一機器上 |
| `recall` 先列摘要，仍有明確缺口時補查一次。代理只讀派工合約指定的全文 | 避免重複載入不相關的內容 |
| `recall` 自己讀到的詞（來自任務、錯誤訊息、路徑），在專案的 `N` 份合約中有 `n` 份帶著它時，權重是 `log(N / n) / log(N)`；合約少於 8 份時不打折；呼叫者自己指定的全額計分 | 每份合約都有的標籤或路徑樣式會命中每一個任務，結果每份合約都拿到同一份塞滿的清單 |
| 為合約查詢時，只標給「不讀合約的角色」的條目不列入，另用一行列出名稱 | 那份清單是給被指派的 agent 讀的 |
| 使用者在每次對話都要的事（`user` 類型）於啟動、恢復和上下文壓縮後列出，不靠關鍵字，由和使用者對話的那個 agent 執行 | `recall` 是用工作的字詞去查，而任務的字詞裡沒有任何東西會指向「該怎麼提問、怎麼回報」這種條目 |
| 啟動被指派 agent 的那句話，要寫明去讀任務檔列出的 skill 與記憶條目 | 條目只會透過合約到達被指派的 agent；只被告知去讀角色提示檔的 agent，往往不會打開那份清單 |
| `unverified` 的條目只是提示；使用者偏好必須以這個人自己說的話為來源，才能是 `validated` | agent 的推測不可以變成規則 |
| 標了 `promote: framework` 的記憶條目只是候選 | 框架只能透過已發布的提案來修改 |

## 分類與選讀

新增經驗時，先判斷誰會用到。例如只在本專案出現的 SQLite 測試問題，選專案層、類型 `experience` 和標籤 `test,sqlite`。若所有角色都適用，角色留空即可。優先沿用[共用記憶指南](../../.ai-collab/memory/README.md)裡的常用標籤。`memory.py add` 遇到缺少標籤、未知角色或拼法相近的標籤會提醒，仍保留你輸入的值。

用 `python scripts/collab/memory.py sources` 確認來源是否可用，再用 `python scripts/collab/memory.py index --layer project --role VERIFIER --tags test sqlite` 查詢同時有兩個標籤的驗證者與不限角色條目。沒有指定角色不代表分類錯誤。舊格式經驗可能沒有標籤，可用關鍵字補查。

例如，驗證者可用 `python scripts/collab/memory.py index --layer framework --role VERIFIER --tags ui desktop` 找到 F-007，檢查介面測試是否涵蓋實際使用的輸入方式。

任務範本的 `Memory Tags` 每行列一個任務類型或主題，供 `recall --task` 排序。只有確定要做的動作才寫入 `Memory Triggers`。例如標記 `sqlite` 並不等於要重開資料庫。若驗收要求確認重開後仍保留資料，才列出 `- persist-reopen: AC2`。
