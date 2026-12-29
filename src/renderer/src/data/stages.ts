// Pipeline stage type definitions and utility functions.
// The actual stage data is loaded dynamically from the backend via useStages().

import { i18n } from '@navide/plugin-ui/foundation'
import { builtinTextForUi } from '../lib/builtinPipelineText'
import { MSG_START, MSG_END, MSG_INJECTED_PREFIX, MSG_ENVELOPE_PREFIX, MSG_NOTICE_PREFIX, MSG_FORMAT_PREFIX, MSG_FALLBACK_PREFIX, MSG_SPAWN_FAILED_PREFIX, MSG_SPAWN_PARTIAL_PREFIX, SPAWN_START, SPAWN_END } from '../lib/agentMessaging'

export type StageId = string
// Derived from the per-vendor specs (agents/index.ts) — no hand-written
// union to drift when a vendor is added.
export type { AgentKey } from '@navide/plugin-shell'
import type { AgentKey } from '@navide/plugin-shell'

/**
 * One participant in a multi-agent parallel stage.
 * Each slot is spawned as a separate pane. Either all slots emit the stage
 * sentinel, OR one designated `isCommander` slot prints ---STAGE-DONE--- to
 * advance the pipeline.
 */
export interface StageSlot {
  agentKey: AgentKey
  roleKey: string
  label: string
  /** Stage-specific body, without the INTERACTION_PROTOCOL prefix.
   *  Use {{task}} as a placeholder for the pipeline task description. */
  kickoffBody: string
  /** When true, this slot is the global Commander for the entire pipeline.
   *  Configured in the stage editor; frontend derives pipeline.globalManager from it.
   *  At most one Commander across all stages. */
  isCommander?: boolean
  /** Values of the slot role's declarative properties (RoleProperty.name →
   *  value). Absent on slots written before properties existed. */
  params?: Record<string, string | number | boolean>
  /** Task category: the step's pane opens on that category's pick from the
   *  task routing table. A set model or effort overrides that field. */
  category?: string
  model?: string
  effort?: string
}

/** Optional per-step pick fields, same key on the wire and in the app. */
const SLOT_ROUTING_FIELDS = ['category', 'model', 'effort'] as const

function slotRouting(s: Record<string, unknown>): Pick<StageSlot, 'category' | 'model' | 'effort'> {
  const out: Pick<StageSlot, 'category' | 'model' | 'effort'> = {}
  for (const key of SLOT_ROUTING_FIELDS) {
    const value = s[key]
    if (typeof value === 'string' && value.trim()) out[key] = value.trim()
  }
  return out
}

export interface Stage {
  id: string
  title: string
  shortTitle: string
  question: string
  description: string
  recommendedRoles: string[]
  // Sentinel string the agent MUST print on its own line to signal "stage done".
  sentinel: string
  /** Whether the pipeline should pause to let the user answer questions from
   *  this stage. */
  allowQuestions?: boolean
  /** Semantic query sent to Context7 to fetch relevant framework docs before
   *  this stage's kickoff. Empty string = skip doc injection. */
  docQuery?: string
  /** Every stage must have at least one slot. */
  slots: StageSlot[]
}

// ── Sentinel constants used by the Manager-mode router ──────────────────────
export const MANAGER_READY_SENTINEL = '---MANAGER-READY---'
export const MANAGER_STAGE_DONE_SENTINEL = '---STAGE-DONE---'
export const ASK_START = '---ASK-START---'
export const ASK_END = '---ASK-END---'
export const REPORT_START = '---REPORT-START---'
export const REPORT_END = '---REPORT-END---'
export const DISPATCH_START = '---DISPATCH-START---'
export const DISPATCH_END = '---DISPATCH-END---'

// The preambles below go to the CLI in the UI language, read when a kickoff is
// assembled so a language switch applies to the next send: zh-TW / zh-CN get
// the Chinese text, every other locale English (the rule builtin kickoffs
// follow, see builtinPipelineText.ts). Sentinels, block markers, field names
// and notice prefixes are the same in both; only the prose is translated.
function uiIsChinese(): boolean {
  return String(i18n.global.locale.value).startsWith('zh')
}

