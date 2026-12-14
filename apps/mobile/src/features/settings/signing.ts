import { utf8 } from '../../identity/encoding.ts'
import { sha256hex } from '../dispatch/signing.ts'

export interface SettingsSetFields {
  reqId: string
  phoneId: string
  deviceId: string
  /** Item id, `"<listId>.<fieldId>"` for a row field, or the list id to reorder. */
  id: string
  /** `""` outside a list and for a reorder. */
  rowId: string
  sentAt: number
  /** The new value as JSON text, exactly as sent in the frame. */
  valueJson: string
}

/** The exact bytes the phone signs for `mobile.settings.set`. */
export function settingsSetMessage(f: SettingsSetFields): Uint8Array {
  return utf8(
    [
      'navide/mobile-settings-set/v1',
      f.reqId,
      f.phoneId,
      f.deviceId,
      f.id,
      f.rowId,
      String(f.sentAt),
      sha256hex(f.valueJson),
    ].join('\n'),
  )
}

export interface SettingsActionFields {
  reqId: string
  phoneId: string
  deviceId: string
  actionId: string
  /** `""` unless the action belongs to a list row. */
  rowId: string
  sentAt: number
  /** `"{}"` unless the action says otherwise. */
  argsJson: string
}

/** The exact bytes the phone signs for `mobile.settings.action`. */
export function settingsActionMessage(f: SettingsActionFields): Uint8Array {
  return utf8(
    [
      'navide/mobile-settings-action/v1',
      f.reqId,
      f.phoneId,
      f.deviceId,
      f.actionId,
      f.rowId,
      String(f.sentAt),
      sha256hex(f.argsJson),
    ].join('\n'),
  )
}

export interface ConfirmItem {
  id: string
  label: string
}

/** Binds an answer to the card the phone displayed; the desktop rebuilds it from the card it sent. */
export function confirmDigest(title: string, body: string, items: ConfirmItem[], expiresAt: number): string {
  return sha256hex(`${title}\n${body}\n${items.map((i) => `${i.id}\t${i.label}`).join('\n')}\n${String(expiresAt)}`)
}

export type ConfirmDecision = 'approve' | 'reject'

export interface ConfirmAnswerFields {
  confirmId: string
  phoneId: string
  deviceId: string
  decision: ConfirmDecision
  sentAt: number
  /** confirmDigest() of the card as the phone showed it. */
  digest: string
}

/** The exact bytes the phone signs for `mobile.confirm.answer`. */
export function confirmAnswerMessage(f: ConfirmAnswerFields): Uint8Array {
  return utf8(
    [
      'navide/mobile-confirm/v1',
      f.confirmId,
      f.phoneId,
      f.deviceId,
      f.decision,
      String(f.sentAt),
      f.digest,
    ].join('\n'),
  )
}
