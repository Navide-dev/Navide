// @vitest-environment happy-dom
import { afterEach, describe, expect, it } from 'vitest'
import { createApp, nextTick, type App } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
import GitAccountsPane from '../GitAccountsPane.vue'
import { useGitAccounts } from '../../composables/useGitAccounts'

const settle = async () => { for (let i = 0; i < 5; i += 1) await nextTick() }

describe('GitAccountsPane: how the tokens are kept', () => {
  let app: App | null = null
  let host: HTMLElement | null = null

  afterEach(() => {
    app?.unmount()
    host?.remove()
    Reflect.deleteProperty(window, 'agentTeam')
  })

  async function open(weakEncryption: boolean, available = true): Promise<string> {
    Object.assign(window, { agentTeam: { gitAccounts: {
      isAvailable: async () => ({ ok: true, available, weakEncryption }),
      list: async () => ({ ok: true, accounts: [] }),
    } } })
    const api = useGitAccounts()
    await api.refresh()
    host = document.body.appendChild(document.createElement('div'))
    app = createApp(GitAccountsPane, { api })
    app.use(i18n)
    app.mount(host)
    await settle()
    return host.textContent ?? ''
  }

  it('does not say they are encrypted next to the warning that they are not', async () => {
    const said = await open(true)
    expect(said).toContain(i18n.global.t('settings.accounts.weak-encryption'))
    expect(said).not.toContain(i18n.global.t('settings.accounts.encrypted-note'))
  })

  it('says they are encrypted, with no warning, where the keyring works', async () => {
    const said = await open(false)
    expect(said).toContain(i18n.global.t('settings.accounts.encrypted-note'))
    expect(said).not.toContain(i18n.global.t('settings.accounts.weak-encryption'))
  })

  it('says neither where nothing can be encrypted, only that', async () => {
    const said = await open(false, false)
    expect(said).toContain(i18n.global.t('settings.accounts.unavailable'))
    expect(said).not.toContain(i18n.global.t('settings.accounts.encrypted-note'))
  })

  it.each([[true, false], [false, true]])('the form to add one goes by the same (keyring not usable: %s)', async (weak, says) => {
    await open(weak)
    host!.querySelector<HTMLButtonElement>('.ga-btn.primary')!.click()
    await settle()
    expect(host!.querySelector('input[type="password"]')).not.toBeNull()
    expect(host!.textContent!.includes(i18n.global.t('settings.accounts.token-hint'))).toBe(says)
  })
})
