/**
 * A WebSocket request to the backend, for components inside a pane that ask
 * the backend themselves (the Formatted view's model chip). App provides
 * backend.send; nothing else implements it.
 */
import type { InjectionKey } from 'vue'
import type { WsResponse } from './useBackend'

export type PaneSend = (type: string, payload: Record<string, unknown>, timeoutMs?: number) => Promise<WsResponse>

export const paneSendKey: InjectionKey<PaneSend> = Symbol('paneSend')
