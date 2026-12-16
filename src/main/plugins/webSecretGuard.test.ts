import { describe, expect, it } from 'vitest'
import { isSecretField, signInFields, snapshotFields } from './webSecretGuard'

describe('snapshotFields', () => {
  it('reads inputs and textareas with their attributes, values and frame', () => {
    const strings = ['INPUT', 'type', 'password', 'TEXTAREA', 'DIV', 'f1', 'autocomplete', 'username current-password', 'v1', 'v2']
    const fields = snapshotFields({
      strings,
      documents: [{
        frameId: 5,
        nodes: {
          nodeName: [0, 4, 3, 0],
          backendNodeId: [10, 11, 12, 13],
          attributes: [[1, 2], [], [], [6, 7]],
          inputValue: { index: [0, 3], value: [8, 9] },
        },
      }],
    })
    expect(fields).toEqual([
      { frameId: 'f1', documentUrl: '', backendNodeId: 10, nodeName: 'INPUT', attributes: { type: 'password' }, secret: true, value: 'v1' },
      { frameId: 'f1', documentUrl: '', backendNodeId: 12, nodeName: 'TEXTAREA', attributes: {}, secret: false, value: '' },
      { frameId: 'f1', documentUrl: '', backendNodeId: 13, nodeName: 'INPUT', attributes: { autocomplete: 'username current-password' }, secret: true, value: 'v2' },
    ])
  })

  it('reads nothing from a malformed snapshot', () => {
    expect(snapshotFields(null)).toEqual([])
    expect(snapshotFields({ documents: 'x', strings: [] })).toEqual([])
  })
})

describe('isSecretField', () => {
  it('matches password inputs and password autocomplete, case-insensitively', () => {
    expect(isSecretField('input', { type: ' PassWord ' })).toBe(true)
    expect(isSecretField('INPUT', { type: 'text', autocomplete: 'section-a New-Password' })).toBe(true)
    expect(isSecretField('INPUT', { type: 'text', autocomplete: 'username' })).toBe(false)
    expect(isSecretField('TEXTAREA', { type: 'password' })).toBe(false)
  })
})

describe('signInFields', () => {
  const field = (id: number, attributes: Record<string, string>, documentUrl = 'https://example.com/login', frameId = 'main') => ({
    frameId, documentUrl, backendNodeId: id, nodeName: 'INPUT', attributes, secret: attributes.type === 'password', value: '',
  })

  it('picks the sign-in password field and the user name field before it', () => {
    const fields = [
      field(1, { type: 'search' }),
      field(2, { type: 'email' }),
      field(3, { type: 'password', autocomplete: 'new-password' }),
      field(4, { type: 'text', autocomplete: 'username' }),
      field(5, { type: 'password', autocomplete: 'current-password' }),
    ]
    const picked = signInFields(fields, 'https://example.com')
    expect(picked?.password.backendNodeId).toBe(5)
    expect(picked?.username?.backendNodeId).toBe(4)
  })

  it('never uses a field of another origin, and has nothing without a password field', () => {
    const elsewhere = [field(1, { type: 'text' }, 'https://evil.example/'), field(2, { type: 'password' }, 'https://evil.example/')]
    expect(signInFields(elsewhere, 'https://example.com')).toBeNull()
    expect(signInFields([field(1, { type: 'text' })], 'https://example.com')).toBeNull()
    const mixed = [field(1, { type: 'text' }, 'https://evil.example/', 'frame-2'), field(2, { type: 'password' })]
    expect(signInFields(mixed, 'https://example.com')).toEqual({ username: null, password: mixed[1] })
  })

  it('skips disabled and read-only fields', () => {
    const fields = [field(1, { type: 'text' }), field(2, { type: 'password', disabled: '' }), field(3, { type: 'password' })]
    expect(signInFields(fields, 'https://example.com')?.password.backendNodeId).toBe(3)
  })
})
