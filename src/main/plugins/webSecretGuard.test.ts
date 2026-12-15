import { describe, expect, it } from 'vitest'
import { redactSecrets, SECRET_FIELD_SELECTOR, SECRET_MASK } from './webSecretGuard'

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
