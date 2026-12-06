import { describe, it, expect } from 'vitest'
import { checkName } from '../nameCheck'

describe('checkName', () => {
  it('rejects a blank name, spaces included', () => {
    expect(checkName('', { taken: [] })).toBe('empty')
    expect(checkName('   ', { taken: [] })).toBe('empty')
  })

  it('rejects a name another entry already uses, after trimming', () => {
    expect(checkName(' 行銷指揮 ', { taken: ['行銷指揮', 'Claude'] })).toBe('taken')
    expect(checkName('claude', { taken: ['Claude'] })).toBeNull()
    expect(checkName('claude', { taken: ['Claude'], ignoreCase: true })).toBe('taken')
  })

  it('rejects slashes only where asked', () => {
    expect(checkName('a/b', { taken: [], noSeparators: true })).toBe('separator')
    expect(checkName('a\\b', { taken: [], noSeparators: true })).toBe('separator')
    expect(checkName('a/b', { taken: [] })).toBeNull()
  })

  it('accepts a free name', () => {
    expect(checkName('後端-訂單', { taken: ['後端'] })).toBeNull()
  })
})
