// @vitest-environment happy-dom
// Settings → General → Pipelines: four ceilings the backend keeps; each field
// writes only its own key, "no limit" sends null, and the editor's checks
// follow what was saved.
import { afterEach, describe, expect, it } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

import { i18n } from '@navide/plugin-ui/foundation'

import PipelineLimitsSection from '../PipelineLimitsSection.vue'
import { applyPipelineLimits, DEFAULT_LIMITS, LIMITS } from '../../../lib/pipelineGraph'
import { createMockBackend } from '../../../composables/__tests__/mockBackend'

const DEFAULTS = { max_loops: 100, max_tries: 20, max_retry_wait_ms: 1_800_000, max_subpipeline_depth: 5 }

async function mountSection(settings: Record<string, number | null> = DEFAULTS) {
  const mock = createMockBackend()
  mock.setResponse('pipeline.limits.get', { ok: true, settings })
  const w = mount(PipelineLimitsSection, { props: { backend: mock.backend }, global: { plugins: [i18n] } })
  await flushPromises()
  return { w, mock }
}

afterEach(() => applyPipelineLimits(DEFAULT_LIMITS))

describe('Settings → Pipelines limits', () => {
  it('shows the defaults, the wait in minutes', async () => {
    const { w } = await mountSection()
    expect((w.get('[data-testid="pipeline-max-loops-value"]').element as HTMLInputElement).value).toBe('100')
    expect((w.get('[data-testid="pipeline-max-tries-value"]').element as HTMLInputElement).value).toBe('20')
    expect((w.get('[data-testid="pipeline-max-depth-value"]').element as HTMLInputElement).value).toBe('5')
    expect((w.get('[data-testid="pipeline-max-wait-value"]').element as HTMLInputElement).value).toBe('30')
  })

  it('writes only the field that changed, and the editor follows it', async () => {
    const { w, mock } = await mountSection()
    mock.setResponse('pipeline.limits.set', { ok: true, settings: { ...DEFAULTS, max_retry_wait_ms: 3_600_000 } })
    await w.get('[data-testid="pipeline-max-wait-value"]').setValue('60')
    await flushPromises()
    expect(mock.sent.at(-1)).toMatchObject({ type: 'pipeline.limits.set', payload: { settings: { max_retry_wait_ms: 3_600_000 } } })
    expect(LIMITS.max_retry_wait_ms).toBe(3_600_000)
  })

  it('"no limit" sends null and hides the number; unticking goes back to the default', async () => {
    const { w, mock } = await mountSection()
    mock.setResponse('pipeline.limits.set', { ok: true, settings: { ...DEFAULTS, max_loops: null } })
    await w.get('[data-testid="pipeline-max-loops-no-cap"]').setValue(true)
    await flushPromises()
    expect(mock.sent.at(-1)?.payload).toEqual({ settings: { max_loops: null } })
    expect(w.find('[data-testid="pipeline-max-loops-value"]').exists()).toBe(false)
    expect(LIMITS.max_loops).toBeNull()
    mock.setResponse('pipeline.limits.set', { ok: true, settings: DEFAULTS })
    await w.get('[data-testid="pipeline-max-loops-no-cap"]').setValue(false)
    await flushPromises()
    expect(mock.sent.at(-1)?.payload).toEqual({ settings: { max_loops: 100 } })
  })

  it('does not send a value under one', async () => {
    const { w, mock } = await mountSection()
    const before = mock.sent.length
    await w.get('[data-testid="pipeline-max-tries-value"]').setValue('0')
    await flushPromises()
    expect(mock.sent.length).toBe(before)
  })
})
