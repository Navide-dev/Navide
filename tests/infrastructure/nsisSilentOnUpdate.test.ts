import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'

// The installer an older app launches non-silently for an update must still
// finish without a page: build/installer.nsh turns an --updated run silent.
describe('build/installer.nsh', () => {
  const nsh = readFileSync(join(__dirname, '..', '..', 'build', 'installer.nsh'), 'utf8')
  const init = nsh.slice(nsh.indexOf('!macro customInit'), nsh.indexOf('!macroend', nsh.indexOf('!macro customInit')))

  it('runs an update silently from customInit', () => {
    expect(nsh).toContain('!macro customInit')
    expect(init).toMatch(/\$\{if\} \$\{isUpdated\}\s+SetSilent silent\s+\$\{endIf\}/)
  })

  it('leaves a hand-started install interactive', () => {
    expect(init.match(/SetSilent/g)).toHaveLength(1)
  })
})
