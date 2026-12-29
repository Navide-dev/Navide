import { describe, it, expect } from 'vitest'
import {
  WHATS_NEW,
  pickWhatsNew,
  pickWhatsNewOnDemand,
  pickText,
  whatsNewFor,
  cmpSemver,
  type WhatsNewText,
} from '../whatsNew'
import { i18n } from '@navide/plugin-ui/foundation'

describe('cmpSemver', () => {
  it('orders X.Y.Z versions', () => {
    expect(cmpSemver('0.1.65', '0.1.64')).toBe(1)
    expect(cmpSemver('0.1.64', '0.1.65')).toBe(-1)
    expect(cmpSemver('0.2.0', '0.1.99')).toBe(1)
    expect(cmpSemver('1.0.0', '1.0.0')).toBe(0)
  })

  it('treats a blank string as the oldest version', () => {
    expect(cmpSemver('0.1.65', '')).toBe(1)
    expect(cmpSemver('', '0.0.1')).toBe(-1)
  })
})

describe('WHATS_NEW', () => {
  // v0.1.78's announcement was once lost by writing the next release's notes
  // over the existing entry instead of prepending a new one. Ordering and
  // uniqueness both survive that mistake — only a gap check catches it.
  it('announces every version with no gaps', () => {
    const versions = WHATS_NEW.map((entry) => entry.version).sort(cmpSemver)
    const missing: string[] = []
    for (let i = 1; i < versions.length; i++) {
      const [prevMajor, prevMinor, prevPatch] = versions[i - 1].split('.').map(Number)
      const [major, minor, patch] = versions[i].split('.').map(Number)
      // A minor or major bump restarts patch numbering, so the last patch of
      // the previous line is unknowable here — only same-line pairs can gap.
      if (major !== prevMajor || minor !== prevMinor) continue
      for (let p = prevPatch + 1; p < patch; p++) missing.push(`${major}.${minor}.${p}`)
    }
    expect(missing).toEqual([])
  })

  it('has no duplicate versions', () => {
    // The sibling of the gap above: an in-place edit can also leave two entries
    // claiming the same version, which the gap check cannot see.
    const versions = WHATS_NEW.map((entry) => entry.version)
    expect(versions).toHaveLength(new Set(versions).size)
  })
})

describe('pickWhatsNew', () => {
  it('returns the entry when the current version has one and it is unseen', () => {
    expect(pickWhatsNew('0.1.65', '')?.version).toBe('0.1.65')
  })

  it('returns null when everything up to the current version was seen', () => {
    expect(pickWhatsNew('0.1.65', '0.1.65')).toBeNull()
  })

  it('still fires for a later version whose update jumped past the entry', () => {
    // The module ships from a later release, so an entry authored under an
    // already-shipped version must still show to anyone updating past it.
    // Read the newest entry rather than naming a version: the list is now
    // contiguous, so any hard-coded gap would close on the next release.
    const newest = WHATS_NEW.reduce((a, b) => (cmpSemver(b.version, a.version) > 0 ? b : a))
    expect(pickWhatsNew('9.9.9', '')?.version).toBe(newest.version)
  })

  it('does not show an announcement for a version not yet running', () => {
    expect(pickWhatsNew('0.1.64', '')).toBeNull()
  })

  it('returns null when the current version is empty', () => {
    expect(pickWhatsNew('', '0.1.60')).toBeNull()
  })

  it('agrees with whatsNewFor for a known version', () => {
    expect(pickWhatsNew('0.1.65', '0.1.64')).toEqual(whatsNewFor('0.1.65'))
  })
})

describe('pickText', () => {
  const text: WhatsNewText = { 'zh-TW': '你好', 'en-US': 'hi' }

  it('selects the requested locale', () => {
    expect(pickText(text, 'en-US')).toBe('hi')
    expect(pickText(text, 'zh-TW')).toBe('你好')
  })

  it('falls back to zh-TW for an unknown locale', () => {
    expect(pickText(text, 'ja-JP')).toBe('你好')
    expect(pickText(text, 'it-IT')).toBe('你好')
  })

  it('falls back to en-US for a later UI language', () => {
    expect(pickText(text, 'ko-KR')).toBe('hi')
    expect(pickText(text, 'zh-CN')).toBe('hi')
    expect(pickText({ ...text, 'ko-KR': '안녕' }, 'ko-KR')).toBe('안녕')
  })
})

describe('0.2.10 — Channels and Voice Input', () => {
  const entry = whatsNewFor('0.2.10')

  it('is authored, major, with a card for each headline feature and a tour', () => {
    expect(entry).toBeDefined()
    expect(entry?.major).toBe(true)
    expect(entry?.features?.map((f) => f.name['en-US'])).toEqual(['Channels', 'Voice Input'])
    expect(entry?.tour?.map((s) => s.id)).toEqual([
      'welcome',
      'channels-settings',
      'channels-pane',
      'voice-settings',
      'voice-dictate',
      'done',
    ])
  })

  it('carries ja-JP for every line, so a Japanese UI is not shown Chinese', () => {
    const texts: WhatsNewText[] = [
      entry!.title,
      ...entry!.highlights,
      ...entry!.features!.flatMap((f) => [f.name, f.tagline, f.where]),
    ]
    for (const text of texts) expect(text['ja-JP'], text['en-US']).toBeTruthy()
    expect(pickText(entry!.title, 'ja-JP')).toBe(entry!.title['ja-JP'])
  })

  it('shows once to someone updating from 0.2.9, and not again after dismissal', () => {
    // App.vue's evaluateWhatsNew: show pickWhatsNew(current, seen); dismissing
    // writes seen = current.
    expect(pickWhatsNew('0.2.10', '0.2.9')?.version).toBe('0.2.10')
    expect(pickWhatsNew('0.2.10', '0.2.10')).toBeNull()
  })

  it('shows 0.2.10, not 0.2.9, to someone jumping from 0.2.8', () => {
    expect(pickWhatsNew('0.2.10', '0.2.8')?.version).toBe('0.2.10')
  })

  it('is not shown to a build still running 0.2.9', () => {
    expect(pickWhatsNew('0.2.9', '0.2.8')?.version).toBe('0.2.9')
    expect(pickWhatsNew('0.2.9', '0.2.9')).toBeNull()
  })
})

// R3 MED-2 on 0.2.26: release.sh bumps package.json to 0.2.26 at release time,
// so the entry must exist before that bump. These pin it without touching
// package.json: the bump is simulated by passing 0.2.26 as the running version.
describe('0.2.26 — wake, Auto resume, file and folder installs', () => {
  const entry = whatsNewFor('0.2.26')

  it('is authored and carries ja-JP for every line', () => {
    expect(entry).toBeDefined()
    expect(entry?.features?.map((f) => f.name['en-US'])).toEqual(['Wake from chat', 'Resume scope Auto', 'Install from a file or folder'])
    const texts: WhatsNewText[] = [
      entry!.title,
      ...entry!.highlights,
      ...entry!.features!.flatMap((f) => [f.name, f.tagline, f.where]),
    ]
    for (const text of texts) expect(text['ja-JP'], text['en-US']).toBeTruthy()
  })

  it('shows once to someone updating from 0.2.25', () => {
    expect(pickWhatsNew('0.2.26', '0.2.25')?.version).toBe('0.2.26')
    expect(pickWhatsNew('0.2.26', '0.2.26')).toBeNull()
    expect(pickWhatsNewOnDemand('0.2.26', false)?.version).toBe('0.2.26')
    expect(WHATS_NEW[34].version).toBe('0.2.26')
    expect(WHATS_NEW[35].version).toBe('0.2.25')
  })
})

// Authored ahead of the 0.2.27 bump, like 0.2.26 above. One entry for the
// release: Navide Browser (#459) and blocked local installs, with the
// downgrade to 0.2.26 (decision d6 (a)); docs wrap-up adjusts the wording.
describe('0.2.27 — Navide Browser and blocked local installs', () => {
  const entry = whatsNewFor('0.2.27')

  it('is authored and carries ja-JP for every line', () => {
    expect(entry).toBeDefined()
    for (const text of [entry!.title, ...entry!.highlights]) expect(text['ja-JP'], text['en-US']).toBeTruthy()
  })

  it('names Navide Browser and the downgrade to 0.2.26', () => {
    expect(entry!.title['en-US']).toContain('Navide Browser')
    expect(entry!.highlights.some((text) => text['en-US'].startsWith('Navide Browser'))).toBe(true)
    expect(entry!.highlights.some((text) =>
      text['en-US'].startsWith('Behaviour change:') && text['en-US'].includes('0.2.26') && text['en-US'].includes('quarantined'),
    )).toBe(true)
  })

  it('shows once to someone updating from 0.2.26, and not to a build still running 0.2.26', () => {
    expect(pickWhatsNew('0.2.27', '0.2.26')?.version).toBe('0.2.27')
    expect(pickWhatsNew('0.2.27', '0.2.27')).toBeNull()
    expect(WHATS_NEW[33].version).toBe('0.2.27')
    expect(pickWhatsNew('0.2.26', '0.2.25')?.version).toBe('0.2.26')
  })
})

// Authored ahead of the 0.2.28 bump, like 0.2.27 above. The default UI
// language line is the wording #519 settled; Korean (Beta) is added by its own PR.
describe('0.2.28 — take effect at once, window tools and the English fallback', () => {
  const entry = whatsNewFor('0.2.28')

  it('is authored and carries ja-JP for every line', () => {
    expect(entry).toBeDefined()
    for (const text of [entry!.title, ...entry!.highlights]) expect(text['ja-JP'], text['en-US']).toBeTruthy()
  })

  it('says the default UI language is now English and the Developer Mode re-consent', () => {
    expect(entry!.highlights.some((text) => text['en-US'].startsWith('The default UI language has changed:'))).toBe(true)
    expect(entry!.highlights.some((text) =>
      text['en-US'].startsWith('Behaviour change:') && text['en-US'].includes('Developer Mode') && text['en-US'].includes('0.2.27'),
    )).toBe(true)
  })

  it('shows once to someone updating from 0.2.27, and not to a build still running 0.2.27', () => {
    expect(pickWhatsNew('0.2.28', '0.2.27')?.version).toBe('0.2.28')
    expect(pickWhatsNew('0.2.28', '0.2.28')).toBeNull()
    expect(pickWhatsNew('0.2.27', '0.2.26')?.version).toBe('0.2.27')
  })
})

