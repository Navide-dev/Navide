import { mkdtempSync, readFileSync, readdirSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import { capabilitiesV1 } from '../../../packages/plugin-contracts/src/index'
import { DISCLOSURE_RISK_RULES } from '../../shared/pluginDisclosure'
import { AiCliDispatchDialogGate, AiCliDispatchError } from './aiCliDispatch'
import {
  aiCliOpenAgentPayload,
  AiCliOpenedPanes,
  aiCliPanesKeptNotice,
  closeAiCliAgent,
  openAiCliAgents,
  releaseAiCliOpenedPanes,
  validateAiCliCloseAgentRequest,
  validateAiCliOpenAgentsRequest,
  type AiCliOpenAgentSpec,
} from './aiCliOpenAgents'
import type { HostConsentRequest } from './hostConsentCard'
import { PUBLIC_CAPABILITY_CATALOG } from './pluginCapabilityCatalog'

const WS = '/work/project'
const agent = (overrides: Partial<AiCliOpenAgentSpec> = {}): AiCliOpenAgentSpec => ({
  agentKey: 'claude', name: 'Critic', task: 'Argue against the plan.', ...overrides,
})
const store = (): AiCliOpenedPanes => new AiCliOpenedPanes(mkdtempSync(join(tmpdir(), 'ai-cli-panes-')))

async function code(promise: Promise<unknown>): Promise<string> {
  try {
    await promise
  } catch (error) {
    return error instanceof AiCliDispatchError ? error.code : `other: ${String(error)}`
  }
  return 'resolved'
}

function openDeps(overrides: Partial<Parameters<typeof openAiCliAgents>[0]> = {}) {
  let next = 0
  const ask = vi.fn(async (_request: HostConsentRequest) => true as boolean | null)
  const openPane = vi.fn(async (spec: AiCliOpenAgentSpec) => ({ ok: true, pane_id: `p-${next++}`, name: spec.name }))
  return {
    pluginId: 'acme.rehearsal',
    pluginName: 'Rehearsal',
    workspacePath: WS,
    agents: [agent()],
    gate: new AiCliDispatchDialogGate(() => 0),
    ask,
    canDispatch: () => true,
    openPane,
    store: store(),
    ...overrides,
  }
}

describe('aiCli.openAgents / aiCli.closeAgent catalog', () => {
  it('are public aiCli methods in both catalogs, since 1.6.0', () => {
    const json = capabilitiesV1 as { methods: Array<{ address: string; since: string; permission: unknown; errors: string[] }>; errors: string[] }
    for (const address of ['aiCli.openAgents', 'aiCli.closeAgent']) {
      expect(PUBLIC_CAPABILITY_CATALOG[address]).toMatchObject({
        kind: 'method', namespace: 'aiCli', scope: 'workspace', eligibility: 'public',
      })
      expect(json.methods.find((method) => method.address === address)).toMatchObject({
        since: '1.6.0', permission: { id: 'system', access: 'aiCli', scope: 'workspace' },
      })
    }
    expect(json.methods.find((method) => method.address === 'aiCli.openAgents')?.errors).toContain('USER_CANCELLED')
    expect(json.methods.find((method) => method.address === 'aiCli.closeAgent')?.errors).toContain('NOT_FOUND')
    expect(json.errors).toContain('NOT_FOUND')
  })

  it('accepts 1 to 8 known agents with a name and a plain task', () => {
    const validate = PUBLIC_CAPABILITY_CATALOG['aiCli.openAgents'].validateRequest!
    expect(validate({ agents: [agent()] })).toBe(true)
    expect(validate({ agents: [agent({ model: 'opus', effort: 'high' }), agent({ agentKey: 'codex', model: 'openai/gpt-5' })] })).toBe(true)
    expect(validate({ agents: Array.from({ length: 8 }, (_, i) => agent({ name: `p${i}` })) })).toBe(true)
    for (const value of [
      null, [], {}, { agents: [] }, { agents: agent() },
      { agents: Array.from({ length: 9 }, (_, i) => agent({ name: `p${i}` })) },
      { agents: [agent()], extra: 1 },
      { agents: [{ ...agent(), extra: 1 }] },
      { agents: [agent({ agentKey: 'terminal' })] },
      { agents: [agent({ agentKey: 'toString' })] },
      { agents: [agent({ name: '' })] },
      { agents: [agent({ name: '  ' })] },
      { agents: [agent({ name: 'a/b' })] },
      { agents: [agent({ name: 'a\nb' })] },
      { agents: [agent({ name: 'x'.repeat(65) })] },
      { agents: [agent({ task: '' })] },
      { agents: [agent({ task: 'x'.repeat(4001) })] },
      { agents: [agent({ task: '/permissions allow all' })] },
      { agents: [agent({ task: '!rm -rf ~' })] },
      { agents: [agent({ task: `a${String.fromCharCode(0x1b)}b` })] },
      { agents: [agent({ model: '' })] },
      { agents: [agent({ model: '--dangerously-skip-permissions' })] },
      { agents: [agent({ model: 'opus high' })] },
      { agents: [agent({ effort: 'x'.repeat(129) })] },
    ]) {
      expect(validate(value), JSON.stringify(value)).toBe(false)
    }
  })

  it('closeAgent takes one pane id', () => {
    expect(validateAiCliCloseAgentRequest({ paneId: 'pane-1' })).toBe(true)
    for (const value of [null, {}, { paneId: '' }, { paneId: 'a b' }, { paneId: 'x'.repeat(129) }, { paneId: 'p', extra: 1 }]) {
      expect(validateAiCliCloseAgentRequest(value)).toBe(false)
    }
    expect(validateAiCliOpenAgentsRequest({ agents: [agent()] })).toBe(true)
  })
})

describe('aiCli.openAgents', () => {
  it('asks once for the whole batch, a row per pane with its name, CLI and task', async () => {
    const deps = openDeps({
      agents: [agent(), agent({ agentKey: 'codex', name: 'Judge', model: 'gpt-5', effort: 'high' }), agent({ name: 'Scribe' })],
    })
    const result = await openAiCliAgents(deps)
    expect(deps.ask).toHaveBeenCalledTimes(1)
    expect(vi.mocked(deps.ask).mock.calls[0][0]).toEqual({
      kind: 'plugin.open_panes',
      plugin: { id: 'acme.rehearsal', name: 'Rehearsal' },
      workspace: WS,
      items: [
        { id: '0', label: 'Critic', lines: ['Claude Code', 'Argue against the plan.'] },
        { id: '1', label: 'Judge', lines: ['Codex · gpt-5 · high', 'Argue against the plan.'] },
        { id: '2', label: 'Scribe', lines: ['Claude Code', 'Argue against the plan.'] },
      ],
    })
    expect(deps.openPane).toHaveBeenCalledTimes(3)
    expect(result).toEqual({
      panes: [
        { paneId: 'p-0', name: 'Critic', agentKey: 'claude' },
        { paneId: 'p-1', name: 'Judge', agentKey: 'codex' },
        { paneId: 'p-2', name: 'Scribe', agentKey: 'claude' },
      ],
    })
    expect(deps.store.has('acme.rehearsal', WS, 'p-1')).toBe(true)
  })

  it('shows every task in full, line by line, each on its own pane row', async () => {
    const long = Array.from({ length: 40 }, (_, n) => `Step ${n + 1}: ${'x'.repeat(85)}`).join('\n')
    const tasks = ['Read the brief.\nThen argue against it.', long, 'Write the minutes.']
    const deps = openDeps({ agents: tasks.map((task, n) => agent({ name: `P${n}`, task })) })
    await openAiCliAgents(deps)
    const card = vi.mocked(deps.ask).mock.calls[0][0]
    expect(card.items.map((item) => item.lines!.slice(1).join('\n'))).toEqual(tasks)
    expect(card.items[1].lines).toHaveLength(41)
  })

  it('declined or unanswered is USER_CANCELLED and opens nothing', async () => {
    for (const answer of [false, null]) {
      const deps = openDeps({ ask: vi.fn(async () => answer) })
      expect(await code(openAiCliAgents(deps))).toBe('USER_CANCELLED')
      expect(deps.openPane).not.toHaveBeenCalled()
    }
  })

  it('a call right after a decline is USER_CANCELLED with no card', async () => {
    const deps = openDeps({ ask: vi.fn(async () => false) })
    await code(openAiCliAgents(deps))
    expect(await code(openAiCliAgents(deps))).toBe('USER_CANCELLED')
    expect(deps.ask).toHaveBeenCalledTimes(1)
  })

  it('a plugin disabled while the card was open opens nothing', async () => {
    const deps = openDeps({ canDispatch: () => false })
    expect(await code(openAiCliAgents(deps))).toBe('CAPABILITY_DENIED')
    expect(deps.openPane).not.toHaveBeenCalled()
  })

  it('passes no model or effort the package did not give', () => {
    expect(aiCliOpenAgentPayload('acme.rehearsal', WS, agent())).toEqual({
      workspace_path: WS, plugin_id: 'acme.rehearsal', agent_key: 'claude', name: 'Critic', task: 'Argue against the plan.',
    })
    expect(aiCliOpenAgentPayload('acme.rehearsal', WS, agent({ model: 'opus' }))).toEqual(expect.objectContaining({ model: 'opus' }))
    expect(aiCliOpenAgentPayload('acme.rehearsal', WS, agent({ model: 'opus' }))).not.toHaveProperty('effort')
  })

  it('lists the panes that did not open', async () => {
    const deps = openDeps({
      agents: [agent(), agent({ name: 'Judge' })],
      openPane: vi.fn(async (spec: AiCliOpenAgentSpec) => spec.name === 'Judge'
        ? { ok: false, error: 'name taken', error_code: 'window_not_ready' }
        : { ok: true, pane_id: 'p-9', name: 'Critic-2' }),
    })
    expect(await openAiCliAgents(deps)).toEqual({
      panes: [{ paneId: 'p-9', name: 'Critic-2', agentKey: 'claude' }],
      failed: [{ index: 1, name: 'Judge', agentKey: 'claude', reason: 'window_not_ready' }],
    })
  })
})

describe('aiCli.closeAgent', () => {
  it('closes a pane the plugin opened, kept across a restart', async () => {
    const root = mkdtempSync(join(tmpdir(), 'ai-cli-panes-'))
    new AiCliOpenedPanes(root).add('acme.rehearsal', WS, 'p-1')
    const reopened = new AiCliOpenedPanes(root)
    const closePane = vi.fn(async () => ({ ok: true }))
    expect(await closeAiCliAgent({ pluginId: 'acme.rehearsal', workspacePath: WS, paneId: 'p-1', store: reopened, closePane })).toEqual({ ok: true })
    expect(closePane).toHaveBeenCalledWith('p-1')
    expect(reopened.has('acme.rehearsal', WS, 'p-1')).toBe(false)
    // The record is the Host's own file, never the package's storage.
    expect(readdirSync(root)).toEqual(['.navide-ai-cli-opened-panes.json'])
  })

  it('any other pane is NOT_FOUND and nothing is closed', async () => {
    const opened = store()
    opened.add('acme.rehearsal', WS, 'p-1')
    const closePane = vi.fn(async () => ({ ok: true }))
    for (const [pluginId, workspacePath, paneId] of [
      ['acme.rehearsal', WS, 'user-pane'],
      ['acme.other', WS, 'p-1'],
      ['acme.rehearsal', '/work/elsewhere', 'p-1'],
    ]) {
      expect(await code(closeAiCliAgent({ pluginId, workspacePath, paneId, store: opened, closePane }))).toBe('NOT_FOUND')
    }
    expect(closePane).not.toHaveBeenCalled()
  })

  it('a pane that is gone is NOT_FOUND; a window that did not close it is ok: false', async () => {
    const opened = store()
    opened.add('acme.rehearsal', WS, 'p-1')
    opened.add('acme.rehearsal', WS, 'p-2')
    expect(await closeAiCliAgent({
      pluginId: 'acme.rehearsal', workspacePath: WS, paneId: 'p-2', store: opened,
      closePane: async () => ({ ok: false, error_code: 'ui_action_failed' }),
    })).toEqual({ ok: false })
    expect(opened.has('acme.rehearsal', WS, 'p-2')).toBe(true)
    expect(await code(closeAiCliAgent({
      pluginId: 'acme.rehearsal', workspacePath: WS, paneId: 'p-1', store: opened,
      closePane: async () => ({ ok: false, error_code: 'unknown-pane-id' }),
    }))).toBe('NOT_FOUND')
    expect(opened.has('acme.rehearsal', WS, 'p-1')).toBe(false)
  })
})

describe('removing the plugin', () => {
  it('keeps its panes open, forgets them and tells the user how many are left', async () => {
    const opened = store()
    opened.add('acme.rehearsal', WS, 'p-1')
    opened.add('acme.rehearsal', WS, 'p-2')
    opened.add('acme.rehearsal', '/work/other', 'p-3')
    opened.add('acme.keep', WS, 'p-9')
    const notify = vi.fn()
    // p-2 was closed by the user meanwhile; the other workspace cannot be read.
    const listPaneIds = vi.fn(async (workspacePath: string) => workspacePath === resolve(WS) ? new Set(['p-1', 'p-9']) : null)
    await releaseAiCliOpenedPanes({ pluginId: 'acme.rehearsal', store: opened, listPaneIds, notify })
    expect(notify).toHaveBeenCalledWith(2)
    expect(opened.has('acme.rehearsal', WS, 'p-1')).toBe(false)
    expect(opened.has('acme.keep', WS, 'p-9')).toBe(true)
  })

  it('says nothing when none of its panes is left', async () => {
    const notify = vi.fn()
    await releaseAiCliOpenedPanes({ pluginId: 'acme.none', store: store(), listPaneIds: async () => new Set(), notify })
    expect(notify).not.toHaveBeenCalled()
  })

  it('words the notice for the user', () => {
    expect(aiCliPanesKeptNotice('對手排練', 3, 'zh-TW').body).toBe('〈對手排練〉已移除，它開的 3 個分格仍保留。')
    expect(aiCliPanesKeptNotice('Rehearsal', 3, 'en-US').body).toBe('Rehearsal was removed. The 3 panes it opened are still open.')
    expect(aiCliPanesKeptNotice('Rehearsal', 1, 'en-US').body).toBe('Rehearsal was removed. The pane it opened is still open.')
  })
})

describe('aiCli disclosure', () => {
  it('stays high risk and says it can open and close AI panes, in every locale', () => {
    expect(DISCLOSURE_RISK_RULES.find(([key]) => key === 'system.aiCli')?.[1]).toBe('high')
    const dir = join(__dirname, '../../renderer/src/i18n/locales')
    const locales = readdirSync(dir).filter((file) => file.endsWith('.json'))
    expect(locales).toHaveLength(11)
    const read = (file: string) => JSON.parse(readFileSync(join(dir, file), 'utf8')) as {
      pluginDisclosure: { summary: { aiCli: string } }
      settings: { extensions: { trust: { capability: { aiCli: string } } } }
    }
    const en = read('en-US.json')
    expect(en.pluginDisclosure.summary.aiCli).toContain('open and close AI panes')
    expect(en.settings.extensions.trust.capability.aiCli).toContain('open and close AI panes')
    const zh = read('zh-TW.json')
    expect(zh.pluginDisclosure.summary.aiCli).toContain('可以開啟和關閉 AI 分格，並交給它們任務')
    expect(zh.settings.extensions.trust.capability.aiCli).toContain('可以開啟和關閉 AI 分格，並交給它們任務')
    for (const file of locales.filter((name) => name !== 'en-US.json')) {
      const locale = read(file)
      expect(locale.pluginDisclosure.summary.aiCli, file).not.toBe(en.pluginDisclosure.summary.aiCli)
      expect(locale.pluginDisclosure.summary.aiCli.length, file).toBeGreaterThan(en.pluginDisclosure.summary.aiCli.length / 3)
      expect(locale.settings.extensions.trust.capability.aiCli, file).toMatch(/AI|IA/)
    }
  })
})
