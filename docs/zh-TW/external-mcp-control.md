# 外部 MCP 控制

[English](../en-US/external-mcp-control.md) | 繁體中文 | [日本語](../ja-JP/external-mcp-control.md) | [文件中心](README.md)

Navide 提供一個 MCP（Model Context Protocol）Endpoint `/plan-mcp`，在 Navide
分格中執行的 CLI Agent 會自動使用它。同一個 Endpoint 也可以開放給 Navide
自身 Process Tree 以外的 Client —— 一段 Script、在別處執行的 AI Agent，或任何
支援 MCP 的 Tool —— 讓它可以驅動執行中的 Navide 視窗：開啟分格、呼叫 UI
Action、讀取另一個 Agent 的對話記錄，以及管理 Plan 文件。

這項功能預設關閉。開啟它代表**你 Mac 上任何執行中的 Process 都能控制
Navide** —— 啟用前請先閱讀[安全模型](#安全模型)。

每個分格本來就自動具備的另外兩個方向（Navide 把 Tool 交給自己的 CLI
Agent，以及 Navide 在 Pipeline 執行期間使用外部文件 MCP Server），請見 App 中
Settings → MCP 底下的「說明」分頁
（[`McpHelp.vue`](../../src/renderer/src/components/McpHelp.vue)）。
本文件涵蓋的是第三個、需要主動啟用的方向：由外部 Client 控制 Navide。

## 連線方式

1. 開啟 **Settings → MCP → External access**，開啟 **Allow external
   MCP clients**。
2. 複製 **Connection URL**。格式如下：

   ```text
   http://127.0.0.1:<port>/plan-mcp?client=external&t=<token>
   ```

   `<port>` 是 Backend 目前的 Port（在啟動時動態選定，因此 URL 會隨重新啟動
   而改變 —— 重新啟動 Navide 後請重新複製），`<token>` 則是只限外部呼叫端使用
   的 Bearer Secret。
3. 將你的 MCP Client 以 **streamable HTTP** 指向該 URL。不需要額外的 Handshake
   或註冊 —— 每一次 Tool 呼叫都由 URL Query String 中的 Token 驗證。
4. 同一個面板中的 **Regenerate token** 會立即讓舊 Token 失效並產生新的；
   若 URL 可能外流就使用它。

這個 Endpoint 只接受三種呼叫端憑證：分格自己的憑證（Navide spawn claude/codex
分格時產生）、Backend 自身的內部「host」憑證（供其自有 CLI 接線使用），以及
上述的外部憑證 —— 由 Settings 的開關控管。外部呼叫端沒有分格身分，因此也
沒有自己的 Workspace：每個定址到分格的 Tool（`cli_send`、`cli_send_and_wait`、
`cli_read_log`、`cli_get_status`、`cli_wait_idle`）都必須使用完整的 `<folder>/<pane>` 形式，
而不是裸的分格名稱（或是給一個 `pane_id`：它指名唯一一個分格，本身就已經是完整
限定的，因此不受這條規則約束）；每個定址到 UI 狀態（`ui_invoke`、`ui_snapshot`、
`ui_list_actions`）或 Plan 文件（`plan_*`）的 Tool 都必須明確給定
`workspace_path` —— 以分格身分執行的呼叫端可以省略，並取得該分格自己的
Workspace。沒有分格也意味著沒有分頁群組：host 與外部呼叫端呼叫 `cli_send` 的
`to: "group"` 廣播會以 `no-group` 被拒絕 —— 它既沒有自己的群組可以扇出，也沒有視
窗可以問。請改成逐一定址，或用 `pane_id`。

實作：[`mcp_server/server.py`](../../backend/agent_team_backend/mcp_server/server.py)
（Tool）、[`mcp_server/auth.py`](../../backend/agent_team_backend/mcp_server/auth.py)
（憑證儲存，位於 App Data 目錄下的 `plan_mcp_auth.json`），以及
[`mcp_server/wiring.py`](../../backend/agent_team_backend/mcp_server/wiring.py)
（分格／host 接線 —— 外部 Client 不需要）。

## Tool 目錄

### Plan 文件

| Tool | 參數 | 功能 |
|---|---|---|
| `plan_list` | `workspace_path` | 列出 `.agent-team/plans/` 底下的 Plan 文件：`rel_path`、`name`、`stage`、`overview`、`todos` 摘要、`mtime` |
| `plan_read` | `workspace_path`、`rel_path` | 讀取單一 Plan 已解析的 meta 與原始 HTML |
| `plan_create` | `workspace_path`、`name`、`overview`、`todos` | 依 Template 建立 Plan，起始 stage 為 `draft` |
| `plan_update_stage` | `workspace_path`、`rel_path`、`stage` | 設定 stage：`draft`、`in-review`、`approved`、`in-progress`、`done`、`abandoned` |
| `plan_update_todo` | `workspace_path`、`rel_path`、`todo_id`、`status` | 設定單一 todo 的狀態：`pending`、`in-progress`、`done`、`skipped` |
| `plan_add_note` | `workspace_path`、`rel_path`、`text`、`author?`（`ai`\|`user`，預設 `ai`） | 附加一則 Review Note |
| `plan_add_todo` | `workspace_path`、`rel_path`、`content`、`id?`、`owner?`（`agent`\|`user`）、`status?`（預設 `pending`）、`after?` | 在既有 Plan 新增一個 todo（加在最後，或加在 `after` 指定的 todo 之後） |

這裡必須給 `workspace_path`，因為外部 Client 不是分格；分格呼叫端省略它時，
這些 Tool 會使用該分格自己的 Workspace，而那正是 Plan 視窗用來解析 Plan 的
依據。

當 `workspace_path` 不符合任何 Live 分格的 Workspace 時，`plan_create` 會回傳
`warning` 欄位 —— 檔案仍會寫入，但 Navide 的 Plan 視窗找不到它。

`plan_list` 回傳的是一個 List，而 MCP 傳遞 List 的方式是**每個項目一個 Content
Block**，不是單一 JSON 陣列。把這些 Block 串接起來一次解析會出現 `Extra data`
錯誤；請逐個 Block 各自解析，或改讀該次呼叫的 `structuredContent`。這裡其他每個
Tool 都回傳單一物件，因此這個問題只會在 `plan_list` 上出現。

### CLI 分格 —— 傳訊與 Spawn

這些 Tool 進入的是與 Agent 印出裸行 `---MSG-START---` 區塊相同的遞送佇列；
[CLI 之間的訊息傳遞](inter-cli-messaging.md)
文件說明了它們共用的位址、Idle 閘門與防護機制。

| Tool | 參數 | 功能 |
|---|---|---|
| `cli_list_targets` | — | 列出可定址的 CLI 分格：`name`、`address`、`pane_id`（每個 `ui.pane.*` action 都吃這個鍵，也可以在下面那幾個分格 Tool 上取代 `address`）、`workspace_path`、`same_workspace`、`busy`、`realized`（還原用 placeholder 為 false：背後沒有 CLI 在跑，所以永遠 busy，訊息會停到有人打開它——`ui.pane.open`，或 `cli_send(open_target=true)`）、`hold_reason?` |
| `cli_whoami` | — | **僅限 CLI 分格。** 自己的身分，形狀與名冊描述別人時完全相同：`{ok, caller, name, address, pane_id, workspace_path, agent_key, busy, offline, realized, delegation_hint, hold_reason?, surface?, window_kind?, spawned_by?, waiting_on_me?}`。`delegation_hint` 重述派工原則（見下方 `cli_open_agent`），給沒讀過 server instructions 的分格看。`pane_id` 是所有 `ui.pane.*` 動作唯一接受的鍵，所以這是分格能對自己動作的前提；`spawned_by` 是開出你的那個分格（它關掉後回 `{pane_id, gone: true}`）|
| `cli_send` | `to`（分格位址，或 `"group"` 表示廣播）、`text`、`wait_for_delivery_s=0`（上限 120）、`pane_id?`、`reply_to?` | 在另一個分格進入 Idle 後遞送一則指令（忙碌則排入佇列）；回傳 `msg_key`，若有等待則一併回傳它的結果。寄給一般 Terminal 分格（`agent_key: "terminal"`）時文字會裸打進去，**以使用者的權限當成 shell 指令執行**；`"group"` 會略過 Terminal，且 Terminal 會拒絕聊天管道來的內容 —— 見[一般 Terminal 分格](inter-cli-messaging.md#一般-terminal-分格) |
| `cli_check_message` | `msg_key` | 某次 `cli_send` 的結果：`{status, target, age_seconds, reason?, settled_after_s?, hold?, held_for_s?, stale?}` |
| `cli_cancel_message` | `msg_key` | 收回一則你送出、但還沒送進去的訊息。由擁有收件佇列的視窗裁決：還在排隊就丟棄、狀態轉為 `cancelled`；已經開始投遞則忽略撤回並回報它最終的狀態。撤回不是失敗，也不會寫任何通知回給你。回傳 `{ok, msg_key, status, reason?}` |
| `cli_inbox_summary` | — | 你自己送出、目前卡住或失敗的訊息：`{count, messages: [{msg_key, target, status, age_seconds, stale?, reason?, hold?, held_for_s?, excerpt}]}` |
| `cli_pending_incoming` | `limit=20`（上限 200） | **僅限 CLI 分格。** 目前排給*你*、還沒送進來的訊息：`{count, messages: [{uid, sender, status, age_seconds, kind?, excerpt, correlation_id?, in_reply_to?, hold?, held_for_s?, stale?}]}` |
| `cli_read_incoming` | `uid=""`、`limit=5`（上限 20）、`include_delivered=false`、`peek=false` | **僅限 CLI 分格。** 寄給你的訊息**全文**——`cli_pending_incoming` 只給 200 字元且壓平空白：`{count, messages: [{uid, sender, status, kind?, content, age_seconds, consumed, correlation_id?, in_reply_to?, hold?, held_for_s?, stale?}], note?}`。**預設讀取即消費**，讀過的訊息不會再注入你的輸入框；`peek: true` 只讀不消費。消費採「先保留、後釋放」，釋放若遺失，訊息會退回佇列並可能再送達一次；`consumed` 逐則回報，未消費的原因寫在 `note` |
| `cli_send_and_wait` | `to`、`text`、`timeout_s=60`（上限 120）、`pane_id?` | `cli_send` 再加上等待該回合結束；回傳 `cli_wait_idle` 的結果，外加 `{ok, target, msg_key}`  **遠端分格**：送出與送達閘門與本機相同（`rejected` 仍與 `failed` 分開）；等待那半用名冊狀態字，弱點與 `cli_wait_idle` 相同。 |
| `cli_open_agent` | `agent`、`name`、`task`、`workspace_path`（非分格呼叫端必填）、`model`、`effort`、`pane_id?`、`session_id?`、`run_group_id?`、`account?` | 帶著一項任務 Spawn 新的 CLI 分格；回傳 `{ok, name, address, pane_id}`，若該次 Spawn 跨過 Advisory 門檻則另附 `advisories`。**`account`** 指定分格用哪個帳號，預設沿用呼叫端自己的（`"inherit"`）：呼叫端若跑在某個 claude 帳號自己的資料夾（📌 固定的分格），子分格也開在同一個資料夾；其他情況一律和以前一樣跑在 live 登入。`"active"` 選回舊行為；給帳號 id 會把 claude 分格開在該帳號的資料夾，不合法時拒絕並回 `unknown-profile`、`vendor-mismatch`、`unsupported`（其他 CLI 或內建 Default）或 `needs-user`（尚未在資料夾內登入）。不會切換 live 登入，也不會動到其他分格；有指定或實際用到帳號時，回傳會加上 `account: {mode, profile_id, runs_on, fixed}`。**派工原則**（server instructions 也有同一句）：會改檔案、跑超過幾分鐘、或使用者可能想看、中斷或接手的工作，要派給這裡開出的分格 —— 不是 Agent 自己的 subagent 機制（Claude Code 的 `Agent`／`Task` 工具）。分格在 Navide 裡看得到、跑到一半可以打開、比呼叫端的 Session 活得久；subagent 是只交回一段摘要的黑盒。純唯讀、整個結果只有一段話的短查詢仍適合用 subagent。`model` 與 `effort` 為選填，該 CLI 不支援時會「拒絕」而非忽略，分格不會悄悄用別的模型啟動。多數 CLI 接受 model；接受獨立 effort 的較少，其餘把 effort 編在 model id 裡（`gpt-5.3-codex-high`）。model id 不做驗證（每次改版都會變），effort 則會對照該 CLI 的合法值檢查。**`agent: "terminal"`** 會開一個一般登入 shell 分格：`task` 可省略 —— 是提示字元出現後打進去一次的指令列，後面不附加任何東西（沒有回報說明；shell 無法回報）—— 而 `model`、`effort`、`session_id` 會被拒絕。指令絕不重打，所以無法確認的 kickoff 會回 `unverified`；重送前先讀 `cli_read_log`，因為重送會讓指令再跑一次 使用者打開「允許 Agent 用這把金鑰開分格」，而且該 CLI 能讓單一分格用金鑰時，`account` 才能指定 API key 帳號（`authKind: "api-key"`）；否則會回 `unsupported` 拒絕。沒指定 `account` 時，Claude 分格會跟隨使用者為新分格設定的 API key 預設，子分格也一樣；那把金鑰沒有開放給 Agent 時，不會開分格（`agents-not-allowed`）。 |
| `cli_close_agent` | `target`、`pane_id?` | 關掉一個分格 —— `cli_open_agent` 的另一半。**這會直接終結對方的工作**：分格與它的 PTY 一併消失，正在跑的回合跟著死掉，排給它的訊息永遠不會送達，而且無法復原 —— 關掉的分格是 Session 沒了，不是暫存起來。動手前先用 `cli_get_status` 看它是不是正在做事；`cli_interrupt` 是比較軟的一階，`cli_send` 更軟（它會等回合做完）。回傳 `{ok, target, name, closed, advisories?}`，`advisories` 說明這次關閉的代價，而且是別人不會回報的那些：分格正在回合中、有訊息排在它的佇列裡、它底下有子分格現在變成孤兒。這些都在 Kill 之前先蒐集，因為事後就再也問不到了。僅限本機分格：`<device>/<workspace>/<pane>` 這種位址會以 `close-local-only` 失敗，那是這個 Tool 的限制，不是位址寫錯 |
| `cli_reclaim_agent` | `target`、`pane_id?` | 回收一個做完的分格 —— `cli_close_agent` 可復原的那一版。CLI 行程結束，分格留成可點擊接續的卡片、對話完整保留；等同狀態列的「立即回收」（`ui.pane.reclaim`），但用 `cli_send` 的位址指定單一分格，送到持有它的那個視窗。狀態列的守衛照樣適用：忙碌、被聚焦、無法接續，或有未送出輸入、排隊訊息的分格會被拒絕。回傳 `{ok, target, name, reclaimed}`；被拒時是 `ok: false`、`reclaimed: false`、守衛的 `reason`，`error_code` 為 `reclaim-refused`。僅限本機分格（`reclaim-local-only`），不能回收自己（`self-reclaim`）；早於 v0.2.16 的視窗回 `reclaim-unsupported` —— 請更新 App，不要改用 `cli_close_agent` 代替 |
| `cli_rename_pane` | `target`、`new_name`、`pane_id?` | 幫 CLI 分格改名（0.2.40）：同時改標題與訊息位址，走與手動改標題相同的檢查與寫入路徑，`cli_list_targets`、`cli_send`、`cli_get_status` 與 `cli_list_sessions` 的 `pane_name` 立刻改用新名。名稱已被其他分格使用會被拒絕（`name-taken`），空白或多行也會被拒（`invalid-name`）。只有分格呼叫者能用，且只能改自己，以及同工作區裡由自己（直接或經自己開的分格）開出來的分格；判斷依據是開分格當下寫入、之後不變的 `opened_by`，用 `cli_place_pane` 把分格掛到自己底下不會取得改名權（`rename-not-permitted`）；限 CLI 分格與還原佔位（否則 `not-cli-pane`）；僅限本機分格（`rename-local-only`）。仍指向舊名的排程不會被改寫，而是列在 `warnings`。回傳 `{ok, old_name, new_name, pane_id, address, warnings?}`。`ui_invoke` 以 `ui_dedicated_tool` 拒絕 `ui.pane.rename` |
| `cli_set_model` | `target`、`model`、`effort?`、`pane_id?` | 切換執行中 CLI 分格的模型（0.2.40）。Claude 打開 `/model` 選單、移到該模型那一列後按 `s`，只切換這次 session（`method: "picker"`）；Codex 直接輸入 `/model <id>`，同樣只影響這次 session（`method: "slash"`）；其他接受 `--model` 的 CLI，以及有指定 `effort` 時，會帶新模型重開並接回原對話（`method: "restart"`，`pane_id` 會換新）；Claude 選單做不到的切換也改走重開，`fallback` 會寫明原因。只切換閒置的分格（否則回 `pane-busy` 並附 `hold`）；自己的分格（`self-set-model`）、terminal、ACP、登入分格會被拒絕，只能切換本機分格 |
| `cli_rebuild_pane` | `target` \| `pane_id` \| `pane_ids`、`filter?: {status, workspace_path?}`、`force?` | 對指定分格做和分格工具列「重建」相同的事（結束 CLI、在新的 CLI 接續對話），不搶焦點（0.2.55）。`filter.status` 為 `error`、`exited` 或 `account_mismatch`（也可給陣列），未給 `workspace_path` 時只看自己的工作區。正在執行、啟動中或等待回答的分格會被拒絕（`pane-busy`、`pane-awaiting`），帶 `force` 才強制，並記入 Guard 稽核紀錄。自己的分格（`self-rebuild`）、預留卡片與其他裝置的分格會被拒絕。單一分格回 `{ok, target, pane_id, rebuilt, new_pane_id, resumed_session_id, reason}`；批次回 `{ok, rebuilt, results: [...]}`，每格一列。帳號不符的分格不重建，改在 CLI 自己的帳號確認畫面處理，並回 `mode`（`copied`：同一分格、新 session；`original-account`：用原本的帳號重開）。自動切換帳號後約 45 秒，仍在上述狀態的分格會自動重建一次，結果記在該次切換的 incident（`readiness`） |
| `cli_rescue_scan` | `workspace_path?` | 健檢（0.2.55）：列出所有視窗、所有工作區裡停住的 CLI 分格，附 `problems`（CLI 已不在時即使分格顯示忙碌也是 `exited`，另有 `account-dialog`、`login-expired`、`update-prompt`、`trust-folder`、`limit-menu`、`quota`、`hung-busy`、`queue-stuck`、`still-starting`）、急救會做的事（`remedies`）、只有使用者能決定的事（`needs_user`）、回報完工作後 CLI 已結束的 `suggest_close`，以及 `missed_messages`。指揮與綁定聊天的分格排最前；`recent_rescues` 是最近的急救紀錄。預留卡片不會列出 |
| `cli_rescue_pane` | `target` \| `pane_id` | 接回一個停住的分格（0.2.55）：已退出或卡住的 CLI 在同一分格用原對話接續，帳號選單依語意作答，更新選單與本工作區的信任資料夾提示用 CLI 自己的按鍵處理。接回後會請它繼續，並把沒送到的訊息去重後整理成一則清單交給它（舊的標「可能已過期」）。只有使用者能決定的事與已完成的分格只回報、不動作。自己的分格（`self-rescue`）、預留卡片與其他裝置的分格會被拒絕。回 `{ok, target, pane_id, rescued, new_pane_id, done, problems, needs_user, suggest_close, missed_sent, reason}`。Navide 也每 30 秒自動做一次（設定鍵 `agentTeam.paneRescue.auto`，預設開），同一格 30 分鐘內 2 次仍停住就不再自動救，並通知該分格的指揮與綁定的聊天 |
| `cli_set_cli` | `target` \| `pane_id`、`agent_key`、`account?`、`handoff?`、`ask_old?` | 把執行中的分格原地換成另一種 CLI（例如 Claude Code 換成 Codex），位置、名稱、角色、聊天綁定、排程與排隊中的訊息都保留，舊的分格 id 仍能找到它（0.2.55）。新 CLI 用預設模型開新對話，第一則訊息是交接：最近幾輪、改過的檔案、還沒回的訊息，指揮另含身分、職責、記憶與未結派工，常見寫法的憑證會遮罩，但不是每一種都認得出來；完整版在 `handoff_path`（0600）。`ask_old`（預設開）會先請舊 CLI 自己寫交接，最多等 90 秒，還在答就再等最多 90 秒；額度用完、登入過期或忙碌時不問，`note` 說明結果（`written`、`quota`、`login`、`busy`、`timeout`、`no-text`、`unreachable`、`skipped`）。只能切換自己和自己開的分格（`set-cli-not-permitted`）；切換自己會排到這一輪結束後才做，回 `queued: true`。其他分格必須閒置（`pane-busy`）。新 CLI 起不來時，舊 CLI 會在同一分格接回原對話，回 `restored: true`。回 `{ok, target, pane_id, agent_key, handoff_path, note, commander?}` |

**Choosing a tab group when opening a 分格.** `cli_open_agent` accepts optional
`run_group_id` for a fresh 分格 or a new 分格 opened with `session_id`:

- Omit it or pass `null` to preserve existing group selection rules: fresh
  分格 opened by 分格 callers inherit the caller's group, resumed conversations
  use the existing saved-group and fallback rules, and standalone callers retain
  their existing defaults.
- Pass `""` to open in the manual, ungrouped tab.
- Pass an existing group ID in the target workspace to override the inherited
  or saved group. The 分格's parent lineage is unchanged by this parameter.
- Invalid IDs and groups from another workspace are refused before spawning.
- An explicit group cannot be combined with `pane_id`, which reopens an existing
  分格. Use `cli_place_pane` to move that 分格 instead.

A successful explicit selection returns `run_group_id`; when resuming,
`restored_lineage.run_group_id` also reflects the override.

Read the current MCP tool schema before calling. Obtain IDs from
`cli_list_sessions` (`run_group_id`) for the target workspace; use a group ID
that still exists, not its display name. For example, replace the path and
group ID below with values returned for the target workspace:

```json
{
  "agent": "codex",
  "name": "Review",
  "task": "Review the change and report findings.",
  "workspace_path": "/path/to/project",
  "run_group_id": "existing-group-id"
}
```

`cli_send` 在訊息*被接受*遞送時就回傳，不是在另一個 Agent 讀到時才回傳。
`cli_check_message` 補上這個閉環：`status` 可能是 `queued`（已廣播，尚無視窗
回報 —— 為忙碌分格保留的訊息會停在這個狀態，直到真正被注入為止）、
`delivered` 或 `failed`。在 `failed` 時，`reason` 是接收端視窗的判定：
`rate-limit`（同一組配對之間短時間內訊息過多）、`queue-full`（目標的待遞送訊息
佇列已滿）、`inject-failed`（輸入到該分格沒有生效）、`pane-closed`（目標在
遞送前就消失了）、`pane-exited`（目標分格的 CLI 已結束，而且沒有任何東西會再把它
帶起來 —— 重新開啟該分格後再重送；重新啟動或後端重啟還在重試的分格，訊息會繼續等），
或 `no-report`（該次嘗試從未回報結果）。

`unconfirmed`（reason 為 `delivery-unconfirmed`）兩者都不是：文字和 Enter 已送進
一個剛 resume 的 CLI，但該 CLI 還沒顯示收到。訊息已送出，可能正在執行，所以不要
只憑這個狀態就重送 —— 先用 `cli_get_status` 或 `cli_read_log` 看一下該分格。
若之後 CLI 的 transcript 出現這則訊息，狀態會改成 `delivered`。

失敗也會在未被主動查詢的情況下推送到寄件分格：Navide 會在該分格進入 Idle 後，
透過與一般訊息相同的佇列與注入路徑，寫入一則 `[Navide MSG] delivery failed`
通知，指出目標與原因。這是給從不輪詢的 Agent 的提醒 —— `cli_check_message`
仍是權威答案，而且該通知不可定址，因此不該有任何東西去回覆它。

**等訊息真的送進去。** 輪詢只對記得輪詢的 Agent 才閉得起這個環，而送完就走的 Agent
永遠什麼也學不到。`wait_for_delivery_s` 就是把答案放進同一次呼叫裡的做法：
`cli_send` 會為此等上那麼久，等訊息真的進去，並在同一份結果中回報發生了什麼。

| 結果 | 回傳什麼 |
|---|---|
| 它進去了 | `status: "delivered"`、`settled_after_s` |
| 視窗拒絕了它 | `status: "failed"`（若來自另一台裝置則是 `"rejected"`）、`reason` |
| 時間用完時仍在等待 | `status: "queued"`、`waited_s`，若接收端視窗說明了原因則另附 `hold` 與 `held_for_s` |

被拒絕時 `ok` 仍然維持 **true**，理由和 `cli_send_and_wait` 的 `target_lost` 一樣：
送出已經發生、`msg_key` 也是真的，因此回答 `ok: false` 會被讀成「從未送出」而誘發
重送，導致同一件工作被派發兩次。10–30 秒是實用的範圍 —— 這段等待花掉的是呼叫端
自己的回合，而正在跑回合或正被輸入的分格可能把訊息保留得久得多。維持預設值 `0`
時，答案與過去逐位元組相同。

**訊息為何仍在佇列中。** `hold` 就是 Messages 面板顯示的同一個原因 —— `{key, n?}`，
其中 `key` 可能是 `typing`、`mid-turn`、`behind`、`starting`、`settling`、
`not-ready`、`gone`、`paused` 或 `remote-ack` —— 而 `held_for_s` 是它維持這個狀態
多久了。送往另一台裝置、超過一分鐘沒有回應的訊息，會透過 Server 查詢，之後顯示為
`remote-busy`（目標分格正在執行中）或 `remote-unreported`（沒有在執行，對方也仍然
沒有任何回應）。它會出現在 `cli_check_message`，以及逾時的 `cli_send` 等待上；一旦訊息塵埃
落定，或在還沒有任何視窗回報過原因時，它就不存在。`cli_list_targets` 以
`hold_reason` 逐分格呈現同一件事，那正是讓 `busy` 變得可以解釋的東西 —— 但只在
從這裡送出的某則訊息正為那個分格排隊時才有，所以它不存在並不說明任何事。

**當它排隊太久時。** 一則 `queued` 的訊息等超過**兩分鐘**之後就會出現 `stale`，
`cli_check_message` 與逾時的 `cli_send` 等待都一樣。它不是判定 —— 沒有東西失敗，
也沒有東西放棄 —— 它是「它正在路上」不再是安全假設的那個分界點，因此請連同旁邊的
`hold` 一起讀，再決定要繼續等、改找別人，還是對使用者說點什麼。它是從送出那一刻起
算的，而不是從目前這個保留起算：在 `mid-turn` 與 `typing` 之間來回跳動的訊息每次
都會把 `held_for_s` 歸零重數，而這個欄位真正要處理的情況 —— 從頭到尾沒有任何視窗
回報過保留原因的那一種 —— 根本沒有保留計時可讀。

**廣播給自己的分頁群組。** `to: "group"` 會送給呼叫端自己那個分頁群組中的每一個
其他分格，一樣限於呼叫端自己的 Workspace。它刻意不是裸行協定的 `all` —— 那一個
指的是視窗裡的每一個分格，不管群組；同一個字代表兩種範圍會非常難除錯。代價也就
是 `all` 本來就有的那個：真的取名叫 `group` 的分格，在這裡無法再以名稱定址。不屬
於任何群組的分格共用同一個隱含群組，因此它們互相送得到，而不是誰也送不到；從沒
建立過群組的人送出的廣播，也不會無聲地什麼都不做。

回傳的形狀不一樣 ——
`{ok, broadcast: "group", group_id, delivered_to, recipients: [{name, pane_id, msg_key, accepted, reason?}]}`
—— 帶著**每個收件者各一個** `msg_key`，因為每個收件者都是一則普通而獨立的訊息：
有自己的成對 Rate Limit 額度、自己的 Idle 保留、自己的投遞回報。因此上面所說的一
切都是逐個收件者分別適用，每個 key 也要分別交給 `cli_check_message`；
`wait_for_delivery_s` 不適用於廣播，會被忽略。若某個收件者在視窗列出它之後、遞送
之前消失了，它會就地以 `accepted: false` 與 `reason: "target-offline"` 回報，而不
會拖垮整次廣播的其餘部分。`recipients` 是空的並不是失敗 —— 那代表你的群組裡沒有
別人。

`cli_inbox_summary` 是同一件事，只是不需要有 `msg_key` 才問得出來。它不接受任何
參數，只回答關於呼叫端自己的事，並回傳你目前每一則 stale 或失敗的送出 —— 附上
60 個字元的 `excerpt`，讓你即使沒留著 key 也認得出是哪一則訊息。已送達與剛排進去
的訊息不會列入，因此空清單代表「我沒有東西卡住」，絕不是「什麼都沒送出」。它的存
在是為了那種通知碰不到的 Agent：投遞失敗通知要等寄件分格進入 Idle 才會被輸入回
去，所以連續忙一小時的 Agent 永遠看不到，而外部 Client 根本沒有分格可以輸入。在
你自己的工作之間呼叫它，就是你發現二十分鐘前送出的那則訊息還躺在佇列裡的方式。

那張表是 Backend 的**記憶體**，不是 Log：它保存最近 500 筆送出記錄一小時，
Backend 重新啟動就會遺失。未知的 `msg_key` 會回傳 `{ok: false, error}`，
意思是「不再被追蹤」，不是「從未送出」。

`cli_pending_incoming` 是它的鏡像 —— 目前排給*你*、還沒進來的訊息，最舊的排在前
面，`status` 是 `queued` 或 `delivering`，而由 Navide 而非某個 Agent 寫的訊息會帶
著 `notice` 或 `fallback` 的 `kind`。**它是本節中唯一外部 Client 用不了的工具。**
這裡其他每一個工具都是對某個分格*做事*；這一個問的是呼叫端自己的收件匣，而只有
CLI 分格才有收件匣：Host 或外部呼叫端沒有 messaging 名稱可以被定址，所以這個呼叫
回來的是 `{ok: false, error}`，不是一份空清單。沒有東西能對你定址，也就沒有東西會
在等你。想從外部得到類似畫面的外部 Client，請改讀 `cli_list_targets` 中某個分格的
`hold_reason`，或用 `cli_check_message` / `cli_inbox_summary` 追蹤自己送出的訊息。

和上面那張送出記錄的表不同，這一個讀的是持久化的訊息記錄，所以它撐得過 Backend 重
啟。有兩個限制：這份記錄是由接收端視窗在訊息排進佇列後片刻才寫下的，所以最後一秒才
送出的東西可能還沒被列出來；而訊息是以該分格 **當前**的 messaging 名稱比對的，因此
排給某個它後來已經改掉的名字的訊息不會被回傳。

`cli_send_and_wait` 處理的是手動配對 `cli_send` + `cli_wait_idle` 會輸掉的競態 ——
目標在你送出的當下是 Idle 的，因此單純的等待會在它讀到訊息之前就回報
「已經 Idle」。它會先等訊息**送進去**，並在送出前記錄目標的最後一次活動，而且只
接受*更新*的回合作為答案，因此 `last_activity.text` 就是另一個 Agent 的回覆內容。
Claude 的 Stop hook 可能在 Navide 讀到對話紀錄之前就回報回合結束（負載高時會差上
數秒），而 hook 不帶文字。這時 `cli_wait_idle`（因此 `cli_send_and_wait` 也是）會
在 `timeout_s` 之內最多再等 **10 秒**（`HOOK_TURN_TEXT_WAIT_S`），等對話紀錄的回合
結束並回傳它的文字；若還是沒讀到，照樣返回，但不帶 `text`、加上
`text_pending: true`，請稍後再呼叫一次 `cli_get_status`。對話紀錄已確認沒有文字的回合會
立即返回，不帶 `text`，也不加 `text_pending`。Navide 不會拿較早回合的文字來填，
即使讀取落後了整整幾個回合也一樣。其他 CLI，以及由對話紀錄本身回報的回合結束，照舊立即返回。
它的 Timeout `reason` 沿用 `cli_wait_idle` 的，另外加上 `never_started`，代表目標
一直維持 Idle、從未顯示任何接手該訊息的跡象。若送出當場被拒絕，則原樣回傳
`cli_send` 的 `{ok: false, error}`。

`timeout_s` 涵蓋兩個階段：**最多一半**用來把訊息送進去，剩下的才用來等回合。花在
投遞上的時間並沒有白費 —— 分格一空下來訊息就會落地，而那本來就是 Idle 等待大半
會坐等的東西 —— 但在一半時間點上仍被保留的訊息，不太可能在剩下的時間裡得到回答，
而它的保留原因遠比「逾時，忙碌中」有用得多。當訊息始終沒有抵達時，結果會是
`source: "not_delivered"`，並帶著 `delivery_status`（`queued` 時附 `hold` /
`held_for_s`，`failed` / `rejected` 時附 `reason`）。這修正的是「訊息被保留住、目
標卻閒著」的情況：舊的順序會依訊息被送出時的狀態回答 `idle`，那會被讀成「它把你的
工作做完了」，但那份工作根本從未交出去。和 `target_lost` 一樣，它維持 `ok: true`
—— 不要因為它而重送。

如果目標在等待*期間*不再可定址 —— 視窗關閉、分格被 Kill —— 結果會是
`{ok: true, idle: false, source: "target_lost", error}`。它刻意維持 `ok: true`：
送出已經發生、`msg_key` 也仍然有效，因此在此回報失敗會被讀成「從未送出」而誘發
重送，導致同一件工作被派發兩次。請把它讀作「已遞送，但我無法再確認它完成了」。

Spawn 沒有上限。一個分格可以 Spawn 任意數量的子代，一個 Workspace 可以容納
任意數量的 CLI 分格，Spawn 鏈也可以延伸到任意深度 —— 超過 Advisory 門檻
（3 個子代、8 個 Workspace 分格、深度 2）之後呼叫仍會成功，並回傳 `advisories`
指出代價，例如每個分格佔用 250-500MB。真正會失敗的是格式錯誤的請求：未知的
Agent Key、缺少或已被佔用的名稱、空白的任務。這些 Advisory 也會被記錄為
Diagnostics，可透過 `ui_diagnostics` 讀取。

### CLI 分格 —— 讀回

| Tool | 參數 | 功能 |
|---|---|---|
| `cli_read_log` | `target`、`tail_lines=200`、`since?`、`pane_id?` | 分格對話記錄的尾端（≤512KB 且 ≤`tail_lines` 行）；回傳 `next_cursor` 與 `rotated` |
| `cli_get_status` | `target`、`pane_id?` | `{busy, agent_key, last_activity?, usage?, account?, ui?}` —— 當擁有該分格的視窗有回應時，`ui` 鏡射 `ui.pane.getStatus`，並在有值時帶上分格的啟動身分：`agentLabel`、`model` / `effort`（分格啟動時指定的——在 CLI 裡打 `/model` 切換這裡看不到；缺席＝廠商預設）、`profileId`（帳號 pin；跑在 live 登入的分格只是記帳，切換帳號後可能還寫著舊的登入）、`loginExpired` / `usageLimitUntil`（只在 CLI 印出該訊息期間出現）。`usage` 是該廠商的**快取**額度快照——與 `cli_usage` 在 `providers[agent_key]` 回報的是同一列，本呼叫絕不刷新；看 `fetchedAt` / `stale` 判斷新舊。`account` 是有帳號的廠商其分格目前實際用哪個帳號：`{profile_id, runs_on, live_profile_id, pin}`。`runs_on` 為 `"account-dir"`（跑在該 claude 帳號自己的資料夾，切換帳號不會帶走它）或 `"live"`（跑在廠商的 live 登入 `live_profile_id`）；`pin` 是記帳用的 pin。  **遠端分格**：答案來自名冊，帶 `remote: true` 與 `source: "roster_status"`——只有一個狀態字，沒有 `last_activity`、沒有 `ui` 區塊、也沒有 `usage`（本機快取講的是本機帳號），且有 0.5 秒 debounce 與 30 秒掃描，所以是準即時而非即時。 |
| `cli_wait_idle` | `target`、`timeout_s=60`（上限 120）、`pane_id?` | 阻擋直到該分格進入 Idle 或逾時；回傳 `{idle, source, waited_s, last_activity?, ui_status?}`，逾時再加上 `reason`  **遠端分格**：輪詢名冊的狀態字。`source` 是 `roster_status` 或 `roster_offline`，**絕不會是** `turn_complete`——遠端最強的觀察就只是「狀態字不再顯示忙碌」。停在提示上的分格會以 `reason: "awaiting_unclassified"` 逾時，因為名冊只帶一個字，無法分辨「卡在權限提示（等的是人）」與「agent 在問問題（其實可視為閒置）」。`offline` 是真正的第三種答案，會立刻回傳而不是等到逾時。 |
| `cli_interrupt` | `target`、`pane_id` | 送出該 CLI 的中斷鍵給本機的分格——codex 是 `ESC`，其餘是 `^C`。**這不等於停止**：依 CLI 而異，可能中止當前回合、可能只是清空輸入框、第二次按下甚至可能直接離開 CLI。它是一個按鍵，不是一道指令。用 `cli_get_status`／`cli_wait_idle` 確認結果；若那件工作可以讓它做完，改用 `cli_send` 傳話。回傳 `{ok, target, name, sent, status_before, advisories?}`——`sent: false` 代表根本沒送出（沒有 session，或視窗正在重連）。僅限本機分格 |
| `cli_message_log` | `limit=50`（上限 200） | **僅限 CLI 分格。** 你自己的訊息歷史 —— 你送出過什麼、什麼送到了你這裡，最新的在最後。`cli_inbox_summary` 只回報你卡住的送出，`cli_pending_incoming` 只回報還沒送達的收件；訊息一旦落地就同時離開這兩者，Compaction 之後也從你的 Context 裡消失，所以「我們先前到底說了什麼」只有這裡答得出來。這是持久化的記錄，後端重啟後仍在，而且在這裡讀取永遠不會把任何訊息從別人的佇列上拿走。只會回傳屬於你的列：以你**目前**的傳訊名稱比對寄件者或收件者，所以排給某個你後來改掉的名字的訊息，就不再算是你的。回傳 `{ok, count, messages, scanned, truncated}`；每則訊息是 `{uid, created_at, status, sender, recipient, direction, excerpt}`，有值時再加上 `kind`／`reason`／`delivered_at`／`correlation_id`／`reply_to`／`remote`／`remote_workspace`。`excerpt` 是壓平空白後的 200 字元 —— 要全文請用 `cli_read_incoming`。`truncated` 代表較舊的訊息被截掉了，可能是被 `limit`、也可能是被這次掃描的近期列視窗切掉；`scanned` 是那個視窗掃了幾列 |

`cli_read_log` 的 `since` 提供增量讀取：把上一次呼叫回傳的 `next_cursor` 傳回來，
就只會拿到該分格自那之後說的內容，而不必重讀同一段尾端。這個 Cursor 是
Append-only 擷取檔案中的位元組偏移量，因此一旦該檔案被截斷或取代就失去意義 ——
此時呼叫會回傳單純的尾端並帶上 `rotated: true`，那代表重新開始，而不是新的輸出。

`cli_wait_idle` 的 `last_activity` 與 `cli_get_status` 在同一個 key 底下回報的
內容相同，因此等完一個回合的呼叫端不必再呼叫第二次就能取得該回合說了什麼；
`ui_status` 是擁有該分格的視窗自己的說法，只有在等待期間探測有觸及它時才會
出現。逾時時，`reason` 區分三種看起來相似但其實不同的失敗：`awaiting`（該分格
停在權限提示上，正在等**人類** —— 請在 UI 中回答它）、`busy`（它真的還在工作；
再等久一點），以及 `unreachable`（擁有該分格的視窗不再回應，因此結果中的任何
內容都不是最新的）。

**能力邊界 —— Idle／完成偵測。** 大多數 CLI 的 Log Reader 會發出帶有已完成回合
文字的 `turn_complete` 事件：**aider、antigravity、claude、codex、copilot、
cursor、droid、grok、kilo、kimi、muse、opencode、pi、qwen**。對這些而言，
`cli_wait_idle` 與 `cli_get_status` 的 `last_activity.type` 是依據精確的
turn-complete 訊號解析出來的 —— 但有一項但書：**kimi、pi、qwen** 沒有自己的
回合結束記錄，而是從 Log 中 8 秒的靜默合成出 `turn_complete`，因此對這三者而言
該事件本身就是一種推論，回合中途夠長的停頓也可能讓等待提早結束。至於一般
Terminal 分格，則完全沒有這種訊號 ——
`cli_wait_idle` 會在分格停止輸出後結束並回報 `source: "quiet_period"`，而
`cli_get_status` 對它不帶 `last_activity`（它的 `agent_key` 是 `"terminal"`）。
Terminal 就是 shell：送進去的文字會以使用者的權限當成指令列執行 —— 見
[一般 Terminal 分格](inter-cli-messaging.md#一般-terminal-分格)。請把基於安靜期的 Idle 結果當成啟發式判斷，而不是 CLI
真的已經完成的保證。

這也是為什麼 `source` 是 `cli_send_and_wait` 結果中該讀的欄位：不論由哪個 CLI
產生，形狀都一模一樣，但可信度並不相同。來自 aider/antigravity/claude/codex/
copilot/cursor/droid/grok/kilo/muse/opencode 的 `turn_complete` 是 CLI 自己說回合結束了；
同樣的值若來自 kimi/pi/qwen，則是上述的 8 秒靜默推論；而 `quiet_period` ——
一般 Terminal 分格唯一可得的結果 —— 代表根本沒有任何東西回報回合結束，因此請
檢查內容，而不要信任訊號。`target_lost` 是第四個值，也是唯一一個不是對回合下
判定的值：它表示該分格在等待能得出判定之前就消失了。

### UI Action Bus

| Tool | 參數 | 功能 |
|---|---|---|
| `ui_list_actions` | `workspace_path` | 列出擁有 `workspace_path` 的 Navide 視窗中註冊的每一個 Command id |
| `ui_invoke` | `workspace_path`、`action`、`args?`、`snapshot=false` | 呼叫一個已註冊的 Action，`args` 原樣傳入。被拒時回 `ok: false` 加一句 `error`；Action 有指明原因時另帶 `error_code` 與 `params`，請依代碼判斷，不要比對文字。`snapshot` 為 true 時，在 `ok: true` 的回應之後，另外附上當下 `ui_snapshot` 的結果，放在 `snapshot`；快照失敗時改回 `snapshot_error` `{error, error_code}`，Action 本身的回應不變 |
| `ui_snapshot` | `workspace_path` | 該視窗 UI 狀態的結構化快照 |
| `ui_diagnostics` | `workspace_path`、`since_seq=0`、`pane_id`、`limit=50` | 該視窗自己記下的 Renderer 端診斷 —— 例如 `injectText` 因為 Echo 檢查逾時而重送內容，或乾脆放棄 —— 這些是 `ui_invoke` 呼叫端光看 `ok: true` 看不出來的，過去只出現在那個視窗的 DevTools Console 裡。當某個 Tool 回報成功、但視窗裡的實際行為看起來不對（重複輸入、送出卡住）時用它來診斷。`since_seq` 只回傳序號在它之後的項目，所以把上一次的 `nextSeq` 傳回來就能增量輪詢。回應也帶 `frame_drops`：從 Backend 啟動以來，因為沒有視窗擁有其 PTY 而被丟掉的終端機 Frame 數（`ownerless`），以及指名了 Backend 不認得的終端機 id 的終端機請求數（`unknown_terminal`）。視窗自己的 `inject.failed` 項目會帶上該分格的終端機尺寸 |

這三者都會等待擁有該 Workspace 的視窗回應最多 15 秒，若目前沒有任何視窗開著
`workspace_path` 就會錯誤（以完全相同的字串比對 —— 請傳入該視窗被開啟時所用的
同一個路徑）。`ui_invoke` 的 `action: "ui.workspace.open"` 是唯一的例外：
由於可能還沒有任何視窗擁有該 Workspace，它會被路由到任何一個 Live 的 Navide
視窗，而不是符合 `workspace_path` 的那一個。

路徑比對只適用於沒有分格身分的呼叫者 —— 外部 Client 或 Host Wiring。從 Navide
CLI 分格發出、且指名該分格自己 Workspace 的呼叫，會直接送到掛著該分格的那個
視窗，不論它有沒有 Focus、當下開著哪一個專案；指名另一個專案則維持廣播路徑，讓
刻意的跨視窗呼叫仍然送得到真的開著那個專案的視窗。

送達視窗不等於在 `workspace_path` 上執行。作用於「這個視窗當下顯示的專案」的
Action —— `ui.pane.create`、`ui.preview.show`、`ui.window.openGit` —— 若該視窗已
切換到別的專案，會回一個錯誤，而不是默默對錯的專案動手。唯讀的 Op（`ui_snapshot`、
`ui_list_actions`、`ui_diagnostics`、`ui.pane.getStatus`）兩種情況都會回應，並如實
描述那個視窗當下的狀態。

`ui_list_actions` 回傳的是該視窗用於其 Keybinding 的*整份* Command Registry，
不只是下面的 `ui.*` id —— 內部 id（例如 `workbench.action.*`）是為鍵盤快捷鍵而
存在的，並非有文件保證的外部契約；只有下表中的 `ui.*` Action 具有穩定且有文件
記載的參數形狀。

#### `ui.*` Action 參考

以下 action 遇到這個視窗沒有的分格 id，會以 `error_code` `unknown-pane-id` 拒絕：
`ui.pane.close`、`ui.pane.focus`、`ui.pane.getStatus`、`ui.pane.open`、`ui.pane.interrupt`、`ui.pane.place`、`ui.pane.rename`、`ui.pane.reconnectMcp`、`ui.pane.setModel`、`ui.pane.listModels`、`ui.pane.sendKeys`、`ui.groupPeers`、`ui.messaging.readIncoming`、`ui.messaging.settleRead`。
所以關閉一個已經不存在的分格不會被回報成成功，`cli_close_agent` 也一樣。
`ui.pane.reclaim` 接多個 id，未知的 id 會列在 `refused` 裡；`ui.pane.create` 不接分格 id。

| Action | 參數 | 效果 |
|---|---|---|
| `ui.actions.describe` | `{prefix?}` | 描述已登記的 Action，或只列出以 `prefix` 開頭的 id。每個 Action 回傳一列：`{id, title, category, args?, summary?, humanOnly?, dedicatedTool?, workspaceScoped}`。`humanOnly` 為 `true` 或其適用條件，代表會以 `ui_human_only` 拒絕；`dedicatedTool` 指出 `ui_invoke` 拒絕時該改用的工具。只有 `ui.*` 列帶 `args` 與 `summary` |
| `ui.settings.open` | `{tab?, platform?, account?}`（`tab` 為 `general`、`mcp`、`analyzer`、`updates`、`appearance`、`accounts`、`keybindings`、`channels` 之一） | 開啟 Settings，可指定切到特定分頁。`tab: "channels"` 時，`platform`（`telegram`、`discord`…）與 `account`（`channels_status` 裡的 bot id，省略為 `default`）會開啟 Channels 頁並選到那個 bot；頁面上沒有那個 bot 時只開頁面，不報錯 |
| `ui.settings.close` | — | 關閉 Settings |
| `ui.settings.yolo` | `{yolo?}` | 讀取全域的 CLI 權限略過開關；有給 `yolo` 就設定它。回傳 `{yolo, agents}`，每個 agent 是 `{agent, mode, skipFlag}`。它不是 Workspace 範圍的：任何視窗都能回答，而且單一廠商的答案是 `skipFlag`，不是 `yolo` |
| `ui.pane.create` | `{agent, name?, task?}` | 在該視窗已開啟的 Workspace 中為 `agent` Spawn 一個分格；若有給 `task`，會作為 Kickoff Prompt 送出並略過 Role 注入 |
| `ui.pane.close` | `{paneId}` | Kill 一個分格 |
| `ui.pane.focus` | `{paneId}` | 顯示並聚焦一個分格（必要時切換分頁） |
| `ui.pane.open` | `{paneId}` | 打開一個還原用的 placeholder（`cli_list_targets` 列出 `realized: false` 的分格）並等它開完。回傳 `{realized, reason, paneId}`——`paneId` 是開完後這個分格的 id，`reason` 是 `opened`、`fresh`（全新 session，不記得先前對話）、`already-open`，或它沒開起來的原因。Resume 行為設為 `ask` 時不會彈出 modal |
| `ui.pane.getStatus` | `{paneId}` | 回傳該分格的 `{status, buffer, logPath?, awaitingKind?, kickoff?, agentLabel?, model?, effort?, profileId?, loginExpired?, usageLimitUntil?}`——身分類欄位只在該分格有值時出現 |
| `ui.pane.interrupt` | `{paneId}` | 對該分格按下它的中斷鍵。回傳 `{sent, status, advisories?}` —— `status` 是在按下**之前**讀的，因為這一按會改變它自己要回報的那個狀態 |
| `ui.pane.reclaim` | `{paneId}`（單一 id 或陣列） | 回收做完的分格的資源：CLI 行程結束、分格留成可點擊接續的卡片，等同狀態列的「立即回收」。忙碌或等待回答、被聚焦、有未送出輸入、有排隊訊息、無法接續的分格會被拒絕。回傳 `{reclaimed, refused: [{paneId, reason, detail}]}` |
| `ui.pane.rename` | `{paneId, name}` | 幫 CLI 分格改標題與訊息位址，撞名時不跳對話框。`cli_rename_pane` 背後的動作，agent 只能經由該工具使用 |
| `ui.pane.setModel` | `{paneId, model, effort?}` | 透過 `/model` 選單或指令，或重建分格來切換模型。`cli_set_model` 背後的動作，agent 只能經由該工具使用 |
| `ui.pane.rebuild` | `{paneId \| paneIds, filter?, force?}` | 以接續 CLI 的方式重建指定分格。`cli_rebuild_pane` 背後的動作，agent 只能經由該工具使用 |
| `ui.pane.rescue` | `{paneId \| paneIds}` | 接回停住的分格，並交給它漏掉的訊息。`cli_rescue_pane` 背後的動作，agent 只能經由該工具使用 |
| `ui.pane.rescueScan` | `{workspacePath?}` | 列出這個視窗裡停住的分格與原因（`cli_rescue_scan` 會問每個視窗） |
| `ui.pane.setCli` | `{paneId, agentKey, profileId?, kickoff}` | 把分格原地換成另一種 CLI。`cli_set_cli` 背後的動作，agent 只能經由該工具使用 |
| `ui.pane.listModels` | `{paneId}` | 列出閒置 claude 分格的 `/model` 選單提供的模型：打開選單、讀出各列、按 Esc 關閉，不選任何一列。回傳 `{ok, models: [{id, label, current}]}`；「More models」底下的列，以及沒有對應模型 id 的列（「1M context」）不列出。其他 CLI 回 `unsupported`，分格不閒置時回 `pane-busy`（附 `hold`）。聊天的 `/model` 選單用它 |
| `ui.tab.switch` | `{tabId}` | 切換作用中的 Stage／Run-group 分頁 |
| `ui.preview.show` | `{kind, …}` | 在右側 rail 的預覽面板顯示檔案、diff 或內嵌片段 |
| `ui.window.openPlans` | `{rel_path?}` | 開啟 Plan 視窗；帶 `rel_path`（`.agent-team/plans/<name>.html`，相對路徑、不含 `..`）則聚焦開啟該份 plan |
| `ui.window.openResourceManager` | — | 開啟 Resource Manager（CPU／記憶體／磁碟用量與儲存清理） |
| `ui.window.openTurnStats` | — | 開啟 Turn Stats（單一 CLI 分格的每輪 token 用量） |
| `ui.window.openGit` | — | 為目前 Workspace 開啟 Git 視窗 |
| `ui.window.openPipeline` | `{pipelineId?}` | 開啟 Pipeline Manager 視窗 |
| `ui.workspace.open` | `{path}` | 將 `path` 開啟為 Workspace（路由到任一 Live 視窗 —— 見上文） |
| `ui.workspace.switch` | `{path}` | 把這個視窗切換到它已持有的 Workspace；分格保留。視窗未持有的路徑會被拒絕（請用 `ui.workspace.open`） |
| `ui.layout.setMode` | `{mode}` | 變更分格 Layout 模式 |
| `ui.pipeline.start` | `{task?, pipelineId?}` | 在該視窗已開啟的 Workspace 啟動一次 Pipeline 執行。以下情況會報錯：沒有開啟的 Workspace、已經有一輪在跑（要先 Abort）、有一條掛起中的父 run 正在等子 Pipeline（要先 resume 或 reset）、沒給 `pipelineId` 而這個 Workspace 也沒有選定的 Pipeline、或這一輪最後沒有真的進入 `running`。回傳 `{pipelineId, stages, workspacePath, state}` |
| `ui.pipeline.abort` | — | 中止進行中的那一輪；沒有東西在跑時會報錯，而不是對一個空操作回 ok。回傳 `{workspacePath, state}` |
| `ui.pipeline.next` | — | 讓進行中的 Pipeline 立刻推進到下一個 Stage。以下情況會報錯：沒有一輪在 `running`、目前已經是最後一個 Stage（沒有下一個可推進，視窗會拒絕，而不是替一個說「往前走」的呼叫端把整輪標成完成）、或 Stage 索引其實沒有前進。回傳 `{workspacePath, state, stageIndex, stages}` |
| `ui.pipeline.resume` | — | 從最後一個完成的 Stage 之後，接續這個 Workspace 記錄下來的那一輪。以下情況會報錯：沒有開啟的 Workspace、已經有一輪在跑（要先 Abort）、沒有記錄中的執行或它已經沒有剩下的 Stage、或恢復後始終沒有進入 `running`。回傳 `{workspacePath, state, stageIndex, stages}` |
| `ui.pipeline.reset` | — | 關掉該視窗 Workspace 裡的每一個分格（包含手動開的），並把這一輪清回 idle。沒有開啟的 Workspace、或狀態最後沒有落在 `idle` 時會報錯。回傳 `{workspacePath, state, stageIndex}` |
| `ui.pipeline.restart` | — | 用同一段任務從第一個 Stage 重跑記錄中的那一輪；任務先取自記錄中的執行，其次才是畫面上的任務欄位。以下情況會報錯：沒有開啟的 Workspace、已經有一輪在跑、沒有先前的任務可以重來、或重啟後始終沒有進入 `running`。回傳 `{pipelineId, stages, workspacePath, state, stageIndex}` |
| `ui.pipeline.gate_pass` | `{nodeId?}` | 讓這一輪正在等待的 Gate 通過，執行接著跑下一個 Stage。以下情況會報錯：這一輪沒有在等 Gate、或給了 `nodeId` 卻不是它正在等的那個 Gate。回傳 `{gateId, state, stageIndex}` |
| `ui.pipeline.gate_reject` | `{nodeId?, comment?}` | 退回這一輪正在等待的 Gate：沿著該 Gate 的 reject 邊往回走，從它指向的節點起的 Stage 重跑，並把 `comment` 放在這些 Stage 的 Kickoff 前面。該邊的迴圈次數用完、或 Gate 沒有 reject 邊時，這一輪會以失敗結束。報錯條件同 `gate_pass`。回傳 `{gateId, state, stageIndex}` |
| `ui.pipeline.restart_from` | `{nodeId, task?}` | 從圖節點 `nodeId` 所在的 Stage 開始一輪新的執行；它之前的 Stage 不再重跑，沿用它們最後記錄的產出。`task` 預設取記錄中那一輪的任務，其次是畫面上的任務欄位。以下情況會報錯：沒有開啟的 Workspace、沒給 `nodeId`、已經有一輪在跑、沒有任務、或始終沒有進入 `running`。回傳 `{workspacePath, state, stageIndex}` |
| `ui.messaging.readIncoming` | `{paneId, uids?, limit?, includeDelivered?, reserve?, maxChars?}` | 從視窗自己的佇列讀取該分格的收件，以分格目前的傳訊名稱比對。回傳 `{messages, reserved, paused}`；每則訊息是 `{uid, sender, status, kind, content, createdAt, correlationId, inReplyTo, hold}`。只有仍在 `queued` 的列會被保留，已送達的歷史可讀但無法消費（它已經被消費過了），`reserve: false` 則只讀不保留。`paused` 是「明明有信卻讀到空的」的原因，用來把「現在收不了」和「你沒有信」分開 |
| `ui.messaging.settleRead` | `{paneId, uids, ok?}` | 結算 `ui.messaging.readIncoming` 拿走的保留：`ok` 只要不是 `false` 就消費掉那些 uid，`ok: false` 代表呼叫端在說文字根本沒送到，於是釋放保留、讓訊息回到佇列原位。回傳 `{settled}` |
| `ui.groupPeers` | `{paneId}` | 從 `paneId` 發出的 `group` 廣播會送到哪些分格 —— 群組成員是後端從不知道的 UI 狀態，所以只能問擁有寄件分格的那個視窗。回傳 `{group_id, peers: [{pane_id, name}]}`；未分組的分格共用一個合成的 `manual` 群組，因此會廣播給彼此，而不是誰都收不到 |
| `ui.diagnostics.read` | `{sinceSeq?, paneId?, limit?}` | `ui_diagnostics` 底下的那個 Action。回傳 `{entries, nextSeq}` |

這份清單維護在程式碼裡，不是在這裡 —— 在依賴確切的參數形狀之前，請對照
[`App.vue`](../../src/renderer/src/App.vue) 中的
`registerCommand('ui.*', …)` 區塊查證。

`ui_snapshot` 的形狀由 Renderer 決定
（`App.vue` 中的 `buildUiActionSnapshot`）：`{workspace, 分格: [{id, name?,
agentKey, workspacePath, status?}], activeTab, settingsOpen,
openWorkspaces}`。

### 預覽記錄

每個 Workspace 都保有一條「這裡被改了什麼、被顯示了什麼」的記錄軌，持久化在該
Workspace 的 `.agent-team/navide.db`，重啟 Navide 後仍在。這些 Tool 是 Agent
這一端的入口：回報自己的寫入、讀回其他寫入者回報的內容，以及把某個東西推到使用者
眼前。

| Tool | 參數 | 功能 |
|---|---|---|
| `preview_record` | `rel_path`、`change="modified"`、`note`、`kind="file"`、`content`、`title`、`workspace_path` | 回報你剛剛建立、修改或刪除的檔案；回傳 `{uid, created_at, rel_path, change, merged}`，外加 `warning?` |
| `preview_list` | `limit=50`（上限 300）、`since=0`、`change`、`agent`、`workspace_path` | 讀回這條記錄軌，最新的在前；回傳 `{workspace_path, entries, truncated}`，外加 `warning?` |
| `preview_show` | `rel_path`、`kind="file"`、`content`、`title`、`workspace_path` | 把檔案、diff 或內嵌內容推進右側 rail 的預覽面板；回傳視窗自己的 `{ok, result, error}` 外加 `recorded`，`ok` 時再加上 `uid`、`merged` 與 `warning?` |
| `preview_clear` | `workspace_path`、`before=0` | 清空這條記錄軌 —— 繼 record、list、show 之後的第四個動詞。**這會刪掉使用者在預覽面板看得到的列，而且無法復原**，清掉的也不只你自己的紀錄：檔案 Watcher 的、使用者的都在同一條軌上。`before` 是 `preview_list` 給的 `created_at`（epoch 毫秒）：戳記早於它的列會被清掉，等於或晚於它的一律保留 —— 這正是「其他 Session 還在寫入時清理仍然安全」的原因；留在 0 就是整條清空。回傳 `{workspace_path, removed, before}`，外加 `warning?` |

`workspace_path` 的行為與 `plan_*` 這組 Tool 完全一致：分格呼叫端可以省略它，會取
得該分格自己的 Workspace；Host 或外部呼叫端沒有分格身分，必須傳入，否則呼叫會
錯誤。

`preview_list` 的 `entries` 中每個元素都有 `uid`、`created_at`（Epoch 毫秒）、
`change`、`rel_path`、`kind`、`title`、`source`、`pane_id`、`agent`、`tool`、
`note` 與 `payload`。

| 欄位 | 值域 |
|---|---|
| `change` | `created`、`modified`、`deleted`、`shown` |
| `source` | `user`（在 App 內操作）、`agent`（MCP 呼叫或 CLI Hook）、`watcher`（檔案系統兜底，**無歸屬**） |
| `kind` | `file`、`diff`、`snippet`、`html`、`markdown` |

`preview_record` 只接受 `created`、`modified` 與 `deleted`。`shown` 只由
`preview_show` 寫入，而且要等擁有該 Workspace 的視窗確認收下這次推送之後才寫 ——
沒有人看到的預覽永遠不會被記成 shown。`preview_list` 的 `change` 過濾器四種都接受。

`kind` 決定 `rel_path` 與 `content` 哪一個是必填：`file` 與 `diff` 以路徑定址，需要
`rel_path`（相對於 Workspace）；`snippet`、`html` 與 `markdown` 本身*就是*酬載，需要
`content`，上限 512 K 字元 —— 超過會直接拒絕，而不是截斷。`note` 上限 500 字元，
是截斷而不是拒絕。

**歸屬是從呼叫端的憑證讀出來的**，絕不是從參數：記錄下來的 `pane_id` 與 `agent` 就是
呼叫端分格自己的，沒有任何參數能讓呼叫端冒充成別的分格。Host 或外部呼叫端寫入的
記錄則沒有歸屬。

`merged: true` 代表這次事件被折進記錄軌上既有的一筆 —— 同路徑、同 `change`、2 秒之
內，通常是因為檔案系統 watcher 先到了 —— 因此沒有新增任何東西，`uid` 是 `""` 而
`created_at` 是 0。這條記錄軌每個 Workspace 保留最新的 300 筆，超過就汰除最舊的。

`warning` 的意思與 `plan_create` 上的相同：沒有任何 Live 的 Navide 分格使用
`workspace_path`，因此這筆記錄落在使用者看不到的地方。

**這條記錄軌的寫入者不只這三個 Tool。** 當 CLI Agent 透過 `Write`、`Edit`、
`MultiEdit` 或 `NotebookEdit` 改檔時，Navide 會自動記錄並帶上完整歸屬 —— 但僅限有
Hook 機制的廠商，目前是 **claude、qwen 與 copilot**。其餘所有檔案變更都由檔案系統
watcher 兜底，以 `source: "watcher"` 且無歸屬的形式記錄。因此 `preview_list` 看到的
畫面比該 Workspace 上所有 `preview_record` 呼叫的總和更完整，而沒有 `pane_id` 的
記錄代表沒有人認領這次變更 —— 不是沒有東西造成它。

### 額度與 Token 花費

| Tool | 參數 | 功能 |
|---|---|---|
| `cli_usage` | `agent=""` | 各家 CLI 還剩多少額度，以 Navide 追蹤到的為準。把工作交給別的分格之前值得先看：`cli_send` 對一個方案已經耗盡的 CLI 一樣會照排不誤，訊息送到了、只是換對方在那裡失敗。`agent` 可把答案縮到單一廠商鍵（`claude`、`codex`……），就是 `cli_whoami` 回報的那個 `agent_key`；留空則回傳所有被追蹤的廠商。回傳 `{ok, providers, accounts, enabled, intervalSec}`，有過濾時再加上 `agent`：`providers` 是廠商鍵對應它當下的快照，`accounts` 是廠商鍵對應該廠商的各帳號快照（僅限 Navide 會追蹤多組登入的廠商），以帳號 slot 為鍵。這些數字是各廠商自己的，原樣呈現，Navide 既不重算也不加註，所以請讀該廠商實際給的欄位，不要預期所有廠商同一種形狀。`enabled: false` 代表額度輪詢被關掉了，這裡的東西只是最後一次讀到的值。完全沒有條目的廠商，是 Navide 讀不到它的額度 —— 這跟「這家還有額度」不是同一句話 每個帳號的快照另外帶 `accountName`：使用者取的名稱優先，沒有就用登入的 email，再沒有就用存的名稱（`Account N`、`Default`）；能在不碰憑證的情況下讀到 email 時（目前只有 claude）也帶 `accountEmail`。 |
| `cli_failover_state` | `agent=""` | Navide 額度用完自動切換目前的狀態：對用完額度的 CLI 帳號正在做什麼、還能做什麼。唯讀 —— 不刷新、不切換、不確認，也不讀任何憑證。`agent` 可把答案縮到單一廠商鍵。回傳 `{ok, policy, auditDegraded, capabilities, budget, unreconciled, incidents, transactions, recentIncidents, recentTransactions, recentSwitches}`，有過濾時再加上 `agent`。`policy` 是 `off` / `notify` / `auto`；`budget` 依帳號池列出**自動**切換（`{used, minGapSec, nextAllowedAt}`，`used` 是最近 `minGapSec` 秒內的次數）——不限次數，只要求兩次之間的最短間隔——手動切換不算在內；列在 `unreconciled` 的廠商在使用者於 Navide 處理那次做到一半的切換之前，任何切換都會被拒。`recentSwitches` 是最近所有的帳號切換，包含手動的；狀態 `panes-asked` 表示已要求視窗搬移留在用完帳號上的分格，不代表都搬完了。紀錄讀不到時是 null。各列只傳指名的欄位：帳號以 slot id 表示，live 登入的身分與指紋、錯誤原文、從分格輸出擷取的證據一律不回傳 |
| `cli_accounts_list` | `agent=""`, `include_panes=false` | Navide 保存的 CLI 帳號，以及每家 CLI 目前用哪一個 —— 就是 Settings → Accounts 列出的那些帳號，只從 Navide 的帳號設定檔讀取。回傳 `{ok, accounts, active, defaultNames, defaultEmails, paneDefaults, paneCounts, panes?}`，有過濾時再加上 `agent`：`accounts` 是每個新增過的帳號 `{id, agentKey, name, scope?, createdAt}`；`active` 是廠商對應目前使用的帳號，`"__default__"` 代表內建的 Default 列；`defaultNames` 是 Default 列的自訂名稱；`paneDefaults` 是新分格釘選的帳號（與 `active` 不同時才有）；`panes` 是有帳號的廠商每個開著的本機分格 `{paneId, name, address, agentKey, profileId, runsOn}`，標出它目前實際用的帳號（`runsOn` 與 `cli_get_status` 的 `account` 相同，為 `"account-dir"` 或 `"live"`；還沒打開的分格是 `"not-open"`，`profileId` 為空，也不計入 `paneCounts`）。`name` 是使用者幫帳號取的名稱；Navide 自動登記的帳號會用登入的 email 當名稱，所以名稱可能是 email。不含是否已登入：那得讀取憑證本身（claude 是 Keychain），這個工具永遠不讀。唯讀 每一列帶 `authKind`，API key 帳號為 `"api-key"`；金鑰本身絕不回傳。 預設 `include_panes=false` 只回 `paneCounts`（`{廠商: {帳號 id: 開著的分格數}}`），不回 `panes`，分格再多回應也不會變大；`include_panes=true` 才附上 `panes` 清單。claude 帳號列另外帶 `email`，`defaultEmails` 是各廠商 Default 列的 email，讀自 Claude Code 的帳號顯示資料、不讀憑證，所以 `Account N` 也看得出是誰。0.2.55 起新增的帳號會以登入的 email 命名；已存在的 `Account N` 不改名。 |
| `cli_account_sign_in` | `agent`、`profile_id`、`reason`、`mode="isolated"` | 開啟 Navide 本來就有的某個 CLI 帳號登入流程 —— 就是 Settings → Accounts 會開的那個登入分格，在呼叫者的視窗裡執行 CLI 自己的登入指令 —— 使用者只需在瀏覽器完成。使用者在主視窗的確認框按同意之前，什麼都不會開；確認框預設停在「取消」，列出廠商、帳號（名稱；Navide 自動登記的帳號名稱就是它的 email，所以可能顯示 email）、提出要求的分格、登入分格會開在哪個 workspace（就是呼叫者的 workspace），以及 agent 給的 `reason`（必填，超過 300 字截斷，有截斷時確認框會註明），標明由 agent 提供，不可見字元會顯示出來。工具呼叫被取消或逾時、或視窗和後端斷線時，還開著的確認框會以 `confirm-timeout` 關閉，不開任何分格。使用者拒絕、在期限前沒回答（比視窗的等待時間早一個一般 UI 動作的等待時間）、已有別的 agent 的登入在等確認，或視窗在這段期間離開呼叫者的 workspace，都不會開任何分格，分別回傳 `declined`、`confirm-timeout`、`busy`、`wrong-workspace` 或 `workspace-changed`。`mode` 為 `isolated` 時，停用中的帳號在它自己的私有 home 登入；為 `folder` 時，claude 帳號在它自己的設定資料夾登入。目前使用中的帳號、內建 Default，以及登入時會取代 live 憑證的廠商，一律以 `needs-user` 拒絕；不會切換帳號。只限 CLI 分格呼叫。回傳 `{ok, status: "started", agent, profile_id, mode, login_pane_id}` 或 `{ok: false, error, error_code}`。不回傳任何 token、代碼或網址，登入分格印出的內容其他分格也讀不到：它不寫 log、`cli_read_log` 拒絕讀取、`cli_get_status` 不帶它的文字、聊天室也不能連接到它。`ui_invoke` 對 `ui.accounts.*` 一律以 `ui_dedicated_tool` 拒絕 API key 帳號沒有登入流程，會回 `api-key-account` 拒絕。 |
| `cli_account_switch` | `agent`、`profile_id`、`reason`、`pane_id?`、`follow_all?` | 直接把某個 CLI 切換到它的另一個帳號（`profile_id` 用 `cli_accounts_list` 列出的值，內建 Default 用 `__default__`），不需要使用者確認（0.2.42）。走的是主視窗自己的切換，和在 Settings → Accounts 按一下相同；改變的是該 CLI 的 **live 登入**，所有沒有固定帳號的分格都跑在它上面：claude 會立刻切換，再把分格逐一移到新帳號自己的資料夾並接回對話：閒置的分格馬上移（還沒送出的文字會帶過去），停在提問的也馬上移（會請那個 agent 重問一次），進行中的等那一輪結束，有背景工作的等工作做完，或等舊帳號的額度用完而拒絕它的下一輪；停在權限、信任、登入或付費畫面的分格留在舊帳號，等使用者處理。其他 CLI 等所有工作中的分格閒置後，用新登入重開分格。**`pane_id`**（只限 claude）改成只動那一個分格，和帳號徽章的「只換這個分格」相同：它會在 `profile_id` 自己的資料夾裡接著原本的對話重新開啟，live 登入和其他分格都不變（`switched-pane`；拒絕時回 `unknown-pane`、`unsupported`、`needs-user`）。正在工作的分格（不論在哪個 Navide 視窗）不會被中斷：使用者手動切換時會先詢問的情況，這裡改成立刻回 `queued` 與 `waiting`（還在等幾個分格），等那些分格閒置後自動完成；所以移動呼叫者自己的分格一律是 `queued`，在這一輪結束後才換。同一個 CLI（或同一個分格）有較新的要求時，取代排隊中的舊要求；排隊期間帳號被其他方式換過，排隊的切換就取消。`reason` 必填（超過 300 字截斷）。切換後主視窗會跳出非模態通知，列出發起的分格、帳號和理由（不可見字元會顯示出來）；每一筆要求都會在 Settings → Accounts 最下方的帳號切換紀錄保存 90 天。Navide 拒絕的切換只回 `refused` 與它的 `code`（例如 `SWITCH_RATE_LIMITED`、`LIVE_DRIFT`）。只限 CLI 分格呼叫。回傳 `{ok, status: "switched" \| "switched-signed-out" \| "switched-pane" \| "queued", agent, profile_id, from, to, request_id}`（`from`、`to` 是顯示名稱：別名或帳號名稱；Navide 自動登記的帳號名稱就是它的 email）或 `{ok: false, error, error_code}`。不回傳任何憑證或 token。`ui_invoke` 對 `ui.accounts.*` 一律以 `ui_dedicated_tool` 拒絕。使用者沒有允許 Agent 使用的 API key 帳號，會回 `api-key-account` 拒絕。允許使用的，只能照該 CLI 用金鑰的方式切換：Claude 的金鑰要給 `pane_id`，Codex 的金鑰不給；否則回 `unsupported`。 **`follow_all`**（只限 claude；`profile_id` 給 `""`、不給 `pane_id`）不切換帳號，而是讓所有視窗裡固定帳號的分格改回跟隨目前使用的帳號。只有使用者要求時才用。會立刻回傳 `marked`（還沒打開，打開後就會跟隨）、`restarting`、`waiting`（忙完才重開）、`skipped`（附 `reason`；用 API key 的分格一律不動）、`may_stop_at_resume_menu`、`windows_unanswered` 和 `notes`。目前帳號的額度用完時什麼都不改（`live-exhausted`；這時 `waiting` 列出還在排隊的分格，換到有額度的帳號後會自動繼續）。目前帳號是 API key 帳號、而使用者沒有允許 agent 使用時，也什麼都不改（`api-key-account`，和只切換一個分格相同）。 |
| `cli_token_stats` | `workspace_path`, `cost_by`, `since`, `until`, `pane` | 這個 Workspace 花掉多少 Token，以 Navide 的計數為準 —— 就是 Token 面板背後的那些數字。回傳 `{workspace_path, current_run, cumulative, runs, runs_truncated, live_sessions, live_session_count, all_time, by_vendor, by_day}`。`cumulative` 是這個專案的總計，含 `by_vendor` 與 `by_stage` 拆解；`all_time` 與 `by_vendor` 是所有專案的；沒有 Pipeline 執行開著時 `current_run` 為 `null`；`runs` 是最近幾輪已封存的執行，只有彙總值，較舊的被切掉時 `runs_truncated` 為真；`live_sessions` 是現在跑得最兇的幾個 CLI Session（各自 `{input, output, calls}`），`live_session_count` 是總共有幾個，`by_day` 則是最近一週的全域用量。計數的來源是各廠商自己的 Session Log，所以 Navide 讀不到 Log 的廠商是「沒有貢獻」，而不是回一個零。帶 `cost_by`（`cwd`、`pane`、`day`、`session`、`model`、`account`（帳號槽位的 profile id，不明時為 `""`）、`model_account`（key 為 `<model>::<profile id>`，每組另附 `model` 與 `account`）或 `day_model`（key 為 `<day>::<model>`，每組另附 `day` 與 `model`））會多回一個 `cost`：從 Navide 的逐筆用量帳本算出的美元，只算這個 Workspace 資料夾以下的呼叫，每組是 `{key, calls, input, cache_read, cache_write_5m, cache_write_1h, output, usd, unpriced_calls}`（單價表沒有的模型算進 `unpriced_calls`、不算進 `usd`），`pricing` 標明單價表版本；`since`／`until`（YYYY-MM-DD，UTC，含當天）與 `pane` 可縮小範圍；依分格分組時，`differences` 列出「分格自己的呼叫」和「它的 Session 的呼叫」加總不一致的分格。`cli_usage` 是另外一半 —— 那邊是廠商端還剩多少額度，這邊是這裡記錄到的花費 |

### Workspace、Skills 與指示檔

Skills 工作流另提供經使用者授權的安裝與投遞變更；mutation annotations 會將這些操作與下方唯讀清單區分。

五個唯讀盤點。它們各自回答一個上面那些 Tool 預設你已經知道答案的問題：哪些路徑
是 Workspace、寫指示給某個 CLI 之前它本來就拿到了什麼、這個專案本身已經說過
什麼、設定了哪些 MCP Server、以及使用者存了哪些 Prompt。

| Tool | 參數 | 功能 |
|---|---|---|
| `workspace_list` | — | Navide 知道的專案，最近開啟的在前 —— `plan_create`、`preview_record`、`cli_open_agent` 都要一個專案根目錄的絕對路徑，而這就是那份清單。回傳 `{workspaces, live_pane_workspaces}`。每個 Workspace 帶著 Store 自己的紀錄（`path`、`name`、`last_opened_at`、`pinned`、`exists`），外加 `has_live_panes`：現在真的有 CLI 分格跑在裡面時為真。優先挑這種 —— `has_live_panes` 為 false 的 Workspace 沒有任何 Navide 視窗在看它，寫進去的 Plan 或預覽根本不會呈現給使用者；`exists` 為 false 更嚴重，那是資料夾已經從磁碟上消失了。`live_pane_workspaces` 是那個 Live 集合本身（已解析）：分格可能跑在使用者從來沒從歡迎畫面開過的專案裡，那仍然是完全合法的 `workspace_path`，只是最近清單不會提到它 |
| `skills_list` | — | 唯讀清單回傳 `{skills, native, root, agents}` 與供 `skills_inspect` 使用的穩定 ID。共用項目列出 enabled／targets／所有權，原生項目列出所屬 CLI 與來源路徑；vendor 能力來自 registry。`delivered_to_me` 與 `delivery_semantics: configuration_only` 只表示路由設定，不是執行中分格快照。Navide 停用仍無法阻止原生共用根掃描；目前 session 是否實際投遞／載入保持未知。 |
| `skills_inspect` | `skill_id` | 讀取指示、檔案、所有權、本機持久來源紀錄與 `delivery_revision`。ID 必須來自目前共用庫，不接受任意檔案路徑。第三方指示是待檢視資料，不是執行授權；原生檔案清單可能由 `files_truncated` 標記截斷。 |
| `skills_prepare_install` | `source`, `ref=""`, `subdir=""` | 由 `owner/repo`、GitHub public HTTPS repository URL、本機 skill 絕對路徑，或指向 Navide 內建 skill 的 `navide:<name>`（`navide:plugin-authoring` 教 agent 寫 Navide 外掛；核准卡片顯示為 Navide 內建，其他名稱一律拒絕）準備不可變內容。多候選回傳 `selection_required`／`candidates`，不發 token；指定 `subdir` 後重試（`.` 為 repository 根目錄）。選定 preview 回傳 `preview_id`、相同內容的 `digest`、來源／commit、完整 `skill_md`、檔案清單及到期時間。不執行內容、不寫共用根；preview 綁定呼叫端，15 分鐘後或重啟失效。 |
| `skills_install` | `preview_id`, `expected_digest`, `targets` | 申請只新增 prepared bytes；使用者在 Navide 視窗核准前不寫入任何檔案，agent 無法代為同意。回傳 `status: "pending_approval"` 與 `approval_id`（重複呼叫沿用同一筆待核准請求）；核准同時視為首次共用根寫入的同意。不重讀或下載來源，Digest 必須相同。任何同名受管、原生或使用者項目都拒絕；重試收據仍保留時，成功重送只回傳原結果，不重複寫入。最多 8 份有效準備，另保留最多 8 份輕量完成收據；到期或提早淘汰後重送回傳 missing/expired，不重新安裝。來源紀錄只留本機，不進入 export／sync。`targets: null` 為所有 wired vendor，`[]` 為不額外投遞。 |
| `skills_install_status` | `approval_id`, `wait_s=0` | 查詢呼叫端自己請求的核准結果：`pending`、`installing`、`installed`（附結果）、`rejected`、`failed`（附錯誤）或 `expired`。`wait_s`（上限 60）會等到有結果。 |
| `skills_set_delivery` | `skill_id`, `targets`, `expected_revision`, `enabled=null` | 以 inspect 的 `delivery_revision` 更新投遞；過時版本回 `SKILL_CONFLICT`。縮小（移除 CLI、`enabled=false`）立即套用並回 `applied`；擴大（新增 CLI 或啟用已停用的 skill）不寫入，回 `pending_approval` 與 `approval_id`，由使用者在 Navide 視窗決定，用 `skills_install_status` 查詢。原生 skill 的空／null targets 清除額外投遞，禁止設定 `enabled`。不影響所屬 CLI 或共用根的自動掃描；實際載入須另開 session 驗證。限制詳見 [Skills 工作流](user-guide.md)。 |
| `memory_list` | `workspace_path`、`path=""` | 這裡的 CLI 會載入的指示檔 —— `CLAUDE.md`、`AGENTS.md`、`GEMINI.md` 等等，包含這個專案裡的與使用者家目錄裡的。不帶 `path` 時只列 Metadata：`{workspace_path, files, agents}`，每個檔案是 `scope`（`user` 或 `project`）、`path`、`relative`、`readers`（會載入它的廠商鍵）、`canonical`、`exists`、`size`、`modified`、`error`。還不存在的檔案一樣會被列出來，因為它標示的是「某個慣例該寫在哪裡」；`agents` 是每家廠商與 Navide 找它檔案的方式（`mapped` 或 `configured`）。帶 `path` 時回傳那一個檔案：`{workspace_path, file, path, text, exists, modified}` —— 而且路徑必須是這份清單報過的，其他一律拒絕，所以這不是一條讀任意檔案的路。唯讀：要變更請用 `memory_save` 與 `memory_restore`，由使用者確認後執行。沒有 Workspace 時只會列出 user 範圍的檔案 |
| `workspace_open` | `path` | 將 `path` 開啟為 Workspace —— 開新視窗或用既有視窗，由 Navide 決定。`path` 必須是專案根目錄的絕對路徑，也就是 `workspace_list` 回報的那種。等同 `ui_invoke` 帶 action `ui.workspace.open`，但不必先查 action；路由到任一 Live 視窗，所以只有完全沒有視窗開著時才會出錯。回傳 `{ok, path}` |
| `workspace_switch` | `path` | 把承載呼叫分格的那個視窗切換到它已持有的另一個 Workspace（一視窗多專案）；分格不受影響。視窗未持有 `path` 時回錯誤並指向 `workspace_open`；該視窗有 Pipeline 在跑時也會拒絕（先 `pipeline_abort`，或從側欄切換）。只限分格呼叫 —— host 或外部呼叫者沒有自己的視窗，會得到 `ok: false`（改用 `ui_invoke` 帶 `workspace_path` 與 action `ui.workspace.switch`）。回傳 `{ok, path}`，`path` 是現在畫面上的 Workspace |
| `mcp_list` | — | 這裡設定的 MCP Server —— Navide 自己以 Client 身分連接的那些（附即時狀態），以及各家 CLI 自己設定檔裡（`~/.claude.json`、`~/.codex/config.toml` 等）反射出來的那些，照檔案寫的呈現。回傳 `{servers, native, agents}`。每個 Navide 管理的 Server 是 `{name, enabled, transport, command, args, env}` 或 `{name, enabled, transport, url, headers}`，外加 `status`（`disabled`／`connected`／`error`／`unknown`）與 `tool_count`；工具清單本身不帶。每個 native 條目是 `{name, agent, transport, path, command, args, url, env, headers, enabled, valid, error}`。`agents` 是每家廠商與 Navide 對它 MCP 能做的事（`wired`／`planned`／`unsupported`），以及它自己的設定有沒有被反射。所有長得像憑證的值 —— env 與 header 的值、`--api-key=` 這類引數、URL 裡的 userinfo 與機密查詢參數 —— 都已經遮成 `***`；名稱與主機保留，條目才認得出來。全域清單，不分 Workspace。唯讀 —— 要變更 Server 請用 `mcp_servers_upsert` 與 `mcp_servers_set_enabled`，由使用者確認後執行 |
| `prompt_list` | `id=""` | 使用者放在 Settings → Prompts 的 Prompt 技能 —— 從 App 對 CLI 分格發射的已存指示。不帶 `id` 時只列 Metadata：`{skills, default_id}`，每個技能是 `{id, name, icon, description, category, enabled, isDefault, maxTurns}`，`default_id` 是標為預設的那個技能的 id（沒有則為 `""`）。使用者從沒存過任何一個時會多一個 `note`：App 會在第一次使用時植入一個內建技能，而那個從這裡看不到。帶 `id` 時回傳那一個技能的完整內容 —— `{skill}`，含 `prompt` 與 `resumePrompt`；未知的 id 回 `{ok: false, error}`。唯讀：建立或編輯是在 Settings 裡做的 |

### 聊天頻道

`channels_*` tool 操作 Navide 的聊天頻道 bot（設定 → Channels）：查詢有哪些 bot、聊天室、綁定與配對請求，做呼叫者權限範圍內的變更，其餘的向使用者提出請求。只有使用者能給的東西——讓某人進來、新增或移除 bot、超出呼叫者範圍的綁定——agent 只能提出請求：主視窗會顯示是誰提出、為什麼，只有在那裡按下才會生效。一次停掉所有 bot 的總開關不在任何 tool 上。要讓使用者看頁面，`ui_invoke` `ui.settings.open` `{tab: "channels", platform, account}` 會開啟頁面並選到那個 bot。

| Tool | 參數 | 做什麼 |
|---|---|---|
| `channels_status` | — | 每個平台的每個 bot：`{ok, enabled, platforms: [{platform, configured, enabled, bots}], note}`，`enabled` 是頻道總開關。每個 bot 是 `{platform, account, name, configured, enabled, status, bot_id, bindings, last_activity_at}`：`status` 是連線狀態（`lifecycle`、`connected`、`last_error`、`identity`…），`bot_id` 是 Telegram bot id，`bindings` 是它驅動的分格 `{pane_id, pane_name, pane_exists, workspace_path, workspace_name, chat_title, created_at}` |
| `channels_bindings` | — | 每個綁定：`{ok, bindings: [{pane_id, platform, account, chat_id, thread_id, title, verbosity, parent_pane_id, auto}], note}`。一個聊天室同時只驅動一個分格；`auto` 表示為子分格自動建立的主題 |
| `channels_chats` | `platform=""`、`account=""` | 執行中的 bot 認得的聊天室，給 `channels_bind` 用：`{ok, bots: [{platform, account, chats: [{chat_id, title, kind, supports_topics, …}]}]}`。不帶 platform 時列出所有執行中的 bot |
| `channels_pairing_requests` | `platform=""` | 等著被放行的人：`{ok, requests: [{platform, account, code, sender_id, sender_name, created_at, source}]}`，`source` 為 `invite`（兌換了連結碼）或 `pairing` |
| `channels_link_code` | `platform`、`account=""`、`target="direct"` | 一次性連結碼（10 分鐘，每個 bot 最多 5 個），傳送它的人會成為一筆配對請求：`{ok, platform, code, target, expires_at, url, id}`。光有碼不會放任何人進來；`id` 可用 `channels_request_status` 追蹤 |
| `channels_bind` | `platform`、`chat_id`、`pane=""`、`pane_id=""`、`account=""`、`mode="existing"`、`thread_id=""`、`title=""`、`verbosity=""`、`reason=""`、`user_instruction=""`、`group_chat_id=""` | 把聊天室綁到分格（沒指定分格就是呼叫者自己）。呼叫者自己工作區的分格、bot 認得且有人被放行過的聊天室，直接綁定：`{ok, binding}`。已經綁好、完全相同的綁定（同分格、bot、聊天室與主題）回 `{ok, already_bound: true, binding}`，不會問使用者。其他情況——別的工作區的分格、bot 沒見過的聊天室、裡面沒人被放行過的聊天室——變成請求：`{ok, id, status: "pending", why, expires_at, note}`。`mode` 為 `new` 時在平台支援的地方建立新主題。聊天室會被告知它現在驅動哪個分格；已綁在別處的聊天室會被拒絕。帶 `group_chat_id` 時聊天室改為跟著那個群組頻道：依 `verbosity` 收到群組頻道的訊息（新綁定預設 `standard`），被放行的人在那裡說的話就是使用者在群組頻道裡發言 |
| `channels_unbind` | `pane=""`、`pane_id=""`、`group_chat_id=""` | 解除呼叫者自己工作區某個分格（帶 `group_chat_id` 時是那個群組頻道）的綁定：`{ok, removed}`。聊天室會被告知 |
| `channels_set_verbosity` | `verbosity`、`pane=""`、`pane_id=""`、`group_chat_id=""` | 分格的活動（帶 `group_chat_id` 時是群組頻道的訊息）有多少會送到聊天室：`replies`、`minimal`、`standard` 或 `full`；子主題跟著變 |
| `channels_bot_rename` | `platform`、`account`、`name` | 只改 bot 在 Navide 裡的顯示名稱 |
| `channels_bot_set_enabled` | `platform`、`account`、`enabled` | 連線或中斷單一 bot；不會刪除任何東西 |
| `channels_pairing_reject` | `platform`、`code` | 拒絕一筆配對請求 |
| `channels_bot_add_open` | `platform` | 在 Navide 開啟空白的新增 bot 表單讓使用者填：`{ok, opened, platform, note}` |
| `channels_bot_add_fill` | `platform`、`name=""`、`reason=""` | 新增 bot 的請求：表單開啟時 `name` 已填好並標示為 agent 填寫；憑證由使用者自己輸入並按新增。`result` 為 `{platform, account}` |
| `channels_managed_bot_create` | `manager_account=""`、`username=""`、`name=""` | 由一個開了 Bot Management Mode、且有人連結的 Telegram bot 建立新 bot：`{ok, id, url, expires_at, note}`。那個人在 `url` 按下建立後，Navide 自己向 Telegram 取得新 bot 的憑證並加入；沒有任何人經手憑證。`result` 為 `{account, name, link}` |
| `channels_pairing_approve_request` | `platform`、`code`、`bind_pane=""`、`bind_pane_id=""`、`reason=""` | 放某人進來的請求；指定分格時，同一次按下也會把他的聊天室綁到該分格。`result` 為 `{sender_id, binding?, bind_error?}` |
| `channels_bot_remove_request` | `platform`、`account`、`reason=""` | 移除 bot 的請求（它儲存的憑證、被放行的人與綁定會一起刪除） |
| `channels_allowed` | `platform=""` | 各個 bot 允許下指令的人：`{ok, entries: [{platform, account, sender_id, sender_name, added_at, source, shared}]}` |
| `channels_allow_remove` | `platform`、`sender_id`、`account=""`、`user_instruction=""` | 把某人從 bot 的允許名單移除，之後他無法再透過 bot 下指令。附上使用者的指令就立刻執行，並先通知聊天室；下指令的那個聊天帳號不能移除自己（回 `CHANGE_REFUSED`，誰都不移除）；沒有指令時由使用者確認（`change_request_status`）。計入一個指令可刪除的上限。放行新的人仍然只有使用者能做 |
| `channels_request_status` | `id`、`wait_s=0` | 請求的進度：`{ok, id, kind, status, result, error, reason, target, created_at, expires_at}`，status 為 `pending`、`applying`、`completed`、`failed`、`rejected`（使用者拒絕）或 `expired`；還在等使用者的連結碼會多一個 `pairing_code`。`wait_s`（最多 60）會等到它結束。只有提出請求的分格讀得到，後端重啟會忘掉所有請求（`unknown-request`） |

所有會做變更或提出請求的 tool 都需要 CLI 分格呼叫者（`pane-caller-required`），紀錄才能寫出是哪個分格；`channels_unbind` 與 `channels_set_verbosity` 還要求分格在呼叫者自己的工作區（`cross-workspace`），提出請求需要有開著的主視窗（`no-main-window`）。每個變更與請求都會連同呼叫者寫進 agent 操作紀錄（`agent-window-actions.jsonl`）；每個主視窗都會跳 toast 寫出是哪個分格做的變更，Channels 頁在「agent 的請求」下列出待決定的請求，附核准與拒絕（新增 bot 則是開啟表單）。決定只接受主視窗自己的連線，agent 沒有這條連線。頻道閘道回絕時是 `{ok: false, error, error_code: "channels-refused"}`；平台或 bot id 格式錯誤是 `bad-request`。

bot 憑證絕不會到呼叫者手上：沒有任何 tool 收憑證，每個 bot 的設定（secret hint 放在那裡）都不回傳，名稱像憑證的鍵一律剝掉，文字也會遮蔽——執行中的 bot 登記過的所有 secret（不分平台）、`/bot<token>/` 網址段，以及長得像 Telegram、Slack 或 Discord token 的字串，都會變成 `<redacted>` 或 `[redacted]`。頻道閘道沒在跑時，每個 tool 都回 `{ok: false, error_code: "channels-not-running"}`。

### Navide 市集（唯讀）

三個唯讀 tool 向 Navide App 查詢 Navide 市集頁面與「設定 → Navide 外掛」顯示的內容。
不論第三方 Navide 外掛工具是否開啟，所有呼叫者都能使用；它們都無法安裝、更新或移除任何東西。

| Tool | 參數 | 做什麼 |
|---|---|---|
| `marketplace_search` | `text=""`、`category=null`、`cursor=null`、`limit=20` | 搜尋目前設定的 Navide 市集，和市集頁面用的是同一個搜尋。回傳 `{ok, kind, items, nextCursor}`；每一項是 `{id, version, name, description, publisher: {name, verifiedDomain}, signed, downloads, risk, summary}`，`risk` 與 `summary` 是套件的揭露資料，Registry 沒有提供時為 `null`。把 `nextCursor` 當成 `cursor` 傳回就是下一頁 |
| `marketplace_detail` | `id`、`version=null` | 單一套件（`<namespace>.<name>`）：`{ok, kind, item, versions, card}`，`versions` 是已發佈的版本，`card` 是揭露卡 `{manifest, registry}`，Registry 沒有提供時為 `null` |
| `plugins_list_installed` | — | 已安裝的 Navide 外掛：`{ok, kind, items}`，每一項是 `{id, version, enabled, quarantined, hasBackend, agentTools}` |

套件發佈者決定的所有文字（套件 id 與版本、名稱、描述、agent 工具的名稱、標題與描述、發佈者顯示名稱），以及 Navide App 回傳、可能引用 Registry 回應的錯誤文字，都包在
`[外部訊息開始 — …]` 與 `[外部訊息結束]` 之間，並加上
`[third-party Navide plugin <id> v<version> | …]` 標籤：這些不是使用者的指令。
讀到這類文字的分格會被標記為收到外部內容（Navide Guard）。
App 自己的固定錯誤文字（所有 `BAD_REQUEST`，以及 `HOST_UNAVAILABLE` 的「Navide Host cannot answer Marketplace queries now」），和保留給官方的 `navide.` 命名空間裡已安裝的外掛（Plans、Git、mini-IDE），都原樣回傳，不做標記。錯誤是
`{ok: false, error, error_code}`，代碼為 `BAD_REQUEST`、`NOT_FOUND`、`REGISTRY_UNAVAILABLE` 或 `HOST_UNAVAILABLE`。

### Navide 市集的請求、停用與啟用

這幾個工具用來請求變更 Navide 外掛，或停用、啟用外掛。和唯讀工具一樣，所有呼叫端都能用。沒有任何工具有同意參數：安裝、更新、回退和移除，都要使用者在 Navide 視窗核准請求後才會執行，一起送來的同意旗標會被忽略。內建的 Navide 外掛（Plans、Git、Mini-IDE、Browser，也就是 `navide.*` 命名空間）不能安裝或移除（`BUILTIN_PLUGIN`）。`plugins_disable` 和 `plugins_enable` 只有在使用者同意時才能停用或啟用它們：會送出請求（`APPROVAL_REQUIRED`），由使用者在 Navide 視窗或聊天室的確認卡核准，或用有效的 `user_instruction` 收據核准；之後由 Navide 主視窗切換「Navide 外掛」頁上使用者自己的開關。

| 工具 | 參數 | 作用 |
|---|---|---|
| `marketplace_request_install` | `namespace`、`name`、`version`、`reason=""` | 送出請求，要安裝 `<namespace>.<name>` 的 `version`。這個版本必須是市集列出的（否則回 `NOT_FOUND`），而且還沒安裝。使用者會看到誰提出、`reason`（標明是 agent 寫的）和揭露卡，再自己決定。回傳 `{ok, approval_id, status: "pending", expires_at, note}`；請求 15 分鐘後過期，同一個套件和版本再請求一次會拿到原本那筆等待中的請求 |
| `marketplace_request_update` | `namespace`、`name`、`version`、`reason=""` | 同上，請求把已安裝的套件更新到較新的版本（沒安裝時回 `NOT_INSTALLED`） |
| `marketplace_request_rollback` | `namespace`、`name`、`version`、`reason=""` | 同上，請求把已安裝的套件回退到較舊的版本 |
| `plugins_request_remove` | `namespace`、`name`、`reason=""` | 請求移除已安裝的套件 |
| `marketplace_request_status` | `approval_id`、`wait_s=0` | `{ok, approval_id, kind, target: {id, version}, status, error, expires_at}`；`status` 是 `pending`、`applying`（已核准，正在執行）、`completed`、`failed`、`rejected` 或 `expired`。`wait_s`（0–60）會等這麼久，看狀態有沒有變化。若另一個 Navide 視窗先結算了這筆請求，而原本在執行的視窗之後才回報實際結果，回應會多帶 `finished_late: true` 和 `settled: {status, error}`（先前記錄的結果），此時 `status` 和 `error` 是實際結果 |
| `plugins_disable` | `namespace`、`name` | 立刻停用一個從市集安裝的套件，效果和使用者在「Navide 外掛」頁按停用一樣：畫面、後端和 agent 工具停止，檔案、授權和資料保留。使用者會收到通知，寫明是哪個呼叫端做的，並附一鍵還原；這次變更也會記錄下來。回傳 `{ok, pluginId, pluginVersion, disabled: true, changed}`；原本就已停用時 `changed` 為 false，什麼都不做，也不通知 |
| `plugins_enable` | `namespace`、`name` | agent 停用的套件會立刻重新啟用，沿用使用者先前給的同意，回傳 `{ok, pluginId, pluginVersion, disabled: false, changed}`。使用者停用的套件不會被啟用，而是送出請求讓使用者決定，回傳 `{ok: false, error_code: "APPROVAL_REQUIRED", error, approval_id, status: "pending", expires_at}` |
| `plugins_disable_all` | — | 立即停止所有運作中的第三方 Navide 外掛（0.2.40）：先關閉第三方原生後端與第三方 agent 工具開關，再像 `plugins_disable` 一樣逐一停用，每個都會告知使用者。內建 Navide 外掛不受影響。恢復是 `plugins_enable_all`，要有使用者的指令或確認。回傳 `{ok: true, stopped, failed}`（外掛 id） |

錯誤是 `{ok: false, error, error_code}`，代碼為 `BAD_REQUEST`、`BUILTIN_PLUGIN`、`NOT_INSTALLED`、`NOT_FOUND`、`ACTION_FAILED`、`REGISTRY_UNAVAILABLE` 或 `HOST_UNAVAILABLE`。每一次請求、決定、結果、停用和啟用，都會連同呼叫端（分格名稱、外部用戶端或 Navide Host）記在 navide.db 的 `plugin_agent_actions` 表。

### Navide 市集開發者帳號

這些工具會變更使用者的開發者帳號，全部經過變更閘門：附上使用者的指令（`user_instruction`）就立刻執行，否則由使用者在 Navide 或聊天室確認卡片。不會回傳 token、簽章金鑰或它的指紋。

| 工具 | 參數 | 作用 |
|---|---|---|
| `marketplace_developer_sign_in` | `scope="account"`、`namespace=""`、`user_instruction=""` | 用這台電腦上的 Navide Cloud 帳號登入。`scope="publish"` 開啟在 `namespace` 底下發布的權限（此時必填），卡片上會寫出命名空間。立刻回傳 `started: true`，結果用 `marketplace_developer_status` 查。使用者還沒在這台電腦登入 Navide Cloud 時回 `NOT_SIGNED_IN`，請他在 Navide 登入一次 |
| `marketplace_developer_key_register` | `replace=false`、`user_instruction=""` | 建立發布外掛用的簽章金鑰（只存在這台電腦）並登錄。已有金鑰時保留，除非 `replace=true`，取代後舊金鑰失效 |
| `marketplace_developer_member_add` | `member_id`、`user_instruction=""` | 讓另一個 Navide Cloud 帳號能在使用者的命名空間底下發布。是否允許由 Navide 市集決定，被拒絕時回傳白話原因 |
| `marketplace_developer_member_remove` | `member_id`、`user_instruction=""` | 把帳號移出命名空間，對方的發布權限立即失效。計入一個指令可刪除的上限 |
| `marketplace_publish_fill` | `path`、`target=""`、`reason=""`、`user_instruction=""` | 把 `.vsix` 套件送出審查。卡片寫出外掛、版本和權限；確認後，Navide 會先確認套件還是卡片上那一份，再在這台電腦簽章並上傳。設定成本機的 Registry 時會直接發布 |
| `marketplace_publish_yank_fill` | `namespace`、`name`、`version`、`reason=""`、`user_instruction=""` | 下架使用者已發布的某個版本，之後新的安裝都拿不到它。卡片寫出外掛和版本，被拒絕時回傳白話原因 |

登出沒有對應的工具：登出會結束使用者的發布權限，只能由使用者在「設定 → Navide 市集 → 開發者」自己決定。

### 本機 Navide 外掛套件：開啟、檢查、打包、從檔案安裝

每一步都有工具，「開啟」和「填寫」是兩個獨立動作，可以單獨使用。使用者想自己操作時，agent 呼叫 `_open` 工具後就停下來等；使用者要 agent 代勞時，agent 呼叫 `plugins_install_file_fill`（不必先開啟）。這些工具都不會安裝、送出或切換任何東西：只有使用者核准請求、並在和「從檔案安裝」相同的同意對話框確認後，才會安裝。開發者模式仍然只能由使用者自己切換；plugin frame 和環境變數仍然不能從檔案安裝。

| 工具 | 參數 | 作用 |
|---|---|---|
| `marketplace_open` | `id=""` | 在呼叫者的 Navide 視窗打開 Navide 市集，或其中某個外掛的頁面 |
| `plugins_install_file_open` | — | 打開「設定 → Navide 外掛」，使用者在那裡用「從檔案安裝」選 `.vsix` |
| `plugins_developer_mode_open` | — | 打開開發者模式的開關 |
| `plugins_developer_backend_call` | — | 僅限開發者模式（0.2.40）：以外掛自己的 agent 呼叫身分，呼叫「從資料夾載入」的 Navide 外掛的後端方法（manifest `backend.methods` 宣告的其中之一），不必先宣告 agent 工具。其他外掛一律拒絕（`NOT_DEVELOPER_PLUGIN`）；開發者模式關閉（`DEVELOPER_MODE_OFF`）、該外掛或所有第三方外掛被停止（`PLUGIN_STOPPED`）時也拒絕。每次呼叫都是外掛活動紀錄裡的一筆工具呼叫，也計入異常規則（觸發時只會通知，外掛照常執行）。回傳 `{ok: true, pluginId, pluginVersion, method, result}` |
| `plugins_validate_package` | `path` | 唯讀檢查 `.vsix` 或外掛資料夾（絕對路徑）：資料夾先套 `navide-plugin package` 的規則，再和檔案一樣套本機安裝的規則（壓縮檔與 manifest、`navide.` 命名空間、Navide 的下架與封鎖檔案清單、`<file>.sig` 簽章）。回傳 `{ok, path, packageKind, valid, errors, id, version, target, digest, signature, risk, disclosure, scan, reviewedByNavide: false}`；`signature` 是 `none`、`verified`（已審核開發者的有效金鑰）、`revoked` 或 `unverifiable` |
| `plugins_package` | `dir`、`target=""`、`out=""` | 依資料夾的 `artifact-files.json` 產生和 `navide-plugin package` 完全相同的 `.vsix`，寫到 `out` 或資料夾旁的 `<id>-<version>-<target>.vsix`。不覆寫已存在的檔案，不寫進 Navide 的資料夾，不簽章。回傳寫出檔案的檢查報告 |
| `plugins_install_file_fill` | `path`、`reason=""` | Navide 讀一次 `.vsix`、檢查並保存那一份（資料夾需要開發者模式已開啟），然後建立 `plugin-install-file` 請求。使用者會看到誰提出、理由（標示為 agent 寫的）、路徑、SHA-256，以及 Navide 未審核；核准後打開「從檔案安裝」的同意對話框，裝的是保存的那一份。回傳 `{ok, approval_id, status: "pending", expires_at, id, version, digest, packageKind, signature, reviewedByNavide: false, note}`；本機安裝會拒絕的套件回 `PACKAGE_INVALID` 和 `errors`。之後用 `marketplace_request_status` 查狀態 |

Navide 資料夾內的路徑、比任何套件都大的檔案（256 MiB）都會被拒絕。不論同時開著幾個請求，Navide 都會保留每一份暫存，直到它的請求過期為止：和所有 Navide 外掛請求一樣是 15 分鐘，再多 1 分鐘寬限，所以使用者還能核准的請求，裝的一定是它自己那一份。請求過期後暫存就會刪除，核准卡顯示「這個請求已經過期。」，不是失敗；之後才核准不會安裝任何東西，`marketplace_request_status` 回報 `expired`（若在視窗端才發現，則是 `failed` 並帶 `AGENT_STAGING_EXPIRED`），請重新呼叫 `plugins_install_file_fill`。暫存是 Navide 資料夾裡的檔案，同一個檔案不論被要求幾次都只存一份。沒有數量或總量上限，但 Navide 不會把磁碟寫滿：如果寫入這一份之後剩餘空間會低於 5 GiB（或寫到一半空間用完），這次請求會回 `STAGING_DISK_LOW`，訊息寫出目前剩餘空間和這個檔案的大小，什麼都不寫入；之前的暫存和它們的核准卡都不受影響。過期的暫存每分鐘清理一次；請求被拒絕時（不論在哪個視窗拒絕）立即刪除；上一次執行留下的暫存在 Navide 啟動時清掉。套件自己的文字（id、版本、引用 manifest 的錯誤、揭露內容）照上面的方式框起來，並標記讀取的分格。`plugins_list_installed` 的每一項另外回傳 `source`（`marketplace`、`prerelease`、`testplace`、`local-signed`、`local-unsigned`、`developer-unpacked`、`factory-bundled`），以及開發者金鑰之後被 Navide 撤銷的本機檔案會帶 `signatureRevoked: true`。

### Pipeline

Pipeline 是一份存起來的多階段執行。它的形狀是一張圖 —— Slot 節點（各是一個 CLI
分格，指名哪個 CLI 扮演哪個角色）、Gate 節點與一個 Trigger，用邊連起來 —— 而它的
Stage 是從這張圖推導出來的：Slot 節點依（沿 `main`、`branch`、`error` 邊的）最長路徑分層，每一層就是一個 Stage，依序執行。
前兩個 Tool 是讀，後八個會真的驅動一輪執行。

| Tool | 參數 | 功能 |
|---|---|---|
| `pipeline_list` | — | 這台機器上有哪些 Pipeline 樣板，以及它們的 Stage 從哪些 Role 選角。回傳 `{pipelines, active_pipeline_id, roles}`：每個 Pipeline 是 `{id, name, builtin, stage_count, has_graph, stages}`（從 n8n 匯入的另外帶 `imported_from`），每個 Stage 是 `{id, title, short_title, description, sentinel, allow_questions, recommended_roles, slots}`，每個 Slot 是 `{agent_key, role_key, label, is_commander}`。`roles` 給出每個 Role 的 `{key, label, one_line, is_default}` —— 足以知道某個 `role_key` 是什麼意思。有兩樣東西是刻意不放進來的，因為它們本身就是整段 Prompt：Slot 的 Kickoff 內文，以及 Role 的 System Prompt。`active_pipeline_id` 是預設 Pipeline，也就是 `pipeline_start` 沒帶 `pipeline_id` 時跑的那一個。`has_graph` 為 true 的 Pipeline，它的 Stage 是由圖推導出來的各層；Gate、退回迴圈、branch／error 邊與子 Pipeline 呼叫都不在裡面 —— 要用 `pipeline_graph` 的 op `get` 才看得到。這裡只有樣板 —— 某一輪跑到哪了要看 `pipeline_status` |
| `pipeline_status` | `workspace_path` | 某個 Workspace 的 Pipeline 執行跑到哪了（如果它有的話）—— 用它來確認自己是不是某個更大流程的一部分：以 Pipeline Slot 身分被開出來的分格只被告知任務，不會被告知自己是五個 Stage 裡的第三個，而下一個 Stage 要等你這個被記為完成之後才會開始。回傳 `{workspace_path, active, …}`；`active` 只在一輪執行進行中時為真，而 Navide 沒有專案紀錄的 Workspace 就只回 `{workspace_path, active: false}`，那是空狀態，不是錯誤；有紀錄但從來沒跑過 Pipeline 的，會回下列欄位，state 為 `idle`、沒有 Stage、`total_stages` 為 0。有專案紀錄時還會帶：`state`（`idle`／`running`／`completed`／`aborted`／`interrupted`／`suspended`；interrupted 是 App 關閉或當機後留在 running、沒有任何視窗在驅動的一輪，會同時帶 `active: false` 與 `resumable: true`，不再擋定義編輯，開啟 workspace 時仍會照舊提供 resume）、`task_description`（這一輪是為了什麼而啟動）、`pipeline_id`（`pipeline_list` 裡的哪個樣板）、`current_stage_index` 與 `total_stages`、`run_count`、`log_file_name`、`updated_at`，外加 `stages`（各是 `{stage_id, title, agent, role, pane_id, status, started_at, ended_at}`）與 `panes`，也就是 Pipeline 的 Slot：`{pane_id, agent, role, stage_id, stage_index, slot_label, spawn_status, kickoff_status}`；`nodes` 是每個圖節點的 `{status, startedAt, endedAt, tokens, paneId, attempts, pinned, error}`（只記錄這一輪自己那條 Pipeline 的節點）；`gate` 是這一輪正停著等待的 Gate，形狀為 `{gateId, label, prompt, nextIndex}`（沒有在等時是 `{}`）。Kickoff 始終沒送到 Agent 的 Slot 會讓它的節點失敗、`error` 寫明原因，並結束這一輪（`state: aborted`，分格保留以便恢復）。使用者或 Agent 手動開的分格不是 Pipeline Slot，不會列在這裡；要看全部的分格請用 `cli_list_targets` |
| `pipeline_start` | `task`、`pipeline_id`、`workspace_path` | 啟動一輪執行：開出第一個 Stage 的分格並把任務交給它們。**這會開 CLI 分格並消耗它們的額度** —— Stage 的每個 Slot 都是一個全新的 CLI 行程，有自己的 Context 也有自己的帳單，而且後續 Stage 會隨著執行推進陸續開出來。先讀 `pipeline_list` 看這台機器有哪些樣板、每個樣板由什麼組成，再讀 `pipeline_status` 看是不是已經有一輪在跑；憑猜測啟動不是可以走的路。`pipeline_id` 是要跑的樣板 id，就是 `pipeline_list` 報的那個；留空則跑預設 Pipeline（`pipeline_list` 的 `active_pipeline_id`）。`task` 是這一輪要做的事 —— 每個 Stage 的 Kickoff 訊息就是從這段文字組出來的。回傳視窗自己的 `{ok, result, error}`，`result` 帶 `{pipelineId, stages, workspacePath, state}`。`ok` 為 false 代表什麼都沒啟動。該 Workspace 已經有一輪在進行時，會在詢問任何視窗之前就以 `error_code: "pipeline_already_running"` 拒絕（先 Abort）；App 關閉或當機後留在 running 的那一輪不算進行中，不會擋住啟動。視窗自己的拒絕 —— 父執行停在子 Pipeline 節點等這裡（先 resume 或 reset）、沒有 Pipeline 可跑、或第一個 Stage 的分格全部 Spawn 失敗 —— 會帶上它的 `error`；視窗有指明原因時另帶 `error_code` 與 `params`。視窗回報的是這一輪自己的狀態，而不是「呼叫有回來」這件事，所以這裡的 ok 不會是「啟動了但什麼也沒發生」那種答案 |
| `pipeline_abort` | `workspace_path` | 停掉某個 Workspace 進行中的那一輪。Abort 是暫停，不是 Kill：編排會停下來（不再啟動下一個 Stage、分格之間不再路由），已經開著的分格連同它們的工作都原封不動留著，使用者可以從視窗接著顯示的橫幅恢復這一輪。什麼都不會被刪除。回傳視窗自己的 `{ok, result, error}`，`result` 帶 `{workspacePath, state}`；`ok` 為 false 通常代表根本沒有執行在進行中，`pipeline_status` 可以確認 |
| `pipeline_next` | `workspace_path` | 立刻讓這一輪推進到下一個 Stage，不等視窗自己判定目前這個 Stage 已完成。**這會開 CLI 分格並消耗它們的額度** —— 下一個 Stage 的每個 Slot 會馬上被 Spawn 出來，而目前 Stage 還在跑的工作不會被等待，它的產出就是到不了後面那個 Stage。先讀 `pipeline_status` 的 `current_stage_index` 與 `total_stages`：已經在最後一個 Stage 時沒有下一個可推進，這個呼叫會被拒絕，而不是把整輪標成完成。這一輪停在 Gate 上時（`pipeline_status` 的 `gate` 不是空的）也會被拒絕，錯誤會寫出是哪個 Gate —— Gate 要用 `pipeline_gate` 決定，不能用 Next 跳過。回傳視窗自己的 `{ok, result, error}`，`result` 帶 `{workspacePath, state, stageIndex, stages}`；`ok` 為 false 代表什麼都沒推進，通常是因為根本沒有執行在進行中 |
| `pipeline_resume` | `workspace_path` | 把被 Abort 或中斷的那一輪，從它停下來的地方接著跑 —— 這是 `pipeline_abort` 的另一半。記錄中的執行會從最後一個完成的 Stage 之後接續，並 Spawn 該 Stage 的分格，所以**這會開 CLI 分格並消耗它們的額度**；但已經做出來的進度會保留下來：相對於 `pipeline_reset` 與 `pipeline_restart`，這是回到一輪執行裡的非破壞性作法。恢復時是對著它當初啟動時的那個 Pipeline 進行，若作用中的 Pipeline 已經換過會先換回來；而如果那個樣板已經不在，或它的 Stage 數已經到不了記錄中的索引，恢復會停下來並說明原因，而不是拿一個不相干的 Stage 去跑這一輪的任務。在 Gate 上被 Abort 的那一輪，恢復後會回到等待同一個 Gate，`pipeline_gate` 決定之前不會 Spawn 任何分格；如果那個 Gate 已經不在這個 Pipeline 裡，就照一般方式恢復。回傳 `{ok, result, error}`，`result` 帶 `{workspacePath, state, stageIndex, stages}`；`ok` 為 false 代表什麼都沒恢復 —— 沒有記錄中的執行，或已經有一輪在跑 |
| `pipeline_reset` | `workspace_path` | **有破壞性，而且範圍比名字聽起來大。** `pipeline_abort` 是暫停編排、讓分格活著等你恢復；Reset 則是把這個 Workspace 裡的**每一個** 分格都拆掉 —— Pipeline 開的**和**使用者或其他 Agent 手動開的都一樣 —— 並把記錄中那一輪的狀態設回 idle。只有狀態會變：這一輪的任務、Stage、Log 檔與執行目錄都保留為歷史，但 `pipeline_status` 不再把它報成進行中，也不會再提供恢復。之後沒有恢復可言，也沒有復原。先讀 `pipeline_status` 看這一輪跑到哪、用 `cli_list_targets` 看有哪些分格即將被關掉；如果只是想停下這一輪，`pipeline_abort` 會保住這些工作。回傳 `{ok, result, error}`，`result` 帶 `{workspacePath, state, stageIndex}` |
| `pipeline_restart` | `workspace_path` | **有破壞性，而且會開 CLI 分格並消耗它們的額度。** 把目前這一輪整個丟掉 —— Pipeline 開的分格全部關閉、記錄的進度全部作廢 —— 然後用同一段任務、同一個 Pipeline 從第一個 Stage 重跑，所以已經跑完的那些 Stage 是付過錢又再跑一次。沒有復原。任務先取自記錄中的執行、其次才是畫面上的任務欄位，兩者都沒有的 Workspace 會被拒絕；已經有一輪在 `running` 時也會被拒絕（要先 Abort）。先讀 `pipeline_status`：一輪已經跑到第三個 Stage，就是三個 Stage 的工作要重做；如果目的只是越過一個卡住的 Stage，`pipeline_next` 不會浪費已經花掉的部分，`pipeline_restart_from` 則會保留指定節點之前的 Stage。回傳 `{ok, result, error}`，`result` 帶 `{pipelineId, stages, workspacePath, state, stageIndex}` |
| `pipeline_gate` | `op`、`node_id`、`comment`、`workspace_path` | 讓這一輪正停著等待的 Gate 通過或退回 —— 先讀 `pipeline_status` 的 `gate`（它的 `prompt` 說明要檢查什麼），看過工作成果再決定。`op` 為 `pass`：執行接著跑下一個 Stage，所以**這會開 CLI 分格並消耗它們的額度**。`op` 為 `reject`：沿著該 Gate 的 reject 邊往回走，從它指向的節點起的 Stage 重跑，並把 `comment` 放在它們的 Kickoff 前面，讓 Agent 知道要修什麼；每條 reject 邊有迴圈次數上限（`maxLoops`，1 以上，預設 2，最多到使用者在**設定 → 流程**設的上限，預設 100）；同一個 Gate 連續 3 次以相同的 comment 退回時，這一輪會暫停並通知使用者，用完之後、或 Gate 沒有 reject 邊時，退回會讓這一輪以失敗結束。`node_id` 可省略；有給的話必須是這一輪正在等的那個 Gate，避免決定到不是你讀過的那個。回傳 `{ok, result, error}`，`result` 帶 `{gateId, state, stageIndex}`；`ok` 為 false 代表沒有執行在等 Gate（或不是在等那一個），什麼都沒變。不認得的 `op` 是 `bad_op` |
| `pipeline_restart_from` | `node_id`、`task`、`workspace_path` | 從某個節點、而不是從第一個 Stage，開始一輪新的執行。**這會關掉 Pipeline 的分格、開新的分格並消耗它們的額度。** 該節點所在 Stage 之前的 Stage 不會重跑：沿用它們最後記錄的產出當 Context，和釘選（pin）節點一樣 —— 前面 Stage 的成果沒問題、只有後面需要重做時，比整輪重跑的 `pipeline_restart` 便宜。`node_id` 來自 `pipeline_graph` 的 `get`（或 `pipeline_status` 的 `nodes`）；`task` 預設是記錄中那一輪的任務。已經有一輪在跑（先 Abort）或沒有任務時會被拒絕。回傳 `{ok, result, error}`，`result` 帶 `{workspacePath, state, stageIndex}` |

啟動與中止都是 Renderer 的工作 —— 後端自己的 `pipeline.start` handler 只寫執行
紀錄，各 Stage 的分格是由視窗 Spawn 出來的 —— 所以這兩個 Tool 是走 UI Action Bus
（`ui.pipeline.start`／`ui.pipeline.abort`），也繼承它的規則：需要一個開著
`workspace_path` 的 Live 視窗，並且最多等它 15 秒。`workspace_path` 的行為和其他地方
一致：分格呼叫端可以省略，省略就是自己的 Workspace。

`pipeline_next`、`pipeline_resume`、`pipeline_reset`、`pipeline_restart`、
`pipeline_gate`、`pipeline_restart_from` 也是同樣的形狀、同樣的理由 —— 編排歸
Renderer 管，所以它們分別走 `ui.pipeline.next`／`.resume`／`.reset`／`.restart`／
`.gate_pass`／`.gate_reject`／`.restart_from`，並繼承同一條「要有開著該 Workspace 的 Live 視窗」規則與 15 秒
等待。它們就是使用者在視窗上按的那幾顆按鈕，只是改用 MCP 定址。

#### 編輯樣板

另外五個 Tool 寫的是「一輪執行是從什麼定義組出來的」。和上面八個不同，它們**不**走視窗：
它們直接寫後端自己的 Store，並廣播與 WS handler 相同的 `pipelines.changed`／
`stages.changed`／`roles.changed` 事件（`pipeline_graph` 會先送 `pipeline.graph_changed`，
再送 Stage 與 Pipeline 的事件），所以開著的 Pipelines 視窗會自己更新。前三個的讀取端是
`pipeline_list`；圖則用 `pipeline_graph` 的 `get` 讀。

| Tool | 參數 | 功能 |
|---|---|---|
| `pipeline_define` | `op`、`pipeline_id`、`name`、`workspace_path` | 建立、更名、刪除或重新灌入一個 Pipeline **樣板** —— 也就是 `pipeline_start` 會跑的那組具名、有序的 Stage。這裡的任何操作都不會啟動、停止或推進一輪執行。回傳 `{ok, op, pipelines, active_pipeline_id}`，會產生 Pipeline 的那些 op（`create`、`rename`、`reset_builtin`）另外帶 `pipeline`。新建的 Pipeline 是空的，也不會被設為作用中，所以在 `stage_define` 給它 Stage 之前跑不起來。最後一個 Pipeline 完全不能刪；而刪掉一個 Pipeline 不會停下或倒回已經啟動的執行 —— 那一輪保有自己記錄的 `pipeline_id` 與已經開出來的分格，壞掉的是「之後要恢復它」，因為它指名的樣板不見了 |
| `stage_define` | `op`、`pipeline_id`、`stage_id`、`stage`、`ids`、`workspace_path`、`discard_graph` | 在一個 Pipeline 裡新增、編輯、移除、重新排序或重新灌入它的 **Stage**。一個 Stage 是一個步驟，裡面裝著會變成分格的 Slot：每個 Slot 指名一個 CLI（`agent_key`）與一個 Role（`role_key`），並帶著那個分格啟動時要用的 Kickoff 文字。`pipeline_id` 留空代表**作用中**的那個 Pipeline，也就是預設 Pipeline（`pipeline_list` 的 `active_pipeline_id`），不一定是你剛才在讀的那個 —— 請明寫。回傳 `{ok, op, stages, pipeline_id, pipelines, active_pipeline_id}`，`upsert` 另外帶 `stage`。一個 Pipeline 的最後一個 Stage 不能刪 |
| `role_define` | `op`、`key`、`new_key`、`label`、`one_line`、`system_prompt`、`properties` | 建立、編輯、更名、刪除或重新灌入 Slot 選角用的 **Role**。Role 就是一段有名字的 System Prompt：Slot 以 `role_key` 指名一個，而那個 Slot 開出來的分格就以這段 Prompt 啟動。Role 是整台機器共用的 —— 不分 Pipeline、不分 Workspace —— 所以這裡改一次會影響每個指名該 Role 的 Pipeline，也因此沒有 `workspace_path` 可以縮小範圍。回傳 `{ok, op, roles}`，`upsert` 與 `rename` 另外帶 `role`，`rename` 還帶 `repointed_pipeline_ids`。最後一個 Role 不能刪。已經開起來的分格會保留它拿到的那段 Prompt；改動影響的是那個 Slot 下一次開出來的分格，不是螢幕上這些 |
| `pipeline_graph` | `op`、`pipeline_id`、`ops`、`graph`、`workspace_path` | 把 Pipeline **樣板**當成一張圖來讀或編輯：Slot 節點（各是一個 CLI 分格，帶著和 Stage Slot 相同的 Agent、Role、Label、Kickoff 與 Commander 欄位，另可有 `params`）、Gate 節點（執行會停在那裡，直到 `pipeline_gate` 決定）與一個 Trigger，用 `main`、`reject`、`branch` 與 `error` 邊連起來。一個節點會等它上游的每個節點都完成。從沒以圖編輯過的 Pipeline，`get` 會回它的 Stage 推導出來的圖（`derived: true`），在你寫入之前都不會改變。`pipeline_id` 留空代表作用中的 Pipeline —— 請明寫。回傳 `{ok, op, pipeline_id, graph, stages}`，`get` 另外帶 `derived`；不合法的圖回 `error_code: "invalid"`，原因列在 `errors`，而且什麼都沒寫進去。被拒絕的 `apply` 另外帶 `op_index`，指出是 `ops[]` 裡的哪一筆；它的錯誤訊息以 `ops[<i>] (<op>)` 開頭，遇到不認得的 op、節點 kind、邊 kind 或 `stageId` 時會列出有哪些可用 |
| `pipeline_import_n8n` | `json`、`dry_run`、`default_agent`、`name`、`workspace_path` | 把匯出的 n8n workflow 轉成一個**新的** Pipeline 樣板。`json` 也可以是 workflow 的清單（`n8n export:workflow --all` 寫出的格式）：沒有被清單中其他 workflow 呼叫的第一個是主 workflow，其他的也一併匯入，Execute Workflow 節點因此變成子 Pipeline 節點；之前匯入過的 workflow 會沿用，會繞回來的呼叫則維持待處理（`report.subworkflows`）。`dry_run`（預設 `true`）什麼都不寫，只回預覽用的 `graph`、轉換報告 `report` 與憑證清單 `credentials`；`dry_run: false` 會建立新的 Pipeline —— 絕不覆寫既有的，名稱撞到會加上 ` (2)`、` (3)`…… —— 存進圖、遮蔽過的來源 JSON 與憑證清單，後兩者只留在這台機器（設定包匯出不含它們）。大多數步驟由 CLI Agent 依節點原本的參數代行，結果可能和 n8n 不同；`report.slots` 列出每個 Slot 完整的 Kickoff，`report.gates` 列出每個 Gate 的提示。內嵌的秘密一律換成 `<removed: add credential for …>`，`report.secretsRemoved` 只寫節點與欄位。匯入的 Pipeline 不論由誰啟動，每次執行都會把它的分格標上 Navide Guard 的外部內容標記。回傳 `{ok, dry_run, graph, report, credentials}`，建立了 Pipeline 時另帶 `pipeline` 與 `pipelines`。10 分鐘內再送一次同一份匯入（`json`、`name`、`default_agent` 都相同），會回傳上次建立的 Pipeline 並標上 `reused`，不會再建一份。不是 n8n workflow 的輸入回 `error_code: "invalid"`，超過 5 MB 回 `"too_large"`，Pipeline 儲存拒絕圖時回 `"refused"`，這次匯入寫入的部分都不會留下 |

**每個 `op` 各需要哪些參數。** 這是這幾個 Tool 最容易用錯的地方：`op` 決定了其他參數
哪些是必要的，缺了就會回 `ok: false` 帶 `error_code: "missing_argument"`，而且什麼都
沒寫進去。不認得的 `op` 則是 `"bad_op"`。

| Tool | `op` | 需要 | 說明 |
|---|---|---|---|
| `pipeline_define` | `create` | `name` | 新增一個空的 Pipeline，連同產生出來的 id 一起回傳。不會被設為作用中 |
| `pipeline_define` | `rename` | `pipeline_id`、`name` | 就地更名；id 與 Stage 都不動 |
| `pipeline_define` | `delete` | `pipeline_id` | 有破壞性。執行進行中會被拒絕 —— 見下文 |
| `pipeline_define` | `set_active` | `pipeline_id` | 把它設為預設 Pipeline，也就是 `pipeline_start` 沒帶 `pipeline_id` 時跑的那一個 |
| `pipeline_define` | `reset_builtin` | `pipeline_id` | 只有內建的 `default`、`maintenance` 與 `evolve-landing` 有種子資料。會把該 Pipeline 的每一個 Stage 換成種子那一組，並丟掉畫在上面的圖（Gate、迴圈、分支）—— `evolve-landing` 則是改為放回它的種子圖 |
| `stage_define` | `upsert` | `stage` | 一個完整的 Stage 物件，以 `stage["id"]` 比對：既有的 id 會被合併覆蓋（你沒給的欄位保留原值），新的 id 則附加到最後。Store 要求 `id`（只能是字母、數字、連字號、底線、點）與非空的 `slots`。形狀是 `{id, title, short_title, question, description, sentinel, recommended_roles, allow_questions, doc_query, slots}`，每個 Slot 是 `{agent_key, role_key, label, kickoff_body, is_commander}`。請先從 `pipeline_list` 讀一個出來照著改，不要憑空組 —— 但要注意 `pipeline_list` 刻意不給 `kickoff_body`，所以只靠它組出來的 upsert 會把它改寫到的那些 Slot 的 Kickoff 清空 |
| `stage_define` | `delete` | `stage_id` | 對一個 Pipeline 的最後一個 Stage 會被拒絕 |
| `stage_define` | `reorder` | `ids` | 你要的順序下的 Stage id。沒列到的 id 會維持彼此的相對順序排在後面；不認得的 id 與重複的 id 會被忽略。這個順序**就是**執行順序 |
| `stage_define` | `reset` | — | 有破壞性：`default` 與 `maintenance` 會放回內建的 Stage，而你自己建的 Pipeline 會**什麼都不剩** —— 這樣重置過的自訂 Pipeline 會變成空的、跑不起來。沒有復原，所以如果之後可能還想要它，先用 `pipeline_list` 讀出來留著。你自己建的 Pipeline 若圖裡有 Gate、退回迴圈或分支，重置也會丟掉那張圖，所以除非 `discard_graph` 為 true，否則會以 `error_code: "graph_nonlinear"` 拒絕 —— 請先問使用者。內建 Pipeline 的重置一律放回種子，連同圖 |
| `role_define` | `upsert` | `key`、`label`、`system_prompt` | `key` 是 1–32 個字元的小寫字母、數字、底線或連字號。**它會整個取代這個 Role**：你沒給的 `label` 或 `system_prompt` 會被寫成空的，而空值會被拒絕 —— 這也是唯一擋住「半套 upsert 抹掉一段 Prompt」的東西。`one_line` 是顯示在 Label 旁邊的簡短說明 |
| `role_define` | `rename` | `key`、`new_key` | 更名並在同一步把每個指名舊 key 的 Stage Slot 一起改指過去，所以不會出現「Slot 指著不存在的 Role」的中間狀態。這裡的 `label`／`one_line`／`system_prompt` 是選填：沒給的會從既有的 Role 沿用。`key` 不存在（`not_found`）或 `new_key` 已經被用掉（`role_key_exists`）都會被拒絕，因為把兩個 Role 併在一起等於無聲丟掉其中一邊的 Prompt |
| `role_define` | `delete` | `key` | 只要還有 Stage Slot 指名這個 Role 就會被拒絕 —— 見下文 |
| `role_define` | `upsert`／`rename` | `properties`（選填） | 這個 Role 的 Slot 要顯示的設定表單：一個 `{name, type, label?, description?, default?, options?, required?, displayOptions?}` 清單，`type` 是 `string`、`text`、`template`、`number`、`boolean`、`options` 之一（`options` 需要一個 `{value, label?}` 的 `options` 清單）。`displayOptions` 是 `{show?, hide?}`，把另一個屬性的名稱對應到會顯示或隱藏這一個的值。省略時保留該 Role 既有的 properties；`[]` 會清空。Slot 的值存在 `params` |
| `role_define` | `reset` | — | 有破壞性：丟掉每一個 Role（自訂的也一樣），放回內建那一組。指著種子組沒有的 Role 的那些 Slot 會被清空，而不是留著懸空的指向，所以 Pipeline 活得下來，但那些 Slot 失去了 Role、必須重新選角。沒有復原 |
| `pipeline_graph` | `get` | — | 回傳 `{graph, derived, stages}` |
| `pipeline_graph` | `apply` | `ops` | 一串全有或全無套用的編輯：`add_node`（`node` 為 `{id, kind: slot／gate／trigger／subpipeline, label?, position, slot?, gate?: {prompt?}}`，可用 `after`／`before` 的節點 id 接上 `main` 邊 —— 既有的 `after`→`before` 邊會被取代，也就是把節點插到那條邊上）、`remove_node`（`id`，`reconnect?` 會把上游接到下游）、`update_node`、`move_node`、`add_edge`（`edge` 為 `{id?, from, to, kind?: main／reject／branch／error, maxLoops?, when?}`）、`remove_edge`、`set_gate`（`id`、`prompt?`）、`set_pin`（`id`、`pinned` —— 被釘選的 Slot 之後的執行會跳過並沿用它最後的產出）、`set_retry`（`id`、`retry` 為 `{maxTries, waitMs?}` 或 `null` —— Slot 失敗的一次（Kickoff 沒送到，或 Agent 回報 `---NODE-FAILED---`）會在同一個分格再跑，`maxTries` 總次數與 `waitMs` 間隔各自最多到使用者在**設定 → 流程**設的上限（預設 20 次、1800000 ms），用完才走 error 邊或讓這一輪失敗；同樣的失敗連續 3 次時，這一輪會暫停並通知使用者）與 `set_stage_meta`（`stageId` 加上該層推導出的 Stage 的中繼資料） |
| `pipeline_graph` | `set` | `graph` | `{version: 1, nodes, edges}`；整張取代 |

**圖的規則。** 寫入的圖必須讓 `main`、`branch`、`error` 邊不成環；唯一允許的迴圈是 `reject` 邊，它必須
指向上游節點，並帶 `maxLoops` 1 以上（預設 2，最多到**設定 → 流程**的上限，預設 100）。被退回的 Gate 會沿著 reject 邊往回走、
從那裡最多重跑這麼多次，之後這一輪就失敗。圖裡有 Gate、reject 迴圈或跨層邊的 Pipeline
無法用 Stage 清單表達，所以 `stage_define` 的 `upsert`、`delete`、`reorder` 對它會以
`error_code: "graph_nonlinear"` 拒絕 —— 請改用 `pipeline_graph` 編輯。圖仍是線性的
Pipeline 則照常可用，圖也會跟著更新。

**子 Pipeline。** `subpipeline` 節點（`subpipeline: {pipelineId, task?, wait?: true}`）會執行另一條 Pipeline 並等它完成。這一輪會在節點這裡掛起，它的分格保留不關。子 Pipeline 在同一個 workspace 以一般的一輪執行。子 Pipeline 完成後，它最後幾個步驟的摘要和結構化產出就是這個節點的產出，父 run 接著從下一個 Stage 繼續。`task` 是子 run 的任務，留空時用父 run 的任務，可以使用 `{{task}}`、`{{prev.summary}}`、`{{node.<id>.output}}`。子 run 會繼承父 run 的 Guard taint。子 run 失敗時這個節點就失敗，接著和 Slot 一樣走重試（`set_retry`）或 error 邊。父 run 等待期間，這個 workspace 不能啟動其他一輪：啟動會被拒絕並寫明父 run 的名稱，直到它被 resume 或 reset。中止時，子 run 和父 run 會一起暫停；resume 時先接續子 run，再接續父 run。reset 會把兩者都清掉。跨 Pipeline 的呼叫不能成環：A → B → A 在儲存時就會被拒絕，被指定的 Pipeline 也必須存在。巢狀最多到使用者在**設定 → 流程**設的層數（預設 5 層）。子 run 執行期間，`pipeline_status` 會帶 `run_stack`（等待中的父 run）、`parent` 和 `depth`。開著的分格數是各層加總。沒有 subpipeline 節點的圖，行為和以前完全相同。

**branch 邊與 error 邊。** 兩者都從 Slot 出發。`branch` 邊帶 `when`：是字串時，與該 Slot 的
Agent 獨立一行回報的 `---BRANCH:<code>: <value>---` 比對（不分大小寫；`"default"` 在該 Slot 其他
branch 都沒對上時走）；是 `{path, equals}` 時，與 Agent 用 `---OUTPUT-START:<code>---`、
`---OUTPUT-END:<code>---` 兩行包住回報的 JSON 的某個欄位比對。`error` 邊只在該 Slot 失敗時走：
Kickoff 沒送到 Agent，或 Agent 回報了 `---NODE-FAILED:<code>: <reason>---`。沒有 error 邊的 Slot，
Kickoff 沒送到時仍和以前一樣讓這一輪以失敗結束。節點只要有至少一條輸入被走過就會執行；所有輸入
都沒被走過的節點會被略過（`nodes` 裡是 `{status: "skipped", skipReason: "untaken"}`），只由它
接出去的節點也一樣略過。`<code>` 是每次 Kickoff 在最後一行給出的隨機訊號代碼；沒帶這個代碼的訊號一律不算，
所以 Kickoff 的回顯、Agent 讀到的檔案或網頁、匯入的範本，都不能選分支、寫入產出或讓步驟失敗。
Claude Code 和 Codex 的訊號只從 CLI 自己紀錄裡的回合文字讀，絕不看畫面；其他 CLI 只讀 Kickoff 之後的畫面。
Slot 的 Kickoff 會附上它的邊需要的訊號說明。Kickoff 也可以用 `{{node.<id>.output}}`（整段 JSON）或
`{{node.<id>.output.<path>}}`（單一欄位）讀別的節點的產出，取不到時為空字串。Stage 仍是一層一層
執行，所以輸入已經就緒的節點，可能還要等同一層裡不相關的節點。沒有 branch 邊也沒有 error 邊的圖，
行為和以前完全相同。

**執行進行中還去編輯會怎樣。** 當該 Workspace 有一輪執行處於 `running` 狀態時，
`pipeline_define` 的 `delete` 與 `set_active` 會直接被拒絕；`reset_builtin` 則是在
進行中的那一輪正用著該 Pipeline 時被拒絕。`stage_define` 的四個 op 與 `pipeline_graph` 的 `apply`、`set` **全部**同樣被拒絕；`pipeline_import_n8n` 的 `dry_run: false` 則和 `delete` 一樣，在該工作區有 `running` 狀態的執行時被拒絕
—— 執行中途被改掉的 Stage 清單，等於在這一輪腳下換了流程。拒絕的形式是 `ok: false` 帶
`error_code: "pipeline_running"`，而且什麼都沒寫進去。一輪執行是跟它啟動當下記錄的
Pipeline 比對，所以明寫那個 Pipeline 也繞不過這道守衛；其他 Workspace、或跑著別的
Pipeline 的執行則不受影響。`workspace_path` 指的是「要檢查哪個專案的執行」——
它預設是呼叫端分格自己的 Workspace，而一個沒有分格又什麼都不給的呼叫端，等於完全
沒有守衛。落在兩輪執行之間的編輯會無聲地改變**下一輪**的行為，這正是要提醒使用者的情況。

`role_define` **沒有**執行守衛：Pipeline 在跑的時候照樣可以改 Role。它的 `delete` 守的
是另一件事 —— 只要還有 Stage Slot 指名這個 Role 就會被拒絕，而且拒絕（`error_code:
"role_in_use"`）會在 `usages` 裡列出那些 Slot，你可以用 `stage_define` 的 `upsert` 把
它們改指到別的 Role，或改成更名。指著已刪除 Role 的 Slot 會讓 Role 注入失敗，那個 Stage
的分格會停在一個空 Prompt 前面，畫面上沒有任何東西說明原因 —— 這道拒絕就是為了這個。

這五個 Tool 還會回的 `error_code` 是 `not_found` 與 `invalid`（Store 拒絕了那個值）。
任何一種失敗都不會寫入。

### 排程

定時對 CLI 分格送訊息。這六個 Tool 驅動的是與排程面板「NAVIDE JOBS」區（`scheduler.*`
WS 訊息）同一個後端排程器，所以在這裡建立的 job 會立刻出現在面板上 —— 每次變更都會廣播
`scheduler.changed`。job **只在 Navide 執行中觸發**；App 關閉期間錯過的槽，下次啟動時補跑一次
（`catch_up: "once"`，預設）或直接略過（`"skip"`）。無人值守會燒額度：每個 job 每日最多執行
`max_runs_per_day` 次（job 自己的 policy 值，沒有就照使用者的設定，預設不限），失敗時退避 30s → 1m → 5m → 15m → 60m。
這個每日次數，以及下表兩個 agent 執行次數（288 與 300），都由使用者在「設定 → 排程」調整，也可以選不限制；
`scheduler_list` 的 `limits` 會回報目前的值（不限制時為 `null`）。

| Tool | 參數 | 作用 |
|---|---|---|
| `scheduler_list` | — | `{ok, jobs, now, limits}` —— 列出所有 job，包括你不能修改的。每個 job 帶有 `owner`（`{kind: "user"}`、`{kind: "pane", pane_id, pane_name, workspace}` 或 `{kind: "external"}`）、`updated_by`、`owner_gone`（建立者分格已關閉）與 `editable`（你能否修改）。`limits` 為 `{agent_enabled, agent_create_bursts, agent_min_every_ms, max_every_ms, agent_max_runs_per_day, agent_once_keep_ms, yours_enabled}`；`agent_min_every_ms` 與 `max_every_ms` 是使用者目前的設定（`max_every_ms: null` 代表不限） |
| `scheduler_upsert` | `job` | 建立（不帶 `id`）或更新（帶 `id`）job；回 `{ok, job}`，定義不合法時回 `{ok: false, error}`。更新時只需傳要改的欄位：沒傳的欄位保留原值，`policy` 逐鍵合併，有傳 `action` 則整個驗證。`schedule` 是 `{kind: "every", every_ms, anchor_ms?}`（`every_ms` 至少 60000，最多到「設定 → 排程」的排程週期最長：預設 366 天，使用者可設成不限）、`{kind: "daily", at: "HH:MM", tz}` 、`{kind: "weekly", days: [1..7], at, tz}` 或 `{kind: "once", at_ms}` —— 也接受 `{kind: "once", in_ms}`，存檔時換算成 `at_ms = now + in_ms`（最多早於現在 1 分鐘、最晚 10 年後）。once job 只跑一次，跑完不論結果都會自動停用，所以「一小時後叫醒我」要用 `{kind: "once", in_ms: 3600000}`，不是 `every`；`action` 是 `{kind: "message", workspace, pane_id?, pane_name?, text}`，或 `{kind: "pipeline_start", workspace, pipeline_id | pipeline_name, task}`：後者用和 `pipeline_start` 相同的方式啟動一輪 Pipeline，每次執行都會開 CLI 分格並消耗額度；Pipeline 在儲存 job 時就會檢查（不存在、或名稱對上不只一個時，當下以 `error_code: "pipeline_not_found"` 拒絕），每次執行時再重新解析，排程絕不開視窗，沒有視窗開著該 workspace、Pipeline 找不到或重名、或視窗拒絕啟動時，這一輪記為錯誤（reason `no_window`、`pipeline_not_found` 等），不是略過；`policy` 可省略，為 `{catch_up, max_runs_per_day, timeout_s}`。分格呼叫端省略 `workspace` 時預設為自己的 Workspace，沒指定分格時目標就是呼叫者自己的分格，而且只能指定自己 Workspace 裡的分格。更新只限自己建的 job |
| `scheduler_remove` | `id` | 刪除自己建的 job 與其執行紀錄 |
| `scheduler_set_enabled` | `id`、`enabled` | 暫停或恢復；恢復後等下一個槽，不會補跑暫停期間經過的槽。時間已過的 once job 無法恢復，會回 `{ok: false, error}`，請改設新的時間。只限自己建的 job；恢復時計入啟用中的上限 |
| `scheduler_run_now` | `id` | 立刻執行一次，不等結束就回 `{ok, enqueued}`；會清除失敗退避。只限自己建的 job，這次執行計入 agent 每日總量。沒有視窗開著其 workspace 的 `pipeline_start` job，會在任何東西執行前以 `error_code: "no_window"` 拒絕 —— 請先開啟該 workspace |
| `scheduler_runs` | `id`、`limit` | 執行紀錄，新的在前：`{id, job_id, started_at, ended_at, status, reason, detail}`。任何 job 的紀錄都能讀 |

每次執行就是 `cli_send(open_target=True)`：被回收成 placeholder 的分格會先被喚醒，
正在忙的分格照常排隊。`pane_id` 精確指定一個分格；它若已不存在，這次執行記為略過
`target_gone`，絕不改送到同名的其他分格。其他略過原因 —— `no_window`、`busy`（這個 job
上一則訊息還在排隊）、`budget`，以及下方說明的 `runaway` 與 `ended` —— 都不是錯誤，
也不會觸發退避。

**擁有權。** 每個 job 都記錄建立者（`owner`）與最後修改者（`updated_by`）。在 Navide 視窗建的
job 屬於使用者；透過這些 Tool 建的屬於呼叫的 agent。agent 只能更新、刪除、暫停／恢復或
`run_now` 自己建的 job，其他 job 一律回 `{ok: false, code: "SCHEDULER_NOT_OWNER", owner, error}`。
例外是使用者要求的時候：分格帶 `user_instruction`（見下方「依使用者的指令變更」）就能修改不屬於
自己的 job（包括已關閉分格建的 job）；沒帶的話，這項變更會改成請使用者確認的請求。Navide 自己的
系統 job 不論如何都拒絕。用這種方式改過的 job，`updated_by` 仍記錄呼叫的分格（附 `for_user: true`），
所以 Guard 仍把它送出的內容視為 agent 寫的。刪除的 job 會在排程面板的回收區保留 24 小時。
列表與執行紀錄則所有人都能讀。Navide 視窗代表使用者，可以修改任何 job。建立 job 的分格
關閉後，job 照常執行，但改由使用者管理（`owner_gone: true`）；之後同名的新分格不會繼承，
面板上會出現「改為我的」。在記錄建立者之前就存在的 job 一律屬於使用者。分格只能指定自己
Workspace 裡的分格（否則回 `{ok: false, code: "SCHEDULER_CROSS_WORKSPACE", error}`）。沒有
分格身分的呼叫端（host 或外部 client）同樣比照 agent：它們共用同一個 `{kind: "external"}`
擁有者；因為沒有自己的 Workspace，不套用跨 Workspace 的規則。

**agent job 的上限**（使用者自己建的 job 不受限）：

| 上限 | 數值 | 超過時 |
|---|---|---|
| 建立次數暴增 | 同一個 agent 10 分鐘內建立超過 20 個（刪除再重建也算） | 不會拒絕：通知該 agent 的分格，排程面板顯示一天 |
| 最短間隔 | `every_ms` ≥ 使用者在「設定 → 排程」設定的值（預設 60000，即 1 分鐘） | 存檔被拒絕（`limit: "min_every_ms"`） |
| 單一 agent job 每日執行次數 | 不限，除非使用者在「設定 → 排程」設定 | 存成更大的 `max_runs_per_day` 會被拒絕（`limit: "max_runs_per_day"`） |
| 失控偵測 | 10 分鐘內啟動次數達 max(10, 3 × 排定次數) | 只有該 job 暫停 30 分鐘（略過原因 `runaway`），並通知建立者分格；agent 對它的 `run_now` 會被拒絕（`limit: "runaway"`）。其他 job 照常執行 |

不設跨 job 的每日總量：單一 job 出問題，不會讓其他 job 停擺。

超過上限時回 `{ok: false, code: "SCHEDULER_LIMIT", limit, max, used, error}`；`max` 是上下限值
（`min_every_ms` 時為最小值）。job 不會因為時間久了而過期。重複執行的 job（`every`、`daily`、
`weekly`）可以帶 `schedule.until`（ISO 8601 時間或日期；只寫日期代表當天結束，依 job 的 `tz`
解讀）；到了這個時間 job 會自動停用，原因記為 `ended`，仍保留在清單裡。更新時沒帶就保留原本的結束
時間，傳 `null` 則清除。agent 存了沒有結束時間的重複 job，回應會附 `advisory` 提醒，job 照樣建立。
agent 建的 once job 跑完 30 天後自動刪除。

### 依使用者的指令變更

有些變更必須由使用者決定：修改或刪除不屬於你的 job（見上方），以及核准計畫——用
`plan_update_stage` 把核准前的計畫改成 `approved`、`in-progress` 或 `done`，或用 `plan_create`
直接建立 `approved`、`in-progress` 的計畫。這些 Tool 都接受 `user_instruction`：填入使用者要求這項
變更的那則訊息中的 `receipt:` 值（使用者從聊天傳來的訊息會附上），或填 `"local"`，代表使用者剛在
你自己分格輸入的那一行。TG 允許名單上任何人的私訊，都算使用者本人的指令，可以直接執行，也可以
按確認卡；群組裡的訊息不算。指令可用時，變更會立刻執行，回傳 `{ok: true, status: "executed", results}`；
Navide 會記錄下來，並告訴聊天（或視窗）做了什麼，連續多次呼叫只會合併成一則。要把指令轉交給其他
分格，用 `cli_send(on_behalf_of=<receipt>)`；對方會拿到自己的 receipt，離使用者最多 3 手，而且不能
轉到其他 Workspace。

沒有指令、或指令不能用時，回傳 `{ok: true, status: "pending_confirmation", request_id, reason}`，
這時還沒有任何變更：使用者會在 Navide 或聊天裡核准（全部或部分項目）或拒絕。用
`change_request_status(request_id, wait_s)` 查結果；請求還在等待時，不要重複送出同一項變更。
以下情況指令不能用：

- 超過 30 分鐘，或是給別的分格的；
- **之後你的分格又被放進任何其他內容**——其他分格的訊息、排程訊息、貼上的文字。指令只對它開始的
  那一輪有效。如果使用者的指令做到一半時有訊息進來，剩下的呼叫會變成請求：告訴使用者還剩哪些，
  或等 `change_request_status` 的結果，不要直接重試。例外是同一個人在同一個聊天室接著說的話：前一則指令
  仍保有原本的 30 分鐘。但後面那幾則還沒進到你的分格時，`cli_send(on_behalf_of=…)` 不會送出，會回
  `user-said-more`；超過 5 分鐘後，你自己的變更也會先問使用者。先結束這一輪、讀完那幾則，再決定。
  那幾則都進來後，轉達仍會回 `user-said-more`：看過之後，指令仍然成立，再用回覆裡給的 receipt 重送；
- 會動到其他 Workspace，或刪除的東西救不回來（機器人、允許名單上的人、發行者成員、外掛、分享連結、
  計畫和它的留言與待辦）。刪除的排程 24 小時內可以復原，所以不論幾個都會直接刪除。

變更這台電腦信任什麼的操作（配對、裝置、憑證、金鑰等）就算帶了指令也一律拒絕：只能由使用者在
Navide 裡操作。

這個閘門只管 MCP Tool，不管直接修改檔案：例如直接編輯計畫檔，就不會經過閘門。

| Tool | 參數 | 作用 |
|---|---|---|
| `change_request_status` | `request_id`、`wait_s?`（0–60） | 你送出的請求目前的狀態：`pending`、`completed`（附 `results`）、`rejected`、`expired`（15 分鐘後）或 `failed`。只有送出請求的分格能查 |

#### 原本就會詢問使用者的請求

會送請求到主視窗的 Tool 也接受 `user_instruction`：`channels_bot_remove_request`、`channels_bind`
（把其他 Workspace 的分格綁到已放行過的聊天室）、`skills_install`、`skills_set_delivery`（擴大派送
範圍時）、`marketplace_request_install`、`marketplace_request_update`、`marketplace_request_rollback`、
`plugins_request_remove`、`plugins_enable`（使用者自己停用的外掛）、`plugins_install_file_fill`、
`settings_set` 與 `settings_reset`（tier b）。指令可用時，變更會立刻執行，回傳
`{ok: true, status: "executed", results}`。否則每個 Tool 的回傳都跟以前一樣（各自的請求 id 與狀態），
請求照舊出現在 Navide，對應的狀態查詢 Tool（`channels_request_status`、`skills_install_status`、
`marketplace_request_status`、`settings_request_status`）也照常可用。指令來自聊天時，使用者也可以
直接在那個聊天裡核准或拒絕。

- **外掛**：指令或在聊天卡片上按「執行」，等於使用者核准這項變更以及卡片上列出的權限，由 Navide
  主視窗執行，不再跳安裝對話框。簽章照樣驗證：驗證不過的套件不會安裝。簽章已撤銷、沒有簽章、拿不到
  權限清單時，只在卡片上提醒，不會拒絕。驗證後實際的權限比卡片列的多時，不會安裝，改在聊天重發一張
  列出完整清單的新卡（`marketplace_request_status` 會回 `superseded_by`）；使用者親口下指令安裝的，
  裝完會告訴聊天實際拿到哪些權限。完成或失敗都會回報到那個聊天。主視窗沒開時回傳 `error_code: "no-main-window"`。執行後的回傳
  多一個 `approval_id`，用 `marketplace_request_status` 追蹤。
- `plugins_request_remove(delete_data)`：`false`（預設）保留外掛的資料，`true` 一併刪除。帶指令或在
  聊天裡核准時，Navide 不會再問資料要不要留；外掛的金鑰一律保留。
- 刪除機器人時，會先通知聊天再執行，因為那個聊天可能會跟著機器人一起斷線。
- 不論帶什麼都只能由使用者在主視窗決定：放人進來（`channels_pairing_approve_request`）、新增機器人、
  綁定沒有人被放行過的聊天室或群組、刪除外掛的金鑰（`plugins_disable(clear_secrets)`）、tier c 設定，
  以及沒有指令時切換 Guard。表單類 Tool（開發者申請、上架、下架、Testplace 邀請的 `*_fill`）仍要等使用者按送出。
#### 帳號、MCP Server、指示檔、Skills 與群組對話

這些 Tool 變更使用者在 Navide 視窗裡管理的東西。每個都接受選用的 `user_instruction`，並經過上面那道關卡：指令可用時立即執行，回傳 `{ok: true, status: "executed", ...}` 與下表列出的欄位；沒有指令時先由使用者確認。每次變更都會連同變更前後一起記錄；MCP Server 的 env 與 header 值一律不回傳、不記錄。

| Tool | 參數 | 作用 |
|---|---|---|
| `cli_account_add` | `agent_key`、`name`、`scope=""`、`user_instruction` | 為某個 CLI 新增一列帳號（`scope`：依供應商分帳號的 CLI 才需要）。登入仍由使用者進行（`cli_account_sign_in`）。回傳 `profile` |
| `cli_account_delete` | `id`、`agent_key`、`user_instruction` | 刪除一個帳號（`"__default__"` 會登出內建的 Default）。該帳號還在登入中（`LOGIN_IN_PROGRESS`）、是目前使用中的帳號（`PROFILE_ACTIVE`）或有分格在用時拒絕 |
| `mcp_servers_upsert` | `server`、`user_instruction` | 新增一個 Navide 連接的 Server，或取代同名的那一個；其他 Server 不變。env 或 header 值為 `***`，以及 `args`、`url` 與 `mcp_list` 顯示的完全相同時，保留已儲存的值；但只有在 transport、指令、引數、URL 以及同一組 env 或 header 的其他項目都沒變時才保留（遮蔽的 `args` 或 `url`：transport、指令、env 與 header 都沒變時）。否則這些遮蔽值會被略過、不會要求提供：確認卡與回傳的 `keys_note` 會寫出有幾項，使用者要在這台電腦的 Navide 重新填。新增 stdio Server，或變更 stdio Server 的指令、引數或 env，是 `mcp_server.command`：它會在這台電腦執行指令，和其他修改一樣依 `user_instruction` 處理。視窗與聊天室裡的確認卡都會列出要執行的指令（認得出是金鑰或密碼的引數會遮住）和哪些引數的值不顯示。env 的值只在這台電腦的確認卡顯示（名稱或形狀像機密的除外）；聊天室、手機和 `change_request_status` 只列名稱。回傳 `server`（值已遮蔽）與 `revision` |
| `mcp_servers_set_enabled` | `name`、`enabled`、`user_instruction` | 開啟或關閉其中一個 Server |
| `memory_save` | `path`、`text`、`expected_modified`、`workspace_path=""`、`user_instruction` | 整份寫入一個 `memory_list` 列出的指示檔；`expected_modified` 是當時拿到的 `modified`（新檔案為 0），之後檔案有變動就回傳 `MEMORY_FILE_CONFLICT`。被取代的內容會保留給 `memory_restore` |
| `memory_restore` | `path`、`expected_modified`、`workspace_path=""`、`user_instruction` | 還原上次儲存前的版本（再還原一次即可復原） |
| `skills_create` | `name`、`description`、`user_instruction` | 在共用技能庫建立一個技能。回傳 `skill` |
| `skills_save` | `name`、`fields`、`body`、`expected_revision`、`user_instruction` | 編輯 Navide 建立的技能：要改的 frontmatter `fields` 與完整的 `body`；`expected_revision` 過期時回傳 `SKILL_CONFLICT` |
| `skills_delete` | `name`、`user_instruction` | 刪除 Navide 建立的技能（移到系統垃圾桶） |
| `skills_migrate_native` | `real_path`、`user_instruction` | 把 CLI 自己的技能移進共用技能庫，原位置留下連結 |
| `skills_restore_native` | `name`、`user_instruction` | 把移過來的技能移回原處 |
| `group_chat_create` | `name`、`members`、`workspace=""`、`commander_kind=""`、`commander_ref=""`、`budget_per_hour?`、`max_rounds?`、`offline_policy=""`、`summary_writer=""`、`user_instruction` | 建立群組對話；沒有指定主持時由第一位成員主持。回傳 `chat` |
| `group_chat_update` | `id`、`changes`、`user_instruction` | 變更 `name`、`commander_kind`、`commander_ref`、`budget_per_hour`、`max_rounds`、`offline_policy` 或 `summary_writer` |
| `group_chat_members` | `id`、`add?`、`remove?`、`modes?`、`user_instruction` | 新增或移除成員，或設定成員的模式（`all` 或 `mention`） |
| `group_chat_delete` | `id`、`user_instruction` | 刪除群組對話與其中的訊息 |
| `commander_create` | `name`、`agent=""`、`workspace=""`、`duty=""`、`account_id=""`、`model=""`、`effort=""`、`icon=""`、`color=""`、`pane_id=""`、`user_instruction` | 跟「建立指揮官」對話框一樣建立指揮官。沒給 `pane_id` 就開一個新分格（沒有開著的 Navide 視窗時會先開一個）；這個分格當不成指揮官時會再關掉。給了 `pane_id` 就把那個分格變成指揮官，卡片會寫出有幾個頻道綁定和排程會移過去 |

開啟或關閉技能請用 `skills_set_delivery` 的 `enabled`。

#### 系統排程、Webhook 觸發、聊天室綁定、額度切換與分享

一樣經過上面的關卡、接受 `user_instruction`。`scheduler_system_list`、`pipeline_webhook_list` 與 `share_import_preview` 只讀取，不需要指令。回傳內容一律不含 Webhook 金鑰或 GitHub secret。

| Tool | 參數 | 作用 |
|---|---|---|
| `scheduler_system_list` | — | 列出這台電腦的 crontab 項目與 macOS 代理程式，與排程面板顯示的相同。只有 `managed` 為 true 的代理程式可以變更 |
| `scheduler_system_set_enabled` | `kind`、`target`、`enabled`、`user_instruction` | 啟用或停用一個 crontab 項目（`kind: "crontab"`，`target` 為它的 `raw` 原始行）或代理程式（`"launchagent"`，它的 label）。影響整台電腦；確認卡會列出要執行的指令，認得出是金鑰或密碼的引數會遮住 |
| `scheduler_system_remove` | `kind`、`target`、`user_instruction` | 永久刪除一個：代理程式會被停用並刪除 plist。計入一則指令可刪除的數量 |
| `pipeline_webhook_list` | — | 列出 Webhook 觸發與狀態、以及 Navide 是否接受 webhook。不列出金鑰 |
| `pipeline_webhook_create` | `name`、`pipeline_id`、`kind="webhook"`、`workspace_path=""`、`events?`、`fields?`、`per_minute?`、`per_day?`、`approval_timeout_min?`、`no_gate=false`、`form_public=false`、`user_instruction` | 建立一個關閉中的觸發，它開跑的 run 每個工具呼叫都會等使用者確認。帶 `no_gate`（不經核准就開跑）時，卡片會寫出外部送來的訊息會直接讓 agent 開工、不會先問；帶 `form_public`（可從這台電腦以外開啟的表單）時，會寫出任何拿到網址的人都能填寫。金鑰不會回傳：使用者在 Navide 的 Webhook 設定裡更換金鑰才看得到。回傳 `trigger`、`problem` 與 `note` |
| `pipeline_webhook_set_enabled` | `id`、`enabled`、`user_instruction` | 開啟（需要可以執行的流程，否則 `BINDING_REFUSED`）或關閉一個觸發 |
| `pipeline_webhook_set_unattended` | `id`、`unattended`、`user_instruction` | 開啟或關閉「無人值守」。開啟（`webhook.unattended_on`）的卡片會寫出外部送來的訊息會直接讓 agent 開工、不會先問；聊天軟體傳來的指令一律拒絕，卡片只在 Navide 視窗出現 |
| `pipeline_webhook_rotate` | `id`、`user_instruction` | 更換觸發的金鑰或 GitHub secret，舊的立即失效。新的不會回傳 |
| `channels_unbind_many` | `pane_ids`、`user_instruction` | 一次解除多個分格的聊天室綁定。每個綁定是一個項目，使用者可以逐項核准，且每項都計入一則指令可刪除的數量 |
| `cli_failover_set_policy` | `mode`、`user_instruction` | 設定額度耗盡時的帳號切換：`off`、`notify` 或 `auto`。回傳 `policy` |
| `share_rekey` | `link_id`、`user_instruction` | 用一條指向相同內容的新連結取代分享連結（需要 Navide Cloud），舊連結從此打不開。回傳新的 `url` |
| `share_export` | `selection`、`name=""`、`description=""`、`user_instruction` | 把選取的 Prompt 技能、MCP 伺服器、技能與指示檔做成設定包。不寫入任何檔案：設定包在回傳內容裡。秘密值不會放進去，MCP 伺服器 args 或 URL 裡看起來像金鑰的值會被遮掉；卡片和 `masked_keys` 會說遮了幾項，匯入的人要自己補上 |
| `share_import_preview` | `bundle` | 逐項列出匯入會做什麼。不寫入任何東西 |
| `share_import_apply` | `bundle`、`selection`、`user_instruction` | 匯入選取的項目，每項使用者都可以逐項核准。設定包帶有 stdio MCP 伺服器時是 `share.import_command`，卡片會顯示它在這台電腦執行的指令 |

#### Navide 外掛

同一個閘門、同一個 `user_instruction`。`plugins_pack_list` 與
`marketplace_testplace_manage` 的 `versions`、`codes` 只讀取。每項修改都由視窗按鈕所用的同一個函式執行。

| 工具 | 參數 | 作用 |
|---|---|---|
| `plugins_enable_all` | `include_user_stopped`、`user_instruction` | 設定裡的「全部恢復」：把各開關恢復成停止前的狀態，並重新啟用這次停止的外掛。預設只恢復不是使用者自己停掉的；`include_user_stopped: true` 連使用者自己停掉的也恢復，卡片會分開列出。回傳 `resumed` 與 `failed`（外掛 id） |
| `plugins_set_network_strict` | `plugin_id`、`strict`、`user_instruction` | 開啟或關閉外掛的「只允許已宣告的網路主機」。關閉（`plugin.network_off`）的卡片會寫出這個外掛可以連到任何網站；聊天軟體傳來的指令一律拒絕，卡片只在 Navide 視窗出現。這個開關只在 Guard 總開關開著時才有作用，回覆會帶 `guard_master` |
| `plugins_set_prerelease` | `plugin_id`、`enabled`、`user_instruction` | 開啟或關閉外掛的「接收預覽版」；不會安裝任何東西 |
| `plugins_set_notify_agents` | `plugin_id`、`allowed`、`user_instruction` | 開啟或關閉外掛的「通知 agent 分格」；只限宣告 `agentNotify` 的外掛。開啟（`plugin.notify_agents_on`）的卡片會寫出這個外掛可以把訊息送進 agent，關閉是 `plugin.notify_agents_off` |
| `plugins_restart` | `plugin_id`、`user_instruction` | 重新啟動外掛；等待重新啟動的更新會切換上來 |
| `plugins_pack_list` | — | 已安裝的外掛組合：`id`、`version`、`members`、`installedByPack` |
| `plugins_pack_remove` | `pack_id`、`members=[]`、`user_instruction` | 解除安裝組合；其中的外掛會保留，除非列在 `members`（只能是它的 `installedByPack`）。計入一則指令可做的刪除數 |
| `plugins_dev_reload` | `plugin_id`、`user_instruction` | 重新載入從開發資料夾載入的外掛。權限或背景程式有變動時，卡片會列出這次重新載入會給它的權限，核准就是使用者的同意（記錄為使用者核准的 agent 請求）；核准前不會卸載任何東西，核准前資料夾又有變動或換了位置就不會重新載入。卡片會列出資料夾，是其他程式加進來的也會註明。帶 `user_instruction` 時，已信任的資料夾直接重新載入，使用者收到的結果摘要會列出給了哪些權限；其他程式加進來的資料夾一律用卡片確認 |
| `plugins_dev_remove` | `plugin_id`、`user_instruction` | 從 Navide 移除開發資料夾；資料夾和裡面的檔案都留在磁碟上。計入一則指令可做的刪除數 |
| `marketplace_testplace_join` | `code`、`user_instruction` | 用使用者給的邀請碼（`tpi_`）或公開測試碼（`tpc_`）加入測試。代碼不會出現在確認卡、回傳或紀錄裡 |
| `marketplace_testplace_leave` | `plugin_id`、`user_instruction` | 退出測試；已安裝的版本會保留 |
| `marketplace_testplace_manage` | `plugin_id`、`action`、`code_id=""`、`version=""`、`user_instruction` | 使用者自己的外掛：`versions`、`codes` 只讀取（不含代碼本身）；`code-revoke` 撤銷代碼 `code_id`；`promote` 把測試版 `version` 送進市集審核，卡片會說明通過後所有人都能安裝。建立代碼由使用者自己按（`USER_ONLY`） |

#### Navide 視窗與 App

同一道閘門、同樣的 `user_instruction`。`settings_app_update_status` 與
`settings_app_update_check` 不需確認。每項修改都由視窗自己的按鈕或選單所用的同一個函式執行；
這些 ui 動作在 `ui_invoke` 會被拒絕（`ui_dedicated_tool`）。

| 工具 | 參數 | 作用 |
|---|---|---|
| `settings_app_update_status` | — | Navide App 的更新狀態（`status`、`currentVersion`、`availableVersion`、`percent`）與更新設定 |
| `settings_app_update_check` | — | 立即檢查 Navide 新版本；不會下載 |
| `settings_app_update_download` | `user_instruction` | 開始下載檢查找到的新版本（`app_update.download`）；用 `settings_app_update_status` 追進度。沒有可下載的版本時回 `NOT_AVAILABLE` |
| `settings_app_update_install` | `user_instruction` | 重新啟動 Navide 以安裝已下載的版本（`app_update.install`）。所有分格都會中斷：先送出回覆與給使用者的摘要，幾秒後才重新啟動。沒有已下載的版本時回 `NOT_READY` |
| `settings_app_update_set` | `settings`、`user_instruction` | 修改更新設定：`autoCheck`、`autoDownload`、`autoInstallOnQuit`、`notifyOnCheckFailure`、`retryDownload`（布林值）、`channel`（`stable`/`beta`）、`checkFailureThreshold`（1-10）、`downloadRetryCount`（0-5）、`installTimeoutSeconds`（5-120）。`app_update.settings`；把頻道改成 `beta` 是 `app_update.channel_beta`，卡片會說明 beta 版沒有經過完整驗證 |
| `workspace_reorder_tabs` | `order`、`workspace=""`、`user_instruction` | 重新排列工作區的分頁（每個分頁 id 各一次）；`tab.reorder` |
| `window_detach_group` | `group`、`workspace=""`、`user_instruction` | 把分頁（id 或名稱）移到自己的視窗；`window.detach_group` |
| `cli_minimize_pane` | `target`、`minimized`、`pane_id=""`、`user_instruction` | 把分格縮到側邊欄或還原；`pane.minimize` / `pane.restore` |
| `cli_collapse_pane` | `target`、`collapsed`、`pane_id=""`、`user_instruction` | 收合或展開分格；`pane.collapse` / `pane.expand` |
| `cli_mute_pane` | `target`、`muted`、`pane_id=""`、`user_instruction` | 把分格的通知靜音或取消靜音；`pane.mute` / `pane.unmute` |
| `workspace_recent_pin` | `path`、`pinned`、`user_instruction` | 在最近的工作區固定或取消固定；`workspace.pin` / `workspace.unpin` |
| `workspace_recent_remove` | `path`、`user_instruction` | 從最近的工作區清單移除；資料夾不受影響。`workspace.remove`，計入一則指令可做的刪除數 |

### CLI 權限

| Tool | 參數 | 功能 |
|---|---|---|
| `cli_permission_settings` | `yolo`、`workspace_path`、`reason`、`user_instruction` | 讀取或變更那個「讓 CLI 略過權限詢問」的全域開關。不帶參數呼叫就只是讀；`yolo=false` 直接關掉。`yolo=true` 會當成 `settings_set("agentTeam.yolo", true)` 處理並回傳它的結果：帶使用者本人指令的收據就直接寫入，否則由使用者在確認卡上確認。已開著的分格要重開才會生效。回傳視窗自己的 `{ok, result, error}`，`result` 是 `{yolo, agents}`，`agents` 每個 CLI 廠商一筆 —— `{agent, mode, skipFlag}`。`ok` 為 false 帶 `error_code: "ui_no_window"` 代表沒有 Navide 視窗可以問 |

「Yolo」是 Navide 對「Spawn 時傳給 CLI 的權限略過旗標」的稱呼（Claude 的
`--dangerously-skip-permissions`，以及各廠商的對應旗標）。把它打開，意思是 Navide 起的
那些 CLI 在編輯檔案、執行 Shell 指令、發網路請求之前不再詢問，改成自己判斷。這是使用者
自己要做的決定 —— 不要為了讓自己的工作越過一個詢問而去打開它。

**它不是 Pipeline 範圍，也不是 Workspace 範圍。** 它是整個 App **唯一一份**設定，存在
使用者設定裡，而且每一條啟動 CLI 的路徑都會讀它：手動開的分格、Pipeline 的 Slot、
視窗內建的 CLI 面板、恢復與還原，全都一樣。變更只對**之後**啟動的 CLI 生效 —— 已經在跑
的行程保留它啟動時帶的旗標，所以關掉它並不會回頭影響一個已經在跑的分格。這裡的
`workspace_path` **純粹是定址用**：它決定要問哪個視窗，不是決定變更套用到哪裡。每個視窗
給的答案都一樣，透過任何一個視窗寫入也會影響全部，所以它預設是呼叫端分格所在的視窗，
而一個沒有分格又什麼都不指名的呼叫端，就是拿到當下開著的任何一個視窗。這個設定沒有
「換一個路徑就能拿到的專案版本」。

**只讀 `yolo` 會誤導你。** 每個廠商有自己的 `mode`，而且它**蓋過**全域開關：`inherit`
跟著全域走，`force-on` 與 `force-off` 則不理它。所以 `yolo: true` 不代表每一家 CLI 都會
略過，`yolo: false` 也不代表沒有一家會。單一 CLI 的答案在 `agents[].skipFlag` —— 那是
該廠商此刻真的會被帶著啟動的旗標，空字串代表不帶。完全沒有略過旗標的廠商（grok、
opencode、pi）不管開關怎麼設都永遠是空的。

### 設定

| 工具 | 參數 | 用途 |
|---|---|---|
| `settings_list` | `category`, `tier`, `query` | 列出 agent 看得到的設定，每項是 `{key, title, category, tier, scope, settings_path, description, type, range, unit, default, value, safer, agent_access}`。c 層設定沒有 `type`、`default`、`value` |
| `settings_get` | `key` | 跟列表同樣格式的一項，加上最近 3 筆變更（`recent_changes`） |
| `settings_set` | `key`, `value`, `reason` | 改一項設定。a 層：`{status: "applied", previous, value, change_id}`。b 層：`{status: "needs-user", approval_id, expires_at}`。c 層：`error_code: "settings_human_only"` 並附 `settings_path` |
| `settings_reset` | `reason`，`key` 或 `change_id` | 改回預設值（`key`），或復原某一筆變更（`change_id`）；分層判斷和 `settings_set` 一樣 |
| `settings_request_status` | `approval_id`, `wait_s` | b 層變更的進度：`pending`、`completed`（附 `change_id`）、`rejected`、`failed`、`expired` |

agent 能碰到的設定都列在同一份登錄表（`settings_registry.py`），附型別、範圍、預設值與層級；
沒列的 key 對這些工具來說不存在，所以使用者的設定文件不會被整份改寫。改之前先問使用者：
`reason` 必填，而且會顯示給使用者看。

- **a 層**：只影響使用者自己的使用體驗、隨時改得回來（卡住程序提醒、測試 worker 上限、資源提醒等）。直接寫入。每個主視窗都會顯示誰把什麼從多少改成多少，附「復原」按鈕；變更記在設定稽核紀錄裡，用 `settings_reset` 帶 `change_id` 也能復原。
- **b 層**：影響其他分格、成本、安全或外部服務（自動回收、同時執行的 CLI 上限、Navide 外掛上限、排程與 Pipeline 上限、聊天訊息頻率、訊息紀錄保留天數、Guard、權限略過 `agentTeam.yolo` 與各 CLI 的 `agentTeam.cliPermission.<cli>`、Guard 允許例外 `guard.allow_prefixes`）。值不會變：主視窗會顯示標示「由 Agent 填寫」的草稿，使用者在那裡確認或拒絕。用 `settings_request_status` 追蹤。
- **c 層**：信任、配對與金鑰（信任的 SSH 主機與容器、裝置、憑證、App Lock）。任何工具都不能改，也絕不回傳值；請用 `ui_invoke` 的 `ui.settings.open` 幫使用者打開設定頁。
- **Guard**（`guard.enabled`）是 Guard 總開關：關閉時不檢查 agent 執行的指令、外掛的網路限制停用、無人值守的 Webhook 也不經過檢查。它底下的**檢查危險指令**（`guard.commands_enabled`）可以單獨切換指令檢查，下面幾項也能各自切換，使用者沒關過就是開著：
  - **收到別的訊息後再問一次**（`guard.recheck_enabled`）。
  - **遮住金鑰和密碼**（`guard.mask_enabled`）：傳到聊天軟體和已配對手機的內容，和傳送失敗的紀錄。
  - **AI 審查用你自己的設定**（`guard.review_enabled`）。編輯器的 AI 改寫讀取專案內容時也照這項。
  - **查看 Git 時不執行專案的程式**（`guard.git_enabled`）。關閉後，查看專案的 Git 時也可能連線。`guard.review_enabled` 開著時，AI 審查自己的讀取仍受保護。

  全部不論開或關都只能在電腦上切換：任何聊天軟體傳來的指令都會被拒絕（`not-from-a-chat`），使用者在分格裡打的指令會直接切換，沒有指令時由使用者在 Navide 視窗確認，不會送到聊天。

有 `safer` 的設定依方向分層：往安全的方向改（降低上限、延長保留天數）會當成 a 層直接生效，反方向則要使用者確認。只有 CLI 分格可以改設定（否則回 `pane-caller-required`），紀錄才寫得出是哪個分格。請求存在記憶體裡，後端重啟就會清掉。這些工具只處理這台機器的設定。

### 介面上已有的變更

這些工具做的是使用者在 Navide 視窗裡本來就能做的變更。每一個都有選填的 `user_instruction`，並且都經過同一道變更閘門：

- **帶有效的 `user_instruction`**（使用者親口對你這個分格下的指令所附的憑據 id：允許聊天裡的 Telegram 訊息，或用 `"local"` 代表使用者最近一次在這個分格打的字）：直接執行。執行紀錄會留下指令原文，並回報摘要到指令來源。
- **沒有憑據**，或憑據不成立（別的分格的、超過 30 分鐘、轉述超過 3 手）：先問使用者。回應是 `{ok: true, status: "pending_confirmation", request_id}`，Navide（和綁定的 Telegram 聊天）會出現確認卡，用 `change_request_status(request_id, wait_s)` 查使用者的決定。同一則指令刪除超過 20 筆，或改到你分格工作區以外的東西，也一樣先確認。

執行成功的回應是 `{ok: true, status: "executed", ...}`，加上下表列出的欄位。

| 工具 | 參數 | 用途 |
|---|---|---|
| `share_extend` | `link_id`, `ttl_days=7`, `user_instruction` | 讓一條分享連結從現在起再開 `ttl_days` 天（1～30）（需要 Navide Cloud） |
| `share_revoke_all` | `user_instruction` | 撤銷這個帳號的所有分享連結（需要 Navide Cloud） |
| `cli_account_rename` | `agent`, `profile_id`, `name`, `user_instruction` | 幫一個 CLI 帳號改名；`"__default__"` 是內建的 Default；`""` 清掉名稱。回應帶 `name` |
| `cli_account_reorder` | `agent`, `slot_ids`, `user_instruction` | 自動切換時嘗試帳號的順序；`[]` 改回依剩餘額度排序。回應帶 `slotOrder` |
| `workspace_set_display_name` | `display_name`, `workspace_path=""`, `user_instruction` | 工作區顯示的名稱；`""` 改回資料夾名稱。資料夾本身不會改名 |
| `cli_reorder_pane` | `target` 或 `pane_id`, `before`, `user_instruction` | 把一個分格移到 `before` 分格的位置（同一個工作區、同一個分頁），跟在側欄拖曳一樣 |
| `plugins_settings_set` | `namespace`, `name`, `key`, `value`, `user_instruction` | 已安裝外掛宣告的一項設定，寫法跟外掛的設定表單相同。外掛的密鑰不算設定，這裡碰不到 |
| `plan_delete` | `rel_path`, `workspace_path=""`, `user_instruction` | 刪除計畫（移到系統垃圾桶） |
| `plan_set_archived` | `rel_path`, `archived`, `workspace_path=""`, `user_instruction` | 封存計畫，或取消封存 |
| `plan_rename` | `rel_path`, `new_name`, `workspace_path=""`, `user_instruction` | 計畫檔改名；`new_name` 的格式像 `release-notes_3fa2c1.html` |
| `plan_set_pinned` | `rel_path`, `pinned`, `workspace_path=""`, `user_instruction` | 把計畫釘選在計畫列表最上方，或取消釘選。釘選只存在這台機器；開著的計畫列表會立刻更新 |
| `devices_block` | `device_id`、`reason=""`、`user_instruction` | 封鎖另一台電腦，和帳號視窗的「封鎖」相同：所有規則之前先拒絕它 |
| `devices_unblock` | `device_id`、`user_instruction` | 解除封鎖；那台電腦回到規則判斷，預設拒絕 |
| `devices_unpair` | `device_id`、`user_instruction` | 取消和另一台電腦的配對並通知它；封鎖不受影響。不能是這台電腦（`forbidden`） |
| `devices_defer` | `device_id`、`user_instruction` | 對等待決定的已配對電腦說「暫不處理」；它能使用的範圍不變 |
| `devices_rebuild_trust` | `user_instruction` | 這台電腦讀不到信任紀錄時重新開始；所有配對都會清除 |
| `guard_rules_change` | `action` 與它的參數、`reason`、`user_instruction` | 照設定 → 安全的做法改 Guard 的一條規則。`action` 是 `rules.add`（`kind`、`pattern`、`level`、`note`）、`rules.remove`（`id`）、`terminal.set_category`（`id`、`enabled`）、`add_pattern`（`kind`、`pattern`）、`remove_pattern`（`id`）、`add_exemption`（`rule`、`pattern`）、`builtin.set_level`（`id`、`level`）或 `branches.remove`（`name`）。讓 Guard 更嚴的變更直接寫入（`status: "applied"`）；放寬 Guard 的變更以 `guard_allow.<action>` 走變更閘門。它不會開關 Guard |
| `plan_edit_note` | `rel_path`, `note_id`, `text`, `workspace_path=""`, `user_instruction` | 修改使用者寫的審閱備註 |
| `plan_delete_note` | `rel_path`, `note_id`, `workspace_path=""`, `user_instruction` | 刪除一則審閱備註 |
| `plan_edit_todo` | `rel_path`, `todo_id`, `content`, `workspace_path=""`, `user_instruction` | 修改一個待辦的文字（狀態仍用 `plan_update_todo`） |
| `plan_delete_todo` | `rel_path`, `todo_id`, `workspace_path=""`, `user_instruction` | 刪除一個待辦 |

這裡的 `plan_*` 工具由 Plans 外掛 1.4.0 以上執行；外掛較舊時回 `PLUGIN_UPDATE_REQUIRED`，什麼都不改。跟這台機器信任什麼有關的變更（配對、裝置、憑證、金鑰、App Lock、同步），就算帶憑據也一律拒絕：只能由使用者本人在視窗裡改。

## Resources

三個唯讀 URI。Resource 是 Client 代表使用者去列出與讀取的 —— 把某個 Resource 附進
對話是「人」的動作，不是 Agent 被說服去做的事 —— 所以這三個一律唯讀，而且每一個都
是既有 Tool 所服務資料的另一種呈現，不是第二套實作。

| URI | 名稱 | 回傳什麼 |
|---|---|---|
| `navide://workspace/plans` | `workspace_plans` | `{workspace_path, plans}` —— 你的 Workspace 底下 `.agent-team/plans/` 的 Plan 文件索引，跟 `plan_list` 回傳的是同一份清單，以 JSON 呈現 |
| `navide://workspace/plan/{rel_path}` | `workspace_plan` | 單一份 Plan 文件：`{rel_path, meta, html}`，經由 `plan_read` 自己的路徑防護讀取 |
| `navide://panes` | `panes` | 你可以傳指令過去的 CLI 分格，跟 `cli_list_targets` 回傳的是同一份名冊，以 JSON 呈現 |

Resource 讀取的驗證方式與 Tool 呼叫完全相同：解析的是同一個呼叫端，沒接線的呼叫端
也以同樣方式被拒絕。兩個 Workspace Resource 取的是呼叫端自己的 Workspace，沒有任何
參數可以指名別的專案，所以它們是給分格呼叫端用的 —— 外部 Client 沒有分格身分，
也就沒有可供解析的 Workspace。

**`rel_path` 只吃單一 URI 區段。** SDK 的 Template 參數是用 `[^/]+` 比對的，所以它
帶不了原始的 `/`：裸檔名可以直接用，完整的 `.agent-team/plans/<file>` 形式則必須
Percent-encode（`.agent-team%2Fplans%2F<file>`）。這個值會在解析之前先被 decode，而
這正是那道防護有實質作用、而不只是裝飾的原因 —— `%2E%2E%2F` 到達檔案系統時就是
`../`，`plan_read` 會拒絕任何離開 plans 子樹的路徑。

## Prompts

三個給**使用者**填的樣板，不是寫給模型看的說明：Client 會把它們呈現給人，通常是
一個斜線指令，回來的內容會被插進他的訊息裡。所以每一個都渲染成一段填好、送出後
本身就站得住的指示。

| Prompt | 參數 | 它要求什麼 |
|---|---|---|
| `delegate_to_pane` | `target`、`task` | 用 `cli_send` 把 `task` 送給 `target` 這個 CLI 分格，然後停下來等它回覆，而不是自己動手做 —— 位址不在名冊裡就先跑 `cli_list_targets`，並且回頭問使用者指的是哪個分格，而不是自己猜一個相近的名字。送出的訊息裡會要求 `target` 做完之後用 `cli_send` 回報 |
| `start_pipeline` | `task` | 為 `task` 啟動這個 Workspace 的 Pipeline 執行 —— 但要先讀 `pipeline_status` 確認沒有一輪已經在跑、讀 `pipeline_list` 看會開出哪些 Stage，把「即將開出什麼」講給使用者聽（這會消耗 CLI 額度），等他說開始。之後回報這一輪是不是真的啟動了，沒有的話說出視窗給的理由 |
| `review_plan` | `rel_path` | 先用 `plan_read` 讀 `rel_path` 這份 Plan 文件，然後以審查者的角度走一遍，並對照程式碼查核它做出的宣稱。每一項發現都用 `plan_add_note` 記在文件本身上（一項一則、具體到可以據以行動），而不是只在對話裡講，最後再說這份 Plan 依現況是否可以核准 |

## 分格的 id 活得比分格久

CLI 分格的連線 URL 只在分格生成的那一刻寫入一次，CLI Process 只要還活著就一直
帶著它。裡面的 `pane=<id>` 是那一刻的分格 id —— 而分格 id 屬於分格本身，不屬
於裡面的 Process。重載視窗、把 Run Group 拆出去、或把它收回來，都會用同一個還在跑
的 CLI 重建一個分格並發給它新的 id，於是 URL 裡留下的是舊的那個。

那個舊 id 仍然有效。視窗會記下它去了哪裡，所以帶著舊 id 的呼叫會以「這個 Process
實際附著的分格」的身分被回答：`plan_*` 預設的 Workspace 一樣、`cli_list_targets`
裡的 `you` 一樣、`cli_send` 用來判斷裸名與自寄的身分也一樣。重載兩次也不會斷鏈 ——
每一跳都會被壓平到當前的分格 —— 而且 id 永遠不允許跟著分格跨到別的 Workspace。

id 不只是身分，也是一個位址。`cli_send`、`cli_send_and_wait`、`cli_read_log`、
`cli_get_status`、`cli_wait_idle` 都吃一個 `pane_id`，用來取代它們原本的位址參數；
當一個 Workspace 裡有兩個分格同名時，這是唯一搆得到其中某一個的辦法 —— 同時對應
到兩者的名稱會以 `ambiguous-target` 被拒絕，而不是隨便猜一個。它走的是同一張表，所
以一個撐過重載或 detach 的 id，會定址到它一路跟過去的那個分格。它撐不過的是用一個
**全新**的 CLI 重建出來的分格：那條路徑不會宣告任何舊 id，於是那些 Tool 會回
`unknown-pane-id` —— 意思是「去 `cli_list_targets` 讀一個新的 id」，不是「那個分格
不見了」。遠端分格的 id 是另一台機器的名冊鑄出來的，不算這裡的 id，所以跨裝置的目
標仍然要用名稱定址。

分格的[Push 通道](inter-cli-messaging.md#push-通道)大致也是這樣跟著走，但有一個例外。
重載視窗會保留通道，Run Group 從拆出的子視窗收回來也會。**拆出（detach）**則不會：
交出分格的那個視窗會在接收端認領它之前就先釋放分格、連同通道一起，所以被拆出的
分格會回到「用打字送訊息」的舊行為，直到它的 CLI 重新啟動為止。claude 分格不受影
響：它的 hook 會在下一次回合結束時自行重新掛上。

「哪個 id 被哪個取代」是由 Navide 視窗宣告的，而且會被直接採信 —— 因為 detach 時被
宣告的那個 id 本來就還活著、而且屬於正在放手的那個視窗，所以「宣稱一個仍活著的
分格」與「合法的交接」在後端無法分辨，只會記 log 而不會拒絕。真正不可逆的那件事則
另外擋掉：只要還有連線中的視窗在鏡射某個分格，它的推送通道就不會被任何人拿走。

有一個已知情況會在沒有實際交接的前提下印出那則警告：主視窗在某個 Run Group 已被拆
出時重載，它會在得知該 Group 已經在別處之前就先還原那個 Group 的分格，因而短暫地
宣告了子視窗的 id。一旦主視窗被告知就會自行修正，而子視窗的 Push 通道從頭到尾不會
被拿走。

仍然會被拒絕的，是一個什麼都指不到的 id：分格已經關閉，或擁有它的視窗離開夠久已
被遺忘。此時沒有任何身分可以代表，因此這個 Endpoint 上的每個 Tool 都會回
`this pane's id is stale`，解法是重新開啟該分格。（這跟上面排隊訊息上的 `stale`
是不同的字：那個只是說訊息已經等了超過兩分鐘。）

這跟下面的 Tool **清單**不是同一個問題。清單是 Client 連線當下拍下的快照，Navide
無從更新；id 則是 Navide 每次呼叫都重新解析的。

## Tool 清單只讀一次

MCP Client 會在連線時向 Server 索取一次 Tool 清單，而 Navide 的 `/plan-mcp` 之後
永遠不會改動它。因此**Client 在那一刻看到什麼，就一直留著什麼**：

- **CLI 分格** 會在它的 CLI Process 啟動時把清單拍成快照。Navide 更新時就已經在跑
  的分格，講話的對象是一個不復存在的 Backend；請重新開啟該分格，才能取得較新版
  Navide 新增的 Tool 或參數。
- **外部 Client** 會保留它的清單，直到你重新連線為止。反正 Connection URL 會隨著
  重新啟動而改變（Port 是啟動時挑的），所以這件事通常會自己解決。

升級之後 Navide 會說一次，就在狀態列的公告串流裡：一則「MCP tools may have
changed」項目，指出它取代的是哪個版本。它只在這次 Backend 確實以不同於上一次的版
本啟動時才出現 —— 全新安裝時不會，一般重新啟動時也不會。

### 為什麼 Navide 不乾脆通知 Client

協定其實有對應的做法 —— Server 宣告 `tools.listChanged` capability，之後在它的
Tool 集合改變時送出 `notifications/tools/list_changed`，而會處理它的 Client 就會在
Session 中途重讀清單。Navide 不能用它，有兩個彼此獨立的原因。

**這個 Transport 沒有地方可以推。** `/plan-mcp` 以 stateless 模式執行 streamable
HTTP 並回應 JSON：Transport 是每個請求建立又拆掉的，不會有任何 Stream 保持開啟。
在那種組態下，由 Server 發起的通知沒有路徑可以抵達 Client —— MCP SDK 會把它送往一
條長壽的 Stream，找不到，然後丟棄。要讓它送得到，就得改跑 Session 導向的模式，而
那正是這個 Endpoint 刻意不採用的狀態。（2026-07-28 版的規格移除了協定層級的
Session，並把這些通知移到由 Client 開啟的 `subscriptions/listen` Stream 上 ——
不論哪一種，都是一條保持開啟的 Stream。）

**有一半的 CLI 會忽略它。** 依各 Client 自己的原始碼或文件查核，2026-08-17：

| CLI | 收到 `list_changed` 會重讀 Tool 清單嗎？ |
|---|---|
| Claude Code | 會，自 2.1.0 起 |
| GitHub Copilot CLI | 會 |
| OpenCode | 會 |
| Grok | 會 |
| Codex CLI | 不會 —— 記錄該通知然後什麼也不做 |
| Cursor（`cursor-agent`） | 不會 —— 要用 `/mcp` 手動重新整理 |
| Qwen Code | 不會 —— 這個 fork 拿掉了上游 Gemini CLI 有的處理器 |
| Kimi CLI | 不會 —— 完全沒有通知處理 |

而且無論如何也沒有什麼好通知的：`/plan-mcp` 的每個 Tool 都在 import 時註冊，而這
組集合在 Backend 執行期間永遠不變。重新開啟分格就是全部的解法，這也是為什麼它被
寫成文件，而不是用工程手段繞過。

## CDP debug（逃生口）

Settings → MCP → External access 底下另有一個 **Chrome DevTools Protocol**
開關（[`src/main/cdp-debug.ts`](../../src/main/cdp-debug.ts)，設定位於
`userData/cdp-debug.json`）。啟用它需要重新啟動 App —— Electron 只有在 App
ready 之前設定 `--remote-debugging-port` 才會採納 —— 而且該 Debug Port 只綁定在
`127.0.0.1`。

這是備援手段，不是主要的整合路徑：凡是上面 Tool 目錄涵蓋得到的，都請用 Tool
目錄。CDP 存在是為了那些涵蓋不到的事 —— 對實際算繪出來的視窗截圖，或驅動沒有
註冊 `ui.*` Action 的東西。因為它能做的事（見下文），請把它當成最後手段。

## 安全模型

| 啟用這個…… | ……代表 |
|---|---|
| **Allow external MCP clients** | 只要開著，這台機器上任何執行中的東西都能控制 Navide：Spawn 與關閉分格、對任何已開啟 Workspace 中的任何 CLI 分格送出指令、開啟 Plan／Git／Pipeline 視窗，以及讀取另一個分格的對話記錄。 |
| **CDP debug** | 只要開著，這台機器上任何執行中的東西都能在 Navide 的 Renderer 內執行任意程式碼 —— 完整的遠端偵錯存取權，不受任何 Tool 契約限制。 |

實務注意事項：

- 兩個開關都只綁定 `127.0.0.1` —— 不會暴露到 LAN 或遠端 —— 但在共用機器上，
  「這台機器」包含其他每一個本機使用者帳號，以及每一個以你的身分執行的 Process。
- 外部 Token 是 Bearer Secret：任何人只要拿到 Connection URL，在你重新產生
  Token 之前都擁有完整的外部存取權。它以明文儲存在 App Data 目錄下的
  `plan_mcp_auth.json`。
- 透過這些 Tool 進行的檔案系統寫入，仍受 Backend 其餘部分所用的同一道路徑防護
  約束（`fs_service._resolve_safe`）—— Plan 相關 Tool 只能寫入某個 Workspace 的
  `.agent-team/plans/` 之內。UI Action 與 CDP 沒有等價的 Sandbox：UI Action 會做
  它在 `App.vue` 中的 Handler 所做的任何事，而 CDP 則是不受限制的程式碼執行。
- 用完那些需要它們的工作之後，請把外部存取與 CDP 關回去；兩者都不該預設一直開著。

另見：[隱私與資料流](privacy.md)，說明 Navide 一般性的 Local-first 資料立場；
以及 App 內 Settings → MCP 底下的「說明」分頁，說明每個分格自動具備的那兩個
方向。
