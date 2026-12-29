/**
 * Synthesized notification sounds via Web Audio API.
 * No audio files needed — tones are generated at runtime.
 *
 * "done"      – ascending two-note chime (C5 → E5): signals task completion.
 * "attention" – double A5 ping: signals CLI is waiting for user input.
 *
 * Both are gated by the Settings → General → Notifications sound toggle,
 * independently of the OS notification toggle in useSystemNotify.
 */

import { settingsGet, settingsSet } from '@navide/plugin-ui/shared'

export const NOTIFY_SOUND_ENABLED_KEY = 'agentTeam.notifySoundEnabled'

export function notifySoundEnabled(): boolean {
  return settingsGet<boolean>(NOTIFY_SOUND_ENABLED_KEY, true) !== false
}

export function setNotifySoundEnabled(enabled: boolean): void {
  settingsSet(NOTIFY_SOUND_ENABLED_KEY, enabled)
}

let ctx: AudioContext | null = null

function getCtx(): AudioContext {
  if (!ctx) ctx = new AudioContext()
  // AudioContext may be suspended until a user gesture on some browsers.
  if (ctx.state === 'suspended') void ctx.resume()
  return ctx
}

function playTone(
  freq: number,
  startTime: number,
  duration: number,
  gainPeak: number,
  audioCtx: AudioContext
): void {
  const osc = audioCtx.createOscillator()
  const gain = audioCtx.createGain()
  osc.connect(gain)
  gain.connect(audioCtx.destination)
  osc.type = 'sine'
  osc.frequency.value = freq
  gain.gain.setValueAtTime(0, startTime)
  gain.gain.linearRampToValueAtTime(gainPeak, startTime + 0.01)
  gain.gain.exponentialRampToValueAtTime(0.001, startTime + duration)
  osc.start(startTime)
  osc.stop(startTime + duration)
}

/** Play `chime`, unless the desktop app plays the system alert instead: on some
 *  Macs any audio output of ours makes macOS ask for the microphone. */
async function playUnlessReplaced(kind: 'done' | 'attention', chime: (audioCtx: AudioContext) => void): Promise<void> {
  try {
    if (window.agentTeam?.notifySoundInstead && (await window.agentTeam.notifySoundInstead(kind))) return
  } catch {
    // The desktop app could not say: play the chime.
  }
  try {
    chime(getCtx())
  } catch {
    // Web Audio not available or blocked — silently skip.
  }
}

/** Pleasant ascending chime — plays when a CLI pane finishes its turn. */
export function playDoneSound(): void {
  if (!notifySoundEnabled()) return
  void playUnlessReplaced('done', (c) => {
    const now = c.currentTime
    playTone(523.25, now, 0.28, 0.28, c)        // C5
    playTone(659.25, now + 0.2, 0.38, 0.22, c)  // E5
  })
}

/** Double ping — plays when the CLI needs user attention/input. */
export function playAttentionSound(): void {
  if (!notifySoundEnabled()) return
  void playUnlessReplaced('attention', (c) => {
    const now = c.currentTime
    playTone(880, now, 0.15, 0.32, c)           // A5
    playTone(880, now + 0.22, 0.15, 0.32, c)    // A5 (repeat)
  })
}
