// @vitest-environment happy-dom
import { afterEach, describe, expect, it } from 'vitest'
import { useGitAccounts } from '../useGitAccounts'

// Under a downgraded Linux keyring the Git accounts store keeps tokens with
// Chromium's basic_text obfuscation; the Settings pane must say so.

type Availability = { ok: boolean; available?: boolean; weakEncryption?: boolean; error?: string }

function install(availability: Availability): void {
  ;(window as unknown as { agentTeam: unknown }).agentTeam = {
    gitAccounts: {
      isAvailable: async () => availability,
      list: async () => ({ ok: true, accounts: [] }),
    },
  }
}

afterEach(() => {
  delete (window as unknown as { agentTeam?: unknown }).agentTeam
})

describe('useGitAccounts weak encryption', () => {
  it('reports weak encryption when the store saves with a downgraded keyring', async () => {
    install({ ok: true, available: true, weakEncryption: true })
    const api = useGitAccounts()
    await api.refresh()
    expect(api.available.value).toBe(true)
    expect(api.weakEncryption.value).toBe(true)
  })

  it.each<Availability>([
    { ok: true, available: true },
    { ok: true, available: true, weakEncryption: false },
    { ok: true, available: false, weakEncryption: true },
    { ok: false, error: 'boom', weakEncryption: true },
  ])('does not report it otherwise (%o)', async (availability) => {
    install(availability)
    const api = useGitAccounts()
    await api.refresh()
    expect(api.weakEncryption.value).toBe(false)
  })
})
