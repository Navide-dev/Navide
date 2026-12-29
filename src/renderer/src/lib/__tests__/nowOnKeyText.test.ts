import { readFileSync, readdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// The notice for a pane that went back to following and runs on an API key.
const dir = resolve(process.cwd(), 'src/renderer/src/i18n/locales')
const text = (file: string): string => JSON.parse(readFileSync(resolve(dir, file), 'utf8'))['account-follow']['now-on-key']

describe('account-follow.now-on-key', () => {
  it('says which key it is, in every language', () => {
    const files = readdirSync(dir).filter((file) => file.endsWith('.json'))
    expect(files).toHaveLength(11)
    for (const file of files) expect(text(file), file).toContain('{name}')
  })

  it('says that it charges', () => {
    expect(text('zh-TW.json')).toBe('已改用 API 金鑰「{name}」繼續，會依用量計費。')
    expect(text('en-US.json')).toBe('Now continuing on the API key "{name}", billed by usage.')
  })
})