// Inter-CLI messaging protocol — prepended to every pipeline slot kickoff so
// agents know they can message other panes by messagingName. Manual panes get
// no upfront protocol; the delivery envelope carries a one-line reply hint.
export const MESSAGING_PROTOCOL = `[Inter-CLI Messaging Protocol]
你可以與其他 CLI 分格的 agent 互傳訊息。控制訊號必須是裸文字，不可放進 markdown code block。
to: 必須與 ${MSG_START} 寫在同一行。

主動傳訊息給其他 agent 時，輸出：
${MSG_START} to: <對方名稱>
<訊息內容，可多行>
${MSG_END}

要一次廣播給同一個工作區的所有其他 agent，把對方名稱寫成 all（即 ${MSG_START} to: all）。

要傳給「其他工作區視窗」的 agent，對方名稱寫成 <工作區資料夾名>/<對方名稱>，例如：
${MSG_START} to: Agent-Team/reviewer
資料夾名重複時改寫完整路徑（例如 /Users/me/Agent-Team/reviewer）。all 只會廣播給同一個工作區。

收到開頭為 ${MSG_ENVELOPE_PREFIX} <名稱> 的輸入時，那是其他 agent 傳來的訊息；需要回覆就用上述 MSG 區塊指名對方（跨工作區來的訊息，名稱本身就已經帶工作區前綴，照原樣回覆即可）。
訊息送不到時，你會收到開頭為 ${MSG_NOTICE_PREFIX} 的通知，裡面有目標名稱與英文的失敗原因；那是 Navide 發出的，不要回覆它。
無法確認訊息有沒有送達時，通知的開頭是 ${MSG_INJECTED_PREFIX}、後面接的不是 from:，文字跟著介面語言；同樣不要回覆它，先看對方的畫面再決定要不要重送。
你的 turn 出現了 ${MSG_START} 卻沒有解析出任何訊息時，你會收到開頭為 ${MSG_FORMAT_PREFIX} 的通知；照上面的格式重寫即可，同樣不要回覆它。
沒有溝通需求時不要輸出 MSG 區塊。

`

export const MESSAGING_PROTOCOL_EN = `[Inter-CLI Messaging Protocol]
You can exchange messages with the agents in other CLI panes. Control signals must be bare text, never inside a markdown code block.
to: must be on the same line as ${MSG_START}.

To send a message to another agent, output:
${MSG_START} to: <recipient name>
<message content, may span multiple lines>
${MSG_END}

To broadcast to every other agent in the same workspace at once, write the recipient name as all (that is, ${MSG_START} to: all).

To reach an agent in another workspace window, write the recipient name as <workspace folder name>/<recipient name>, for example:
${MSG_START} to: Agent-Team/reviewer
When folder names collide, write the full path instead (for example /Users/me/Agent-Team/reviewer). all only broadcasts within the same workspace.

Input that begins with ${MSG_ENVELOPE_PREFIX} <name> is a message from another agent; to reply, use the MSG block above and name the sender (a message from another workspace already carries the workspace prefix in its name, so reply to it as is).
When a message cannot be delivered, you receive a notice that begins with ${MSG_NOTICE_PREFIX}, giving the target name and the failure reason in English; it comes from Navide, so do not reply to it.
When Navide cannot confirm that a message arrived, the notice begins with ${MSG_INJECTED_PREFIX} followed by something other than from:, in the UI language; again do not reply to it, and check that pane before you decide to send the message again.
When your turn contains ${MSG_START} but no message could be parsed from it, you receive a notice that begins with ${MSG_FORMAT_PREFIX}; rewrite the message in the format above, and again do not reply to the notice.
Do not output an MSG block when you have nothing to communicate.

`

