import { existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, realpathSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { appContainerName } from './pluginBackendSandboxWindows'
import { tmpdir } from 'node:os'
import { join, win32 } from 'node:path'
import { SUPPORTED_LOCALES } from '../hostLocale'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { BackendPluginError } from './pluginBackendSupervisor'
import { PlansBridgeError, type PlansBridgeContext, type PlansFilesystemPort } from './plansBridge'
import { SANDBOX_EXEC_PATH, appContainerCapabilities, type BackendSandboxProbe } from './pluginBackendSandbox'
import { NativeBackendStore } from './pluginNativeBackendStore'
import { FIRST_PARTY_PORT_NAMESPACE } from './pluginFirstPartyBackends'
import { OwnerOnlyJsonPersistence } from './ownerOnlyJsonPersistence'
import { isWindows } from '../../shared/osplat'
import {
  stdoutPendingOf,
  backendPermissionsKey,
  agentToolsDigest,
  consentedAgentMethods,
  readInstalledManifestV2,
  nativeBackendConsentText,
  nativeBackendWebPortText,
  preInstallConsentCandidates,
  NativeBackendRefusal,
  ThirdPartyBackendController,
  backendRestartDelay,
  noteBackendFailure,
  BACKEND_CRASH_NOTICE_AFTER,
  BACKEND_RESTART_MAX_DELAY_MS,
  thirdPartyBackendLaunchSpec,
  type NativeBackendConsentPrompt,
  type ThirdPartyLaunchSpec,
} from './pluginThirdPartyBackends'
import type { PluginActivationCatalogEntry } from './installedPlugins'
import {
  DEFAULT_BACKEND_RESOURCE_LIMITS,
  defaultStdoutPendingThreshold,
  watchBackendResources,
  type BackendResourceWatch,
  type ResourceNotifyMode,
  type ResourceViolation,
} from './pluginBackendResourceWatchdog'
import { setPluginLimitSettingsReader } from './pluginLimitSettings'

// These tests pin a budget of three restarts (the user's setting; the default
// is no limit) and the backoff's first three delays: 1 s, 2 s, 4 s.
const BACKEND_RESTART_DELAYS_MS = [1_000, 2_000, 4_000] as const
setPluginLimitSettingsReader(() => ({ 'agentTeam.plugins.backendRestarts': 3 }))

const DARWIN: BackendSandboxProbe = { platform: 'darwin', sandboxExec: () => SANDBOX_EXEC_PATH, bubblewrap: () => null }

function manifest(overrides: { system?: string[]; shell?: string; methods?: string[]; network?: Record<string, unknown> } = {}) {
  return {
    schemaVersion: 2,
    apiVersion: '^1.0.0',
    id: 'acme.indexer',
    name: 'Indexer',
    version: '1.0.0',
    publisher: 'acme',
    permissions: {
      ...(overrides.system ? { system: overrides.system } : {}),
      ...(overrides.shell ? { shell: overrides.shell } : {}),
      ...(overrides.network ? { network: overrides.network } : {}),
    },
    marketplace: { description: 'Index files.', license: 'MIT' },
    contributes: {
      views: [{ id: 'left', kind: 'custom', location: 'left', title: 'Indexer', entry: 'frontend/left/index.html' }],
    },
    backend: {
      entry: 'backend/acme-indexer',
      protocolVersion: 1,
      activation: 'startup',
      methods: overrides.methods ?? ['files.search'],
      events: ['files.indexProgress'],
    },
  }
}

let root = ''
let packageDir = ''
let store: NativeBackendStore

function writePackage(options: Parameters<typeof manifest>[0] = {}, binary = 'binary-v1'): ThirdPartyLaunchSpec {
  mkdirSync(join(packageDir, 'backend'), { recursive: true })
  writeFileSync(join(packageDir, 'manifest.json'), JSON.stringify(manifest(options)))
  writeFileSync(join(packageDir, 'backend', 'acme-indexer'), binary, { mode: 0o700 })
  const activation: PluginActivationCatalogEntry = {
    pluginId: 'acme.indexer',
    packageVersion: '1.0.0',
    packageDir,
    views: [],
    backend: { entryFile: join(packageDir, 'backend', 'acme-indexer'), protocolVersion: 1, activation: 'startup' },
  }
  const spec = thirdPartyBackendLaunchSpec(activation)
  if (!spec) throw new Error('no spec')
  return spec
}

function controller(options: Partial<ConstructorParameters<typeof ThirdPartyBackendController>[0]> = {}) {
  const spawnImpl = vi.fn(() => ({ pid: undefined, once: vi.fn() }))
  const instance = new ThirdPartyBackendController({
    store,
    dataRoot: join(root, 'data'),
    probe: DARWIN,
    spawnImpl: spawnImpl as never,
    watchResources: () => ({ dispose: vi.fn(), sample: async () => null, terminate: async (item: ResourceViolation) => item, keepRunning: () => 0 }),
    killSandbox: vi.fn(),
    sweepEscapees: vi.fn(async () => []),
    offSaveRetryDelaysMs: [0, 0, 0],
    ...options,
  })
  return { instance, spawnImpl }
}

const allow = vi.fn(async (_prompt: NativeBackendConsentPrompt) => true)
const deny = vi.fn(async (_prompt: NativeBackendConsentPrompt) => false)

beforeEach(() => {
  root = realpathSync(mkdtempSync(join(tmpdir(), 'third-party-backend-')))
  packageDir = join(root, 'plugins', 'acme.indexer', '1.0.0')
  store = new NativeBackendStore(join(root, 'store'))
  allow.mockClear()
  deny.mockClear()
  store.setEnabled(true)
  // Installed by 0.2.31 through a dialog that disclosed its backend.
  store.noteInstallConsent('acme.indexer', '1.0.0')
})

afterEach(() => {
  rmSync(root, { recursive: true, force: true })
})

async function refusal(promise: Promise<unknown>): Promise<BackendPluginError> {
  const error = await promise.then(() => null, (value: unknown) => value)
  expect(error).toBeInstanceOf(BackendPluginError)
  expect((error as BackendPluginError).code).toBe('BACKEND_UNAVAILABLE')
  return error as BackendPluginError
}

// These suites drive the macOS/Linux admission path with a mocked sandbox
// probe and real package directories under the host's temp directory. On a
// Windows host those paths are not POSIX paths and admission is refused
// before any of it (covered by the 'Windows without its sandbox' suite).
const POSIX_SANDBOX_SKIPPED = isWindows()

describe('thirdPartyBackendLaunchSpec', () => {
  it('projects the manifest allowlists, the fs bridge port and no agent methods', () => {
    const spec = writePackage({ system: ['fs'] })
    expect(spec).toMatchObject({
      approvedMethods: ['files.search'],
      agentMethods: [],
      approvedEvents: ['files.indexProgress'],
      approvedBridgePorts: ['filesystem'],
      thirdParty: { name: 'Indexer', system: ['fs'] },
    })
    expect(writePackage({}).approvedBridgePorts).toEqual([])
  })

  it('projects the Host shell broker port for shell: allowlist only (DB5)', () => {
    expect(writePackage({ system: ['fs'], shell: 'allowlist' })).toMatchObject({
      approvedBridgePorts: ['filesystem', 'shell'],
      agentMethods: [],
      thirdParty: { system: ['fs'], shell: 'allowlist' },
    })
    expect(writePackage({ shell: 'allowlist' }).approvedBridgePorts).toEqual(['shell'])
    expect(writePackage({ shell: 'full' }).approvedBridgePorts).toEqual([])
  })

  it('projects the agents ports only for the namespaces the manifest declares', () => {
    expect(writePackage({ system: ['agents'] }).approvedBridgePorts).toEqual(['agents'])
    expect(writePackage({ system: ['fs', 'agents', 'agentMessages'] }).approvedBridgePorts)
      .toEqual(['filesystem', 'agents', 'agent-message-bodies'])
  })

  it('keeps the projection and consent key of a package without shell exactly as before', () => {
    const spec = writePackage({ system: ['fs'] })
    expect(spec.approvedBridgePorts).toEqual(['filesystem'])
    expect(spec.thirdParty).not.toHaveProperty('shell')
    expect(backendPermissionsKey(spec)).toBe(
      '{"system":["fs"],"shell":null,"methods":["files.search"],"events":["files.indexProgress"]}',
    )
  })

  // 0.2.53 backend network: a package that does not declare
  // permissions.network.backend projects exactly what it did before.
  it('keeps the projection and consent key of a package without network.backend exactly as before', () => {
    for (const network of [undefined, { hosts: ['api.example.com'] }]) {
      const spec = writePackage({ system: ['fs'], shell: 'allowlist', ...(network ? { network } : {}) })
      expect(spec.approvedBridgePorts).toEqual(['filesystem', 'shell'])
      expect(spec.thirdParty).not.toHaveProperty('networkHosts')
      expect(backendPermissionsKey(spec)).toBe(
        '{"system":["fs"],"shell":"allowlist","methods":["files.search"],"events":["files.indexProgress"]}',
      )
    }
  })

  it('projects the network port and binds the consent to the hosts for network.backend', () => {
    const spec = writePackage({ system: ['fs'], network: { hosts: ['b.example.com', 'a.example.com'], backend: true } })
    expect(spec.approvedBridgePorts).toEqual(['filesystem', 'network'])
    expect(spec.thirdParty.networkHosts).toEqual(['b.example.com', 'a.example.com'])
    expect(backendPermissionsKey(spec)).toBe(
      '{"system":["fs"],"shell":null,"methods":["files.search"],"events":["files.indexProgress"],"networkHosts":["a.example.com","b.example.com"]}',
    )
  })

  it('leaves every official plugin without backend network', () => {
    const fixtures = join(process.cwd(), 'tests', 'fixtures')
    const manifests = readdirSync(fixtures)
      .filter((name) => name.startsWith('navide-'))
      .map((name) => join(fixtures, name, 'manifest.json'))
      .filter((path) => existsSync(path))
    expect(manifests.length).toBeGreaterThanOrEqual(4)
    for (const path of manifests) {
      const raw = JSON.parse(readFileSync(path, 'utf8'))
      expect(raw.permissions?.network?.backend, path).toBeUndefined()
    }
    // A first-party backend's ports come from its declared system permissions,
    // and no permission maps to the network port.
    expect(Object.keys(FIRST_PARTY_PORT_NAMESPACE)).not.toContain('network')
  })

  it('never projects a backend that declares no methods', () => {
    writePackage()
    const raw = JSON.parse(readFileSync(join(packageDir, 'manifest.json'), 'utf8'))
    delete raw.backend.methods
    writeFileSync(join(packageDir, 'manifest.json'), JSON.stringify(raw))
    expect(thirdPartyBackendLaunchSpec({
      pluginId: 'acme.indexer', packageVersion: '1.0.0', packageDir, views: [],
      backend: { entryFile: join(packageDir, 'backend', 'acme-indexer'), protocolVersion: 1, activation: 'startup' },
    })).toBeNull()
  })
})

describe.skipIf(POSIX_SANDBOX_SKIPPED)('admission', () => {
  it('is on by default for a switch the user never set', () => {
    expect(new NativeBackendStore(join(root, 'fresh-store')).isEnabled()).toBe(true)
  })

  it('off means off: no prompt, no spawn, never re-enabled', async () => {
    store.setEnabled(false)
    const spec = writePackage()
    const { instance, spawnImpl } = controller({ promptConsent: allow })
    const error = await refusal(instance.admit(spec))
    expect(error.message).toBe('third-party native backends are turned off')
    expect(allow).not.toHaveBeenCalled()
    expect(store.isEnabled()).toBe(false)
    expect(spawnImpl).not.toHaveBeenCalled()
  })

  it('never prompts without a prompt handler', async () => {
    const { instance, spawnImpl } = controller()
    await instance.admit(writePackage({}, 'binary-v1'))
    expect((await refusal(instance.admit(writePackage({}, 'binary-v2')))).message).toBe('the native backend has not been allowed')
    expect(spawnImpl).not.toHaveBeenCalled()
  })

  it('treats the install as consent: a fresh package binds without a prompt, through sandbox-exec', async () => {
    const spec = writePackage({ system: ['fs'] })
    const onConsentGranted = vi.fn()
    const { instance, spawnImpl } = controller({ promptConsent: allow, onConsentGranted })
    const admission = await instance.admit(spec, root)
    expect(allow).not.toHaveBeenCalled()
    expect(onConsentGranted).toHaveBeenCalledWith('acme.indexer')
    expect(store.isEnabled()).toBe(true)
    expect(store.record('acme.indexer').consent?.permissionsKey).toBe(backendPermissionsKey(spec))
    expect(admission.workspaceRoot).toBe(root)
    await admission.beforeSpawn()
    admission.spawnProcess(spec.entryFile, { env: { PATH: '/usr/bin' } })
    expect(spawnImpl).toHaveBeenCalledWith(
      SANDBOX_EXEC_PATH,
      ['-p', expect.stringContaining('(deny default)'), realpathSync(spec.entryFile)],
      expect.objectContaining({ shell: false, env: expect.objectContaining({ HOME: realpathSync(instance.dataDirFor('acme.indexer')) }) }),
    )
    expect(statSync(instance.dataDirFor('acme.indexer')).mode & 0o777).toBe(0o700)

    await instance.admit(spec)
    expect(allow).not.toHaveBeenCalled()
  })

  it('does not ask again in the same session after "Not now" on a changed backend', async () => {
    const { instance } = controller({ promptConsent: deny })
    await instance.admit(writePackage({}, 'binary-v1'))
    const first = store.record('acme.indexer').consent
    const changed = writePackage({}, 'binary-v2')
    await refusal(instance.admit(changed))
    await refusal(instance.admit(changed))
    expect(deny).toHaveBeenCalledTimes(1)
    expect(store.record('acme.indexer').consent).toEqual(first)
    // 0.2.32: the "not now" is saved, so clearing the session's answers
    // (re-enabling the plugin) does not ask again; Allow does.
    instance.resetFailures('acme.indexer')
    await refusal(instance.admit(changed))
    expect(deny).toHaveBeenCalledTimes(1)
  })

  it('T4: no answer on the card is not saved as "not now": the next start asks again', async () => {
    const noAnswer = vi.fn(async (): Promise<boolean | null> => null)
    const { instance } = controller({ promptConsent: noAnswer })
    await instance.admit(writePackage({}, 'binary-v1'))
    const changed = writePackage({}, 'binary-v2')
    expect((await refusal(instance.admit(changed))).message).toBe('the user did not allow the native backend')
    expect(store.record('acme.indexer').consentDeclined).toBeUndefined()
    await refusal(instance.admit(changed))
    expect(noAnswer).toHaveBeenCalledTimes(2)
  })

  it('asks again, instead of counting the install, once a consent was taken away; uninstall resets that', async () => {
    const { instance } = controller({ promptConsent: deny })
    const spec = writePackage()
    await instance.admit(spec)
    store.forgetGrants('acme.indexer')
    expect((await refusal(instance.admit(spec))).message).toBe('the user did not allow the native backend')
    expect(deny).toHaveBeenCalledTimes(1)
    expect(deny.mock.calls[0][0]).toMatchObject({ update: false })
    store.grantConsent('acme.indexer', { binarySha256: 'b'.repeat(64), permissionsKey: '{}', packageVersion: '1.0.0' })
    store.revokeConsent('acme.indexer')
    instance.resetFailures('acme.indexer')
    await refusal(instance.admit(spec))
    expect(deny).toHaveBeenCalledTimes(2)
    // Removed, then installed again through the dialog: a new disclosure.
    store.forget('acme.indexer')
    store.noteInstallConsent('acme.indexer', '1.0.0')
    await instance.admit(spec)
    expect(deny).toHaveBeenCalledTimes(2)
  })

  it('asks once for a package installed before 0.2.31, which has no install record', async () => {
    store.forget('acme.indexer')
    const { instance } = controller({ promptConsent: allow })
    const spec = writePackage()
    await instance.admit(spec)
    expect(allow).toHaveBeenCalledTimes(1)
    expect(allow.mock.calls[0][0]).toMatchObject({ update: false })
    await instance.admit(spec)
    expect(allow).toHaveBeenCalledTimes(1)
  })

  it('asks for a version no install dialog showed (a rollback or an agent update)', async () => {
    store.forget('acme.indexer')
    store.noteInstallConsent('acme.indexer', '0.9.0')
    const { instance } = controller({ promptConsent: deny })
    await refusal(instance.admit(writePackage()))
    expect(deny).toHaveBeenCalledTimes(1)
  })

  it('asks when a record carries both a revoke and an install consent (an edited file)', async () => {
    writeFileSync(join(root, 'store', 'native-backends.json'), JSON.stringify({
      schemaVersion: 1, enabled: true,
      plugins: { 'acme.indexer': { consentRevoked: true, installConsent: { packageVersion: '1.0.0' } } },
    }), { mode: 0o600 })
    store = new NativeBackendStore(join(root, 'store'))
    const { instance } = controller({ promptConsent: deny })
    await refusal(instance.admit(writePackage()))
    expect(deny).toHaveBeenCalledTimes(1)
  })

  it('an install dialog after a revoke is a new disclosure: the next start binds without a prompt', async () => {
    const { instance } = controller({ promptConsent: deny })
    store.revokeConsent('acme.indexer')
    expect(store.record('acme.indexer')).not.toHaveProperty('installConsent')
    store.noteInstallConsent('acme.indexer', '1.0.0')
    await instance.admit(writePackage())
    expect(deny).not.toHaveBeenCalled()
  })

  it('asks before the bind when an update changes the backend binary, and marks it as an update', async () => {
    const { instance } = controller({ promptConsent: allow })
    await instance.admit(writePackage({}, 'binary-v1'))
    expect(allow).not.toHaveBeenCalled()
    const changed = writePackage({}, 'binary-v2')
    expect((await instance.status(changed)).status).toBe('needs-consent')
    expect((await instance.status(changed)).changedSinceConsent).toBe(true)
    await instance.admit(changed)
    expect(allow).toHaveBeenCalledTimes(1)
    expect(allow.mock.calls[0][0]).toMatchObject({ update: true })
  })

  it('binds consent to the whole package: any changed file asks again', async () => {
    const { instance } = controller({ promptConsent: allow })
    const spec = writePackage()
    mkdirSync(join(packageDir, 'frontend'), { recursive: true })
    writeFileSync(join(packageDir, 'frontend', 'index.html'), '<p>v1</p>')
    // An innocuous-looking asset a loader could decode into a library.
    writeFileSync(join(packageDir, 'frontend', 'asset.bin'), Buffer.from('payload-v1'), { mode: 0o644 })
    await instance.admit(spec)
    expect(allow).not.toHaveBeenCalled()
    await instance.admit(spec)
    expect(allow).not.toHaveBeenCalled()

    writeFileSync(join(packageDir, 'frontend', 'asset.bin'), Buffer.from('payload-v2'))
    await instance.admit(spec)
    expect(allow).toHaveBeenCalledTimes(1)

    writeFileSync(join(packageDir, 'frontend', 'index.html'), '<p>v2</p>')
    await instance.admit(spec)
    expect(allow).toHaveBeenCalledTimes(2)

    writeFileSync(join(packageDir, 'frontend', 'script.py'), 'print(1)')
    await instance.admit(spec)
    expect(allow).toHaveBeenCalledTimes(3)

    mkdirSync(join(packageDir, 'frontend', 'payload_4a5f'))
    await instance.admit(spec)
    expect(allow).toHaveBeenCalledTimes(4)

    // Files the Host writes into the package directory do not count.
    writeFileSync(join(packageDir, '.navide-registry-receipt.json'), '{}')
    writeFileSync(join(packageDir, '.navide-receipt.json'), '{}')
    await instance.admit(spec)
    expect(allow).toHaveBeenCalledTimes(4)
  })

  it('re-checks the switches after hashing: a stop during the digest refuses the spawn', async () => {
    for (const flip of [
      (instance: ThirdPartyBackendController) => instance.setDisabled('acme.indexer', true),
      (instance: ThirdPartyBackendController) => instance.setEnabled(false),
    ]) {
      store.setEnabled(true)
      store.setDisabled('acme.indexer', false)
      let flipDuringDigest = false
      let instance!: ThirdPartyBackendController
      const spawnImpl = vi.fn(() => ({ pid: undefined, once: vi.fn() }))
      ;({ instance } = controller({
        spawnImpl: spawnImpl as never,
        digestBackend: async () => {
          if (flipDuringDigest) await flip(instance)
          return 'digest-1'
        },
      }))
      const spec = writePackage()
      // Consent for exactly the digest this test hashes to.
      store.grantConsent('acme.indexer', { binarySha256: 'digest-1', permissionsKey: backendPermissionsKey(spec), packageVersion: '1.0.0' })
      const admission = await instance.preflightAdmission(spec)
      expect(admission).not.toBeNull()
      flipDuringDigest = true
      await refusal(admission!.beforeSpawn())
      expect(await instance.preflightAdmission(spec)).toBeNull()
      expect(spawnImpl).not.toHaveBeenCalled()
    }
  })

  it('sweeps escapees asynchronously before each spawn and the whole sandbox after the child exits', async () => {
    const listeners = new Map<string, () => void>()
    const killSandbox = vi.fn()
    const sweepEscapees = vi.fn(async () => [])
    const { instance } = controller({
      promptConsent: allow,
      killSandbox,
      sweepEscapees,
      spawnImpl: (() => ({ pid: 42, once: (event: string, listener: () => void) => listeners.set(event, listener) })) as never,
    })
    const spec = writePackage()
    const admission = await instance.admit(spec)
    await admission.beforeSpawn()
    expect(sweepEscapees).toHaveBeenCalledWith(expect.objectContaining({
      packageDir: realpathSync(packageDir), names: new Set(['acme-indexer']),
    }))
    admission.spawnProcess(spec.entryFile, {})
    expect(killSandbox).not.toHaveBeenCalled()
    listeners.get('exit')!()
    expect(killSandbox).toHaveBeenCalledWith(42, expect.objectContaining({ packageDir: realpathSync(packageDir) }))
  })

  it('asks again when the declared permissions or methods change', async () => {
    const { instance } = controller({ promptConsent: allow })
    await instance.admit(writePackage({ methods: ['files.search'] }))
    await instance.admit(writePackage({ methods: ['files.search', 'files.delete'] }))
    await instance.admit(writePackage({ methods: ['files.search', 'files.delete'], system: ['fs'] }))
    expect(allow).toHaveBeenCalledTimes(2)
    expect(allow.mock.calls.every(([prompt]) => prompt.update === true)).toBe(true)
  })

  it('refuses a changed binary at respawn time even after admission', async () => {
    const { instance } = controller({ promptConsent: allow })
    const admission = await instance.admit(writePackage({}, 'binary-v1'))
    writeFileSync(join(packageDir, 'backend', 'acme-indexer'), 'tampered')
    await refusal(admission.beforeSpawn())
  })

  it('refuses without prompting when the sandbox is unavailable', async () => {
    const spec = writePackage()
    const { instance } = controller({
      promptConsent: allow,
      probe: { platform: 'linux', sandboxExec: () => null, bubblewrap: () => null },
    })
    const error = await refusal(instance.admit(spec))
    expect(error.message).toContain('bubblewrap')
    expect(allow).not.toHaveBeenCalled()
    expect((await instance.status(spec)).status).toBe('sandbox-unavailable')
    store.setEnabled(false)
    expect((await instance.status(spec)).status).toBe('disabled-globally')
  })

  it('refuses a backend that declares full shell access', async () => {
    const spec = writePackage({ shell: 'full' })
    const { instance } = controller({ promptConsent: allow })
    expect((await refusal(instance.admit(spec))).message).toContain('full shell')
    expect(allow).not.toHaveBeenCalled()
    expect((await instance.status(spec)).status).toBe('shell-not-allowed')
  })

  it('names the refusing gate on the error, as the status row does (#641 L2/L3)', async () => {
    // Only a NativeBackendRefusal's fixed message reaches the user; its
    // status picks the localized wording and whether "allow" is offered.
    const shell = writePackage({ shell: 'full' })
    const { instance } = controller({ promptConsent: deny })
    const full = await refusal(instance.admit(shell))
    expect(full).toBeInstanceOf(NativeBackendRefusal)
    expect((full as NativeBackendRefusal).status).toBe('shell-not-allowed')

    const spec = writePackage({}, 'binary-v1')
    await instance.admit(spec)
    const declined = await refusal(instance.admit(writePackage({}, 'binary-v2')))
    expect(declined.message).toBe('the user did not allow the native backend')
    expect((declined as NativeBackendRefusal).status).toBe('needs-consent')

    store.setEnabled(false)
    const off = await refusal(instance.admit(spec))
    expect((off as NativeBackendRefusal).status).toBe('disabled-globally')
    expect((await instance.status(spec)).status).toBe('disabled-globally')
  })

  it('admits a freshly installed backend with shell: allowlist without a prompt (the install disclosed it)', async () => {
    const spec = writePackage({ system: ['fs'], shell: 'allowlist' })
    const { instance, spawnImpl } = controller({ promptConsent: allow })
    const admission = await instance.admit(spec, root)
    expect(allow).not.toHaveBeenCalled()
    expect(store.record('acme.indexer').consent?.permissionsKey).toBe(backendPermissionsKey(spec))
    expect(admission.workspaceRoot).toBe(root)
    admission.spawnProcess(spec.entryFile, {})
    expect(spawnImpl).toHaveBeenCalledTimes(1)
    expect(await instance.status(spec)).toMatchObject({ status: 'ready', shell: 'allowlist' })
    expect(await instance.status(writePackage({ system: ['fs'] }))).not.toHaveProperty('shell')
  })

  it('asks again when an update adds shell, and the prompt marks it as an update', async () => {
    const { instance } = controller({ promptConsent: allow })
    await instance.admit(writePackage({ system: ['fs'] }))
    expect(allow).not.toHaveBeenCalled()
    const withShell = writePackage({ system: ['fs'], shell: 'allowlist' })
    expect((await instance.status(withShell))).toMatchObject({ status: 'needs-consent', changedSinceConsent: true })
    await refusal(instance.admit(withShell, undefined, { prompt: false }))
    await instance.admit(withShell)
    expect(allow).toHaveBeenCalledTimes(1)
    expect(allow).toHaveBeenLastCalledWith(expect.objectContaining({ shell: 'allowlist', update: true }))
    await refusal(instance.admit(writePackage({ system: ['fs'] }), undefined, { prompt: false }))
  })
})

describe('Windows without its sandbox', () => {
  // Host-independent: a Windows spec with Windows paths, as the Host builds it there.
  const root = win32.join('C:\\', 'Users', 'me', 'AppData', 'Roaming', 'Navide')
  const windowsSpec = {
    pluginId: 'acme.indexer',
    packageVersion: '1.0.0',
    packageDir: win32.join(root, 'plugins', 'acme.indexer'),
    entryFile: win32.join(root, 'plugins', 'acme.indexer', 'backend', 'acme-indexer.exe'),
    protocolVersion: 1,
    activation: 'startup',
    approvedMethods: ['files.search'],
    agentMethods: [],
    approvedEvents: [],
    approvedBridgePorts: [],
    thirdParty: { name: 'Indexer', system: [] },
  } as ThirdPartyLaunchSpec
  const WINDOWS: BackendSandboxProbe = { platform: 'win32', sandboxExec: () => null, bubblewrap: () => null }

  it('reports "turned off" while the switch is off, and "sandbox unavailable" when on - never a sandbox path error', async () => {
    const { instance, spawnImpl } = controller({ promptConsent: allow, probe: WINDOWS, digestBackend: async () => 'digest' })
    store.setEnabled(false)
    expect((await refusal(instance.admit(windowsSpec))).message).toBe('third-party native backends are turned off')
    store.setEnabled(true)
    expect((await refusal(instance.admit(windowsSpec))).message).toBe('the Windows sandbox (AppContainer) is unavailable on this system')
    expect(allow).not.toHaveBeenCalled()
    expect(spawnImpl).not.toHaveBeenCalled()
    expect(await instance.preflightAdmission(windowsSpec)).toBeNull()
  })
})

// 0.2.53 backend network on Windows: the Host bridge, never a sandbox opening.
describe('backend network under the Windows sandbox', () => {
  it('grants the AppContainer no capability for a package that declares network.backend', () => {
    const spec = writePackage({ system: ['fs'], network: { hosts: ['api.example.com'], backend: true } })
    expect(spec.approvedBridgePorts).toContain('network')
    // The launch never asks the sandbox for network: the child stays off it.
    expect(appContainerCapabilities({})).toEqual([])
    expect(appContainerCapabilities({ network: 'none' })).toEqual([])
  })

  it('serves the network port through the bridge of a Windows admission', async () => {
    const run = vi.fn(async () => ({ status: 204 }))
    const probe: BackendSandboxProbe = {
      platform: 'win32', sandboxExec: () => null, bubblewrap: () => null, windowsSandbox: () => 'C:\\bin\\navide-sandbox.exe',
    }
    const { instance } = controller({ promptConsent: allow, probe, networkPort: () => ({ run }), digestBackend: async () => 'digest' })
    const spec = writePackage({ network: { hosts: ['api.example.com'], backend: true } })
    const admission = await instance.admit(spec).catch((error: unknown) => error)
    // Admission itself is C1's; whichever way the sandbox paths resolve on this
    // host, the bridge it hands the supervisor is the same dispatcher.
    const dispatcher = admission instanceof Error
      ? (instance as unknown as { packageBridgeDispatcher(spec: ThirdPartyLaunchSpec): { dispatch: Function } }).packageBridgeDispatcher(spec)
      : (admission as { bridgeDispatcher: { dispatch: Function } }).bridgeDispatcher
    if (admission instanceof Error) store.grantConsent('acme.indexer', { binarySha256: 'digest', permissionsKey: backendPermissionsKey(spec), packageVersion: '1.0.0' })
    const call = {
      id: 'bridge:1', origin: { kind: 'call' as const, requestId: 'r' }, port: 'network' as never, operation: 'fetch',
      arguments: { url: 'https://api.example.com/' },
    }
    const ctx = {
      runtime: {
        pluginId: 'acme.indexer', packageVersion: '1.0.0', workspaceId: 'ws', instanceId: 'i',
        contributionKey: 'k', hostWindowId: 'w', initiator: { kind: 'user', id: 'u' } as never,
      },
      requestId: 'bridge:1', signal: new AbortController().signal, emit: vi.fn(),
    }
    await expect(dispatcher.dispatch(call, ctx)).resolves.toEqual({ status: 204 })
    expect(run).toHaveBeenCalledWith(
      { pluginId: 'acme.indexer', packageVersion: '1.0.0', hosts: ['api.example.com'] }, 'fetch', { url: 'https://api.example.com/' }, ctx,
    )
  })
})

describe('removing a plugin undoes its Windows sandbox', () => {
  it('revokes the container on the data directory and surviving developer folders, then deletes it', async () => {
    const removeAppContainer = vi.fn(async () => true)
    const probe: BackendSandboxProbe = {
      platform: 'win32', sandboxExec: () => null, bubblewrap: () => null, windowsSandbox: () => 'C:\\bin\\navide-sandbox.exe',
    }
    const { instance } = controller({ probe, removeAppContainer })
    const dataDir = instance.dataDirFor('acme.indexer')
    await instance.forgetSandbox('acme.indexer', [root, join(root, 'missing-folder')])
    expect(removeAppContainer).toHaveBeenCalledTimes(1)
    const [helper, container, paths] = removeAppContainer.mock.calls[0] as unknown as [string, string, string[]]
    expect(helper).toBe('C:\\bin\\navide-sandbox.exe')
    expect(container).toBe(appContainerName(dataDir))
    // A folder that no longer exists is left out; the data path always goes.
    expect(paths).toEqual([dataDir, realpathSync(root)])
  })

  it('does nothing off Windows or without the helper, and never fails the removal', async () => {
    const removeAppContainer = vi.fn(async () => false)
    await controller({ removeAppContainer }).instance.forgetSandbox('acme.indexer')
    await controller({
      probe: { platform: 'win32', sandboxExec: () => null, bubblewrap: () => null, windowsSandbox: () => null },
      removeAppContainer,
    }).instance.forgetSandbox('acme.indexer')
    expect(removeAppContainer).not.toHaveBeenCalled()
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => undefined)
    const failing = vi.fn(async () => { throw new Error('boom') })
    await expect(controller({
      probe: { platform: 'win32', sandboxExec: () => null, bubblewrap: () => null, windowsSandbox: () => 'h.exe' },
      removeAppContainer: failing as never,
    }).instance.forgetSandbox('acme.indexer')).resolves.toBeUndefined()
    expect(warn).toHaveBeenCalledWith(expect.stringContaining('was not fully removed'))
    warn.mockRestore()
  })
})

