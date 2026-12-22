// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { nextTick, type Ref } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'

// Mounts the real App.vue with two panes in it. Every pane's output moves its
// lastActivityAt, which the reclaimable list reads; the counts made from that
// list go to the sidebar, so a fresh but equal object re-rendered the whole
// window (every pane header, the sidebar) for each piece of output.
interface FakePane { lastActivityAt: Ref<number>; displayStatus: Ref<string>; renders: number }
const fake = vi.hoisted(() => ({ terminals: new Map<string, unknown>(), sidebar: [] as Record<string, unknown>[] }))
const terminals = fake.terminals as Map<string, FakePane>

vi.mock('../TerminalPane.vue', async () => {
  const { defineComponent, h, ref } = await import('vue')
  return { default: defineComponent({
    name: 'TerminalPane',
    inheritAttrs: false,
    setup(_props, { attrs, expose }) {
      const own = { lastActivityAt: ref(1), displayStatus: ref('idle'), renders: 0 }
      fake.terminals.set(attrs.paneId as string ?? attrs['pane-id'] as string, own)
      expose({ lastActivityAt: own.lastActivityAt, displayStatus: own.displayStatus, status: ref('running'), sessionId: ref('') })
      return () => { own.renders += 1; return h('div', { title: String(attrs.title) }) }
    },
  }) }
})
vi.mock('../ControlPane.vue', async () => {
  const { defineComponent, h } = await import('vue')
  return { default: defineComponent({
    name: 'ControlPane',
    inheritAttrs: false,
    setup: (_props, { attrs }) => () => { fake.sidebar.push({ ...attrs }); return h('div') },
  }) }
})