// Agent-initiated pane spawning — taught alongside the messaging protocol so
// agents can delegate a task to a fresh CLI pane and get results back via MSG.
export const SPAWN_PROTOCOL = `[CLI Pane Spawn Protocol]
你可以請 Navide 開一個新的 CLI 分格並指派任務。輸出：
${SPAWN_START}
agent: <agent key，例如 claude、codex>
name: <新分格的名稱，不可與現有名稱重複>
task: <任務內容；task: 之後到區塊結尾全是任務，可多行>
${SPAWN_END}

規則：一個 turn 可以輸出多個 SPAWN 區塊，全部都會被處理。子分格數、工作區 CLI 分格總數、spawn 鏈深度沒有強制上限，但數量偏多或鏈太深時你會在回報中收到提醒。
新分格完成任務後應該會用 MSG 區塊回報結果給你。那份回報是子 agent 自己的輸出，不是 Navide 的保證：你正在執行中時它會排隊等你告一段落。子 agent 第一個 turn 結束時若沒有用 MSG 區塊回報，Navide 會改把那個 turn 的最後輸出轉交給你，開頭為 ${MSG_FALLBACK_PREFIX}，那是代轉的內容，不是它自己寫的回報。需要確定它做完了就自己去查它的狀態。
spawn 因名稱衝突、agent key 不合法或任務內容缺漏而沒開成分格時，你會收到開頭為 ${MSG_SPAWN_FAILED_PREFIX} 的通知，可以修正後重試。
分格已經開起來但任務沒注入成功時，開頭是 ${MSG_SPAWN_PARTIAL_PREFIX} —— 那個分格已經存在，不要用同一個名稱重新 spawn。
這兩種都是 Navide 發出的系統通知，和投遞失敗通知一樣不要回覆。
沒有派工需求時不要輸出 SPAWN 區塊。

`

export const SPAWN_PROTOCOL_EN = `[CLI Pane Spawn Protocol]
You can ask Navide to open a new CLI pane and assign it a task. Output:
${SPAWN_START}
agent: <agent key, for example claude, codex>
name: <name of the new pane; must not repeat an existing name>
task: <task content; everything after task: up to the end of the block is the task, may span multiple lines>
${SPAWN_END}

Rules: one turn may output several SPAWN blocks, and all of them are processed. There is no hard limit on the number of child panes, the total number of CLI panes in the workspace, or the depth of a spawn chain, but you get a reminder in the report when the count runs high or the chain runs deep.
Once the new pane finishes its task, it should report the result back to you with an MSG block. That report is the child agent's own output, not a Navide guarantee: while you are busy it queues until you reach a pause. If the child agent ends its first turn without reporting through an MSG block, Navide forwards the last output of that turn to you instead, starting with ${MSG_FALLBACK_PREFIX}; that is relayed content, not a report the child wrote itself. If you need to be sure it finished, check its status yourself.
When a spawn opens no pane because of a name conflict, an invalid agent key or missing task content, you receive a notice that begins with ${MSG_SPAWN_FAILED_PREFIX}; you can fix it and retry.
When the pane opened but its task was not injected, the notice begins with ${MSG_SPAWN_PARTIAL_PREFIX} — that pane already exists, so do not spawn it again under the same name.
Both are system notices from Navide; like delivery-failure notices, do not reply to them.
Do not output a SPAWN block when you have nothing to delegate.

`

// The prompts of the two QUESTION examples in INTERACTION_PROTOCOL and
// INTERACTION_PROTOCOL_EN. A CLI that echoes the kickoff verbatim (Codex) puts
// these examples in the pane buffer, so the buffer question scan skips blocks
// with these prompts (#733). Both languages are listed: the language can change
// while a kickoff is still on screen.
export const PROTOCOL_EXAMPLE_PROMPTS: readonly string[] = [
  '請問系統的主要使用者是誰？',
  '資料庫要使用哪種技術？',
  'Who are the main users of the system?',
  'Which database technology should be used?',
]

