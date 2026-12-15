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
    expect(init).toMatch(/^\s*\$\{if\} \$\{isUpdated\}/m)
    expect(init).toMatch(/\$\{endIf\}\s+SetSilent silent\s+\$\{endIf\}\s*$/)
  })

  // A per-machine update elevates before the app's files are touched, and a
  // cancelled or timed-out UAC prompt (1223) brings the installed app back.
  it('elevates an unelevated per-machine update and relaunches the old app when that fails', () => {
    const elevate = init.slice(init.indexOf('$hasPerMachineInstallation'), init.indexOf('SetSilent'))
    expect(elevate).toMatch(/^\$hasPerMachineInstallation == "1"\s+\$\{andIfNot\} \$\{UAC_IsAdmin\}/)
    expect(elevate).toContain('!insertmacro UAC_RunElevated')
    expect(elevate).toMatch(/\$\{if\} \$0 == 0\s+\$\{andIf\} \$1 == 1\s+Quit\s+\$\{endIf\}/)
    expect(elevate).toMatch(
      /ReadRegStr \$INSTDIR HKLM "\$\{INSTALL_REGISTRY_KEY\}" InstallLocation\s+ExecShell "open" "\$INSTDIR\\\$\{APP_EXECUTABLE_FILENAME\}"\s+Quit\s+\$\{endIf\}\s*$/
    )
  })

  it('leaves a hand-started install interactive', () => {
    expect(init.match(/SetSilent/g)).toHaveLength(1)
  })
})
