import { pairingCode } from '../features/pairing/sas.ts'
import type { PairOffer } from '../features/pairing/offer.ts'
import { sign, type PhoneKeys } from '../identity/keys.ts'
import { answerMessage, dispatchMessage } from '../features/dispatch/signing.ts'
import type { Prompt } from '../features/prompts/prompt.ts'
import { newNonce, type Credential } from '../identity/store.ts'
import type { DesktopRoster, PaneSummary } from '../types/pane.ts'
import { Emitter } from './emitter.ts'
import {
  PairError,
  type AnswerRequest,
  type DispatchRequest,
  type PairSession,
  type Transport,
  type TransportEvent,
} from './transport.ts'

/**
 * A stand-in server for development: no network, fictional names. Pairing is
 * approved a few seconds after the code is shown, and pane states rotate so
 * the overview and the in-app notifications have something to show.
 *
 * Offer codes "rate-limited", "expired", "desktop-offline", "timed-out" and
 * "rejected" exercise the error screens.
 */
export const MOCK_OFFER: PairOffer = {
  desktopId: 'mock-desktop',
  desktopKey: 'A'.repeat(43),
  desktopNonce: 'mock-nonce',
  code: 'mock',
}

const SCRIPT: PaneSummary[][] = [
  [
    { name: 'Docs writer', agentKey: 'claude', status: 'running', awaitingKind: null, workspace: 'sample-app' },
    { name: 'API tests', agentKey: 'codex', status: 'idle', awaitingKind: null, workspace: 'sample-app' },
    { name: 'Refactor', agentKey: 'claude', status: 'running', awaitingKind: null, workspace: 'demo-site' },
  ],
  [
    { name: 'Docs writer', agentKey: 'claude', status: 'idle', awaitingKind: null, workspace: 'sample-app' },
    { name: 'API tests', agentKey: 'codex', status: 'running', awaitingKind: null, workspace: 'sample-app' },
    { name: 'Refactor', agentKey: 'claude', status: 'awaiting', awaitingKind: 'permission', workspace: 'demo-site' },
  ],
  [
    { name: 'Docs writer', agentKey: 'claude', status: 'running', awaitingKind: null, workspace: 'sample-app' },
    { name: 'API tests', agentKey: 'codex', status: 'awaiting', awaitingKind: 'question', workspace: 'sample-app' },
    { name: 'Refactor', agentKey: 'claude', status: 'running', awaitingKind: null, workspace: 'demo-site' },
  ],
]

/** Fictional prompts for the panes the script parks on the user. */
const PROMPTS: Record<string, Omit<Prompt, 'deviceId' | 'workspace' | 'paneName' | 'promptId'>> = {
  Refactor: {
    kind: 'permission',
    title: 'Run this command?',
    body: 'npm run build',
    options: [
      { id: 'yes', label: 'Yes' },
      { id: 'always', label: "Yes, and don't ask again for this command" },
      { id: 'no', label: 'No' },
    ],
    allowText: false,
  },
  'API tests': {
    kind: 'question',
    title: 'Which database should the tests use?',
    body: 'The suite can run against SQLite or the PostgreSQL container.',
    options: [
      { id: '1', label: 'SQLite (faster)' },
      { id: '2', label: 'PostgreSQL (same as production)' },
    ],
    allowText: true,
  },
}

export class MockTransport implements Transport {
  private emitter = new Emitter()
  private timer: ReturnType<typeof setInterval> | null = null
  private step = 0
  /** Open prompts by pane name. A pane with one stays waiting until it is answered. */
  private prompts = new Map<string, Prompt>()
  /** Panes answered while the script still has them waiting. */
  private answered = new Set<string>()
  private deviceId = 'mock-desktop'

  subscribe(listener: (event: TransportEvent) => void): () => void {
    return this.emitter.subscribe(listener)
  }

  async pair(offer: PairOffer, keys: PhoneKeys, _deviceName: string): Promise<PairSession> {
    await delay(400)
    if (offer.code === 'rate-limited') throw new PairError('rate-limited')
    if (offer.code === 'expired') throw new PairError('expired')
    if (offer.code === 'desktop-offline') throw new PairError('desktop-offline')
    let timer: ReturnType<typeof setTimeout> | undefined
    const approved = new Promise<Credential>((resolve, reject) => {
      timer = setTimeout(() => {
        if (offer.code === 'rejected') return reject(new PairError('rejected'))
        if (offer.code === 'timed-out') return reject(new PairError('timed-out'))
        resolve({
          phoneId: 'mock-phone',
          token: 'mock',
          desktops: [{ deviceId: offer.desktopId, deviceName: 'Studio Mac', signingKey: offer.desktopKey }],
        })
      }, 4_000)
    })
    approved.catch(() => {})
    return {
      code: pairingCode(offer.desktopKey, keys.publicKey, offer.desktopNonce, newNonce()),
      approved,
      cancel: () => clearTimeout(timer),
    }
  }

