// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { expect, it, vi } from 'vitest'
import { QUOTA_READING_VETO } from '../../lib/cliUsageLimit'

const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)

it.each([[1, 'body'], [null, 'body-unknown']])('the notification of a pane at its usage limit says only that (reset %s)', (resumeAt, body) => {
  const node = ast.statements.find((n) => ts.isFunctionDeclaration(n) && n.name?.text === 'checkPaneUsageLimit')!
  const js = ts.transpileModule(node.getText(ast), {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None },
  }).outputText
  const notifyPaneState = vi.fn()
  const scope = {
    // An API key is there to switch to: that is not mentioned.
    paneKeyOffered: () => true,
    unseenTail: (s: string) => s, PANE_HEALTH_TAIL_CHARS: 2000, paneOwnReading: () => undefined,
    detectUsageLimit: () => ({ resumeAt, resetAt: resumeAt }), QUOTA_READING_VETO,
    isDismissedUsageLimit: () => false, paneLimitSlot: () => null, refreshUsage: vi.fn(),
    sendQuiet: vi.fn(async () => null), quotaExhaustedPayload: () => ({}), limitWindowKind: () => null,
    quotaFailover: { report: vi.fn(async () => null) }, dropRepaintedLimit: vi.fn(), pinReleasable: () => false, releaseExhaustedPin: vi.fn(),
    sysNotify: { notifyPaneState },
    i18n: { global: { t: (key: string) => key.replace('pane.terminal.usage-limit-notify-', '') } },
    formatLoopTime: () => '15:00',
  }
  const check = new Function(...Object.keys(scope), `${js}\nreturn checkPaneUsageLimit`)(...Object.values(scope))
  check({ id: 'p', agentKey: 'claude', profileId: 'login', usageLimitAt: null }, 'limit', 5,
    { limitBaseline: 0, dismissedLimitUntil: null })
  expect(notifyPaneState.mock.calls.map((call) => call[3])).toEqual([body])
})
