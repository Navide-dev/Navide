// Settings › Saved sign-ins IPC. Only an app window's top frame may call it.
// The list carries no secret; a removal deletes the keychain item only after
// the person at this computer confirms (Touch ID, Windows Hello or a system
// dialog), every time, whatever unlock window a fill may have opened. Lowering
// a sign-in from high to normal risk asks the same way; raising it does not.
// Adding and editing ask the same way first, then main opens its own sign-in
// dialog: the password is typed there and goes only to the keychain.

import type { IpcMain, IpcMainInvokeEvent } from 'electron'

import type { CredentialPromptSubmission } from '../../shared/credentialPrompt'
import type {
  WebCredentialEditResult,
  WebCredentialEntry,
  WebCredentialListResult,
  WebCredentialRemoveResult,
  WebCredentialSetRiskResult,
} from '../../shared/webCredentialSettings'
import { UNTRUSTED_SENDER } from '../ipcSender'
import {
  isHandle,
  WEB_CREDENTIAL_RISKS,
  WebCredentialStoreUnavailableError,
  type WebCredentialRecord,
  type WebCredentialRisk,
  type WebCredentialStore,
} from './webCredentialStore'

export type WebCredentialPromptRequest =
  | { mode: 'add' }
  | { mode: 'edit'; origin: string; username: string; risk: WebCredentialRisk }

interface Deps {
  store: Pick<WebCredentialStore, 'available' | 'list' | 'record' | 'remove' | 'setRisk' | 'save' | 'update'>
  isAppWindow: (event: IpcMainInvokeEvent) => boolean
  provePresence: (event: IpcMainInvokeEvent, origin: string) => Promise<boolean>
  /** The same proof, worded for lowering a sign-in to normal risk. */
  proveRiskLowering: (event: IpcMainInvokeEvent, origin: string) => Promise<boolean>
  /** The same proof, worded for adding a sign-in (no site known yet). */
  proveAdd: (event: IpcMainInvokeEvent) => Promise<boolean>
  /** The same proof, worded for editing the sign-in for `origin`. */
  proveEdit: (event: IpcMainInvokeEvent, origin: string) => Promise<boolean>
  /** Main's own sign-in dialog, over the window that asked. */
  prompt: (event: IpcMainInvokeEvent, request: WebCredentialPromptRequest) => { done: Promise<CredentialPromptSubmission | null>; close(): void }
  log?: (message: string) => void
}

function entry({ handle, origin, username, risk, savedAt, usedAt }: WebCredentialRecord): WebCredentialEntry {
  return usedAt ? { handle, origin, username, risk, savedAt, usedAt } : { handle, origin, username, risk, savedAt }
}

export function registerWebCredentialSettingsIpc(ipc: Pick<IpcMain, 'handle'>, deps: Deps): void {
  const { store } = deps

  ipc.handle('web-credentials:list', (event): WebCredentialListResult | typeof UNTRUSTED_SENDER => {
    if (!deps.isAppWindow(event)) return UNTRUSTED_SENDER
    try {
      const items = store.list().map(entry)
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
      if (!(await deps.provePresence(event, record.origin))) return { ok: false, error: 'not-verified' }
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
      if (risk === 'normal' && !(await deps.proveRiskLowering(event, record.origin))) return { ok: false, error: 'not-verified' }
      return (await store.setRisk(handle, risk as WebCredentialRisk)) ? { ok: true } : { ok: false, error: 'not-found' }
    } catch (error) {
      deps.log?.(`web credential risk change failed: ${error instanceof Error ? error.name : 'error'}`)
      return { ok: false, error: 'failed' }
    } finally {
      changingRisk = false
    }
  })

  // One add or edit at a time: a second click must not stack prompts.
  let composing = false
  const failure = (error: unknown, what: string): WebCredentialEditResult => {
    if (error instanceof WebCredentialStoreUnavailableError) return { ok: false, error: 'unavailable' }
    // The error name only: a message could carry what was typed.
    deps.log?.(`web credential ${what} failed: ${error instanceof Error ? error.name : 'error'}`)
    return { ok: false, error: 'failed' }
  }

  ipc.handle('web-credentials:add', async (event): Promise<WebCredentialEditResult | typeof UNTRUSTED_SENDER> => {
    if (!deps.isAppWindow(event)) return UNTRUSTED_SENDER
    if (!store.available()) return { ok: false, error: 'unavailable' }
    if (composing) return { ok: false, error: 'busy' }
    composing = true
    try {
      if (!(await deps.proveAdd(event))) return { ok: false, error: 'not-verified' }
      const typed = await deps.prompt(event, { mode: 'add' }).done
      if (!typed) return { ok: false, error: 'cancelled' }
      if (!typed.origin) return { ok: false, error: 'invalid' }
      let record: WebCredentialRecord
      try {
        record = await store.save(typed.origin, { username: typed.username, password: typed.password }, typed.risk)
      } catch (error) {
        return error instanceof WebCredentialStoreUnavailableError ? { ok: false, error: 'unavailable' } : { ok: false, error: 'invalid' }
      }
      return { ok: true, item: entry(record) }
    } catch (error) {
      return failure(error, 'add')
    } finally {
      composing = false
    }
  })

  ipc.handle('web-credentials:edit', async (event, handle: unknown): Promise<WebCredentialEditResult | typeof UNTRUSTED_SENDER> => {
    if (!deps.isAppWindow(event)) return UNTRUSTED_SENDER
    if (!isHandle(handle)) return { ok: false, error: 'invalid' }
    const record = store.record(handle)
    if (!record) return { ok: false, error: 'not-found' }
    if (!store.available()) return { ok: false, error: 'unavailable' }
    if (composing) return { ok: false, error: 'busy' }
    composing = true
    try {
      if (!(await deps.proveEdit(event, record.origin))) return { ok: false, error: 'not-verified' }
      const typed = await deps.prompt(event, { mode: 'edit', origin: record.origin, username: record.username, risk: record.risk }).done
      if (!typed) return { ok: false, error: 'cancelled' }
      const updated = await store.update(handle, { risk: typed.risk, ...(typed.password === '' ? {} : { password: typed.password }) })
      return updated ? { ok: true, item: entry(updated) } : { ok: false, error: 'not-found' }
    } catch (error) {
      return failure(error, 'edit')
    } finally {
      composing = false
    }
  })
}
