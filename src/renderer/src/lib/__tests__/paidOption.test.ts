// What counts as an option or a command that spends or commits the user's
// money. The cases are shared with backend/tests/test_paid_option.py, so the
// two readings cannot drift apart.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { evaluateSpawnRequest } from '../agentSpawnGate'
import { isPaidCommand, isPaidOption, paidMenuRows } from '../paidOption'

const cases = JSON.parse(
  readFileSync(resolve(__dirname, '../../../../../backend/tests/data/paid_option_cases.json'), 'utf8'),
) as Record<'paid_options' | 'other_options' | 'paid_commands' | 'claude_extra_commands' | 'other_commands', string[]>
  & Record<'wrapped_options' | 'described_options', [string, string][]>
  & { menus: [string, string[], number[]][] }

const app = readFileSync(resolve(__dirname, '../../App.vue'), 'utf8')

describe('isPaidOption', () => {
  it.each(cases.paid_options)('recognises %j', (option) => expect(isPaidOption(option)).toBe(true))
  it.each(cases.other_options)('leaves %j alone', (option) => expect(isPaidOption(option)).toBe(false))
  it.each(cases.wrapped_options)('reads %j whole when it wraps onto %j', (option, below) => {
    expect(isPaidOption(option)).toBe(false)
    expect(isPaidOption(option, below)).toBe(true)
  })
  it.each(cases.described_options)('is not turned by what describes %j', (option, below) =>
    expect(isPaidOption(option, below)).toBe(false))
})

describe('paidMenuRows', () => {
  it.each(cases.menus)('reads %j with %j', (question, options, paid) =>
    expect(paidMenuRows(question, options.map((o) => [o, '']))).toEqual(paid))
})

describe('isPaidCommand', () => {
  it.each(cases.paid_commands)('recognises %j', (text) => expect(isPaidCommand(text)).toBe(true))
  it.each(cases.other_commands)('leaves %j alone', (text) => expect(isPaidCommand(text, 'claude')).toBe(false))
  it.each(cases.claude_extra_commands)('recognises %j in a Claude pane alone', (text) => {
    expect(isPaidCommand(text, 'claude')).toBe(true)
    for (const agent of ['', 'codex']) expect(isPaidCommand(text, agent)).toBe(false)
  })
})

describe('where a paid command is stopped', () => {
  it('is refused by injectText before anything is logged or written', () => {
    const body = app.slice(app.indexOf('async function injectText('))
    const refusal = body.indexOf('if (isPaidCommand(text, ')
    expect(refusal).toBeGreaterThan(-1)
    expect(refusal).toBeLessThan(body.indexOf("backend.send('terminal.log_sent'"))
    expect(refusal).toBeLessThan(body.indexOf("backend.send('terminal.input'"))
  })

  const gate = (agent: string, task: string) => evaluateSpawnRequest({ agent, name: 'worker-2', task }, {
    validAgentKeys: ['claude', 'terminal'], isNameTaken: () => false,
    parentChildCount: 0, cliPaneCount: 0, parentDepth: 0,
    modelCapabilityFor: () => undefined, launchCommandOverridden: () => false,
  })
  // Every label of what the user starts, and no other injection's.
  it('lets what the user starts use /fast, by the label it is sent with', () => {
    const own = /isPaidCommand\(text, (\/.+?\/)\.test\(logLabel \?\? ''\) \? '' : agent\)/.exec(app)?.[1]
    expect(own).toBe('/^(?:skill-cast$|loop-|arena-(?:task|ask)$|continue-button$)/')
    const re = new RegExp(own!.slice(1, -1))
    for (const label of ['skill-cast', 'loop-start', 'loop-continue', 'loop-resume', 'arena-task', 'arena-ask', 'continue-button']) {
      expect(app).toContain(`'${label}'`)
      expect(re.test(label)).toBe(true)
    }
    for (const label of ['agent-spawn', 'agent-msg', 'mcp-task', 'plugin-dispatch', 'arena-answer', 'arena-review', 'failover-continue', 'kickoff:stage-1', 'role:x']) expect(re.test(label)).toBe(false)
  })

  it.each([...cases.paid_commands, ...cases.claude_extra_commands])('refuses a pane asked for with %j, and says why', (task) =>
    expect(gate('claude', task)).toEqual({ ok: false, reason: 'task 開頭是付費指令，只能由使用者在電腦上輸入' }))
  it('opens any other pane, a shell with such a path included', () => {
    for (const task of cases.other_commands) expect(gate('claude', task).ok).toBe(true)
    expect(gate('terminal', '/upgrade').ok).toBe(true)
    expect(gate('terminal', '/fast').ok).toBe(true)
  })

  it('stops a skill or a loop with the reason, but never the turning off of a loop', () => {
    const from = app.indexOf('async function togglePaneLoop(')
    const body = app.slice(from, app.indexOf('\n}\n', from))
    const refusal = body.indexOf('if (!pane.loopActive && (isPaidCommand(skill.prompt)')
    expect(refusal).toBeGreaterThan(-1)
    expect(refusal).toBeLessThan(body.indexOf('injectPane('))
    expect(body.slice(refusal)).toMatch(/^[^{]*\{\s*notifyRestore\.toast\(i18n\.global\.t\('pane\.terminal\.paid-command-refused'/)
  })
})
