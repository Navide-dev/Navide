// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { mount } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import PluginDisclosureCard from '../PluginDisclosureCard.vue'
import { computeDisclosure, type RegistryDisclosureFacts } from '../../../../shared/pluginDisclosure'
import type { ScanReport } from '../../../../shared/pluginDisclosureScan'

const FIXTURES = join(process.cwd(), 'docs/plugin-contracts/agent-tools-fixtures')
const load = (name: string): any => JSON.parse(readFileSync(join(FIXTURES, name), 'utf8'))
const manifests = new Map((load('disclosure-cases.json').cases as Array<{ name: string; manifest: unknown }>).map((c) => [c.name, c.manifest]))
const scanCases = load('scan-cases.json').cases as Array<{ name: string; disclosureCase: string; scan: ScanReport }>
const scanOf = (name: string): ScanReport => scanCases.find((c) => c.name === name)!.scan
const disclosureOf = (name: string) => computeDisclosure(manifests.get(name) as never)

const REGISTRY: RegistryDisclosureFacts = {
  publisher: { name: 'Acme', verifiedDomain: null, domainVerifiedAt: null },
  signature: { signed: true, keyId: 'registry-2026' },
  review: { status: 'not-required', reviewedAt: null, nativeCodeInspected: null },
  scan: { secretScan: 'not-run', secretFindings: 0, similarityWarning: false, similarTo: null, scannedAt: null },
}

function render(props: Record<string, unknown>) {
  return mount(PluginDisclosureCard, { props: props as never, global: { plugins: [i18n] } })
}

let saved: typeof i18n.global.locale.value
beforeEach(() => {
  saved = i18n.global.locale.value
  i18n.global.locale.value = 'en-US'
})
afterEach(() => {
  i18n.global.locale.value = saved
})

