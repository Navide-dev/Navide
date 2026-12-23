import { afterEach, describe, expect, it } from 'vitest'
import { setErrorToastListener, useNotify } from '@navide/plugin-ui/foundation'
import { reportErrorToasts, TOAST_ERROR_CODE, toastForPane } from '../errorToastLedger'
import { readDiagnostics, setDiagnosticSink } from '../uiDiagnostics'

describe('reportErrorToasts', () => {
  afterEach(() => {
    setErrorToastListener(null)
    setDiagnosticSink(null)
  })

  it('records every error toast as an error diagnostic for the ledger', () => {
    const sunk: string[] = []
    setDiagnosticSink((e) => sunk.push(`${e.level}:${e.code}:${e.message}`))
    reportErrorToasts()
    const n = useNotify()
    n.toast('ok', { type: 'success' })
    n.toast('Could not save', { type: 'error', title: 'Plans' })
    expect(sunk).toEqual([`error:${TOAST_ERROR_CODE}:Plans: Could not save`])
    expect(readDiagnostics().at(-1)?.code).toBe(TOAST_ERROR_CODE)
  })

  it('carries the i18n key and the language of a toast that names one, and nothing for one that does not', () => {
    const sunk: Array<Record<string, unknown>> = []
    setDiagnosticSink((e) => sunk.push({ ...e }))
    reportErrorToasts()
    const n = useNotify()
    n.toast('Failed to delete beta', { type: 'error', report: { key: 'pane.plans.delete-item-failed' } })
    n.toast('connect ECONNREFUSED 127.0.0.1:8765', { type: 'error' })
    expect(sunk[0]).toMatchObject({ reportKey: 'pane.plans.delete-item-failed', locale: expect.any(String) })
    expect(sunk[1]).not.toHaveProperty('reportKey')
  })

  it('names the pane of a pane\'s toast, and only that toast', () => {
    const sunk: Array<Record<string, unknown>> = []
    setDiagnosticSink((e) => sunk.push({ ...e }))
    reportErrorToasts()
    const n = useNotify()
    toastForPane('pane-7', () => n.toast('Navide tools disconnected', { type: 'error', report: { key: 'k' } }))
    n.toast('Plugin keeps crashing', { type: 'error', report: { key: 'k' } })
    expect(sunk[0]).toMatchObject({ paneId: 'pane-7', reportKey: 'k' })
    expect(sunk[1]).not.toHaveProperty('paneId')
  })
})