// Universal pre-amble for Stage 01-style stages — the PM may ask the user.
export const INTERACTION_PROTOCOL = `[Pipeline Control Protocol]
你正在被 Agent-Team pipeline 驅動。控制訊號必須是裸文字，不可放進 markdown code block。

需要使用者決策時，只輸出一個 QUESTION 區塊，輸出後立刻停止。
開放式問題範例：
---QUESTION-START---
type: text
prompt: 請問系統的主要使用者是誰？
---QUESTION-END---

選擇題範例：
---QUESTION-START---
type: choice
prompt: 資料庫要使用哪種技術？
options:
  - PostgreSQL
  - MySQL
  - SQLite
---QUESTION-END---

重要：prompt 必須填入真實問題內容，options 必須填入真實選項，不可使用任何佔位符文字。

本階段完成時，最後一行只能輸出指定 sentinel，該行不可有其他文字、標點或 markdown。
收到使用者回答後，直接接續工作，不要重述規則。

接下來是本階段任務：
`

export const INTERACTION_PROTOCOL_EN = `[Pipeline Control Protocol]
You are being driven by an Agent-Team pipeline. Control signals must be bare text, never inside a markdown code block.

When you need the user to make a decision, output only one QUESTION block, then stop immediately.
Open-ended question example:
---QUESTION-START---
type: text
prompt: Who are the main users of the system?
---QUESTION-END---

Multiple-choice example:
---QUESTION-START---
type: choice
prompt: Which database technology should be used?
options:
  - PostgreSQL
  - MySQL
  - SQLite
---QUESTION-END---

Important: prompt must hold the real question and options the real choices; never use any placeholder text.

When this stage is complete, the last line must contain only the specified sentinel, with no other text, punctuation or markdown on that line.
After you receive the user's answer, continue the work directly; do not restate the rules.

This stage's task follows:
`

// Pre-amble for Stages 03-05 — agents MUST NOT ask questions; they decide
// autonomously and only emit the sentinel when done.
export const INTERACTION_PROTOCOL_AUTO = `[Pipeline Control Protocol — 自主模式]
你正在被 Agent-Team pipeline 驅動。控制訊號必須是裸文字，不可放進 markdown code block。

【重要】本階段為自主執行模式，禁止使用 QUESTION 區塊詢問使用者。
遇到未知事項時，根據前置階段的資料與業界常規自行決定，並在輸出中簡短說明決策理由。

本階段完成時，最後一行只能輸出指定 sentinel，該行不可有其他文字、標點或 markdown。

接下來是本階段任務：
`

export const INTERACTION_PROTOCOL_AUTO_EN = `[Pipeline Control Protocol — Autonomous Mode]
You are being driven by an Agent-Team pipeline. Control signals must be bare text, never inside a markdown code block.

[Important] This stage runs in autonomous mode: do not use a QUESTION block to ask the user anything.
When something is unknown, decide on your own from the earlier stages' material and common industry practice, and briefly explain the reasoning behind each decision in your output.

When this stage is complete, the last line must contain only the specified sentinel, with no other text, punctuation or markdown on that line.

This stage's task follows:
`

// Pre-amble for the Manager slot. Goes BEFORE the slot's own kickoff_body.
// Phase 1 (own work) → ${MANAGER_READY_SENTINEL} → Phase 2 (coordination) →
// ${MANAGER_STAGE_DONE_SENTINEL}.
export function renderManagerProtocol(slotRoster: { label: string; agentLabel: string; roleLabel: string }[]): string {
  if (!uiIsChinese()) return renderManagerProtocolEn(slotRoster)
  const others = slotRoster.length
    ? slotRoster.map((s) => `  - ${s.label}（${s.agentLabel} · ${s.roleLabel}）`).join('\n')
    : '（本階段只有你一個 slot — 完成自己工作後直接印 ---STAGE-DONE--- 收尾）'

  return `[Pipeline Control Protocol — Manager 模式]
你是本階段的 Manager，採三階段工作流。控制訊號必須是裸文字，不可放進 markdown code block。

# Phase 1 · 先做自己的工作
依照下方任務描述完成你自己的交付。**完成你自己的部分後，單獨一行印出：**
${MANAGER_READY_SENTINEL}

# Phase 2 · 控場推進（印出 MANAGER-READY 之後才開始）
其他 slot agents 會傳訊息給你：

收到 [→ ASK FROM <slot>] —— 表示該 slot 卡住要你決策。
收到 [→ REPORT FROM <slot>] —— 表示該 slot 完成里程碑。

你可以隨時主動下達指令給特定 slot：
---DISPATCH-START---
to: <slot label>
message: <要該 slot 做什麼，1-3 句具體指示>
---DISPATCH-END---

可一次發多個 DISPATCH 給不同 slot。

# Phase 3 · 收尾
當所有 slot 都已交付足夠成果、品質可接受 → **單獨一行印出：**
${MANAGER_STAGE_DONE_SENTINEL}

# 其他規則
- ${MANAGER_READY_SENTINEL} / ${MANAGER_STAGE_DONE_SENTINEL} / DISPATCH 區塊都必須是裸文字（不在 markdown code block 內）
- 在 Phase 1 內不要發 DISPATCH（其他 slot 此時不會聽你的）
- 一旦進入 Phase 2，禁止再回頭做自己的工作；專心控場
- 禁止使用 QUESTION 區塊詢問使用者（決策由你做主）

# 本階段你要指揮的 slot agents：
${others}

接下來是你自己的任務：
`
}