// The 0.2.29 entry: six more interface languages, with the server's Node.js
// security update leading the highlights.
describe('0.2.29 — six more languages', () => {
  const entry = whatsNewFor('0.2.29')

  it('is authored and carries ja-JP for every line', () => {
    expect(entry).toBeDefined()
    for (const text of [entry!.title, ...entry!.highlights, entry!.note!]) expect(text['ja-JP'], text['en-US']).toBeTruthy()
  })

  it('leads with the server Node.js upgrade and its three high-severity CVEs', () => {
    const first = entry!.highlights[0]['en-US']
    expect(first).toContain('22.23.4')
    for (const cve of ['CVE-2026-106069', 'CVE-2026-111497', 'CVE-2026-105482']) expect(first).toContain(cve)
    expect(entry!.note!['en-US']).toContain('https://nodejs.org/en/blog/vulnerability/october-2026-security-releases')
  })

  it('shows once to someone updating from 0.2.28, and not to a build still running 0.2.28', () => {
    expect(pickWhatsNew('0.2.29', '0.2.28')?.version).toBe('0.2.29')
    expect(pickWhatsNew('0.2.29', '0.2.29')).toBeNull()
    expect(WHATS_NEW[31].version).toBe('0.2.29')
    expect(pickWhatsNew('0.2.28', '0.2.27')?.version).toBe('0.2.28')
  })
})

// The 0.2.30 entry: pipeline and MCP start-up fixes, the Navide Plugins page
// scrolling again, and the Electron certificate advisory.
describe('0.2.30 — pipelines no longer stall silently', () => {
  const entry = whatsNewFor('0.2.30')

  it('is authored and carries ja-JP for every line', () => {
    expect(entry).toBeDefined()
    for (const text of [entry!.title, ...entry!.highlights]) expect(text['ja-JP'], text['en-US']).toBeTruthy()
  })

  it('names the 180-second Manager fallback, the Electron advisory and the Node.js fixes still pending', () => {
    const all = entry!.highlights.map((text) => text['en-US']).join('\n')
    expect(all).toContain('180 seconds')
    expect(all).toContain('44.9.1')
    expect(all).toContain('GHSA-jr5w-w6x2-84p9')
    expect(all).toContain('still 24.22.0')
    expect(all).toContain('⚠ N')
    expect(all).toContain('cannot be collapsed')
  })

  it('shows once to someone updating from 0.2.29, and not to a build still running 0.2.29', () => {
    expect(pickWhatsNew('0.2.30', '0.2.29')?.version).toBe('0.2.30')
    expect(pickWhatsNew('0.2.30', '0.2.30')).toBeNull()
    expect(WHATS_NEW[30].version).toBe('0.2.30')
    expect(pickWhatsNew('0.2.29', '0.2.28')?.version).toBe('0.2.29')
  })
})

// 0.2.37 to 0.2.40 shipped without entries and were backfilled together, so
// the website's /news and Help → What's New… show them.
describe('0.2.37 to 0.2.40 — backfilled announcements', () => {
  const locales = ['zh-TW', 'en-US', 'ja-JP', 'zh-CN', 'ko-KR', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'vi-VN'] as const
  const versions = ['0.2.40', '0.2.39', '0.2.38', '0.2.37'] as const
  const en = (version: string) => whatsNewFor(version)!.highlights.map((text) => text['en-US']).join('\n')

  it('are the four entries under 0.2.60, 0.2.59, 0.2.58, 0.2.57, 0.2.56, 0.2.55, 0.2.54, 0.2.53, 0.2.52, 0.2.51, 0.2.50, 0.2.49, 0.2.48, 0.2.47, 0.2.46, 0.2.45, 0.2.44, 0.2.43, 0.2.42 and the 0.2.41 hotfix, in order', () => {
    expect(WHATS_NEW.slice(20, 24).map((entry) => entry.version)).toEqual([...versions])
  })

  it('are authored in every UI language', () => {
    for (const version of versions) {
      const entry = whatsNewFor(version)
      expect(entry, version).toBeDefined()
      for (const text of [entry!.title, ...entry!.highlights]) {
        for (const locale of locales) expect(text[locale], `${version} ${locale}: ${text['en-US']}`).toBeTruthy()
      }
    }
  })

  it('name each release’s headline change', () => {
    expect(en('0.2.37')).toContain('Settings → Webhooks')
    expect(en('0.2.38')).toContain('browser_snapshot')
    expect(en('0.2.39')).toContain('By model')
    expect(en('0.2.40')).toContain('cli_set_model')
  })

  it('say 0.2.40 gives panes your own temp directory back', () => {
    expect(en('0.2.40')).toContain('your own temp directory')
    expect(whatsNewFor('0.2.40')!.highlights.some((text) => text['zh-TW'].includes('暫存目錄'))).toBe(true)
  })

  it('show each release once, and the newest to someone updating from 0.2.36', () => {
    expect(pickWhatsNew('0.2.40', '0.2.36')?.version).toBe('0.2.40')
    expect(pickWhatsNew('0.2.40', '0.2.40')).toBeNull()
    expect(pickWhatsNewOnDemand('0.2.40', false)?.version).toBe('0.2.40')
    expect(pickWhatsNewOnDemand('0.2.38', false)?.version).toBe('0.2.38')
    expect(pickWhatsNew('0.2.37', '0.2.36')?.version).toBe('0.2.37')
  })
})

describe('0.2.60 — panes carry on after an account switch', () => {
  const locales = ['zh-TW', 'en-US', 'ja-JP', 'zh-CN', 'ko-KR', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'vi-VN'] as const
  const entry = whatsNewFor('0.2.60')

  it('is the newest entry, translated into every UI language', () => {
    expect(WHATS_NEW[0].version).toBe('0.2.60')
    for (const text of [entry!.title, ...entry!.highlights]) {
      expect(new Set(locales.map((locale) => text[locale] || '')).size, text['en-US']).toBe(locales.length)
      for (const locale of locales) expect(text[locale], `${locale}: ${text['en-US']}`).toBeTruthy()
    }
  })

  it('says not every kind is hidden, and not to rely on it alone', () => {
    expect(entry!.highlights.some((text) => text['en-US'].includes('not every kind is guaranteed to be hidden'))).toBe(true)
    expect(entry!.highlights.at(-2)!['en-US']).toMatch(/^Do not rely on this alone/)
  })

  it('opens with the API key check, and ends with what not to press when the rules cannot be verified', () => {
    expect(entry!.highlights[0]['en-US']).toMatch(/^Check this first after updating/)
    expect(entry!.highlights.at(-1)!['en-US']).toMatch(/^Known limitation: if you see “Your rules could not be verified”/)
  })

  it('puts a no-break space before French : ; ? !', () => {
    for (const text of [entry!.title, ...entry!.highlights]) expect(text['fr-FR']).not.toMatch(/ [:;?!»]|« /)
  })

  it('shows once to someone updating from 0.2.59, and Help reopens it', () => {
    expect(pickWhatsNew('0.2.60', '0.2.59')?.version).toBe('0.2.60')
    expect(pickWhatsNew('0.2.60', '0.2.60')).toBeNull()
    expect(pickWhatsNewOnDemand('0.2.60', false)?.version).toBe('0.2.60')
  })
})

describe('0.2.59 — a new account window, privacy & network settings, switching a busy pane’s model', () => {
  const locales = ['zh-TW', 'en-US', 'ja-JP', 'zh-CN', 'ko-KR', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'vi-VN'] as const
  const entry = whatsNewFor('0.2.59')

  it('sits right under 0.2.60, authored in every UI language', () => {
    expect(WHATS_NEW[1].version).toBe('0.2.59')
    for (const text of [entry!.title, ...entry!.highlights]) {
      for (const locale of locales) expect(text[locale], `${locale}: ${text['en-US']}`).toBeTruthy()
    }
  })

  it('translates every line instead of repeating the English', () => {
    for (const text of [entry!.title, ...entry!.highlights]) {
      for (const locale of locales) {
        if (locale !== 'en-US') expect(text[locale], `${locale}: ${text['en-US']}`).not.toBe(text['en-US'])
      }
    }
  })

  it('leads with the account window and names the rest of the release', () => {
    expect(entry!.title['en-US']).toMatch(/^A New Account Window/)
    expect(entry!.highlights[0]['en-US']).toMatch(/^Account window: /)
    const en = entry!.highlights.map((text) => text['en-US']).join('\n')
    expect(en).toContain('Privacy & network')
    expect(en).toContain('busy pane')
    expect(en).toContain('Group chats permission')
    expect(en).toContain('no longer wait in the queue')
    expect(en).toContain('only in the cloud')
    expect(en).toContain('once per limit')
    const zh = entry!.highlights.map((text) => text['zh-TW']).join('\n')
    expect(zh).toContain('帳號視窗')
    expect(zh).toContain('隱私與網路')
  })

  it('ends with the known limitations', () => {
    const known = entry!.highlights[entry!.highlights.length - 1]
    expect(known['en-US']).toMatch(/^Known limitations: /)
    expect(known['zh-TW']).toMatch(/^已知限制：/)
  })

  it('keeps to the 4 to 6 highlights the release asks for', () => {
    expect(entry!.highlights.length).toBeGreaterThanOrEqual(4)
    expect(entry!.highlights.length).toBeLessThanOrEqual(6)
  })

  it('puts a no-break space before French : ; ? !', () => {
    for (const text of [entry!.title, ...entry!.highlights]) expect(text['fr-FR']).not.toMatch(/ [:;?!»]|« /)
  })

  it('shows once to someone updating from 0.2.58, and Help reopens it', () => {
    expect(pickWhatsNew('0.2.59', '0.2.58')?.version).toBe('0.2.59')
    expect(pickWhatsNew('0.2.59', '0.2.59')).toBeNull()
    expect(pickWhatsNewOnDemand('0.2.59', false)?.version).toBe('0.2.59')
  })
})

