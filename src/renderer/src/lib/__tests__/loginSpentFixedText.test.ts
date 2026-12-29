import { readFileSync, readdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// The notice for a pane the user made follow while the login has no quota.
const dir = resolve(process.cwd(), 'src/renderer/src/i18n/locales')

describe('account-follow.login-spent-fixed', () => {
  const fixed = (file: string): string => JSON.parse(readFileSync(resolve(dir, file), 'utf8'))['account-follow']['login-spent-fixed']

  it('names the account and the switch to turn on in every language', () => {
    for (const file of readdirSync(dir).filter((f) => f.endsWith('.json'))) {
      expect(fixed(file), file).toContain('{name}')
      // Filled in with the switch's own label (account-follow.follow-switch-label).
      expect(fixed(file), file).toContain('{switch}')
    }
    expect(fixed('zh-TW.json')).toBe('登入帳號的額度已用完，分格先固定在「{name}」。登入帳號的額度回來後，請再開啟「{switch}」。')
    expect(fixed('en-US.json')).toBe('The login is out of quota, so for now the pane is fixed to "{name}". Once the login has quota again, turn on "{switch}" again.')
  })
})
