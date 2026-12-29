import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { AGENT_SPECS, REMOTE_AGENT_KEY } from '@navide/plugin-shell'

import { ACP_ONLY_AGENT_SPECS, acpOnlyAgentSpec, acpSpawnInProgress, duringAcpSpawn } from '../acpOnlyAgents'

// App.vue's paneAgentSpec appends acpOnlyAgentSpec after its existing lookups
// (agentSpecs, then the remote stub). These pin that the fallback can never
// change what an existing CLI resolves to, and that an ACP-only CLI resolves
// only for an ACP spawn while the switch is on.

describe('acpOnlyAgentSpec', () => {
  it('shadows no existing CLI: no ACP-only key is a terminal CLI or the remote stub', () => {
    const existing = new Set([...AGENT_SPECS.map((s) => s.agentKey), REMOTE_AGENT_KEY])
    for (const spec of ACP_ONLY_AGENT_SPECS) expect(existing.has(spec.agentKey)).toBe(false)
  })

  it('answers nothing for any existing CLI, whatever the display and switch', () => {
    expect(AGENT_SPECS.length).toBeGreaterThanOrEqual(14)
    for (const { agentKey } of AGENT_SPECS) {
      for (const display of [undefined, 'tui', 'acp']) {
        for (const on of [false, true]) expect(acpOnlyAgentSpec(agentKey, display, on)).toBeUndefined()
      }
    }
  })

  it('resolves Gemini CLI only for an ACP spawn with the switch on', () => {
    expect(acpOnlyAgentSpec('gemini', 'acp', true)).toMatchObject({ agentKey: 'gemini', label: 'Gemini CLI' })
    expect(acpOnlyAgentSpec('gemini', 'acp', false)).toBeUndefined()
    expect(acpOnlyAgentSpec('gemini', 'tui', true)).toBeUndefined()
    expect(acpOnlyAgentSpec('gemini', undefined, true)).toBeUndefined()
  })
})

describe('duringAcpSpawn', () => {
  it('is false again after the spawn returns, returns early, or throws', async () => {
    expect(acpSpawnInProgress()).toBe(false)
    expect(duringAcpSpawn(() => acpSpawnInProgress())).toBe(true)
    expect(acpSpawnInProgress()).toBe(false)

    expect(() => duringAcpSpawn(() => { throw new Error('spawn failed') })).toThrow('spawn failed')
    expect(acpSpawnInProgress()).toBe(false)

    // An async spawn (spawnPane): set through its synchronous start only.
    let seen: boolean | undefined
    const spawned = duringAcpSpawn(async () => {
      seen = acpSpawnInProgress()
      if (seen) return null // early return
      return 'pane'
    })
    expect(seen).toBe(true)
    expect(acpSpawnInProgress()).toBe(false)
    await expect(spawned).resolves.toBeNull()

    const rejected = duringAcpSpawn(async () => {
      await Promise.resolve()
      throw new Error('late failure')
    })
    expect(acpSpawnInProgress()).toBe(false)
    await expect(rejected).rejects.toThrow('late failure')
    expect(acpSpawnInProgress()).toBe(false)
  })
})

describe('App.vue reaches an ACP-only spec from onAcpSpawn only', () => {
  const app = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

  // Two ACP spawns, each asked for on purpose: a pane opened as ACP, and an ACP
  // pane put back as one after a switch to another CLI (spawnAcpBack).
  it('paneAgentSpec asks for it as an ACP spawn only inside duringAcpSpawn, which only onAcpSpawn and spawnAcpBack use', () => {
    expect(app).toContain("?? acpOnlyAgentSpec(agentKey, acpSpawnInProgress() ? 'acp' : undefined, acpEnabled.value)")
    expect(app.match(/duringAcpSpawn\(/g)).toHaveLength(2)
    const body = (head: string): string => app.slice(app.indexOf(head), app.indexOf('\n}\n', app.indexOf(head)))
    const fn = body('async function onAcpSpawn(')
    expect(fn.match(/duringAcpSpawn\(/g)).toHaveLength(1)
    expect(fn).toContain('await duringAcpSpawn(() => spawnPane(opts))')
    const back = body('function spawnAcpBack(')
    expect(back.match(/duringAcpSpawn\(/g)).toHaveLength(1)
    expect(back).toContain('return duringAcpSpawn(() => spawnPane(asAcp))')
  })
})