const WORKSPACE = '/tmp/project'
const pane = (id: string) => ({
  id, realized: true, agentKey: 'claude', agentLabel: 'Claude', roleKey: '', stageId: '', command: 'claude',
  origin: 'manual', workspacePath: WORKSPACE, pinnedSessionId: `session-${id}`, sessionOnDisk: true,
  preparationStatus: 'ready', injectionStatus: 'skipped', kickoffStatus: 'skipped',
})
const counts = (name: string): unknown => {
  const last = fake.sidebar.at(-1)!
  return last[name] ?? last[name.replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`)]
}
const settle = async (): Promise<void> => { await flushPromises(); await nextTick() }

// Names what made App render, so a red run says which source did it: the refs
// and computeds App's render reads (and what those read) whose version moved.
type Dep = { version: number; key?: unknown; computed?: { deps?: Link } }
type Link = { dep: Dep; nextDep?: Link }
interface AppInstance {
  effect: { deps?: Link }
  bu: (() => void)[] | null
  u: (() => void)[] | null
  setupState: Record<string, unknown>
  devtoolsRawSetupState: Record<string, unknown>
}
const readDeps = (first: Link | undefined, seen = new Map<Dep, number>()): Map<Dep, number> => {
  for (let link = first; link; link = link.nextDep) {
    if (seen.has(link.dep)) continue
    seen.set(link.dep, link.dep.version)
    readDeps(link.dep.computed?.deps, seen)
  }
  return seen
}
function recordRenderCauses(app: AppInstance): { start: () => void; causes: string[] } {
  const causes: string[] = []
  let seen = new Map<Dep, number>()
  const start = (): void => { causes.length = 0; seen = readDeps(app.effect.deps) }
  const nameOf = (dep: Dep): string =>
    Object.entries(app.devtoolsRawSetupState).find(([, v]) => v === dep || (v as { dep?: Dep } | null)?.dep === dep)?.[0]
    ?? `(unnamed, key ${String(dep.key)})`
  ;(app.bu ??= []).push(() => {
    const moved = [...seen].filter(([dep, version]) => dep.version !== version).map(([dep]) => nameOf(dep))
    causes.push(moved.join(', ') || '(no source moved)')
  })
  ;(app.u ??= []).push(() => { seen = readDeps(app.effect.deps) })
  return { start, causes }
}

describe('App while its panes print', () => {
  let wrapper: ReturnType<typeof mount>
  let state: Record<string, unknown>
  let rendered: ReturnType<typeof recordRenderCauses>

  beforeEach(async () => {
    fake.terminals.clear()
    fake.sidebar.length = 0
    const { default: App } = await import('../../App.vue')
    // Only what a test triggers may render, so the window's own polls stand
    // still. Before the mount: a poll started on the real clock keeps running.
    vi.useFakeTimers()
    wrapper = mount(App, { global: { plugins: [i18n], config: { errorHandler: () => {} } }, attachTo: document.body })
    await settle()
    const app = wrapper.vm.$ as unknown as AppInstance
    state = app.setupState
    rendered = recordRenderCauses(app)
    state.panes = [pane('focused'), pane('a'), pane('b')]
    await settle()
    state.focusPaneId = 'focused'
    // The pane list is first read before the terminals exist ('starting'); the
    // window's 400 ms sync then reads their real status, which renders once.
    await vi.advanceTimersByTimeAsync(400)
    await settle()
    expect((state.paneViews as { status: string }[]).map((v) => v.status)).toEqual(['idle', 'idle', 'idle'])
  }, 60_000)

  afterEach(() => {
    wrapper.unmount()
    vi.useRealTimers()
  })

  const print = async (id: string, at: number): Promise<void> => {
    terminals.get(id)!.lastActivityAt.value = at
    await settle()
  }

  it('does not render again for output that leaves the counts alone', async () => {
    expect(Object.values(counts('reclaimableByWorkspace') as object)).toEqual([2])
    const before = [counts('reclaimableByWorkspace'), counts('rebuildableByWorkspace')]
    const sidebar = fake.sidebar.length
    const renders = terminals.get('b')!.renders
    rendered.start()

    for (let i = 2; i <= 11; i += 1) await print('a', i)

    expect(rendered.causes, 'what made App render').toEqual([])
    expect(terminals.get('b')!.renders - renders).toBe(0)
    expect(fake.sidebar.length - sidebar).toBe(0)
    expect(counts('reclaimableByWorkspace')).toBe(before[0])
    expect(counts('rebuildableByWorkspace')).toBe(before[1])
  })

  it('keeps the rebuildable counts when a pane changes without changing them', async () => {
    const before = counts('rebuildableByWorkspace')
    expect(Object.values(before as object)).toEqual([3])
    const sidebar = fake.sidebar.length

    // A new array of the same panes: every count is worked out again.
    state.panes = [...(state.panes as object[])]
    await settle()

    expect(fake.sidebar.length).toBeGreaterThan(sidebar)
    expect(counts('rebuildableByWorkspace')).toBe(before)
  })

  it('shows a changed count at once, and the old one when it comes back', async () => {
    terminals.get('a')!.displayStatus.value = 'running'
    await settle()
    expect(Object.values(counts('reclaimableByWorkspace') as object)).toEqual([1])

    terminals.get('b')!.displayStatus.value = 'running'
    await settle()
    expect(counts('reclaimableByWorkspace')).toEqual({})

    terminals.get('a')!.displayStatus.value = 'idle'
    terminals.get('b')!.displayStatus.value = 'idle'
    await settle()
    expect(Object.values(counts('reclaimableByWorkspace') as object)).toEqual([2])

    state.panes = (state.panes as object[]).slice(0, 2)
    await settle()
    expect(Object.values(counts('reclaimableByWorkspace') as object)).toEqual([1])
    expect(Object.values(counts('rebuildableByWorkspace') as object)).toEqual([2])

    // The same number under another project is a different answer.
    state.panes = (state.panes as { workspacePath: string }[]).map((p) => ({ ...p, workspacePath: '/tmp/other' }))
    await settle()
    expect(Object.keys(counts('rebuildableByWorkspace') as object)).toEqual(['/tmp/other'])
    expect(Object.keys(counts('reclaimableByWorkspace') as object)).toEqual(['/tmp/other'])
  })
})
