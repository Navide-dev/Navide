// @vitest-environment happy-dom
// Plain text in the Formatted view: a file path shows as a chip, the same as
// in a reply, and still carries the whole path for RichOutputView to open.
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import RichLinkText from '../RichLinkText.vue'

describe('RichLinkText', () => {
  it('shows a path as a chip with its icon and name', () => {
    const w = mount(RichLinkText, { props: { text: 'Read /Users/a/src/b.ts' }, global: { plugins: [i18n] } })
    const chip = w.find('.rich-path')
    expect(chip.classes()).toContain('rich-path-chip')
    expect(chip.attributes('data-path')).toBe('/Users/a/src/b.ts')
    expect(chip.attributes('data-type')).toBe('code')
    expect(chip.attributes('title')).toBe(`/Users/a/src/b.ts\n${i18n.global.t('pane.rich.open-path')}`)
    expect(chip.find('.rich-path-icon').attributes('aria-hidden')).toBe('true')
    expect(chip.find('.rich-path-name').text()).toBe('b.ts')
    expect(chip.text()).toBe('b.ts')
  })

  it('shows a folder with the folder icon', () => {
    const w = mount(RichLinkText, { props: { text: 'cd src/renderer/' }, global: { plugins: [i18n] } })
    expect(w.find('.rich-path').attributes('data-type')).toBe('folder')
    expect(w.find('.rich-path-name').text()).toBe('renderer')
  })
})
