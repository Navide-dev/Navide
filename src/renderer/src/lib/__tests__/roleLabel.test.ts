import { describe, it, expect } from 'vitest'
import { roleDisplayLabel } from '../roleLabel'

const t = (key: string): string => `t:${key}`

describe('roleDisplayLabel', () => {
  it('translates a seeded role whose label is untouched', () => {
    expect(roleDisplayLabel({ key: 'pm', label: 'Product Manager' }, t)).toBe('t:settings.roles.default-label.pm')
  })

  it('keeps a label the user edited, and any custom role, as written', () => {
    expect(roleDisplayLabel({ key: 'pm', label: 'PM Lead' }, t)).toBe('PM Lead')
    expect(roleDisplayLabel({ key: 'designer', label: 'Designer' }, t)).toBe('Designer')
  })
})