// Host-independent: every refusal below happens before any sandbox path work.
describe('kill switches when the decision cannot be saved', () => {
  function failingSaves() {
    return vi.spyOn(OwnerOnlyJsonPersistence.prototype, 'write').mockImplementation(() => {
      throw new Error('ENOSPC: no space left on device')
    })
  }

  it('turning the global switch off still stops every child and refuses, and reports the error', async () => {
    const stopBackends = vi.fn(async () => undefined)
    const { instance } = controller({ promptConsent: allow, stopBackends, digestBackend: async () => 'digest' })
    const spec = writePackage()
    const write = failingSaves()
    try {
      await expect(instance.setEnabled(false)).rejects.toThrow('ENOSPC')
      expect(stopBackends).toHaveBeenCalledWith(null)
      expect(store.isEnabled()).toBe(false)
      expect((await refusal(instance.admit(spec))).message).toBe('third-party native backends are turned off')
      expect(await instance.preflightAdmission(spec)).toBeNull()
      expect(allow).not.toHaveBeenCalled()
    } finally {
      write.mockRestore()
    }
  })

  it('disabling one plugin still stops it and refuses, and reports the error', async () => {
    const stopBackends = vi.fn(async () => undefined)
    const { instance } = controller({ promptConsent: allow, stopBackends, digestBackend: async () => 'digest' })
    const spec = writePackage()
    const write = failingSaves()
    try {
      await expect(instance.setDisabled('acme.indexer', true)).rejects.toThrow('ENOSPC')
      expect(stopBackends).toHaveBeenCalledWith('acme.indexer')
      expect(store.record('acme.indexer').disabled).toBe(true)
      expect((await refusal(instance.admit(spec))).message).toBe('the native backend is disabled for this plugin')
      expect(allow).not.toHaveBeenCalled()
    } finally {
      write.mockRestore()
    }
  })

  it('retries a failed "off" save, and says nothing is unsaved once one lands (#642 L2)', async () => {
    const { instance } = controller({ stopBackends: vi.fn(async () => undefined) })
    let failures = 2
    const real = OwnerOnlyJsonPersistence.prototype.write
    const write = vi.spyOn(OwnerOnlyJsonPersistence.prototype, 'write').mockImplementation(function (this: OwnerOnlyJsonPersistence, ...args) {
      if (failures-- > 0) throw new Error('ENOSPC: no space left on device')
      return real.apply(this, args)
    })
    try {
      await instance.setEnabled(false)
      expect(write).toHaveBeenCalledTimes(3)
      expect(store.offUnsaved()).toBe(false)
      expect(new NativeBackendStore(join(root, 'store')).isEnabled()).toBe(false)
    } finally {
      write.mockRestore()
    }
  })

  it('keeps saying "off" is unsaved after the bounded retries, until a save lands (#642 L2)', async () => {
    const { instance } = controller({ stopBackends: vi.fn(async () => undefined) })
    const write = failingSaves()
    try {
      await expect(instance.setEnabled(false)).rejects.toThrow('ENOSPC')
      expect(write).toHaveBeenCalledTimes(4)
      expect(store.isEnabled()).toBe(false)
      expect(store.offUnsaved()).toBe(true)
    } finally {
      write.mockRestore()
    }
    await instance.setEnabled(false)
    expect(store.offUnsaved()).toBe(false)
  })

  it('turning things on still takes effect only once saved', async () => {
    store.setEnabled(false)
    const { instance } = controller({ promptConsent: allow })
    const write = failingSaves()
    try {
      await expect(instance.setEnabled(true)).rejects.toThrow('ENOSPC')
      expect(store.isEnabled()).toBe(false)
    } finally {
      write.mockRestore()
    }
  })
})