describe('0.2.58 — saved sign-ins kept by Navide, the Formatted view as one conversation, group chats in Telegram', () => {
  const locales = ['zh-TW', 'en-US', 'ja-JP', 'zh-CN', 'ko-KR', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'vi-VN'] as const
  const entry = whatsNewFor('0.2.58')

  it('sits right under 0.2.59, authored in every UI language', () => {
    expect(WHATS_NEW[2].version).toBe('0.2.58')
    for (const text of [entry!.title, ...entry!.highlights]) {
      for (const locale of locales) expect(text[locale], `${locale}: ${text['en-US']}`).toBeTruthy()
    }
  })

  it('translates every line instead of repeating the English', () => {
    for (const text of [entry!.title, ...entry!.highlights]) {
      for (const locale of locales) {
        if (locale !== 'en-US') expect(text[locale], `${locale}: ${text['en-US']}`).not.toBe(text['en-US'])
      }
    }
  })

  it('leads with saved sign-ins and names the rest of the release', () => {
    expect(entry!.title['en-US']).toMatch(/^Saved Sign-ins Kept by Navide/)
    expect(entry!.highlights[0]['en-US']).toMatch(/^Saved sign-ins: /)
    const en = entry!.highlights.map((text) => text['en-US']).join('\n')
    expect(en).toContain('Guard master switch')
    expect(en).toContain('/sync')
    expect(en).toContain('cloud.navide.dev')
    const zh = entry!.highlights.map((text) => text['zh-TW']).join('\n')
    expect(zh).toContain('已存帳密')
    expect(zh).toContain('Guard 總開關')
  })

  it('ends with the known limitations', () => {
    const known = entry!.highlights[entry!.highlights.length - 1]
    expect(known['en-US']).toMatch(/^Known limitations: /)
    expect(known['zh-TW']).toMatch(/^已知限制：/)
  })

  it('keeps to the 4 to 6 highlights the release asks for', () => {
    expect(entry!.highlights.length).toBeGreaterThanOrEqual(4)
    expect(entry!.highlights.length).toBeLessThanOrEqual(6)
  })

  it('puts a no-break space before French : ; ? !', () => {
    for (const text of [entry!.title, ...entry!.highlights]) expect(text['fr-FR']).not.toMatch(/ [:;?!»]|« /)
  })

  it('shows once to someone updating from 0.2.57, and Help reopens it', () => {
    expect(pickWhatsNew('0.2.58', '0.2.57')?.version).toBe('0.2.58')
    expect(pickWhatsNew('0.2.58', '0.2.58')).toBeNull()
    expect(pickWhatsNewOnDemand('0.2.58', false)?.version).toBe('0.2.58')
  })
})

describe('0.2.57 — confirming agents’ changes on a card, answering more CLI prompts from a chat, more chat commands', () => {
  const locales = ['zh-TW', 'en-US', 'ja-JP', 'zh-CN', 'ko-KR', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'vi-VN'] as const
  const entry = whatsNewFor('0.2.57')

  it('sits right under 0.2.58, authored in every UI language', () => {
    expect(WHATS_NEW[3].version).toBe('0.2.57')
    for (const text of [entry!.title, ...entry!.highlights]) {
      for (const locale of locales) expect(text[locale], `${locale}: ${text['en-US']}`).toBeTruthy()
    }
  })

  it('translates every line instead of repeating the English', () => {
    for (const text of [entry!.title, ...entry!.highlights]) {
      for (const locale of locales) {
        if (locale !== 'en-US') expect(text[locale], `${locale}: ${text['en-US']}`).not.toBe(text['en-US'])
      }
    }
  })

  it('leads with the confirmation card and names the rest of the release', () => {
    expect(entry!.title['en-US']).toMatch(/^Confirm Agents’ Changes on a Card/)
    expect(entry!.highlights[0]['en-US']).toMatch(/^Confirm an agent’s changes on a card: /)
    const en = entry!.highlights.map((text) => text['en-US']).join('\n')
    expect(en).toContain('Guard can be turned on or off only on this computer')
    expect(en).toContain('Answer more CLI prompts from a chat')
    expect(en).toContain('/reconnect')
    const zh = entry!.highlights.map((text) => text['zh-TW']).join('\n')
    expect(zh).toContain('卡片')
    expect(zh).toContain('Guard 只能在這台電腦上開關')
  })

  it('ends with the known limitations', () => {
    const known = entry!.highlights[entry!.highlights.length - 1]
    expect(known['en-US']).toMatch(/^Known limitations: /)
    expect(known['zh-TW']).toMatch(/^已知限制：/)
  })

  it('keeps to the 4 to 6 highlights the release asks for', () => {
    expect(entry!.highlights.length).toBeGreaterThanOrEqual(4)
    expect(entry!.highlights.length).toBeLessThanOrEqual(6)
  })

  it('puts a no-break space before French : ; ? !', () => {
    for (const text of [entry!.title, ...entry!.highlights]) expect(text['fr-FR']).not.toMatch(/ [:;?!»]|« /)
  })

  it('shows once to someone updating from 0.2.56, and Help reopens it', () => {
    expect(pickWhatsNew('0.2.57', '0.2.56')?.version).toBe('0.2.57')
    expect(pickWhatsNew('0.2.57', '0.2.57')).toBeNull()
    expect(pickWhatsNewOnDemand('0.2.57', false)?.version).toBe('0.2.57')
  })
})

describe('0.2.56 — the Formatted view as one conversation, approving updates from Telegram, experimental ACP panes', () => {
  const locales = ['zh-TW', 'en-US', 'ja-JP', 'zh-CN', 'ko-KR', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'vi-VN'] as const
  const entry = whatsNewFor('0.2.56')

  it('sits right under 0.2.57, authored in every UI language', () => {
    expect(WHATS_NEW[4].version).toBe('0.2.56')
    for (const text of [entry!.title, ...entry!.highlights]) {
      for (const locale of locales) expect(text[locale], `${locale}: ${text['en-US']}`).toBeTruthy()
    }
  })

  it('translates every line instead of repeating the English', () => {
    for (const text of [entry!.title, ...entry!.highlights]) {
      for (const locale of locales) {
        if (locale !== 'en-US') expect(text[locale], `${locale}: ${text['en-US']}`).not.toBe(text['en-US'])
      }
    }
  })

  it('leads with the Formatted view and names the rest of the release', () => {
    expect(entry!.title['en-US']).toMatch(/^The Formatted View as One Conversation/)
    expect(entry!.highlights[0]['en-US']).toMatch(/^The Formatted view as one conversation: /)
    const en = entry!.highlights.map((text) => text['en-US']).join('\n')
    expect(en).toContain('Approve updates from Telegram')
    expect(en).toContain('ACP panes (experimental, off by default)')
    expect(en).toContain('Follow system')
    const zh = entry!.highlights.map((text) => text['zh-TW']).join('\n')
    expect(zh).toContain('美化檢視')
    expect(zh).toContain('核准')
  })

  it('ends with the known limitations', () => {
    const known = entry!.highlights[entry!.highlights.length - 1]
    expect(known['en-US']).toMatch(/^Known limitations: /)
    expect(known['zh-TW']).toMatch(/^已知限制：/)
  })

  it('keeps to the 4 to 6 highlights the release asks for', () => {
    expect(entry!.highlights.length).toBeGreaterThanOrEqual(4)
    expect(entry!.highlights.length).toBeLessThanOrEqual(6)
  })

  it('puts a no-break space before French : ; ? !', () => {
    for (const text of [entry!.title, ...entry!.highlights]) expect(text['fr-FR']).not.toMatch(/ [:;?!»]|« /)
  })

  it('shows once to someone updating from 0.2.55, and Help reopens it', () => {
    expect(pickWhatsNew('0.2.56', '0.2.55')?.version).toBe('0.2.56')
    expect(pickWhatsNew('0.2.56', '0.2.56')).toBeNull()
    expect(pickWhatsNewOnDemand('0.2.56', false)?.version).toBe('0.2.56')
  })
})

