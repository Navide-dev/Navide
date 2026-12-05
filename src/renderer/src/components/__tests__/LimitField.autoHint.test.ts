// @vitest-environment happy-dom
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'
import LimitField from '../LimitField.vue'

const base = { modelValue: -1, defaultNumber: 10, autoValue: -1, label: 'Limit', testid: 'f' }

describe('LimitField autoHint', () => {
  it('names what "auto" comes to when given', () => {
    const w = mount(LimitField, { props: { ...base, autoHint: '39' }, global: { plugins: [i18n] } })
    expect(w.get('option[value="auto"]').text()).toBe(i18n.global.t('limitField.auto-hint', { n: '39' }))
  })

  it('keeps the plain label without it', () => {
    const w = mount(LimitField, { props: base, global: { plugins: [i18n] } })
    expect(w.get('option[value="auto"]').text()).toBe(i18n.global.t('limitField.auto'))
  })
})