describe.skipIf(POSIX_SANDBOX_SKIPPED)('kill switches', () => {
  it('turning the global switch off stops every third-party child and blocks respawn', async () => {
    const stopBackends = vi.fn(async () => undefined)
    const { instance } = controller({ promptConsent: allow, stopBackends })
    const admission = await instance.admit(writePackage())
    await instance.setEnabled(false)
    expect(stopBackends).toHaveBeenCalledWith(null)
    await refusal(admission.beforeSpawn())
  })

  it('disabling one plugin stops it and refuses without prompting', async () => {
    const stopBackends = vi.fn(async () => undefined)
    const { instance } = controller({ promptConsent: allow, stopBackends })
    const spec = writePackage()
    const admission = await instance.admit(spec)
    await instance.setDisabled('acme.indexer', true)
    expect(stopBackends).toHaveBeenCalledWith('acme.indexer')
    await refusal(admission.beforeSpawn())
    await refusal(instance.admit(spec))
    expect(allow).not.toHaveBeenCalled()
    expect((await instance.status(spec)).status).toBe('disabled')
    await instance.setDisabled('acme.indexer', false)
    await instance.admit(spec)
  })
})

describe.skipIf(POSIX_SANDBOX_SKIPPED)('crash breaker and resource violations', () => {
  it('restarts with backoff, then stays down until the user allows it again', async () => {
    let now = 0
    const { instance } = controller({ promptConsent: allow, now: () => now })
    const spec = writePackage()
    const admission = await instance.admit(spec)
    expect(BACKEND_RESTART_DELAYS_MS.map(() => admission.noteFailure())).toEqual([...BACKEND_RESTART_DELAYS_MS])
    expect(admission.noteFailure()).toBeNull()
    expect((await instance.status(spec)).status).toBe('stopped-after-crashes')
    await refusal(admission.beforeSpawn())
    await instance.allow(spec)
    expect((await instance.status(spec)).status).toBe('ready')
    now += 1
    expect(admission.noteFailure()).toBe(BACKEND_RESTART_DELAYS_MS[0])
  })

  it('backs off 1 s, 2 s, 4 s … up to 5 minutes', () => {
    expect([1, 2, 3, 4].map(backendRestartDelay)).toEqual([1_000, 2_000, 4_000, 8_000])
    expect(backendRestartDelay(9)).toBe(256_000)
    expect(backendRestartDelay(10)).toBe(BACKEND_RESTART_MAX_DELAY_MS)
    expect(backendRestartDelay(500)).toBe(BACKEND_RESTART_MAX_DELAY_MS)
  })

  it('restarts however often a backend fails when no limit is set', () => {
    const failures = new Map<string, number[]>()
    for (let index = 0; index < 50; index += 1) {
      expect(noteBackendFailure(failures, 'acme.x', index * 1_000, null)).not.toBeNull()
    }
    expect(noteBackendFailure(failures, 'acme.y', 0, 2)).toBe(1_000)
    expect(noteBackendFailure(failures, 'acme.y', 1, 2)).toBe(2_000)
    expect(noteBackendFailure(failures, 'acme.y', 2, 2)).toBeNull()
  })

  it('tells the user once when a backend keeps crashing, and keeps restarting it', async () => {
    setPluginLimitSettingsReader(() => ({}))
    try {
      let now = 0
      const onRepeatedCrashes = vi.fn()
      const { instance } = controller({ promptConsent: allow, now: () => now, onRepeatedCrashes })
      const spec = writePackage()
      const admission = await instance.admit(spec)
      for (let index = 0; index < BACKEND_CRASH_NOTICE_AFTER + 5; index += 1) {
        expect(admission.noteFailure()).not.toBeNull()
        now += 1
      }
      expect(onRepeatedCrashes).toHaveBeenCalledTimes(1)
      expect(onRepeatedCrashes).toHaveBeenCalledWith({ pluginId: spec.pluginId, name: spec.thirdParty.name })
      expect((await instance.status(spec)).status).not.toBe('stopped-after-crashes')
    } finally {
      setPluginLimitSettingsReader(() => ({ 'agentTeam.plugins.backendRestarts': 3 }))
    }
  })

  it('forgets failures outside the crash window', async () => {
    let now = 0
    const { instance } = controller({ promptConsent: allow, now: () => now })
    const admission = await instance.admit(writePackage())
    for (let index = 0; index < 10; index += 1) {
      expect(admission.noteFailure()).toBe(BACKEND_RESTART_DELAYS_MS[0])
      now += 11 * 60_000
    }
  })

  // Plan B watchdog option C (contract 5.2).
  describe('resource notices', () => {
    function realWatch(rss: () => number) {
      const killed: number[] = []
      const deps = {
        listProcesses: async () => [{ pid: 42, ppid: 1, rssBytes: rss(), cpuMs: 0 }],
        dataDirBytes: async () => 0,
        kill: (pid: number) => killed.push(pid),
        now: () => 0,
        setInterval: () => 'handle',
        clearInterval: vi.fn(),
      }
      let watch: BackendResourceWatch | undefined
      const watchResources = (pid: number, dir: string, onViolation: (v: ResourceViolation) => void, notify?: ResourceNotifyMode) => {
        watch = watchBackendResources(pid, dir, onViolation, { ...DEFAULT_BACKEND_RESOURCE_LIMITS, dataSampleEvery: 1 }, deps, undefined, notify)
        return watch
      }
      return { killed, watchResources, sample: () => watch!.sample() }
    }

    async function running(options: Partial<ConstructorParameters<typeof ThirdPartyBackendController>[0]>) {
      const { instance } = controller({ promptConsent: allow, spawnImpl: (() => ({ pid: 42, once: vi.fn() })) as never, ...options })
      const spec = writePackage()
      const admission = await instance.admit(spec)
      admission.spawnProcess(spec.entryFile, {})
      return { instance, spec }
    }

    it('over a threshold: tells the user and records it, but does not stop the backend', async () => {
      const w = realWatch(() => 600 * 1024 * 1024)
      const decisions: unknown[] = []
      const changed = vi.fn()
      const { instance, spec } = await running({
        watchResources: w.watchResources, recordResourceDecision: (row) => decisions.push(row), onResourceNoticesChanged: changed,
      })
      await w.sample()
      await w.sample()
      expect(w.killed).toEqual([])
      expect(instance.resourceNotices()).toEqual([expect.objectContaining({
        pluginId: 'acme.indexer', name: expect.any(String), packageVersion: '1.0.0', item: 'memory', usage: 600 * 1024 * 1024, threshold: 512 * 1024 * 1024,
      })])
      expect(changed).toHaveBeenCalled()
      expect(decisions).toEqual([expect.objectContaining({ plugin_id: 'acme.indexer', item: 'memory', decision: 'notified' })])
      expect((await instance.status(spec)).lastViolation).toBeUndefined()
    })

    it('Stop ends it exactly like the automatic stop did (whole tree killed, lastViolation)', async () => {
      const w = realWatch(() => 600 * 1024 * 1024)
      const decisions: Array<Record<string, unknown>> = []
      const { instance, spec } = await running({ watchResources: w.watchResources, recordResourceDecision: (row) => decisions.push(row as never) })
      await w.sample()
      await w.sample()
      const [notice] = instance.resourceNotices()
      expect(await instance.answerResourceNotice(notice.id, 'terminate')).toBe(true)
      expect(w.killed).toEqual([42])
      expect((await instance.status(spec)).lastViolation).toBe('memory')
      expect(instance.resourceNotices()).toEqual([])
      expect(decisions.map((row) => row.decision)).toEqual(['notified', 'terminate'])
    })

    it('Keep running records the choice, keeps the backend and tells again only at twice the level', async () => {
      let rss = 600 * 1024 * 1024
      const w = realWatch(() => rss)
      const decisions: Array<Record<string, unknown>> = []
      const { instance } = await running({ watchResources: w.watchResources, recordResourceDecision: (row) => decisions.push(row as never) })
      await w.sample()
      await w.sample()
      const [notice] = instance.resourceNotices()
      expect(await instance.answerResourceNotice(notice.id, 'continue')).toBe(true)
      expect(instance.resourceNotices()).toEqual([])
      rss = 1100 * 1024 * 1024
      await w.sample()
      await w.sample()
      expect(instance.resourceNotices()).toEqual([])
      rss = 1300 * 1024 * 1024
      await w.sample()
      await w.sample()
      expect(instance.resourceNotices()).toEqual([expect.objectContaining({ item: 'memory', threshold: 1200 * 1024 * 1024 })])
      expect(w.killed).toEqual([])
      expect(decisions.map((row) => row.decision)).toEqual(['notified', 'continue', 'notified'])
      expect(decisions[1]).toMatchObject({ item: 'memory', usage: 600 * 1024 * 1024, threshold: 512 * 1024 * 1024 })
    })

    it('a failed record never holds up the choice', async () => {
      const w = realWatch(() => 600 * 1024 * 1024)
      const { instance } = await running({ watchResources: w.watchResources, recordResourceDecision: () => { throw new Error('backend down') } })
      await w.sample()
      await w.sample()
      const [notice] = instance.resourceNotices()
      expect(await instance.answerResourceNotice(notice.id, 'terminate')).toBe(true)
      expect(w.killed).toEqual([42])
    })

    it('lists each running backend\'s usage against its thresholds, and forgets it when it exits', async () => {
      const w = realWatch(() => 600 * 1024 * 1024)
      let exit: (() => void) | undefined
      const { instance } = controller({
        promptConsent: allow,
        spawnImpl: (() => ({ pid: 42, once: (_event: string, listener: () => void) => { exit = listener } })) as never,
        watchResources: w.watchResources,
      })
      const spec = writePackage()
      const admission = await instance.admit(spec)
      admission.spawnProcess(spec.entryFile, {})
      await w.sample()
      await w.sample()
      expect(instance.resourceStatus()).toEqual([expect.objectContaining({
        pluginId: 'acme.indexer', name: expect.any(String), packageVersion: '1.0.0',
        usage: expect.objectContaining({ memory: 600 * 1024 * 1024 }), waiting: ['memory'],
      })])
      exit!()
      expect(instance.resourceStatus()).toEqual([])
    })

    it('passes this view\'s pending stdout to the watch, with the default threshold (review M2 on #375)', async () => {
      const seen: Array<ResourceNotifyMode | undefined> = []
      const stdoutPendingBytes = vi.fn(() => 42)
      const { instance } = controller({
        promptConsent: allow,
        spawnImpl: (() => ({ pid: 42, once: vi.fn() })) as never,
        stdoutPendingBytes,
        watchResources: (_pid, _dir, _onViolation, notify) => {
          seen.push(notify)
          return { dispose: vi.fn(), sample: async () => null, terminate: async (item: ResourceViolation) => item, keepRunning: () => 0 }
        },
      })
      const spec = writePackage()
      const admission = await instance.admit(spec, undefined, { instanceId: 'view-1' })
      admission.spawnProcess(spec.entryFile, {})
      expect(seen[0]?.stdoutPending?.bytes()).toBe(42)
      expect(stdoutPendingBytes).toHaveBeenCalledWith('acme.indexer', 'view-1')
      expect(seen[0]?.stdoutPending?.threshold).toBe(defaultStdoutPendingThreshold())
      // Without a view (the install-time preflight) there is nothing to read.
      const preflight = await instance.admit(spec)
      preflight.spawnProcess(spec.entryFile, {})
      expect(seen[1]?.stdoutPending).toBeUndefined()
    })

    // Review MED-1 on #386: each child's watch reads only its own view.
    it('two views: only the one whose child piles up stdout is noticed, and Stop stops only that one', async () => {
      const MiB = 1024 * 1024
      const killed: number[] = []
      const watches: BackendResourceWatch[] = []
      const pending: Record<string, number> = { 'view-1': 0, 'view-2': 300 * MiB }
      let nextPid = 100
      const { instance } = controller({
        promptConsent: allow,
        spawnImpl: (() => ({ pid: nextPid++, once: vi.fn() })) as never,
        stdoutPendingBytes: (_pluginId, instanceId) => pending[instanceId] ?? 0,
        watchResources: (pid, dir, onViolation, notify) => {
          const deps = {
            listProcesses: async () => [{ pid, ppid: 1, rssBytes: MiB, cpuMs: 0 }],
            dataDirBytes: async () => 0,
            kill: (victim: number) => killed.push(victim),
            now: () => 0,
            setInterval: () => 'handle',
            clearInterval: vi.fn(),
          }
          const watch = watchBackendResources(pid, dir, onViolation, { ...DEFAULT_BACKEND_RESOURCE_LIMITS, dataSampleEvery: 1 }, deps, undefined, notify)
          watches.push(watch)
          return watch
        },
      })
      const spec = writePackage()
      for (const instanceId of ['view-1', 'view-2']) {
        const admission = await instance.admit(spec, undefined, { instanceId })
        admission.spawnProcess(spec.entryFile, {})
      }
      for (const watch of watches) await watch.sample()
      const notices = instance.resourceNotices()
      expect(notices).toEqual([expect.objectContaining({ item: 'stdoutPending', usage: 300 * MiB })])
      expect(await instance.answerResourceNotice(notices[0].id, 'terminate')).toBe(true)
      expect(killed).toEqual([101])
    })

    // Review LOW3 on #386: a failing change hook never loses the item.
    it('a throwing change hook is logged; the answer still applies and the item is noticed again later', async () => {
      let rss = 600 * 1024 * 1024
      const w = realWatch(() => rss)
      const warn = vi.spyOn(console, 'warn').mockImplementation(() => undefined)
      try {
        const { instance } = await running({
          watchResources: w.watchResources,
          onResourceNoticesChanged: () => { throw new Error('window gone') },
        })
        await w.sample()
        await w.sample()
        const [notice] = instance.resourceNotices()
        expect(await instance.answerResourceNotice(notice.id, 'continue')).toBe(true)
        rss = 1300 * 1024 * 1024
        await w.sample()
        await w.sample()
        expect(instance.resourceNotices()).toEqual([expect.objectContaining({ item: 'memory', threshold: 1200 * 1024 * 1024 })])
        expect(warn).toHaveBeenCalled()
      } finally {
        warn.mockRestore()
      }
    })

    it('reads pending stdout from the backend usage, and 0 before #375 adds it', () => {
      const usage = (child: Record<string, unknown> | null) => ({
        children: { current: 1, peak: 1, retained: 0 },
        views: [
          { pluginId: 'acme.indexer', instanceId: 'v1', subscriptions: { current: 0, peak: 0 }, child },
          { pluginId: 'acme.indexer', instanceId: 'v2', subscriptions: { current: 0, peak: 0 }, child },
          { pluginId: 'acme.other', instanceId: 'v3', subscriptions: { current: 0, peak: 0 }, child },
        ],
        plugins: [],
      })
      expect(stdoutPendingOf(usage({ stdoutPending: { bytes: 5, peakBytes: 9 } }) as never, 'acme.indexer', 'v2')).toBe(5)
      expect(stdoutPendingOf(usage({ stdoutPending: { bytes: 5, peakBytes: 9 } }) as never, 'acme.indexer', 'v3')).toBe(0)
      expect(stdoutPendingOf(usage({}) as never, 'acme.indexer', 'v1')).toBe(0)
      expect(stdoutPendingOf(usage(null) as never, 'acme.indexer', 'v1')).toBe(0)
      expect(stdoutPendingOf(usage({ stdoutPending: { bytes: 'x' } }) as never, 'acme.indexer', 'v1')).toBe(0)
    })

    it('an unknown or answered notice is refused', async () => {
      const { instance } = await running({})
      expect(await instance.answerResourceNotice('nope', 'terminate')).toBe(false)
    })
  })

  it('reports the resource limit that stopped the child', async () => {
    let report: ((violation: 'memory') => void) | undefined
    const { instance } = controller({
      promptConsent: allow,
      spawnImpl: (() => ({ pid: 42, once: vi.fn() })) as never,
      watchResources: (_pid, _dir, onViolation) => {
        report = onViolation as never
        return { dispose: vi.fn(), sample: async () => null, terminate: async (item: ResourceViolation) => item, keepRunning: () => 0 }
      },
    })
    const spec = writePackage()
    const admission = await instance.admit(spec)
    admission.spawnProcess(spec.entryFile, {})
    report!('memory')
    expect((await instance.status(spec)).lastViolation).toBe('memory')
  })
})

