// Settings › Saved sign-ins IPC. Only an app window's top frame may call it.
// The list carries no secret; a removal deletes the keychain item only after
// the person at this computer confirms (Touch ID, Windows Hello or a system
// dialog), every time, whatever unlock window a fill may have opened. Lowering
// a sign-in from high to normal risk asks the same way; raising it does not.

import type { IpcMain, IpcMainInvokeEvent } from 'electron'

import type { WebCredentialListResult, WebCredentialRemoveResult, WebCredentialSetRiskResult } from '../../shared/webCredentialSettings'
import { UNTRUSTED_SENDER } from '../ipcSender'
import { isHandle, WEB_CREDENTIAL_RISKS, type WebCredentialRisk, type WebCredentialStore } from './webCredentialStore'

interface Deps {
  store: Pick<WebCredentialStore, 'available' | 'list' | 'record' | 'remove' | 'setRisk'>
  isAppWindow: (event: IpcMainInvokeEvent) => boolean
  provePresence: (origin: string) => Promise<boolean>
  /** The same proof, worded for lowering a sign-in to normal risk. */
  proveRiskLowering: (origin: string) => Promise<boolean>
  log?: (message: string) => void
}

export function registerWebCredentialSettingsIpc(ipc: Pick<IpcMain, 'handle'>, deps: Deps): void {
  const { store } = deps

  ipc.handle('web-credentials:list', (event): WebCredentialListResult | typeof UNTRUSTED_SENDER => {
    if (!deps.isAppWindow(event)) return UNTRUSTED_SENDER
    try {
      const items = store.list().map(({ handle, origin, username, risk, savedAt, usedAt }) => (
        usedAt ? { handle, origin, username, risk, savedAt, usedAt } : { handle, origin, username, risk, savedAt }
      ))
      return { ok: true, available: store.available(), items }
    } catch {
      return { ok: false, error: 'read-failed' }
    }
  })

  let removing = false
  ipc.handle('web-credentials:remove', async (event, handle: unknown): Promise<WebCredentialRemoveResult | typeof UNTRUSTED_SENDER> => {
    if (!deps.isAppWindow(event)) return UNTRUSTED_SENDER
    if (!isHandle(handle)) return { ok: false, error: 'invalid' }
    const record = store.record(handle)
    if (!record) return { ok: false, error: 'not-found' }
    if (!store.available()) return { ok: false, error: 'unavailable' }
    // One confirmation at a time: a second click must not stack system prompts.
    if (removing) return { ok: false, error: 'busy' }
    removing = true
    try {
      if (!(await deps.provePresence(record.origin))) return { ok: false, error: 'not-verified' }
      return (await store.remove(handle)) ? { ok: true } : { ok: false, error: 'not-found' }
    } catch (error) {
      deps.log?.(`web credential removal failed: ${error instanceof Error ? error.name : 'error'}`)
      return { ok: false, error: 'remove-failed' }
    } finally {
      removing = false
    }
  })
  let changingRisk = false
  ipc.handle('web-credentials:set-risk', async (event, handle: unknown, risk: unknown): Promise<WebCredentialSetRiskResult | typeof UNTRUSTED_SENDER> => {
    if (!deps.isAppWindow(event)) return UNTRUSTED_SENDER
    if (!isHandle(handle) || !WEB_CREDENTIAL_RISKS.includes(risk as WebCredentialRisk)) return { ok: false, error: 'invalid' }
    const record = store.record(handle)
    if (!record) return { ok: false, error: 'not-found' }
    if (record.risk === risk) return { ok: true }
    if (changingRisk) return { ok: false, error: 'busy' }
    changingRisk = true
    try {
      if (risk === 'normal' && !(await deps.proveRiskLowering(record.origin))) return { ok: false, error: 'not-verified' }
      return (await store.setRisk(handle, risk as WebCredentialRisk)) ? { ok: true } : { ok: false, error: 'not-found' }
    } catch (error) {
      deps.log?.(`web credential risk change failed: ${error instanceof Error ? error.name : 'error'}`)
      return { ok: false, error: 'failed' }
    } finally {
      changingRisk = false
    }
  })
}
