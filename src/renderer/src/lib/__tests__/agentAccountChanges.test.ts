import { describe, expect, it, vi } from 'vitest'
import { agentAccountChangeText, installAgentAccountChanges } from '../agentAccountChanges'
import zhTW from '../../i18n/locales/zh-TW.json'
import enUS from '../../i18n/locales/en-US.json'

// usage holds nested groups (tz-city) too; the keys read here are strings.
type Messages = { usage: Record<string, unknown> }

function translator(messages: Messages) {
  return (key: string, params: Record<string, unknown> = {}): string => {
    const raw = messages.usage[key.replace(/^usage\./, '')] as string | undefined
    if (raw === undefined) throw new Error(`missing ${key}`)
    return raw.replace(/\{(\w+)\}/g, (_m, name: string) => String(params[name] ?? ''))
  }
}

const NOTICES = [
  'api_key_auto_switch_on',
  'api_key_auto_switch_off',
  'api_key_allow_agents_on',
  'api_key_allow_agents_off',
  'api_key_reminder_set',
  'api_key_reminder_clear',
  'failover_policy',
  'account_order_set',
  'account_order_clear'
]

describe('agent account change toasts', () => {
  it('words every change in full, with no raw names', () => {
    for (const messages of [zhTW, enUS] as Messages[]) {
      const t = translator(messages)
      for (const notice of NOTICES) {
        const text = agentAccountChangeText(
          { notice, pane: 'lead', name: 'Backup', amount: '50', cli: 'Claude Code', mode: 'auto' },
          t
        )
        expect(text).toBeTruthy()
        expect(text).toContain('lead')
        expect(text).not.toMatch(/[{}]|api_key|autoSwitch|failover_policy/)
      }
    }
  })

  it('reads as the user asked in zh-TW', () => {
    const t = translator(zhTW as Messages)
    expect(agentAccountChangeText({ notice: 'api_key_auto_switch_on', pane: 'X', name: 'Y' }, t)).toBe(
      '分格「X」把 API 金鑰「Y」設為額度用完時可自動切換'
    )
    expect(agentAccountChangeText({ notice: 'failover_policy', mode: 'notify' }, t)).toBe(
      '外部工具把額度用完時的帳號切換改為「通知我」'
    )
  })

  it('ignores a notice it has no words for', () => {
    expect(agentAccountChangeText({ notice: 'setting_on' }, translator(enUS as Messages))).toBeNull()
  })

  it('shows each change as an info toast and stops listening when uninstalled', () => {
    let handler: ((payload: unknown) => void) | null = null
    const off = vi.fn()
    const backend = {
      on: (type: string, fn: (payload: unknown) => void) => {
        expect(type).toBe('accounts.agent_change')
        handler = fn
        return off
      }
    }
    const toast = vi.fn()
    const stop = installAgentAccountChanges(backend, { toast }, translator(enUS as Messages))
    handler!({ notice: 'account_order_clear', pane: 'lead', cli: 'Codex' })
    expect(toast).toHaveBeenCalledWith('Pane “lead” set Codex accounts to be switched in by remaining quota', {
      type: 'info'
    })
    stop()
    expect(off).toHaveBeenCalled()
  })
})
