/**
 * Records the agent specs as the app sees them, so a change to where their
 * launch and resume fields live can be held to them.
 *
 * `agent_specs_main.json` (beside this file) was first written by this file
 * on main (`3f38ece98`), before any of those fields moved:
 *
 *   NAVIDE_RECORD_MAIN=1 bun run vitest run src/renderer/src/platform/plugin-shell/agents/__tests__/mainRecording.test.ts
 *
 * Without the variable the same rendering is compared with the file, so it is
 * never edited by hand: a change meant to alter a spec reruns the command.
 *
 * Every spec is recorded whole, in `AGENT_SPECS` order (the spawn menus and
 * settings lists), keys sorted: a value as JSON, a pattern as `/source/flags`,
 * and a function as `[function]`, except the three that build arguments,
 * which are recorded by what they return for a placeholder value.
 */
import { readFileSync, writeFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

import { expect, it } from 'vitest'

import { AGENT_SPECS, CLI_AGENT_SPECS, REBUILD_CAPABLE_AGENTS, RESTORE_PIN_AGENTS } from '../index'

const FILE = fileURLToPath(new URL('./agent_specs_main.json', import.meta.url))

/** The argument builders, and the placeholder each is called with. */
const BUILDERS: Record<string, string> = { modelArgs: 'M', effortArgs: 'E', resumeArgs: 'ID' }

function plain(value: unknown, name = ''): unknown {
  if (value === undefined) return '[undefined]'
  if (typeof value === 'function') {
    const placeholder = BUILDERS[name]
    return placeholder === undefined ? '[function]' : `(${placeholder}) => ${(value as (v: string) => string)(placeholder)}`
  }
  if (value instanceof RegExp) return `/${value.source}/${value.flags}`
  if (Array.isArray(value)) return value.map((item) => plain(item))
  if (value !== null && typeof value === 'object') {
    return Object.fromEntries(
      Object.keys(value)
        .sort()
        .map((key) => [key, plain((value as Record<string, unknown>)[key], key)]),
    )
  }
  return value
}

/** One spec member or list per line, so a changed field is a one-line diff. */
function render(): string {
  const specs = AGENT_SPECS.map((spec) => {
    const fields = plain(spec) as Record<string, unknown>
    const lines = Object.entries(fields).map(([key, value]) => `  ${JSON.stringify(key)}: ${JSON.stringify(value)}`)
    return ` {\n${lines.join(',\n')}\n }`
  })
  const lists = {
    CLI_AGENT_SPECS: CLI_AGENT_SPECS.map((spec) => spec.agentKey),
    REBUILD_CAPABLE_AGENTS,
    RESTORE_PIN_AGENTS,
  }
  const listLines = Object.entries(lists).map(([key, value]) => ` ${JSON.stringify(key)}: ${JSON.stringify(value)}`)
  return `{\n "AGENT_SPECS": [\n${specs.join(',\n')}\n ],\n${listLines.join(',\n')}\n}\n`
}

it('renders the agent specs exactly as recorded on main', () => {
  const rendered = render()
  if (process.env.NAVIDE_RECORD_MAIN === '1') writeFileSync(FILE, rendered, 'utf8')
  expect(rendered, 'agent_specs_main.json differs: see the header of this file').toBe(readFileSync(FILE, 'utf8'))
})
