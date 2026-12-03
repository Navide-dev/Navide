// @vitest-environment happy-dom
// Status bar grouping (plan 4_9a48ff, option D): backend + MCP form the
// connection group, memory + CLI usage the resource group, and a narrow bar
// shrinks only healthy items. Source-scanned like the other App.*.test.ts
// files, since App.vue cannot be mounted.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, describe, expect, it } from 'vitest'

import { i18n } from '@navide/plugin-ui/foundation'

const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function sliceBetween(start: string, end: string): string {
  const at = appSource.indexOf(start)
  return at === -1 ? '' : appSource.slice(at, appSource.indexOf(end, at + start.length))
}

const conn = sliceBetween('<span class="sb-group sb-group-conn"', '<span class="sb-group sb-group-res"')
const res = sliceBetween('<span class="sb-group sb-group-res"', '<span\n          v-if="[\'available\'')

describe('status bar groups', () => {
  it('puts backend and MCP in the connection group, both opening the backend popover', () => {
    expect(conn).toContain('class="sb-item sb-backend sb-clickable"')
    expect(conn).toContain('class="sb-item sb-mcp sb-clickable"')
    expect(conn.match(/togglePopover\('backend'\)/g)?.length).toBe(4)
    expect(conn).not.toContain("togglePopover('resource')")
  })

  it('puts memory and CLI usage in the resource group, both opening the resource popover', () => {
    expect(res).toContain('<ResourceLevelStatusItem')
    expect(res).toContain('class="sb-item sb-resource sb-clickable"')
    expect(res).not.toContain("togglePopover('backend')")
  })

  it('opens the resource popover from the memory item even with no panes', () => {
    expect(res).toContain('@open="togglePopover(\'resource\')"')
    expect(res).not.toContain('panes.length > 0 && togglePopover')
  })

  it('gives the backend pill a tooltip carrying the full URL', () => {
    expect(conn).toContain(':title="backendPillTitle"')
    expect(conn).toContain(':aria-label="backendPillTitle"')
    expect(conn).not.toContain('· {{ backendUrl }}')
  })

  it('never shrinks an unhealthy backend or MCP light', () => {
    // The backend label hides only when compact AND connected.
    expect(conn).toContain("!(statusBarCompact && backend.status.value === 'connected')")
    // A non-ok MCP state prints its words before the compact check is consulted.
    expect(conn).toMatch(/v-if="mcpHealth\.health\.value\.state !== 'ok'"[\s\S]*v-else-if="!statusBarCompact"/)
  })

  it('colours the words of a backend that is not connected, not only its dot', () => {
    expect(appSource).toContain('.sb-backend:not(.sb-connected) { color: var(--danger-fg);')
  })

  it('measures the bar itself for its density', () => {
    expect(appSource).toContain('ref="statusBarEl" class="statusbar" :data-density="statusBarDensityLevel"')
    expect(appSource).toContain('useStatusBarDensity(statusBarEl)')
  })
})

describe('status bar backend tooltip strings', () => {
  const originalLocale = i18n.global.locale.value
  afterEach(() => {
    i18n.global.locale.value = originalLocale
  })
  const LOCALES = ['en-US', 'zh-TW', 'zh-CN', 'ja-JP', 'ko-KR', 'de-DE', 'es-ES', 'fr-FR', 'pt-BR', 'ru-RU', 'vi-VN'] as const

  it.each(LOCALES)('%s interpolates state and URL', (locale) => {
    i18n.global.locale.value = locale
    const withUrl = i18n.global.t('label.backend-pill-title', { state: 'S', url: 'http://h:1' })
    const noUrl = i18n.global.t('label.backend-pill-title-no-url', { state: 'S' })
    expect(withUrl).toContain('S')
    expect(withUrl).toContain('http://h:1')
    expect(noUrl).toContain('S')
    expect(noUrl).not.toContain('label.')
  })
})
