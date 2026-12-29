// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { nextTick } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
import SettingsImportConfirm from '../SettingsImportConfirm.vue'
import type { BundleImportPreview } from '../../lib/settingsBundleImport'

const empty: BundleImportPreview = {
  removed: { roles: [], pipelines: [], mcp: [] },
  replaced: { roles: [], pipelines: [], mcp: [] },
  keys_to_fill: [],
  mcp_cleared: false,
  mcp_sync: '',
  mcp_incoming: [],
  mcp_turned_on: [],
  analyzer: { programs: [], url: '' },
  subject: 's1',
}

let wrapper: VueWrapper | undefined
const originalLocale = i18n.global.locale.value
beforeEach(() => { i18n.global.locale.value = 'en-US' })
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  i18n.global.locale.value = originalLocale
})

function render(preview: Partial<BundleImportPreview> = {}, props: { otherSettings?: boolean; changed?: boolean } = {}): VueWrapper {
  wrapper = mount(SettingsImportConfirm, {
    props: { preview: { ...empty, ...preview }, otherSettings: false, changed: false, ...props },
    global: { plugins: [i18n] },
    attachTo: document.body,
  })
  return wrapper
}
const part = (w: VueWrapper, id: string) => w.find(`[data-testid="import-confirm-${id}"]`)