  connect(credential: Credential): void {
    this.disconnect()
    this.emitter.emit({ type: 'state', state: 'connecting' })
    const deviceId = credential.desktops[0]?.deviceId ?? 'mock-desktop'
    this.deviceId = deviceId
    const publish = () => {
      const panes = SCRIPT[this.step % SCRIPT.length].map((p) => this.withPrompt(p))
      const roster: DesktopRoster[] = [{ deviceId, deviceName: 'Studio Mac', panes }]
      this.step++
      this.emitter.emit({ type: 'roster', desktops: roster })
    }
    setTimeout(() => {
      this.emitter.emit({ type: 'state', state: 'online' })
      publish()
      this.timer = setInterval(publish, 6_000)
    }, 300)
  }

  disconnect(): void {
    if (this.timer) clearInterval(this.timer)
    this.timer = null
    this.prompts.clear()
    this.answered.clear()
  }

  resume(): void {}

  /** Keeps a pane waiting while its prompt is open, and opens one when the script parks it. */
  private withPrompt(pane: PaneSummary): PaneSummary {
    const open = this.prompts.get(pane.name)
    if (open) return { ...pane, status: 'awaiting', awaitingKind: open.kind }
    if (pane.status !== 'awaiting') {
      this.answered.delete(pane.name)
      return pane
    }
    if (this.answered.has(pane.name)) return { ...pane, status: 'running', awaitingKind: null }
    const template = PROMPTS[pane.name]
    if (!template) return pane
    const prompt: Prompt = {
      ...template,
      deviceId: this.deviceId,
      workspace: pane.workspace,
      paneName: pane.name,
      promptId: newNonce(),
    }
    this.prompts.set(pane.name, prompt)
    this.emitter.emit({ type: 'prompt', prompt })
    return { ...pane, awaitingKind: prompt.kind }
  }

  answer(request: AnswerRequest, keys: PhoneKeys): void {
    sign(keys, answerMessage({ ...request, phoneId: 'mock-phone', sentAt: Date.now() }))
    this.emitter.emit({ type: 'answer', promptId: request.promptId, state: 'pending' })
    const entry = [...this.prompts.values()].find((p) => p.promptId === request.promptId)
    setTimeout(() => {
      if (!entry) return this.emitter.emit({ type: 'answer', promptId: request.promptId, state: 'gone' })
      this.prompts.delete(entry.paneName)
      this.answered.add(entry.paneName)
      this.emitter.emit({ type: 'answer', promptId: request.promptId, state: 'delivered' })
      this.emitter.emit({ type: 'promptCleared', deviceId: entry.deviceId, promptId: entry.promptId })
    }, 700)
  }

  /**
   * Signs like the real transport, then answers: a busy pane queues the text
   * in "queue" mode, everything else is delivered.
   */
  dispatch(request: DispatchRequest, keys: PhoneKeys): void {
    const sentAt = Date.now()
    sign(keys, dispatchMessage({ ...request, phoneId: 'mock-phone', sentAt }))
    const emit = (state: 'pending' | 'queued' | 'delivered') =>
      this.emitter.emit({ type: 'dispatch', msgKey: request.msgKey, state })
    emit('pending')
    const pane = SCRIPT[(this.step + SCRIPT.length - 1) % SCRIPT.length].find((p) => p.name === request.paneName)
    if (pane?.status === 'running' && request.mode === 'queue') {
      setTimeout(() => emit('queued'), 600)
      setTimeout(() => emit('delivered'), 3_000)
    } else {
      setTimeout(() => emit('delivered'), 600)
    }
  }

  /** Development only: behave as if the desktop removed this phone. */
  simulateRevoke(): void {
    this.disconnect()
    this.emitter.emit({ type: 'revoked' })
  }
}

function delay(ms: number): Promise<void> {
  return new Promise((r) => setTimeout(r, ms))
}
