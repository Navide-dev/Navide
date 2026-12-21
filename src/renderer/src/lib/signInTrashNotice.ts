// The first launch after the update moves Navide's old copies of CLI sign-ins
// into the system password store and puts the old files in the Trash. The
// backend answers `show: true` exactly once when that happened, so this toast
// tells the person the copies are only fully gone once the Trash is emptied.

interface NoticeBackend {
  send<T>(type: string, payload: Record<string, unknown>): Promise<{ ok: boolean; payload?: T | null }>
}

type NoticeToast = (message: string, opts: { type: 'info'; duration: number }) => void

export async function showSignInTrashNotice(
  backend: NoticeBackend,
  toast: NoticeToast,
  t: (key: string) => string,
): Promise<boolean> {
  try {
    const resp = await backend.send<{ show?: boolean }>('cli_profiles.sign_in_trash_notice', {})
    if (!resp.ok || resp.payload?.show !== true) return false
  } catch {
    // Advisory only; the backend keeps the notice for the next launch.
    return false
  }
  // Stays up until dismissed: it asks the person to do something.
  toast(t('settings.accounts.cli.sign-ins-trashed'), { type: 'info', duration: 0 })
  return true
}
