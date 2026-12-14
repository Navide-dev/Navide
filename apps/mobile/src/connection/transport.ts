import type { Credential } from '../identity/store.ts'
import type { PhoneKeys } from '../identity/keys.ts'
import type { PairOffer } from '../features/pairing/offer.ts'
import type { DesktopRoster } from '../types/pane.ts'
import type { DispatchMode } from '../features/dispatch/signing.ts'
import type { AnswerState, Prompt } from '../features/prompts/prompt.ts'

export type ConnectionState = 'connecting' | 'online' | 'reconnecting' | 'offline'

export type TransportEvent =
  | { type: 'state'; state: ConnectionState }
  | { type: 'roster'; desktops: DesktopRoster[] }
  /** A desktop removed this phone. The app forgets its credential. */
  | { type: 'revoked' }
  | { type: 'dispatch'; msgKey: string; state: DispatchState; reason?: string }
  | { type: 'prompt'; prompt: Prompt }
  | { type: 'promptCleared'; deviceId: string; promptId: string }
  | { type: 'answer'; promptId: string; state: AnswerState; reason?: string }

export type DispatchState = 'pending' | 'delivered' | 'queued' | 'failed' | 'rejected' | 'offline'

export interface AnswerRequest {
  deviceId: string
  promptId: string
  optionId?: string
  text?: string
}

export interface DispatchRequest {
  msgKey: string
  deviceId: string
  workspace: string
  paneName: string
  text: string
  mode: DispatchMode
}

export type PairErrorCode =
  | 'rate-limited'
  | 'invalid-code'
  | 'expired'
  /** The request was not answered on the computer in time. */
  | 'timed-out'
  /** The computer the code came from is not online right now. */
  | 'desktop-offline'
  | 'rejected'
  | 'bad-approval'
  | 'network'

export class PairError extends Error {
  constructor(readonly code: PairErrorCode) {
    super(code)
  }
}

export interface PairSession {
  /** The six digits to compare with the desktop's screen. */
  code: string
  /** Resolves once the user presses "Trust" on the desktop. */
  approved: Promise<Credential>
  cancel(): void
}

export interface Transport {
  pair(offer: PairOffer, keys: PhoneKeys, deviceName: string): Promise<PairSession>
  connect(credential: Credential): void
  disconnect(): void
  subscribe(listener: (event: TransportEvent) => void): () => void
  /** The app came back to the foreground: reconnect now, without backoff. */
  resume(): void
  /** Send text to a pane, signed with this phone's key. Results arrive as `dispatch` events. */
  dispatch(request: DispatchRequest, keys: PhoneKeys): void
  /** Answer a prompt, signed with this phone's key. Results arrive as `answer` events. */
  answer(request: AnswerRequest, keys: PhoneKeys): void
  /**
   * Reserved for push notifications. Not implemented in this step: push
   * needs provider credentials on the server, which is pending a decision.
   */
  registerPushToken?(token: string, platform: 'ios' | 'android'): Promise<void>
}
