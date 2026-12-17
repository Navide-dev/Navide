import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import ts from 'typescript'
import { computed, ref } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { i18n } from '@navide/plugin-ui/foundation'
import { reclaimNowConfirmDialog } from '../../lib/reclaimNowConfirm'

// The project menu's "Reclaim This Project's CLIs" and a run group's "Reclaim
// This Group's CLIs" end several idle panes at once, so they ask first in the
// words of "Reclaim now". Nothing else about them changes.
const source = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function block(startMarker: string, endMarker: string): string {
  const start = source.indexOf(startMarker)
  expect(start, startMarker).toBeGreaterThan(-1)
  const end = source.indexOf(endMarker, start + startMarker.length)
  expect(end, endMarker).toBeGreaterThan(start)
  return source.slice(start, end)
}

function compile<T>(code: string, name: string, deps: Record<string, unknown>): T {
  const javascript = ts.transpileModule(code, {
    compilerOptions: { target: ts.ScriptTarget.ES2022 },
  }).outputText
  return new Function(...Object.keys(deps), `${javascript}; return ${name}`)(
    ...Object.values(deps),
  ) as T
}

function harness(reclaimable: string[], answer: boolean, reclaimed = reclaimable.length) {
  i18n.global.locale.value = 'en-US'
  const calls: string[] = []
  const confirm = vi.fn(async (_message: string, _opts: unknown) => {
    calls.push('confirm')
    return answer
  })
  const toast = vi.fn((_m: string, _o: unknown) => { calls.push('toast') })
  const reclaimPanesNow = vi.fn(async (_ids: string[]) => {
    calls.push('reclaim')
    return reclaimed
  })
  const noteOtherWorkspacesUntouched = vi.fn(() => { calls.push('note') })
  const panes = ref(reclaimable.map((id) => ({ id, workspacePath: '/ws' })))
  const base = {
    reclaimableNowIds: computed(() => reclaimable),
    notifyRestore: { confirm, toast },
    reclaimNowConfirmDialog,
    i18n,
    reclaimPanesNow,
  }
  const confirmReclaim = compile<(n: number) => Promise<boolean>>(
    `${block('async function confirmReclaim(', '\n}\n')}\n}`,
    'confirmReclaim',
    base,
  )
  const deps = {
    ...base,
    confirmReclaim,
    panes,
    normWs: (p: string) => p,
    currentWorkspace: ref('/ws'),
    runGroupCtxMenu: ref<unknown>({ workspacePath: '/ws', key: 'g1' }),
    runGroupReclaimableIds: () => reclaimable,
    noteOtherWorkspacesUntouched,
    inRunGroup: () => true,
  }
  const workspace = compile<(path: string) => Promise<void>>(
    block('async function onReclaimWorkspacePanes(', '\nonMounted(() => {'),
    'onReclaimWorkspacePanes',
    deps,
  )
  const group = compile<(action: string) => Promise<void>>(
    `${block('async function runRunGroupCtxAction(', '\n}\n')}\n}`,
    'runRunGroupCtxAction',
    deps,
  )
  return { workspace, group, confirm, toast, reclaimPanesNow, calls }
}

describe.each([
  ['project menu', (h: ReturnType<typeof harness>) => h.workspace('/ws')],
  ['run group menu', (h: ReturnType<typeof harness>) => h.group('reclaim')],
])('%s reclaim asks first', (_name, press) => {
  it('names how many panes will close and reclaims only on OK', async () => {
    const h = harness(['a', 'b', 'c'], true)
    await press(h)
    expect(h.confirm).toHaveBeenCalledTimes(1)
    const [message, opts] = h.confirm.mock.calls[0]
    expect(message).toBe('Close 3 idle panes now?')
    expect(opts).toMatchObject({ title: 'Reclaim now', confirmText: 'OK', cancelText: 'Cancel' })
    expect(h.reclaimPanesNow).toHaveBeenCalledWith(['a', 'b', 'c'])
    expect(h.toast).not.toHaveBeenCalled()
  })

  it('reclaims nothing and says nothing on Cancel', async () => {
    const h = harness(['a', 'b'], false)
    await press(h)
    expect(h.reclaimPanesNow).not.toHaveBeenCalled()
    expect(h.calls).toEqual(['confirm'])
  })

  it('asks nothing and keeps the refusal notice when no pane qualifies', async () => {
    const h = harness([], true)
    await press(h)
    expect(h.confirm).not.toHaveBeenCalled()
    expect(h.reclaimPanesNow).not.toHaveBeenCalled()
    expect(h.toast).toHaveBeenCalledWith('Still busy — reclaim skipped.', { type: 'info' })
  })

  it('keeps the refusal notice when OK finds every pane turned down', async () => {
    const h = harness(['a'], true, 0)
    await press(h)
    expect(h.calls.at(-1)).toBe('toast')
  })
})

describe('run group reclaim keeps its other-workspace note', () => {
  it('notes the other workspaces only once the user said OK', async () => {
    const h = harness(['a'], true)
    await h.group('reclaim')
    expect(h.calls).toEqual(['confirm', 'note', 'reclaim'])
  })
})