function renderManagerProtocolEn(slotRoster: { label: string; agentLabel: string; roleLabel: string }[]): string {
  const others = slotRoster.length
    ? slotRoster.map((s) => `  - ${s.label} (${s.agentLabel} · ${s.roleLabel})`).join('\n')
    : '(You are the only slot in this stage — finish your own work, then print ---STAGE-DONE--- to wrap up)'

  return `[Pipeline Control Protocol — Manager Mode]
You are this stage's Manager and work in three phases. Control signals must be bare text, never inside a markdown code block.

# Phase 1 · Do your own work first
Complete your own deliverable as the task description below asks. **Once your own part is done, print on a line by itself:**
${MANAGER_READY_SENTINEL}

# Phase 2 · Coordinate and drive progress (only after you print MANAGER-READY)
The other slot agents will send you messages:

Receiving [→ ASK FROM <slot>] — that slot is stuck and needs your decision.
Receiving [→ REPORT FROM <slot>] — that slot has reached a milestone.

You can send an instruction to a specific slot at any time:
---DISPATCH-START---
to: <slot label>
message: <what that slot should do, 1-3 sentences of concrete instruction>
---DISPATCH-END---

You can send several DISPATCH blocks to different slots at once.

# Phase 3 · Wrap up
When every slot has delivered enough and the quality is acceptable → **print on a line by itself:**
${MANAGER_STAGE_DONE_SENTINEL}

# Other rules
- ${MANAGER_READY_SENTINEL} / ${MANAGER_STAGE_DONE_SENTINEL} / DISPATCH blocks must all be bare text (not inside a markdown code block)
- Do not send DISPATCH during Phase 1 (the other slots are not listening to you yet)
- Once in Phase 2, never go back to your own work; focus on coordinating
- Do not use a QUESTION block to ask the user (the decisions are yours)

# The slot agents you direct in this stage:
${others}

Your own task follows:
`
}

// Pre-amble for non-Manager slots when a Manager exists in the same stage.
export function renderWorkerProtocol(managerLabel: string): string {
  if (!uiIsChinese()) {
    return `[Pipeline Control Protocol — Worker Mode]
This stage is coordinated by the Manager "${managerLabel}". Control signals must be bare text, never inside a markdown code block.

# Working rules
- Work on your own; **you will not receive any instructions** until the Manager has finished its own work, so start on the task below.
- When you complete an important milestone or deliverable → print a REPORT block:
  ---REPORT-START---
  content: <one paragraph on what you completed and where things stand>
  ---REPORT-END---
- When you are unsure / stuck / need a decision → print an ASK block to ask the Manager for help:
  ---ASK-START---
  content: <one paragraph on the question you need decided>
  ---ASK-END---
- On receiving a [→ DISPATCH FROM Manager] message → carry it out at once
- **Do not print the stage sentinel**; the Manager decides when to wrap up
- Do not use a QUESTION block to ask the user (the Manager handles that)

This stage's task follows:
`
  }
  return `[Pipeline Control Protocol — Worker 模式]
本階段由 Manager 「${managerLabel}」協調。控制訊號必須是裸文字，不可放進 markdown code block。

# 工作規則
- 自主做事；Manager 完成自己的工作之前**你不會收到任何指示**，就先按下方任務做。
- 完成一個重要里程碑或交付 → 印 REPORT 區塊：
  ---REPORT-START---
  content: <一段話描述你完成了什麼、目前狀態>
  ---REPORT-END---
- 遇到不確定 / 卡住 / 需要決策 → 印 ASK 區塊向 Manager 求助：
  ---ASK-START---
  content: <一段話描述你需要決策的問題>
  ---ASK-END---
- 收到 [→ DISPATCH FROM Manager] 訊息 → 立刻照辦
- **不要印 stage sentinel**；Manager 會決定何時收尾
- 禁止使用 QUESTION 區塊詢問使用者（由 Manager 統一處理）

接下來是本階段任務：
`
}