describe.skipIf(POSIX_SANDBOX_SKIPPED)('package bridge', () => {
  function context(root: string): PlansBridgeContext {
    return {
      runtime: {
        pluginId: 'acme.indexer', packageVersion: '1.0.0', workspaceId: 'ws', instanceId: 'i',
        contributionKey: 'k', hostWindowId: 'w', initiator: { kind: 'user', id: 'u' } as never,
      },
      workspacePath: root,
      authorizedPlanRoot: root,
      requestId: 'bridge:1',
      signal: new AbortController().signal,
      emit: vi.fn(),
    }
  }
  const request = (port: string, operation: string) => ({
    id: 'bridge:1', origin: { kind: 'call' as const, requestId: 'r' }, port: port as never, operation, arguments: { rel_path: 'a.txt' },
  })
  function fsPort(): PlansFilesystemPort {
    const handler = vi.fn(async () => ({ ok: true }))
    return new Proxy({}, { get: () => handler }) as PlansFilesystemPort
  }

  it('forwards reads inside the bound workspace and denies other ports', async () => {
    const port = fsPort()
    const { instance } = controller({ promptConsent: allow, filesystemPort: () => port })
    const admission = await instance.admit(writePackage({ system: ['fs'] }), root)
    await expect(admission.bridgeDispatcher.dispatch(request('filesystem', 'read_file'), context(root))).resolves.toEqual({ ok: true })
    for (const [port_, operation] of [['terminal', 'create'], ['spawn', 'transform'], ['agent-messaging', 'send'], ['workspace-storage', 'get']]) {
      await expect(admission.bridgeDispatcher.dispatch(request(port_, operation), context(root)))
        .rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
    }
    await expect(admission.bridgeDispatcher.dispatch(request('filesystem', 'watch'), context(root)))
      .rejects.toMatchObject({ code: 'METHOD_NOT_FOUND' })
    await expect(admission.bridgeDispatcher.dispatch(request('filesystem', 'read_file'), { ...context(root), authorizedPlanRoot: undefined }))
      .rejects.toMatchObject({ code: 'WORKSPACE_SCOPE_VIOLATION' })
  })

  // G8: the web port is public; the Host's port runs its own grant check.
  it('forwards web to the Host web port only when the package declares web', async () => {
    const dispatch = vi.fn(async () => ({ spaces: [] }))
    const { instance } = controller({ promptConsent: allow, webPort: () => ({ dispatch }) })
    const declared = await instance.admit(writePackage({ system: ['web'] }), root)
    await expect(declared.bridgeDispatcher.dispatch(request('web', 'list'), context(root))).resolves.toEqual({ spaces: [] })
    expect(dispatch).toHaveBeenCalledWith('list', { rel_path: 'a.txt' }, expect.objectContaining({ requestId: 'bridge:1' }), null)
    const undeclared = await instance.admit(writePackage({}), root)
    await expect(undeclared.bridgeDispatcher.dispatch(request('web', 'list'), context(root)))
      .rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
    expect(dispatch).toHaveBeenCalledTimes(1)
  })

  // G8 (i): a consent from before 0.2.53 never disclosed web; it stays valid
  // for the backend, and the web port waits for its own answer.
  describe('web port consent of a package allowed before 0.2.53', () => {
    async function upgraded(promptWebPort: (prompt: unknown) => Promise<boolean | null>) {
      const dispatch = vi.fn(async () => ({ spaces: [] }))
      const promptConsent = vi.fn(async () => true)
      const { instance } = controller({ promptConsent, promptWebPort, webPort: () => ({ dispatch }) })
      const spec = writePackage({ system: ['web'] })
      const admission = await instance.admit(spec, root)
      // What 0.2.52 saved: the same consent, without the web disclosure.
      const { backendWeb: _dropped, grantedAt: _at, ...older } = store.record('acme.indexer').consent!
      store.grantConsent('acme.indexer', older)
      expect(store.record('acme.indexer').consent?.backendWeb).toBeUndefined()
      return { instance, spec, admission, dispatch, promptConsent }
    }

    it('keeps the backend consent and asks about web alone; allowing opens the port', async () => {
      const promptWebPort = vi.fn(async () => true)
      const { instance, spec, admission, dispatch, promptConsent } = await upgraded(promptWebPort)
      const asked = promptConsent.mock.calls.length
      await instance.admit(spec, root)
      expect(promptConsent).toHaveBeenCalledTimes(asked)
      expect((await instance.status(spec)).webPort).toEqual({ allowed: null })
      await expect(admission.bridgeDispatcher.dispatch(request('web', 'list'), context(root))).resolves.toEqual({ spaces: [] })
      expect(promptWebPort).toHaveBeenCalledWith({ pluginId: 'acme.indexer', name: expect.any(String), packageVersion: '1.0.0', upload: false })
      expect(dispatch).toHaveBeenCalledTimes(1)
      await admission.bridgeDispatcher.dispatch(request('web', 'list'), context(root))
      expect(promptWebPort).toHaveBeenCalledTimes(1)
      expect((await instance.status(spec)).webPort).toEqual({ allowed: true })
    })

    it('T4: no answer on the card closes the port this time only and saves nothing', async () => {
      const promptWebPort = vi.fn(async (): Promise<boolean | null> => null)
      const { instance, spec, admission, dispatch } = await upgraded(promptWebPort)
      await expect(admission.bridgeDispatcher.dispatch(request('web', 'list'), context(root)))
        .rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
      expect(dispatch).not.toHaveBeenCalled()
      expect((await instance.status(spec)).webPort).toEqual({ allowed: null })
      promptWebPort.mockResolvedValue(true)
      await expect(admission.bridgeDispatcher.dispatch(request('web', 'list'), context(root))).resolves.toEqual({ spaces: [] })
      expect(promptWebPort).toHaveBeenCalledTimes(2)
    })

    it('refusing closes the web port only: the backend keeps running and Settings reopens it', async () => {
      const promptWebPort = vi.fn(async () => false)
      const { instance, spec, admission, dispatch } = await upgraded(promptWebPort)
      await expect(admission.bridgeDispatcher.dispatch(request('web', 'list'), context(root)))
        .rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
      await expect(admission.bridgeDispatcher.dispatch(request('web', 'create'), context(root)))
        .rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
      expect(promptWebPort).toHaveBeenCalledTimes(1)
      expect(dispatch).not.toHaveBeenCalled()
      // The backend itself is still admitted and running.
      const status = await instance.status(spec)
      expect(status.status).toBe('ready')
      expect(status.webPort).toEqual({ allowed: false })
      await expect(instance.admit(spec, root)).resolves.toBeDefined()
      await instance.setWebPort('acme.indexer', true)
      await expect(admission.bridgeDispatcher.dispatch(request('web', 'list'), context(root))).resolves.toEqual({ spaces: [] })
    })

    it('a package without web keeps its consent key and gets no web question', async () => {
      const promptWebPort = vi.fn(async () => true)
      const { instance } = controller({ promptConsent: allow, promptWebPort })
      const spec = writePackage({})
      await instance.admit(spec, root)
      expect((await instance.status(spec)).webPort).toBeUndefined()
      expect(promptWebPort).not.toHaveBeenCalled()
    })
  })

  // G8 review M1: uploads (DOM.setFileInputFiles) only with fs, and only from
  // the workspace this binding is bound to.
  describe('web uploads', () => {
    const upload = { ...request('web', 'cdp'), arguments: { viewId: 'v', method: 'DOM.setFileInputFiles', params: { files: ['/x'] } } }
    function agentContext(workspace: string): PlansBridgeContext {
      const base = context(root)
      return {
        ...base,
        runtime: { ...base.runtime, initiator: { kind: 'agent', caller: { paneId: 'p1', workspace } } as never },
      }
    }

    it('refuses every upload without fs, from a user or an agent, and passes no workspace', async () => {
      const dispatch = vi.fn(async () => ({ ok: true }))
      const { instance } = controller({ promptConsent: allow, webPort: () => ({ dispatch }) })
      const admission = await instance.admit(writePackage({ system: ['web'] }), root)
      await expect(admission.bridgeDispatcher.dispatch(upload, context(root))).rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
      await expect(admission.bridgeDispatcher.dispatch(upload, agentContext(root))).rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
      expect(dispatch).not.toHaveBeenCalled()
      await admission.bridgeDispatcher.dispatch(request('web', 'list'), agentContext(root))
      expect(dispatch).toHaveBeenCalledWith('list', expect.anything(), expect.anything(), { paneId: 'p1', workspace: null })
    })

    it('with fs, uploads only from the bound, authorized workspace', async () => {
      const dispatch = vi.fn(async () => ({ ok: true }))
      const { instance } = controller({ promptConsent: allow, filesystemPort: fsPort, webPort: () => ({ dispatch }) })
      const admission = await instance.admit(writePackage({ system: ['fs', 'web'] }), root)
      await expect(admission.bridgeDispatcher.dispatch(upload, agentContext(root))).resolves.toEqual({ ok: true })
      expect(dispatch).toHaveBeenCalledWith('cdp', upload.arguments, expect.anything(), { paneId: 'p1', workspace: root })
      const other = realpathSync(mkdtempSync(join(tmpdir(), 'third-party-other-')))
      await expect(admission.bridgeDispatcher.dispatch(upload, agentContext(other))).rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
      await expect(admission.bridgeDispatcher.dispatch(upload, { ...agentContext(root), authorizedPlanRoot: undefined }))
        .rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
      // A user call has no pane, so no workspace to take files from.
      await expect(admission.bridgeDispatcher.dispatch(upload, context(root))).rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
      expect(dispatch).toHaveBeenCalledTimes(1)
    })
  })

  it('denies the network port to a package without network.backend, and never calls the Host network', async () => {
    const run = vi.fn(async () => ({ status: 200 }))
    for (const network of [undefined, { hosts: ['api.example.com'] }]) {
      const { instance } = controller({ promptConsent: allow, networkPort: () => ({ run }) })
      const admission = await instance.admit(writePackage({ system: ['fs'], ...(network ? { network } : {}) }), root)
      await expect(admission.bridgeDispatcher.dispatch(request('network', 'fetch'), context(root)))
        .rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
    }
    expect(run).not.toHaveBeenCalled()
  })

  it('forwards a declared backend network call with the declared hosts; refuses agents and a revoked consent', async () => {
    const run = vi.fn(async () => ({ status: 200 }))
    const { instance } = controller({ promptConsent: allow, networkPort: () => ({ run }) })
    const spec = writePackage({ system: ['fs'], network: { hosts: ['api.example.com'], backend: true } })
    const admission = await instance.admit(spec, root)
    await expect(admission.bridgeDispatcher.dispatch(request('network', 'fetch'), context(root))).resolves.toEqual({ status: 200 })
    expect(run).toHaveBeenCalledWith(
      { pluginId: 'acme.indexer', packageVersion: '1.0.0', hosts: ['api.example.com'] }, 'fetch', { rel_path: 'a.txt' }, expect.anything(),
    )
    const agent = { ...context(root), runtime: { ...context(root).runtime, initiator: { kind: 'agent', id: 'a', source: 'mcp' } as never } }
    await expect(admission.bridgeDispatcher.dispatch(request('network', 'fetch'), agent)).rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
    store.revokeConsent('acme.indexer')
    await expect(admission.bridgeDispatcher.dispatch(request('network', 'fetch'), context(root))).rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
    expect(run).toHaveBeenCalledTimes(1)
  })

  it('denies the filesystem to a package that did not declare fs', async () => {
    const { instance } = controller({ promptConsent: allow, filesystemPort: fsPort })
    const admission = await instance.admit(writePackage({}), root)
    expect(admission.workspaceRoot).toBeUndefined()
    await expect(admission.bridgeDispatcher.dispatch(request('filesystem', 'read_file'), context(root)))
      .rejects.toBeInstanceOf(PlansBridgeError)
  })

  it('needs a separate per-workspace grant for writes, unchecked by default', async () => {
    const promptWorkspaceWrite = vi.fn(async () => false)
    const { instance } = controller({ promptConsent: allow, filesystemPort: fsPort, promptWorkspaceWrite })
    const admission = await instance.admit(writePackage({ system: ['fs'] }), root)
    await expect(admission.bridgeDispatcher.dispatch(request('filesystem', 'write_file'), context(root)))
      .rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
    await expect(admission.bridgeDispatcher.dispatch(request('filesystem', 'delete'), context(root)))
      .rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
    expect(promptWorkspaceWrite).toHaveBeenCalledTimes(1)
    expect(store.allowsWorkspaceWrite('acme.indexer', root)).toBe(false)

    promptWorkspaceWrite.mockResolvedValue(true)
    await instance.setWorkspaceWrite('acme.indexer', root, false)
    await expect(admission.bridgeDispatcher.dispatch(request('filesystem', 'write_file'), context(root))).resolves.toEqual({ ok: true })
    expect(store.allowsWorkspaceWrite('acme.indexer', root)).toBe(true)
    const other = join(root, 'other')
    await expect(admission.bridgeDispatcher.dispatch(request('filesystem', 'write_file'), context(other))).resolves.toEqual({ ok: true })
    expect(promptWorkspaceWrite).toHaveBeenCalledTimes(3)
  })

  it('T4: no answer on the card is a "no" this time only, asked again next time', async () => {
    const promptWorkspaceWrite = vi.fn(async (): Promise<boolean | null> => null)
    const { instance } = controller({ promptConsent: allow, filesystemPort: fsPort, promptWorkspaceWrite })
    const admission = await instance.admit(writePackage({ system: ['fs'] }), root)
    await expect(admission.bridgeDispatcher.dispatch(request('filesystem', 'write_file'), context(root)))
      .rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
    expect(store.allowsWorkspaceWrite('acme.indexer', root)).toBe(false)
    promptWorkspaceWrite.mockResolvedValue(true)
    await expect(admission.bridgeDispatcher.dispatch(request('filesystem', 'write_file'), context(root))).resolves.toEqual({ ok: true })
    expect(promptWorkspaceWrite).toHaveBeenCalledTimes(2)
  })

  const shellRequest = (args: unknown) => ({
    id: 'bridge:1', origin: { kind: 'call' as const, requestId: 'r' }, port: 'shell' as never, operation: 'run', arguments: args as never,
  })
  function shellPort(result: unknown = { exitCode: 0, stdout: 'main\n', stderr: '' }) {
    const run = vi.fn(async (_command: string, _context: PlansBridgeContext) => result as never)
    return { port: { run }, run }
  }

  it('lets a read-tool agent call run only read-only VCS commands, and a write-tool call more only with DB3', async () => {
    const { port, run } = shellPort()
    let call: { pluginId: string; risk: 'read' | 'write'; workspaceRoot: string } | undefined
    const { instance } = controller({ promptConsent: allow, shellPort: () => port, agentToolCall: () => call })
    const spec = writePackage({ shell: 'allowlist' })
    const admission = await instance.admit(spec, root)
    const agentContext = { ...context(root), runtime: { ...context(root).runtime, initiator: { kind: 'agent', source: 'mcp', id: 'a-1' } as never } }
    const runAs = (command: string) => admission.bridgeDispatcher.dispatch(shellRequest({ command }), agentContext)
    // Outside an admitted call: refused.
    await expect(runAs('git status')).rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
    call = { pluginId: 'acme.indexer', risk: 'read', workspaceRoot: root }
    for (const command of ['git status', 'git log --oneline -5', 'git branch --show-current', 'gh pr view 12', 'glab mr list']) {
      await expect(runAs(command)).resolves.toEqual({ exitCode: 0, stdout: 'main\n', stderr: '' })
    }
    for (const command of ['git commit -m x', 'git push', 'git branch new-branch', 'git diff --output=/tmp/x', 'gh pr merge 12', 'gh api repos/x -X POST', 'git -c core.pager=sh log', 'git log $(id)']) {
      await expect(runAs(command)).rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
    }
    // A write tool runs a writing command only with the DB3 answer.
    call = { pluginId: 'acme.indexer', risk: 'write', workspaceRoot: root }
    await expect(runAs('git commit -m x')).rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
    store.setAgentToolWrite('acme.indexer', '1.0.0', store.record('acme.indexer').consent!.grantedAt, root)
    await expect(runAs('git commit -m x')).resolves.toEqual({ exitCode: 0, stdout: 'main\n', stderr: '' })
    expect(run).toHaveBeenCalledTimes(6)
  })

  it('refuses the shell port to a backend that did not declare shell', async () => {
    const { port, run } = shellPort()
    const { instance } = controller({ promptConsent: allow, filesystemPort: fsPort, shellPort: () => port })
    for (const options of [{}, { system: ['fs'] }]) {
      const admission = await instance.admit(writePackage(options), root)
      await expect(admission.bridgeDispatcher.dispatch(shellRequest({ command: 'git status' }), context(root)))
        .rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
    }
    expect(run).not.toHaveBeenCalled()
  })

  it('runs Host-allowlisted commands through the shell broker and refuses everything else', async () => {
    const { port, run } = shellPort()
    const { instance } = controller({ promptConsent: allow, shellPort: () => port })
    const admission = await instance.admit(writePackage({ shell: 'allowlist' }), root)
    expect(admission.workspaceRoot).toBe(root)

    for (const command of ['git rev-parse HEAD', 'gh pr list --state merged', 'glab mr list']) {
      await expect(admission.bridgeDispatcher.dispatch(shellRequest({ command }), context(root)))
        .resolves.toEqual({ exitCode: 0, stdout: 'main\n', stderr: '' })
    }
    expect(run.mock.calls.map(([command]) => command)).toEqual(['git rev-parse HEAD', 'gh pr list --state merged', 'glab mr list'])
    expect(run.mock.calls[0][1].authorizedPlanRoot).toBe(root)

    run.mockClear()
    for (const command of ['rm -rf /', 'sh -c "git status"', 'git status; rm -rf /', 'curl https://example.com', '/usr/bin/git status', '']) {
      await expect(admission.bridgeDispatcher.dispatch(shellRequest({ command }), context(root)))
        .rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
    }
    for (const args of [null, 'git status', { command: 1 }, { command: 'git status', cwd: '/' }, { command: 'git status', env: {} }]) {
      await expect(admission.bridgeDispatcher.dispatch(shellRequest(args), context(root)))
        .rejects.toMatchObject({ code: 'INVALID_ARGUMENT' })
    }
    await expect(admission.bridgeDispatcher.dispatch({ ...shellRequest({ command: 'git status' }), operation: 'spawn' }, context(root)))
      .rejects.toMatchObject({ code: 'METHOD_NOT_FOUND' })
    await expect(admission.bridgeDispatcher.dispatch(shellRequest({ command: 'git status' }), { ...context(root), authorizedPlanRoot: undefined }))
      .rejects.toMatchObject({ code: 'WORKSPACE_SCOPE_VIOLATION' })
    expect(run).not.toHaveBeenCalled()
  })

  const agentsRequest = (port: string, operation: string, args: unknown = {}) => ({
    id: 'bridge:1', origin: { kind: 'call' as const, requestId: 'r' }, port: port as never, operation, arguments: args as never,
  })

  it('serves agent metadata and message text only for the declared namespace, at the bound workspace', async () => {
    const query = vi.fn(async () => ({ panes: [] }))
    const { instance } = controller({ promptConsent: allow, agentsPort: () => ({ query }) })
    const metadataOnly = await instance.admit(writePackage({ system: ['agents'] }), root)
    expect(metadataOnly.workspaceRoot).toBe(root)
    await expect(metadataOnly.bridgeDispatcher.dispatch(agentsRequest('agents', 'list_panes'), context(root)))
      .resolves.toEqual({ panes: [] })
    expect(query).toHaveBeenCalledWith('list_panes', {}, expect.objectContaining({ authorizedPlanRoot: root }))
    await expect(metadataOnly.bridgeDispatcher.dispatch(agentsRequest('agent-message-bodies', 'read_message', { id: 'm1' }), context(root)))
      .rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
    await expect(metadataOnly.bridgeDispatcher.dispatch(agentsRequest('agents', 'list_messages', { limit: 0 }), context(root)))
      .rejects.toMatchObject({ code: 'INVALID_ARGUMENT' })
    await expect(metadataOnly.bridgeDispatcher.dispatch(agentsRequest('agents', 'list_panes'), { ...context(root), authorizedPlanRoot: undefined }))
      .rejects.toMatchObject({ code: 'WORKSPACE_SCOPE_VIOLATION' })

    const withText = await instance.admit(writePackage({ system: ['agents', 'agentMessages'] }), root)
    await expect(withText.bridgeDispatcher.dispatch(agentsRequest('agent-message-bodies', 'read_message', { id: 'm1' }), context(root)))
      .resolves.toEqual({ panes: [] })
    const none = await instance.admit(writePackage({}), root)
    await expect(none.bridgeDispatcher.dispatch(agentsRequest('agents', 'list_panes'), context(root)))
      .rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
    expect(query).toHaveBeenCalledTimes(2)
  })

  it('gives an agent the agents ports only inside an admitted agent-tool call at that workspace', async () => {
    const query = vi.fn(async () => ({ panes: [] }))
    let call: { pluginId: string; risk: 'read' | 'write'; workspaceRoot: string } | undefined
    const { instance } = controller({ promptConsent: allow, agentsPort: () => ({ query }), agentToolCall: () => call })
    const admission = await instance.admit(writePackage({ system: ['agents'] }), root)
    const agentContext = { ...context(root), runtime: { ...context(root).runtime, initiator: { kind: 'agent', source: 'mcp', id: 'a-1' } as never } }
    const list = () => admission.bridgeDispatcher.dispatch(agentsRequest('agents', 'list_panes'), agentContext)
    await expect(list()).rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
    call = { pluginId: 'acme.indexer', risk: 'read', workspaceRoot: join(root, 'elsewhere') }
    await expect(list()).rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
    call = { pluginId: 'acme.indexer', risk: 'read', workspaceRoot: root }
    await expect(list()).resolves.toEqual({ panes: [] })
    expect(query).toHaveBeenCalledOnce()
  })

  it('serves the package its own group chats through group-chat only when it declares groupChat', async () => {
    const run = vi.fn(async () => ({ chatId: 'c-1' }))
    const { instance } = controller({ promptConsent: allow, groupChatPort: () => ({ run }) })
    const create = agentsRequest('group-chat', 'create', { name: 'drill', members: ['p-1'] })

    const undeclared = await instance.admit(writePackage({ system: ['agents'] }), root)
    await expect(undeclared.bridgeDispatcher.dispatch(create, context(root))).rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })

    const admission = await instance.admit(writePackage({ system: ['groupChat'] }), root)
    // open is the window's; malformed arguments never reach the port.
    await expect(admission.bridgeDispatcher.dispatch(agentsRequest('group-chat', 'open', { chatId: 'c-1' }), context(root)))
      .rejects.toMatchObject({ code: 'METHOD_NOT_FOUND' })
    await expect(admission.bridgeDispatcher.dispatch(agentsRequest('group-chat', 'create', { name: 'drill', members: [], pluginId: 'acme.other' }), context(root)))
      .rejects.toMatchObject({ code: 'INVALID_ARGUMENT' })
    expect(run).not.toHaveBeenCalled()

    await expect(admission.bridgeDispatcher.dispatch(create, context(root))).resolves.toEqual({ chatId: 'c-1' })
    expect(run).toHaveBeenCalledWith('create', { name: 'drill', members: ['p-1'] }, expect.objectContaining({ authorizedPlanRoot: root }))
  })

  it('opens a confirmation only for a declared package inside its own admitted agent-tool call', async () => {
    const run = vi.fn(async () => ({ confirmation_id: 'c-1', expires_at: 1 }))
    let call: { pluginId: string; risk: 'read' | 'write'; workspaceRoot: string } | undefined
    const { instance } = controller({ promptConsent: allow, agentConfirmPort: () => ({ run }), agentToolCall: () => call })
    const ask = agentsRequest('agent-confirm', 'request', { summary: 'Delete 3 branches', lines: ['old-1', 'old-2', 'old-3'] })
    const agentContext = {
      ...context(root),
      runtime: {
        ...context(root).runtime,
        initiator: {
          kind: 'agent', source: 'mcp', id: 'a-1',
          caller: { kind: 'pane', paneId: 'p-1', workspace: root, verifiedTo: 'pane' },
        } as never,
      },
    }

    // Undeclared: refused, whoever asks.
    const undeclared = await instance.admit(writePackage({ system: ['agents'] }), root)
    call = { pluginId: 'acme.indexer', risk: 'write', workspaceRoot: root }
    await expect(undeclared.bridgeDispatcher.dispatch(ask, agentContext)).rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })

    const admission = await instance.admit(writePackage({ system: ['agentConfirm'] }), root)
    // The user in the plugin's own view has nothing to confirm with themselves.
    await expect(admission.bridgeDispatcher.dispatch(ask, context(root))).rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
    // An agent outside an admitted call, or in another plugin's call.
    call = undefined
    await expect(admission.bridgeDispatcher.dispatch(ask, agentContext)).rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
    call = { pluginId: 'acme.other', risk: 'write', workspaceRoot: root }
    await expect(admission.bridgeDispatcher.dispatch(ask, agentContext)).rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
    // Malformed arguments.
    call = { pluginId: 'acme.indexer', risk: 'write', workspaceRoot: root }
    await expect(admission.bridgeDispatcher.dispatch(agentsRequest('agent-confirm', 'request', { summary: 'a\nb' }), agentContext))
      .rejects.toMatchObject({ code: 'INVALID_ARGUMENT' })
    expect(run).not.toHaveBeenCalled()

    await expect(admission.bridgeDispatcher.dispatch(ask, agentContext)).resolves.toEqual({ confirmation_id: 'c-1', expires_at: 1 })
    expect(run).toHaveBeenCalledWith(
      'request',
      { summary: 'Delete 3 branches', lines: ['old-1', 'old-2', 'old-3'] },
      expect.objectContaining({ authorizedPlanRoot: root }),
      { pluginId: 'acme.indexer', name: 'Indexer', paneId: 'p-1', workspace: root },
    )
  })

  it('lets any call of the declared package read its confirmations', async () => {
    const run = vi.fn(async () => ({ state: 'pending', expires_at: 1, decided_at: null }))
    const { instance } = controller({ promptConsent: allow, agentConfirmPort: () => ({ run }) })
    const admission = await instance.admit(writePackage({ system: ['agentConfirm'] }), root)
    await expect(admission.bridgeDispatcher.dispatch(agentsRequest('agent-confirm', 'status', { confirmation_id: 'c-1' }), context(root)))
      .resolves.toEqual({ state: 'pending', expires_at: 1, decided_at: null })
    expect(run).toHaveBeenCalledWith(
      'status', { confirmation_id: 'c-1' }, expect.objectContaining({ authorizedPlanRoot: root }),
      { pluginId: 'acme.indexer', name: 'Indexer', paneId: null, workspace: root },
    )
  })

  it('reports an unavailable shell broker and keeps the filesystem closed to a shell-only package', async () => {
    const { instance } = controller({ promptConsent: allow, filesystemPort: fsPort })
    const admission = await instance.admit(writePackage({ shell: 'allowlist' }), root)
    await expect(admission.bridgeDispatcher.dispatch(shellRequest({ command: 'git status' }), context(root)))
      .rejects.toMatchObject({ code: 'BACKEND_UNAVAILABLE' })
    await expect(admission.bridgeDispatcher.dispatch(request('filesystem', 'read_file'), context(root)))
      .rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
  })
})