describe('0.2.55 — install any version, the right CLI for each kind of work, API keys for more CLIs', () => {
  const locales = ['zh-TW', 'en-US', 'ja-JP', 'zh-CN', 'ko-KR', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'vi-VN'] as const
  const entry = whatsNewFor('0.2.55')

  it('sits right under 0.2.56, authored in every UI language', () => {
    expect(WHATS_NEW[5].version).toBe('0.2.55')
    for (const text of [entry!.title, ...entry!.highlights]) {
      for (const locale of locales) expect(text[locale], `${locale}: ${text['en-US']}`).toBeTruthy()
    }
  })

  it('translates every line instead of repeating the English', () => {
    for (const text of [entry!.title, ...entry!.highlights]) {
      for (const locale of locales) {
        if (locale !== 'en-US') expect(text[locale], `${locale}: ${text['en-US']}`).not.toBe(text['en-US'])
      }
    }
  })

  it('leads with installing another version and names the rest of the release', () => {
    expect(entry!.title['en-US']).toMatch(/^Install Any Version/)
    expect(entry!.highlights[0]['en-US']).toMatch(/^Install another version: /)
    expect(entry!.highlights[0]['en-US']).toContain('Settings → Updates → Install another version')
    const en = entry!.highlights.map((text) => text['en-US']).join('\n')
    expect(en).toContain('each kind of work')
    expect(en).toContain('API key')
    expect(en).toContain('Pane rescue')
    expect(en).toContain('automatic account switching')
    const zh = entry!.highlights.map((text) => text['zh-TW']).join('\n')
    expect(zh).toContain('安裝其他版本')
    expect(zh).toContain('分格急救')
  })

  it('ends with the known limitations', () => {
    const known = entry!.highlights[entry!.highlights.length - 1]
    expect(known['en-US']).toMatch(/^Known limitations: /)
    expect(known['zh-TW']).toMatch(/^已知限制：/)
  })

  it('keeps to the 4 to 6 highlights the release asks for', () => {
    expect(entry!.highlights.length).toBeGreaterThanOrEqual(4)
    expect(entry!.highlights.length).toBeLessThanOrEqual(6)
  })

  it('puts a no-break space before French : ; ? !', () => {
    for (const text of [entry!.title, ...entry!.highlights]) expect(text['fr-FR']).not.toMatch(/ [:;?!»]|« /)
  })

  it('shows once to someone updating from 0.2.54, and Help reopens it', () => {
    expect(pickWhatsNew('0.2.55', '0.2.54')?.version).toBe('0.2.55')
    expect(pickWhatsNew('0.2.55', '0.2.55')).toBeNull()
    expect(pickWhatsNewOnDemand('0.2.55', false)?.version).toBe('0.2.55')
  })
})

describe('0.2.54 — agents change settings, low disk alert, schedules that end, a steadier Windows', () => {
  const locales = ['zh-TW', 'en-US', 'ja-JP', 'zh-CN', 'ko-KR', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'vi-VN'] as const
  const entry = whatsNewFor('0.2.54')

  it('sits right under 0.2.55, authored in every UI language', () => {
    expect(WHATS_NEW[6].version).toBe('0.2.54')
    for (const text of [entry!.title, ...entry!.highlights]) {
      for (const locale of locales) expect(text[locale], `${locale}: ${text['en-US']}`).toBeTruthy()
    }
  })

  it('translates every line instead of repeating the English', () => {
    for (const text of [entry!.title, ...entry!.highlights]) {
      for (const locale of locales) {
        if (locale !== 'en-US') expect(text[locale], `${locale}: ${text['en-US']}`).not.toBe(text['en-US'])
      }
    }
  })

  it('leads with agents changing settings and names the rest of the release', () => {
    expect(entry!.title['en-US']).toMatch(/^Agents Change Settings for You/)
    expect(entry!.highlights[0]['en-US']).toMatch(/^Ask an agent to change a setting: /)
    const en = entry!.highlights.map((text) => text['en-US']).join('\n')
    expect(en).toContain('Low disk space alert')
    expect(en).toContain('Settings → General → Resource limits')
    expect(en).toContain('an end time')
    expect(en).toContain('first-run wizard')
    expect(en).toContain('busy Windows computer')
    const zh = entry!.highlights.map((text) => text['zh-TW']).join('\n')
    expect(zh).toContain('低磁碟空間提醒')
    expect(zh).toContain('結束時間')
  })

  it('ends with the known limitations', () => {
    const known = entry!.highlights[entry!.highlights.length - 1]
    expect(known['en-US']).toMatch(/^Known limitations: /)
    expect(known['en-US']).toContain('about 50 KB')
    expect(known['zh-TW']).toMatch(/^已知限制：/)
  })

  it('keeps to the 4 to 6 highlights the release asks for', () => {
    expect(entry!.highlights.length).toBeGreaterThanOrEqual(4)
    expect(entry!.highlights.length).toBeLessThanOrEqual(6)
  })

  it('puts a no-break space before French : ; ? !', () => {
    for (const text of [entry!.title, ...entry!.highlights]) expect(text['fr-FR']).not.toMatch(/ [:;?!»]|« /)
  })

  it('shows once to someone updating from 0.2.53, and Help reopens it', () => {
    expect(pickWhatsNew('0.2.54', '0.2.53')?.version).toBe('0.2.54')
    expect(pickWhatsNew('0.2.54', '0.2.54')).toBeNull()
    expect(pickWhatsNewOnDemand('0.2.54', false)?.version).toBe('0.2.54')
  })
})

describe('0.2.53 — stronger third-party plugins', () => {
  const locales = ['zh-TW', 'en-US', 'ja-JP', 'zh-CN', 'ko-KR', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'vi-VN'] as const
  const entry = whatsNewFor('0.2.53')

  it('sits right under 0.2.54, authored in every UI language', () => {
    expect(WHATS_NEW[7].version).toBe('0.2.53')
    for (const text of [entry!.title, ...entry!.highlights]) {
      for (const locale of locales) expect(text[locale], `${locale}: ${text['en-US']}`).toBeTruthy()
    }
  })

  it('leads with the Windows sandbox and names the rest of the release', () => {
    expect(entry!.title['en-US']).toMatch(/^Stronger Third-Party Plugins/)
    expect(entry!.highlights[0]['en-US']).toMatch(/^Third-party plugin backends on Windows: /)
    const en = entry!.highlights.map((text) => text['en-US']).join('\n')
    expect(en).toContain('Settings → Channels')
    expect(en).toContain('without ever seeing a token')
    expect(en).toContain('navide-plugin dev')
    expect(en).toContain('Navide switches accounts again')
    const zh = entry!.highlights.map((text) => text['zh-TW']).join('\n')
    expect(zh).toContain('沙盒')
    expect(zh).toContain('看不到 token')
  })

  it('ends with the known limitations', () => {
    const known = entry!.highlights[entry!.highlights.length - 1]
    expect(known['en-US']).toMatch(/^Known limitations: /)
    expect(known['en-US']).toContain('Windows Server 2025')
    expect(known['en-US']).toContain('Windows 10 and 11 are not affected')
    expect(known['zh-TW']).toMatch(/^已知限制：/)
  })

  it('keeps to the 4 to 6 highlights the release asks for', () => {
    expect(entry!.highlights.length).toBeGreaterThanOrEqual(4)
    expect(entry!.highlights.length).toBeLessThanOrEqual(6)
  })

  it('puts a no-break space before French : ; ? !', () => {
    for (const text of [entry!.title, ...entry!.highlights]) expect(text['fr-FR']).not.toMatch(/ [:;?!»]|« /)
  })

  it('shows once to someone updating from 0.2.52, and Help reopens it', () => {
    expect(pickWhatsNew('0.2.53', '0.2.52')?.version).toBe('0.2.53')
    expect(pickWhatsNew('0.2.53', '0.2.53')).toBeNull()
    expect(pickWhatsNewOnDemand('0.2.53', false)?.version).toBe('0.2.53')
  })
})

describe('0.2.52 — panes working together: group chats, Ask several, Plans as its own plugin', () => {
  const locales = ['zh-TW', 'en-US', 'ja-JP', 'zh-CN', 'ko-KR', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'vi-VN'] as const
  const entry = whatsNewFor('0.2.52')

  it('sits right under 0.2.53, authored in every UI language', () => {
    expect(WHATS_NEW[8].version).toBe('0.2.52')
    for (const text of [entry!.title, ...entry!.highlights]) {
      for (const locale of locales) expect(text[locale], `${locale}: ${text['en-US']}`).toBeTruthy()
    }
  })

  it('leads with group chats and names the rest of the release', () => {
    expect(entry!.title['en-US']).toMatch(/^Panes Working Together/)
    expect(entry!.highlights[0]['en-US']).toMatch(/^Group chats: /)
    const en = entry!.highlights.map((text) => text['en-US']).join('\n')
    expect(en).toContain('moderated segment')
    expect(en).toContain('Ask several')
    expect(en).toContain('cli_multi_ask')
    expect(en).toContain('Plans as its own plugin')
    expect(en).toContain('install terminal')
    expect(en).toContain('all 11 languages')
    const zh = entry!.highlights.map((text) => text['zh-TW']).join('\n')
    expect(zh).toContain('群組對話')
    expect(zh).toContain('一題多答')
    expect(zh).toContain('「問多個」')
    // The Formatted view switch on long logs (CHANGELOG 0.2.52 Fixed).
    expect(en).toContain('only the newest page is read first')
    expect(zh).toContain('只先讀最新一頁')
    // The stuck-process notice fix (CHANGELOG 0.2.52 Fixed, PR #979).
    expect(en).toContain('stuck-process notice no longer misfires')
    expect(zh).toContain('「卡住子程序」提示不再誤報')
  })

  it('ends with the known limitations', () => {
    const known = entry!.highlights[entry!.highlights.length - 1]
    expect(known['en-US']).toMatch(/^Known limitations: /)
    expect(known['en-US']).toContain('code signing')
    expect(known['en-US']).toContain('0.2.53')
    expect(known['en-US']).toContain('Plans plugin in the desktop app')
    expect(known['en-US']).toContain('could not be reproduced')
    expect(known['en-US']).toContain('times out after 15 minutes')
    expect(known['zh-TW']).toMatch(/^已知限制：/)
  })

  it('keeps to the 4 to 6 highlights the release asks for', () => {
    expect(entry!.highlights.length).toBeGreaterThanOrEqual(4)
    expect(entry!.highlights.length).toBeLessThanOrEqual(6)
  })

  it('puts a no-break space before French : ; ? !', () => {
    for (const text of [entry!.title, ...entry!.highlights]) expect(text['fr-FR']).not.toMatch(/ [:;?!»]|« /)
  })

  it('shows once to someone updating from 0.2.51, and Help reopens it', () => {
    expect(pickWhatsNew('0.2.52', '0.2.51')?.version).toBe('0.2.52')
    expect(pickWhatsNew('0.2.52', '0.2.52')).toBeNull()
    expect(pickWhatsNewOnDemand('0.2.52', false)?.version).toBe('0.2.52')
  })
})

