import { utf8 } from '../../identity/encoding.ts'
import { verify } from '../../identity/keys.ts'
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
  /** A `selectable` card's ticked item ids, in the order sent; only with `approve`. Left out: every item. */
  selected?: string[]
}

/** The exact bytes the phone signs for `mobile.confirm.answer` (v2 when it names the ticked items). */
export function confirmAnswerMessage(f: ConfirmAnswerFields): Uint8Array {
  const head = [f.confirmId, f.phoneId, f.deviceId, f.decision, String(f.sentAt), f.digest]
  if (f.selected === undefined) return utf8(['navide/mobile-confirm/v1', ...head].join('\n'))
  return utf8(['navide/mobile-confirm/v2', ...head, f.selected.join(',')].join('\n'))
}

export type SettingsViewVerb = 'mobile.settings.catalog' | 'mobile.settings.values' | 'mobile.settings.changed'

export interface SettingsViewFields {
  /** The frame's `type`. */
  verb: SettingsViewVerb
  deviceId: string
  /** The receiving phone's own id: a view signed for another phone fails. */
  phoneId: string
  /** The phone's own `reqId`; `""` for `mobile.settings.changed`. */
  reqId: string
  /** The frame's `body`, exactly as received. */
  body: string
}

/** The exact bytes the computer signs over a settings view it sends. */
export function settingsViewMessage(f: SettingsViewFields): Uint8Array {
  return utf8(['navide/mobile-settings-view/v1', f.verb, f.deviceId, f.phoneId, f.reqId, sha256hex(f.body)].join('\n'))
}

/**
 * Checks a settings view against the computer key the phone pinned when it
 * paired (never a key sent later). Parse `body` only after this returns true.
 */
export function verifySettingsView(computerKey: string, f: SettingsViewFields, sig: string): boolean {
  return verify(computerKey, settingsViewMessage(f), sig)
}

export interface UnpairFields {
  reqId: string
  phoneId: string
  /** The computer this phone removes. */
  deviceId: string
  /** The id that computer gave this pairing in `mobile.pair.approved`. */
  pairingId: string
  sentAt: number
}

/** The exact bytes the phone signs to end one pairing with a computer. */
export function unpairMessage(f: UnpairFields): Uint8Array {
  return utf8(['navide/mobile-unpair/v2', f.reqId, f.phoneId, f.deviceId, f.pairingId, String(f.sentAt)].join('\n'))
}
