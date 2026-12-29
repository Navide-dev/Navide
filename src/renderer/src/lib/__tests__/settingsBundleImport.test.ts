import { describe, expect, it, vi } from 'vitest'
import { importBundleWithConfirm, type BundleImportDeps, type BundleImportPreview } from '../settingsBundleImport'

const preview = (subject: string): BundleImportPreview => ({
  removed: {}, replaced: {}, keys_to_fill: [], mcp_cleared: false, mcp_sync: '',
  mcp_incoming: [], mcp_turned_on: [], analyzer: { programs: [], url: '' }, subject,
})
const bundle = { roles: [] }

function deps(replies: Record<string, unknown[]>, answers: boolean[] = [true]) {
  const send = vi.fn(async (type: string, _payload: Record<string, unknown>) => replies[type].shift())
  const ask = vi.fn(async () => answers.shift() ?? false)
  const mintConfirmation = vi.fn(async (_action: string, subject: string) => ({ nonce: subject }) as unknown)
  return { send, ask, mintConfirmation, all: { send, ask, mintConfirmation } as unknown as BundleImportDeps }
}

describe('importBundleWithConfirm', () => {
  it('imports with the confirmation of what was shown', async () => {
    const d = deps({
      'settings.bundle.import_preview': [{ ok: true, payload: preview('s1') }],
      'settings.bundle.import': [{ ok: true, payload: { applied: ['roles'] } }],
    })
    expect(await importBundleWithConfirm(bundle, d.all)).toEqual({ ok: true, payload: { applied: ['roles'] } })
    expect(d.mintConfirmation).toHaveBeenCalledWith('settings.bundle.import', 's1')
    expect(d.send).toHaveBeenLastCalledWith('settings.bundle.import', { bundle, subject: 's1', confirm: { nonce: 's1' } })
  })

  it('sends no import and mints nothing when the user says no', async () => {
    const d = deps({ 'settings.bundle.import_preview': [{ ok: true, payload: preview('s1') }] }, [false])
    expect(await importBundleWithConfirm(bundle, d.all)).toBeNull()
    expect(d.send).toHaveBeenCalledTimes(1)
    expect(d.mintConfirmation).not.toHaveBeenCalled()
  })

  it('does not ask about a file the backend refuses', async () => {
    const error = { code: 'INVALID_BUNDLE', message: 'bad file' }
    const d = deps({ 'settings.bundle.import_preview': [{ ok: false, payload: null, error }] })
    expect(await importBundleWithConfirm(bundle, d.all)).toEqual({ ok: false, error })
    expect(d.ask).not.toHaveBeenCalled()
  })

  it('sends no import without a confirmation from the main process', async () => {
    const d = deps({ 'settings.bundle.import_preview': [{ ok: true, payload: preview('s1') }] })
    d.mintConfirmation.mockResolvedValue(null)
    expect(await importBundleWithConfirm(bundle, d.all)).toEqual({ ok: false })
    expect(d.send).toHaveBeenCalledTimes(1)
  })

  it('asks again with the new preview when the settings moved in between', async () => {
    const d = deps({
      'settings.bundle.import_preview': [{ ok: true, payload: preview('s1') }, { ok: true, payload: preview('s2') }],
      'settings.bundle.import': [{ ok: false, error: { code: 'SETTINGS_CHANGED' } }, { ok: true, payload: {} }],
    }, [true, true])
    expect((await importBundleWithConfirm(bundle, d.all))?.ok).toBe(true)
    expect(d.ask.mock.calls).toEqual([[preview('s1'), false], [preview('s2'), true]])
    expect(d.mintConfirmation).toHaveBeenLastCalledWith('settings.bundle.import', 's2')
  })

  it('hands back any other refusal without asking again', async () => {
    const error = { code: 'CONFIRMATION_REQUIRED', message: 'expired' }
    const d = deps({
      'settings.bundle.import_preview': [{ ok: true, payload: preview('s1') }],
      'settings.bundle.import': [{ ok: false, error }],
    })
    expect(await importBundleWithConfirm(bundle, d.all)).toEqual({ ok: false, error })
    expect(d.ask).toHaveBeenCalledTimes(1)
  })
})
