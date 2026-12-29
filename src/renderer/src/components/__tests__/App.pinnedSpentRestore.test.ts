// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { judgeReading, quotaSemanticsFor } from '../../lib/quotaFailover'
import { readingIsCurrent, type UsageSnapshot } from '../../composables/useUsage'
import { usageLimitDue } from '../../lib/cliUsageLimit'
import {
  accountSpawnPin,
  accountSubstitutionNotice,
  isAccountFixed,
  restoreReleasesSpentPin,
} from '../../lib/accountFollowPanes'

// 12-21: panes fixed to a spent account were still on it 13 minutes on, and a
// restored placeholder pinned to a spent account kept that pin and its limit.
// Runs the actual App functions with IO replaced at their boundaries.
const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)
const compile = { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }

function appFunctions(names: string[], scope: Record<string, unknown>) {
  const selected = ast.statements.filter((node) => ts.isFunctionDeclaration(node) && names.includes(node.name?.text ?? ''))
  expect(selected).toHaveLength(names.length)
  const js = ts.transpileModule(selected.map((node) => node.getText(ast)).join('\n'), compile).outputText
  return new Function(...Object.keys(scope), `${js}\nreturn { ${names.join(',')} }`)(...Object.values(scope)) as Record<string, (...args: any[]) => any>
}

function backendHandler(event: string, scope: Record<string, unknown>) {
  const registration = ast.statements.find((node) => ts.isExpressionStatement(node) && ts.isCallExpression(node.expression) &&
    node.expression.expression.getText(ast) === 'backend.on' && node.expression.arguments[0]?.getText(ast) === `'${event}'`) as ts.ExpressionStatement
  const callback = (registration.expression as ts.CallExpression).arguments[1]
  const js = ts.transpileModule(`const handler = ${callback.getText(ast)}`, compile).outputText
  return new Function(...Object.keys(scope), `${js}\nreturn handler`)(...Object.values(scope)) as (payload: unknown) => void
}

const now = Date.parse('2026-12-21T12:00:00Z')
function reading(usedPercent: number): UsageSnapshot {
  return {
    provider: 'claude', status: 'ok', planType: null, error: null, fetchedAt: new Date(now).toISOString(),
    windows: [{ kind: 'weekly', usedPercent, label: '7d', resetsAt: null }],
  } as UsageSnapshot
}

beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(now) })
afterEach(() => vi.useRealTimers())

describe('a fixed pane on a spent account, already flagged', () => {
  function flagged(opts: { fixed: boolean; used: number }) {
    const pane = { id: 'p1', agentKey: 'claude', profileId: 'spent', usageLimitAt: now - 60_000, usageLimitUntil: null }
    const release = vi.fn()
    const fns = appFunctions(['checkPaneUsageLimit', 'accountReadingSpent', 'paneQuotaReading'], {
      accountUsageFor: () => reading(opts.used), readingIsCurrent, judgeReading, quotaSemanticsFor, usageLimitDue,
      paneAccountFixed: () => opts.fixed, releaseExhaustedPin: release, reportErroredTurn: () => {},
      clearPaneUsageLimit: vi.fn(), resumeAfterQuotaReset: vi.fn(async () => {}),
    })
    fns.checkPaneUsageLimit(pane, '', 0, {})
    return { release, pane }
  }

  it('asks for the pin release again on a later poll, not only on the tick that raised the flag', () => {
    expect(flagged({ fixed: true, used: 100 }).release).toHaveBeenCalledTimes(1)
  })

  it('leaves a following pane, and a fixed one whose account has quota back, alone', () => {
    expect(flagged({ fixed: false, used: 100 }).release).not.toHaveBeenCalled()
    expect(flagged({ fixed: true, used: 20 }).release).not.toHaveBeenCalled()
  })
})

