// @vitest-environment happy-dom
// The status bar's progress island (plan 102303, option B): where it sits and
// which jobs report to it. Source-scanned like the other App.*.test.ts files,
// since App.vue cannot be mounted.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, describe, expect, it } from 'vitest'

import { i18n } from '@navide/plugin-ui/foundation'

const read = (path: string): string => readFileSync(resolve(process.cwd(), path), 'utf8')
const appSource = read('src/renderer/src/App.vue')

function fn(head: string): string {
  const at = appSource.indexOf(head)
  return at === -1 ? '' : appSource.slice(at, appSource.indexOf('\n}\n', at))
}

describe('progress island — placement', () => {
  it('sits right of the Navide plugins item and left of the bell, sharing the status bar popover', () => {
    const right = appSource.slice(appSource.indexOf('<div class="statusbar-right">'))
    const plugins = right.indexOf('<PluginStopStatusItem')
    const island = right.indexOf('<ProgressIslandStatusItem')
    const bell = right.indexOf('class="sb-item sb-clickable sb-notify"')
    expect(plugins).toBeGreaterThan(-1)
    expect(island).toBeGreaterThan(plugins)
    expect(bell).toBeGreaterThan(island)
    const tag = right.slice(island, right.indexOf('/>', island))
    expect(tag).toContain(':open="openPopover === \'progress\'"')
    expect(tag).toContain('@toggle="togglePopover(\'progress\')"')
    expect(tag).toContain('@close="closePopover()"')
    expect(read('src/renderer/src/composables/useStatusBarPopover.ts')).toMatch(/StatusBarPopoverId = [^\n]*'progress'/)
  })
})

describe('progress island — jobs', () => {
  it('counts update-restart panes as each result lands, and keeps the toast only while the status bar is hidden', () => {
    const restore = fn('async function restoreAfterUpdate(')
    expect(restore).toContain("progress.start({ label: i18n.global.t('progressIsland.job.updateRestart'")
    expect(restore).toContain('total: ids.length')
    const resume = fn('async function resumeAfterUpdate(')
    expect(resume).toMatch(/results\.set\(id, \{ outcome, newId \}\)\n\s*job\?\.update\(\{ done: results\.size \}\)/)
    expect(resume).toContain('if (problems.length) job?.fail({ summary, details: problems })')
    expect(resume).toContain("t('update-restart.problem', { name: f.name, reason: reason(f) })")
    const skip = resume.indexOf('if (job && shellLayout.value.chrome.statusbar) return')
    expect(skip).toBeGreaterThan(-1)
    expect(resume.indexOf('notifyRestore.toast(')).toBeGreaterThan(skip)
    expect(resume).toContain('key: `update-restart:${workspacePath}`')
  })

  it('counts the backend-restart wave and keeps both of its toasts', () => {
    const body = fn('async function flushPtyLostResumes(')
    expect(body).toContain("progress.start({ label: i18n.global.t('progressIsland.job.backendRestart'), total: plan.resume.length })")
    expect(body).toContain('job?.update({ done: resumed + failed + leftToTwin.length })')
    expect(body).toContain("i18n.global.t('pane.terminal.session-resumed', { count: resumed }),\n      { type: 'success' }")
    expect(body).toContain("i18n.global.t('pane.terminal.session-resume-failed', { count: failed }),\n      { type: 'error', duration: 8000 }")
  })

  it('counts Rebuild all and keeps its busy toast', () => {
    const body = fn('async function rebuildPanesViaResume(')
    expect(body).toContain("progress.start({ label: i18n.global.t('progressIsland.job.rebuild'), total: ids.length })")
    expect(body).toContain('job.update({ done: index + 1 })')
    expect(body).toContain("'pane.terminal.rebuild-busy-skipped-batch'")
  })

  it('feeds skill syncs and the voice model download from App, and the Ollama pull from useAnalyzer', () => {
    expect(appSource).toContain('useProgressIslandFeeds(backend)')
    const analyzer = read('src/renderer/src/composables/useAnalyzer.ts')
    expect(analyzer).toContain("progressIsland.job.ollamaModel")
    expect(read('src/renderer/src/composables/usePluginInstallFlow.ts')).toContain("t('progressIsland.job.pluginInstall'")
  })

  it('moves the update download, backfill and pipeline items into the island', () => {
    const bar = appSource.slice(appSource.indexOf('class="statusbar"'), appSource.indexOf('<ProgressIslandStatusItem'))
    expect(bar).not.toContain('sb-pipeline')
    expect(bar).not.toContain('sb-backfill')
    expect(bar).not.toContain('updateState.percent')
    expect(bar).toContain("v-if=\"['available', 'downloaded', 'error'].includes(updateState.status)\"")
    // While downloading, the check-failure badge stays hidden as before.
    expect(bar).toContain("v-else-if=\"showUpdateCheckFailure && updateState.status !== 'downloading'\"")
    const feed = appSource.slice(appSource.indexOf('useStatusBarIslandJobs({'), appSource.indexOf('\n})\n', appSource.indexOf('useStatusBarIslandJobs({')))
    expect(feed).toContain('update: () => updateState.value')
    expect(feed).toContain('openUpdates: () => { void onUpdateBadgeClick() }')
    expect(feed).toContain('backfill: () => backfill')
    expect(feed).toContain('state: pipeline.state')
    expect(feed).toContain('totalStages: stagesApi.stages.value.length')
    expect(feed).toContain('pipelineDag.awaitingGate.value?.label')
  })
})

describe('progress island — strings', () => {
  const original = i18n.global.locale.value
  afterEach(() => {
    i18n.global.locale.value = original
  })
  const LOCALES = ['de-DE', 'en-US', 'es-ES', 'fr-FR', 'ja-JP', 'ko-KR', 'pt-BR', 'ru-RU', 'vi-VN', 'zh-CN', 'zh-TW'] as const
  const KEYS = [
    'heading', 'running', 'failedCount', 'view', 'dismiss', 'close',
    'job.updateRestart', 'job.backendRestart', 'job.rebuild', 'job.rebuildDone', 'job.rebuildFailed',
    'job.pluginInstall', 'job.pluginInstalled', 'job.pluginInstallFailed', 'job.skillUpload', 'job.skillDownload',
    'job.voiceModel', 'job.voiceModelDone', 'job.voiceModelFailed',
    'job.ollamaModel', 'job.ollamaModelDone', 'job.ollamaModelFailed',
    'job.appUpdate', 'job.appUpdateVersion',
  ].map((key) => `progressIsland.${key}`)
  const named = { count: 2, name: 'acme.tool', workspace: 'site', version: '1.2.3' }

  it('has every string in all 11 locales, translated', () => {
    const catalog = (locale: string): Record<string, unknown> =>
      JSON.parse(read(`src/renderer/src/i18n/locales/${locale}.json`)).progressIsland
    for (const locale of LOCALES) {
      expect(catalog(locale), locale).toBeTruthy()
      for (const key of KEYS) {
        i18n.global.locale.value = locale
        const text = i18n.global.t(key, named)
        expect(text, `${locale} ${key}`).not.toBe(key)
        if (locale !== 'en-US') {
          i18n.global.locale.value = 'en-US'
          expect(text, `${locale} ${key}`).not.toBe(i18n.global.t(key, named))
        }
      }
    }
  })

  it('picks the plural form by count', () => {
    i18n.global.locale.value = 'en-US'
    expect(i18n.global.t('progressIsland.job.rebuildDone', { count: 1 })).toBe('Rebuilt 1 pane')
    expect(i18n.global.t('progressIsland.job.rebuildDone', { count: 3 })).toBe('Rebuilt 3 panes')
  })
})
