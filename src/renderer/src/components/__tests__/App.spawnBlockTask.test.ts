// A bare-line SPAWN block's task reaches manual_pane.spawn (0.2.51): the
// backend records a commander's dispatch from that call, and without the task
// the dispatch tree shows the pane with nothing to say what it is doing.
// Same technique as App.mcpSpawnGroup.test.ts: the real App functions run,
// only the PTY, messaging and kickoff are replaced.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import ts from 'typescript'
import { describe, expect, it, vi } from 'vitest'
import { parseSpawns } from '../../lib/agentMessaging'
import { resolveReadySpawnGroupId } from '../../lib/runGroups'
import { notePaneRecordWrite } from '../../lib/restoreDiagnostics'

const source = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function appFunction(name: string): string {
  const sync = source.indexOf(`function ${name}(`)
  const start = source.slice(sync - 6, sync) === 'async ' ? sync - 6 : sync
  return source.slice(start, source.indexOf('\n}\n', start) + 2)
}

function harness(waits = false) {
  const names = ['runGroupsOf', 'resumableGroupId', 'assertRequestedSpawnGroup',
    'createRequestedPane', 'spawnRequestedPane', 'handleSpawnRequestsForTurn']
  const parent = { id: 'parent', workspacePath: '/alpha', runGroupId: 'rg-parent', messagingName: 'lead' }
  const panes: { value: Record<string, unknown>[] } = { value: [parent] }
  const spawnPane = vi.fn(async (opts: Record<string, unknown>) => {
    panes.value.push({ id: 'child', messagingName: 'worker', ...opts })
    return 'child'
  })
  const sendQuiet = vi.fn(async () => ({}))
  const deps = {
    panes, spawnPane, sendQuiet, parseSpawns,
    kickoffRequestedPane: vi.fn(async () => true), messaging: { openingWaits: () => waits },
    evaluateTurnSpawns: (requests: { agentKey: string }[]) => requests.map((r) => ({ ok: true, ...r })),
    spawnGateContextFor: () => ({}), opensOnClosedKey: () => false,
    runGroups: { value: [{ id: 'rg-parent' }] },
    runGroupsByWorkspace: { value: {} },
    currentWorkspace: { value: '/alpha' }, activeTab: { value: 'rg-parent' }, runGroupsReady: { value: true },
    normWs: (path: string) => path.replace(/\/+$/, ''), resolveReadySpawnGroupId,
    mcpSpawnCommandOverride: () => '',
    recordDiagnostic: vi.fn(), notePaneRecordWrite, notifyRestore: { toast: vi.fn() },
    i18n: { global: { t: (key: string) => key } }, sendSpawnFeedback: vi.fn(),
  }
  const javascript = ts.transpileModule(`${names.map(appFunction).join('\n')}\nreturn handleSpawnRequestsForTurn`, {
    compilerOptions: { target: ts.ScriptTarget.ES2022 },
  }).outputText
  const handle = new Function(...Object.keys(deps), javascript)(...Object.values(deps)) as
    (parentPaneId: string, parentName: string, text: string) => Promise<void>
  return { handle, sendQuiet, told: deps.sendSpawnFeedback }
}

describe('SPAWN block → manual_pane.spawn', () => {
  it('a pane whose waiting task went in counts as given it', () => {
    expect(source).toMatch(/openingDelivered: \(paneId\) => \{[^}]*if \(pane\) pane\.kickoffStatus = 'sent'/)
  })

  it('a waiting task that was lost is notified, also when the pane asked for something before', () => {
    const at = source.indexOf('openingLost: (paneId, name, moved) => {')
    const body = source.slice(at, source.indexOf('onQueueHandOver', at))
    expect(body.indexOf('sysNotify.clearAttention(paneId)')).toBeGreaterThan(-1)
    expect(body.indexOf('sysNotify.clearAttention(paneId)')).toBeLessThan(body.indexOf("t('notify.opening-lost-body', { name })"))
    expect(body).toContain('sysNotify.forgetPane(paneId)')
    expect(body).toMatch(/let told = sysNotify\.notifyPaneState\([\s\S]*return told\n/)
  })

  it.each([
    ['moved with Navide in front', { moved: true, focused: true }, 1, true],
    ['moved, and the system notification showed', { moved: true, focused: true, notified: true }, 0, true],
    ['moved with Navide behind', { moved: true, focused: false }, 0, false],
    ['moved, but muted', { moved: true, focused: true, muted: true }, 0, false],
    ['closed with Navide in front', { moved: false, focused: true }, 0, false],
  ])('a lost task is said in the window only when no system notification showed for a move: %s', (_name, at, toasts, told) => {
    const from = source.indexOf('openingLost: (paneId, name, moved) => {')
    const javascript = ts.transpileModule(`return { ${source.slice(from, source.indexOf('onQueueHandOver', from))} }`, {
      compilerOptions: { target: ts.ScriptTarget.ES2022 },
    }).outputText
    const toast = vi.fn()
    const deps = {
      startDeclined: () => false, notifyRestore: { toast }, panes: { value: [{ id: 'p' }] },
      sysNotify: { clearAttention: vi.fn(), forgetPane: vi.fn(), notifyPaneState: () => 'notified' in at },
      isPaneMuted: () => 'muted' in at, document: { hasFocus: () => at.focused },
      i18n: { global: { t: (key: string, args: { name: string }) => `${key} ${args.name}` } },
    }
    const { openingLost } = new Function(...Object.keys(deps), javascript)(...Object.values(deps)) as
      { openingLost: (paneId: string, name: string, moved: boolean) => boolean }
    expect(openingLost('p', 'helper', at.moved)).toBe(told)
    expect(toast.mock.calls).toEqual(toasts ? [['notify.opening-lost-body helper', { type: 'info' }]] : [])
  })

  it.each([true, false])('tells whoever opened the pane that its task waits (%s), not to send it again', async (waits) => {
    const h = harness(waits)
    await h.handle('parent', 'lead', '---SPAWN-START---\nagent: codex\nname: worker\ntask: review it\n---SPAWN-END---')
    expect(h.told.mock.calls).toEqual(waits ? [['lead', 'partial', expect.stringMatching(/queued.*sent automatically.*Do not send it again/)]] : [])
  })

  it('carries the task, next to opened_by, for the dispatch record', async () => {
    const h = harness()
    await h.handle('parent', 'lead', [
      '---SPAWN-START---',
      'agent: codex',
      'name: worker',
      'task: review fix/git-panel-poll',
      '---SPAWN-END---',
    ].join('\n'))
    expect(h.sendQuiet).toHaveBeenCalledWith('manual_pane.spawn', expect.objectContaining({
      pane_id: 'child', origin: 'mcp', opened_by: 'parent', task: 'review fix/git-panel-poll',
    }))
  })
})