describe('the usage-window report says whether the window releases the pin', () => {
  it.each([true, false])('pinReleasable=%s is passed on as pinRelease', (releasable) => {
    const report = vi.fn()
    const pane = { id: 'p1', agentKey: 'claude', profileId: 'spent', workspacePath: '/ws', usageLimitAt: null, usageLimitUntil: null }
    const fns = appFunctions(['raiseFromQuotaReading', 'paneQuotaReading'], {
      accountUsageFor: () => reading(100), readingIsCurrent, judgeReading, quotaSemanticsFor,
      isDismissedUsageLimit: () => false, LIMIT_RESET_BUFFER_MS: 60_000,
      quotaFailover: { report }, releaseExhaustedPin: vi.fn(), pinReleasable: () => releasable,
    })
    fns.raiseFromQuotaReading(pane, {}, now)
    expect(report).toHaveBeenCalledWith(expect.objectContaining({ source: 'usage-window', pinRelease: releasable }))
  })
})

describe('restoring a placeholder pinned to a spent account', () => {
  function restore(opts: { used: number; mode?: string; active?: string }) {
    const following = new Set<string>()
    const accountFollow = { has: (id: string) => following.has(id), add: (id: string) => following.add(id) }
    const dirSignedIn = () => true
    const fns = appFunctions(['releaseSpentPinOnRestore', 'accountReadingSpent', 'claudeKeyActive'], {
      cliProfilesApi: {
        defaultProfileId: () => opts.active ?? null,
        profilesForAgent: () => [{ id: 'login', authKind: undefined }, { id: 'key', authKind: 'api-key' }],
      },
      FOLLOW_SWITCH_AGENT: 'claude', restoreReleasesSpentPin, isAccountFixed, accountFollow,
      followDirSignedIn: dirSignedIn, accountUsageFor: () => reading(opts.used), readingIsCurrent, judgeReading,
      quotaSemanticsFor, quotaFailover: { state: { value: { policy: { mode: opts.mode ?? 'auto' } } } },
      pipelineLog: vi.fn(),
    })
    const saved = { pane_id: 'p-placeholder', agent: 'claude', profile_id: '071de940' }
    const released = fns.releaseSpentPinOnRestore(saved, false)
    const pin = accountSpawnPin(saved.profile_id, accountFollow.has(saved.pane_id), dirSignedIn)
    return { released, pin }
  }

  it('opens on the live login instead of the spent account, and the pin follows what it runs on', () => {
    const r = restore({ used: 100 })
    expect(r.released).toBe(true)
    expect(r.pin).toBeUndefined()
    // The terminal's own report rewrites the pane's pin to the live account.
    const pane = { id: 'p-new', agentKey: 'claude', profileId: '071de940' as string | undefined, usageLimitAt: null, usageLimitUntil: null }
    const handler = backendHandler('pane.account_resolved', {
      accountPickedSpawns: new Set(), panes: ref([pane]), accountResolvedPanes: new Set(),
      cliProfilesApi: { defaultProfileId: () => null }, DEFAULT_SLOT_ID: '__default__',
      accountSubstitutionNotice, accountSubstitutedToast: vi.fn(), accountResolvedLate: new Map(), ACCOUNT_PICK_LATE_MS: 30_000,
      keyNoticesDue: new Map(),
    })
    handler({ pane_id: 'p-new', profile_id: '__default__', requested_profile_id: '' })
    expect(pane.profileId).toBe('__default__')
  })

  it('keeps the pin when the account has quota, or when the policy is not automatic', () => {
    expect(restore({ used: 20 })).toEqual({ released: false, pin: '071de940' })
    expect(restore({ used: 100, mode: 'notify' })).toEqual({ released: false, pin: '071de940' })
  })

  it('keeps the pin while the active account is an API key: the pane does not start to charge by itself', () => {
    expect(restore({ used: 100, active: 'key' })).toEqual({ released: false, pin: '071de940' })
    expect(restore({ used: 100, active: 'login' }).released).toBe(true)
  })

  it('clears the spent account\'s limit on the pane it opens', () => {
    const body = (ast.statements.find((n) => ts.isFunctionDeclaration(n) && n.name?.text === 'performRealizeRestoredPane') as ts.FunctionDeclaration).getText(ast)
    expect(body.indexOf('releaseSpentPinOnRestore(saved')).toBeGreaterThan(-1)
    expect(body.indexOf('releaseSpentPinOnRestore(saved')).toBeLessThan(body.indexOf('restoreSpawnPin(saved.profile_id'))
    expect(body).toMatch(/if \(launched && pinReleased\) \{\s*\/\/[^\n]*\n\s*launched\.usageLimitAt = null\s*launched\.usageLimitUntil = null/)
  })
})
