// 12-04 Windows report (~25 panes, CPU pinned): inject.silent-wait showed up 25
// times among the "errors" although it only says a message is still on its way
// and is never resent. It is a breadcrumb, not a fault.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

describe('inject.silent-wait', () => {
  it('is recorded at info level, not as a warning', () => {
    const at = appSource.indexOf("code: 'inject.silent-wait'")
    expect(at).toBeGreaterThan(-1)
    const entry = appSource.slice(appSource.lastIndexOf('recordDiagnostic({', at), at)
    expect(entry).toContain("level: 'info'")
  })

  it('still waits rather than resending', () => {
    const at = appSource.indexOf("code: 'inject.silent-wait'")
    expect(appSource.slice(at, at + 200)).toContain('waiting, not resending')
  })
})