describe.skipIf(POSIX_SANDBOX_SKIPPED)('install-time preflight', () => {
  it('needs the full admission for this exact content, never prompts, and runs under the watchdog', async () => {
    const watchResources = vi.fn(() => ({ dispose: vi.fn(), sample: async () => null, terminate: async (item: ResourceViolation) => item, keepRunning: () => 0 }))
    const spawnImpl = vi.fn(() => ({ pid: 7, once: vi.fn() }))
    const { instance } = controller({ promptConsent: allow, watchResources, spawnImpl: spawnImpl as never })
    const spec = writePackage({}, 'binary-v1')

    // No consent yet: staged only, and the user is not asked.
    expect(await instance.preflightAdmission(spec)).toBeNull()
    expect(allow).not.toHaveBeenCalled()

    await instance.allow(spec)
    const admission = await instance.preflightAdmission(spec)
    expect(admission).not.toBeNull()
    admission!.spawnProcess(spec.entryFile, {})
    expect(spawnImpl).toHaveBeenCalledWith(SANDBOX_EXEC_PATH, expect.any(Array), expect.any(Object))
    expect(watchResources).toHaveBeenCalledWith(7, expect.any(String), expect.any(Function), expect.objectContaining({ onExceeded: expect.any(Function) }))

    // A changed binary, a disabled plugin, the switch off, a tripped breaker
    // or no sandbox: never executed.
    expect(await instance.preflightAdmission(writePackage({}, 'binary-v2'))).toBeNull()
    writePackage({}, 'binary-v1')
    await instance.setDisabled('acme.indexer', true)
    expect(await instance.preflightAdmission(spec)).toBeNull()
    await instance.setDisabled('acme.indexer', false)
    store.setEnabled(false)
    expect(await instance.preflightAdmission(spec)).toBeNull()
    store.setEnabled(true)
    const tripped = await instance.admit(spec)
    for (let index = 0; index <= BACKEND_RESTART_DELAYS_MS.length; index += 1) tripped.noteFailure()
    expect(await instance.preflightAdmission(spec)).toBeNull()
    await instance.allow(spec)
    expect(await controller({ probe: { platform: 'win32', sandboxExec: () => null, bubblewrap: () => null } })
      .instance.preflightAdmission(spec)).toBeNull()
    expect(allow).not.toHaveBeenCalled()
  })
})

