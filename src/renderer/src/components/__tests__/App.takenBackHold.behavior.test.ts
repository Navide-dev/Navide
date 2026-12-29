import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { expect, it } from 'vitest'

// After a reload a pane shows an old screen until its CLI draws it again. A
// message typed meanwhile goes in behind whatever the user had in the box.
const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)
const node = ast.statements.find((n) => ts.isFunctionDeclaration(n) && n.name?.text === 'deliveryHoldKey')!
const js = ts.transpileModule(node.getText(ast), { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText

function holdOf(agentKey: string, awaits: boolean, key: string | null = null): string | null {
  const no = (): boolean => false
  const scope: Record<string, unknown> = {
    messagingHoldKey: () => key,
    switchPendingHolds: new Set(),
    acpHandoffRefused: no, hasQueuedModel: no, limitMenuShown: no, paidMenuOnScreen: no, waitsForSessionChoice: no,
    trustDialogUp: no, updatePromptOnScreen: no, userDialogShown: no,
    paidGuard: { waits: no },
    panes: { value: [{ id: 'p1', agentKey }] },
    paneRefs: { p1: { awaitsRedraw: () => awaits } },
    paneScreenAgentKey: (pane?: { agentKey: string }) => pane?.agentKey,
  }
  const known = new Proxy(scope, { has: (_, name) => typeof name === 'string' && !(name in globalThis), get: (all, name) => (name in all ? all[name as string] : no) })
  return new Function('scope', `with (scope) { ${js}; return deliveryHoldKey('p1') }`)(known) as string | null
}

it('keeps a message out of a Claude pane that is about to be drawn again', () => {
  expect(holdOf('claude', true)).toBe('starting')
  expect(holdOf('claude', true, 'typing')).toBe('typing')
  // Its turn-boundary exemption does not lift it.
  expect(holdOf('claude', true, 'mid-turn')).not.toBeNull()
  expect(holdOf('claude', false)).toBeNull()
  expect(holdOf('codex', true)).toBeNull()
})
