// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'

// App.vue cannot be mounted: paneDisplayStatus is taken from the source and run
// on its own, with paneRefs and the ACP host stubbed. Its text without the ACP
// line is pinned by App.tuiUnchanged.test.ts.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
const at = appSource.indexOf('function paneDisplayStatus(')
const fnText = appSource.slice(at, appSource.indexOf('\n}\n', at) + 2)
const js = ts.transpileModule(fnText, { compilerOptions: { target: ts.ScriptTarget.ES2020 } }).outputText

type Ref = { displayStatus?: string; status?: string } | null
function paneDisplayStatus(
  pane: { id: string; realized?: boolean },
  paneRefs: Record<string, Ref>,
  acpPanes: Record<string, string>,
): string {
  const acp = {
    owns: (id: string) => id in acpPanes,
    displayStatus: (id: string) => acpPanes[id],
  }
  // eslint-disable-next-line no-new-func
  return new Function('paneRefs', 'acp', 'pane', `${js}\nreturn paneDisplayStatus(pane)`)(paneRefs, acp, pane)
}

describe('paneDisplayStatus', () => {
  it('reads an ACP pane from the ACP host: idle when idle, running while busy', () => {
    expect(paneDisplayStatus({ id: 'a', realized: true }, {}, { a: 'idle' })).toBe('idle')
    expect(paneDisplayStatus({ id: 'a', realized: true }, {}, { a: 'running' })).toBe('running')
    expect(paneDisplayStatus({ id: 'a', realized: true }, {}, { a: 'awaiting' })).toBe('awaiting')
  })

  it('answers for a terminal pane exactly as before', () => {
    const refs: Record<string, Ref> = {
      t1: { displayStatus: 'running', status: 'running' },
      t2: { status: 'exited' },
      t3: null,
    }
    expect(paneDisplayStatus({ id: 't1', realized: true }, refs, {})).toBe('running')
    expect(paneDisplayStatus({ id: 't2', realized: true }, refs, {})).toBe('exited')
    expect(paneDisplayStatus({ id: 't3', realized: true }, refs, {})).toBe('starting')
    expect(paneDisplayStatus({ id: 'tx', realized: true }, refs, {})).toBe('starting')
    expect(paneDisplayStatus({ id: 't1', realized: false }, refs, {})).toBe('')
    // An ACP pane not yet realized reads as before too.
    expect(paneDisplayStatus({ id: 'a', realized: false }, refs, { a: 'idle' })).toBe('')
  })
})