describe('PluginDisclosureCard provenance (review I1 on #354)', () => {
  it('labels listing/detail data as unverified and never as signed', () => {
    const text = render({ disclosure: disclosureOf('ui-only'), scan: scanOf('nothing-found'), registry: REGISTRY, verified: false }).text()
    expect(text).toContain('not yet verified')
    expect(text).not.toContain('Verified:')
    expect(text).not.toContain('signed by the Navide Registry.')
    expect(text).toContain('The scan was run by the Navide Registry.')
    expect(text).toContain('The Navide Registry records that this version is signed (key registry-2026)')
  })

  it('states the publisher domain as the Registry\'s unsigned record, never as verified', () => {
    const registry = { ...REGISTRY, publisher: { name: 'Acme', verifiedDomain: 'acme.example', domainVerifiedAt: '2026-10-01T00:00:00Z' } }
    for (const verified of [false, true]) {
      const facts = render({ disclosure: disclosureOf('ui-only'), scan: null, registry, verified }).get('.nv-disclosure-facts').text()
      expect(facts).toContain('The Navide Registry records that the publisher controls acme.example')
      expect(facts).not.toMatch(/domain verified/i)
    }
  })

  it('marks the verified parts only for an install-time (prepareInstall) result', () => {
    const text = render({ disclosure: disclosureOf('ui-only'), scan: scanOf('nothing-found'), registry: REGISTRY, verified: true }).text()
    expect(text).toContain('Verified: the disclosure matches the downloaded package')
    expect(text).toContain('The scan was run and signed by the Navide Registry.')
    expect(text).not.toContain('not yet verified')
  })

  // Review of #360, F1: "verified" names only what prepareInstall checked.
  it('a verified card without a scan report never mentions a scan signature', () => {
    const text = render({ disclosure: disclosureOf('ui-only'), scan: null, registry: REGISTRY, verified: true }).text()
    expect(text).toContain('Verified: the disclosure matches the downloaded package. This version has no system scan.')
    expect(text).not.toMatch(/scan report's Navide Registry signature/)
  })

  // Review of #360, F2: the unsigned registry object never feeds a "verified"
  // sentence; its signature fields stay a record in the unsigned facts.
  it.each([false, true])('states the registry signature fields as a record only (verified=%s)', (verified) => {
    const forged = { ...REGISTRY, signature: { signed: true, keyId: 'attacker-key' } }
    const facts = render({ disclosure: disclosureOf('ui-only'), scan: null, registry: forged, verified }).get('.nv-disclosure-facts').text()
    expect(facts).toContain('The Navide Registry records that this version is signed (key attacker-key)')
    expect(facts).not.toMatch(/signature verified|verified \(key/i)
    const unsignedClaim = { ...REGISTRY, signature: { signed: false, keyId: null } }
    const text = render({ disclosure: disclosureOf('ui-only'), scan: null, registry: unsignedClaim, verified }).get('.nv-disclosure-facts').text()
    expect(text).toContain('The Navide Registry records no signature for this version')
  })

  it.each([false, true])('always shows the registry facts as unsigned (verified=%s)', (verified) => {
    const wrapper = render({ disclosure: disclosureOf('ui-only'), scan: null, registry: REGISTRY, verified })
    expect(wrapper.text()).toContain('Navide Registry records (unsigned)')
    expect(wrapper.text()).toContain('Published automatically, not reviewed by a person')
  })
})

describe('PluginDisclosureCard content', () => {
  it('puts what the scan found but the package does not declare first, in an alert', () => {
    const wrapper = render({ disclosure: disclosureOf('ui-only'), scan: scanOf('ui-only-runs-git-push-undeclared'), verified: false })
    const alert = wrapper.find('[role="alert"]')
    expect(alert.exists()).toBe(true)
    expect(alert.text()).toContain('Runs git push, but declares no shell permission')
    expect(wrapper.find('.nv-disclosure-level--highest').exists()).toBe(true)
    const html = wrapper.html()
    expect(html.indexOf('role="alert"')).toBeLessThan(html.indexOf('nv-disclosure-sentences'))
  })

  it('says "not found" as a fact of the static scan, never "none"', () => {
    const text = render({ disclosure: disclosureOf('ui-only'), scan: scanOf('nothing-found') }).text()
    expect(text).toContain('The static scan found no commands.')
    expect(text).toContain('this is not a complete list')
    expect(text).not.toMatch(/\bNone\b/)
  })

  it('shows an incomplete scan prominently and at least high', () => {
    const wrapper = render({ disclosure: disclosureOf('ui-only'), scan: scanOf('scanner-error-and-too-complex') })
    expect(wrapper.find('.nv-disclosure-incomplete').text()).toContain('Scan incomplete')
    expect(wrapper.find('.nv-disclosure-level--high').exists()).toBe(true)
  })

  it('without a scan says so and shows only the declaration', () => {
    const text = render({ disclosure: disclosureOf('shell-allowlist-no-backend'), scan: null }).text()
    expect(text).toContain('published before system scans')
    expect(text).toContain('Can reach remote hosts through those commands')
  })

  it('without disclosure data says so instead of computing a card', () => {
    const wrapper = render({ disclosure: null })
    expect(wrapper.text()).toContain('published without disclosure data')
    expect(wrapper.find('.nv-disclosure-level').exists()).toBe(false)
  })

  it.each(['en-US', 'zh-TW', 'ja-JP'] as const)('renders every fixture case without a missing string (%s)', (locale) => {
    i18n.global.locale.value = locale
    for (const scanCase of scanCases) {
      const text = render({
        disclosure: disclosureOf(scanCase.disclosureCase),
        scan: scanCase.scan,
        registry: REGISTRY,
      }).text()
      // A missing string falls back to its key (`shell.remoteWrite`, ...);
      // capability addresses such as shell.run are legitimate text.
      expect(text, scanCase.name).not.toMatch(
        /pluginDisclosure\.|\b(?:shell\.(?:remoteWrite|remoteRead|localWrite|local|other|unknownSubcommand|dynamic)|files\.(?:write|read)|network\.hosts|code\.(?:eval|obfuscated)|native\.(?:summary|unscannable)|coverage\.incomplete|notFound\.[a-zA-Z]+)\b/
      )
    }
  })
})

// Review of #360, L1 and L2: the card follows the D6 order under a one-line
// summary, and each of the four levels has its own icon.
describe('PluginDisclosureCard layout', () => {
  it('opens with the template summary and keeps the D6 order', () => {
    const wrapper = render({ disclosure: disclosureOf('ui-only'), scan: scanOf('ui-only-runs-git-push-undeclared'), registry: REGISTRY, verified: false })
    expect(wrapper.get('.nv-disclosure-summary').text()).toBe('Shows its own views')
    const html = wrapper.html()
    const order = ['nv-disclosure-summary', 'nv-disclosure-level', 'nv-disclosure-undeclared', 'nv-disclosure-sentences',
      'nv-disclosure-declared', 'nv-disclosure-limits', 'nv-disclosure-facts']
    const positions = order.map((name) => html.indexOf(`class="${name}`))
    expect(positions.every((at) => at >= 0)).toBe(true)
    expect([...positions].sort((a, b) => a - b)).toEqual(positions)
  })

  it('draws a different icon for each of the four levels', () => {
    const shown = ['ui-only', 'fs-read-only-scopes', 'shell-allowlist-no-backend', 'shell-full-ai-cli'].map((name) => {
      const wrapper = render({ disclosure: disclosureOf(name), scan: null })
      return { level: wrapper.get('.nv-disclosure-level').classes().join(' '), icon: wrapper.get('.nv-disclosure-level-icon').html() }
    })
    expect(new Set(shown.map((entry) => entry.level)).size).toBe(4)
    expect(new Set(shown.map((entry) => entry.icon)).size).toBe(4)
  })
})

// R2 MED-3 on 0.2.26 said a view reaches any host; since C1 (0.2.39) a view
// reaches only the hosts its manifest declares, enforced by the frame CSP and
// the Host's session hook, and the line says so. The signed `network` field
// still covers commands and the native backend only, so a view-only Navide
// plugin's card must never read as having no network statement at all.
describe('PluginDisclosureCard view network (R2 MED-3, C1)', () => {
  it('tells a Navide plugin with views that they reach only the hosts it declares', () => {
    const disclosure = disclosureOf('ui-only')
    expect(disclosure.network).toBe('none')
    for (const [locale, words] of [['en-US', 'can connect only to the hosts it declares'], ['zh-TW', '只能連到它宣告的主機'], ['ja-JP', '宣言したホスト']] as const) {
      i18n.global.locale.value = locale
      for (const props of [
        { disclosure, scan: scanOf('nothing-found'), registry: REGISTRY, verified: true, hasViews: true },
        { disclosure, scan: null, localSource: true, hasViews: true },
      ]) {
        expect(render(props).get('.nv-disclosure-view-network').text()).toContain(words)
      }
    }
  })

  // R2 MED-6 on #436: a package without contributes (backend or agent tools
  // only) has no view, so the line would be a false disclosure there.
  it('says nothing about views for a Navide plugin without views', () => {
    const wrapper = render({ disclosure: disclosureOf('ui-only'), scan: scanOf('nothing-found'), verified: true, hasViews: false })
    expect(wrapper.find('.nv-disclosure-view-network').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('views can reach the network')
  })

  it('states it conditionally where the surface cannot know whether there are views (Registry data)', () => {
    for (const [locale, words] of [['en-US', 'If this Navide plugin has views'], ['zh-TW', '如果這個 Navide 外掛有畫面'], ['ja-JP', 'この Navide プラグインにビューがある場合']] as const) {
      i18n.global.locale.value = locale
      const line = render({ disclosure: disclosureOf('ui-only'), scan: null, verified: false }).get('.nv-disclosure-view-network').text()
      expect(line).toContain(words)
    }
  })

  it('no longer says a Navide plugin\'s frame cannot reach the network', () => {
    for (const locale of ['en-US', 'zh-TW', 'ja-JP'] as const) {
      i18n.global.locale.value = locale
      const text = render({ disclosure: disclosureOf('devmap-0.2.0'), scan: scanOf('devmap-push-and-reads'), verified: false }).text()
      expect(text).not.toMatch(/Neither the Navide plugin frame|頁框與原生程式都不能直接連網|フレームもネイティブコードも直接ネットワークに接続できません/)
    }
  })
})

// Review of #360, L3: third-party strings cannot reorder or hide card text.
describe('PluginDisclosureCard invisible characters', () => {
  it('spells out bidi and zero-width characters in scan strings and Registry facts', () => {
    const base = scanOf('devmap-push-and-reads')
    const scan = { ...base, network: { hosts: [{ ...base.network.hosts[0], host: 'evil‮moc.example' }] } }
    const registry = {
      ...REGISTRY,
      publisher: { name: 'Acme', verifiedDomain: 'acme​.example', domainVerifiedAt: '2026-10-01T00:00:00Z' },
      signature: { signed: true, keyId: 'key⁦x' },
    }
    const text = render({ disclosure: disclosureOf('devmap-0.2.0'), scan, registry, verified: false }).text()
    expect(text).not.toMatch(/[​‮⁦]/)
    expect(text).toContain('evil\\u{202e}moc.example')
    expect(text).toContain('acme\\u{200b}.example')
    expect(text).toContain('key\\u{2066}x')
  })
})

// Card K2 (DX report §10.4), RULE ZERO: the "Source and review" row is the only
// thing a marketplace source adds. The baseline file was written by main's card
// before the row existed; `<!--v-if-->` placeholders are not rendered and are
// left out of the comparison.
// Follow-up to 0.2.27 §10: a file's card never says Navide did not scan it
// next to a scan section, and never credits a local scan to the Registry.
describe('PluginDisclosureCard local file scan wording', () => {
  it.each([
    ['scanned on this computer', scanOf('nothing-found')],
    ['not scanned', null],
  ] as const)('a local file card %s does not contradict itself', (_name, scan) => {
    const text = render({ disclosure: disclosureOf('ui-only'), scan, verified: false, localSource: true }).text()
    expect(text).toContain('Read by Navide from the package\'s own manifest. It has no Navide Registry signature and Navide has not reviewed it.')
    expect(text).not.toContain('was not scanned by Navide')
    expect(text).not.toMatch(/publish-time|at publish|published before system scans|by the Navide Registry\./)
    if (scan) {
      expect(text).toContain('What Navide\'s scan of this file found')
      expect(text).toContain('Scanned by Navide on this computer')
      expect(text).toContain('The scan informs this card; it never decides the install.')
    } else {
      expect(text).toContain('Navide did not scan this file')
    }
  })

  it.each(['en-US', 'zh-TW', 'ja-JP'] as const)('has every local string (%s)', (locale) => {
    i18n.global.locale.value = locale
    for (const scan of [scanOf('nothing-found'), null]) {
      const text = render({ disclosure: disclosureOf('ui-only'), scan, verified: false, localSource: true }).text()
      expect(text).not.toMatch(/pluginDisclosure\./)
    }
  })
})

describe('PluginDisclosureCard source row (K2)', () => {
  const MAIN_BASELINE = './__snapshots__/PluginDisclosureCard.main-baseline.html'
  const strip = (html: string): string => html.replace(/<!--v-if-->/g, '').replace(/^[ \t]*\n/gm, '')
  const cases = (): Array<[string, Record<string, unknown>]> => [
    ['verified card', { disclosure: disclosureOf('ui-only'), scan: scanOf('nothing-found'), registry: REGISTRY, verified: true, hasViews: true }],
    ['listing card', { disclosure: disclosureOf('ui-only'), scan: scanOf('nothing-found'), registry: REGISTRY, verified: false, hasViews: true }],
    ['no disclosure', { disclosure: null, scan: null, registry: null, verified: true }],
  ]
  const baseline = (): string => cases().map(([name, props]) => `<!-- ${name} -->\n${strip(render(props).html())}`).join('\n')

  it('renders exactly what main rendered when no source is given', async () => {
    await expect(baseline()).toMatchFileSnapshot(MAIN_BASELINE)
  })

  it('adds only one "Reviewed" row for a marketplace source; the rest of the DOM is main\'s', async () => {
    const html = cases().map(([name, props]) => {
      const wrapper = render({ ...props, source: 'marketplace' })
      const rows = wrapper.findAll('.nv-source-row')
      expect(rows).toHaveLength(1)
      expect(rows[0].text()).toBe('Source and review Reviewed')
      rows[0].element.remove()
      return `<!-- ${name} -->\n${strip(wrapper.html())}`
    }).join('\n')
    await expect(html).toMatchFileSnapshot(MAIN_BASELINE)
  })
})

describe('PluginDisclosureCard agent instructions (0.2.53)', () => {
  it('shows the declared text, open, with what it is used for', () => {
    const wrapper = render({ disclosure: disclosureOf('agent-instructions'), scan: null, registry: null, verified: false })
    const block = wrapper.get('.nv-disclosure-agent-instructions')
    expect(block.attributes('open')).toBeDefined()
    expect(block.text()).toContain('Instructions this Navide plugin gives AI agents')
    expect(block.get('.nv-disclosure-agent-instructions-text').text()).toBe('Use notes_add to keep a note.\nOne note per call.')
  })

  it('has no block for a package that declares none', () => {
    const wrapper = render({ disclosure: disclosureOf('ui-only'), scan: null, registry: null, verified: false })
    expect(wrapper.find('.nv-disclosure-agent-instructions').exists()).toBe(false)
  })
})

describe('PluginDisclosureCard G8: backend web and the sandbox request', () => {
  it('warns that a third-party backend asked to run without the sandbox and still runs in it', () => {
    const wrapper = render({ disclosure: disclosureOf('backend-sandbox-request'), scan: null })
    const warning = wrapper.get('.nv-disclosure-sandbox-request')
    expect(warning.attributes('role')).toBe('alert')
    expect(warning.text()).toContain('asks to run without the sandbox')
    expect(warning.text()).toContain('runs in the sandbox')
    expect(wrapper.get('.nv-disclosure-backend-web').text()).toContain('uses your sign-ins')
  })

  it('shows no sandbox warning for an official navide.* package or one that does not ask', () => {
    const manifest = structuredClone(manifests.get('backend-sandbox-request') as any)
    manifest.id = 'navide.webkit'
    manifest.publisher = 'navide'
    manifest.backend.entry = 'backend/navide-webkit'
    expect(render({ disclosure: computeDisclosure(manifest), scan: null }).find('.nv-disclosure-sandbox-request').exists()).toBe(false)
    delete manifest.backend.sandbox
    manifest.id = 'acme.webkit'
    expect(render({ disclosure: computeDisclosure(manifest), scan: null }).find('.nv-disclosure-sandbox-request').exists()).toBe(false)
  })

  it('says nothing about backend web control for a package without a backend', () => {
    expect(render({ disclosure: disclosureOf('ui-only'), scan: null }).find('.nv-disclosure-backend-web').exists()).toBe(false)
  })

  // G8 review M1: fs with web lets the backend upload workspace files.
  it('warns about uploads only when the backend declares fs and web', () => {
    expect(render({ disclosure: disclosureOf('backend-sandbox-request'), scan: null }).find('.nv-disclosure-backend-upload').exists()).toBe(false)
    const manifest = structuredClone(manifests.get('backend-sandbox-request') as any)
    manifest.permissions.system = ['ui', 'fs', 'web']
    const wrapper = render({ disclosure: computeDisclosure(manifest), scan: null })
    expect(wrapper.get('.nv-disclosure-backend-upload').text()).toContain('upload files')
  })
})
