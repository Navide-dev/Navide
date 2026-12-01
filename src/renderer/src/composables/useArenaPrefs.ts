// Settings → General → Experimental features → "Model arena": whether the
// window offers the arena entries (＋ menu "Compare" block, pane right-click,
// ⌥⌘A). Off by default; off, none of them show and the shortcut does nothing.
//
// Module-scoped ref, like useAcpPrefs: a second window flipping the switch
// repaints this one instead of leaving it on a stale copy.

import { ref } from 'vue'

import { onSettingsChanged, settingsGet, settingsSet } from '@navide/plugin-ui/shared'

export const ARENA_EXPERIMENTAL_KEY = 'modelArenaExperimental'

function load(): boolean {
  return settingsGet<boolean>(ARENA_EXPERIMENTAL_KEY, false) === true
}

const arenaEnabled = ref<boolean>(load())

onSettingsChanged((keys) => {
  if (keys.includes(ARENA_EXPERIMENTAL_KEY)) arenaEnabled.value = load()
})

export function setArenaEnabled(on: boolean): void {
  if (arenaEnabled.value === on) return
  arenaEnabled.value = on
  settingsSet(ARENA_EXPERIMENTAL_KEY, on)
}

// Answer mode ("Ask several", plan c2c210): one question to 2-4 panes, no
// git. On by default (user, 2026-12-01); off, its entries (pane header button,
// ＋ menu, pane right-click, ⌥⌘M) disappear. Independent of the code arena's
// experimental switch above.
export const MULTI_ANSWER_KEY = 'multiAnswerEnabled'

function loadMulti(): boolean {
  return settingsGet<boolean>(MULTI_ANSWER_KEY, true) !== false
}

const multiAnswerEnabled = ref<boolean>(loadMulti())

onSettingsChanged((keys) => {
  if (keys.includes(MULTI_ANSWER_KEY)) multiAnswerEnabled.value = loadMulti()
})

export function setMultiAnswerEnabled(on: boolean): void {
  if (multiAnswerEnabled.value === on) return
  multiAnswerEnabled.value = on
  settingsSet(MULTI_ANSWER_KEY, on)
}

export function useArenaPrefs() {
  return { arenaEnabled, multiAnswerEnabled }
}