describe.skipIf(POSIX_SANDBOX_SKIPPED)('packages installed before 0.2.31 (0.2.32 migration)', () => {
  const installed = [{ pluginId: 'acme.indexer', packageVersion: '1.0.0' }]
  beforeEach(() => {
    // Installed by 0.2.30: no install consent, no consent.
    store.forget('acme.indexer')
  })

  it('allows it without a prompt, records the consent as the migration\'s and says so on its row', async () => {
    expect(store.migratePreInstallConsent(installed)).toEqual(['acme.indexer'])
    const { instance } = controller({ promptConsent: deny })
    const spec = writePackage()
    expect(await instance.status(spec)).toMatchObject({ status: 'needs-consent', allowedBy: 'pre-0.2.31-install' })
    await instance.admit(spec)
    expect(deny).not.toHaveBeenCalled()
    expect(store.record('acme.indexer').consent).toMatchObject({ packageVersion: '1.0.0', grantedBy: 'pre-0.2.31-install' })
    expect(await instance.status(spec)).toMatchObject({ status: 'ready', allowedBy: 'pre-0.2.31-install' })
    // Kept across a restart.
    const reloaded = new NativeBackendStore(join(root, 'store'))
    expect(reloaded.record('acme.indexer').consent?.grantedBy).toBe('pre-0.2.31-install')
    expect(reloaded.snapshot().preInstallConsentMigratedAt).toEqual(expect.any(String))
  })

  it('runs once per profile: a package installed later without an install consent is asked', async () => {
    expect(store.migratePreInstallConsent([])).toEqual([])
    expect(new NativeBackendStore(join(root, 'store')).migratePreInstallConsent(installed)).toEqual([])
    store = new NativeBackendStore(join(root, 'store'))
    const { instance } = controller({ promptConsent: deny })
    await refusal(instance.admit(writePackage()))
    expect(deny).toHaveBeenCalledTimes(1)
  })

  it('never grants a package whose consent the user revoked', async () => {
    store.grantConsent('acme.indexer', { binarySha256: 'b'.repeat(64), permissionsKey: '{}', packageVersion: '1.0.0' })
    store.revokeConsent('acme.indexer')
    expect(store.migratePreInstallConsent(installed)).toEqual([])
    expect(store.record('acme.indexer')).not.toHaveProperty('installConsent')
    const { instance } = controller({ promptConsent: deny })
    expect((await refusal(instance.admit(writePackage()))).message).toBe('the user did not allow the native backend')
    expect(deny).toHaveBeenCalledTimes(1)
  })

  it('asks again when the content changed after the migrated consent', async () => {
    store.migratePreInstallConsent(installed)
    const { instance } = controller({ promptConsent: allow })
    await instance.admit(writePackage({}, 'binary-v1'))
    expect(allow).not.toHaveBeenCalled()
    const changed = writePackage({}, 'binary-v2')
    expect(await instance.status(changed)).toMatchObject({ changedSinceConsent: true })
    expect(await instance.status(changed)).not.toHaveProperty('allowedBy')
    await instance.admit(changed)
    expect(allow).toHaveBeenCalledTimes(1)
    expect(allow.mock.calls[0][0]).toMatchObject({ update: true })
    // The user's own answer replaces the migration's mark.
    expect(store.record('acme.indexer').consent).not.toHaveProperty('grantedBy')
  })

  it('grants nothing while the global switch is off, and does not run it later', async () => {
    store.setEnabled(false)
    expect(store.migratePreInstallConsent(installed)).toEqual([])
    const { instance } = controller({ promptConsent: deny })
    const spec = writePackage()
    expect((await refusal(instance.admit(spec))).message).toBe('third-party native backends are turned off')
    expect(deny).not.toHaveBeenCalled()
    store.setEnabled(true)
    expect(store.migratePreInstallConsent(installed)).toEqual([])
    await refusal(instance.admit(spec))
    expect(deny).toHaveBeenCalledTimes(1)
  })

  it('leaves Developer Mode folders, Plans and first-party backends out', async () => {
    const entry = (pluginId: string, backend = true): PluginActivationCatalogEntry => ({
      pluginId,
      packageVersion: '1.0.0',
      packageDir: join(root, pluginId),
      views: [],
      ...(backend ? { backend: { entryFile: join(root, pluginId, 'b'), protocolVersion: 1, activation: 'startup' as const } } : {}),
    })
    expect(preInstallConsentCandidates(
      [entry('acme.indexer'), entry('acme.folder'), entry('navide.plans'), entry('navide.browser'), entry('acme.viewonly', false)],
      new Set(['acme.folder']),
    )).toEqual([{ pluginId: 'acme.indexer', packageVersion: '1.0.0' }])
    // A folder left out keeps being asked under its folder-bound rule.
    store.migratePreInstallConsent([])
    const { instance } = controller({ promptConsent: deny })
    await refusal(instance.admit(writePackage()))
    expect(deny).toHaveBeenCalledTimes(1)
  })

  it('leaves an install of 0.2.31 or later as it was', async () => {
    store.noteInstallConsent('acme.indexer', '1.0.0')
    expect(store.migratePreInstallConsent(installed)).toEqual([])
    expect(store.record('acme.indexer').installConsent).toEqual({ packageVersion: '1.0.0', backendWeb: true })
    const { instance } = controller({ promptConsent: deny })
    const spec = writePackage()
    await instance.admit(spec)
    expect(deny).not.toHaveBeenCalled()
    expect(store.record('acme.indexer').consent).not.toHaveProperty('grantedBy')
    expect(await instance.status(spec)).not.toHaveProperty('allowedBy')
  })

  it('does not write over a decision file it could not read', () => {
    const file = join(root, 'store', 'native-backends.json')
    writeFileSync(file, '{"schemaVersion":1,"enabled":true,"plugins":', { mode: 0o600 })
    expect(new NativeBackendStore(join(root, 'store')).migratePreInstallConsent(installed)).toEqual([])
    expect(readFileSync(file, 'utf8')).toBe('{"schemaVersion":1,"enabled":true,"plugins":')
  })
})

describe.skipIf(POSIX_SANDBOX_SKIPPED)('a saved "not now" (0.2.32)', () => {
  beforeEach(() => {
    // Installed by 0.2.30, the migration already ran: the first start asks.
    store.forget('acme.indexer')
    store.migratePreInstallConsent([])
  })

  it('is not asked again after a relaunch, and its row says so', async () => {
    const spec = writePackage()
    await refusal(controller({ promptConsent: deny }).instance.admit(spec))
    expect(deny).toHaveBeenCalledTimes(1)
    expect(store.record('acme.indexer').consentDeclined).toMatchObject({ packageVersion: '1.0.0' })
    store = new NativeBackendStore(join(root, 'store'))
    const { instance } = controller({ promptConsent: allow })
    expect((await refusal(instance.admit(spec))).message).toBe('the user did not allow the native backend')
    expect(allow).not.toHaveBeenCalled()
    expect(await instance.status(spec)).toMatchObject({ status: 'needs-consent', declined: true })
  })

  it('Allow on the Settings page runs it and clears the decline', async () => {
    const spec = writePackage()
    const { instance } = controller({ promptConsent: deny })
    await refusal(instance.admit(spec))
    await instance.allow(spec)
    expect(store.record('acme.indexer')).not.toHaveProperty('consentDeclined')
    await instance.admit(spec)
    expect(deny).toHaveBeenCalledTimes(1)
    expect(await instance.status(spec)).not.toHaveProperty('declined')
  })

  it('asks again for new content', async () => {
    await refusal(controller({ promptConsent: deny }).instance.admit(writePackage({}, 'binary-v1')))
    const { instance } = controller({ promptConsent: allow })
    await instance.admit(writePackage({}, 'binary-v2'))
    expect(allow).toHaveBeenCalledTimes(1)
    expect(store.record('acme.indexer')).not.toHaveProperty('consentDeclined')
  })

  it('is cleared by a new install dialog', async () => {
    const spec = writePackage()
    await refusal(controller({ promptConsent: deny }).instance.admit(spec))
    store.noteInstallConsent('acme.indexer', '1.0.0')
    await controller({ promptConsent: deny }).instance.admit(spec)
    expect(deny).toHaveBeenCalledTimes(1)
  })

  it('is not saved when the dialog itself failed', async () => {
    const broken = vi.fn(async (_prompt: NativeBackendConsentPrompt): Promise<boolean> => { throw new Error('no window') })
    await refusal(controller({ promptConsent: broken }).instance.admit(writePackage()))
    expect(store.record('acme.indexer')).not.toHaveProperty('consentDeclined')
  })

  it('keeps the migration from granting a declined package', () => {
    const fresh = join(root, 'store-declined')
    const declined = new NativeBackendStore(fresh)
    declined.declineConsent('acme.indexer', { binarySha256: 'c'.repeat(64), permissionsKey: '{}', packageVersion: '1.0.0' })
    const reloaded = new NativeBackendStore(fresh)
    expect(reloaded.record('acme.indexer').consentDeclined).toMatchObject({ binarySha256: 'c'.repeat(64) })
    expect(reloaded.migratePreInstallConsent([{ pluginId: 'acme.indexer', packageVersion: '1.0.0' }])).toEqual([])
    expect(reloaded.record('acme.indexer')).not.toHaveProperty('installConsent')
  })
})

describe('NativeBackendStore', () => {
  // POSIX permission bits do not exist on Windows; ownerOnlyJsonPersistence
  // accepts any mode there.
  it.skipIf(isWindows())('writes the decision file owner-only', () => {
    store.setEnabled(true)
    expect(statSync(join(root, 'store', 'native-backends.json')).mode & 0o777).toBe(0o600)
  })

  it('persists decisions and reads a corrupt file as nothing allowed', () => {
    store.setEnabled(true)
    store.grantConsent('acme.indexer', { binarySha256: 'a'.repeat(64), permissionsKey: '{}', packageVersion: '1.0.0' })
    store.setWorkspaceWrite('acme.indexer', '/w', true)
    const file = join(root, 'store', 'native-backends.json')
    const reloaded = new NativeBackendStore(join(root, 'store'))
    expect(reloaded.isEnabled()).toBe(true)
    expect(reloaded.record('acme.indexer')).toMatchObject({ workspaceWrite: ['/w'], consent: { packageVersion: '1.0.0' } })
    reloaded.forget('acme.indexer')
    expect(new NativeBackendStore(join(root, 'store')).record('acme.indexer')).toEqual({})

    writeFileSync(file, '{"schemaVersion":1,"enabled":true,"plugins":', { mode: 0o600 })
    expect(new NativeBackendStore(join(root, 'store')).isEnabled()).toBe(false)
    writeFileSync(file, JSON.stringify({ schemaVersion: 1, enabled: true, plugins: { x: { consent: { binarySha256: 'short' } } } }))
    expect(new NativeBackendStore(join(root, 'store')).record('x').consent).toBeUndefined()
    expect(readFileSync(file, 'utf8')).toContain('short')
  })
})

