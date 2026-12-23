import { ref } from 'vue'
import { onSettingsChanged, settingsGet, settingsReady, settingsSet } from '@navide/plugin-ui/shared'

// User-given window names. Kept in ui_settings (one map for every window) so a
// name survives a reload and an app restart and other windows see it live.
//
// Not keyed by the renderer's window_id: that one is new on every reload. A
// main window is keyed by the workspace it shows, the same identity the main
// process's window registry restores it by; a detached window by its group id,
// which the registry also reopens it with.
export const WINDOW_NAMES_KEY = 'agentTeam.windowNames'
export const WINDOW_NAME_MAX = 80

export function windowNameKey(workspacePath: string, detachedGroupId: string): string {
  if (detachedGroupId) return `detached:${detachedGroupId}`
  return workspacePath ? `main:${workspacePath}` : ''
}

function readAll(): Record<string, string> {
  const v = settingsGet<unknown>(WINDOW_NAMES_KEY, null)
  if (!v || typeof v !== 'object' || Array.isArray(v)) return {}
  const out: Record<string, string> = {}
  for (const [k, n] of Object.entries(v as Record<string, unknown>)) {
    if (typeof n === 'string' && n) out[k] = n
  }
  return out
}

export function useWindowNames() {
  const names = ref<Record<string, string>>(readAll())
  const off = onSettingsChanged((keys) => {
    if (keys.includes(WINDOW_NAMES_KEY)) names.value = readAll()
  })
  void settingsReady().then(() => { names.value = readAll() }, () => {})

  function nameOf(key: string): string {
    return key ? (names.value[key] ?? '') : ''
  }

  function setName(key: string, raw: string): void {
    if (!key) return
    const name = raw.trim().slice(0, WINDOW_NAME_MAX)
    const next = { ...readAll() }
    if (name) next[key] = name
    else delete next[key]
    names.value = next
    settingsSet(WINDOW_NAMES_KEY, Object.keys(next).length ? next : null)
  }

  return { names, nameOf, setName, dispose: off }
}
