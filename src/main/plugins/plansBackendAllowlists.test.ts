import { mkdtempSync, readFileSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import {
  PLANS_AGENT_BACKEND_METHODS,
  PLANS_BACKEND_EVENTS,
  PLANS_BACKEND_METHODS,
  plansBackendActivation,
  plansBackendAllowlists,
  plansHandoffDuties,
} from './frontendPluginManager'
import type { PluginManifestV2 } from './pluginManifestV2'
import { parseInstalledManifest } from './pluginManifest'
import type { PluginActivationCatalogEntry } from './installedPlugins'

function manifest(backend: Record<string, unknown>, id = 'navide.plans'): PluginManifestV2 {
  return {
    schemaVersion: 2, apiVersion: '^1.0.0', id, name: 'Plans', version: '1.2.1', publisher: 'navide',
    engines: { navide: '>=0.2.52' }, permissions: { system: ['fs', 'ui'] },
    marketplace: { description: 'Plans.', license: 'MIT' },
    backend: { entry: 'backend/navide-plans', protocolVersion: 1, activation: 'startup', ...backend },
  } as unknown as PluginManifestV2
}

function activation(packageDir: string, pluginId = 'navide.plans'): PluginActivationCatalogEntry {
  return {
    pluginId,
    packageVersion: '1.2.1',
    packageDir,
    views: [],
    backend: { entryFile: join(packageDir, 'backend/navide-plans'), protocolVersion: 1, activation: 'startup' },
  }
}

describe('Plans backend allowlists', () => {
  it('uses the legacy tables when the manifest declares no methods', () => {
    for (const declared of [null, manifest({})]) {
      const lists = plansBackendAllowlists(declared)
      expect(lists.methods).toEqual([...PLANS_BACKEND_METHODS])
      expect(lists.agentMethods).toEqual([...PLANS_AGENT_BACKEND_METHODS])
      expect(lists.events).toEqual([...PLANS_BACKEND_EVENTS])
    }
  })

  it('keeps the legacy tables at 31 methods and 11 agent methods, never plans.delete for agents', () => {
    expect(PLANS_BACKEND_METHODS).toHaveLength(31)
    expect(PLANS_AGENT_BACKEND_METHODS).toHaveLength(11)
    expect(PLANS_AGENT_BACKEND_METHODS).not.toContain('plans.delete')
    for (const method of PLANS_AGENT_BACKEND_METHODS) expect(PLANS_BACKEND_METHODS).toContain(method)
  })

  it('takes methods and events from a manifest that declares them', () => {
    const lists = plansBackendAllowlists(manifest({
      methods: ['plans.list', 'plans.read', 'plans.delete', 'plans.future_method'],
      events: ['plans.changed', 'plans.other'],
    }))
    expect(lists.methods).toEqual(['plans.list', 'plans.read', 'plans.delete', 'plans.future_method'])
    expect(lists.events).toEqual(['plans.changed', 'plans.other'])
    // No agent tools declared: the legacy agent table, narrowed to what is declared.
    expect(lists.agentMethods).toEqual(['plans.list', 'plans.read'])
  })

  it('takes agent methods from declared agent tools, only when the method is declared', () => {
    const lists = plansBackendAllowlists(manifest({
      methods: ['plans.list', 'plans.delete'],
      agentTools: [
        { name: 'plans_list', method: 'plans.list' },
        { name: 'plans_list_again', method: 'plans.list' },
        { name: 'plans_ghost', method: 'plans.ghost' },
      ],
    }))
    expect(lists.agentMethods).toEqual(['plans.list'])
  })

  it('projects the launch spec from the installed manifest, with the Host-given bridge port', () => {
    const dir = mkdtempSync(join(tmpdir(), 'plans-allowlists-'))
    writeFileSync(join(dir, 'manifest.json'), JSON.stringify(manifest({ methods: ['plans.list', 'plans.list_docs'] })))
    const spec = plansBackendActivation(activation(dir))
    expect(spec?.approvedMethods).toEqual(['plans.list', 'plans.list_docs'])
    expect(spec?.agentMethods).toEqual(['plans.list', 'plans.list_docs'])
    expect(spec?.approvedEvents).toEqual([])
    expect(spec?.approvedBridgePorts).toEqual(['filesystem'])
  })

  it('gives a manifest declaring exactly the legacy methods and events the same launch spec as one declaring none', () => {
    // The shape of navide-plans 1.2.1: backend.methods/events, no agent tools.
    const legacy = plansBackendActivation(activation('/nowhere'), manifest({}))
    const declared = plansBackendActivation(activation('/nowhere'), manifest({
      methods: [...PLANS_BACKEND_METHODS],
      events: [...PLANS_BACKEND_EVENTS],
    }))
    expect(declared).toEqual(legacy)
    expect(declared?.agentMethods).toEqual([...PLANS_AGENT_BACKEND_METHODS])
  })

  it('falls back to the legacy tables when the manifest cannot be read or is not Plans', () => {
    const missing = plansBackendActivation(activation(join(tmpdir(), 'plans-allowlists-missing-dir')))
    expect(missing?.approvedMethods).toEqual([...PLANS_BACKEND_METHODS])
    const other = plansBackendActivation(activation('/nowhere'), manifest({ methods: ['plans.list'] }, 'acme.plans'))
    expect(other?.approvedMethods).toEqual([...PLANS_BACKEND_METHODS])
  })

  it('refuses any id other than Plans', () => {
    expect(plansBackendActivation(activation('/nowhere', 'acme.plans'), null)).toBeNull()
  })

  it('projects backend.provides only from the Plans manifest (P5)', () => {
    const declared = manifest({ provides: ['plans.history', 'plans.provisioning'] })
    expect(plansBackendActivation(activation('/nowhere'), declared)?.provides).toEqual(['plans.history', 'plans.provisioning'])
    expect(plansBackendActivation(activation('/nowhere'), manifest({}))).not.toHaveProperty('provides')
    expect(plansBackendActivation(activation('/nowhere'), null)).not.toHaveProperty('provides')
  })
})

describe('Plans handoff duties (P5)', () => {
  const spec = { pluginId: 'navide.plans', provides: ['plans.provisioning', 'plans.history', 'plans.other'] }

  it('believes a first-party package from the Official Registry or the App bundle', () => {
    expect(plansHandoffDuties(spec, 'factory-bundled')).toEqual(['plans.history', 'plans.provisioning'])
    expect(plansHandoffDuties(spec, 'official-registry', 'marketplace')).toEqual(['plans.history', 'plans.provisioning'])
  })

  it('changes nothing for any other source or package', () => {
    expect(plansHandoffDuties(spec, 'host-bundled')).toEqual([])
    expect(plansHandoffDuties(spec, 'developer-local-unpacked')).toEqual([])
    expect(plansHandoffDuties(spec, 'installed')).toEqual([])
    expect(plansHandoffDuties(spec, 'official-registry', 'local-unsigned')).toEqual([])
    expect(plansHandoffDuties(spec, 'official-registry', 'local-signed')).toEqual([])
    expect(plansHandoffDuties({ ...spec, pluginId: 'acme.plans' }, 'official-registry')).toEqual([])
    expect(plansHandoffDuties({ pluginId: 'navide.plans' }, 'factory-bundled')).toEqual([])
  })
})

describe('the Plans package manifest (tests/fixtures/navide-plans, a copy of the package)', () => {
  it('is accepted with its plan_* agent tools, and its agent methods come from them', () => {
    const parsed = parseInstalledManifest(JSON.parse(readFileSync('tests/fixtures/navide-plans/manifest.json', 'utf8')))
    const lists = plansBackendAllowlists(parsed as PluginManifestV2)
    // 1.4.0 adds the todo edit and delete methods; the legacy table stays as it was.
    expect(lists.methods).toEqual([...PLANS_BACKEND_METHODS, 'plans.todo_edit', 'plans.todo_delete'])
    expect(lists.events).toEqual([...PLANS_BACKEND_EVENTS])
    // 0.2.58: the plan management tools run through the core's change gate
    // before they reach these methods, deletion included.
    expect(lists.agentMethods).toEqual([
      'plans.list', 'plans.read', 'plans.create', 'plans.update_stage', 'plans.update_todo',
      'plans.add_note', 'plans.add_todo', 'plans.set_block', 'plans.remove_block', 'plans.check_blocks',
      'plans.delete', 'plans.update_archive', 'plans.rename', 'plans.review_note_edit',
      'plans.review_note_delete', 'plans.todo_edit', 'plans.todo_delete',
    ])
  })
})