describe('0.2.51 — Navide bot commanders, the formatted view like Terminal, one Navide Cloud account, self-rescue', () => {
  const locales = ['zh-TW', 'en-US', 'ja-JP', 'zh-CN', 'ko-KR', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'vi-VN'] as const
  const entry = whatsNewFor('0.2.51')

  it('sits right under 0.2.52, authored in every UI language', () => {
    expect(WHATS_NEW[9].version).toBe('0.2.51')
    for (const text of [entry!.title, ...entry!.highlights]) {
      for (const locale of locales) expect(text[locale], `${locale}: ${text['en-US']}`).toBeTruthy()
    }
  })

  it('leads with Navide bot commanders and names the rest of the release', () => {
    expect(entry!.title['en-US']).toMatch(/^Navide Bot Commanders/)
    expect(entry!.highlights[0]['en-US']).toMatch(/^Navide bot commanders: /)
    const en = entry!.highlights.map((text) => text['en-US']).join('\n')
    expect(en).toContain('Upgrade to commander')
    expect(en).toContain('Commanders tab in the sidebar (⌘6)')
    expect(en).toContain('Swap CLI')
    expect(en).toContain('The formatted view works like Terminal')
    expect(en).toContain('13 more CLIs')
    expect(en).toContain('One Navide Cloud account')
    expect(en).toContain('Local accounts')
    expect(en).toContain('one login per Claude account')
    expect(en).toContain('7 and 2 days')
    expect(en).toContain('[Reclaim idle panes]')
    expect(en).toContain('Settings → General → Resource limits')
    expect(en).toContain('Notices in 11 languages')
    const zh = entry!.highlights.map((text) => text['zh-TW']).join('\n')
    expect(zh).toContain('「升級成指揮」')
    expect(zh).toContain('［回收閒置分格］')
    expect(zh).toContain('帳號只留一份')
    expect(zh).toContain('「設定 → 一般 → 資源限制」')
  })

  it('ends with the known limitations', () => {
    const known = entry!.highlights[entry!.highlights.length - 1]
    expect(known['en-US']).toMatch(/^Known limitations: /)
    expect(known['en-US']).toContain('runs on this computer only')
    expect(known['en-US']).toContain('session-store mode')
    expect(known['zh-TW']).toMatch(/^已知限制：/)
  })

  it('keeps to the 4 to 6 highlights the release asks for', () => {
    expect(entry!.highlights.length).toBeGreaterThanOrEqual(4)
    expect(entry!.highlights.length).toBeLessThanOrEqual(6)
  })

  it('puts a no-break space before French : ; ? !', () => {
    for (const text of [entry!.title, ...entry!.highlights]) expect(text['fr-FR']).not.toMatch(/ [:;?!»]|« /)
  })

  it('shows once to someone updating from 0.2.50, and Help reopens it', () => {
    expect(pickWhatsNew('0.2.51', '0.2.50')?.version).toBe('0.2.51')
    expect(pickWhatsNew('0.2.51', '0.2.49')?.version).toBe('0.2.51')
    expect(pickWhatsNew('0.2.51', '0.2.51')).toBeNull()
    expect(pickWhatsNew('0.2.50', '0.2.49')?.version).toBe('0.2.50')
    expect(pickWhatsNewOnDemand('0.2.51', false)?.version).toBe('0.2.51')
    expect(pickWhatsNewOnDemand('0.2.50', true)?.version).toBe('0.2.60')
  })
})

describe('0.2.50 — the formatted view, the Telegram proxy stall, the privacy page', () => {
  const locales = ['zh-TW', 'en-US', 'ja-JP', 'zh-CN', 'ko-KR', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'vi-VN'] as const
  const entry = whatsNewFor('0.2.50')

  it('sits right under 0.2.51, authored in every UI language', () => {
    expect(WHATS_NEW[10].version).toBe('0.2.50')
    for (const text of [entry!.title, ...entry!.highlights]) {
      for (const locale of locales) expect(text[locale], `${locale}: ${text['en-US']}`).toBeTruthy()
    }
  })

  it('leads with the formatted view and names the rest of the release', () => {
    expect(entry!.title['en-US']).toMatch(/^A Formatted View for Panes/)
    expect(entry!.highlights[0]['en-US']).toMatch(/^Formatted view: /)
    expect(entry!.highlights[0]['en-US']).toContain('Terminal / Formatted')
    expect(entry!.highlights[0]['zh-TW']).toContain('「終端｜美化」')
    const en = entry!.highlights.map((text) => text['en-US']).join('\n')
    expect(en).toContain('Copy button')
    expect(en).toContain('system proxy settings')
    expect(en).toContain('dl.navide.dev')
    expect(en).toContain('resets Nov 28 at 9pm')
    expect(en).toContain('overflow queue')
    expect(en).toContain('Resend is renamed Requeue')
    expect(en).toContain('every 10 minutes')
    const zh = entry!.highlights.map((text) => text['zh-TW']).join('\n')
    expect(zh).toContain('候補佇列')
    expect(zh).toContain('［切換帳號並送出］和［查看分格］')
    expect(zh).toContain('「排回佇列」')
    expect(zh).toContain('［繼續］')
  })

  it('ends with the known limitations', () => {
    const known = entry!.highlights[entry!.highlights.length - 1]
    expect(known['en-US']).toMatch(/^Known limitations: /)
    expect(known['en-US']).toContain('Kiro, Devin, SSH and remote panes are not supported')
    expect(known['en-US']).toContain('100,000 characters')
    expect(known['zh-TW']).toMatch(/^已知限制：/)
  })

  it('puts a no-break space before French : ; ? !', () => {
    for (const text of [entry!.title, ...entry!.highlights]) expect(text['fr-FR']).not.toMatch(/ [:;?!»]|« /)
  })

  it('shows once to someone updating from 0.2.49', () => {
    expect(pickWhatsNew('0.2.50', '0.2.49')?.version).toBe('0.2.50')
    expect(pickWhatsNew('0.2.50', '0.2.50')).toBeNull()
  })
})

describe('0.2.49 — MCP health, SSH Remote in tmux, Kiro models and Guard, the plugin template', () => {
  const locales = ['zh-TW', 'en-US', 'ja-JP', 'zh-CN', 'ko-KR', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'vi-VN'] as const
  const entry = whatsNewFor('0.2.49')

  it('sits right under 0.2.50, authored in every UI language', () => {
    expect(WHATS_NEW[11].version).toBe('0.2.49')
    for (const text of [entry!.title, ...entry!.highlights]) {
      for (const locale of locales) expect(text[locale], `${locale}: ${text['en-US']}`).toBeTruthy()
    }
  })

  it('leads with MCP health and names the rest of the release', () => {
    expect(entry!.title['en-US']).toMatch(/^MCP Health Light and Self-Repair/)
    expect(entry!.highlights[0]['en-US']).toMatch(/^MCP health: /)
    const en = entry!.highlights.map((text) => text['en-US']).join('\n')
    expect(en).toContain('Run in tmux on the host')
    expect(en).toContain('--model and --effort')
    expect(en).toContain('examples/hello-plugin')
    expect(en).toContain('plugin-packages-1.0.2')
    expect(en).toContain('kickoff: "unverified"')
  })

  it('keeps the tmux box experimental and ends with the known limitations', () => {
    const en = entry!.highlights.map((text) => text['en-US'])
    expect(en.find((text) => text.includes('tmux -L navide'))).toContain('experimental, off by default')
    const known = entry!.highlights[entry!.highlights.length - 1]
    expect(known['en-US']).toMatch(/^Known limitations: /)
    expect(known['en-US']).toContain('not a real kiro-cli')
    expect(known['en-US']).toContain('On Windows the MCP listener cannot be restarted on its own')
    expect(known['zh-TW']).toMatch(/^已知限制：/)
  })

  it('puts a no-break space before French : ; ? !', () => {
    for (const text of [entry!.title, ...entry!.highlights]) expect(text['fr-FR']).not.toMatch(/ [:;?!»]|« /)
  })

  it('shows once to someone updating from 0.2.48', () => {
    expect(pickWhatsNew('0.2.49', '0.2.48')?.version).toBe('0.2.49')
    expect(pickWhatsNew('0.2.49', '0.2.49')).toBeNull()
  })
})

describe('0.2.48 — persona mode, CLIs over SSH Remote and per-pane /status cards', () => {
  const locales = ['zh-TW', 'en-US', 'ja-JP', 'zh-CN', 'ko-KR', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'vi-VN'] as const
  const entry = whatsNewFor('0.2.48')

  it('sits right under 0.2.49, authored in every UI language', () => {
    expect(WHATS_NEW[12].version).toBe('0.2.48')
    for (const text of [entry!.title, ...entry!.highlights]) {
      for (const locale of locales) expect(text[locale], `${locale}: ${text['en-US']}`).toBeTruthy()
    }
  })

  it('leads with persona mode: the title and the first two highlights', () => {
    expect(entry!.title['zh-TW']).toMatch(/^擬人模式：/)
    expect(entry!.title['en-US']).toMatch(/^Persona Mode: /)
    expect(entry!.highlights[0]['en-US']).toMatch(/^Persona mode: /)
    expect(entry!.highlights[0]['en-US']).toContain('Rooms are your existing tabs')
    expect(entry!.highlights[1]['en-US']).toContain('status card')
    expect(entry!.highlights[2]['en-US']).toMatch(/^SSH Remote opens CLIs \(experimental\)/)
  })

  it('names the rest of the release: /status cards, plugin developers, scheduler', () => {
    const en = entry!.highlights.map((text) => text['en-US']).join('\n')
    expect(en).toContain('A direct chat shows the account’s whole email; a group chat keeps it masked')
    expect(en).toContain('navide-plugin yank')
    expect(en).toContain('plugin-packages-1.0.1 rather than npm')
    expect(en).toContain('no longer stop at 100 testers')
    expect(en).toContain('Settings → General → Scheduler')
  })

  it('puts a no-break space before French : ; ? !', () => {
    for (const text of [entry!.title, ...entry!.highlights]) expect(text['fr-FR']).not.toMatch(/ [:;?!»]|« /)
  })

  it('shows once to someone updating from 0.2.47', () => {
    expect(pickWhatsNew('0.2.48', '0.2.47')?.version).toBe('0.2.48')
    expect(pickWhatsNew('0.2.48', '0.2.48')).toBeNull()
  })
})

