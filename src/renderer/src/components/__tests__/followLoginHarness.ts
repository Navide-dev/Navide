import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import { expect, vi } from 'vitest'
import { ref } from 'vue'

// The real App functions around a claude pane that goes back to the live login,
// with IO replaced at their boundaries.
const source = parse(readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')).descriptor.scriptSetup!.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)

export function text(name: string): string {
  const node = ast.statements.find((n) => ts.isFunctionDeclaration(n) && n.name?.text === name)
  expect(node, name).toBeDefined()
  return node!.getText(ast)
}

export function appFunctions(names: string[], scope: Record<string, unknown>) {
  // What tellPanesOffLogin calls for a key, once the app has that notice.
  const called = names.includes('tellPanesOffLogin') && source.includes('function tellOnKey(') ? ['tellOnKey'] : []
  const js = ts.transpileModule([...names, ...called].map(text).join('\n'), {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None },
  }).outputText
  return new Function(...Object.keys(scope), `${js}\nreturn { ${names.join(',')} }`)(...Object.values(scope)) as
    Record<string, (...args: any[]) => any>
}

/** Runs the App's own `watch(<getter>, …)` statement. */
export function runWatch(getter: string, scope: Record<string, unknown>): void {
  const node = ast.statements.find((n) => ts.isExpressionStatement(n) && ts.isCallExpression(n.expression)
    && n.expression.expression.getText(ast) === 'watch' && n.expression.arguments[0]?.getText(ast) === getter)
  expect(node, getter).toBeDefined()
  const js = ts.transpileModule(node!.getText(ast), {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None },
  }).outputText
  new Function(...Object.keys(scope), js)(...Object.values(scope))
}

/** Panes p1, p2… fixed to a spent account; a reopen gives `<id>-new`, running
 *  on `lands` (undefined: the reopen fails). */
export function harness(lands: string | undefined, count = 1, opts: { following?: string[]; active?: string } = {}) {
  const panes = ref<any[]>(Array.from({ length: count }, (_, i) => (
    { id: `p${i + 1}`, agentKey: 'claude', realized: true, profileId: 'spent' })))
  const rebuild = vi.fn(async (id: string, opts?: Record<string, any>) => {
    if (!lands) return 'busy'
    panes.value = panes.value.map((p) => (p.id === id ? { ...p, id: `${id}-new`, profileId: lands } : p))
    opts?.onReplaced?.(`${id}-new`)
    return undefined
  })
  const toast = vi.fn()
  const following = new Set(opts.following)
  const fns = appFunctions(['releaseExhaustedPin', 'toggleAccountPin', 'unpinAllAccountPanes', 'tellPanesOffLogin', ...(source.includes('function paneFollowsOnKey(') ? ['paneFollowsOnKey'] : [])], {
    panes, rebuildPaneViaResume: rebuild, reopenForUser: rebuild, notifyRestore: { toast },
    i18n: { global: { t: (key: string, args?: { name?: string; switch?: string }) => {
      if (key === 'account-follow.login-spent-fixed') expect(args?.switch).toBe('account-follow.follow-switch-label')
      return args?.name ? `${key}:${args.name}` : key
    } } },
    cliProfilesApi: {
      defaultProfileId: () => opts.active ?? 'login',
      profilesForAgent: () => [{ id: 'login' }, { id: 'spent' }, { id: 'key', authKind: 'api-key' }],
    },
    paneRefs: {}, keyAccounts: new Set(['key']), keysTold: new Set(),
    accountResolvedPanes: { has: () => true }, keyNoticesDue: new Map(),
    accountFollow: { add: vi.fn(), remove: vi.fn(), has: (id: string) => following.has(id) }, leavingSpent: new Map(),
    pinReleasable: () => true, paneAccountFixed: (p: any) => !following.has(p.id), paneCanRebuild: () => true, followPaneBusy: () => false, noteLimitStopped: () => {},
    followPaneInput: (p: any) => ({ name: p.id }), followAccountLabel: (id: string) => (id === 'key' ? 'Work key' : id),
    followSessions: () => new Map(),
    followPaneNow: (id: string) => panes.value.find((p) => p.id === id || p.id === `${id}-new`)?.id ?? null,
    moveFollowPanes: async (ids: string[], profileId: string, _sessions: unknown, _cause: unknown, spentAccount?: string) => {
      for (const id of ids) await rebuild(id, { profileId, spentAccount })
    },
    pipelineLog: vi.fn(), FOLLOW_SWITCH_AGENT: 'claude', DEFAULT_SLOT_ID: '__default__',
  })
  return { panes, rebuild, toast, fns, said: () => toast.mock.calls.map(([message]) => message) }
}

/** Feeds the real report handler one report; answers its accountFollow.remove. */
export function resolved(profileId: string, fixed: boolean, requested = '', due = new Map<string, string | undefined>(), told = vi.fn()) {
  const node = ast.statements.find((n) => ts.isExpressionStatement(n) && ts.isCallExpression(n.expression)
    && n.expression.expression.getText(ast) === 'backend.on'
    && n.expression.arguments[0]?.getText(ast) === "'pane.account_resolved'") as ts.ExpressionStatement
  const callback = (node.expression as ts.CallExpression).arguments[1].getText(ast)
  const js = ts.transpileModule(`const handler = ${callback}`, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None },
  }).outputText
  const remove = vi.fn()
  const panesFixedOffLogin = new Set<string>()
  const keyAccounts = new Set<string>()
  const scope = {
    panesFixedOffLogin, keyAccounts, keyNoticesDue: due, tellReopenedOnKey: told,
    accountPickedSpawns: new Set(), panes: ref([{ id: 'p', agentKey: 'claude' }]), accountResolvedPanes: new Set(),
    // The account list is not read yet: no account can be looked up in it.
    cliProfilesApi: { defaultProfileId: () => 'login', findProfile: () => undefined },
    DEFAULT_SLOT_ID: '__default__', accountFollow: { remove }, accountSubstitutionNotice: () => false,
    accountSubstitutedToast: vi.fn(), accountResolvedLate: new Map(), ACCOUNT_PICK_LATE_MS: 1,
  }
  const handler = new Function(...Object.keys(scope), `${js}\nreturn handler`)(...Object.values(scope))
  handler({ pane_id: 'p', profile_id: profileId, requested_profile_id: requested, fixed, on_key: profileId === 'key' })
  expect([...keyAccounts]).toEqual(profileId === 'key' ? ['key'] : [])
  return remove
}
