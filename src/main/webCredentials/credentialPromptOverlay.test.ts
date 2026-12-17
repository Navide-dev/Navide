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

  it('takes the site typed in the add dialog as its https origin', () => {
    expect(parseSubmission({ origin: 'https://example.com/login', username: 'u', password, save: true, risk: 'high' }, true, 'add'))
      .toEqual({ origin: 'https://example.com', username: 'u', password, save: true, risk: 'high' })
  })

  it('refuses a site in the add dialog that is not https, and an empty password', () => {
    for (const origin of ['http://example.com', 'https://user:pw@example.com', 'example.com', '', 1, undefined]) {
      expect(parseSubmission({ origin, username: 'u', password, save: true, risk: 'normal' }, true, 'add')).toBeNull()
    }
    expect(parseSubmission({ origin: 'https://example.com', username: 'u', password: '', save: true }, true, 'add')).toBeNull()
  })

  it('takes an empty password in the edit dialog as keep, and ignores a user name or site', () => {
    expect(parseSubmission({ origin: 'https://evil.example', username: 'x', password: '', save: true, risk: 'high' }, true, 'edit'))
      .toEqual({ username: '', password: '', save: true, risk: 'high' })
    expect(parseSubmission({ username: '', password, save: true, risk: 'normal' }, true, 'edit'))
      .toEqual({ username: '', password, save: true, risk: 'normal' })
    expect(parseSubmission({ username: '', password: 'x'.repeat(1025), save: true }, true, 'edit')).toBeNull()
    expect(parseSubmission({ username: '', password, save: true, risk: 'low' }, true, 'edit')).toBeNull()
  })
})
