import { afterEach, describe, expect, it } from 'vitest'
import { setErrorToastListener, useNotify } from '@navide/plugin-ui/foundation'
import { reportErrorToasts, TOAST_ERROR_CODE } from '../errorToastLedger'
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
})
