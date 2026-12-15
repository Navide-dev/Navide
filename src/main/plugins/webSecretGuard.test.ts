import { describe, expect, it } from 'vitest'
import { isSecretField, redactSecrets, SECRET_FIELD_SELECTOR, SECRET_MASK, snapshotFields } from './webSecretGuard'

describe('redactSecrets', () => {
  it('replaces each secret inside strings, deep through arrays, objects and keys', () => {
    const secret = ['pa', 'ss', 'word-1'].join('')
    const out = redactSecrets({ a: [`x${secret}y`, { [secret]: secret }], n: 3, b: true, z: null }, [secret])
    expect(out).toEqual({ a: [`x${SECRET_MASK}y`, { [SECRET_MASK]: SECRET_MASK }], n: 3, b: true, z: null })
  })

  it('replaces a short secret only where it is the whole string', () => {
    expect(redactSecrets(['ab', 'cab', 'about'], ['ab'])).toEqual([SECRET_MASK, 'cab', 'about'])
  })

  it('treats regular expression characters literally and prefers the longest secret', () => {
    expect(redactSecrets('a.*b and a.*bc', ['a.*b', 'a.*bc'])).toBe(`${SECRET_MASK} and ${SECRET_MASK}`)
  })

  it('returns the value untouched without secrets', () => {
    const value = { a: 'b' }
    expect(redactSecrets(value, [])).toBe(value)
  })
})

describe('SECRET_FIELD_SELECTOR', () => {
  it('covers password inputs and fields the page marks as passwords', () => {
    expect(SECRET_FIELD_SELECTOR).toContain('input[type="password" i]')
    expect(SECRET_FIELD_SELECTOR).toContain('current-password')
    expect(SECRET_FIELD_SELECTOR).toContain('new-password')
  })
})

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
      { frameId: 'f1', backendNodeId: 10, secret: true, value: 'v1' },
      { frameId: 'f1', backendNodeId: 12, secret: false, value: '' },
      { frameId: 'f1', backendNodeId: 13, secret: true, value: 'v2' },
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
