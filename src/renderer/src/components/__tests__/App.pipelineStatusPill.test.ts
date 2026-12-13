// @vitest-environment happy-dom
// The status bar's pipeline pill: a run of command nodes alone has no stage,
// so it shows steps, as the sidebar does. App.vue cannot be mounted here (see
// App.pipelineActions.test.ts): the pill's own element is lifted out of it.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import { compile } from 'vue'

const source = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
const start = source.indexOf('<span v-if="pipeline.state !== \'idle\'" class="sb-item sb-pipeline"')
const pill = source.slice(start, source.indexOf('</span>', start) + '</span>'.length)

function pillText(stages: number, steps?: { done: number; total: number }): string {
  expect(start).toBeGreaterThan(-1)
  i18n.global.locale.value = 'en-US'
  return mount({
    render: compile(pill),
    data: () => ({
      pipeline: { state: 'running', stageIndex: stages ? 1 : -1 },
      stagesApi: { stages: { value: Array.from({ length: stages }) } },
      pipelineView: steps ? { steps } : {},
    }),
  }, { global: { plugins: [i18n] } }).text()
}

describe('the status bar pipeline pill', () => {
  it('counts steps for a run without stages', () => {
    expect(pillText(0, { done: 2, total: 5 })).toBe(i18n.global.t('pipelineEditor.exec.progress', { done: 2, total: 5 }))
  })
  it('counts stages otherwise', () => {
    expect(pillText(3)).toBe(i18n.global.t('label.pipeline-pill-stage', { current: 2, total: 3 }))
  })
})
