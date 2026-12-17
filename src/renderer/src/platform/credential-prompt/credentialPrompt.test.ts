// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { CredentialPromptBridge, CredentialPromptInit } from '../../../../shared/credentialPrompt'
import { mountCredentialPrompt } from './credentialPrompt'

const strings: CredentialPromptInit['strings'] = {
  title: 'Secure credential storage', subtitle: 'Enter password', site: 'Website', username: 'User name',
  usernamePlaceholder: 'Email', password: 'Password', showPassword: 'Show password', hidePassword: 'Hide password',
  save: 'Save to secure credential storage', saveUnavailable: 'Not saved here.', cancel: 'Cancel', enter: 'Enter', close: 'Close',
  risk: 'Risk level', riskNormal: 'Normal', riskHigh: 'High risk', riskNormalHelp: 'Normal help.', riskHighHelp: 'High help.',
}

function init(canSave = true): CredentialPromptInit {
  return { promptId: 'p1', origin: 'https://example.com', dark: false, canSave, strings }
}

function bridge(): CredentialPromptBridge & { submit: ReturnType<typeof vi.fn>; cancel: ReturnType<typeof vi.fn> } {
  return { ready: vi.fn(), submit: vi.fn(), cancel: vi.fn() }
}

let root: HTMLElement
beforeEach(() => {
  document.body.innerHTML = '<div id="root"></div>'
  root = document.getElementById('root')!
})

const inputs = () => [...root.querySelectorAll<HTMLInputElement>('input')]
const fakePassword = (): string => ['pw', Math.random().toString(36).slice(2)].join('-')

describe('credential prompt', () => {
  it('shows the site read-only, the two fields, save checked, and Enter off until a password is typed', () => {
    mountCredentialPrompt(root, bridge(), init())
    const [site, username, password, save] = inputs()
    expect(root.querySelector('h1')!.textContent).toBe('Secure credential storage')
    expect(site.value).toBe('https://example.com')
    expect(site.readOnly).toBe(true)
    expect(password.type).toBe('password')
    expect(save.checked).toBe(true)
    expect(document.activeElement).toBe(username)
    expect(root.querySelector<HTMLButtonElement>('.cp-enter')!.disabled).toBe(true)
  })

  it('hands what was typed to main once, then clears the fields', () => {
    const b = bridge()
    mountCredentialPrompt(root, b, init())
    const [, username, password, save] = inputs()
    const secret = fakePassword()
    username.value = 'alice'
    password.value = secret
    password.dispatchEvent(new Event('input'))
    save.checked = false
    root.querySelector('form')!.dispatchEvent(new Event('submit', { cancelable: true }))
    root.querySelector('form')!.dispatchEvent(new Event('submit', { cancelable: true }))
    expect(b.submit).toHaveBeenCalledTimes(1)
    expect(b.submit).toHaveBeenCalledWith('p1', { username: 'alice', password: secret, save: false, risk: 'normal' })
    expect(password.value).toBe('')
    expect(username.value).toBe('')
  })

  it('toggles the password between hidden and shown', () => {
    mountCredentialPrompt(root, bridge(), init())
    const eye = root.querySelector<HTMLButtonElement>('.cp-eye')!
    const password = inputs()[2]
    expect(eye.getAttribute('aria-label')).toBe('Show password')
    eye.click()
    expect(password.type).toBe('text')
    expect(eye.getAttribute('aria-label')).toBe('Hide password')
    eye.click()
    expect(password.type).toBe('password')
  })

  it('cancels from the button, the close button and Escape', () => {
    for (const how of ['.cp-cancel', '.cp-close', 'escape']) {
      const b = bridge()
      mountCredentialPrompt(root, b, init())
      if (how === 'escape') root.querySelector('.cp')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
      else root.querySelector<HTMLButtonElement>(how)!.click()
      expect(b.cancel).toHaveBeenCalledWith('p1')
      expect(b.submit).not.toHaveBeenCalled()
    }
  })

  it('offers a risk level below the save box: normal by default, its help following the choice', () => {
    const b = bridge()
    mountCredentialPrompt(root, b, init())
    const group = root.querySelector('[role="radiogroup"]')!
    expect(group.getAttribute('aria-label')).toBe('Risk level')
    const [normal, high] = [...group.querySelectorAll<HTMLButtonElement>('[role="radio"]')]
    expect(normal.textContent).toBe('Normal')
    expect(high.textContent).toBe('High risk')
    expect(high.querySelector('svg')).not.toBeNull()
    expect(normal.getAttribute('aria-checked')).toBe('true')
    expect(high.getAttribute('aria-checked')).toBe('false')
    expect(root.querySelector('.cp-risk-help')!.textContent).toBe('Normal help.')
    high.click()
    expect(high.getAttribute('aria-checked')).toBe('true')
    expect(normal.getAttribute('aria-checked')).toBe('false')
    expect(root.querySelector('.cp-risk-help')!.textContent).toBe('High help.')
    const password = inputs()[2]
    password.value = fakePassword()
    password.dispatchEvent(new Event('input'))
    root.querySelector('form')!.dispatchEvent(new Event('submit', { cancelable: true }))
    expect(b.submit.mock.calls[0][1]).toMatchObject({ save: true, risk: 'high' })
  })

  it('sends a normal level and turns the choice off when the sign-in is not saved', () => {
    const b = bridge()
    mountCredentialPrompt(root, b, init())
    const [normal, high] = [...root.querySelectorAll<HTMLButtonElement>('[role="radio"]')]
    high.click()
    const save = inputs()[3]
    save.checked = false
    save.dispatchEvent(new Event('change'))
    expect(normal.disabled).toBe(true)
    expect(high.disabled).toBe(true)
    const password = inputs()[2]
    password.value = fakePassword()
    password.dispatchEvent(new Event('input'))
    root.querySelector('form')!.dispatchEvent(new Event('submit', { cancelable: true }))
    expect(b.submit.mock.calls[0][1]).toMatchObject({ save: false, risk: 'normal' })
  })

  it('turns save off, and says so, when this computer has no safe store', () => {
    const b = bridge()
    mountCredentialPrompt(root, b, init(false))
    const save = inputs()[3]
    expect(save.checked).toBe(false)
    expect(save.disabled).toBe(true)
    expect(root.querySelector('.cp-note')!.textContent).toBe('Not saved here.')
    expect([...root.querySelectorAll<HTMLButtonElement>('[role="radio"]')].every(button => button.disabled)).toBe(true)
  })
})
