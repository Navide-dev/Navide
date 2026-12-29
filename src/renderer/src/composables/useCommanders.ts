// The window's view of the commanders (0.2.51): the list, each commander's
// dispatch tree with Navide's detected states, and the window-only mutations.
// The backend owns all of it (commander.* WS, lib/commander.ts); this mirrors
// it so the sidebar tab, the detail modal and the pane header chips read one
// copy.
//
// One shared store per renderer rather than provide/inject: the pane headers
// sit under App.vue, which this feature does not touch, and ControlPane — the
// one component mounted once per main window — binds the backend to it.
import { computed, ref, watch, type Ref } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
import { cliSwitchReason } from '../lib/cliSwitchReason'
import type { WsResponse } from '../../../shared/wsClient'
import type {
  CommanderEvents,
  CommanderFields,
  CommanderMessages,
  CommanderMessageType,
  CommanderState,
  CommanderSummary,
  CommanderSwapPreview,
  CommanderSwapResult,
  CommanderTree,
  CommanderTreeNode,
} from '../lib/commander'

const RPC_TIMEOUT_MS = 15_000
/** commander.swap_cli opens a pane and waits for it to come up. */
const SWAP_TIMEOUT_MS = 120_000
/** An in-place switch asks the old CLI for notes (up to 180 s) before starting the new one. */
const SWITCH_TIMEOUT_MS = 330_000
/** Detected states change without an event (a pane goes quiet), so the trees
 *  are re-read on this interval while anything is listed. */
const TREE_POLL_MS = 30_000
/** commander.* answers FORBIDDEN until the window has proven itself (the
 *  ws.welcome challenge useBackend answers right after connecting), so a
 *  refresh sent on connect can land first. It is retried this many times. */
const FORBIDDEN_RETRIES = 6
const FORBIDDEN_RETRY_MS = 400

/** A refused commander.* call, with the backend's error code. */
class CommanderCallError extends Error {
  constructor(message: string, readonly code: string) {
    super(message)
  }
}

/** The slice of useBackend this store needs; tests pass a fake. */
export interface CommanderBackend {
  status: Ref<string>
  send<T = unknown>(type: string, payload?: Record<string, unknown>, timeoutMs?: number): Promise<WsResponse<T>>
  on(type: string, cb: (payload: unknown) => void): () => void
}

/** What a pane header or sidebar row shows for a pane a commander dispatched. */
export interface PaneCommanderMark {
  commanderId: string
  commanderName: string
  icon: string
  color: string
  state: CommanderState
  /** The pane that opened this one: the commander's body, or a child for a grandchild. */
  dispatcherPaneId: string
  dispatcherName: string
  /** The first 200 characters of the kickoff. */
  task: string
  openedAt: number
}

/** The dispatcher card a child pane's commander chip opens, at viewport x / y. */
export interface DispatchCardAnchor {
  paneId: string
  x: number
  y: number
}

export interface CommanderDetailData {
  commander: CommanderSummary
  memory: string
  tree: CommanderTree
}

type Request<K extends CommanderMessageType> = CommanderMessages[K]['request']
type Response<K extends CommanderMessageType> = CommanderMessages[K]['response']

/** Every dispatched node below the root, depth first. */
export function dispatchedNodes(tree: CommanderTree | null | undefined): CommanderTreeNode[] {
  const out: CommanderTreeNode[] = []
  const walk = (nodes: CommanderTreeNode[]): void => {
    for (const n of nodes) {
      out.push(n)
      walk(n.children)
    }
  }
  if (tree) walk(tree.root.children)
  return out
}

