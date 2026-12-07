/**
 * The launch and resume fields of every agent spec come from the CLI
 * declarations (`_declared.ts`, reading `_cli_declarations.ts`). This file
 * holds what the assembly itself does.
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import declarations from '../_cli_declarations'
import { AGENT_SPECS } from '../index'

/** The keys of `AGENT_SPECS` on main (`3f38ece98`), in their order. */
const MAIN_ORDER: string[] = [
  'claude', 'codex', 'antigravity', 'grok', 'kimi', 'opencode', 'qwen', 'kilo', 'pi', 'copilot', 'cursor',
  'aider', 'muse', 'droid', 'mcode', 'goose', 'devin', 'kiro', 'openclaw', 'hermes', 'terminal',
]

describe('agent specs built from the declarations', () => {
  const vendors = AGENT_SPECS.filter((spec) => spec.agentKey !== 'terminal')

  it('still has the spec file of every recorded CLI', () => {
    // A spec file is optional for a CLI declared later, not for these: one
    // deleted by mistake would leave the CLI listed from its declaration
    // alone, losing its hint and patterns.
    const files = Object.keys(import.meta.glob('../*.ts')).map((path) => path.replace(/^\.\.\//, '').replace(/\.ts$/, ''))
    expect(MAIN_ORDER.filter((key) => !files.includes(key))).toEqual([])
  })

  it('lists the plain terminal after every CLI', () => {
    const listed = AGENT_SPECS.map((spec) => spec.agentKey)
    expect(listed.indexOf('terminal')).toBe(listed.length - 1)
  })

  it('puts a value with `$` in it into the arguments as written', () => {
    const claude = vendors.find((spec) => spec.agentKey === 'claude')!
    expect(claude.modelArgs?.('a$&b')).toBe('--model a$&b')
    expect(claude.resumeArgs?.("$'x")).toBe("--resume $'x")
  })
})

describe('a declared CLI with no spec file', () => {
  afterEach(() => {
    vi.doUnmock('../_cli_declarations')
    vi.resetModules()
  })

  it('is listed from its declaration alone, where its order.menu says', async () => {
    // A fake CLI no Rust file declares: devin's declaration under another key,
    // with a resume command, one place after devin, and no agents/<key>.ts.
    const devin = declarations.find((entry) => entry.key === 'devin')!
    const fake = {
      ...devin,
      key: 'nosuchcli',
      label: 'No Such CLI',
      order: { ...devin.order, menu: devin.order.menu + 1 },
      resume: { ...devin.resume, args: ['--resume', '{id}'] },
    }
    vi.resetModules()
    vi.doMock('../_cli_declarations', () => ({ default: [...declarations, fake] }))
    const fresh = await import('../index')

    const keys = fresh.AGENT_SPECS.map((spec) => spec.agentKey)
    expect(keys.indexOf('nosuchcli')).toBe(keys.indexOf('devin') + 1)
    expect(keys.at(-1)).toBe('terminal')
    const spec = fresh.AGENT_SPECS.find((candidate) => candidate.agentKey === 'nosuchcli')!
    expect(spec.label).toBe('No Such CLI')
    expect(spec.defaultCommand).toBe('devin')
    expect(spec.resumeArgs?.('abc')).toBe('--resume abc')
    expect(spec.resumeCommandPattern?.test('devin --resume abc')).toBe(true)
    // The recorded CLIs keep their order around it.
    expect(keys.filter((key) => MAIN_ORDER.includes(key))).toEqual(MAIN_ORDER)
  })
})
