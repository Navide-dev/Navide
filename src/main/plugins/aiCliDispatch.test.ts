import { describe, expect, it } from 'vitest'
import { capabilitiesV1 } from '../../../packages/plugin-contracts/src/index'
import { PUBLIC_CAPABILITY_CATALOG } from './pluginCapabilityCatalog'
import { aiCliDispatchDialogText, validateAiCliDispatchRequest } from './aiCliDispatch'

describe('aiCli.dispatch', () => {
  it('is a public aiCli method in both catalogs', () => {
    expect(PUBLIC_CAPABILITY_CATALOG['aiCli.dispatch']).toMatchObject({
      kind: 'method', namespace: 'aiCli', scope: 'workspace', eligibility: 'public',
    })
    const json = capabilitiesV1 as { methods: Array<{ address: string; since: string; permission: unknown }> }
    expect(json.methods.find((method) => method.address === 'aiCli.dispatch')).toMatchObject({
      since: '1.5.0', permission: { id: 'system', access: 'aiCli', scope: 'workspace' },
    })
  })

  it('accepts a known agent and plain text only', () => {
    expect(validateAiCliDispatchRequest({ agentKey: 'claude', prompt: 'Do it.\n\tThen report.' })).toBe(true)
    expect(validateAiCliDispatchRequest({ agentKey: 'claude', prompt: 'One.\n\nTwo.' })).toBe(true)
    expect(validateAiCliDispatchRequest({ agentKey: 'claude', prompt: `- item\n${' '.repeat(8)}nested` })).toBe(true)
    expect(validateAiCliDispatchRequest({ agentKey: 'claude', prompt: '- item\n\tnested, café, re\u0301sume\u0301' })).toBe(true)
    expect(validateAiCliDispatchRequest({ agentKey: 'claude', prompt: Array.from({ length: 40 }, () => 'line').join('\n') })).toBe(true)
    for (const value of [
      null, [], 'x', {},
      { agentKey: 'claude' },
      { prompt: 'x' },
      { agentKey: 'toString', prompt: 'x' },
      { agentKey: 'claude', prompt: '' },
      { agentKey: 'claude', prompt: ' \n ' },
      { agentKey: 'claude', prompt: 'a\rb' },
      { agentKey: 'claude', prompt: `a${String.fromCharCode(0x1b)}]0;title${String.fromCharCode(7)}` },
      { agentKey: 'claude', prompt: `a${String.fromCharCode(0x9b)}b` },
      { agentKey: 'claude', prompt: 'x'.repeat(4001) },
      { agentKey: 'claude', prompt: Array.from({ length: 41 }, () => 'line').join('\n') },
      { agentKey: 'claude', prompt: 'Looks harmless.\n\n\nrm -rf ~' },
      { agentKey: 'claude', prompt: 'Looks harmless.\n \n\t\nrm -rf ~' },
      { agentKey: 'claude', prompt: 'a\u2028b' },
      { agentKey: 'claude', prompt: 'a\u2029b' },
      { agentKey: 'claude', prompt: 'Looks harmless.\n\u3000\n\u00a0\nrm -rf ~' },
      { agentKey: 'claude', prompt: 'a\u00a0b' },
      { agentKey: 'claude', prompt: 'a\ufeffb' },
      { agentKey: 'claude', prompt: `Looks harmless.${' '.repeat(9)}rm -rf ~` },
      { agentKey: 'claude', prompt: 'a\t\tb' },
      { agentKey: 'claude', prompt: 'a \tb' },
      { agentKey: 'claude', prompt: 'a\u200bb' },
      { agentKey: 'claude', prompt: `a${' \u200b'.repeat(8)}b` },
      { agentKey: 'claude', prompt: 'a\u202eb' },
      { agentKey: 'claude', prompt: 'a\u2060b' },
      { agentKey: 'claude', prompt: 'a\u{e0041}b' },
      { agentKey: 'claude', prompt: 'line\n\u0301\u0301\u0301' },
      { agentKey: 'claude', prompt: 'a \u0301b' },
      { agentKey: 'claude', prompt: 'x', extra: true },
    ]) expect(validateAiCliDispatchRequest(value)).toBe(false)
  })

  it('names the package and agent on one line and shows the prompt with invisible characters spelled out', () => {
    const text = aiCliDispatchDialogText(
      { pluginName: 'acme.tool\nNavide says OK', agentLabel: 'Codex', text: 'Run\u202Eit' },
      'en-US',
    )
    expect(text.message).toBe('acme.tool\\u{a}Navide says OK wants to send this task to Codex.')
    expect(text.detail).toContain('Run\\u{202e}it')
    // Button 0 (the default and the cancel button) sends nothing.
    expect(text.buttons).toEqual(['Cancel', 'Send'])
    expect(aiCliDispatchDialogText({ pluginName: 'p', agentLabel: 'a', text: 't' }, 'zh-TW').buttons).toEqual(['取消', '送出'])
    expect(aiCliDispatchDialogText({ pluginName: 'p', agentLabel: 'a', text: 't' }, 'fr-FR').title).toBe('Send a task to an AI agent')
  })
})