describe('0.2.47 — Organization Cloud and SSH Remote terminal panes', () => {
  const locales = ['zh-TW', 'en-US', 'ja-JP', 'zh-CN', 'ko-KR', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'vi-VN'] as const
  const entry = whatsNewFor('0.2.47')

  it('sits right under 0.2.48, authored in every UI language', () => {
    expect(WHATS_NEW[13].version).toBe('0.2.47')
    for (const text of [entry!.title, ...entry!.highlights]) {
      for (const locale of locales) expect(text[locale], `${locale}: ${text['en-US']}`).toBeTruthy()
    }
  })

  it('says terminal panes open on the remote host, reconnect, and the key never leaves', () => {
    const en = [entry!.title, ...entry!.highlights].map((text) => text['en-US']).join('\n')
    expect(en).toContain('opens a terminal pane whose shell runs there')
    expect(en).toContain('reconnects on its own')
    expect(en).toContain('SSH agent forwarding is always off')
    expect(entry!.title['zh-TW']).toContain('SSH Remote')
    for (const text of [entry!.title, ...entry!.highlights]) {
      expect(text['en-US']).not.toContain('not supported yet')
      expect(text['zh-TW']).not.toContain('尚未支援')
      expect(text['zh-TW']).not.toContain('待後續')
    }
  })

  it('puts a no-break space before French : ; ? !', () => {
    for (const text of [entry!.title, ...entry!.highlights]) expect(text['fr-FR']).not.toMatch(/ [:;?!»]|« /)
  })

  it('leads with Organization Cloud: the title and the first highlights', () => {
    expect(entry!.title['zh-TW']).toBe('組織 Cloud：和組織成員、互連組織的機器配對，另有 SSH Remote 終端機分格（實驗功能）')
    expect(entry!.title['en-US']).toMatch(/^Organization Cloud: /)
    expect(entry!.highlights[0]['en-US']).toContain('teams.navide.dev')
    expect(entry!.highlights[0]['en-US']).toContain('six-digit comparison')
    expect(entry!.highlights[1]['en-US']).toContain('downgraded')
    expect(entry!.highlights[2]['en-US']).toMatch(/^SSH Remote: /)
  })

  it('shows once to someone updating from 0.2.46', () => {
    expect(pickWhatsNew('0.2.47', '0.2.46')?.version).toBe('0.2.47')
    expect(pickWhatsNew('0.2.47', '0.2.47')).toBeNull()
  })
})

describe('0.2.46 — launch prompts, plugin views after a restart, automatic proxies for chat channels', () => {
  const locales = ['zh-TW', 'en-US', 'ja-JP', 'zh-CN', 'ko-KR', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'vi-VN'] as const
  const entry = whatsNewFor('0.2.46')
  const en = () => entry!.highlights.map((text) => text['en-US']).join('\n')

  it('sits right under 0.2.47, authored in every UI language', () => {
    expect(WHATS_NEW[14].version).toBe('0.2.46')
    for (const text of [entry!.title, ...entry!.highlights]) {
      for (const locale of locales) expect(text[locale], `${locale}: ${text['en-US']}`).toBeTruthy()
    }
  })

  it('is not marked major', () => {
    expect(entry!.major).toBeFalsy()
    expect(entry!.spotlight).toBeUndefined()
  })

  // Only Navide's own skills folder and the pane's own workspace are confirmed
  // automatically; the announcement must not suggest any other folder is.
  it('says no other folder is trusted for you', () => {
    expect(en()).toContain('Navide records only its own skills folder as trusted and no other folder')
    expect(en()).toContain('only when the dialog names exactly the pane’s own workspace')
  })

  it('names the restored-prompt line break as a known limit', () => {
    const last = entry!.highlights[entry!.highlights.length - 1]
    expect(last['en-US']).toMatch(/^Known limit: /)
    expect(last['zh-TW']).toMatch(/^已知限制：/)
  })

  it('puts a no-break space before French : ; ? !', () => {
    for (const text of [entry!.title, ...entry!.highlights]) expect(text['fr-FR']).not.toMatch(/ [:;?!»]|« /)
  })

  it('shows once to someone updating from 0.2.45', () => {
    expect(pickWhatsNew('0.2.46', '0.2.45')?.version).toBe('0.2.46')
    expect(pickWhatsNew('0.2.46', '0.2.46')).toBeNull()
  })
})

describe('0.2.45 — Electron 45, official plugins follow the Marketplace, messages neither lost nor sent twice', () => {
  const locales = ['zh-TW', 'en-US', 'ja-JP', 'zh-CN', 'ko-KR', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'vi-VN'] as const
  const entry = whatsNewFor('0.2.45')
  const en = () => entry!.highlights.map((text) => text['en-US']).join('\n')

  it('sits under 0.2.46, authored in every UI language', () => {
    expect(WHATS_NEW[15].version).toBe('0.2.45')
    for (const text of [entry!.title, ...entry!.highlights]) {
      for (const locale of locales) expect(text[locale], `${locale}: ${text['en-US']}`).toBeTruthy()
    }
  })

  it('is not marked major', () => {
    expect(entry!.major).toBeFalsy()
    expect(entry!.spotlight).toBeUndefined()
  })

  // The npm and PyPI packages are prepared but not published in 0.2.45, so the
  // announcement must not say they are available there.
  it('says the plugin packages are not published yet', () => {
    const packages = entry!.highlights.find((text) => text['en-US'].startsWith('Plugin development packages'))!
    expect(packages['en-US']).toContain('(ready, not yet published)')
    expect(packages['zh-TW']).toContain('尚未發佈')
    expect(en()).not.toMatch(/now (available|published) on (npm|PyPI)|install it from (npm|PyPI)/i)
  })

  it('says earlier secure-storage data keeps working', () => {
    expect(en()).toContain('data saved by earlier versions works as before')
  })

  it('puts a no-break space before French : ; ? !', () => {
    for (const text of [entry!.title, ...entry!.highlights]) expect(text['fr-FR']).not.toMatch(/ [:;?!»]|« /)
  })

  it('shows once to someone updating from 0.2.44', () => {
    expect(pickWhatsNew('0.2.45', '0.2.44')?.version).toBe('0.2.45')
    expect(pickWhatsNew('0.2.45', '0.2.45')).toBeNull()
  })
})

describe('0.2.44 — message delivery, MCP reconnect in place, remote container panes, Shipped Log', () => {
  const locales = ['zh-TW', 'en-US', 'ja-JP', 'zh-CN', 'ko-KR', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'vi-VN'] as const
  const entry = whatsNewFor('0.2.44')
  const en = () => entry!.highlights.map((text) => text['en-US']).join('\n')

  it('sits under 0.2.45, authored in every UI language', () => {
    expect(WHATS_NEW[16].version).toBe('0.2.44')
    for (const text of [entry!.title, ...entry!.highlights]) {
      for (const locale of locales) expect(text[locale], `${locale}: ${text['en-US']}`).toBeTruthy()
    }
  })

  it('is not marked major', () => {
    expect(entry!.major).toBeFalsy()
    expect(entry!.spotlight).toBeUndefined()
  })

  it('marks remote container panes experimental and off by default, with their limits', () => {
    expect(en()).toContain('Remote container panes (experimental, off by default)')
    expect(en()).toContain('no part in account switching')
    expect(en()).toContain('Reconnect starts a new conversation')
  })

  // The order picks among eligible accounts only (not in use, signed in, quota
  // left); there is no low-quota threshold that moves an account to the end.
  it('describes the account order the way the switching code ranks it', () => {
    const order = entry!.highlights.find((text) => text['en-US'].startsWith('Account order:'))!
    expect(order['en-US']).toContain('drag accounts in the list on the left of Settings → Accounts')
    expect(order['en-US']).toContain('the first account in that order that is not in use, is signed in and has quota left')
    expect(order['en-US']).toContain('API key accounts still come after every subscription account')
    expect(order['zh-TW']).toContain('左側清單拖拉')
    for (const locale of locales) expect(order[locale], locale).not.toMatch(/threshold|門檻|门槛/i)
  })

  it('puts a no-break space before French : ; ? !', () => {
    for (const text of [entry!.title, ...entry!.highlights]) expect(text['fr-FR']).not.toMatch(/ [:;?!»]|« /)
  })

  it('shows once to someone updating from 0.2.43', () => {
    expect(pickWhatsNew('0.2.44', '0.2.43')?.version).toBe('0.2.44')
    expect(pickWhatsNew('0.2.44', '0.2.44')).toBeNull()
  })
})