describe('agent tools on the launch spec (plan B1-b)', () => {
  const devmapTools = [
    {
      name: 'indexer_search', method: 'files.search', risk: 'read', title: 'Search', description: 'Search indexed files.',
      inputSchema: { type: 'object', required: ['q'], properties: { q: { type: 'string' } } },
    },
  ]
  // B1-a teaches the manifest parser `backend.agentTools`; until then the
  // field is read defensively from the parsed manifest, as here.
  function withTools(agentTools: unknown, id = 'acme.indexer') {
    writePackage({ system: ['fs'] })
    const parsed = readInstalledManifestV2(packageDir)
    return thirdPartyBackendLaunchSpec(
      {
        pluginId: id, packageVersion: '1.0.0', packageDir, views: [],
        backend: { entryFile: join(packageDir, 'backend', 'acme-indexer'), protocolVersion: 1, activation: 'startup' },
      },
      { ...parsed, id, backend: { ...parsed.backend!, agentTools } as never },
    )!
  }

  it('is unchanged for a package without agent tools (golden: same spec as main)', () => {
    const spec = writePackage({ system: ['fs'] })
    expect(spec.agentMethods).toEqual([])
    expect(Object.keys(spec.thirdParty).sort()).toEqual(['name', 'system'])
    expect(backendPermissionsKey(spec)).toBe(JSON.stringify({
      system: ['fs'], shell: null, methods: ['files.search'], events: ['files.indexProgress'],
    }))
  })

  it('projects valid declarations with defaults and the disclosure permissions, but no agent methods', () => {
    const spec = withTools(devmapTools)
    expect(spec.agentMethods).toEqual([])
    expect(spec.thirdParty.agentTools).toEqual([{ ...devmapTools[0], timeoutMs: 30_000 }])
    expect(spec.thirdParty.permissions).toEqual({ system: ['fs'], shell: null, scopes: null })
  })

  it('drops every tool of a package whose declaration breaks a contract rule', () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => undefined)
    try {
      // A bad name, an undeclared method, a reserved prefix, or nothing at all.
      expect(withTools([{ ...devmapTools[0], name: 'indexer_search\n' }]).thirdParty.agentTools).toBeUndefined()
      expect(withTools([{ ...devmapTools[0], method: 'files.delete' }]).thirdParty.agentTools).toBeUndefined()
      expect(withTools(devmapTools, 'acme.cli').thirdParty.agentTools).toBeUndefined()
      expect(withTools([]).thirdParty.agentTools).toBeUndefined()
    } finally {
      warn.mockRestore()
    }
  })

  it('opens agent methods only with the master switch on and a matching consent', () => {
    const spec = withTools(devmapTools)
    expect(consentedAgentMethods(spec, { masterSwitch: false, consentMatches: true })).toEqual([])
    expect(consentedAgentMethods(spec, { masterSwitch: true, consentMatches: false })).toEqual([])
    expect(consentedAgentMethods(spec, { masterSwitch: true, consentMatches: true })).toEqual(['files.search'])
    expect(consentedAgentMethods(writePackage({ system: ['fs'] }), { masterSwitch: true, consentMatches: true })).toEqual([])
  })
})

describe.skipIf(POSIX_SANDBOX_SKIPPED)('agent-tool consent and first-write confirmation', () => {
  it('reports consent for this exact package without prompting', async () => {
    const spec = writePackage({ system: ['fs'] })
    const { instance } = controller({ promptConsent: allow })
    await expect(instance.hasConsent(spec)).resolves.toBe(false)
    await instance.allow(spec)
    await expect(instance.hasConsent(spec)).resolves.toBe(true)
    expect(allow).not.toHaveBeenCalled()
    writePackage({ system: ['fs'] }, 'binary-v2')
    await expect(instance.hasConsent(spec)).resolves.toBe(false)
  })

  it('asks its own DB3 question naming the agent tool, apart from the view grant, once per version and consent', async () => {
    const spec = writePackage({ system: ['fs'] })
    const promptAgentToolWrite = vi.fn(async () => true)
    const promptWorkspaceWrite = vi.fn(async () => true)
    const { instance } = controller({ promptAgentToolWrite, promptWorkspaceWrite })
    const tool = { name: 'indexer_search', title: 'Search' }
    await expect(instance.confirmAgentToolWrite(spec, '/w1', tool)).resolves.toBe(false)
    await instance.allow(spec)
    // The view's "allow file changes" grant is not an answer to the agent question.
    store.setWorkspaceWrite('acme.indexer', '/w1', true)
    await expect(instance.confirmAgentToolWrite(spec, '/w1', tool)).resolves.toBe(true)
    await expect(instance.confirmAgentToolWrite(spec, '/w1', tool)).resolves.toBe(true)
    expect(promptAgentToolWrite).toHaveBeenCalledTimes(1)
    expect(promptAgentToolWrite).toHaveBeenCalledWith({
      pluginId: 'acme.indexer', name: 'Indexer', packageVersion: '1.0.0', workspacePath: '/w1', tool,
    })
    expect(promptWorkspaceWrite).not.toHaveBeenCalled()
    expect(store.record('acme.indexer').agentToolWrite).toMatchObject({ packageVersion: '1.0.0', workspaces: ['/w1'] })

    // An update asks again; so does a new consent; so does a disable.
    await expect(instance.confirmAgentToolWrite({ ...spec, packageVersion: '1.0.1' }, '/w1', tool)).resolves.toBe(true)
    expect(promptAgentToolWrite).toHaveBeenCalledTimes(2)
    await instance.allow(spec)
    expect(store.record('acme.indexer').agentToolWrite).toBeUndefined()
    store.setAgentToolWrite('acme.indexer', '1.0.0', store.record('acme.indexer').consent!.grantedAt, '/w1')
    store.setDisabled('acme.indexer', true)
    expect(store.record('acme.indexer').agentToolWrite).toBeUndefined()
    store.setDisabled('acme.indexer', false)

    promptAgentToolWrite.mockResolvedValue(false)
    await expect(instance.confirmAgentToolWrite(spec, '/w2', tool)).resolves.toBe(false)
    await expect(instance.confirmAgentToolWrite(spec, '/w2', tool)).resolves.toBe(false)
    expect(promptAgentToolWrite).toHaveBeenCalledTimes(3)
  })

  it('T4: an agent tool write with no answer on the card is asked again next time', async () => {
    const spec = writePackage({ system: ['fs'] })
    const promptAgentToolWrite = vi.fn(async (): Promise<boolean | null> => null)
    const { instance } = controller({ promptAgentToolWrite })
    const tool = { name: 'indexer_search', title: 'Search' }
    await instance.allow(spec)
    await expect(instance.confirmAgentToolWrite(spec, '/w1', tool)).resolves.toBe(false)
    promptAgentToolWrite.mockResolvedValue(true)
    await expect(instance.confirmAgentToolWrite(spec, '/w1', tool)).resolves.toBe(true)
    expect(promptAgentToolWrite).toHaveBeenCalledTimes(2)
  })

  it('counts agent tools as consented only when the consent covers their current set and their DB1 time is recorded', async () => {
    const parsed = (() => {
      writePackage({ system: ['fs'] })
      return readInstalledManifestV2(packageDir)
    })()
    const tools = [{ name: 'indexer_search', method: 'files.search', risk: 'read', title: 'Search', description: 'Search.', inputSchema: { type: 'object', properties: {} } }]
    const make = (agentTools: unknown) => thirdPartyBackendLaunchSpec(
      { pluginId: 'acme.indexer', packageVersion: '1.0.0', packageDir, views: [], backend: { entryFile: join(packageDir, 'backend', 'acme-indexer'), protocolVersion: 1, activation: 'startup' } },
      { ...parsed, backend: { ...parsed.backend!, agentTools } as never },
    )!
    const spec = make(tools)
    const { instance } = controller()
    // A consent from before the package declared tools covers the backend, not the tools.
    const plain = make(undefined)
    await instance.allow(plain)
    await expect(instance.hasConsent(plain)).resolves.toBe(true)
    await expect(instance.hasAgentToolsConsent(plain)).resolves.toBe(false)
    await expect(instance.hasAgentToolsConsent(spec)).resolves.toBe(false)
    // B1-a: the tools' digest is part of the permissions key, and the consent records the DB1 time.
    await instance.allow(spec)
    expect(store.record('acme.indexer').consent!.permissionsKey).toContain(agentToolsDigest(spec.thirdParty.agentTools!))
    await expect(instance.hasAgentToolsConsent(spec)).resolves.toBe(true)
    await expect(instance.hasAgentToolsConsent(make([{ ...tools[0], description: 'Search better.' }]))).resolves.toBe(false)
    // Without its DB1 time the package holds no names, as in the listing.
    store.clearAgentToolsSince('acme.indexer')
    await expect(instance.hasAgentToolsConsent(spec)).resolves.toBe(false)
  })

  it('lets an agent write through the bridge only inside a write-tool call with the DB3 answer, never prompting', async () => {
    const spec = writePackage({ system: ['fs'] })
    const port = { writeFile: vi.fn(async () => ({ ok: true })) } as unknown as PlansFilesystemPort
    const promptWorkspaceWrite = vi.fn(async () => true)
    let call: { pluginId: string; risk: 'read' | 'write'; workspaceRoot: string } | undefined
    const { instance } = controller({ promptWorkspaceWrite, filesystemPort: () => port, agentToolCall: () => call })
    await instance.allow(spec)
    const admission = await instance.admit(spec, undefined)
    const context = {
      runtime: { pluginId: 'acme.indexer', packageVersion: '1.0.0', workspaceId: 'w', instanceId: 'i', contributionKey: 'k', hostWindowId: null, initiator: { kind: 'agent', source: 'mcp', id: 'agent-1' } },
      workspacePath: '/w1', authorizedPlanRoot: '/w1', requestId: 'b', signal: new AbortController().signal, emit: () => undefined,
    } as unknown as PlansBridgeContext
    const request = { id: 'b', origin: { kind: 'call' as const, requestId: 'r' }, port: 'filesystem' as const, operation: 'write_file', arguments: { rel_path: 'a', content: 'x' } as never }
    // Outside a call, inside a read-tool call, or without the DB3 answer: refused.
    await expect(admission.bridgeDispatcher.dispatch(request, context)).rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
    call = { pluginId: 'acme.indexer', risk: 'read', workspaceRoot: '/w1' }
    store.setWorkspaceWrite('acme.indexer', '/w1', true)
    await expect(admission.bridgeDispatcher.dispatch(request, context)).rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
    call = { pluginId: 'acme.indexer', risk: 'write', workspaceRoot: '/w1' }
    await expect(admission.bridgeDispatcher.dispatch(request, context)).rejects.toMatchObject({ code: 'CAPABILITY_DENIED' })
    store.setAgentToolWrite('acme.indexer', '1.0.0', store.record('acme.indexer').consent!.grantedAt, '/w1')
    await expect(admission.bridgeDispatcher.dispatch(request, context)).resolves.toEqual({ ok: true })
    expect(promptWorkspaceWrite).not.toHaveBeenCalled()
  })

  it('tells the agent-tool catalog when the first-use dialog grants consent', async () => {
    const spec = writePackage({ system: ['fs'] })
    const onConsentGranted = vi.fn()
    const { instance } = controller({ promptConsent: allow, onConsentGranted })
    await instance.admit(spec, undefined)
    expect(onConsentGranted).toHaveBeenCalledWith('acme.indexer')
  })
})

describe('NativeBackendStore agent-tool switches', () => {
  it('are off by default and leave the file as on main until changed', () => {
    const fresh = new NativeBackendStore(join(root, 'switch-store'))
    expect(fresh.agentToolSwitches()).toEqual({ enabled: false, externalCallers: false, firstParty: true })
    fresh.setEnabled(true)
    const file = JSON.parse(readFileSync(join(root, 'switch-store', 'native-backends.json'), 'utf8'))
    expect(file).toEqual({ schemaVersion: 1, enabled: true, plugins: {} })
  })

  it('persist each switch and read a malformed value as off', () => {
    const switches = new NativeBackendStore(join(root, 'switch-store'))
    switches.setAgentToolSwitches({ enabled: true })
    switches.setAgentToolSwitches({ externalCallers: true })
    expect(new NativeBackendStore(join(root, 'switch-store')).agentToolSwitches()).toEqual({ enabled: true, externalCallers: true, firstParty: true })
    writeFileSync(join(root, 'switch-store', 'native-backends.json'), JSON.stringify({
      schemaVersion: 1, enabled: false, plugins: {}, agentTools: { enabled: 'yes', externalCallers: 1 },
    }))
    expect(new NativeBackendStore(join(root, 'switch-store')).agentToolSwitches()).toEqual({ enabled: false, externalCallers: false, firstParty: true })
  })

  it('keeps the first-party switch on by default, persists it off, and reads only false as off', () => {
    const switches = new NativeBackendStore(join(root, 'switch-store'))
    switches.setAgentToolSwitches({ firstParty: false })
    expect(new NativeBackendStore(join(root, 'switch-store')).agentToolSwitches()).toEqual({ enabled: false, externalCallers: false, firstParty: false })
    switches.setAgentToolSwitches({ firstParty: true })
    expect(new NativeBackendStore(join(root, 'switch-store')).agentToolSwitches().firstParty).toBe(true)
    writeFileSync(join(root, 'switch-store', 'native-backends.json'), JSON.stringify({
      schemaVersion: 1, enabled: false, plugins: {}, agentTools: { enabled: false, externalCallers: false, firstParty: 'no' },
    }))
    expect(new NativeBackendStore(join(root, 'switch-store')).agentToolSwitches().firstParty).toBe(true)
  })

  it('turns external clients off with the agent switch, so turning it on never re-enables them silently', () => {
    const switches = new NativeBackendStore(join(root, 'switch-store'))
    switches.setAgentToolSwitches({ enabled: true })
    switches.setAgentToolSwitches({ externalCallers: true })
    switches.setAgentToolSwitches({ enabled: false })
    expect(switches.agentToolSwitches()).toEqual({ enabled: false, externalCallers: false, firstParty: true })
    switches.setAgentToolSwitches({ enabled: true })
    expect(switches.agentToolSwitches()).toEqual({ enabled: true, externalCallers: false, firstParty: true })
  })

  it('turns a switch off in memory even when the save fails', () => {
    const switches = new NativeBackendStore(join(root, 'switch-store'))
    switches.setAgentToolSwitches({ enabled: true })
    const write = vi.spyOn(OwnerOnlyJsonPersistence.prototype, 'write').mockImplementation(() => {
      throw new Error('disk full')
    })
    try {
      expect(() => switches.setAgentToolSwitches({ enabled: false })).toThrow('disk full')
      expect(switches.agentToolSwitches().enabled).toBe(false)
      expect(() => switches.setAgentToolSwitches({ enabled: true })).toThrow('disk full')
      expect(switches.agentToolSwitches().enabled).toBe(false)
    } finally {
      write.mockRestore()
    }
  })
})

