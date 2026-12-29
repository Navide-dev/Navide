// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { dedupeRestorablePanes } from '../../platform/plugin-shell/lib/resume-command'

const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)
function decl(name: string): string {
  const node = ast.statements.find((n) => ts.isFunctionDeclaration(n) && n.name?.text === name)
  if (!node) throw new Error(`${name} not found`)
  return node.getText(ast)
}
const js = ts.transpileModule(['toastSameConversation', 'tellTwinNotOpened'].map(decl).join('\n'), {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None },
}).outputText

/** The window, holding these panes. */
function harness(...ids: string[]) {
  const toast = vi.fn()
  const passOnRestored = vi.fn()
  const paneJoined = vi.fn()
  const scope: Record<string, unknown> = {
    panes: { value: ids.map((id) => ({ id })) }, notifyRestore: { toast },
    i18n: { global: { t: (key: string, args?: object) => `${key} ${JSON.stringify(args)}` } },
    normalizeResumeSessionId: (_agent: string, id: string) => id,
    loadMessagingNames: () => ({ m1: 'one', m2: 'two', r1: 'A', r2: 'A-2' }), messaging: { passOnRestored },
    backend: {}, useChannels: () => ({ paneJoined }),
  }
  const tellTwinNotOpened = new Function(...Object.keys(scope), `${js}\nreturn tellTwinNotOpened`)(...Object.values(scope)) as
    (saved: object[], kept: object[], workspacePath: string, everywhere: object[]) => void
  return { toast, passOnRestored, paneJoined, tellTwinNotOpened, panes: scope.panes as { value: object[] } }
}

describe('saved panes on one conversation, which open as one', () => {
  beforeEach(() => localStorage.clear())
  const pane = (pane_id: string, custom_name = '', session_id = 'sid') => ({ pane_id, custom_name, session_id, agent: 'claude', spawn_status: 'spawned' })
  /** What opening the app says for these records. */
  function openApp(...saved: object[]): string[] {
    const h = harness()
    h.tellTwinNotOpened(saved, dedupeRestorablePanes(saved), '/ws', saved)
    return h.toast.mock.calls.map(([text]) => text.replace('restore.same-conversation ', ''))
  }

  it('are told by name, and only the first time', () => {
    const saved = [pane('a', 'A'), pane('b', 'B'), pane('c', 'C', 'other')]
    expect(openApp(...saved)).toEqual(['{"a":"A","b":"B"}'])
    expect(openApp(...saved)).toEqual([])
  })

  it('go by the name they are messaged by when nobody named them', () => {
    expect(openApp(pane('m1'), pane('m2'))).toEqual(['{"a":"one","b":"two"}'])
  })

  // Opened from the history, the second pane takes the name of the first.
  it('go by the names on their titles when both were given the same one', () => {
    expect(openApp(pane('r1', 'A'), pane('r2', 'A'))).toEqual(['{"a":"A","b":"A-2"}'])
  })

  it('leave the chat of the one not opened to the one that is, whatever their names, by the id it gets when restored', () => {
    const h = harness()
    const saved = [pane('a', 'A'), pane('b', 'A'), pane('c', 'C', 'other')]
    h.tellTwinNotOpened(saved, dedupeRestorablePanes(saved), '/ws', saved)
    expect(h.paneJoined.mock.calls.map(([gone]) => gone)).toEqual(['b'])
    const ids = h.paneJoined.mock.calls[0][1] as () => string[]
    expect(ids()).toEqual(['a'])
    h.panes.value = [{ id: 'a9', formerPaneIds: ['a'] }]
    expect(ids()).toEqual(['a9', 'a'])
  })

  it('pass on what waits for the one not opened, each time and to the pane that is', () => {
    for (let i = 0; i < 2; i++) {
      const h = harness()
      const saved = [pane('r1', 'A'), pane('r2', 'A'), pane('m1')]
      h.tellTwinNotOpened(saved, dedupeRestorablePanes(saved), '/ws', saved)
      expect(h.passOnRestored.mock.calls).toEqual([['/ws', 'A-2', 'A'], ['/ws', 'one', 'A']])
    }
  })

  it('keep what waits for another pane that has the name by now', () => {
    const h = harness()
    const saved = [pane('r1', 'A'), pane('r2', 'A'), pane('n', 'A-2', 'other')]
    h.tellTwinNotOpened(saved, dedupeRestorablePanes(saved), '/ws', saved)
    expect(h.passOnRestored).not.toHaveBeenCalled()
    expect(h.toast).toHaveBeenCalledTimes(1)
  })

  // The window restores only its own groups: a detached one, or all others while one comes back, is not among them.
  it('keep what waits for a pane of another window that has the name by now', () => {
    const h = harness()
    const saved = [pane('r1', 'A'), pane('r2', 'A')]
    h.tellTwinNotOpened(saved, dedupeRestorablePanes(saved), '/ws', [...saved, pane('n', 'A-2', 'other')])
    expect(h.passOnRestored).not.toHaveBeenCalled()
    expect(h.toast).toHaveBeenCalledTimes(1)
    // One that was closed holds no name.
    h.tellTwinNotOpened(saved, dedupeRestorablePanes(saved), '/ws', [...saved, { ...pane('n', 'A-2', 'other'), spawn_status: 'removed' }])
    expect(h.passOnRestored.mock.calls).toEqual([['/ws', 'A-2', 'A']])
  })

  it.each([['the same name', pane('b', 'A')], ['no name', pane('b')]])('are not told with %s: one pane saved twice', (_what, second) => {
    expect(openApp(pane('a', 'A'), second)).toEqual([])
  })

  it('are told one at a time, and none is left out', () => {
    const saved = [pane('a', 'A'), pane('b', 'B'), pane('c', 'C')]
    expect(openApp(...saved)).toEqual(['{"a":"A","b":"B"}'])
    expect(openApp(...saved)).toEqual(['{"a":"A","b":"C"}'])
    expect(openApp(...saved)).toEqual([])
  })

  it('are not told of a pane this window has', () => {
    const h = harness('b')
    h.tellTwinNotOpened([pane('a', 'A'), pane('b', 'B')], [pane('a', 'A')], '/ws', [])
    expect(h.toast).not.toHaveBeenCalled()
  })

  // It runs before any pane is restored: an error here would leave the workspace empty.
  it('are told all the same when the storage is full', () => {
    const setItem = vi.fn(() => { throw new DOMException('full', 'QuotaExceededError') })
    vi.stubGlobal('localStorage', { getItem: () => null, setItem })
    try {
      expect(openApp(pane('a', 'A'), pane('b', 'B'))).toEqual(['{"a":"A","b":"B"}'])
      expect(setItem).toHaveBeenCalled()
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('are told where they become one, unless another workspace was opened meanwhile', () => {
    expect(source).toContain('toRestore = dedupeRestorablePanes(toRestore)\n')
    expect(source).toContain('  if (!isStale?.()) tellTwinNotOpened(toRestore, dedupeRestorablePanes(toRestore), workspacePath, allProjectPanes)')
  })
})