describe('0.2.43 — MCP connection fixes, Cloud developer sign-in, Guard edges, opentelemetry-api', () => {
  const locales = ['zh-TW', 'en-US', 'ja-JP', 'zh-CN', 'ko-KR', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'vi-VN'] as const
  const entry = whatsNewFor('0.2.43')

  it('sits under 0.2.44, authored in every UI language', () => {
    expect(WHATS_NEW[17].version).toBe('0.2.43')
    for (const text of [entry!.title, ...entry!.highlights]) {
      for (const locale of locales) expect(text[locale], `${locale}: ${text['en-US']}`).toBeTruthy()
    }
  })

  it('names the CVE and the fixed version', () => {
    const en = entry!.highlights.map((text) => text['en-US']).join('\n')
    expect(en).toContain('CVE-2026-126360')
    expect(en).toContain('1.45.2')
  })

  it('is not marked major', () => {
    expect(entry!.major).toBeFalsy()
    expect(entry!.spotlight).toBeUndefined()
  })

  it('covers the MCP connection fixes and the parked-message notice', () => {
    const en = entry!.highlights.map((text) => text['en-US']).join('\n')
    const zh = entry!.highlights.map((text) => text['zh-TW']).join('\n')
    expect(en).toContain('120 seconds')
    expect(en).toContain('at most 4 at a time')
    expect(en).toContain('Reconnect')
    expect(en).toContain('10 minutes')
    expect(zh).toContain('重連')
  })

  it('says the Cloud developer sign-in is not switched on server-side yet, so the browser sign-in is used', () => {
    const en = entry!.highlights.map((text) => text['en-US']).join('\n')
    const zh = entry!.highlights.map((text) => text['zh-TW']).join('\n')
    expect(en).toContain('The server side is not switched on yet')
    expect(en).toContain('you still sign in through the browser')
    expect(zh).toContain('伺服器端尚未開通')
    expect(zh).toContain('目前仍用瀏覽器登入')
  })

  // The connection fix lowers the odds; Known limitations says a pane that
  // never connected is not rebuilt automatically, so no locale may promise
  // more. The dependency count is 8 packages (9 was the PR count).
  it('does not overstate the MCP fix and counts eight dependencies', () => {
    const en = entry!.highlights.map((text) => text['en-US']).join('\n')
    const zh = entry!.highlights.map((text) => text['zh-TW']).join('\n')
    expect(en).toContain('less likely')
    expect(en).toContain('nothing is rebuilt automatically')
    expect(en).toContain('a pane with no conversation yet reopens fresh')
    expect(en).toContain('Eight other dependencies')
    expect(zh).toContain('不會自動重建')
    expect(zh).toContain('8 個相依套件')
    const security = entry!.highlights.find((text) => text['en-US'].includes('CVE-2026-126360'))!
    for (const locale of locales) expect(security[locale], locale).not.toMatch(/\b9\b|nine|neuf|neun|nove|девять|Chín|9 つ|9 个|9개/i)
  })

  it('names the new Guard rule', () => {
    expect(entry!.highlights.map((text) => text['en-US']).join('\n')).toContain('dynamic-path-read')
  })

  it('shows once to someone updating from 0.2.42', () => {
    expect(pickWhatsNew('0.2.43', '0.2.42')?.version).toBe('0.2.43')
    expect(pickWhatsNew('0.2.43', '0.2.43')).toBeNull()
  })
})

describe('0.2.42 — model switching from Telegram, quota bars, closed windows', () => {
  const locales = ['zh-TW', 'en-US', 'ja-JP', 'zh-CN', 'ko-KR', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'vi-VN'] as const
  const entry = whatsNewFor('0.2.42')

  it('sits under 0.2.43, authored in every UI language', () => {
    expect(WHATS_NEW[18].version).toBe('0.2.42')
    for (const text of [entry!.title, ...entry!.highlights]) {
      for (const locale of locales) expect(text[locale], `${locale}: ${text['en-US']}`).toBeTruthy()
    }
  })

  it('marks Model Arena as Beta and off by default, and Kiro as untried with a real account', () => {
    const en = entry!.highlights.map((text) => text['en-US']).join('\n')
    expect(en).toContain('Model Arena (Beta, off by default)')
    expect(en).toContain('not yet been tried with a real Kiro account')
  })

  it('shows once to someone updating from 0.2.41', () => {
    expect(pickWhatsNew('0.2.42', '0.2.41')?.version).toBe('0.2.42')
    expect(pickWhatsNew('0.2.42', '0.2.42')).toBeNull()
  })
})

describe('0.2.41 — hotfix: Git and shell calls on macOS and Linux', () => {
  const locales = ['zh-TW', 'en-US', 'ja-JP', 'zh-CN', 'ko-KR', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'vi-VN'] as const
  const entry = whatsNewFor('0.2.41')

  it('sits under 0.2.42, authored in every UI language', () => {
    expect(WHATS_NEW[19].version).toBe('0.2.41')
    for (const text of [entry!.title, ...entry!.highlights]) {
      for (const locale of locales) expect(text[locale], `${locale}: ${text['en-US']}`).toBeTruthy()
    }
  })

  it('names the symptom and the release it started in', () => {
    const en = entry!.highlights.map((text) => text['en-US']).join('\n')
    expect(en).toContain('Not a Git repository')
    expect(en).toContain('since 0.2.32')
  })

  it('shows once to someone updating from 0.2.40', () => {
    expect(pickWhatsNew('0.2.41', '0.2.40')?.version).toBe('0.2.41')
    expect(pickWhatsNew('0.2.41', '0.2.41')).toBeNull()
  })
})

// The 0.2.31 entry: the Linux memory growth from #622, Navide Plugins settings
// as four pages, agent data for plugins, the clock message and the Anthropic
// commit-message fix.
describe('0.2.36 — API key accounts, workbench and plugin commands', () => {
  const entry = whatsNewFor('0.2.36')
  const all = () => entry!.highlights.map((text) => text['en-US']).join('\n')

  it('is authored in every UI language', () => {
    expect(entry).toBeDefined()
    const locales = ['zh-TW', 'en-US', 'ja-JP', 'zh-CN', 'ko-KR', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'vi-VN'] as const
    for (const text of [entry!.title, ...entry!.highlights]) {
      for (const locale of locales) expect(text[locale], `${locale}: ${text['en-US']}`).toBeTruthy()
    }
  })

  it('states the limits of API key accounts', () => {
    expect(all()).toContain('does not go through Navide Cloud')
    expect(all()).toContain('do not support Windows')
    expect(all()).toContain('have not been tested with a real key yet')
    expect(all()).toContain('follow that default')
    expect(all()).toContain('not a hard limit')
    expect(all()).toContain('it does not track spending or alert you')
    expect(all()).toContain('clears the current login')
    expect(all()).toContain('does not count as a candidate')
  })

  it('shows once to someone updating from 0.2.35, and not to a build still running 0.2.35', () => {
    expect(pickWhatsNew('0.2.36', '0.2.35')?.version).toBe('0.2.36')
    expect(pickWhatsNew('0.2.36', '0.2.36')).toBeNull()
    expect(WHATS_NEW[24].version).toBe('0.2.36')
    expect(pickWhatsNew('0.2.35', '0.2.34')?.version).toBe('0.2.35')
  })

  it('claims nothing the feature does not establish', () => {
    expect(all()).not.toMatch(/complian|officially allowed|not shown to agents|never shown to/i)
  })
})

describe('0.2.31 — Linux memory growth and Navide Plugins settings pages', () => {
  const entry = whatsNewFor('0.2.31')

  it('is authored and carries ja-JP for every line', () => {
    expect(entry).toBeDefined()
    for (const text of [entry!.title, ...entry!.highlights, entry!.note!]) expect(text['ja-JP'], text['en-US']).toBeTruthy()
  })

  it('says credentials stay on this machine and links the announcement', () => {
    const last = entry!.highlights.at(-1)!['en-US']
    expect(last).toMatch(/^Navide does not store your CLI account credentials/)
    expect(last).toContain('always disabled in the interface and could never be turned on')
    expect(last).toContain('MCP sync no longer sends the values of environment variables and headers')
    expect(last).not.toMatch(/never been|has never|never stored|from the start/i)
    expect(entry!.note!['en-US']).toContain('https://navide.dev/posts/credentials-stay-on-your-machine/')
  })

  it('names the Linux leak and its reporter, the four pages and their markers, and agent message text kept apart', () => {
    const all = entry!.highlights.map((text) => text['en-US']).join('\n')
    expect(entry!.highlights[0]['en-US']).toMatch(/^Linux:/)
    expect(all).toContain('90 MB a minute')
    expect(all).toContain('@emissionspectrum-creator')
    expect(all).toContain('#622')
    expect(all).toContain('four pages')
    expect(all).toContain('Developer and native code shows On')
    expect(all).toContain('separate high-risk permission')
    expect(all).toContain('behind or ahead')
    expect(all).toContain('stage tab')
    expect(all).toContain('since 0.1.93')
    expect(all).toContain('first character of the plugin\'s title')
    expect(all).toContain('Mini-IDE has its own icon')
    expect(all).toContain('Installing a third-party plugin now allows its native backend to run')
    expect(all).toContain('asks again only when the program or its permissions change')
    expect(all).toContain('if you never changed native-backend settings in 0.2.30')
    expect(all).toContain('a value you saved earlier is kept')
    expect(all).toContain('no network of their own')
    expect(all).toContain('including Windows for now')
    expect(all).not.toMatch(/\d+(\.\d+)?\s*\/\s*10\b/)
  })

  it('shows once to someone updating from 0.2.30, and not to a build still running 0.2.30', () => {
    expect(pickWhatsNew('0.2.31', '0.2.30')?.version).toBe('0.2.31')
    expect(pickWhatsNew('0.2.31', '0.2.31')).toBeNull()
    expect(WHATS_NEW[29].version).toBe('0.2.31')
    expect(pickWhatsNew('0.2.30', '0.2.29')?.version).toBe('0.2.30')
  })
})

