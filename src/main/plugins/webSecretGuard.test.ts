import { describe, expect, it } from 'vitest'
import { SECRET_MASK, clearSecretFields, isSecretField, redactSecrets, signInFields, snapshotFields } from './webSecretGuard'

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

describe('redactSecrets', () => {
  // Fake values built at run time: nothing here is a real secret.
  const long = ['pw', Math.random().toString(36).slice(2, 10)].join('-')

  it('masks a secret wherever it appears, keys included, and a short one only as a whole string', () => {
    const value = { a: `before ${long} after`, list: [long, 'ab', 'xaby'], [long]: 1, n: 3, nil: null }
    expect(redactSecrets(value, [long, 'ab'])).toEqual({
      a: `before ${SECRET_MASK} after`, list: [SECRET_MASK, SECRET_MASK, 'xaby'], [SECRET_MASK]: 1, n: 3, nil: null,
    })
  })

  it('returns the value untouched with no secrets, and escapes regex characters', () => {
    const value = { a: 'x' }
    expect(redactSecrets(value, [])).toBe(value)
    expect(redactSecrets('a.b*c+d and axbbc', ['.b*c+'])).toBe(`a${SECRET_MASK}d and axbbc`)
  })
})

describe('clearSecretFields', () => {
  it('empties only password fields holding a value, one isolated world per frame', async () => {
    const calls: Array<{ method: string; params?: Record<string, unknown> }> = []
    const send = async (method: string, params?: Record<string, unknown>) => {
      calls.push({ method, ...(params === undefined ? {} : { params }) })
      if (method === 'Page.createIsolatedWorld') return { executionContextId: 4 }
      if (method === 'DOM.resolveNode') return { object: { objectId: `o-${String(params?.backendNodeId)}` } }
      return {}
    }
    const base = { frameId: 'f', documentUrl: '', nodeName: 'INPUT', attributes: {} }
    const cleared = await clearSecretFields(send, [
      { ...base, backendNodeId: 1, secret: true, value: 'typed' },
      { ...base, backendNodeId: 2, secret: true, value: '' },
      { ...base, backendNodeId: 3, secret: false, value: 'alice' },
      { ...base, backendNodeId: 4, secret: true, value: 'again' },
    ])
    expect(cleared).toBe(2)
    expect(calls.filter(call => call.method === 'Page.createIsolatedWorld')).toHaveLength(1)
    expect(calls.filter(call => call.method === 'Runtime.callFunctionOn').map(call => call.params?.objectId)).toEqual(['o-1', 'o-4'])
    expect(calls.filter(call => call.method === 'Runtime.releaseObject')).toHaveLength(2)
  })
})
