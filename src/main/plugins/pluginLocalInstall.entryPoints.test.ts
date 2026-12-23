// Card K3: installing from a file is the user's own action in a main window.
// These source checks pin the entry points that must never reach it: an
// agent (which may only prefill a request since W1: the Host stages the file
// and the user installs it through the same consent), the plugin frame
// preload, and the environment.
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import {
  agentApprovalSourceNote,
  installedPackageSource,
  localSourceConsentLine,
  nativeBackendConsentDialog,
} from './pluginLocalInstall'

const read = (path: string): string => readFileSync(resolve(process.cwd(), path), 'utf8')
const LOCAL_INSTALL = /installFromFile|commitLocalInstall/

describe('install-from-file entry points', () => {
  it('lets an agent only prefill: the Host stages the file, the user installs it in this window (W1, S2)', () => {
    // Neither the MCP tools nor the window code carrying out an agent request
    // reaches the install itself; the user's consent dialog does.
    for (const path of [
      'backend/agent_team_backend/mcp_server/server.py',
      'backend/agent_team_backend/mcp_server/marketplace_forms.py',
      'backend/agent_team_backend/mcp_server/testplace_tools.py',
      'backend/agent_team_backend/mcp_server/plugin_local_tools.py',
      'src/renderer/src/lib/pluginAgentRequestApply.ts',
      'src/renderer/src/composables/usePluginAgentRequests.ts',
      'src/renderer/src/components/PluginAgentRequestDialog.vue',
    ]) {
      expect(read(path), path).not.toMatch(LOCAL_INSTALL)
    }
    // The request kinds an agent can file: Marketplace ids, and a file the Host
    // staged; the form kinds only open a developer form for the user to submit.
    const kinds = read('src/shared/pluginAgentTools.ts')
    expect(kinds).toMatch(
      /export type FormApprovalKind = 'developer-application' \| 'plugin-publish' \| 'plugin-yank' \| 'testplace-invite'\n/,
    )
    expect(kinds).toMatch(
      /export type ApprovalKind = 'skill' \| 'plugin-install' \| 'plugin-update' \| 'plugin-rollback' \| 'plugin-remove' \| 'plugin-enable'\n  \/\*\*[^\n]*\*\/\n  \| 'plugin-install-file'\n  \/\*\*[^\n]*\*\/\n  \| 'plugin-clear-secrets'\n  \/\*\*[^\n]*\*\/\n  \| 'plugin-disable'\n  \| FormApprovalKind\n/,
    )
    // The MCP tools file a request or read; they never decide, finish or commit it.
    expect(read('backend/agent_team_backend/mcp_server/plugin_local_tools.py')).not.toMatch(/decide|finish_plugin|commit/i)
    // The window names a staged copy, never a path, and preparing it installs nothing.
    const ipc = read('src/main/plugins/pluginIpc.ts')
    const start = ipc.indexOf("ipcMain.handle('plugins:prepareAgentFileInstall'")
    expect(start).toBeGreaterThan(-1)
    const handler = ipc.slice(start, ipc.indexOf('ipcMain.handle(', start + 1))
    expect(handler).toContain('takeAgentStaged(stagingId)')
    expect(handler).not.toMatch(/args\??\.path|process\.env|pickFile|stageCandidate|commitLocalInstall|createLocalTrustRecord/)
  })

  it('is not exposed to plugin frames', () => {
    expect(read('src/preload/plugin-preload.ts')).not.toMatch(LOCAL_INSTALL)
  })

  it('takes no path from the renderer: the main window preload sends no arguments', () => {
    const preload = read('src/preload/index.ts')
    expect(preload).toContain("installFromFile: (): Promise<PreparedInstallSummary | null> => ipcRenderer.invoke('plugins:installFromFile'),")
  })

  it('reads no environment variable and no path other than the Host dialog result', () => {
    const ipc = read('src/main/plugins/pluginIpc.ts')
    const start = ipc.indexOf("ipcMain.handle('plugins:installFromFile'")
    const end = ipc.indexOf("ipcMain.handle(\n    'plugins:commitLocalInstall'")
    expect(start).toBeGreaterThan(-1)
    expect(end).toBeGreaterThan(start)
    const handler = ipc.slice(start, end)
    expect(handler).not.toContain('process.env')
    expect(handler).toContain('const path = await pickFile(event)')
    expect(handler.match(/readFileSync\(/g)).toHaveLength(1)
  })

  it('names an unreviewed local source on the agent tool approval', () => {
    expect(agentApprovalSourceNote('local-unsigned')).toBe('Source: a local file, not reviewed by Navide.')
    expect(agentApprovalSourceNote('marketplace')).toBe('')
    expect(agentApprovalSourceNote(undefined)).toBe('')
    const main = read('src/main/index.ts')
    const prompt = main.slice(main.indexOf('async function promptAgentToolWorkspaceWrite'))
    expect(prompt.slice(0, prompt.indexOf('\n}\n'))).toContain('agentApprovalSourceNote(')
  })

  it('names a developer folder as unreviewed too, on both dialogs (R2 MED-2 on 0.2.26)', () => {
    // A folder package (K4) carries only the legacy provenance, no `source`.
    const folder = installedPackageSource({ provenance: 'developer-local-unpacked' })
    expect(folder).toBe('developer-unpacked')
    expect(agentApprovalSourceNote(folder)).toBe(
      'Source: a local folder, not reviewed by Navide; its contents can change at any time.',
    )
    const consent = nativeBackendConsentDialog(
      { pluginId: 'acme.folder', name: 'Folder', packageVersion: '0.1.0', system: [], methods: [], agentTools: [], update: false },
      'en-US',
      folder,
    )
    expect(consent.message.split('\n')[0]).toBe(
      'Source and review: Local folder; its contents can change at any time, not reviewed by Navide',
    )
    expect(consent.detail.split('\n')[0]).toBe(consent.message.split('\n')[0])
    for (const locale of ['zh-TW', 'ja-JP']) expect(localSourceConsentLine(folder, locale)).not.toBe('')
    // A package's own source wins; Marketplace and local-file rows are unchanged.
    expect(installedPackageSource({ provenance: 'official-registry', source: 'local-unsigned' })).toBe('local-unsigned')
    expect(localSourceConsentLine('local-unsigned', 'en-US')).toBe('Source and review: Local file, not reviewed by Navide, unsigned')
    for (const source of ['marketplace', 'prerelease', 'factory-bundled', undefined] as const) {
      expect(agentApprovalSourceNote(source)).toBe('')
      expect(localSourceConsentLine(source, 'en-US')).toBe('')
    }
    expect(installedPackageSource(undefined)).toBeUndefined()
    // Both main-process dialogs read the source through it, not the bare `source` field.
    const main = read('src/main/index.ts')
    for (const name of ['function promptNativeBackendConsent(', 'async function promptAgentToolWorkspaceWrite']) {
      const body = main.slice(main.indexOf(name))
      const fn = body.slice(0, body.indexOf('\n}\n'))
      expect(fn, name).toContain('installedPackageSource(')
      expect(fn, name).not.toContain(')?.source')
    }
  })

  it('puts the local source first in the native backend consent detail (MED-2)', () => {
    const main = read('src/main/index.ts')
    const prompt = main.slice(main.indexOf('function promptNativeBackendConsent('))
    const body = prompt.slice(0, prompt.indexOf('\n}\n'))
    expect(body).toContain('nativeBackendConsentDialog(')
    expect(body).not.toContain('nativeBackendConsentText(')
  })
})
