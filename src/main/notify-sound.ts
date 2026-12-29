// The notification sounds on a Mac whose default output device also has an
// input (a virtual machine, some USB interfaces and headsets). There macOS asks
// for the microphone as soon as the app opens any audio output, though nobody
// pressed voice input. While that question is still open, the system alert is
// played instead: macOS plays it, not our audio service.

import { execFile } from 'node:child_process'

export type NotifySoundKind = 'done' | 'attention'

export interface NotifySoundDeps {
  mac: () => boolean
  /** systemPreferences.getMediaAccessStatus('microphone') */
  microphone: () => string
  /** The output of `system_profiler SPAudioDataType -json`. */
  readDevices: () => Promise<string>
  beep: () => void
}

/** A lookup that takes longer counts as failed: the usual sound plays. */
const LOOKUP_LIMIT_MS = 2_000
/** Long enough for a run of sounds, short enough for a headset plugged in. */
const KEEP_MS = 30_000
const SECOND_BEEP_MS = 600

/** True when the default output device of `text` also has input channels. */
export function outputAlsoRecords(text: string): boolean {
  try {
    const groups = (JSON.parse(text) as { SPAudioDataType: Array<{ _items?: Array<Record<string, unknown>> }> }).SPAudioDataType
    const output = groups.flatMap((g) => g._items ?? []).find((d) => d.coreaudio_default_audio_output_device === 'spaudio_yes')
    return Number(output?.coreaudio_device_input) > 0
  } catch {
    return false
  }
}

export function readAudioDevices(): Promise<string> {
  return new Promise((resolve, reject) => {
    execFile(
      '/usr/sbin/system_profiler',
      ['SPAudioDataType', '-json'],
      { timeout: LOOKUP_LIMIT_MS, killSignal: 'SIGKILL', maxBuffer: 4 * 1024 * 1024 },
      (error, stdout) => (error ? reject(error) : resolve(stdout)),
    )
  })
}

/** Plays the system alert for `kind` and answers true, or answers false: the
 *  caller plays its own sound. Any failure answers false, within the limit. */
export function createNotifySoundStandIn(deps: NotifySoundDeps): (kind: NotifySoundKind) => Promise<boolean> {
  let kept: { at: number; records: Promise<boolean> } | null = null

  async function lookUp(): Promise<boolean> {
    let timer: NodeJS.Timeout | undefined
    const late = new Promise<string>((resolve) => { timer = setTimeout(() => resolve(''), LOOKUP_LIMIT_MS) })
    try {
      return outputAlsoRecords(await Promise.race([deps.readDevices(), late]))
    } catch {
      return false
    } finally {
      clearTimeout(timer)
    }
  }

  return async (kind) => {
    try {
      if (!deps.mac() || deps.microphone() !== 'not-determined') return false
      if (!kept || Date.now() - kept.at > KEEP_MS) kept = { at: Date.now(), records: lookUp() }
      if (!(await kept.records)) return false
      deps.beep()
      if (kind === 'attention') setTimeout(deps.beep, SECOND_BEEP_MS)
      return true
    } catch {
      return false
    }
  }
}