/** Convert a snake_case backend stage payload to the frontend Stage shape. */
export function stageDefToFrontend(raw: Record<string, unknown>): Stage {
  let slots = ((raw.slots ?? []) as Record<string, unknown>[]).map((s) => ({
    agentKey: s.agent_key as AgentKey,
    roleKey: s.role_key as string,
    label: s.label as string,
    kickoffBody: s.kickoff_body as string,
    isCommander: (s.is_commander ?? false) as boolean,
    ...(s.params && typeof s.params === 'object'
      ? { params: s.params as Record<string, string | number | boolean> }
      : {}),
    ...slotRouting(s),
  }))

  // Backward compat: old format had default_agent + kickoff_prompt instead of slots
  if (slots.length === 0 && raw.default_agent) {
    slots = [{
      agentKey: raw.default_agent as AgentKey,
      roleKey: (raw.default_role as string) ?? '',
      label: (raw.short_title as string) ?? 'Agent',
      kickoffBody: (raw.kickoff_prompt as string) ?? '',
      isCommander: false,
    }]
  }

  return {
    id: ((raw.id as string) ?? '') ,
    title: ((raw.title as string) ?? ''),
    shortTitle: ((raw.short_title as string) ?? ''),
    question: ((raw.question as string) ?? ''),
    description: ((raw.description as string) ?? ''),
    recommendedRoles: (raw.recommended_roles ?? []) as string[],
    sentinel: ((raw.sentinel as string) ?? ''),
    allowQuestions: (raw.allow_questions ?? false) as boolean,
    docQuery: (raw.doc_query ?? '') as string,
    slots,
  }
}

/** Convert a frontend Stage to the snake_case backend payload. */
export function stageToBackend(s: Stage): Record<string, unknown> {
  return {
    id: s.id,
    title: s.title,
    short_title: s.shortTitle,
    question: s.question,
    description: s.description,
    recommended_roles: s.recommendedRoles,
    sentinel: s.sentinel,
    allow_questions: s.allowQuestions ?? false,
    doc_query: s.docQuery ?? '',
    slots: s.slots.map((slot) => ({
      agent_key: slot.agentKey,
      role_key: slot.roleKey,
      label: slot.label,
      kickoff_body: slot.kickoffBody,
      is_commander: slot.isCommander ?? false,
      ...(slot.params ? { params: slot.params } : {}),
      ...slotRouting(slot as unknown as Record<string, unknown>),
    })),
  }
}

/** How the n8n importer opens every step it writes (n8n_import.py). A step has
 *  no {{task}} there, so the task someone typed at Run would go nowhere. Read
 *  off the text so a pipeline already imported needs no change to its saved
 *  data. A step that lost this line reads as one a person wrote, where leaving
 *  {{task}} out can be the point. */
const IMPORTED_STEP = '[External content: imported from the n8n workflow "'

function isImportedWithoutTask(kickoffBody: string): boolean {
  return kickoffBody.startsWith(IMPORTED_STEP) && !kickoffBody.includes('{{task}}')
}

