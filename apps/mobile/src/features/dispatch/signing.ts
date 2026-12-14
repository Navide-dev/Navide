import { sha256 } from '@noble/hashes/sha2.js'
import { utf8 } from '../../identity/encoding.ts'

export type DispatchMode = 'queue' | 'interrupt'

export function sha256hex(text: string): string {
  return Array.from(sha256(utf8(text)), (b) => b.toString(16).padStart(2, '0')).join('')
}

export interface DispatchFields {
  msgKey: string
  phoneId: string
  deviceId: string
  workspace: string
  paneName: string
  mode: DispatchMode
  sentAt: number
  text: string
}

/** The exact bytes the phone signs for a dispatch; the desktop rebuilds them. */
export function dispatchMessage(f: DispatchFields): Uint8Array {
  return utf8(
    [
      'navide/mobile-dispatch/v1',
      f.msgKey,
      f.phoneId,
      f.deviceId,
      f.workspace,
      f.paneName,
      f.mode,
      String(f.sentAt),
      sha256hex(f.text),
    ].join('\n'),
  )
}

export interface AnswerFields {
  promptId: string
  phoneId: string
  deviceId: string
  optionId?: string
  sentAt: number
  text?: string
}

/** The exact bytes the phone signs when it answers a prompt. */
export function answerMessage(f: AnswerFields): Uint8Array {
  return utf8(
    [
      'navide/mobile-answer/v1',
      f.promptId,
      f.phoneId,
      f.deviceId,
      f.optionId ?? '',
      String(f.sentAt),
      sha256hex(f.text ?? ''),
    ].join('\n'),
  )
}

/** Dispatch text limit, matching the server. */
export const MAX_TEXT_BYTES = 64 * 1024

export function textTooLong(text: string): boolean {
  return utf8(text).length > MAX_TEXT_BYTES
}
