// @vitest-environment happy-dom
// The recovery code card: shown in groups of four, kept by copy, download or
// print, and confirmed by typing its last four characters back — leniently,
// because people read 0 as O and 1 as I or L.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'

import { i18n } from '@navide/plugin-ui/foundation'
import RecoveryCodeCard from '../RecoveryCodeCard.vue'
import { normalizeRecoveryCode } from '../format'

/** A code-shaped value built here, never a literal that could be mistaken
 *  for a real one. Ends in "0A1B" so the lenient spellings can be tested. */
function fakeCode(): string {
  const alphabet = 'CDEFGHJKMNPQRSTUVWXYZ23456789'
  let out = ''
  for (let i = 0; i < 20; i++) out += alphabet[(i * 7 + 3) % alphabet.length]
  return out + ['0', 'A', '1', 'B'].join('')
}

let wrapper: VueWrapper | undefined
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  i18n.global.locale.value = 'en-US'
  vi.restoreAllMocks()
})

function mountCard(code = fakeCode()) {
  wrapper = mount(RecoveryCodeCard, { props: { code }, global: { plugins: [i18n] } })
  return wrapper
}

async function typeAndConfirm(value: string) {
  await wrapper!.find('#rc-last4').setValue(value)
  await wrapper!.find('[data-act="confirm"]').trigger('click')
}

describe('normalizeRecoveryCode', () => {
  it('ignores case, spaces and dashes, and reads O as 0 and I or L as 1', () => {
    expect(normalizeRecoveryCode(' oa-i b ')).toBe('0A1B')
    expect(normalizeRecoveryCode('0alb')).toBe('0A1B')
    expect(normalizeRecoveryCode('OA1B')).toBe('0A1B')
  })
})

describe('the recovery code card', () => {
  it('shows the code in groups of four', () => {
    const code = fakeCode()
    mountCard(code)
    const groups = wrapper!.findAll('[data-recovery-code] .rc-line').flatMap((l) => l.text().split(' '))
    expect(groups.every((g) => g.length === 4)).toBe(true)
    expect(groups.join('')).toBe(code)
  })

  it('accepts the exact last four characters', async () => {
    mountCard()
    await typeAndConfirm('0A1B')
    expect(wrapper!.emitted('confirm')).toEqual([['0A1B']])
  })

  for (const typed of ['0a1b', 'OA1B', 'oaib', '0ALB', '0a-1b', ' 0 a 1 b ']) {
    it(`accepts "${typed}" for the same four characters`, async () => {
      mountCard()
      await typeAndConfirm(typed)
      // Sent on normalized, so the backend compares like with like.
      expect(wrapper!.emitted('confirm')).toEqual([['0A1B']])
    })
  }

  it('refuses the wrong four, says so, and emits nothing', async () => {
    mountCard()
    await typeAndConfirm('ZZZZ')
    expect(wrapper!.emitted('confirm')).toBeUndefined()
    expect(wrapper!.find('[role="alert"]').text()).toBe(i18n.global.t('account.recovery.mismatch'))
    // Typing again clears the complaint.
    await wrapper!.find('#rc-last4').setValue('0A1')
    expect(wrapper!.find('[role="alert"]').exists()).toBe(false)
  })

  it('keeps confirm disabled until four characters are typed', async () => {
    mountCard()
    expect(wrapper!.find('[data-act="confirm"]').attributes('disabled')).toBeDefined()
    await wrapper!.find('#rc-last4').setValue('0A-1')
    expect(wrapper!.find('[data-act="confirm"]').attributes('disabled')).toBeDefined()
    await wrapper!.find('#rc-last4').setValue('0A1B')
    expect(wrapper!.find('[data-act="confirm"]').attributes('disabled')).toBeUndefined()
  })

  it('copies the grouped code', async () => {
    const writeText = vi.fn(() => Promise.resolve())
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    const code = fakeCode()
    mountCard(code)
    await wrapper!.find('[data-act="copy"]').trigger('click')
    const copied = (writeText.mock.calls[0] as unknown as [string])[0]
    expect(copied.replace(/\s+/g, '')).toBe(code)
  })

  it('downloads a text file', async () => {
    const created = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:x')
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    mountCard()
    await wrapper!.find('[data-act="download"]').trigger('click')
    expect(created).toHaveBeenCalledTimes(1)
    expect(click).toHaveBeenCalledTimes(1)
  })

  it('has a print button', () => {
    mountCard()
    expect(wrapper!.find('[data-act="print"]').text()).toBe(i18n.global.t('account.recovery.print'))
  })

  it('reads in Chinese', () => {
    i18n.global.locale.value = 'zh-TW'
    mountCard()
    expect(wrapper!.text()).toContain('保存新的復原碼')
    expect(wrapper!.text()).toContain('確認已保存')
  })
})
