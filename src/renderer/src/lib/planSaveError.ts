// "Save as plan" refusals (a group chat's conclusion card, an answer arena's
// "adopt → plan") in the user's language. The backend reports the Plans
// route's error code; its English message is only kept for codes not listed.

type Translate = (key: string, params?: Record<string, unknown>) => string

const KEY_BY_CODE: Record<string, string> = {
  // No Host session: the desktop app's Plans plugin is out of reach (dev web).
  host_unavailable: 'planSave.host-unavailable',
  host_timeout: 'planSave.host-timeout',
  BACKEND_UNAVAILABLE: 'planSave.backend-unavailable',
  PLUGIN_TOOL_UNAVAILABLE: 'planSave.plugin-disabled',
}

export function planSaveErrorText(t: Translate, code: string, detail: string): string {
  const key = KEY_BY_CODE[code]
  return key ? t(key) : t('planSave.failed', { detail })
}
