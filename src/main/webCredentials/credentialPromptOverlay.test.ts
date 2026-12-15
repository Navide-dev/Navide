import { describe, expect, it, vi } from 'vitest'

vi.mock('electron', () => ({ ipcMain: { on: vi.fn(), off: vi.fn() }, WebContentsView: class {} }))

const { parseSubmission } = await import('./credentialPromptOverlay')

describe('parseSubmission', () => {
  const password = ['p', Math.random().toString(36).slice(2)].join('')

  it('takes a user name, a password and the save choice', () => {
    expect(parseSubmission({ username: 'u', password, save: true }, true)).toEqual({ username: 'u', password, save: true })
    expect(parseSubmission({ username: '', password, save: false }, true)).toEqual({ username: '', password, save: false })
  })

  it('never saves when this computer has no safe store', () => {
    expect(parseSubmission({ username: 'u', password, save: true }, false)).toEqual({ username: 'u', password, save: false })
  })

  it('refuses an empty password, an oversized field or a malformed value', () => {
    expect(parseSubmission({ username: 'u', password: '', save: true }, true)).toBeNull()
    expect(parseSubmission({ username: 'u', password: 'x'.repeat(1025), save: true }, true)).toBeNull()
    expect(parseSubmission({ username: 'u'.repeat(1025), password, save: true }, true)).toBeNull()
    expect(parseSubmission({ username: 'u', password }, true)).toBeNull()
    expect(parseSubmission(null, true)).toBeNull()
    expect(parseSubmission('x', true)).toBeNull()
  })
})
