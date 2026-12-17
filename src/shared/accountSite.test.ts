import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { ACCOUNT_SITE_HOST, ACCOUNT_SITE_ORIGIN, ORG_SITE_LABEL, ORG_SITE_URL } from './accountSite'
import { DEVELOPER_CONSOLE_ORIGIN, DEVELOPERS_URL } from './marketplaceDeveloper'
import { ORG_SITE_DEFAULT } from '../main/orgHandoff'

const LOCALES = join(__dirname, '../renderer/src/i18n/locales')
const SITE_KEYS = [
  ['settings', 'cloud', 'org', 'manage'],
  ['settings', 'cloud', 'org', 'not-exposed'],
  ['settings', 'cloud', 'org', 'revoked-body'],
  ['settings', 'cloud', 'org', 'repair-hint'],
  ['settings', 'cloud', 'org', 'reshare-hint'],
  ['settings', 'p2p', 'pair', 'failed-remote-pairing-refused'],
  ['marketplace-developer', 'entry', 'console'],
]

describe('the account site address', () => {
  it('is built from one host for the developer console and the organisation site', () => {
    expect(ACCOUNT_SITE_ORIGIN).toBe(`https://${ACCOUNT_SITE_HOST}`)
    expect(DEVELOPER_CONSOLE_ORIGIN).toBe(ACCOUNT_SITE_ORIGIN)
    expect(DEVELOPERS_URL).toBe(`${ACCOUNT_SITE_ORIGIN}/developer`)
    expect(ORG_SITE_URL).toBe(`${ACCOUNT_SITE_ORIGIN}/teams`)
    expect(ORG_SITE_LABEL).toBe(`${ACCOUNT_SITE_HOST}/teams`)
    expect(ORG_SITE_DEFAULT).toBe(ORG_SITE_URL)
  })

  it('is never written into the copy: every language takes it as {site}', () => {
    const files = readdirSync(LOCALES).filter((name) => name.endsWith('.json'))
    expect(files).toHaveLength(11)
    for (const file of files) {
      const messages = JSON.parse(readFileSync(join(LOCALES, file), 'utf-8'))
      for (const path of SITE_KEYS) {
        const text = path.reduce((node, key) => node?.[key], messages) as unknown
        expect(typeof text, `${file} ${path.join('.')}`).toBe('string')
        expect(text, `${file} ${path.join('.')}`).toContain('{site}')
        expect(text, `${file} ${path.join('.')}`).not.toMatch(/teams\.navide\.dev|developers\.navide\.dev/)
      }
    }
  })
})
