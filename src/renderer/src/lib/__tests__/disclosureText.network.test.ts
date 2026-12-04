import { describe, expect, it } from 'vitest'
import { disclosureClauses, isWholeMachineHost } from '../disclosureText'
import type { ManifestDisclosure } from '../../../../shared/pluginDisclosure'

const t = (key: string, values?: Record<string, unknown>): string => `${key}(${values?.hosts ?? ''})`

function disclosure(hosts: string[]): ManifestDisclosure {
  return { summary: { clauses: [{ key: 'networkBackend', params: { hosts } }] } } as unknown as ManifestDisclosure
}

describe('backend network clause (C2 review item b)', () => {
  it('adds the every-port clause for a declared localhost or IPv4 address only', () => {
    expect(disclosureClauses(t, 'en-US', disclosure(['api.example.com']))).toEqual([
      'pluginDisclosure.summary.networkBackend(api.example.com)',
    ])
    expect(disclosureClauses(t, 'en-US', disclosure(['api.example.com', 'localhost', '10.0.0.5']))).toEqual([
      'pluginDisclosure.summary.networkBackend(api.example.com, localhost, 10.0.0.5)',
      'pluginDisclosure.summary.networkBackendAllPorts(localhost, 10.0.0.5)',
    ])
  })

  it('treats localhost and IPv4 literals as whole machines', () => {
    expect(['localhost', '127.0.0.1', '192.168.1.2'].every(isWholeMachineHost)).toBe(true)
    expect(['api.example.com', '*.example.com', 'local.host'].some(isWholeMachineHost)).toBe(false)
  })
})