describe('native backend consent text', () => {
  const base = {
    pluginId: 'acme.indexer', name: 'Indexer', packageVersion: '1.0.0', methods: ['files.search'], agentTools: [], update: false,
  }

  // G8: the web port and a refused sandbox request, stated in every locale.
  it('discloses web control and a refused sandbox request, the request first', () => {
    const plain = nativeBackendConsentText({ ...base, system: [] }).detail
    expect(plain).not.toContain('sign-ins')
    expect(plain).not.toContain('without the sandbox')
    const prompt = { ...base, system: ['web' as const], sandboxRequest: 'none' as const }
    const detail = nativeBackendConsentText(prompt).detail
    expect(detail.startsWith('Warning: this Navide plugin asks to run without the sandbox.')).toBe(true)
    expect(detail).toContain('runs in the sandbox like every other third-party Navide plugin')
    expect(detail).toContain('it uses your sign-ins on those sites')
    expect(nativeBackendConsentText(prompt, 'zh-TW').detail).toContain('此 Navide 外掛要求免沙盒')
    expect(nativeBackendConsentText(prompt, 'zh-TW').detail).toContain('登入身分')
    expect(nativeBackendConsentText(prompt, 'ja-JP').detail).toContain('サンドボックスなしでの実行')
  })

  it('has its own text in every UI locale', () => {
    const prompt = { ...base, system: ['fs' as const, 'web' as const], sandboxRequest: 'none' as const, shell: 'allowlist' as const }
    const english = nativeBackendConsentText(prompt)
    for (const locale of SUPPORTED_LOCALES.filter((l) => l !== 'en-US')) {
      const text = nativeBackendConsentText(prompt, locale)
      expect(text.title, locale).not.toBe(english.title)
      expect(text.detail.split('\n\n').length, locale).toBe(english.detail.split('\n\n').length)
      for (const [index, paragraph] of text.detail.split('\n\n').entries()) {
        expect(paragraph, `${locale} paragraph ${index}`).not.toBe(english.detail.split('\n\n')[index])
      }
      expect(text.buttons, locale).not.toEqual(english.buttons)
    }
  })

  // G8 review M1: fs and web together can send workspace files to websites.
  it('says that fs and web together can upload workspace files', () => {
    expect(nativeBackendConsentText({ ...base, system: ['fs', 'web'] }).detail).toContain('upload files from that workspace to websites')
    expect(nativeBackendConsentText({ ...base, system: ['fs', 'web'] }, 'zh-TW').detail).toContain('上傳到網站')
    expect(nativeBackendConsentText({ ...base, system: ['web'] }).detail).not.toContain('upload')
    expect(nativeBackendConsentText({ ...base, system: ['fs'] }).detail).not.toContain('upload')
  })

  // G8 (ii): the separate web port question names the new ability, never a change.
  it('asks about the web port in its own words, in every locale', () => {
    const prompt = { pluginId: 'acme.indexer', name: 'Indexer', packageVersion: '1.0.0', upload: false }
    const english = nativeBackendWebPortText(prompt)
    expect(english.message).toBe('Since Navide 0.2.53, the native code of Indexer can also operate web pages you are signed in to. Allow it?')
    expect(english.detail).toContain('the plugin and its native code keep running as before')
    expect(nativeBackendWebPortText(prompt, 'zh-TW').message).toBe('Navide 0.2.53 起，Indexer 的原生程式也能操作你已登入的網頁。要允許嗎？')
    expect(nativeBackendWebPortText({ ...prompt, upload: true }).detail).toContain('upload files')
    for (const locale of SUPPORTED_LOCALES) {
      const text = nativeBackendWebPortText({ ...prompt, upload: true }, locale)
      expect(text.message, locale).toContain('0.2.53')
      expect(text.message, locale).toContain('Indexer')
      expect(text.message, locale).not.toContain('changed')
      expect(text.message, locale).not.toContain('有變更')
      expect(text.detail.split('\n\n').length, locale).toBe(2)
      if (locale === 'en-US') continue
      expect(text.title, locale).not.toBe(english.title)
      expect(text.message, locale).not.toBe(english.message)
      for (const [index, paragraph] of text.detail.split('\n\n').entries()) {
        expect(paragraph, `${locale} ${index}`).not.toBe(nativeBackendWebPortText({ ...prompt, upload: true }).detail.split('\n\n')[index])
      }
    }
  })

  it('names the hosts a backend with network.backend may reach, and no longer says it has no network', () => {
    const plain = nativeBackendConsentText({ ...base, system: [] }).detail
    expect(plain).toContain('it has no network access')
    const prompt = { ...base, system: [], networkHosts: ['b.example.com', 'a.example.com'] }
    const detail = nativeBackendConsentText(prompt).detail
    expect(detail).toContain('connect, through Navide, to a.example.com, b.example.com')
    expect(detail).not.toContain('it has no network access')
    expect(nativeBackendConsentText(prompt, 'zh-TW').detail).toContain('透過 Navide 連到 a.example.com、b.example.com')
    expect(nativeBackendConsentText(prompt, 'ja-JP').detail).toContain('a.example.com、b.example.com')
    expect(detail).not.toContain('every service and port')
  })

  it('says every port of a declared localhost or IPv4 address is reachable (C2 review item b)', () => {
    const prompt = { ...base, system: [], networkHosts: ['api.example.com', 'localhost', '10.0.0.5'] }
    expect(nativeBackendConsentText(prompt).detail)
      .toContain('For 10.0.0.5, localhost, that includes every service and port on this computer or at that address.')
    expect(nativeBackendConsentText(prompt, 'zh-TW').detail).toContain('10.0.0.5、localhost 包含這台電腦或該位址上的所有服務與連接埠。')
    expect(nativeBackendConsentText(prompt, 'ja-JP').detail).toContain('10.0.0.5、localhost では')
  })

  // Plan B D-g: localized, with the methods listed.
  it('lists the methods the backend serves, sorted, in every locale', () => {
    const prompt = { ...base, system: [], methods: ['files.search', 'files.index'] }
    expect(nativeBackendConsentText(prompt).detail).toContain('Methods it serves: files.index, files.search.')
    expect(nativeBackendConsentText(prompt, 'zh-TW').detail).toContain('它提供的方法：files.index、files.search。')
    expect(nativeBackendConsentText(prompt, 'ja-JP').detail).toContain('提供するメソッド：files.index、files.search。')
    expect(nativeBackendConsentText({ ...prompt, methods: [] }).detail).toContain('It declares no methods.')
    // C3: a package that offers agent tools says that allowing it turns the switch on.
    const withTools = {
      ...prompt,
      agentTools: [{ name: 'files_search', method: 'files.search', risk: 'read' as const, title: 'Search', description: 'Search files', timeoutMs: 30000, inputSchema: {} }],
    }
    expect(nativeBackendConsentText(withTools).detail).toContain('allowing turns it on')
    expect(nativeBackendConsentText(withTools).detail).toContain('a setting you made there stays as you left it')
    expect(nativeBackendConsentText(withTools, 'zh-TW').detail).toContain('允許會把它打開')
    expect(nativeBackendConsentText(withTools, 'ja-JP').detail).toContain('許可と同時にオンになります')
    expect(nativeBackendConsentText(prompt).detail).not.toContain('allowing turns it on')
  })

  it.each(['zh-TW', 'ja-JP'] as const)('localizes the whole dialog (%s) and keeps the shell disclosure honest', (locale) => {
    const plain = nativeBackendConsentText({ ...base, system: ['fs'] }, locale)
    const shell = nativeBackendConsentText({ ...base, system: ['fs'], shell: 'allowlist' }, locale)
    for (const text of [plain, shell]) {
      expect(`${text.title}${text.message}${text.detail}${text.buttons.join('')}`).not.toMatch(/[A-Za-z]{4,} [a-z]{3,} [a-z]{3,}/)
      expect(text.detail).toContain('Navide')
    }
    expect(shell.detail).toMatch(/高風險|高リスク/)
    expect(shell.detail).toContain('git push')
    expect(shell.detail).not.toContain(plain.detail.split('\n\n')[0])
    expect(shell.detail).toMatch(/30/)
  })

  it('names the Navide plugins settings page, not the CLI extensions page', () => {
    const { detail, title, buttons } = nativeBackendConsentText({ ...base, system: [] })
    expect(detail).toContain('Settings → Navide Plugins')
    expect(detail).not.toContain('Settings → Extensions')
    expect(title).toBe('Native code')
    expect(buttons).toEqual(['Don\'t allow', 'Allow'])
  })

  it('says "no network access" only for a package without shell', () => {
    for (const system of [[], ['fs']] as const) {
      const { message, detail } = nativeBackendConsentText({ ...base, system: [...system] })
      expect(message).toBe('Indexer contains native code that runs on your computer. Allow it to run?')
      expect(detail).toContain('it has no network access')
      expect(detail).not.toMatch(/git|gh|glab|high risk/i)
    }
  })

  it('discloses shell as high risk that can contact network hosts and send workspace data, and never claims no network', () => {
    const { detail } = nativeBackendConsentText({ ...base, system: ['fs'], shell: 'allowlist' })
    expect(detail).not.toMatch(/no network/i)
    expect(detail).toContain('High risk')
    expect(detail).toContain('git, gh and glab')
    expect(detail).toContain('can contact network hosts')
    expect(detail).toContain('send data from this workspace')
    expect(detail).toContain('cannot open network connections itself')
    // Through git a shell package reads and changes workspace files without
    // the file-change grant: the text must not claim otherwise (review M1).
    for (const system of [[], ['fs']] as const) {
      const text = nativeBackendConsentText({ ...base, system: [...system], shell: 'allowlist' }).detail
      expect(text).not.toContain('no access to your files')
      expect(text).not.toContain('Changing files needs your separate permission')
      expect(text).toContain('Through git it can read and change files tracked in this workspace and delete untracked files, without the separate file-change permission.')
      expect(text).toContain('Commands it has already started when you disable it or revoke its permission run to completion (up to about 30 seconds).')
    }
    expect(nativeBackendConsentText({ ...base, system: ['fs'], shell: 'allowlist' }).detail).toContain('It asks to read files in the workspace you open it in.')
    expect(nativeBackendConsentText({ ...base, system: ['fs'] }).detail).not.toContain('run to completion')
    const update = nativeBackendConsentText({ ...base, system: [], shell: 'allowlist', update: true })
    expect(update.message).toBe('Indexer 1.0.0 changed its native code or permissions. Allow it to run?')
    expect(update.detail).not.toMatch(/no network/i)
  })

  it('lists each agent tool with its method, declared claim and timeout, plus count and size', () => {
    const agentTools = [
      { name: 'indexer_find', method: 'files.search', risk: 'read', title: 'Find', description: 'Find files.',
        inputSchema: { type: 'object', properties: { q: { type: 'string' } } }, timeoutMs: 30000 },
      { name: 'indexer_tag', method: 'files.tag', risk: 'write', title: 'Tag', description: 'Tag a file.',
        inputSchema: { type: 'object' }, timeoutMs: 5000 },
    ] as const
    const { detail } = nativeBackendConsentText({ ...base, system: ['fs'], agentTools: [...agentTools] })
    expect(detail).toContain(
      `Agents will be able to call these 2 tools of Indexer (their text and input schemas total ${
        Buffer.byteLength(JSON.stringify(agentTools))} bytes):`,
    )
    expect(detail).toContain('• indexer_find → files.search (declared read-only, times out after 30 s)')
    expect(detail).toContain('• indexer_tag → files.tag (declared as changing data, times out after 5 s)')
    expect(detail).toContain("Each tool's full description and input schema are shown in Settings → Navide Plugins.")
    expect(detail).not.toContain('"properties"')
    expect(detail.indexOf('Agents will be able')).toBeLessThan(detail.indexOf('You can disable it at any time'))
    expect(nativeBackendConsentText({ ...base, system: ['fs'], agentTools: [] }).detail).not.toContain('Agents will')
  })

  // D-g with #346: the agent-tool section is in the dialog's language too.
  it.each([
    ['zh-TW', 'agent 將可以呼叫 Indexer 的這 1 個工具', '• indexer_find → files.search（外掛宣告為唯讀，30 秒後逾時）', '「設定 → Navide 外掛」'],
    ['ja-JP', 'agent は Indexer のこれら 1 個のツールを呼び出せるようになります', '• indexer_find → files.search（プラグインの宣言：読み取り専用、30 秒でタイムアウト）', '「設定 → Navide プラグイン」'],
  ] as const)('words the agent tools in the dialog language (%s)', (locale, intro, line, schema) => {
    const tool = {
      name: 'indexer_find', method: 'files.search', risk: 'read' as const, title: 'Find', description: 'Find files.',
      inputSchema: { type: 'object' }, timeoutMs: 30000,
    }
    const { detail } = nativeBackendConsentText({ ...base, system: ['fs'], agentTools: [tool] }, locale)
    expect(detail).toContain(intro)
    expect(detail).toContain(line)
    expect(detail).toContain(schema)
    expect(detail).not.toMatch(/Agents will|Input schema|declared read-only|What these tools return/)
  })

  it('keeps invisible characters in a tool schema out of the dialog (the schema is on the Settings page)', () => {
    const tool = {
      name: 'indexer_find', method: 'files.search', risk: 'read' as const, title: 'Find', description: 'Find files.',
      inputSchema: { type: 'object', properties: { 'k\u202ex': { enum: ['a\u200bb', 'v\ufe0f'] } } }, timeoutMs: 30000,
    }
    const { detail } = nativeBackendConsentText({ ...base, system: ['fs'], agentTools: [tool] })
    expect(detail).not.toMatch(/[\u200b\u202e\ufe0f]/)
    expect(detail).not.toContain('enum')
  })

  // A native message box does not scroll: 15 tools with ~10 KB of schemas
  // (devmap 0.0.4) ran past the screen and hid the Allow button.
  it('stays bounded for many tools with large schemas and still names every tool and the risks', () => {
    const agentTools = Array.from({ length: 15 }, (_, index) => ({
      name: `devmap_tool_${index}`, method: `devmap.method${index}`, risk: index % 2 ? 'write' as const : 'read' as const,
      title: `Tool ${index}`, description: 'Reads or changes the development map. '.repeat(8),
      inputSchema: {
        type: 'object',
        properties: Object.fromEntries(Array.from({ length: 8 }, (_, key) => [
          `field${key}`, { type: 'string', description: 'A long field description for the schema. '.repeat(1) },
        ])),
      },
      timeoutMs: 30000,
    }))
    expect(Buffer.byteLength(JSON.stringify(agentTools))).toBeGreaterThan(10_000)
    const methods = agentTools.map((tool) => tool.method)
    const { message, detail } = nativeBackendConsentText({ ...base, system: ['fs'], shell: 'allowlist', methods, agentTools })
    expect(message.length + detail.length).toBeLessThan(3_500)
    expect(detail.split('\n').length).toBeLessThan(30)
    expect(detail).toContain('High risk:')
    expect(detail).toContain('Navide runs it in a sandbox')
    expect(detail).toContain(`Methods it serves: ${[...methods].sort().join(', ')}.`)
    for (const tool of agentTools) expect(detail).toContain(tool.name)
    expect(detail).toContain('• devmap_tool_0 → devmap.method0 (declared read-only, times out after 30 s)')
    expect(detail).toContain('• and 7 more (3 declared as changing data): devmap_tool_8, devmap_tool_9, devmap_tool_10')
    expect(detail).not.toContain('devmap_tool_8 →')
    expect(detail).toContain('Settings → Navide Plugins')
  })
})

describe('first-write confirmation for a first-party agent tool (navide.browser)', () => {
  function browserSpec(pluginId = 'navide.browser', version = '1.0.0'): ThirdPartyLaunchSpec {
    return {
      pluginId, packageVersion: version, packageDir: '/pkgs/browser', entryFile: '/pkgs/browser/backend/navide-browser',
      protocolVersion: 1, activation: 'startup', approvedMethods: ['browser.act'], agentMethods: [], approvedEvents: [],
      approvedBridgePorts: ['web'], thirdParty: { name: 'Browser', system: ['ui', 'web'] },
    }
  }
  const tool = { name: 'browser_act', title: 'Act' }

  it('asks once per version and workspace without any native-backend consent', async () => {
    const promptAgentToolWrite = vi.fn(async () => true)
    const { instance } = controller({ promptAgentToolWrite })
    store.setEnabled(false)
    await expect(instance.confirmFirstPartyAgentToolWrite(browserSpec(), '/w1', tool)).resolves.toBe(true)
    await expect(instance.confirmFirstPartyAgentToolWrite(browserSpec(), '/w1', tool)).resolves.toBe(true)
    expect(promptAgentToolWrite).toHaveBeenCalledTimes(1)
    expect(store.record('navide.browser').consent).toBeUndefined()
    await expect(instance.confirmFirstPartyAgentToolWrite(browserSpec('navide.browser', '1.0.1'), '/w1', tool)).resolves.toBe(true)
    expect(promptAgentToolWrite).toHaveBeenCalledTimes(2)
    promptAgentToolWrite.mockResolvedValue(false)
    await expect(instance.confirmFirstPartyAgentToolWrite(browserSpec(), '/w2', tool)).resolves.toBe(false)
  })

  it('never answers for a third-party package, and the third-party path still needs consent', async () => {
    const promptAgentToolWrite = vi.fn(async () => true)
    const { instance } = controller({ promptAgentToolWrite })
    await expect(instance.confirmFirstPartyAgentToolWrite(browserSpec('acme.browser'), '/w1', tool)).resolves.toBe(false)
    await expect(instance.confirmAgentToolWrite(browserSpec('acme.browser'), '/w1', tool)).resolves.toBe(false)
    // A first-party write answer is not a consent a third-party path accepts.
    await expect(instance.confirmAgentToolWrite(browserSpec(), '/w1', tool)).resolves.toBe(false)
    expect(promptAgentToolWrite).not.toHaveBeenCalled()
  })
})
