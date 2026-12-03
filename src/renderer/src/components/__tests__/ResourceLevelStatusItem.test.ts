// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import ResourceLevelStatusItem from '../ResourceLevelStatusItem.vue'
import { formatBytes, parseResourceState } from '../../lib/resourceLevel'

let wrapper: VueWrapper | undefined
let saved: typeof i18n.global.locale.value
beforeEach(() => {
  saved = i18n.global.locale.value
  i18n.global.locale.value = 'en-US'
})
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  i18n.global.locale.value = saved
})

const GB = 1024 ** 3
const SAMPLE = {
  pressure: 'normal', total_bytes: 32 * GB, available_bytes: 16 * GB, swap_total_bytes: GB,
  swap_used_bytes: 200 * 1024 ** 2, compressed_bytes: 10 * GB, load1: 5.7, cpu_count: 10,
}

function fakeBackend(current: unknown) {
  const handlers = new Map<string, (payload: unknown) => void>()
  return {
    status: ref('connected'),
    send: vi.fn().mockResolvedValue({ ok: true, payload: current }),
    on: vi.fn((type: string, cb: (payload: unknown) => void) => {
      handlers.set(type, cb)
      return () => handlers.delete(type)
    }),
    emit: (type: string, payload: unknown) => handlers.get(type)?.(payload),
  }
}

async function render(backend: ReturnType<typeof fakeBackend>, compact = false) {
  wrapper = mount(ResourceLevelStatusItem, {
    props: { backend: backend as never, compact },
    global: { plugins: [i18n] },
  })
  await flushPromises()
  return wrapper
}

describe('ResourceLevelStatusItem', () => {
  it('shows the level from resource.current with the reading in its title', async () => {
    const backend = fakeBackend({ enabled: true, level: 'normal', since: 0, sample: SAMPLE })
    const w = await render(backend)
    expect(backend.send).toHaveBeenCalledWith('resource.current', {})
    const item = w.get('[data-testid="resource-level"]')
    expect(item.text()).toBe('Memory Normal')
    expect(item.attributes('title')).toBe('This computer: 16.0 GB of 32.0 GB available, 200 MB of swap used, load 5.7')
  })

  it('follows resource.level_changed and turns critical', async () => {
    const backend = fakeBackend({ enabled: true, level: 'normal', since: 0, sample: SAMPLE })
    const w = await render(backend)
    backend.emit('resource.level_changed', {
      enabled: true, level: 'critical', previous: 'normal', since: 1, sample: { ...SAMPLE, available_bytes: 71 * 1024 ** 2 },
    })
    await flushPromises()
    const item = w.get('[data-testid="resource-level"]')
    expect(item.classes()).toContain('sb-memlevel-critical')
    expect(item.text()).toBe('Memory Critical')
    expect(item.attributes('title')).toContain('71 MB of 32.0 GB')
  })

  it('is hidden while the monitor is off, and a click asks to open the resources popover', async () => {
    const backend = fakeBackend({ enabled: false, level: 'normal', since: 0, sample: null })
    const w = await render(backend)
    expect(w.find('[data-testid="resource-level"]').exists()).toBe(false)
    backend.emit('resource.level_changed', { enabled: true, level: 'warning', previous: 'normal', since: 2, sample: SAMPLE })
    await flushPromises()
    await w.get('[data-testid="resource-level"]').trigger('click')
    expect(w.emitted('open')).toHaveLength(1)
  })
})

describe('resourceLevel helpers', () => {
  it('parses only real states', () => {
    expect(parseResourceState(null)).toBeNull()
    expect(parseResourceState({ level: 'boom' })).toBeNull()
    expect(parseResourceState({ level: 'warning' })).toEqual({ enabled: true, level: 'warning', since: 0, sample: null })
  })

  it('formats bytes', () => {
    expect(formatBytes(null)).toBe('–')
    expect(formatBytes(71 * 1024 ** 2)).toBe('71 MB')
    expect(formatBytes(25 * GB)).toBe('25.0 GB')
  })

  it('shrinks a normal reading to its dot on a compact bar, keeping the label for assistive tech', async () => {
    const backend = fakeBackend({ enabled: true, level: 'normal', since: 0, sample: SAMPLE })
    const item = (await render(backend, true)).get('[data-testid="resource-level"]')
    expect(item.text()).toBe('')
    expect(item.find('.sb-memlevel-dot').exists()).toBe(true)
    expect(item.attributes('aria-label')).toBe('Memory: Normal')
    expect(item.attributes('title')).toContain('This computer:')
  })

  it.each(['warning', 'critical'])('keeps the words for %s on a compact bar', async (level) => {
    const backend = fakeBackend({ enabled: true, level, since: 0, sample: SAMPLE })
    const item = (await render(backend, true)).get('[data-testid="resource-level"]')
    expect(item.text()).toContain('Memory')
    expect(item.classes()).toContain(`sb-memlevel-${level}`)
  })
})
