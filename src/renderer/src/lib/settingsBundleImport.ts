// Importing a settings bundle replaces whole sets, so the user sees what goes
// away first. The backend works that out (settings_import_preview.py) and
// refuses an import without the app window's one-time confirmation for this
// file and these settings.

export const BUNDLE_IMPORT_ACTION = 'settings.bundle.import'

export type BundleImportSection = 'roles' | 'pipelines' | 'mcp'

/** Names only, except in `mcp_incoming` and `analyzer`: what the file itself
 *  says, with the credentials the backend recognizes masked. */
export interface BundleImportPreview {
  /** On this computer and not in the file. A section the file lacks is absent. */
  removed: Partial<Record<BundleImportSection, string[]>>
  /** In both, with different content. */
  replaced: Partial<Record<BundleImportSection, string[]>>
  keys_to_fill: { server: string; key: string }[]
  /** The file's MCP list is empty, so every server here goes. */
  mcp_cleared: boolean
  /** Whether any removed server was synced from here before, and if MCP sync
   *  is on now. The user's other computers keep theirs either way. */
  mcp_sync: 'on' | 'off' | ''
  /** Servers the file adds or changes, and what each runs or connects to.
   *  `fields` are its env and header names. */
  mcp_incoming: { name: string; command: string; url: string; fields: string[] }[]
  /** Off on this computer and on in the file: they start after the import. */
  mcp_turned_on: string[]
  /** Paths and the address the file sets that differ from the current ones. */
  analyzer: { programs: string[]; url: string }
  /** What the confirmation is bound to: the file and the current settings. */
  subject: string
}

interface Reply<T> {
  ok: boolean
  payload?: T | null
  error?: { code?: string; message?: string } | null
}

export interface BundleImportDeps {
  send: <T>(type: string, payload: Record<string, unknown>) => Promise<Reply<T>>
  /** Shows the preview; true means import. `changed` says the settings moved
   *  since the last time it was asked. */
  ask: (preview: BundleImportPreview, changed: boolean) => Promise<boolean>
  mintConfirmation: (action: string, subject: string) => Promise<unknown>
}

/** Previews, asks, then imports. Null when the user said no. */
export async function importBundleWithConfirm<T>(
  bundle: Record<string, unknown>,
  deps: BundleImportDeps,
): Promise<Reply<T> | null> {
  for (let changed = false; ; changed = true) {
    const preview = await deps.send<BundleImportPreview>('settings.bundle.import_preview', { bundle })
    if (!preview.ok || !preview.payload) return { ok: false, error: preview.error }
    if (!(await deps.ask(preview.payload, changed))) return null
    const { subject } = preview.payload
    const confirm = await deps.mintConfirmation(BUNDLE_IMPORT_ACTION, subject)
    if (!confirm) return { ok: false }
    const reply = await deps.send<T>(BUNDLE_IMPORT_ACTION, { bundle, subject, confirm })
    if (reply.ok || reply.error?.code !== 'SETTINGS_CHANGED') return reply
  }
}