export function createCommanderStore() {
  const commanders = ref<CommanderSummary[]>([])
  const trees = ref<Record<string, CommanderTree>>({})
  const loaded = ref(false)
  const listError = ref('')
  const opError = ref('')
  const busy = ref(false)
  /** The pane whose old CLI is writing its handoff for a switch, which can still be called off; '' for none. */
  const writingPaneId = ref('')
  /** The commander whose detail modal is open; '' for none. */
  const detailId = ref('')
  /** The create dialog: open, and the pane it upgrades ('' = a new commander). */
  const createOpen = ref(false)
  const createPaneId = ref('')
  /** The commander whose in-pane settings drawer is open; '' for none. */
  const drawerId = ref('')
  const dispatchCard = ref<DispatchCardAnchor | null>(null)

  let backend: CommanderBackend | null = null
  let offs: (() => void)[] = []
  let poll: ReturnType<typeof setInterval> | null = null
  let stopStatusWatch: (() => void) | null = null
  let listSeq = 0
  let retryTimer: ReturnType<typeof setTimeout> | null = null

  async function call<K extends CommanderMessageType>(type: K, payload: Request<K>): Promise<Response<K> | null> {
    if (!backend) return null
    const resp = await backend.send<Response<K>>(type, payload as Record<string, unknown>, RPC_TIMEOUT_MS)
    if (!resp.ok || !resp.payload) throw new CommanderCallError(resp.error?.message || `${type} failed`, resp.error?.code ?? '')
    return resp.payload
  }

  async function loadTree(id: string): Promise<void> {
    try {
      const tree = await call('commander.tree', { id })
      if (!tree) return
      trees.value = { ...trees.value, [id]: tree }
      // The tree's root follows the body onto a re-keyed pane; a summary that
      // still names the old id is stale (a missed commander.changed).
      const body = byId(id)?.body
      if (body && tree.root.pane_id && body.pane_id !== tree.root.pane_id) {
        const answer = await call('commander.get', { id })
        if (answer) applySummary(answer.commander)
      }
    } catch {
      // A tree that fails to load keeps its last copy; the list still shows.
    }
  }

  async function refresh(attempt = 0): Promise<void> {
    if (!backend || backend.status.value !== 'connected') return
    if (retryTimer !== null) clearTimeout(retryTimer)
    retryTimer = null
    const seq = ++listSeq
    try {
      const answer = await call('commander.list', {})
      if (seq !== listSeq || !answer) return
      commanders.value = answer.commanders
      listError.value = ''
      loaded.value = true
      const live = new Set(answer.commanders.map((c) => c.id))
      trees.value = Object.fromEntries(Object.entries(trees.value).filter(([id]) => live.has(id)))
      await Promise.all(answer.commanders.map((c) => loadTree(c.id)))
    } catch (err) {
      if (seq !== listSeq) return
      if (err instanceof CommanderCallError && err.code === 'FORBIDDEN' && attempt < FORBIDDEN_RETRIES) {
        retryTimer = setTimeout(() => void refresh(attempt + 1), FORBIDDEN_RETRY_MS * (attempt + 1))
        return
      }
      listError.value = err instanceof Error ? err.message : String(err)
    }
  }

  function applyChanged(p: CommanderEvents['commander.changed']): void {
    if (!p || typeof p.id !== 'string') return
    const rest = commanders.value.filter((c) => c.id !== p.id)
    if (p.commander) {
      const at = commanders.value.findIndex((c) => c.id === p.id)
      const next = [...rest]
      next.splice(at < 0 ? next.length : at, 0, p.commander)
      commanders.value = next
      void loadTree(p.id)
    } else {
      commanders.value = rest
      const { [p.id]: _gone, ...keep } = trees.value
      trees.value = keep
      if (detailId.value === p.id) detailId.value = ''
      if (drawerId.value === p.id) drawerId.value = ''
    }
  }

  /** Attach the window's backend. Idempotent for the same backend. */
  function bind(next: CommanderBackend): void {
    if (backend === next) return
    unbind()
    backend = next
    offs = [
      next.on('commander.changed', (p) => applyChanged(p as CommanderEvents['commander.changed'])),
      next.on('commander.stall', (p) => {
        const id = (p as CommanderEvents['commander.stall'] | null)?.commander_id
        if (id) void loadTree(id)
      }),
      next.on('pane.switch_cli_asking', (p) => {
        const ev = p as { pane_id?: string; asking?: boolean } | null
        writingPaneId.value = busy.value && ev?.asking ? ev.pane_id ?? '' : ''
      }),
    ]
    stopStatusWatch = watch(
      () => next.status.value,
      (status, previous) => {
        if (status === 'connected' && previous !== 'connected') void refresh()
      },
    )
    poll = setInterval(() => {
      if (!loaded.value) {
        void refresh()
        return
      }
      for (const c of commanders.value) void loadTree(c.id)
    }, TREE_POLL_MS)
    void refresh()
  }

  function unbind(): void {
    for (const off of offs) off()
    offs = []
    stopStatusWatch?.()
    stopStatusWatch = null
    if (poll !== null) clearInterval(poll)
    poll = null
    if (retryTimer !== null) clearTimeout(retryTimer)
    retryTimer = null
    backend = null
  }

  /** Pane id → the commander that dispatched it and its detected state. */
  const paneMarks = computed(() => {
    const out = new Map<string, PaneCommanderMark>()
    for (const c of commanders.value) {
      const tree = trees.value[c.id]
      const nodes = dispatchedNodes(tree)
      const names = new Map<string, string>(nodes.map((n) => [n.pane_id, n.name]))
      if (tree?.root.pane_id) names.set(tree.root.pane_id, tree.root.name)
      for (const node of nodes) {
        if (!node.pane_id || node.closed_at) continue
        out.set(node.pane_id, {
          commanderId: c.id, commanderName: c.name, icon: c.icon, color: c.color, state: node.state,
          dispatcherPaneId: node.opened_by, dispatcherName: names.get(node.opened_by) ?? '',
          task: node.task, openedAt: node.opened_at,
        })
      }
    }
    return out
  })

  /** Pane id → commander id, for the panes that are a commander's body now. */
  const bodyPanes = computed(() => {
    const out = new Map<string, string>()
    for (const c of commanders.value) if (c.body && !c.body.detached_at) out.set(c.body.pane_id, c.id)
    return out
  })

  const byId = (id: string): CommanderSummary | null => commanders.value.find((c) => c.id === id) ?? null

  async function mutate<K extends CommanderMessageType>(type: K, payload: Request<K>): Promise<Response<K> | null> {
    opError.value = ''
    busy.value = true
    try {
      return await call(type, payload)
    } catch (err) {
      opError.value = err instanceof Error ? err.message : String(err)
      return null
    } finally {
      busy.value = false
    }
  }

  /** The backend leaves no gap between answer and broadcast, but a window may
   *  not get its own broadcast; applying the answer keeps it current either way. */
  function applySummary(summary: CommanderSummary | undefined): void {
    if (summary) applyChanged({ id: summary.id, commander: summary })
  }

  async function create(fields: Request<'commander.create'>): Promise<CommanderSummary | null> {
    const answer = await mutate('commander.create', fields)
    applySummary(answer?.commander)
    return answer?.commander ?? null
  }

  async function upgradePane(paneId: string, fields: CommanderFields): Promise<CommanderSummary | null> {
    const answer = await mutate('commander.upgrade_pane', { ...fields, pane_id: paneId })
    applySummary(answer?.commander)
    return answer?.commander ?? null
  }

  async function update(id: string, changes: CommanderFields): Promise<CommanderSummary | null> {
    const answer = await mutate('commander.update', { id, changes })
    applySummary(answer?.commander)
    return answer?.commander ?? null
  }

  async function downgrade(id: string): Promise<boolean> {
    const answer = await mutate('commander.downgrade', { id })
    if (answer) applyChanged({ id, commander: null })
    return !!answer
  }

  async function archive(id: string): Promise<boolean> {
    const answer = await mutate('commander.archive', { id })
    if (answer) applyChanged({ id, commander: null })
    return !!answer
  }

  /** What swapping this commander's CLI carries over; null when it failed. */
  async function swapPreview(id: string): Promise<CommanderSwapPreview | null> {
    try {
      return await call('commander.swap_preview', { id })
    } catch (err) {
      opError.value = err instanceof Error ? err.message : String(err)
      return null
    }
  }

  /** Switch the commander's own pane to another CLI in place (0.2.55): the
   *  pane stays, the work is handed over, the commander follows. False on a
   *  refusal, with opError saying why; no opError when it was called off. */
  async function switchCliInPlace(paneId: string, agentKey: string, accountId: string, currentLabel = '', toLabel = agentKey): Promise<boolean> {
    if (!backend) return false
    opError.value = ''
    busy.value = true
    try {
      const resp = await backend.send<{ ok: boolean; error?: string; error_code?: string; restored?: boolean; still_writing?: boolean; not_back?: 'asked' | 'itself'; handoff_unsure?: boolean }>(
        'pane.switch_cli', { pane_id: paneId, agent_key: agentKey, account_id: accountId }, SWITCH_TIMEOUT_MS,
      )
      if (resp.payload?.error_code === 'switch-cancelled') return false
      if (resp.payload?.not_back) {
        // The CLI it was moved to is still there; asked for, that is the one it was on.
        const [old, agent] = resp.payload.not_back === 'asked' ? [toLabel, currentLabel] : [currentLabel, toLabel]
        opError.value = i18n.global.t(resp.payload.handoff_unsure ? 'paneCliSwitch.not-back-unsure' : 'paneCliSwitch.not-back', { old, agent })
        return false
      }
      if (!resp.ok || !resp.payload?.ok) {
        // A short phrase for the error_code; the raw error is for MCP callers.
        const reason = cliSwitchReason(resp.payload?.still_writing ? 'still-writing' : resp.payload?.error_code, currentLabel)
        opError.value = resp.payload?.restored
          ? i18n.global.t('paneCliSwitch.restored', { agent: currentLabel, reason })
          : i18n.global.t('paneCliSwitch.refused', { reason })
        return false
      }
      await refresh()
      return true
    } catch {
      opError.value = i18n.global.t('paneCliSwitch.refused', { reason: cliSwitchReason(undefined) })
      return false
    } finally {
      busy.value = false
      writingPaneId.value = ''
    }
  }

  /** Call that switch off while the old CLI is still writing its handoff.
   *  False when it is too late for that. */
  async function cancelSwitchInPlace(paneId: string): Promise<boolean> {
    try {
      return (await backend?.send<{ ok: boolean }>('pane.switch_cli_cancel', { pane_id: paneId }))?.payload?.ok === true
    } catch {
      return false
    }
  }

  /** Move the commander onto a new body on another CLI / account. Opening the
   *  new pane can take a while, so this waits longer than the other calls. */
  async function swapCli(id: string, agentKey: string, accountId: string, retireOld: boolean, label = agentKey): Promise<CommanderSwapResult | null> {
    if (!backend) return null
    opError.value = ''
    busy.value = true
    try {
      const resp = await backend.send<CommanderSwapResult>(
        'commander.swap_cli', { id, agent_key: agentKey, account_id: accountId, retire_old: retireOld }, SWAP_TIMEOUT_MS,
      )
      if (!resp.ok || !resp.payload) {
        opError.value = resp.error?.code === 'AGENTS_NOT_ALLOWED' ? i18n.global.t('commander.swap.key-not-allowed', { agent: label }) : resp.error?.message || 'commander.swap_cli failed'
        return null
      }
      applySummary(resp.payload.commander)
      return resp.payload
    } catch (err) {
      opError.value = err instanceof Error ? err.message : String(err)
      return null
    } finally {
      busy.value = false
    }
  }

  async function getDetail(id: string): Promise<CommanderDetailData | null> {
    try {
      const answer = await call('commander.get', { id })
      if (answer) trees.value = { ...trees.value, [id]: answer.tree }
      return answer
    } catch (err) {
      opError.value = err instanceof Error ? err.message : String(err)
      return null
    }
  }

  function openDetail(id: string): void {
    detailId.value = id
  }

  function openDrawer(id: string): void {
    dispatchCard.value = null
    drawerId.value = id
  }

  function openDispatchCard(paneId: string, at: { x: number; y: number }): void {
    drawerId.value = ''
    dispatchCard.value = { paneId, x: at.x, y: at.y }
  }

  function closeDispatchCard(): void {
    dispatchCard.value = null
  }

  /** Replace the commander's memory file; null when refused (see opError). */
  async function writeMemory(id: string, text: string): Promise<{ memory: string; masked: boolean } | null> {
    const answer = await mutate('commander.memory_write', { id, text })
    if (!answer) return null
    applySummary(answer.commander)
    return { memory: answer.memory, masked: answer.masked }
  }

  function openCreate(paneId = ''): void {
    opError.value = ''
    createPaneId.value = paneId
    createOpen.value = true
  }

  return {
    commanders, trees, loaded, listError, opError, busy, writingPaneId, detailId, createOpen, createPaneId, drawerId, dispatchCard,
    paneMarks, bodyPanes, byId,
    swapPreview, swapCli, switchCliInPlace, cancelSwitchInPlace,
    bind, unbind, refresh, loadTree,
    create, upgradePane, update, downgrade, archive, getDetail, openDetail, openCreate,
    openDrawer, openDispatchCard, closeDispatchCard, writeMemory,
  }
}

export type CommanderStore = ReturnType<typeof createCommanderStore>

let shared: CommanderStore | null = null

/** The renderer's one commander store. */
export function useCommanders(): CommanderStore {
  if (!shared) shared = createCommanderStore()
  return shared
}

/** Tests only: drop the shared store. */
export function resetCommandersForTest(): void {
  shared?.unbind()
  shared = null
}
