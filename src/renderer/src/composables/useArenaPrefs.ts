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

// How many models one run may line up (code arena and Ask several alike).
// 0 is no limit. Shared with the backend (resource_limits.ARENA_MAX_CANDIDATES_KEY),
// which checks it again when a run starts.
export const ARENA_MAX_CANDIDATES_KEY = 'agentTeam.limits.arenaMaxCandidates'
export const ARENA_MAX_CANDIDATES_DEFAULT = 8

function loadMax(): number {
  const raw = settingsGet<number>(ARENA_MAX_CANDIDATES_KEY, ARENA_MAX_CANDIDATES_DEFAULT)
  return Number.isInteger(raw) && raw >= 0 ? raw : ARENA_MAX_CANDIDATES_DEFAULT
}

const arenaMaxCandidates = ref<number>(loadMax())

onSettingsChanged((keys) => {
  if (keys.includes(ARENA_MAX_CANDIDATES_KEY)) arenaMaxCandidates.value = loadMax()
})

export function setArenaMaxCandidates(n: number): void {
  if (!Number.isInteger(n) || n < 0 || arenaMaxCandidates.value === n) return
  arenaMaxCandidates.value = n
  settingsSet(ARENA_MAX_CANDIDATES_KEY, n)
}

export function useArenaPrefs() {
  return { arenaEnabled, multiAnswerEnabled, arenaMaxCandidates }
}
