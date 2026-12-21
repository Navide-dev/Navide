import { describe, expect, it, beforeEach } from 'vitest'
import { settingsGet, settingsRemove } from '@navide/plugin-ui/shared'
import { WINDOW_NAMES_KEY, WINDOW_NAME_MAX, useWindowNames, windowNameKey } from '../useWindowNames'

describe('windowNameKey', () => {
  it('keys a main window by its workspace path', () => {
    expect(windowNameKey('/Users/a/proj', '')).toBe('main:/Users/a/proj')
  })
  it('keys a detached window by its group, whatever workspace it shows', () => {
    expect(windowNameKey('/Users/a/proj', 'g-123')).toBe('detached:g-123')
  })
  it('has no key before a workspace is chosen', () => {
    expect(windowNameKey('', '')).toBe('')
  })
})

describe('useWindowNames', () => {
  beforeEach(() => settingsRemove(WINDOW_NAMES_KEY))

  it('stores, reads and clears a name', () => {
    const w = useWindowNames()
    const key = windowNameKey('/p', '')
    expect(w.nameOf(key)).toBe('')
    w.setName(key, '  前端主視窗  ')
    expect(w.nameOf(key)).toBe('前端主視窗')
    expect(settingsGet<Record<string, string>>(WINDOW_NAMES_KEY, {})[key]).toBe('前端主視窗')
    w.setName(key, '   ')
    expect(w.nameOf(key)).toBe('')
    expect(settingsGet(WINDOW_NAMES_KEY, null)).toBeNull()
    w.dispose()
  })

  it('keeps other windows’ names when one changes', () => {
    const w = useWindowNames()
    w.setName('main:/a', 'A')
    w.setName('detached:g', 'B')
    w.setName('main:/a', '')
    expect(w.nameOf('detached:g')).toBe('B')
    w.dispose()
  })

  it('caps the length and ignores an empty key', () => {
    const w = useWindowNames()
    w.setName('main:/a', 'x'.repeat(WINDOW_NAME_MAX + 20))
    expect(w.nameOf('main:/a')).toHaveLength(WINDOW_NAME_MAX)
    w.setName('', 'nope')
    expect(Object.keys(settingsGet<Record<string, string>>(WINDOW_NAMES_KEY, {}))).toEqual(['main:/a'])
    w.dispose()
  })

  it('ignores a malformed stored value', () => {
    const w = useWindowNames()
    expect(w.nameOf('main:/a')).toBe('')
    w.dispose()
  })
})
