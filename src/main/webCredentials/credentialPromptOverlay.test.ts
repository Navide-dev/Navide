import { describe, expect, it, vi } from 'vitest'

vi.mock('electron', () => ({ ipcMain: { on: vi.fn(), off: vi.fn() }, WebContentsView: class {} }))

const { parseSubmission } = await import('./credentialPromptOverlay')

describe('parseSubmission', () => {
  const password = ['p', Math.random().toString(36).slice(2)].join('')

  it('takes a user name, a password, the save choice and the risk level', () => {
    expect(parseSubmission({ username: 'u', password, save: true, risk: 'high' }, true)).toEqual({ username: 'u', password, save: true, risk: 'high' })
    expect(parseSubmission({ username: '', password, save: false, risk: 'normal' }, true)).toEqual({ username: '', password, save: false, risk: 'normal' })
  })

  it('takes a missing risk level as normal, and refuses one it does not know', () => {
    expect(parseSubmission({ username: 'u', password, save: true }, true)).toEqual({ username: 'u', password, save: true, risk: 'normal' })
    expect(parseSubmission({ username: 'u', password, save: true, risk: 'low' }, true)).toBeNull()
    expect(parseSubmission({ username: 'u', password, save: true, risk: 1 }, true)).toBeNull()
  })

  it('never saves when this computer has no safe store', () => {
    expect(parseSubmission({ username: 'u', password, save: true }, false)).toEqual({ username: 'u', password, save: false, risk: 'normal' })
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
