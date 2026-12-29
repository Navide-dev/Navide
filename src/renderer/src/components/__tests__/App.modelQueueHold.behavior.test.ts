// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'
import { createPaidMenuGuard } from '../../lib/paidMenuGuard'
import { ref } from 'vue'
import { createSwitchPendingHolds } from '../../lib/switchPendingHolds'
import { applyModelQueueEvent, hasQueuedModel } from '../../lib/paneModelQueue'

// A model picked while the pane is busy waits for the turn to end
// (backend pane_model_queue). Until it is made, the pane's message queue holds,
// so the next message is answered on the new model. Runs the real App
// deliveryHoldKey with IO replaced at the boundaries.
const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)

function deliveryHoldKey(key: string | null): (paneId: string) => string | null {
  const node = ast.statements.find((n) => ts.isFunctionDeclaration(n) && n.name?.text === 'deliveryHoldKey')
  if (!node) throw new Error('Missing App declaration')
  const js = ts.transpileModule(node.getText(ast), {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None },
  }).outputText
  const scope: Record<string, unknown> = {
    messagingHoldKey: () => key,
    switchPendingHolds: createSwitchPendingHolds(),
    waitsForSessionChoice: () => false,
    acpHandoffRefused: () => false, // no ACP pane here
    hasQueuedModel,
    panes: ref([{ id: 'p', agentKey: 'claude' }]),
    paidMenuOnScreen: () => false, paidGuard: createPaidMenuGuard({ agentKey: () => 'claude', screens: () => [''], onLeft: () => {} }), userDialogShown: () => false, limitMenuShown: () => false, paneRefs: {}, AWAITING_SCREEN_LINES: 25,
    readStartupPrompt: () => null,
    screenShowsResumeMenu: () => false,
    screenShowsLoginStep: () => false,
    paneScreenAgentKey: () => undefined,
    paneVisibleScreen: () => '',
    paneAgentSpec: () => ({ acceptsMidTurnInput: true }),
  }
  return new Function(...Object.keys(scope), `${js}\nreturn deliveryHoldKey`)(...Object.values(scope))
}

describe('a queued model switch holds the pane\'s messages', () => {
  it('holds an idle pane until the switch is made, then lets it through', () => {
    const gate = deliveryHoldKey(null)
    expect(gate('p')).toBeNull()
    applyModelQueueEvent({ pane_id: 'p', model: 'opus', state: 'queued' })
    expect(gate('p')).toBe('model-switch')
    applyModelQueueEvent({ pane_id: 'p', model: 'opus', state: 'switched' })
    expect(gate('p')).toBeNull()
  })

  it('keeps holding a mid-turn pane even where its CLI takes input mid-turn', () => {
    applyModelQueueEvent({ pane_id: 'p', model: 'opus', state: 'queued' })
    expect(deliveryHoldKey('mid-turn')('p')).toBe('mid-turn')
    applyModelQueueEvent({ pane_id: 'p', model: 'opus', state: 'cancelled' })
    expect(deliveryHoldKey('mid-turn')('p')).toBeNull()
  })

  it('a replaced entry is followed by the newer one, which keeps the hold', () => {
    applyModelQueueEvent({ pane_id: 'p', model: 'opus', state: 'queued' })
    applyModelQueueEvent({ pane_id: 'p', model: 'opus', state: 'replaced' })
    expect(hasQueuedModel('p')).toBe(true)
    applyModelQueueEvent({ pane_id: 'p', model: 'sonnet', state: 'cleared', reason: 'gone' })
    expect(hasQueuedModel('p')).toBe(false)
  })
})