describe('SettingsImportConfirm', () => {
  it('starts on Cancel', async () => {
    render()
    await flushPromises()
    await nextTick()
    expect(document.activeElement?.classList.contains('import-confirm-cancel')).toBe(true)
  })

  it('answers with the button pressed, and no when the backdrop is clicked', async () => {
    const w = render()
    await w.find('.import-confirm-ok').trigger('click')
    await w.find('.import-confirm-cancel').trigger('click')
    await w.find('.import-confirm').trigger('click')
    await w.find('.nv-dialog').trigger('click')
    expect(w.emitted('answer')).toEqual([[true], [false], [false]])
  })

  it('takes Esc as a no and keeps it from Settings behind', async () => {
    const w = render()
    let reached = false
    const behind = (): void => { reached = true }
    window.addEventListener('keydown', behind)
    document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    window.removeEventListener('keydown', behind)
    expect(w.emitted('answer')).toEqual([[false]])
    expect(reached).toBe(false)
  })

  it('lists only the classes that have something in them', () => {
    const w = render({ removed: { roles: ['Editor'], mcp: ['github', 'notion'] } })
    expect(part(w, 'removed').text()).toContain('Roles: Editor')
    expect(part(w, 'removed').text()).toContain('MCP servers: github, notion')
    expect(part(w, 'removed').text()).not.toContain('Pipelines')
    for (const id of ['replaced', 'refill', 'none', 'other', 'sync', 'changed', 'incoming', 'analyzer']) expect(part(w, id).exists()).toBe(false)
  })

  it('names what is replaced and which keys to fill in', () => {
    const w = render({ replaced: { pipelines: ['Release'] }, keys_to_fill: [{ server: 'linear', key: 'API_KEY' }] })
    expect(part(w, 'replaced').text()).toContain('Pipelines: Release')
    expect(part(w, 'refill').text()).toContain('linear (API_KEY)')
    expect(part(w, 'none').exists()).toBe(false)
  })

  it('says every MCP server goes when the file lists none', () => {
    const w = render({ removed: { mcp: ['github', 'notion', 'linear'] }, mcp_cleared: true })
    expect(part(w, 'removed').text()).toContain('All MCP servers will be removed (3): github, notion, linear')
  })

  it.each(['on', 'off'] as const)('says the other computers keep their servers when MCP sync is %s', (state) => {
    const w = render({ removed: { mcp: ['github'] }, mcp_sync: state })
    expect(part(w, 'sync').text()).toBe('These MCP servers will stay on your other computers.')
  })

  it('still asks when nothing is removed or replaced', () => {
    const w = render({}, { otherSettings: true, changed: true })
    expect(part(w, 'none').exists()).toBe(true)
    expect(part(w, 'other').exists()).toBe(true)
    expect(part(w, 'changed').exists()).toBe(true)
    expect(w.find('.import-confirm-ok').exists()).toBe(true)
  })

  it('shows what an added server runs, even when nothing is removed', () => {
    const w = render({ mcp_incoming: [
      { name: 'linear', command: 'npx -y linear-mcp', url: '', fields: ['API_KEY', 'MODE'] },
      { name: 'docs', command: '', url: 'https://example.test/mcp', fields: [] },
    ] })
    expect(part(w, 'incoming').text()).toContain('MCP servers that will be added or changed')
    expect(part(w, 'incoming').text()).toContain('linear: npx -y linear-mcp (API_KEY, MODE)')
    expect(part(w, 'incoming').text()).toContain('docs: https://example.test/mcp')
    for (const id of ['incoming-runs', 'incoming-names', 'incoming-trust']) expect(part(w, id).exists()).toBe(true)
    expect(part(w, 'none').text()).toBe('Your existing roles, pipelines and MCP servers will not be removed or replaced.')
  })

  it('names the servers that will be turned on, and says a command runs here', () => {
    const w = render({
      replaced: { mcp: ['notion'] }, mcp_turned_on: ['notion'],
      mcp_incoming: [{ name: 'notion', command: 'npx notion', url: '', fields: [] }],
    })
    expect(part(w, 'turned-on').text()).toContain('MCP servers that will be turned on')
    expect(part(w, 'turned-on').text()).toContain('notion')
    expect(part(w, 'incoming-runs').exists()).toBe(true)
    expect(part(render(), 'turned-on').exists()).toBe(false)
  })

  it('does not say a server runs here when it only has an address', () => {
    const w = render({ mcp_incoming: [{ name: 'docs', command: '', url: 'https://example.test/mcp', fields: [] }] })
    expect(part(w, 'incoming-trust').exists()).toBe(true)
    expect(part(w, 'incoming-runs').exists()).toBe(false)
    expect(part(w, 'incoming-names').exists()).toBe(false)
  })

  it('says header values are left out for a server that only has an address', () => {
    const w = render({ mcp_incoming: [{ name: 'docs', command: '', url: 'https://example.test/mcp', fields: ['X-Any'] }] })
    expect(part(w, 'incoming').text()).toContain('docs: https://example.test/mcp (X-Any)')
    expect(part(w, 'incoming-names').exists()).toBe(true)
  })

  it('shows the program and the address the file sets for the analyzer', () => {
    const w = render({ analyzer: { programs: ['/x/cli'], url: 'https://example.test' } })
    expect(part(w, 'analyzer').text()).toContain('After import, Analyzer will use this program or model: /x/cli')
    expect(part(w, 'analyzer').text()).toContain('After import, Analyzer will connect to this address: https://example.test')
  })

  it('keeps a line break in the file from making a line of its own', () => {
    const w = render({ analyzer: { programs: ['/x/cli\nNothing changes'], url: '' } })
    expect(part(w, 'analyzer').findAll('p')).toHaveLength(1)
    expect(part(w, 'analyzer').text()).toContain('/x/cli\\u{a}Nothing changes')
  })

  it('shows invisible characters in names from the file', () => {
    expect(part(render({ removed: { roles: ['Edi‮tor'] } }), 'removed').text()).toContain('Edi\\u{202e}tor')
  })
})

// SettingsModal cannot be mounted here, so how it asks is read from source.
describe('Settings asks before importing', () => {
  const source = readFileSync(resolve(process.cwd(), 'src/renderer/src/components/SettingsModal.vue'), 'utf8')

  it('imports only through the confirm flow', () => {
    expect(source).toContain('await importBundleWithConfirm<')
    expect(source).not.toContain("'settings.bundle.import'")
  })

  it('says an import stopped partway and reads the settings again', () => {
    const at = source.indexOf("if (resp.error?.code === 'IMPORT_INCOMPLETE') {")
    expect(at).toBeGreaterThan(-1)
    const branch = source.slice(at, source.indexOf('return', at))
    expect(branch).toContain("{ key: 'settings.management.import-incomplete' }")
    expect(branch).toContain('Promise.allSettled([refreshImportedSettings(), mLoad(true)])')
    expect(branch).not.toContain('settingsBundleSummary')
  })

  it('leaves the keys to the dialog while it is open', () => {
    expect(source).toContain('function onKeyDown(e: KeyboardEvent) {\n  if (bundleImportAsk.value) return')
  })
})