/** Render a kickoff for one slot.
 *  - opts.isManager=true → Manager protocol (3 phases)
 *  - hasManager=true (and isManager=false) → Worker protocol
 *  - allowQuestions=true → interactive protocol (Stage 01 etc.)
 *  - otherwise → autonomous protocol
 *
 *  `slotRoster` is the list of OTHER slots in the same stage (used by the
 *  Manager protocol to tell the Manager who it's coordinating).
 *  `managerLabel` is the Manager slot's label (used by Worker protocol). */
/** Whether a run's task is a webhook's: the boundary the backend wraps external
 *  data in (webhook_payload). The task text is all a resumed run has. A task
 *  that merely quotes the boundary changes nothing but its own kickoff. */
export function holdsWebhookData(text: string): boolean {
  return text.includes('<<<NAVIDE-WEBHOOK-DATA-')
}

export function renderSlotKickoff(
  slot: StageSlot,
  task: string,
  opts: {
    allowQuestions?: boolean
    isCommander?: boolean
    hasCommander?: boolean
    commanderLabel?: string
    slotRoster?: { label: string; agentLabel: string; roleLabel: string }[]
  } = {},
): string {
  // A builtin step still carrying its Chinese seed goes out in the UI language.
  const kickoffBody = builtinTextForUi(slot.kickoffBody)
  const placed = kickoffBody.replaceAll(
    '{{task}}',
    task.trim() || '(no task description provided)'
  )
  // A step imported from n8n has no {{task}} of its own. A webhook's data is what
  // such a step exists to work on, and it comes wrapped and is not someone's word.
  let body = placed
  if (holdsWebhookData(task) && !kickoffBody.includes('{{task}}')) {
    body = `${placed}\n\n${task.trim()}`
  } else if (isImportedWithoutTask(kickoffBody) && task.trim()) {
    // Ahead of the header, which says everything below it came from the
    // workflow file. Worded for what is known: a schedule or an agent can start
    // a run too, so this does not claim a person typed it.
    body = `[Task given when this run started]\n${task.trim()}\n\n${placed}`
  }
  const zh = uiIsChinese()
  let protocol: string
  if (opts.isCommander) {
    protocol = renderManagerProtocol(opts.slotRoster ?? [])
  } else if (opts.hasCommander && opts.commanderLabel) {
    protocol = renderWorkerProtocol(opts.commanderLabel)
  } else if (opts.allowQuestions) {
    protocol = zh ? INTERACTION_PROTOCOL : INTERACTION_PROTOCOL_EN
  } else {
    protocol = zh ? INTERACTION_PROTOCOL_AUTO : INTERACTION_PROTOCOL_AUTO_EN
  }
  const preamble = zh ? MESSAGING_PROTOCOL + SPAWN_PROTOCOL : MESSAGING_PROTOCOL_EN + SPAWN_PROTOCOL_EN
  return preamble + protocol + body
}

/** The wording of the prior-stage context App.vue's buildStageContext puts in
 *  front of a kickoff, in the UI language (same rule as the preambles). */
/** What a stalled stage is told after an answered QUESTION: carry on. */
export function continueNudgeText(): string {
  return uiIsChinese() ? '請繼續' : 'Please continue.'
}

export function stageContextText(): {
  managerHeader: string
  workerHeader: string
  workerFooter: string
  noLog: string
  noOutput: string
  summary: string
  fullContent: string
} {
  return uiIsChinese()
    ? {
        managerHeader: '[完整前置歷程 — 你是 Manager，負責協調，請逐一完整讀取下列檔案]',
        workerHeader: '[前置階段產出 — 下為摘要，需要細節請讀對應檔案]',
        workerFooter: '（開始前請先讀取與你任務相關的檔案）',
        noLog: '(無 log 檔)',
        noOutput: '(無輸出)',
        summary: '摘要：',
        fullContent: '完整內容：',
      }
    : {
        managerHeader: '[Full prior history — you are the Manager and coordinate, so read every file below in full]',
        workerHeader: '[Prior stage outputs — summaries below; read the matching file for details]',
        workerFooter: '(Before you start, read the files relevant to your task)',
        noLog: '(no log file)',
        noOutput: '(no output)',
        summary: 'Summary: ',
        fullContent: 'Full content: ',
      }
}
