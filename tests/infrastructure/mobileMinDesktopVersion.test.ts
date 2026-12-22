import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// The lowest desktop the phone apps pair with is written in three places: one
// constant per app and protocol.md. They are raised together.
//
// The two apps are reviewed by their stores separately, so one may have to
// name a different value for a while. Then list it here with the reason and
// when it ends, for example:
//   ios: { version: '0.2.60', reason: 'iOS 1.1.0 is still in review; remove once it is out' }
// Do not skip the test.
type Place = 'ios' | 'android'
const ALLOWED_DIFFERENCES: Partial<Record<Place, { version?: string; protocol?: number; reason: string }>> = {}

const root = resolve(import.meta.dirname, '../..')
const DOC = 'apps/docs/mobile/protocol.md'
const IOS = 'apps/ios/Navide/Core/VersionHandshake.swift'
const ANDROID = 'apps/android/app/src/main/java/dev/navide/mobile/connection/DesktopVersion.kt'

/** The one match of `pattern` in `path`; a second place, or none, fails. */
function only(path: string, pattern: RegExp): string {
  const found = [...readFileSync(resolve(root, path), 'utf8').matchAll(pattern)]
  expect(found, `${pattern} in ${path}`).toHaveLength(1)
  return found[0][1]
}

const doc = () => ({
  protocol: Number(only(DOC, /constant `MIN_MOBILE_PROTOCOL` \((\d+) for app/g)),
  version: only(DOC, /the desktop version that first shipped it \(`"([\d.]+)"`\)/g),
})

const apps = {
  ios: () => ({
    protocol: Number(only(IOS, /^let minMobileProtocol = (\d+)$/gm)),
    version: only(IOS, /^let minDesktopVersion = "([\d.]+)"$/gm),
  }),
  android: () => ({
    protocol: Number(only(ANDROID, /^const val MIN_MOBILE_PROTOCOL = (\d+)$/gm)),
    version: only(ANDROID, /^const val MIN_DESKTOP_VERSION = "([\d.]+)"$/gm),
  }),
}

describe('the lowest desktop the phone apps need', () => {
  it.each(Object.keys(apps) as Place[])('%s names the same one as protocol.md', (place) => {
    const { reason, ...different } = ALLOWED_DIFFERENCES[place] ?? { reason: '' }
    if (ALLOWED_DIFFERENCES[place]) expect(reason.trim(), `why ${place} differs`).not.toBe('')
    expect(apps[place]()).toEqual({ ...doc(), ...different })
  })
})
