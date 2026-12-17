// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { nextTick } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
import ProgressIslandStatusItem from '../ProgressIslandStatusItem.vue'
import { PROGRESS_FINISH_LINGER_MS, progress as island, useProgressIsland, type ProgressJob } from '../../composables/useProgressIsland'

let wrapper: VueWrapper | undefined
let saved: typeof i18n.global.locale.value

// The island's list is module state: every job a test starts is ended and
// dismissed after it.
const started: ProgressJob[] = []
const progress = {
  start: (options: Parameters<typeof island.start>[0]): ProgressJob => {
    const job = island.start(options)
    started.push(job)
    return job
  },
}

async function render(open = false) {
  wrapper = mount(ProgressIslandStatusItem, { props: { open }, global: { plugins: [i18n], directives: { truncate: {} } } })
  return { progress, PROGRESS_FINISH_LINGER_MS }
}

beforeEach(() => {
  saved = i18n.global.locale.value
  i18n.global.locale.value = 'en-US'
  vi.useFakeTimers()
})
afterEach(() => {
  const { dismiss } = useProgressIsland()
  for (const job of started.splice(0)) {
    job.finish()
    dismiss(job.id)
  }
  wrapper?.unmount()
  wrapper = undefined
  i18n.global.locale.value = saved
  vi.useRealTimers()
})

describe('ProgressIslandStatusItem', () => {
  it('takes no room while no job is listed', async () => {
    await render()
    expect(wrapper!.find('.nv-sbi').exists()).toBe(false)
    expect(wrapper!.find('.nv-sbi-line').exists()).toBe(false)
  })

  it('shows one job with its label, count and the top line at its progress', async () => {
    const { progress } = await render()
    const job = progress.start({ label: 'Reopening panes', total: 8 })
    job.update({ done: 3 })
    await nextTick()
    expect(wrapper!.find('.nv-sbi-text').text()).toBe('Reopening panes')
    expect(wrapper!.find('.nv-sbi-count').text()).toBe('3/8')
    expect(wrapper!.find('.nv-sbi-line').attributes('style')).toContain('width: 38%')
  })

  it('spins for a job with no total, and the line runs without a width', async () => {
    const { progress } = await render()
    progress.start({ label: 'Installing acme.tool' })
    await nextTick()
    expect(wrapper!.find('.nv-sbi-spin').exists()).toBe(true)
    expect(wrapper!.find('.nv-sbi-count').exists()).toBe(false)
    expect(wrapper!.find('.nv-sbi-line').classes()).toContain('nv-sbi-line--unknown')
  })

  it('shows a percentage for a byte transfer', async () => {
    const { progress } = await render()
    progress.start({ label: 'Downloading the voice model', total: 200, percent: true }).update({ done: 75 })
    await nextTick()
    expect(wrapper!.find('.nv-sbi-count').text()).toBe('37%')
  })

  it('shows several jobs as their count, the line at their average', async () => {
    const { progress } = await render()
    progress.start({ label: 'A', total: 4 }).update({ done: 2 })
    progress.start({ label: 'B', total: 4 }).update({ done: 4 })
    progress.start({ label: 'C' })
    await nextTick()
    expect(wrapper!.find('.nv-sbi-text').text()).toBe('3 in progress')
    expect(wrapper!.find('.nv-sbi-line').attributes('style')).toContain('width: 75%')
  })

  it('shows a finished job’s summary briefly, then hides', async () => {
    const { progress, PROGRESS_FINISH_LINGER_MS } = await render()
    progress.start({ label: 'Reopening panes', total: 2 }).finish({ summary: '2/2 panes back' })
    await nextTick()
    expect(wrapper!.find('.nv-sbi').classes()).toContain('nv-sbi--done')
    expect(wrapper!.find('.nv-sbi-text').text()).toBe('2/2 panes back')
    expect(wrapper!.find('.nv-sbi-line').exists()).toBe(false)
    vi.advanceTimersByTime(PROGRESS_FINISH_LINGER_MS)
    await nextTick()
    expect(wrapper!.find('.nv-sbi').exists()).toBe(false)
  })

  it('keeps a failed job with View, lists its reasons in the popover and dismisses it there', async () => {
    const { progress } = await render(true)
    progress.start({ label: 'Reopening panes', total: 2 })
      .fail({ summary: '1/2 panes back', details: ['claude: needs opening by hand'] })
    await nextTick()
    vi.advanceTimersByTime(60_000)
    await nextTick()
    expect(wrapper!.find('.nv-sbi').classes()).toContain('nv-sbi--failed')
    expect(wrapper!.find('.nv-sbi-view').text()).toContain('View')
    expect(wrapper!.find('.nv-sbp-pop').text()).toContain('1/2 panes back')
    expect(wrapper!.find('.nv-sbp-details').text()).toContain('claude: needs opening by hand')
    await wrapper!.find('[data-act="dismiss"]').trigger('click')
    expect(wrapper!.find('.nv-sbi').exists()).toBe(false)
    expect(wrapper!.emitted('close')).toBeTruthy()
  })

  it('toggles from the chip and closes from ✕', async () => {
    const { progress } = await render(true)
    progress.start({ label: 'A', total: 2 })
    await nextTick()
    await wrapper!.find('.nv-sbi').trigger('click')
    expect(wrapper!.emitted('toggle')).toHaveLength(1)
    await wrapper!.find('[data-act="close"]').trigger('click')
    expect(wrapper!.emitted('close')).toHaveLength(1)
  })

  it('offers a job’s action on its popover row, closing the popover as it runs', async () => {
    const { progress } = await render(true)
    const run = vi.fn()
    progress.start({ label: 'Downloading update', total: 100, percent: true, action: { label: 'View', run } })
    progress.start({ label: 'Plain' })
    await nextTick()
    const buttons = wrapper!.findAll('[data-act="action"]')
    expect(buttons).toHaveLength(1)
    expect(buttons[0].text()).toBe('View')
    await buttons[0].trigger('click')
    expect(run).toHaveBeenCalledTimes(1)
    expect(wrapper!.emitted('close')).toHaveLength(1)
  })

  it('keeps a sticky finished job with its summary and lets it be dismissed in the popover', async () => {
    const { progress, PROGRESS_FINISH_LINGER_MS } = await render(true)
    progress.start({ label: 'Run' }).finish({ summary: 'completed', sticky: true })
    progress.start({ label: 'Brief' }).finish({ summary: 'done briefly' })
    await nextTick()
    expect(wrapper!.findAll('[data-act="dismiss"]')).toHaveLength(1)
    vi.advanceTimersByTime(PROGRESS_FINISH_LINGER_MS * 10)
    await nextTick()
    expect(wrapper!.find('.nv-sbi').classes()).toContain('nv-sbi--done')
    expect(wrapper!.find('.nv-sbi-text').text()).toBe('completed')
    await wrapper!.find('[data-act="dismiss"]').trigger('click')
    expect(wrapper!.find('.nv-sbi').exists()).toBe(false)
  })

  it('shows a job’s hint on hover: on its row, and on the chip while it runs alone', async () => {
    const { progress } = await render(true)
    progress.start({ label: 'Tidying', hint: 'Backfilling in the background' })
    await nextTick()
    expect(wrapper!.find('.nv-sbi').attributes('title')).toBe('Backfilling in the background')
    expect(wrapper!.find('.nv-sbp-label').attributes('title')).toBe('Backfilling in the background')
    progress.start({ label: 'Other' })
    await nextTick()
    expect(wrapper!.find('.nv-sbi').attributes('title')).toBeUndefined()
  })
})