// The 0.2.32 entry: MCP sync install-only, the removal of Paste Credential and
// what it means for the sign-in and quota new Claude panes use, and the Agent
// Assets, Navide plugin and reliability fixes.
describe('0.2.32 — secrets stay on this machine, Paste Credential removed', () => {
  const entry = whatsNewFor('0.2.32')

  it('is authored and carries ja-JP for every line', () => {
    expect(entry).toBeDefined()
    for (const text of [entry!.title, ...entry!.highlights]) expect(text['ja-JP'], text['en-US']).toBeTruthy()
  })

  it('says new Claude panes use Claude’s own sign-in and quota, and that unused devices are untouched', () => {
    const all = entry!.highlights.map((text) => text['en-US']).join('\n')
    expect(all).toContain('Claude’s own sign-in')
    expect(all).toContain('draws on that account’s quota')
    expect(all).toContain('a device that never used it is not touched')
    expect(all).toContain('until they are closed or restarted')
  })

  it('says MCP sync carries only what is installed and old values are not deleted', () => {
    const all = entry!.highlights.map((text) => text['en-US']).join('\n')
    expect(all).toContain('MCP sync now carries only which servers are installed')
    expect(all).toContain('The values of environment variables and headers are not synced')
    expect(all).toContain('are emptied before syncing')
    expect(all).toContain('Needs setup')
    expect(all).toContain('are not deleted by this release')
    expect(all).toContain('only if it still runs the same command and arguments, or the same URL')
  })

  it('names the Agent Assets safeguards and the background AI CLI sessions', () => {
    const all = entry!.highlights.map((text) => text['en-US']).join('\n')
    expect(all).toContain('Restore Previous Version')
    expect(all).toContain('clearing a prompt’s text no longer deletes the prompt')
    expect(all).toContain('you now approve it in the main window')
    expect(all).toContain('each with an End button')
  })

  it('shows once to someone updating from 0.2.31, and not to a build still running 0.2.31', () => {
    expect(pickWhatsNew('0.2.32', '0.2.31')?.version).toBe('0.2.32')
    expect(pickWhatsNew('0.2.32', '0.2.32')).toBeNull()
    expect(WHATS_NEW[28].version).toBe('0.2.32')
    expect(pickWhatsNew('0.2.31', '0.2.30')?.version).toBe('0.2.31')
  })
})

// The 0.2.33 entry: chat wake reopening the conversation, chat text in every
// UI language, the permission relay fixes, onboarding, pipelines, accounts
// and the file picker.
describe('0.2.33 — chat wake brings back the conversation, in all 11 languages', () => {
  const entry = whatsNewFor('0.2.33')

  it('is authored and carries ja-JP for every line', () => {
    expect(entry).toBeDefined()
    for (const text of [entry!.title, ...entry!.highlights]) expect(text['ja-JP'], text['en-US']).toBeTruthy()
  })

  it('names the chat wake, the 11 languages and the permission relay fixes', () => {
    const all = entry!.highlights.map((text) => text['en-US']).join('\n')
    expect(all).toContain('opens the pane onto its conversation')
    expect(all).toContain('in all 11 languages')
    expect(all).toContain('auto-deny countdown')
    expect(all).toContain('offers only 拒絕 (Deny)')
  })

  it('names the onboarding, pipeline, account and file picker changes with their UI labels', () => {
    const all = entry!.highlights.map((text) => text['en-US']).join('\n')
    expect(all).toContain('no longer has its Environment step')
    expect(all).toContain('Settings → Analyzer')
    expect(all).toContain('Approve and Continue')
    expect(all).toContain('▶ Run Pipeline')
    expect(all).toContain('Original login')
    expect(all).toContain('Switch to This Account')
    expect(all).toContain(':137-158')
  })

  it('shows once to someone updating from 0.2.32, and not to a build still running 0.2.32', () => {
    expect(pickWhatsNew('0.2.33', '0.2.32')?.version).toBe('0.2.33')
    expect(pickWhatsNew('0.2.33', '0.2.33')).toBeNull()
    expect(WHATS_NEW[27].version).toBe('0.2.33')
    expect(pickWhatsNew('0.2.32', '0.2.31')?.version).toBe('0.2.32')
  })
})

describe('0.2.34 — App Lock and Import from n8n', () => {
  const entry = whatsNewFor('0.2.34')

  it('is authored and carries ja-JP for every line', () => {
    expect(entry).toBeDefined()
    for (const text of [entry!.title, ...entry!.highlights]) expect(text['ja-JP'], text['en-US']).toBeTruthy()
  })

  it('says App Lock only covers the screen and names where to find it', () => {
    const all = entry!.highlights.map((text) => text['en-US']).join('\n')
    expect(all).toContain('Settings → App Lock')
    expect(all).toContain('It only covers the screen and stops nothing')
    expect(all).toContain('Lock Now (⌘⌥L)')
    expect(all).toContain('locking at start is off by default')
  })

  it('names the n8n import, the pipeline, account, evolve, pane and Guard changes with their UI labels', () => {
    const all = entry!.highlights.map((text) => text['en-US']).join('\n')
    expect(all).toContain('Import from n8n')
    expect(all).toContain('stay on this machine')
    expect(all).toContain('Recover menu')
    expect(all).toContain('same account as the pane that opened it')
    expect(all).toContain('Retrospective at reclaim')
    expect(all).toContain('Settings changed')
    expect(all).toContain('Settings → MCP')
  })

  it('shows once to someone updating from 0.2.33, and not to a build still running 0.2.33', () => {
    expect(pickWhatsNew('0.2.34', '0.2.33')?.version).toBe('0.2.34')
    expect(pickWhatsNew('0.2.34', '0.2.34')).toBeNull()
    expect(WHATS_NEW[26].version).toBe('0.2.34')
    expect(pickWhatsNew('0.2.33', '0.2.32')?.version).toBe('0.2.33')
  })
})

describe('0.2.35 — Navide Browser built in, Plans editing, Windows Hello and Telegram', () => {
  const entry = whatsNewFor('0.2.35')

  it('is authored and carries ja-JP for every line', () => {
    expect(entry).toBeDefined()
    for (const text of [entry!.title, ...entry!.highlights]) expect(text['ja-JP'], text['en-US']).toBeTruthy()
  })

  it('names the Plans edit and history labels, and that Restore keeps the plan state', () => {
    const all = entry!.highlights.map((text) => text['en-US']).join('\n')
    expect(all).toContain('Edit document')
    expect(all).toContain('History')
    expect(all).toContain('Diff and Restore')
    expect(all).toContain('keeps the stage, approval, todos and review notes')
    expect(all).toContain('Changed since approval')
  })

  it('names Navide Browser, its view labels and the switch for its agent tools', () => {
    const all = entry!.highlights.map((text) => text['en-US']).join('\n')
    expect(all).toContain('ships with the App and is on by default')
    expect(all).toContain('Side by Side')
    expect(all).toContain('One at a Time')
    expect(all).toContain('Let agents call tools from first-party Navide plugins')
    expect(entry!.highlights[0]['zh-TW']).toContain('允許 agent 呼叫官方 Navide 外掛的工具')
  })

  it('says which systems App Lock unlocks with, and that it stops nothing', () => {
    const all = entry!.highlights.map((text) => text['en-US']).join('\n')
    expect(all).toContain('Windows 11 now unlocks with Windows Hello')
    expect(all).toContain('Windows 10 and Linux unlock with the PIN only')
    expect(all).toContain('Agents, terminals and schedules keep running')
  })

  it('says a link code needs approval, under the Channels label each language uses', () => {
    const telegram = entry!.highlights.find((text) => text['en-US'].startsWith('Telegram:'))!
    expect(telegram['en-US']).toContain('waits for your approval in Settings → Channels')
    expect(telegram['zh-TW']).toContain('設定 → 聊天室')
    expect(telegram['ja-JP']).toContain('設定 → チャット連携')
  })

  it('shows once to someone updating from 0.2.34, and not to a build still running 0.2.34', () => {
    expect(pickWhatsNew('0.2.35', '0.2.34')?.version).toBe('0.2.35')
    expect(pickWhatsNew('0.2.35', '0.2.35')).toBeNull()
    expect(WHATS_NEW[25].version).toBe('0.2.35')
    expect(pickWhatsNew('0.2.34', '0.2.33')?.version).toBe('0.2.34')
  })
})

describe('pickWhatsNewOnDemand (Help → What’s New…)', () => {
  it('reopens the running version’s entry even after it was seen', () => {
    expect(pickWhatsNewOnDemand('0.2.10', false)?.version).toBe('0.2.10')
  })

  it('never shows a shipped build notes for a version it is not running', () => {
    expect(pickWhatsNewOnDemand('0.2.9', false)?.version).toBe('0.2.9')
  })

  it('shows a dev build the newest authored entry, whatever package.json says', () => {
    const newest = WHATS_NEW.reduce((a, b) => (cmpSemver(b.version, a.version) > 0 ? b : a))
    expect(pickWhatsNewOnDemand('0.2.9', true)?.version).toBe(newest.version)
    expect(pickWhatsNewOnDemand('', true)?.version).toBe(newest.version)
  })

  it('has nothing to show a shipped build with no version', () => {
    expect(pickWhatsNewOnDemand('', false)).toBeNull()
  })
})

// The 0.2.40 notes once named the Guard exemption, the plugin Activity monitor
// and the STOP badge differently from the UI, so readers looked for screens
// that do not exist under those names.
describe('0.2.40 announcement wording', () => {
  const entry = whatsNewFor('0.2.40')!
  const locales = Object.keys(entry.title) as (keyof WhatsNewText)[]

  it.each(locales)('uses the UI names in %s', (locale) => {
    const text = entry.highlights.map((h) => h[locale] ?? '').join('\n')
    const ui = (key: string) => String(i18n.global.t(key, {}, { locale }))
    expect(text).toContain(ui('guard.terminal.title'))
    expect(text).toContain(ui('guard.terminal.exempt.title'))
    expect(text).toContain(ui('pluginActivity.monitor.title'))
    expect(text).toContain(ui('pane.terminal.stop-ineffective'))
    expect(text).toContain('Claude')
    expect(text).toContain('Codex')
  })
})
