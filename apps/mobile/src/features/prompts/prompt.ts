/** A pane waiting on the user, as the phone receives it. */
export interface Prompt {
  deviceId: string
  workspace: string
  paneName: string
  promptId: string
  kind: 'permission' | 'question'
  title: string
  body: string
  options: { id: string; label: string }[]
  allowText: boolean
}

export type AnswerState = 'pending' | 'delivered' | 'gone' | 'rejected' | 'offline' | 'failed'

/** Keeps only well-formed prompt frames; anything else is dropped. */
export function parsePrompt(raw: Record<string, unknown>): Prompt | null {
  const str = (v: unknown) => (typeof v === 'string' ? v : null)
  const deviceId = str(raw.deviceId)
  const paneName = str(raw.paneName)
  const promptId = str(raw.promptId)
  if (!deviceId || !paneName || !promptId) return null
  const options = Array.isArray(raw.options)
    ? raw.options.flatMap((o) => {
        if (!o || typeof o !== 'object') return []
        const r = o as Record<string, unknown>
        return typeof r.id === 'string' && typeof r.label === 'string' ? [{ id: r.id, label: r.label }] : []
      })
    : []
  return {
    deviceId,
    workspace: str(raw.workspace) ?? '',
    paneName,
    promptId,
    kind: raw.kind === 'question' ? 'question' : 'permission',
    title: str(raw.title) ?? '',
    body: str(raw.body) ?? '',
    options,
    allowText: raw.allowText === true,
  }
}
