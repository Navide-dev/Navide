import { createHash, randomUUID } from 'node:crypto'
import { validateAgentConfirmOperation, type AgentConfirmCaller } from './agentConfirm'
import { validateAgentNotifyOperation } from './agentNotify'
import type { AgentToolPackage } from './pluginAgentToolsHost'
import { createReadStream, mkdirSync, readFileSync, realpathSync } from 'node:fs'
import { readdir, readlink } from 'node:fs/promises'
import { homedir } from 'node:os'
import { join, sep } from 'node:path'
import type { ChildProcessWithoutNullStreams, SpawnOptions } from 'node:child_process'
import {
  BackendPluginError,
  type BackendPluginLaunchSpec,
} from './pluginBackendSupervisor'
import {
  PlansBridgeError,
  type BackendBridgeDispatcher,
  type PlansBridgeContext,
  type BackendBridgePort,
  type PlansBridgeRequest,
  type PlansFilesystemPort,
  type PlansWebPort,
} from './plansBridge'
import {
  FIRST_PARTY_PORT_NAMESPACE,
  isFirstPartyAgentToolActivation,
  isFirstPartyAgentToolPlugin,
  isFirstPartyBackendPlugin,
} from './pluginFirstPartyBackends'
import { validateAgentsOperation } from './agentsCapability'
import { GROUP_CHAT_BRIDGE_OPERATIONS, validateGroupChatOperation } from './groupChatCapability'
import { validateSecretsOperation, type SecretsOperation } from './pluginSecrets'
import {
  createHostSandboxProbe,
  resolveBackendSandbox,
  sandboxedSpawnProcess,
  type BackendSandboxProbe,
} from './pluginBackendSandbox'
import { appContainerName, createAppContainerWatchdogDeps, removeAppContainer } from './pluginBackendSandboxWindows'
import {
  killEscapedSandboxProcesses,
  defaultStdoutPendingThreshold,
  killSandboxProcessesSync,
  sandboxIdentity,
  watchBackendResources,
  type BackendResourceStatus,
  type BackendResourceWatch,
  type ResourceExceeded,
  type ResourceNotifyMode,
  type ResourceViolation,
  type SandboxIdentity,
} from './pluginBackendResourceWatchdog'
import type { PluginResourceDecision, PluginResourceDecisionRow } from '../../shared/pluginResourceDecision'
import { PRE_INSTALL_CONSENT, type NativeBackendStore } from './pluginNativeBackendStore'
import { OFFICIAL_RECEIPT_NAME, type PluginActivationCatalogEntry } from './installedPlugins'
import {
  REGISTRY_ARTIFACT_NAME,
  REGISTRY_RECEIPT_NAME,
  REGISTRY_TRUST_SNAPSHOT_NAME,
} from './pluginInstalledTrust'
import { PLUGIN_QUARANTINE_MARKER } from './pluginInstallPaths'
import { isManifestV2, parseInstalledManifest } from './pluginManifest'
import { parseManifestJson } from './pluginManifestJson'
import type { PluginManifestV2, PluginSystemNamespace } from './pluginManifestV2'
import { HOST_SHELL_EXECUTABLE_ALLOWLIST } from './pluginCapabilityCatalog'
import { canonicalExistingDirectory } from './workspacePathPolicy'
import { validateAgentTools, agentToolViewId, isValidAgentInstructions } from '../../shared/pluginAgentTools'
import {
  canonicalContractJson,
  computeDisclosure,
  type DisclosureAgentTool,
  type DisclosureManifestInput,
} from '../../shared/pluginDisclosure'
import type { JsonValue } from './pluginBackendSupervisor'
import { hostStrings, type HostStringTable, type SupportedLocale } from '../hostLocale'
import { infoMain } from '../main-log'
import { pluginLimits } from './pluginLimitSettings'

/**
 * Admission control for third-party package backends (every package backend
 * not on the first-party list, pluginFirstPartyBackends.ts: Plans and the
 * browser start outside this gate).
 *
 * A third-party child starts only when ALL of these hold, checked again before
 * every (re)spawn: the global switch is on, the user has not disabled the
 * plugin, the user consented to this exact binary and permission set (the
 * install is the first consent, see requestConsent), the
 * platform sandbox is available, and the crash breaker is closed. The child
 * then runs under the OS sandbox and the resource watchdog, and reaches the
 * Host only through a filesystem bridge limited to its bound workspace and,
 * when it declares `shell: "allowlist"`, the Host shell broker (DB5). The
 * backend never executes anything itself: the broker runs git/gh/glab under the
 * same rules as a view's shell.run. Declared agent tools are part of what the
 * user consents to (backendPermissionsKey) and are listed in the consent
 * dialog. MCP agents reach a third-party method only through a consented agent
 * tool, and only while the "let agents call tools from third-party Navide
 * plugins" switch is on: `agentMethods` stays empty here and agent-tool
 * bindings get their methods from the Host's agent-tool catalog
 * (pluginAgentToolsHost.ts).
 */

export type ThirdPartyBackendInfo = NonNullable<BackendPluginLaunchSpec['thirdParty']>

export type ThirdPartyLaunchSpec = BackendPluginLaunchSpec & { thirdParty: ThirdPartyBackendInfo }

export function isThirdPartyLaunchSpec(activation: BackendPluginLaunchSpec): activation is ThirdPartyLaunchSpec {
  return activation.thirdParty !== undefined
}

/** Read the Host-owned manifest of an installed v2 package. */
export function readInstalledManifestV2(packageDir: string): PluginManifestV2 {
  const manifest = parseInstalledManifest(parseManifestJson(readFileSync(join(packageDir, 'manifest.json'), 'utf8')))
  if (!isManifestV2(manifest)) throw new Error('third-party backend requires a Manifest v2 package')
  return manifest
}

/**
 * The agent tools a manifest declares, with their disclosure `permissions`,
 * or null when it declares none. `backend.agentTools` is read defensively
 * from the parsed manifest: a package whose declaration fails any contract
 * rule (validateAgentTools) contributes no tools at all.
 */
export function declaredAgentTools(manifest: PluginManifestV2): Pick<ThirdPartyBackendInfo, 'agentTools' | 'permissions'> | null {
  const declared = (manifest.backend as { agentTools?: unknown } | undefined)?.agentTools
  const viewDeclared = (manifest.contributes as { agentTools?: unknown } | undefined)?.agentTools
  if (declared === undefined && viewDeclared === undefined) return null
  const errors = validateAgentTools({ id: manifest.id, backend: manifest.backend, contributes: manifest.contributes })
  const count = (Array.isArray(declared) ? declared.length : 0) + (Array.isArray(viewDeclared) ? viewDeclared.length : 0)
  if (errors.length > 0 || count === 0) {
    if (errors.length > 0) {
      console.warn(`[plugin-backend] ${manifest.id} declares invalid agent tools: ${errors.map((error) => error.code).join(', ')}`)
    }
    return null
  }
  const disclosure = computeDisclosure(manifest as unknown as DisclosureManifestInput)
  return { agentTools: disclosure.agentTools, permissions: disclosure.permissions }
}

/** The manifest's `agentInstructions` as a spread for `thirdParty`; nothing
 *  when it declares none (or, read defensively, an invalid one). */
export function declaredAgentInstructions(manifest: PluginManifestV2): { agentInstructions?: string } {
  const value = (manifest as { agentInstructions?: unknown }).agentInstructions
  return isValidAgentInstructions(value) ? { agentInstructions: value } : {}
}

/** Project one installed package's backend into a sandboxed launch spec. The
 * method/event allowlists come from the manifest; the bridge ports are the
 * workspace filesystem when the package declares `fs`, and the Host shell
 * broker when it declares `shell: "allowlist"`. A backend that declares no
 * methods can never be called, so it is never started. */
export function thirdPartyBackendLaunchSpec(
  activation: PluginActivationCatalogEntry,
  manifest: PluginManifestV2 = readInstalledManifestV2(activation.packageDir),
): ThirdPartyLaunchSpec | null {
  if (!activation.backend || !manifest.backend || manifest.id !== activation.pluginId) return null
  if (!manifest.backend.methods?.length) return null
  const system = [...(manifest.permissions.system ?? [])]
  const agentTools = declaredAgentTools(manifest)
  return {
    pluginId: activation.pluginId,
    packageVersion: activation.packageVersion,
    packageDir: activation.packageDir,
    entryFile: activation.backend.entryFile,
    protocolVersion: activation.backend.protocolVersion,
    activation: activation.backend.activation,
    approvedMethods: [...(manifest.backend.methods ?? [])],
    agentMethods: [],
    approvedEvents: [...(manifest.backend.events ?? [])],
    approvedBridgePorts: [
      ...(system.includes('fs') ? ['filesystem' as const] : []),
      ...(manifest.permissions.shell === 'allowlist' ? ['shell' as const] : []),
      ...(system.includes('agents') ? ['agents' as const] : []),
      ...(system.includes('agentMessages') ? ['agent-message-bodies' as const] : []),
      ...(system.includes('secrets') ? ['secrets' as const] : []),
      ...(system.includes('agentNotify') ? ['agent-notify' as const] : []),
      ...(system.includes('agentConfirm') ? ['agent-confirm' as const] : []),
      ...(system.includes('groupChat') ? ['group-chat' as const] : []),
      // G8: the package's own Host browser views, as navide.browser has them.
      ...(system.includes('web') ? ['web' as const] : []),
      // 0.2.53: only a package that declares `permissions.network.backend`.
      ...(manifest.permissions.network?.backend ? ['network' as const] : []),
    ],
    thirdParty: {
      name: manifest.name,
      system,
      ...(manifest.permissions.shell ? { shell: manifest.permissions.shell } : {}),
      ...(manifest.permissions.shell === 'allowlist' && manifest.permissions.shellExecutables
        ? { shellExecutables: [...manifest.permissions.shellExecutables] }
        : {}),
      ...(agentTools ?? {}),
      ...declaredAgentInstructions(manifest),
      // G8: disclosed only; the backend still runs in the sandbox.
      ...(manifest.backend.sandbox === 'none' ? { sandboxRequest: 'none' as const } : {}),
      ...(manifest.permissions.network?.backend ? { networkHosts: [...manifest.permissions.network.hosts] } : {}),
      ...(manifest.backend.channelAdapters?.length
        ? { channelAdapters: structuredClone(manifest.backend.channelAdapters) }
        : {}),
    },
  }
}

/** The DB3 record of a first-party agent tool stands in this field for the
 *  native-backend consent time a third-party one is bound to. It is never a
 *  timestamp, so no consent ever matches it. */
const FIRST_PARTY_WRITE_GRANT = 'first-party'

/** The installed packages the 0.2.32 pre-0.2.31 install migration looks at
 * (NativeBackendStore.migratePreInstallConsent): every installed backend
 * that goes through the third-party gate, except a Developer Mode folder's,
 * which keeps its folder-bound consent. */
export function preInstallConsentCandidates(
  catalog: readonly PluginActivationCatalogEntry[],
  developerFolderIds: ReadonlySet<string>,
): Array<{ pluginId: string; packageVersion: string }> {
  return catalog
    .filter((activation) =>
      activation.backend !== undefined && activation.pluginId !== 'navide.plans' &&
      !isFirstPartyBackendPlugin(activation.pluginId) && !developerFolderIds.has(activation.pluginId))
    .map((activation) => ({ pluginId: activation.pluginId, packageVersion: activation.packageVersion }))
}

/**
 * Project a first-party package backend other than Plans (pluginFirstPartyBackends.ts)
 * into a launch spec. It has no `thirdParty` part, so it never goes through
 * the third-party admission gate: it starts like Plans, without the global
 * switch, per-version consent or OS sandbox. Its methods and events come from
 * its manifest; its bridge ports are the ones the first-party list gives it,
 * each only when the manifest declares the matching system permission. Agents
 * reach it only through agent tools: `agentMethods` stays empty. Only a
 * package the Official Registry installed or the App bundle carries is
 * projected; any other yields null.
 */
export function firstPartyBackendLaunchSpec(
  activation: PluginActivationCatalogEntry,
  manifest?: PluginManifestV2,
): BackendPluginLaunchSpec | null {
  if (!isFirstPartyAgentToolActivation(activation) || !activation.backend) return null
  const parsed = manifest ?? readInstalledManifestV2(activation.packageDir)
  if (!parsed.backend || parsed.id !== activation.pluginId || !parsed.backend.methods?.length) return null
  const system = parsed.permissions.system ?? []
  return {
    pluginId: activation.pluginId,
    packageVersion: activation.packageVersion,
    packageDir: activation.packageDir,
    entryFile: activation.backend.entryFile,
    protocolVersion: activation.backend.protocolVersion,
    activation: activation.backend.activation,
    approvedMethods: [...parsed.backend.methods],
    agentMethods: [],
    approvedEvents: [...(parsed.backend.events ?? [])],
    approvedBridgePorts: (Object.keys(FIRST_PARTY_PORT_NAMESPACE) as BackendBridgePort[]).filter((port) => {
      const namespace = FIRST_PARTY_PORT_NAMESPACE[port]
      return namespace !== undefined && system.includes(namespace)
    }),
  }
}

/**
 * The agent-tool catalog entry of a first-party backend (PluginAgentToolsHost):
 * its launch spec plus the name, system permissions and declared agent tools
 * the catalog and the per-call checks read. It describes the package only;
 * the backend actually registered is {@link firstPartyBackendLaunchSpec}, and
 * the Host never admits this object through the third-party gate.
 */
export function firstPartyAgentToolSpec(
  activation: PluginActivationCatalogEntry,
  manifest?: PluginManifestV2,
): ThirdPartyLaunchSpec | null {
  if (!isFirstPartyAgentToolActivation(activation) || !activation.backend) return null
  const parsed = manifest ?? readInstalledManifestV2(activation.packageDir)
  const launch = firstPartyBackendLaunchSpec(activation, parsed)
  const agentTools = launch ? declaredAgentTools(parsed) : null
  if (!launch || !agentTools) return null
  return {
    ...launch,
    thirdParty: { name: parsed.name, system: [...(parsed.permissions.system ?? [])], ...agentTools, ...declaredAgentInstructions(parsed) },
  }
}

/**
 * The methods an MCP agent may reach on one third-party backend: the methods
 * of its declared agent tools, and only while the master switch is on and the
 * user's consent matches this exact package. Anything else yields `[]`, which
 * is what every third-party backend has on main.
 */
export function consentedAgentMethods(
  spec: Pick<ThirdPartyLaunchSpec, 'thirdParty'>,
  gates: { masterSwitch: boolean; consentMatches: boolean },
): string[] {
  if (!gates.masterSwitch || !gates.consentMatches) return []
  return [...new Set((spec.thirdParty.agentTools ?? []).map((tool) => tool.method).filter((method) => agentToolViewId(method) === null))].sort()
}

/** Batch 4 (contract 2.9): the agent-tool catalog entry of a package without
 * a backend whose views serve its tools; null when it declares none. A package
 * with a backend carries its view-served tools in its launch spec instead. */
export function viewAgentToolPackage(
  installed: { pluginId: string; packageVersion: string; packageDir: string },
  manifest: PluginManifestV2 = readInstalledManifestV2(installed.packageDir),
): AgentToolPackage | null {
  if (manifest.backend || !manifest.contributes?.agentTools?.length) return null
  const declared = declaredAgentTools(manifest)
  if (!declared) return null
  return {
    pluginId: installed.pluginId,
    packageVersion: installed.packageVersion,
    packageDir: installed.packageDir,
    thirdParty: { name: manifest.name, system: [...(manifest.permissions.system ?? [])], ...declared, ...declaredAgentInstructions(manifest) },
  }
}

/** SHA-256 of the canonical spelling of the disclosure's `agentTools` array.
 * Any change to any tool (name, method, risk, text, schema, timeout) changes it. */
export function agentToolsDigest(agentTools: readonly DisclosureAgentTool[]): string {
  return createHash('sha256').update(canonicalContractJson(agentTools)).digest('hex')
}

/** Canonical permission set a consent is bound to. The agent tools digest is
 * part of it only when the package declares tools, so a package without them
 * keeps the key (and the consent records) it had before agent tools existed.
 * The same holds for the agent instructions (0.2.53): a version whose text
 * differs needs a new consent before that text reaches an agent. */
export function backendPermissionsKey(spec: ThirdPartyLaunchSpec): string {
  const agentTools = spec.thirdParty.agentTools ?? []
  return JSON.stringify({
    system: [...spec.thirdParty.system].sort(),
    shell: spec.thirdParty.shell ?? null,
    // C2: a version that declares another executable set needs a new consent.
    ...(spec.thirdParty.shellExecutables?.length ? { shellExecutables: [...spec.thirdParty.shellExecutables].sort() } : {}),
    methods: [...spec.approvedMethods].sort(),
    events: [...spec.approvedEvents].sort(),
    ...(agentTools.length > 0 ? { agentTools: agentToolsDigest(agentTools) } : {}),
    ...(spec.thirdParty.agentInstructions !== undefined
      ? { agentInstructions: createHash('sha256').update(spec.thirdParty.agentInstructions).digest('hex') }
      : {}),
    // 0.2.53: present only when declared, so every earlier consent still matches.
    ...(spec.thirdParty.networkHosts ? { networkHosts: [...spec.thirdParty.networkHosts].sort() } : {}),
    // 0.2.53: a changed chat platform declaration (its hosts above all) needs a new consent.
    ...(spec.thirdParty.channelAdapters?.length
      ? { channelAdapters: createHash('sha256').update(canonicalContractJson(spec.thirdParty.channelAdapters)).digest('hex') }
      : {}),
  })
}

/** A declared agent tool whose name an earlier package already holds. */
export interface AgentToolNameCollision {
  name: string
  /** Plugin id of the package that holds the name. */
  heldBy: string
}

export interface AgentToolNameClaimant {
  pluginId: string
  /** When the package began declaring agent tools (ISO 8601); unknown sorts last. */
  since?: string
  /** Per name, when a consented version first declared it; overrides `since`. */
  sinceByName?: Readonly<Record<string, string>>
  names: readonly string[]
}

/**
 * DB1: when two packages declare the same tool name, the one whose consent
 * first covered that name holds it and the later one's tool stays offline
 * (sync state `name-collision`). The order is per name, so a name an update
 * adds ranks from that update and cannot take over one another package
 * already holds. Ties fall back to plugin id order, so the answer never
 * depends on the order the packages are listed in.
 */
export function agentToolNameCollisions(
  claimants: readonly AgentToolNameClaimant[],
): Map<string, AgentToolNameCollision[]> {
  const byName = new Map<string, Array<{ pluginId: string; since?: string }>>()
  for (const claimant of claimants) {
    for (const name of claimant.names) {
      const since = claimant.sinceByName?.[name] ?? claimant.since
      byName.set(name, [...(byName.get(name) ?? []), { pluginId: claimant.pluginId, since }])
    }
  }
  const collisions = new Map<string, AgentToolNameCollision[]>()
  for (const claimant of claimants) {
    for (const name of claimant.names) {
      const [holder] = [...(byName.get(name) ?? [])].sort((left, right) => {
        if (left.since !== right.since) {
          if (left.since === undefined) return 1
          if (right.since === undefined) return -1
          return left.since < right.since ? -1 : 1
        }
        return left.pluginId < right.pluginId ? -1 : left.pluginId > right.pluginId ? 1 : 0
      })
      if (holder && holder.pluginId !== claimant.pluginId) {
        collisions.set(claimant.pluginId, [...(collisions.get(claimant.pluginId) ?? []), { name, heldBy: holder.pluginId }])
      }
    }
  }
  return collisions
}

function sha256File(path: string): Promise<string> {
  return new Promise((resolve, reject) => {
    const hash = createHash('sha256')
    createReadStream(path)
      .on('data', (chunk) => hash.update(chunk))
      .on('error', reject)
      .on('end', () => resolve(hash.digest('hex')))
  })
}

/** Files the Host itself writes into an installed package directory. They
 * are not author content (the installer refuses them in an archive). */
const HOST_OWNED_PACKAGE_FILES = new Set([
  OFFICIAL_RECEIPT_NAME,
  REGISTRY_RECEIPT_NAME,
  REGISTRY_ARTIFACT_NAME,
  REGISTRY_TRUST_SNAPSHOT_NAME,
  PLUGIN_QUARANTINE_MARKER,
  '.navide-backend-activation.json',
])

/**
 * Digest of the whole package: every regular file's relative path and
 * content, sorted. Consent binds to this. A narrower "native files only"
 * digest is not enough: a backend can read any package file (an asset, a
 * script, bytecode), decode it into its data directory and load it as code,
 * so any changed file can change what runs. A version that only changes
 * frontend files therefore asks again too.
 */
export async function packageContentDigest(packageDir: string): Promise<string> {
  const entries: Array<[string, string]> = []
  const pending = ['']
  while (pending.length > 0) {
    const relative = pending.pop()!
    for (const entry of await readdir(join(packageDir, relative), { withFileTypes: true })) {
      const child = relative ? `${relative}/${entry.name}` : entry.name
      if (!relative && HOST_OWNED_PACKAGE_FILES.has(entry.name)) continue
      if (entry.isDirectory()) {
        // Directory names are author content too (the installer extracts
        // empty directories), so they count even when empty.
        entries.push([child, 'dir'])
        pending.push(child)
      } else if (entry.isSymbolicLink()) {
        // The installer refuses links; should one exist, its target counts.
        entries.push([child, `link:${await readlink(join(packageDir, child))}`])
      } else if (entry.isFile()) {
        entries.push([child, await sha256File(join(packageDir, child))])
      } else {
        entries.push([child, 'special'])
      }
    }
  }
  entries.sort(([left], [right]) => (left < right ? -1 : left > right ? 1 : 0))
  return createHash('sha256').update(JSON.stringify(entries)).digest('hex')
}

export type NativeBackendStatus =
  | 'ready'
  | 'disabled-globally'
  | 'disabled'
  | 'needs-consent'
  | 'sandbox-unavailable'
  | 'shell-not-allowed'
  | 'stopped-after-crashes'
  | 'unavailable'

/** One declared agent tool as the Extensions page shows it. */
export interface NativeBackendAgentToolRow {
  name: string
  title: string
  description: string
  risk: DisclosureAgentTool['risk']
  timeoutMs: number
  method: string
  /** The whole input schema the agent reads in tools/list. */
  inputSchema: Record<string, unknown>
  /** Set when an earlier package holds this name: the tool stays offline. */
  collidesWith?: string
  /** On the holder: the later packages that also declare this name. */
  sharedWith?: string[]
}

export interface NativeBackendStatusRow {
  pluginId: string
  packageVersion: string
  name: string
  status: NativeBackendStatus
  reason?: string
  /** Declared agent tools; absent when the package declares none. */
  agentTools?: NativeBackendAgentToolRow[]
  /** Consent exists but for another binary or permission set. */
  changedSinceConsent: boolean
  canWriteWorkspace: boolean
  workspaceWrite: string[]
  lastViolation?: ResourceViolation
  /** Declared shell mode, so the panel keeps the high-risk grant visible. */
  shell?: 'allowlist' | 'full'
  /** 0.2.32: the user declined this content at its first-start dialog, so
   * it is not asked again; Allow on this row runs it. */
  declined?: boolean
  /** Allowed without the user's answer: installed before 0.2.31 (the 0.2.32
   * migration, migratePreInstallConsent). Set while that grant is pending or
   * is the consent that covers this version. */
  allowedBy?: typeof PRE_INSTALL_CONSENT
  /** G8: present when the package declares `web`. `allowed` is null until
   *  the user answered (a consent from before 0.2.53). */
  webPort?: { allowed: boolean | null }
}

/** One view's child stdout waiting for a newline, from the backend usage
 *  (#375 adds `views[].child.stdoutPending`); 0 where the field is absent or
 *  malformed, so it reads nothing before #375 lands. Each child has its own
 *  watch, so only that view's child is read (review MED-1 on #386). */
export function stdoutPendingOf(
  usage: { views: ReadonlyArray<{ pluginId: string; instanceId: string; child: unknown }> },
  pluginId: string,
  instanceId: string,
): number {
  const view = usage.views.find((entry) => entry.pluginId === pluginId && entry.instanceId === instanceId)
  if (!view || typeof view.child !== 'object' || view.child === null) return 0
  const pending = (view.child as { stdoutPending?: unknown }).stdoutPending
  const bytes = typeof pending === 'object' && pending !== null ? (pending as { bytes?: unknown }).bytes : undefined
  return typeof bytes === 'number' && Number.isFinite(bytes) && bytes > 0 ? bytes : 0
}

/** A third-party backend went over a resource threshold and waits for the
 *  user's Stop or Keep running (contract 5.2). It stays listed until answered
 *  or until that backend exits; it is not kept across a restart. */
export interface BackendResourceNotice {
  id: string
  pluginId: string
  name: string
  packageVersion: string
  item: ResourceViolation
  /** memory and disk in bytes, processes a count, cpu in cores. */
  usage: number
  threshold: number
  at: number
}

export interface NativeBackendConsentPrompt {
  pluginId: string
  name: string
  packageVersion: string
  system: PluginSystemNamespace[]
  /** Declared shell mode; `allowlist` is disclosed as high risk (DB5). */
  shell?: 'allowlist' | 'full'
  /** C2: executables declared beyond the Host's `git`, `gh`, `glab`. */
  shellExecutables?: string[]
  /** 0.2.53: the hosts its backend may reach through the Host (`permissions.network.backend`). */
  networkHosts?: string[]
  methods: string[]
  /** Declared agent tools, listed in the dialog; empty when there are none. */
  agentTools: DisclosureAgentTool[]
  /** G8: the manifest asks to run the backend outside the sandbox
   *  (`backend.sandbox: "none"`); it is refused and stated first. */
  sandboxRequest?: 'none'
  /** A consent existed for a different binary or permission set. */
  update: boolean
}

interface NativeBackendConsentStrings {
  title: string
  messageNew: (name: string) => string
  messageUpdate: (name: string, version: string) => string
  sandbox: string
  sandboxWithShell: string
  /** 0.2.53: the hosts the backend may reach through Navide. */
  network: (hosts: string) => string
  /** `localhost` or an IPv4 address is declared: every port of it is reachable. */
  networkAllPorts: (hosts: string) => string
  readFiles: string
  readFilesSeparateWrite: string
  noFiles: string
  /** G8: the backend drives the package's browser views (`web`). */
  web: string
  /** G8: shown first when a third-party package asks for no sandbox. */
  sandboxRequest: string
  /** G8 M1: with `fs` and `web`, files of the workspace can go to websites. */
  webUpload: string
  /** G8 (ii): the separate `web` port question for a consent from before 0.2.53. */
  webPortTitle: string
  webPortMessage: (name: string) => string
  webPortDetail: string
  shell: string
  methods: (list: string) => string
  noMethods: string
  disable: string
  notNow: string
  allow: string
  separator: string
  agentToolsIntro: (count: number, name: string, bytes: number) => string
  agentTool: (tool: string, method: string, write: boolean, seconds: number) => string
  agentToolsMore: (count: number, writes: number, names: string) => string
  agentToolsDetailIn: string
  /** C3: allowing the package turns the third-party agent-tools switch on. */
  agentToolsOn: string
  agentToolsOutro: string
}

/** Plan B D-g: the dialog in the user's language (main has no i18n of its
 * own; see menuStrings.ts), now also listing the methods the backend serves.
 * The en-US wording is unchanged except the Settings page name. */
const NATIVE_BACKEND_CONSENT_STRINGS: HostStringTable<NativeBackendConsentStrings> = {
  'en-US': {
    title: 'Native code',
    messageNew: (name) => `${name} contains native code that runs on your computer. Allow it to run?`,
    messageUpdate: (name, version) => `${name} ${version} changed its native code or permissions. Allow it to run?`,
    sandbox: 'Navide runs it in a sandbox: it has no network access and cannot read your home folder.',
    sandboxWithShell: 'Navide runs it in a sandbox: it cannot open network connections itself and cannot read your home folder.',
    network: (hosts) => `High risk: it asks to connect, through Navide, to ${hosts}. Data it can read can be sent to them. Navide records every host it connects to in the plugin's activity.`,
    networkAllPorts: (hosts) => `For ${hosts}, that includes every service and port on this computer or at that address.`,
    readFiles: 'It asks to read files in the workspace you open it in.',
    readFilesSeparateWrite: 'It asks to read files in the workspace you open it in. Changing files needs your separate permission.',
    noFiles: 'It asks for no access to your files.',
    web: 'High risk: it can also open and operate web pages in its own Navide browser views: it uses your sign-ins on those sites, reads page content and sign-in state, and can act on websites for you.',
    webUpload: 'It can also upload files from that workspace to websites.',
    webPortTitle: 'Web pages',
    webPortMessage: (name) => 'Since Navide 0.2.53, the native code of ' + name + ' can also operate web pages you are signed in to. Allow it?',
    webPortDetail: 'It opens and operates web pages in its own Navide browser views: it uses your sign-ins on those sites, reads page content and sign-in state, and can act on websites for you. If you don\'t allow it, only this is left out: the plugin and its native code keep running as before. You can change this at any time in Settings → Navide Plugins.',
    sandboxRequest: 'Warning: this Navide plugin asks to run without the sandbox. Navide runs native code outside the sandbox only for official Navide plugins, so this one runs in the sandbox like every other third-party Navide plugin; nothing else it does changes.',
    shell: 'High risk: it also asks to run git, gh and glab commands in that workspace through the Navide command broker. '
      + 'Through them it can contact network hosts (for example git push or fetch to any URL, or gh api) and send data from '
      + 'this workspace to them, and it can change the repository. '
      + 'Through git it can read and change files tracked in this workspace and delete untracked files, without the separate file-change permission. '
      + 'Commands it has already started when you disable it or revoke its permission run to completion (up to about 30 seconds).',
    methods: (list) => `Methods it serves: ${list}.`,
    noMethods: 'It declares no methods.',
    disable: 'You can disable it at any time in Settings → Navide Plugins.',
    agentToolsIntro: (count, name, bytes) =>
      `Agents will be able to call these ${count} tools of ${name} (their text and input schemas total ${bytes} bytes):`,
    agentTool: (tool, method, write, seconds) =>
      `• ${tool} → ${method} (declared ${write ? 'as changing data' : 'read-only'}, times out after ${seconds} s)`,
    agentToolsMore: (count, writes, names) =>
      `• and ${count} more${writes ? ` (${writes} declared as changing data)` : ''}: ${names}`,
    agentToolsDetailIn: 'Each tool\'s full description and input schema are shown in Settings → Navide Plugins.',
    agentToolsOn: 'Allowing it lets agents call these tools: if "Let agents call tools from third-party Navide plugins" in Settings → Navide Plugins is still at its default (off, never set by you), allowing turns it on; a setting you made there stays as you left it. Turn it off there to stop every third-party tool at once.',
    agentToolsOutro: 'What these tools return is shown to the agent, which may pass it on elsewhere.',
    notNow: 'Don\'t allow',
    allow: 'Allow',
    separator: ', ',
  },
  'zh-TW': {
    title: '原生程式',
    messageNew: (name) => `${name} 含有會在你電腦上執行的原生程式。要允許它執行嗎？`,
    messageUpdate: (name, version) => `${name} ${version} 的原生程式或權限有變更。要允許它執行嗎？`,
    sandbox: 'Navide 會在沙盒裡執行它：它不能連網，也不能讀取你的家目錄。',
    sandboxWithShell: 'Navide 會在沙盒裡執行它：它自己不能建立網路連線，也不能讀取你的家目錄。',
    network: (hosts) => `高風險：它要求透過 Navide 連到 ${hosts}。它讀得到的資料可以被傳到這些地方。Navide 會在外掛的活動紀錄裡記下每一個連過的主機。`,
    networkAllPorts: (hosts) => `${hosts} 包含這台電腦或該位址上的所有服務與連接埠。`,
    readFiles: '它要求讀取你開啟它的工作區裡的檔案。',
    readFilesSeparateWrite: '它要求讀取你開啟它的工作區裡的檔案。修改檔案需要你另外允許。',
    noFiles: '它沒有要求存取你的檔案。',
    web: '高風險：它也能在自己的 Navide 瀏覽器檢視裡開啟並操作網頁：會使用你在這些網站的登入身分、讀取網頁內容與登入狀態，並能代你在網站上操作。',
    webUpload: '它也能把這個工作區裡的檔案上傳到網站。',
    webPortTitle: '網頁',
    webPortMessage: (name) => 'Navide 0.2.53 起，' + name + ' 的原生程式也能操作你已登入的網頁。要允許嗎？',
    webPortDetail: '它會在自己的 Navide 瀏覽器檢視裡開啟並操作網頁：使用你在這些網站的登入身分、讀取網頁內容與登入狀態，並能代你在網站上操作。不允許的話只會少了這一項，外掛和它的原生程式照常執行。你隨時可以在「設定 → Navide 外掛」更改。',
    sandboxRequest: '警告：此 Navide 外掛要求免沙盒。Navide 只對官方 Navide 外掛提供免沙盒，所以它會和其他第三方 Navide 外掛一樣在沙盒中執行，其他功能不受影響。',
    shell: '高風險：它也要求透過 Navide 的指令仲介，在這個工作區執行 git、gh、glab 指令。'
      + '透過這些指令，它可以連到網路主機（例如 git push 或 fetch 到任何網址，或 gh api），把這個工作區的資料送過去，也可以修改儲存庫。'
      + '透過 git，它不需要另外的修改檔案權限，就能讀取、修改這個工作區裡受版本控制的檔案，並刪除未受版本控制的檔案。'
      + '你停用它或撤銷權限時，已經開始執行的指令會執行完畢（最多約 30 秒）。',
    methods: (list) => `它提供的方法：${list}。`,
    noMethods: '它沒有宣告任何方法。',
    disable: '你隨時可以在「設定 → Navide 外掛」停用它。',
    agentToolsIntro: (count, name, bytes) =>
      `agent 將可以呼叫 ${name} 的這 ${count} 個工具（文字和輸入結構描述共 ${bytes} 位元組）：`,
    agentTool: (tool, method, write, seconds) =>
      `• ${tool} → ${method}（外掛宣告為${write ? '寫入' : '唯讀'}，${seconds} 秒後逾時）`,
    agentToolsMore: (count, writes, names) =>
      `• 另外 ${count} 個${writes ? `（其中 ${writes} 個外掛宣告為寫入）` : ''}：${names}`,
    agentToolsDetailIn: '每個工具的完整說明和輸入結構描述，都在「設定 → Navide 外掛」。',
    agentToolsOn: '允許後 agent 就能呼叫這些工具：若「設定 → Navide 外掛」裡的「允許 agent 呼叫第三方 Navide 外掛的工具」還是預設值（關、你沒動過），允許會把它打開；你自己設定過的就維持原狀。要一次停用所有第三方工具，請到那裡關掉。',
    agentToolsOutro: '這些工具回傳的內容會交給 agent，agent 可能再把它傳到別處。',
    notNow: '不允許',
    allow: '允許',
    separator: '、',
  },
  'ja-JP': {
    title: 'ネイティブコード',
    messageNew: (name) => `${name} にはこのコンピューターで実行されるネイティブコードが含まれています。実行を許可しますか？`,
    messageUpdate: (name, version) => `${name} ${version} のネイティブコードまたは権限が変更されました。実行を許可しますか？`,
    sandbox: 'Navide はこれをサンドボックスで実行します。ネットワークには接続できず、ホームフォルダも読み取れません。',
    sandboxWithShell: 'Navide はこれをサンドボックスで実行します。自分ではネットワーク接続を開けず、ホームフォルダも読み取れません。',
    network: (hosts) => `高リスク：Navide を経由して ${hosts} に接続することを求めています。読み取れるデータはそこへ送られる可能性があります。接続したホストはすべてプラグインのアクティビティに記録されます。`,
    networkAllPorts: (hosts) => `${hosts} では、このコンピューターまたはそのアドレス上のすべてのサービスとポートが対象です。`,
    readFiles: '開いたワークスペース内のファイルの読み取りを求めています。',
    readFilesSeparateWrite: '開いたワークスペース内のファイルの読み取りを求めています。ファイルの変更には別途あなたの許可が必要です。',
    noFiles: 'ファイルへのアクセスは求めていません。',
    web: '高リスク：自分の Navide ブラウザビューで Web ページを開いて操作することもできます。そのサイトでのあなたのサインインを使い、ページの内容とサインイン状態を読み取り、あなたに代わってサイト上で操作できます。',
    webUpload: 'そのワークスペースのファイルを Web サイトにアップロードすることもできます。',
    webPortTitle: 'Web ページ',
    webPortMessage: (name) => 'Navide 0.2.53 から、' + name + ' のネイティブコードはサインイン済みの Web ページも操作できます。許可しますか？',
    webPortDetail: '自分の Navide ブラウザビューで Web ページを開いて操作します。そのサイトでのあなたのサインインを使い、ページの内容とサインイン状態を読み取り、あなたに代わってサイト上で操作できます。許可しなくても外れるのはこの機能だけで、プラグインとネイティブコードはこれまでどおり動きます。「設定 → Navide プラグイン」でいつでも変更できます。',
    sandboxRequest: '警告：この Navide プラグインはサンドボックスなしでの実行を求めています。Navide がサンドボックスの外でネイティブコードを実行するのは公式の Navide プラグインだけなので、ほかのサードパーティの Navide プラグインと同じくサンドボックスで実行されます。それ以外の動作は変わりません。',
    shell: '高リスク：Navide のコマンド仲介を通じて、このワークスペースで git・gh・glab コマンドを実行することも求めています。'
      + 'これらを通じてネットワーク上のホストに接続し（例：任意の URL への git push や fetch、gh api）、このワークスペースのデータを送ったり、リポジトリを変更したりできます。'
      + 'git を通じて、別途のファイル変更の許可なしに、このワークスペースで追跡されているファイルを読み取り・変更し、追跡されていないファイルを削除できます。'
      + '無効化や権限の取り消しの時点ですでに開始したコマンドは、最後まで実行されます（最大約 30 秒）。',
    methods: (list) => `提供するメソッド：${list}。`,
    noMethods: 'メソッドを宣言していません。',
    disable: '「設定 → Navide プラグイン」でいつでも無効にできます。',
    agentToolsIntro: (count, name, bytes) =>
      `agent は ${name} のこれら ${count} 個のツールを呼び出せるようになります（テキストと入力スキーマの合計 ${bytes} バイト）：`,
    agentTool: (tool, method, write, seconds) =>
      `• ${tool} → ${method}（プラグインの宣言：${write ? '書き込み' : '読み取り専用'}、${seconds} 秒でタイムアウト）`,
    agentToolsMore: (count, writes, names) =>
      `• ほか ${count} 個${writes ? `（うち ${writes} 個はプラグインの宣言：書き込み）` : ''}：${names}`,
    agentToolsDetailIn: '各ツールの説明と入力スキーマの全文は「設定 → Navide プラグイン」に表示されます。',
    agentToolsOn: '許可すると agent がこれらのツールを呼び出せます。「設定 → Navide プラグイン」の「エージェントにサードパーティ製 Navide プラグインのツール呼び出しを許可」がまだ初期値（オフ、未設定）なら、許可と同時にオンになります。あなたが設定した値はそのままです。サードパーティのツールをすべて止めるには、そこでオフにしてください。',
    agentToolsOutro: 'これらのツールが返す内容は agent に渡され、agent がそれを別の場所に渡すことがあります。',
    notNow: '許可しない',
    allow: '許可',
    separator: '、',
  },
  'zh-CN': {
    title: '原生程序',
    messageNew: (name) => `${name} 包含会在你电脑上运行的原生程序。要允许它运行吗？`,
    messageUpdate: (name, version) => `${name} ${version} 的原生程序或权限有变更。要允许它运行吗？`,
    sandbox: 'Navide 会在沙盒里运行它：它不能联网，也不能读取你的主目录。',
    sandboxWithShell: 'Navide 会在沙盒里运行它：它自己不能建立网络连接，也不能读取你的主目录。',
    network: (hosts) => `高风险：它要求通过 Navide 连到 ${hosts}。它读得到的数据可以被传到这些地方。Navide 会在插件的活动记录里记下每一个连过的主机。`,
    networkAllPorts: (hosts) => `${hosts} 包含这台电脑或该地址上的所有服务与端口。`,
    readFiles: '它要求读取你打开它的工作区里的文件。',
    readFilesSeparateWrite: '它要求读取你打开它的工作区里的文件。修改文件需要你另外允许。',
    noFiles: '它没有要求访问你的文件。',
    web: '高风险：它也能在自己的 Navide 浏览器视图里打开并操作网页：会使用你在这些网站的登录身份、读取网页内容与登录状态，并能代你在网站上操作。',
    webUpload: '它也能把这个工作区里的文件上传到网站。',
    webPortTitle: '网页',
    webPortMessage: (name) => '自 Navide 0.2.53 起，' + name + ' 的原生程序也能操作你已登录的网页。要允许吗？',
    webPortDetail: '它会在自己的 Navide 浏览器视图里打开并操作网页：使用你在这些网站的登录身份、读取网页内容与登录状态，并能代你在网站上操作。不允许的话只会少了这一项，插件和它的原生程序照常运行。你随时可以在“设置 → Navide 插件”更改。',
    sandboxRequest: '警告：此 Navide 插件要求免沙盒。Navide 只对官方 Navide 插件提供免沙盒，所以它会和其他第三方 Navide 插件一样在沙盒中运行，其他功能不受影响。',
    shell: '高风险：它也要求通过 Navide 的命令代理，在这个工作区运行 git、gh、glab 命令。'
      + '通过这些命令，它可以连接到网络主机（例如 git push 或 fetch 到任何网址，或 gh api），把这个工作区的数据发送过去，也可以修改仓库。'
      + '通过 git，它不需要另外的修改文件权限，就能读取、修改这个工作区里受版本控制的文件，并删除未受版本控制的文件。'
      + '你停用它或撤销权限时，已经开始运行的命令会运行完毕（最多约 30 秒）。',
    methods: (list) => `它提供的方法：${list}。`,
    noMethods: '它没有声明任何方法。',
    disable: '你随时可以在“设置 → Navide 插件”停用它。',
    agentToolsIntro: (count, name, bytes) =>
      `agent 将可以调用 ${name} 的这 ${count} 个工具（文本和输入结构描述共 ${bytes} 字节）：`,
    agentTool: (tool, method, write, seconds) =>
      `• ${tool} → ${method}（插件声明为${write ? '写入' : '只读'}，${seconds} 秒后超时）`,
    agentToolsMore: (count, writes, names) =>
      `• 另外 ${count} 个${writes ? `（其中 ${writes} 个插件声明为写入）` : ''}：${names}`,
    agentToolsDetailIn: '每个工具的完整说明和输入结构描述，都在“设置 → Navide 插件”。',
    agentToolsOn: '允许后 agent 就能调用这些工具：若“设置 → Navide 插件”里的“允许 agent 调用第三方 Navide 插件的工具”还是默认值（关、你没动过），允许会把它打开；你自己设置过的就保持原样。要一次停用所有第三方工具，请到那里关掉。',
    agentToolsOutro: '这些工具返回的内容会交给 agent，agent 可能再把它传到别处。',
    notNow: '不允许',
    allow: '允许',
    separator: '、',
  },
  'ko-KR': {
    title: '네이티브 코드',
    messageNew: (name) => `${name}에는 이 컴퓨터에서 실행되는 네이티브 코드가 포함되어 있습니다. 실행을 허용할까요?`,
    messageUpdate: (name, version) => `${name} ${version}의 네이티브 코드 또는 권한이 변경되었습니다. 실행을 허용할까요?`,
    sandbox: 'Navide는 이를 샌드박스에서 실행합니다. 네트워크에 접속할 수 없고 홈 폴더도 읽을 수 없습니다.',
    sandboxWithShell: 'Navide는 이를 샌드박스에서 실행합니다. 스스로 네트워크 연결을 열 수 없고 홈 폴더도 읽을 수 없습니다.',
    network: (hosts) => `높은 위험: Navide를 거쳐 ${hosts}에 연결하도록 요청합니다. 읽을 수 있는 데이터가 그곳으로 전송될 수 있습니다. Navide는 연결한 모든 호스트를 플러그인 활동 기록에 남깁니다.`,
    networkAllPorts: (hosts) => `${hosts}에는 이 컴퓨터 또는 해당 주소의 모든 서비스와 포트가 포함됩니다.`,
    readFiles: '열어 둔 작업 공간의 파일 읽기를 요청합니다.',
    readFilesSeparateWrite: '열어 둔 작업 공간의 파일 읽기를 요청합니다. 파일을 변경하려면 별도의 허락이 필요합니다.',
    noFiles: '파일 접근을 요청하지 않습니다.',
    web: '고위험: 자체 Navide 브라우저 보기에서 웹 페이지를 열고 조작할 수도 있습니다. 해당 사이트의 로그인 정보를 사용하고, 페이지 내용과 로그인 상태를 읽으며, 사용자를 대신해 사이트에서 작업할 수 있습니다.',
    webUpload: '해당 작업 공간의 파일을 웹사이트에 업로드할 수도 있습니다.',
    webPortTitle: '웹 페이지',
    webPortMessage: (name) => 'Navide 0.2.53부터 ' + name + '의 네이티브 코드는 로그인된 웹 페이지도 조작할 수 있습니다. 허용하시겠습니까?',
    webPortDetail: '자체 Navide 브라우저 보기에서 웹 페이지를 열고 조작합니다. 해당 사이트의 로그인 정보를 사용하고, 페이지 내용과 로그인 상태를 읽으며, 사용자를 대신해 사이트에서 작업할 수 있습니다. 허용하지 않으면 이 기능만 빠지고, 플러그인과 네이티브 코드는 전처럼 계속 실행됩니다. 설정 → Navide 플러그인에서 언제든지 변경할 수 있습니다.',
    sandboxRequest: '경고: 이 Navide 플러그인은 샌드박스 없이 실행되기를 요청합니다. Navide는 공식 Navide 플러그인의 네이티브 코드만 샌드박스 밖에서 실행하므로, 이 플러그인은 다른 서드파티 Navide 플러그인과 마찬가지로 샌드박스에서 실행되며 그 밖의 동작은 바뀌지 않습니다.',
    shell: '고위험: Navide 명령 중개를 통해 이 작업 공간에서 git, gh, glab 명령을 실행하는 것도 요청합니다. '
      + '이를 통해 네트워크 호스트에 접속하고(예: 임의 URL로 git push 또는 fetch, gh api) 이 작업 공간의 데이터를 보낼 수 있으며, 저장소를 변경할 수 있습니다. '
      + 'git을 통해 별도의 파일 변경 허락 없이 이 작업 공간에서 추적되는 파일을 읽고 변경하며, 추적되지 않는 파일을 삭제할 수 있습니다. '
      + '비활성화하거나 권한을 철회할 때 이미 시작된 명령은 끝까지 실행됩니다(최대 약 30초).',
    methods: (list) => `제공하는 메서드: ${list}.`,
    noMethods: '선언한 메서드가 없습니다.',
    disable: '설정 → Navide 플러그인에서 언제든지 비활성화할 수 있습니다.',
    agentToolsIntro: (count, name, bytes) =>
      `agent가 ${name}의 이 도구 ${count}개를 호출할 수 있게 됩니다(텍스트와 입력 스키마 합계 ${bytes}바이트):`,
    agentTool: (tool, method, write, seconds) =>
      `• ${tool} → ${method} (플러그인 선언: ${write ? '쓰기' : '읽기 전용'}, ${seconds}초 후 시간 초과)`,
    agentToolsMore: (count, writes, names) =>
      `• 그 밖에 ${count}개${writes ? ` (그중 ${writes}개는 플러그인 선언: 쓰기)` : ''}: ${names}`,
    agentToolsDetailIn: '각 도구의 전체 설명과 입력 스키마는 설정 → Navide 플러그인에 표시됩니다.',
    agentToolsOn: '허용하면 agent가 이 도구들을 호출할 수 있습니다. 설정 → Navide 플러그인의 "agent가 타사 Navide 플러그인의 도구를 호출하도록 허용"이 아직 기본값(꺼짐, 직접 설정한 적 없음)이면 허용과 함께 켜집니다. 직접 설정한 값은 그대로 유지됩니다. 모든 서드파티 도구를 한 번에 멈추려면 그곳에서 끄세요.',
    agentToolsOutro: '이 도구들이 반환하는 내용은 agent에게 전달되며, agent가 이를 다른 곳에 넘길 수 있습니다.',
    notNow: '허용 안 함',
    allow: '허용',
    separator: ', ',
  },
  'de-DE': {
    title: 'Nativer Code',
    messageNew: (name) => `${name} enthält nativen Code, der auf deinem Computer läuft. Ausführen erlauben?`,
    messageUpdate: (name, version) => `${name} ${version} hat seinen nativen Code oder seine Berechtigungen geändert. Ausführen erlauben?`,
    sandbox: 'Navide führt ihn in einer Sandbox aus: Er hat keinen Netzwerkzugriff und kann deinen Benutzerordner nicht lesen.',
    sandboxWithShell: 'Navide führt ihn in einer Sandbox aus: Er kann selbst keine Netzwerkverbindungen öffnen und deinen Benutzerordner nicht lesen.',
    network: (hosts) => `Hohes Risiko: Er möchte sich über Navide mit ${hosts} verbinden. Daten, die er lesen kann, können dorthin gesendet werden. Navide hält jeden Host, mit dem er sich verbindet, in der Aktivität des Plugins fest.`,
    networkAllPorts: (hosts) => `Bei ${hosts} sind das alle Dienste und Ports auf diesem Computer oder unter dieser Adresse.`,
    readFiles: 'Er möchte Dateien in dem Arbeitsbereich lesen, in dem du ihn öffnest.',
    readFilesSeparateWrite: 'Er möchte Dateien in dem Arbeitsbereich lesen, in dem du ihn öffnest. Zum Ändern von Dateien braucht er deine gesonderte Erlaubnis.',
    noFiles: 'Er möchte keinen Zugriff auf deine Dateien.',
    web: 'Hohes Risiko: Er kann außerdem Webseiten in seinen eigenen Navide-Browseransichten öffnen und bedienen: Er nutzt deine Anmeldungen auf diesen Websites, liest Seiteninhalt und Anmeldestatus und kann auf Websites in deinem Namen handeln.',
    webUpload: 'Er kann außerdem Dateien aus diesem Arbeitsbereich auf Websites hochladen.',
    webPortTitle: 'Webseiten',
    webPortMessage: (name) => 'Seit Navide 0.2.53 kann der native Code von ' + name + ' auch Webseiten bedienen, bei denen du angemeldet bist. Erlauben?',
    webPortDetail: 'Er öffnet und bedient Webseiten in seinen eigenen Navide-Browseransichten: Er nutzt deine Anmeldungen auf diesen Websites, liest Seiteninhalt und Anmeldestatus und kann auf Websites in deinem Namen handeln. Erlaubst du es nicht, fällt nur das weg: Das Plug-in und sein nativer Code laufen weiter wie bisher. Du kannst das jederzeit unter Einstellungen → Navide-Plug-ins ändern.',
    sandboxRequest: 'Warnung: Dieses Navide-Plug-in möchte ohne Sandbox laufen. Navide führt nativen Code nur bei offiziellen Navide-Plug-ins außerhalb der Sandbox aus, daher läuft dieses wie jedes andere Navide-Plug-in von Drittanbietern in der Sandbox; alles andere, was es tut, bleibt unverändert.',
    shell: 'Hohes Risiko: Er möchte außerdem über den Navide-Befehlsvermittler git-, gh- und glab-Befehle in diesem Arbeitsbereich ausführen. '
      + 'Darüber kann er Netzwerk-Hosts kontaktieren (zum Beispiel git push oder fetch an eine beliebige URL oder gh api), Daten aus '
      + 'diesem Arbeitsbereich dorthin senden und das Repository ändern. '
      + 'Über git kann er versionierte Dateien in diesem Arbeitsbereich lesen und ändern und nicht versionierte Dateien löschen, ohne die gesonderte Erlaubnis zum Ändern von Dateien. '
      + 'Befehle, die er beim Deaktivieren oder beim Entzug der Berechtigung bereits gestartet hat, laufen zu Ende (bis zu etwa 30 Sekunden).',
    methods: (list) => `Methoden, die er anbietet: ${list}.`,
    noMethods: 'Er deklariert keine Methoden.',
    disable: 'Du kannst ihn jederzeit unter Einstellungen → Navide-Plug-ins deaktivieren.',
    agentToolsIntro: (count, name, bytes) =>
      `Agents können dann diese ${count} Tools von ${name} aufrufen (ihre Texte und Eingabeschemas umfassen zusammen ${bytes} Bytes):`,
    agentTool: (tool, method, write, seconds) =>
      `• ${tool} → ${method} (deklariert als ${write ? 'datenändernd' : 'nur lesend'}, Zeitlimit ${seconds} s)`,
    agentToolsMore: (count, writes, names) =>
      `• und ${count} weitere${writes ? ` (${writes} davon als datenändernd deklariert)` : ''}: ${names}`,
    agentToolsDetailIn: 'Die vollständige Beschreibung und das Eingabeschema jedes Tools stehen unter Einstellungen → Navide-Plug-ins.',
    agentToolsOn: 'Mit dem Erlauben können Agents diese Tools aufrufen: Steht „Agents erlauben, Tools aus Navide-Plug-ins von Drittanbietern aufzurufen“ unter Einstellungen → Navide-Plug-ins noch auf dem Standard (aus, nie von dir gesetzt), wird es dadurch eingeschaltet; eine Einstellung, die du dort vorgenommen hast, bleibt, wie sie ist. Schalte es dort aus, um alle Tools von Drittanbietern auf einmal zu stoppen.',
    agentToolsOutro: 'Was diese Tools zurückgeben, wird dem Agent gezeigt, der es an andere Stellen weitergeben kann.',
    notNow: 'Nicht erlauben',
    allow: 'Erlauben',
    separator: ', ',
  },
  'es-ES': {
    title: 'Código nativo',
    messageNew: (name) => `${name} contiene código nativo que se ejecuta en tu ordenador. ¿Permitir que se ejecute?`,
    messageUpdate: (name, version) => `${name} ${version} ha cambiado su código nativo o sus permisos. ¿Permitir que se ejecute?`,
    sandbox: 'Navide lo ejecuta en un entorno aislado: no tiene acceso a la red y no puede leer tu carpeta personal.',
    sandboxWithShell: 'Navide lo ejecuta en un entorno aislado: no puede abrir conexiones de red por sí mismo y no puede leer tu carpeta personal.',
    network: (hosts) => `Riesgo alto: pide conectarse, a través de Navide, a ${hosts}. Los datos que puede leer pueden enviarse allí. Navide registra en la actividad del plugin cada host al que se conecta.`,
    networkAllPorts: (hosts) => `En ${hosts} eso incluye todos los servicios y puertos de este equipo o de esa dirección.`,
    readFiles: 'Pide leer archivos del espacio de trabajo en el que lo abras.',
    readFilesSeparateWrite: 'Pide leer archivos del espacio de trabajo en el que lo abras. Para cambiar archivos necesita tu permiso aparte.',
    noFiles: 'No pide acceso a tus archivos.',
    web: 'Riesgo alto: también puede abrir y manejar páginas web en sus propias vistas de navegador de Navide: usa tus inicios de sesión en esos sitios, lee el contenido de las páginas y el estado de la sesión, y puede actuar en los sitios web por ti.',
    webUpload: 'También puede subir archivos de ese espacio de trabajo a sitios web.',
    webPortTitle: 'Páginas web',
    webPortMessage: (name) => 'Desde Navide 0.2.53, el código nativo de ' + name + ' también puede manejar páginas web en las que has iniciado sesión. ¿Permitirlo?',
    webPortDetail: 'Abre y maneja páginas web en sus propias vistas de navegador de Navide: usa tus inicios de sesión en esos sitios, lee el contenido de las páginas y el estado de la sesión, y puede actuar en los sitios web por ti. Si no lo permites, solo se omite esto: el complemento y su código nativo siguen funcionando como antes. Puedes cambiarlo en cualquier momento en Ajustes → Complementos de Navide.',
    sandboxRequest: 'Aviso: este complemento de Navide pide ejecutarse sin entorno aislado. Navide solo ejecuta código nativo fuera del entorno aislado en los complementos de Navide oficiales, así que este se ejecuta en el entorno aislado como cualquier otro complemento de Navide de terceros; nada más de lo que hace cambia.',
    shell: 'Riesgo alto: también pide ejecutar comandos git, gh y glab en ese espacio de trabajo a través del intermediario de comandos de Navide. '
      + 'Con ellos puede contactar con hosts de red (por ejemplo git push o fetch a cualquier URL, o gh api) y enviarles datos de '
      + 'este espacio de trabajo, y puede cambiar el repositorio. '
      + 'Con git puede leer y cambiar los archivos versionados de este espacio de trabajo y borrar los no versionados, sin el permiso aparte para cambiar archivos. '
      + 'Los comandos que ya haya iniciado cuando lo desactives o revoques su permiso se ejecutan hasta el final (unos 30 segundos como máximo).',
    methods: (list) => `Métodos que ofrece: ${list}.`,
    noMethods: 'No declara ningún método.',
    disable: 'Puedes desactivarlo en cualquier momento en Ajustes → Complementos de Navide.',
    agentToolsIntro: (count, name, bytes) =>
      `Los agents podrán llamar a estas ${count} herramientas de ${name} (sus textos y esquemas de entrada suman ${bytes} bytes):`,
    agentTool: (tool, method, write, seconds) =>
      `• ${tool} → ${method} (declarada como ${write ? 'que cambia datos' : 'de solo lectura'}, tiempo límite de ${seconds} s)`,
    agentToolsMore: (count, writes, names) =>
      `• y ${count} más${writes ? ` (${writes} declaradas como que cambian datos)` : ''}: ${names}`,
    agentToolsDetailIn: 'La descripción completa y el esquema de entrada de cada herramienta están en Ajustes → Complementos de Navide.',
    agentToolsOn: 'Al permitirlo, los agents pueden llamar a estas herramientas: si «Permitir que los agents llamen a herramientas de complementos de Navide de terceros» en Ajustes → Complementos de Navide sigue en su valor predeterminado (desactivado, nunca lo cambiaste), permitirlo lo activa; un ajuste que hiciste allí se queda como lo dejaste. Desactívalo allí para detener todas las herramientas de terceros a la vez.',
    agentToolsOutro: 'Lo que devuelven estas herramientas se muestra al agent, que puede pasarlo a otros sitios.',
    notNow: 'No permitir',
    allow: 'Permitir',
    separator: ', ',
  },
  'fr-FR': {
    title: 'Code natif',
    messageNew: (name) => `${name} contient du code natif qui s’exécute sur votre ordinateur. Autoriser son exécution ?`,
    messageUpdate: (name, version) => `${name} ${version} a modifié son code natif ou ses autorisations. Autoriser son exécution ?`,
    sandbox: 'Navide l’exécute dans un bac à sable : il n’a pas accès au réseau et ne peut pas lire votre dossier personnel.',
    sandboxWithShell: 'Navide l’exécute dans un bac à sable : il ne peut pas ouvrir lui-même de connexions réseau ni lire votre dossier personnel.',
    network: (hosts) => `Risque élevé : il demande à se connecter, via Navide, à ${hosts}. Les données qu’il peut lire peuvent y être envoyées. Navide enregistre chaque hôte auquel il se connecte dans l’activité du plugin.`,
    networkAllPorts: (hosts) => `Pour ${hosts}, cela comprend tous les services et ports de cet ordinateur ou de cette adresse.`,
    readFiles: 'Il demande à lire les fichiers de l’espace de travail dans lequel vous l’ouvrez.',
    readFilesSeparateWrite: 'Il demande à lire les fichiers de l’espace de travail dans lequel vous l’ouvrez. Modifier des fichiers nécessite votre autorisation distincte.',
    noFiles: 'Il ne demande aucun accès à vos fichiers.',
    web: 'Risque élevé : il peut aussi ouvrir et manipuler des pages web dans ses propres vues de navigateur Navide : il utilise vos connexions à ces sites, lit le contenu des pages et l’état de connexion, et peut agir sur les sites à votre place.',
    webUpload: 'Il peut aussi téléverser des fichiers de cet espace de travail vers des sites web.',
    webPortTitle: 'Pages web',
    webPortMessage: (name) => 'Depuis Navide 0.2.53, le code natif de ' + name + ' peut aussi manipuler les pages web où vous êtes connecté. L’autoriser ?',
    webPortDetail: 'Il ouvre et manipule des pages web dans ses propres vues de navigateur Navide : il utilise vos connexions à ces sites, lit le contenu des pages et l’état de connexion, et peut agir sur les sites à votre place. Si vous ne l’autorisez pas, seul ceci est retiré : le plugin et son code natif continuent de fonctionner comme avant. Vous pouvez changer ce choix à tout moment dans Paramètres → Plugins Navide.',
    sandboxRequest: 'Avertissement : ce plugin Navide demande à s’exécuter sans bac à sable. Navide n’exécute du code natif hors du bac à sable que pour les plugins Navide officiels ; celui-ci s’exécute donc dans le bac à sable, comme tout autre plugin Navide tiers, et rien d’autre de ce qu’il fait ne change.',
    shell: 'Risque élevé : il demande aussi à exécuter des commandes git, gh et glab dans cet espace de travail via l’intermédiaire de commandes de Navide. '
      + 'Par elles, il peut contacter des hôtes réseau (par exemple git push ou fetch vers n’importe quelle URL, ou gh api), leur envoyer des données de '
      + 'cet espace de travail et modifier le dépôt. '
      + 'Par git, il peut lire et modifier les fichiers suivis de cet espace de travail et supprimer les fichiers non suivis, sans l’autorisation distincte de modifier des fichiers. '
      + 'Les commandes qu’il a déjà lancées quand vous le désactivez ou révoquez son autorisation vont jusqu’au bout (environ 30 secondes au maximum).',
    methods: (list) => `Méthodes qu’il fournit : ${list}.`,
    noMethods: 'Il ne déclare aucune méthode.',
    disable: 'Vous pouvez le désactiver à tout moment dans Paramètres → Plugins Navide.',
    agentToolsIntro: (count, name, bytes) =>
      `Les agents pourront appeler ces ${count} outils de ${name} (leurs textes et schémas d’entrée font ${bytes} octets au total) :`,
    agentTool: (tool, method, write, seconds) =>
      `• ${tool} → ${method} (déclaré ${write ? 'comme modifiant des données' : 'en lecture seule'}, délai de ${seconds} s)`,
    agentToolsMore: (count, writes, names) =>
      `• et ${count} de plus${writes ? ` (${writes} déclarés comme modifiant des données)` : ''} : ${names}`,
    agentToolsDetailIn: 'La description complète et le schéma d’entrée de chaque outil figurent dans Paramètres → Plugins Navide.',
    agentToolsOn: 'L’autoriser permet aux agents d’appeler ces outils : si « Autoriser les agents à appeler les outils des plugins Navide tiers » dans Paramètres → Plugins Navide est encore à sa valeur par défaut (désactivé, jamais réglé par vous), l’autoriser l’active ; un réglage que vous y avez fait reste tel quel. Désactivez-le là pour arrêter tous les outils tiers d’un coup.',
    agentToolsOutro: 'Ce que ces outils renvoient est montré à l’agent, qui peut le transmettre ailleurs.',
    notNow: 'Ne pas autoriser',
    allow: 'Autoriser',
    separator: ', ',
  },
  'pt-BR': {
    title: 'Código nativo',
    messageNew: (name) => `${name} contém código nativo que roda no seu computador. Permitir que ele rode?`,
    messageUpdate: (name, version) => `${name} ${version} mudou o código nativo ou as permissões. Permitir que ele rode?`,
    sandbox: 'O Navide o executa em uma sandbox: ele não tem acesso à rede e não pode ler sua pasta pessoal.',
    sandboxWithShell: 'O Navide o executa em uma sandbox: ele não pode abrir conexões de rede sozinho e não pode ler sua pasta pessoal.',
    network: (hosts) => `Risco alto: ele pede para se conectar, por meio do Navide, a ${hosts}. Os dados que ele consegue ler podem ser enviados para lá. O Navide registra na atividade do plugin cada host ao qual ele se conecta.`,
    networkAllPorts: (hosts) => `Em ${hosts}, isso inclui todos os serviços e portas deste computador ou desse endereço.`,
    readFiles: 'Ele pede para ler arquivos do espaço de trabalho em que você o abrir.',
    readFilesSeparateWrite: 'Ele pede para ler arquivos do espaço de trabalho em que você o abrir. Alterar arquivos exige sua permissão separada.',
    noFiles: 'Ele não pede acesso aos seus arquivos.',
    web: 'Risco alto: ele também pode abrir e operar páginas da web nas próprias visualizações de navegador do Navide: usa seus logins nesses sites, lê o conteúdo das páginas e o estado de login e pode agir nos sites por você.',
    webUpload: 'Ele também pode enviar arquivos desse espaço de trabalho para sites.',
    webPortTitle: 'Páginas da web',
    webPortMessage: (name) => 'Desde o Navide 0.2.53, o código nativo de ' + name + ' também pode operar páginas da web em que você fez login. Permitir?',
    webPortDetail: 'Ele abre e opera páginas da web nas próprias visualizações de navegador do Navide: usa seus logins nesses sites, lê o conteúdo das páginas e o estado de login e pode agir nos sites por você. Se você não permitir, só isso fica de fora: o plug-in e o código nativo dele continuam funcionando como antes. Você pode mudar isso a qualquer momento em Configurações → Plug-ins do Navide.',
    sandboxRequest: 'Aviso: este plug-in do Navide pede para rodar sem sandbox. O Navide só executa código nativo fora da sandbox para plug-ins do Navide oficiais, então este roda na sandbox como qualquer outro plug-in do Navide de terceiros; nada mais do que ele faz muda.',
    shell: 'Risco alto: ele também pede para executar comandos git, gh e glab nesse espaço de trabalho pelo intermediário de comandos do Navide. '
      + 'Por eles, pode contatar hosts de rede (por exemplo git push ou fetch para qualquer URL, ou gh api), enviar a eles dados '
      + 'deste espaço de trabalho e alterar o repositório. '
      + 'Pelo git, pode ler e alterar arquivos versionados deste espaço de trabalho e excluir arquivos não versionados, sem a permissão separada para alterar arquivos. '
      + 'Comandos que ele já tiver iniciado quando você o desativar ou revogar a permissão rodam até o fim (cerca de 30 segundos no máximo).',
    methods: (list) => `Métodos que ele oferece: ${list}.`,
    noMethods: 'Ele não declara nenhum método.',
    disable: 'Você pode desativá-lo a qualquer momento em Configurações → Plug-ins do Navide.',
    agentToolsIntro: (count, name, bytes) =>
      `Os agents poderão chamar estas ${count} ferramentas de ${name} (os textos e esquemas de entrada somam ${bytes} bytes):`,
    agentTool: (tool, method, write, seconds) =>
      `• ${tool} → ${method} (declarada como ${write ? 'alterando dados' : 'somente leitura'}, tempo limite de ${seconds} s)`,
    agentToolsMore: (count, writes, names) =>
      `• e mais ${count}${writes ? ` (${writes} declaradas como alterando dados)` : ''}: ${names}`,
    agentToolsDetailIn: 'A descrição completa e o esquema de entrada de cada ferramenta estão em Configurações → Plug-ins do Navide.',
    agentToolsOn: 'Ao permitir, os agents podem chamar estas ferramentas: se "Permitir que os agents chamem ferramentas de plug-ins do Navide de terceiros" em Configurações → Plug-ins do Navide ainda estiver no padrão (desativado, nunca definido por você), permitir o ativa; uma configuração que você fez lá continua como estava. Desative lá para parar todas as ferramentas de terceiros de uma vez.',
    agentToolsOutro: 'O que essas ferramentas retornam é mostrado ao agent, que pode repassar para outros lugares.',
    notNow: 'Não permitir',
    allow: 'Permitir',
    separator: ', ',
  },
  'ru-RU': {
    title: 'Нативный код',
    messageNew: (name) => `${name} содержит нативный код, который выполняется на вашем компьютере. Разрешить его запуск?`,
    messageUpdate: (name, version) => `${name} ${version} изменил свой нативный код или разрешения. Разрешить его запуск?`,
    sandbox: 'Navide запускает его в песочнице: у него нет доступа к сети и он не может читать вашу домашнюю папку.',
    sandboxWithShell: 'Navide запускает его в песочнице: сам он не может открывать сетевые соединения и не может читать вашу домашнюю папку.',
    network: (hosts) => `Высокий риск: он просит подключаться через Navide к ${hosts}. Данные, которые он может прочитать, могут быть отправлены туда. Navide записывает в активность плагина каждый хост, к которому он подключается.`,
    networkAllPorts: (hosts) => `Для ${hosts} это все службы и порты на этом компьютере или по этому адресу.`,
    readFiles: 'Он просит читать файлы в рабочей области, в которой вы его открываете.',
    readFilesSeparateWrite: 'Он просит читать файлы в рабочей области, в которой вы его открываете. Для изменения файлов нужно ваше отдельное разрешение.',
    noFiles: 'Он не просит доступа к вашим файлам.',
    web: 'Высокий риск: он также может открывать веб-страницы в собственных окнах браузера Navide и управлять ими: он использует ваши входы на этих сайтах, читает содержимое страниц и состояние входа и может действовать на сайтах от вашего имени.',
    webUpload: 'Он также может загружать файлы из этой рабочей области на веб-сайты.',
    webPortTitle: 'Веб-страницы',
    webPortMessage: (name) => 'Начиная с Navide 0.2.53 нативный код ' + name + ' может также управлять веб-страницами, на которых вы вошли в систему. Разрешить?',
    webPortDetail: 'Он открывает веб-страницы в собственных окнах браузера Navide и управляет ими: использует ваши входы на этих сайтах, читает содержимое страниц и состояние входа и может действовать на сайтах от вашего имени. Если не разрешить, отключится только это: плагин и его нативный код продолжат работать как раньше. Это можно в любой момент изменить в разделе Настройки → Плагины Navide.',
    sandboxRequest: 'Предупреждение: этот плагин Navide просит запускать его без песочницы. Navide запускает нативный код вне песочницы только для официальных плагинов Navide, поэтому этот плагин работает в песочнице, как любой другой сторонний плагин Navide; всё остальное, что он делает, не меняется.',
    shell: 'Высокий риск: он также просит запускать команды git, gh и glab в этой рабочей области через посредник команд Navide. '
      + 'Через них он может подключаться к сетевым узлам (например, git push или fetch на любой URL или gh api), отправлять им данные '
      + 'этой рабочей области и изменять репозиторий. '
      + 'Через git он может читать и изменять отслеживаемые файлы этой рабочей области и удалять неотслеживаемые, без отдельного разрешения на изменение файлов. '
      + 'Команды, которые он уже запустил к моменту отключения или отзыва разрешения, выполняются до конца (примерно до 30 секунд).',
    methods: (list) => `Методы, которые он предоставляет: ${list}.`,
    noMethods: 'Он не объявляет методов.',
    disable: 'Его можно в любой момент отключить в разделе Настройки → Плагины Navide.',
    agentToolsIntro: (count, name, bytes) =>
      `Агенты смогут вызывать эти инструменты ${name} (${count}; их тексты и схемы ввода занимают ${bytes} байт):`,
    agentTool: (tool, method, write, seconds) =>
      `• ${tool} → ${method} (объявлен как ${write ? 'изменяющий данные' : 'только для чтения'}, тайм-аут ${seconds} с)`,
    agentToolsMore: (count, writes, names) =>
      `• и ещё ${count}${writes ? ` (из них ${writes} объявлены как изменяющие данные)` : ''}: ${names}`,
    agentToolsDetailIn: 'Полное описание и схема ввода каждого инструмента показаны в разделе Настройки → Плагины Navide.',
    agentToolsOn: 'Разрешив его, вы позволяете агентам вызывать эти инструменты: если «Разрешить агентам вызывать инструменты сторонних плагинов Navide» в разделе Настройки → Плагины Navide всё ещё в значении по умолчанию (выключено, вы его не меняли), разрешение включит его; заданная вами настройка останется как есть. Выключите его там, чтобы остановить все сторонние инструменты сразу.',
    agentToolsOutro: 'То, что возвращают эти инструменты, показывается агенту, и он может передать это дальше.',
    notNow: 'Не разрешать',
    allow: 'Разрешить',
    separator: ', ',
  },
  'vi-VN': {
    title: 'Mã gốc',
    messageNew: (name) => `${name} có mã gốc chạy trên máy tính của bạn. Cho phép chạy?`,
    messageUpdate: (name, version) => `${name} ${version} đã thay đổi mã gốc hoặc quyền. Cho phép chạy?`,
    sandbox: 'Navide chạy nó trong sandbox: nó không truy cập được mạng và không đọc được thư mục cá nhân của bạn.',
    sandboxWithShell: 'Navide chạy nó trong sandbox: nó không tự mở được kết nối mạng và không đọc được thư mục cá nhân của bạn.',
    network: (hosts) => `Rủi ro cao: nó yêu cầu kết nối qua Navide tới ${hosts}. Dữ liệu nó đọc được có thể bị gửi tới đó. Navide ghi lại mọi máy chủ nó kết nối vào hoạt động của plugin.`,
    networkAllPorts: (hosts) => `Với ${hosts}, phạm vi này gồm mọi dịch vụ và cổng trên máy tính này hoặc tại địa chỉ đó.`,
    readFiles: 'Nó yêu cầu đọc tệp trong không gian làm việc mà bạn mở nó.',
    readFilesSeparateWrite: 'Nó yêu cầu đọc tệp trong không gian làm việc mà bạn mở nó. Muốn thay đổi tệp cần bạn cho phép riêng.',
    noFiles: 'Nó không yêu cầu truy cập tệp của bạn.',
    web: 'Rủi ro cao: nó cũng có thể mở và thao tác các trang web trong các khung trình duyệt Navide của riêng nó: dùng thông tin đăng nhập của bạn trên các trang đó, đọc nội dung trang và trạng thái đăng nhập, và có thể thay bạn thao tác trên trang web.',
    webUpload: 'Nó cũng có thể tải tệp từ không gian làm việc đó lên các trang web.',
    webPortTitle: 'Trang web',
    webPortMessage: (name) => 'Từ Navide 0.2.53, mã gốc của ' + name + ' cũng có thể thao tác các trang web bạn đã đăng nhập. Cho phép không?',
    webPortDetail: 'Nó mở và thao tác các trang web trong các khung trình duyệt Navide của riêng nó: dùng thông tin đăng nhập của bạn trên các trang đó, đọc nội dung trang và trạng thái đăng nhập, và có thể thay bạn thao tác trên trang web. Nếu bạn không cho phép, chỉ phần này bị bỏ đi: plugin và mã gốc của nó vẫn chạy như trước. Bạn có thể đổi lựa chọn này bất cứ lúc nào trong Cài đặt → Plugin Navide.',
    sandboxRequest: 'Cảnh báo: plugin Navide này yêu cầu chạy không có sandbox. Navide chỉ chạy mã gốc ngoài sandbox cho các plugin Navide chính thức, nên plugin này chạy trong sandbox giống mọi plugin Navide bên thứ ba khác; những gì khác nó làm không thay đổi.',
    shell: 'Rủi ro cao: nó cũng yêu cầu chạy lệnh git, gh và glab trong không gian làm việc đó qua bộ trung gian lệnh của Navide. '
      + 'Qua các lệnh này, nó có thể kết nối tới máy chủ mạng (ví dụ git push hoặc fetch tới bất kỳ URL nào, hoặc gh api), gửi dữ liệu của '
      + 'không gian làm việc này tới đó và thay đổi kho mã. '
      + 'Qua git, nó có thể đọc và thay đổi tệp được theo dõi trong không gian làm việc này và xóa tệp không được theo dõi mà không cần quyền thay đổi tệp riêng. '
      + 'Các lệnh nó đã bắt đầu khi bạn tắt nó hoặc thu hồi quyền sẽ chạy đến hết (tối đa khoảng 30 giây).',
    methods: (list) => `Các phương thức nó cung cấp: ${list}.`,
    noMethods: 'Nó không khai báo phương thức nào.',
    disable: 'Bạn có thể tắt nó bất cứ lúc nào trong Cài đặt → Plugin Navide.',
    agentToolsIntro: (count, name, bytes) =>
      `Agent sẽ có thể gọi ${count} công cụ này của ${name} (văn bản và lược đồ đầu vào tổng cộng ${bytes} byte):`,
    agentTool: (tool, method, write, seconds) =>
      `• ${tool} → ${method} (khai báo là ${write ? 'thay đổi dữ liệu' : 'chỉ đọc'}, hết thời gian sau ${seconds} giây)`,
    agentToolsMore: (count, writes, names) =>
      `• và ${count} công cụ khác${writes ? ` (${writes} được khai báo là thay đổi dữ liệu)` : ''}: ${names}`,
    agentToolsDetailIn: 'Mô tả đầy đủ và lược đồ đầu vào của từng công cụ có trong Cài đặt → Plugin Navide.',
    agentToolsOn: 'Cho phép sẽ để agent gọi các công cụ này: nếu "Cho phép agent gọi công cụ từ plugin Navide của bên thứ ba" trong Cài đặt → Plugin Navide vẫn ở mặc định (tắt, bạn chưa từng đặt), cho phép sẽ bật nó; cài đặt bạn đã chọn ở đó được giữ nguyên. Tắt nó ở đó để dừng mọi công cụ bên thứ ba cùng lúc.',
    agentToolsOutro: 'Những gì các công cụ này trả về được đưa cho agent, và agent có thể chuyển tiếp đi nơi khác.',
    notNow: 'Không cho phép',
    allow: 'Cho phép',
    separator: ', ',
  },
}

/** Agent tools listed one per line in the native dialog; the rest are named
 * on one line. A native message box does not scroll, so an unbounded list
 * pushes its buttons off the screen. */
export const NATIVE_DIALOG_LISTED_AGENT_TOOLS = 8

/** The declared agent tools, each with the method it calls, the plugin's own
 * read/write claim and its timeout, every tool's name and how many of the
 * rest change data: allowing the backend also allows agents to call these.
 * The full descriptions and input schemas are on the Settings page
 * (NativeBackendPanel), not in this box. */
function nativeBackendAgentToolsText(prompt: NativeBackendConsentPrompt, s: NativeBackendConsentStrings): string {
  if (prompt.agentTools.length === 0) return ''
  const listed = prompt.agentTools.slice(0, NATIVE_DIALOG_LISTED_AGENT_TOOLS)
  const rest = prompt.agentTools.slice(NATIVE_DIALOG_LISTED_AGENT_TOOLS)
  return [
    s.agentToolsIntro(prompt.agentTools.length, prompt.name, Buffer.byteLength(JSON.stringify(prompt.agentTools))),
    ...listed.map((tool) => s.agentTool(tool.name, tool.method, tool.risk === 'write', tool.timeoutMs / 1000)),
    ...(rest.length
      ? [s.agentToolsMore(
          rest.length,
          rest.filter((tool) => tool.risk === 'write').length,
          rest.map((tool) => tool.name).join(s.separator),
        )]
      : []),
    s.agentToolsDetailIn,
    s.agentToolsOn,
    s.agentToolsOutro,
  ].join('\n')
}

/** The native-backend consent dialog's text. A package that declares shell
 * reaches the network through git/gh/glab (push, fetch, `gh api`), so the
 * "no network access" sentence is only true without shell: saying it there
 * would deceive the user (anti-deception, not a restriction). */
export function nativeBackendConsentText(
  prompt: NativeBackendConsentPrompt,
  locale: SupportedLocale = 'en-US'
): { title: string; message: string; detail: string; buttons: [string, string] } {
  const s = hostStrings(NATIVE_BACKEND_CONSENT_STRINGS, locale)
  // With shell, git reads and changes workspace files without the separate
  // file-change grant, so neither "no access" nor "separate permission" holds.
  const access = prompt.shell
    ? prompt.system.includes('fs') ? s.readFiles : ''
    : prompt.system.includes('fs')
      ? s.readFilesSeparateWrite
      : s.noFiles
  // A backend that reaches declared hosts through Navide does have network:
  // "it has no network access" would deceive (anti-deception, not a restriction).
  const networkHosts = prompt.networkHosts ?? []
  const sandbox = prompt.shell || networkHosts.length > 0 ? s.sandboxWithShell : s.sandbox
  const wholeMachines = [...networkHosts].sort().filter((host) => host === 'localhost' || /^\d+\.\d+\.\d+\.\d+$/.test(host))
  const network = networkHosts.length > 0
    ? [s.network([...networkHosts].sort().join(s.separator)), wholeMachines.length > 0 ? s.networkAllPorts(wholeMachines.join(s.separator)) : '']
      .filter(Boolean).join(' ')
    : ''
  // DB5: shell is allowed for a backend and disclosed as high risk.
  const shell = prompt.shell ? s.shell : ''
  const methods = [...prompt.methods].sort()
  return {
    title: s.title,
    message: prompt.update ? s.messageUpdate(prompt.name, prompt.packageVersion) : s.messageNew(prompt.name),
    detail: [
      prompt.sandboxRequest === 'none' ? s.sandboxRequest : '',
      sandbox,
      access,
      prompt.system.includes('web') ? s.web : '',
      prompt.system.includes('web') && prompt.system.includes('fs') ? s.webUpload : '',
      shell,
      network,
      methods.length ? s.methods(methods.join(s.separator)) : s.noMethods,
      nativeBackendAgentToolsText(prompt, s),
      s.disable,
    ].filter(Boolean).join('\n\n'),
    buttons: [s.notNow, s.allow],
  }
}

/** G8: a package installed or allowed before 0.2.53 declares `web`; its
 *  backend may now operate signed-in pages, which that consent never said. */
export interface NativeBackendWebPortPrompt {
  pluginId: string
  name: string
  packageVersion: string
  /** It also declares `fs`, so it can upload files of its workspace (M1). */
  upload: boolean
}

/** G8 (ii): the `web` port question. Its own wording: the package did not
 *  change, Navide gave its native code a new ability. */
export function nativeBackendWebPortText(
  prompt: NativeBackendWebPortPrompt,
  locale: SupportedLocale = 'en-US'
): { title: string; message: string; detail: string; buttons: [string, string] } {
  const s = hostStrings(NATIVE_BACKEND_CONSENT_STRINGS, locale)
  return {
    title: s.webPortTitle,
    message: s.webPortMessage(prompt.name),
    detail: [s.webPortDetail, prompt.upload ? s.webUpload : ''].filter(Boolean).join('\n\n'),
    buttons: [s.notNow, s.allow],
  }
}

export interface NativeBackendWritePrompt {
  pluginId: string
  name: string
  workspacePath: string
}

/** DB3: an agent called a write-risk tool of this package in this workspace. */
export interface AgentToolWritePrompt {
  pluginId: string
  name: string
  packageVersion: string
  workspacePath: string
  tool: { name: string; title: string }
}

export interface ThirdPartyAdmission {
  spawnProcess: (entryFile: string, options: SpawnOptions) => ChildProcessWithoutNullStreams
  bridgeDispatcher: BackendBridgeDispatcher
  /** Re-check every gate immediately before each (re)spawn. */
  beforeSpawn: () => Promise<void>
  /** Record a child failure; returns the restart delay, or null to stay down. */
  noteFailure: () => number | null
  /** Canonical workspace root for the filesystem bridge, when granted. */
  workspaceRoot?: string
}

export interface ThirdPartyBackendControllerOptions {
  store: NativeBackendStore
  /** Root for per-plugin private data directories. */
  dataRoot: string
  probe?: BackendSandboxProbe
  /** Ask the user to run a backend that changed since its consent. Absent =
   *  never prompt (deny). A package without any consent is not asked: its
   *  install disclosed the backend. */
  promptConsent?: (prompt: NativeBackendConsentPrompt) => Promise<boolean | null>
  /** Ask the user to allow file changes in one workspace. Absent = deny;
   *  null = no answer, which is not remembered as a "no". */
  promptWorkspaceWrite?: (prompt: NativeBackendWritePrompt) => Promise<boolean | null>
  /** G8: the separate question about the `web` Bridge port. */
  promptWebPort?: (prompt: NativeBackendWebPortPrompt) => Promise<boolean | null>
  /** Host filesystem service port (the same service Plans uses). */
  filesystemPort?: () => PlansFilesystemPort | undefined
  /** Host shell broker port (the same broker a view's shell.run uses). */
  shellPort?: () => PackageShellPort | undefined
  /** Host agent data port (the same backend query a view's agents.* uses). */
  agentsPort?: () => PackageAgentsPort | undefined
  /** 0.2.59: the package's own group chats (the backend a view's groupChat.* uses). */
  groupChatPort?: () => PackageGroupChatPort | undefined
  /** The package's own secrets (`secrets` port); see PackageSecretsPort. */
  secretsPort?: () => PackageSecretsPort | undefined
  /** Plan P4: the `agent-notify` port. */
  agentNotifyPort?: () => PackageAgentNotifyPort | undefined
  /** 0.2.59: confirmations from the user (`agentConfirm`). */
  agentConfirmPort?: () => PackageAgentConfirmPort | undefined
  /** G8: the Host's plugin web views (the same port navide.browser uses). */
  webPort?: () => PlansWebPort | undefined
  /** 0.2.53: the `network` port (HTTP(S) fetch and outbound WebSocket). */
  networkPort?: () => PackageNetworkPort | undefined
  /** Stop running children: one plugin, or every third-party plugin (null). */
  stopBackends?: (pluginId: string | null) => Promise<void>
  watchResources?: (
    pid: number,
    dataDir: string,
    onViolation: (violation: ResourceViolation) => void,
    notify?: ResourceNotifyMode,
  ) => BackendResourceWatch
  /** Plan B watchdog option C: send one decision row (notified, continue,
   *  terminate) to the backend's audit. Failures are only logged. */
  recordResourceDecision?: (row: PluginResourceDecisionRow) => void
  /** The list of unanswered resource notices changed (show it to the user). */
  onResourceNoticesChanged?: () => void
  /** One view's child stdout waiting for a newline (#375's
   *  `stdoutPending.bytes`, see `stdoutPendingOf`); absent = not watched. */
  stdoutPendingBytes?: (pluginId: string, instanceId: string) => number
  /** A consent was granted from the first-use dialog (the agent-tool catalog follows it). */
  onConsentGranted?: (pluginId: string) => void
  /** DB3: ask before an agent's first write-risk tool call in a workspace.
   *  Absent = deny; null = no answer, which is not remembered as a "no". */
  promptAgentToolWrite?: (prompt: AgentToolWritePrompt) => Promise<boolean | null>
  /** The agent-tool call an agent initiator id belongs to, while it runs; the
   * bridge lets an agent write only inside a call made through a write tool. */
  agentToolCall?: (initiatorId: string) => { pluginId: string; risk: 'read' | 'write'; workspaceRoot: string } | undefined
  /** Digest the consent binds to (default: packageContentDigest). */
  digestBackend?: (spec: ThirdPartyLaunchSpec) => Promise<string>
  /** Kill what is left of one sandbox after its child exits (default: killSandboxProcessesSync). */
  killSandbox?: (rootPid: number | null, identity: SandboxIdentity) => void
  /** Remove escapees left by earlier launches, before a spawn (default: killEscapedSandboxProcesses). */
  sweepEscapees?: (identity: SandboxIdentity) => Promise<unknown>
  /** The user's real home, whose sensitive entries are hidden from stat. */
  homeDir?: string
  /** Windows: undo a removed plugin's AppContainer (default: removeAppContainer). */
  removeAppContainer?: typeof removeAppContainer
  now?: () => number
  /** #642 review L2: the waits before each retry of a failed "off" save
   *  (default 250 ms, 1 s, 2 s). Tests pass short ones. */
  offSaveRetryDelaysMs?: readonly number[]
  spawnImpl?: Parameters<typeof sandboxedSpawnProcess>[2]
  /** The backend failed BACKEND_CRASH_NOTICE_AFTER times inside the crash
   *  window and is being restarted again: tell the user. */
  onRepeatedCrashes?: (notice: { pluginId: string; name: string }) => void
}

/** The first restart delay; each failure inside the crash window doubles it. */
export const BACKEND_RESTART_FIRST_DELAY_MS = 1_000
/** The longest restart delay. */
export const BACKEND_RESTART_MAX_DELAY_MS = 5 * 60_000
export const BACKEND_CRASH_WINDOW_MS = 10 * 60_000
/** Failures inside the crash window after which the user is told the plugin
 *  keeps crashing (once per run of failures); it is still restarted. */
export const BACKEND_CRASH_NOTICE_AFTER = 3

/** The delay before restart number `failures` (1-based): 1 s, 2 s, 4 s, …,
 *  at most BACKEND_RESTART_MAX_DELAY_MS. */
export function backendRestartDelay(failures: number): number {
  const exponent = Math.min(Math.max(failures - 1, 0), 30)
  return Math.min(BACKEND_RESTART_FIRST_DELAY_MS * 2 ** exponent, BACKEND_RESTART_MAX_DELAY_MS)
}

/** Record one child failure for `key` and return the restart delay, or null
 * once more than `maxRestarts` failures fell inside the crash window (null:
 * no limit, the default - plan_054cc6 B13). */
export function noteBackendFailure(
  failures: Map<string, number[]>,
  key: string,
  now: number,
  maxRestarts: number | null = pluginLimits().backendRestarts,
): number | null {
  const recent = (failures.get(key) ?? []).filter((at) => now - at < BACKEND_CRASH_WINDOW_MS)
  recent.push(now)
  failures.set(key, recent)
  if (maxRestarts !== null && recent.length > maxRestarts) return null
  return backendRestartDelay(recent.length)
}

/** The Host shell broker as a third-party backend reaches it. `run` is given
 * a command already checked against the Host executable allowlist; the broker
 * re-checks it (argv rules, auth subcommands, -c/-C overrides) and answers
 * `{exitCode, stdout, stderr}`, or throws a PlansBridgeError. */
export interface PackageShellPort {
  run(command: string, context: PlansBridgeContext): Promise<JsonValue>
}

/** The Host's read-only agent data as a third-party backend reaches it:
 * `query` is given a backend operation name (agents_host_api.py) and arguments
 * already validated, for the workspace the binding authorized. */
export interface PackageAgentsPort {
  query(operation: string, args: Record<string, JsonValue>, context: PlansBridgeContext): Promise<JsonValue>
}

/** A third-party backend's own group chats: `run` is given a backend operation
 * name (group_chat_host_api.py) and arguments already validated. */
export interface PackageGroupChatPort {
  run(operation: string, args: Record<string, unknown>, context: PlansBridgeContext): Promise<JsonValue>
}

/** A third-party backend's own secrets (pluginSecrets.ts): `run` is given an
 * operation and arguments already validated; the plugin id is the binding's. */
export interface PackageSecretsPort {
  run(operation: SecretsOperation, args: Record<string, unknown>, context: PlansBridgeContext): Promise<JsonValue>
}

/** Plan P4: a package backend's notification to one agent pane (frontendPluginManager). */
export interface PackageAgentNotifyPort {
  run(operation: string, args: Record<string, unknown>, context: PlansBridgeContext): Promise<JsonValue>
}

/** 0.2.59: opens and reads the user's confirmations for one package. */
export interface PackageAgentConfirmPort {
  run(
    operation: string,
    args: Record<string, unknown>,
    context: PlansBridgeContext,
    caller: AgentConfirmCaller,
  ): Promise<JsonValue>
}

/** 0.2.53 backend network: performs one network operation for the package,
 *  restricted to the hosts it declared. */
export interface PackageNetworkPort {
  run(
    caller: { pluginId: string; packageVersion: string; hosts: readonly string[] },
    operation: string,
    args: JsonValue,
    context: PlansBridgeContext,
  ): Promise<JsonValue>
}

/** Shell syntax the Host broker refuses (host_shell.py `_SHELL_SYNTAX`). */
const SHELL_SYNTAX = /[;&|<>`\n\r]/u

/** Lexical pre-check before the broker: one plain command whose first token
 * is a Host-allowlisted executable, with no shell syntax. */
function isAllowlistedShellCommand(command: string, declared: readonly string[] = []): boolean {
  if (SHELL_SYNTAX.test(command)) return false
  const executable = command.trim().split(/\s+/u)[0] ?? ''
  return HOST_SHELL_EXECUTABLE_ALLOWLIST.includes(executable) || declared.includes(executable)
}

/** Read-only VCS commands an agent call made through a `read` tool may run
 * (plan B1-b, risk enforcement). Deliberately small and fail-closed: one
 * simple command, the subcommand right after the executable (no global
 * options), and no option that writes a file. Anything else needs a
 * write-risk tool and the user's DB3 answer. */
const READ_ONLY_VCS_SUBCOMMANDS: Readonly<Record<string, Readonly<Record<string, readonly string[] | null>>>> = {
  // null: any arguments (still subject to the forbidden options below).
  git: {
    status: null, log: null, diff: null, show: null, 'rev-parse': null, 'ls-files': null, 'merge-base': null,
    describe: null, blame: null,
    branch: ['--list', '-a', '--all', '-r', '--remotes', '-v', '-vv', '--show-current', '--no-color'],
    remote: ['-v', '--verbose', 'get-url'],
  },
  gh: { pr: ['view', 'list', 'status', 'checks', 'diff'], issue: ['view', 'list', 'status'], repo: ['view'], run: ['view', 'list'] },
  glab: { mr: ['view', 'list', 'diff'], issue: ['view', 'list'], repo: ['view'] },
}

export function isReadOnlyVcsCommand(command: string): boolean {
  if (SHELL_SYNTAX.test(command) || /[$()]/u.test(command)) return false
  const tokens = command.trim().split(/\s+/u)
  const rules = READ_ONLY_VCS_SUBCOMMANDS[tokens[0] ?? '']
  const allowed = rules?.[tokens[1] ?? '']
  if (!rules || allowed === undefined) return false
  if (tokens.some((token) => /^--(output|ext-diff|exec|upload-pack|receive-pack)/u.test(token) || /^-[A-Za-z]*o$/u.test(token))) {
    return false
  }
  if (allowed === null) return true
  if (tokens[0] === 'git') {
    // branch/remote: listing flags only, and `remote get-url <name>`.
    if (tokens[1] === 'remote' && tokens[2] === 'get-url') return tokens.length === 4
    return tokens.slice(2).every((token) => allowed.includes(token))
  }
  // gh/glab: the sub-subcommand must be a read verb.
  return tokens.length >= 3 && allowed.includes(tokens[2])
}

const PACKAGE_FS_READ_OPERATIONS = new Set(['read_file', 'read_range', 'list_dir', 'stat_path'])
const PACKAGE_FS_WRITE_OPERATIONS = new Set([
  'write_file', 'write_part', 'write_commit', 'write_abort', 'delete', 'rename',
])

/** The sandbox profile matches canonical paths, so the entry must resolve
 * inside the canonical package directory. */
function canonicalSandboxPaths(spec: ThirdPartyLaunchSpec, dataDir: string) {
  const packageDir = realpathSync(spec.packageDir)
  const entryFile = realpathSync(spec.entryFile)
  if (!entryFile.startsWith(`${packageDir}${sep}`)) {
    throw unavailable('backend entry resolves outside its package')
  }
  return { packageDir, dataDir, entryFile }
}

/** A refusal by the admission gates below. Its message is always one of their
 * fixed strings (never a path or raw error text), so it may be shown to the
 * user as is; `status` names the gate, as the Settings rows do. */
export class NativeBackendRefusal extends BackendPluginError {
  readonly status: NativeBackendStatus

  constructor(message: string, status: NativeBackendStatus) {
    super('BACKEND_UNAVAILABLE', message)
    this.status = status
  }
}

function unavailable(message: string, status: NativeBackendStatus = 'unavailable'): BackendPluginError {
  return new NativeBackendRefusal(message, status)
}

export class ThirdPartyBackendController {
  private readonly store: NativeBackendStore
  private readonly dataRoot: string
  private readonly probe: BackendSandboxProbe
  private readonly options: ThirdPartyBackendControllerOptions
  private readonly digestBackend: (spec: ThirdPartyLaunchSpec) => Promise<string>
  private readonly now: () => number
  /** Per-session "not now" answers: no prompt again for the same identity. */
  private readonly declinedConsent = new Set<string>()
  private readonly declinedWrite = new Set<string>()
  private readonly pendingPrompts = new Map<string, Promise<boolean | null>>()
  private readonly failures = new Map<string, number[]>()
  private readonly tripped = new Set<string>()
  private readonly lastViolation = new Map<string, ResourceViolation>()
  private readonly resourceNoticeMap = new Map<string, { notice: BackendResourceNotice; watch: BackendResourceWatch }>()
  /** The watch of each running third-party backend, for the activity page. */
  private readonly runningWatches = new Map<BackendResourceWatch, ThirdPartyLaunchSpec>()

  constructor(options: ThirdPartyBackendControllerOptions) {
    this.options = options
    this.store = options.store
    this.dataRoot = options.dataRoot
    this.probe = options.probe ?? createHostSandboxProbe()
    this.digestBackend = options.digestBackend ?? ((spec) => packageContentDigest(spec.packageDir))
    this.now = options.now ?? Date.now
  }

  dataDirFor(pluginId: string): string {
    return join(this.dataRoot, pluginId)
  }

  /** Windows: a removed plugin's AppContainer goes with it. Its access to the
   * data directory (kept, set aside or deleted by the caller afterwards) and
   * to `packageDirs` that outlive the package (a developer folder) is revoked
   * and its profile deleted. Elsewhere, and without the helper, nothing to do.
   * A failure is logged, never thrown: removing the plugin goes on. */
  async forgetSandbox(pluginId: string, packageDirs: readonly string[] = []): Promise<void> {
    if (this.probe.platform !== 'win32') return
    await this.probe.ready?.()
    const helper = this.probe.windowsSandbox?.() ?? null
    if (!helper) return
    const dataDir = this.dataDirFor(pluginId)
    let canonicalDataDir = dataDir
    try {
      canonicalDataDir = realpathSync(dataDir)
    } catch {
      // Already gone: the container is still named after the same path.
    }
    const paths = [canonicalDataDir, ...packageDirs.flatMap((dir) => {
      try {
        return [realpathSync(dir)]
      } catch {
        return []
      }
    })]
    let removed = false
    try {
      removed = await (this.options.removeAppContainer ?? removeAppContainer)(
        helper, appContainerName(canonicalDataDir), paths,
      )
    } catch {
      removed = false
    }
    if (!removed) console.warn(`[plugin-backend] the Windows sandbox of ${pluginId} was not fully removed`)
  }

  private sandboxFor(spec: ThirdPartyLaunchSpec) {
    return resolveBackendSandbox(
      { packageDir: spec.packageDir, dataDir: this.dataDirFor(spec.pluginId), entryFile: spec.entryFile },
      this.probe,
    )
  }

  /** Static gates (no prompt, no hashing). */
  private staticRefusal(spec: ThirdPartyLaunchSpec): { status: NativeBackendStatus; reason: string } | null {
    if (spec.thirdParty.shell === 'full') {
      return { status: 'shell-not-allowed', reason: 'third-party backends cannot declare full shell access' }
    }
    if (this.store.record(spec.pluginId).disabled) {
      return { status: 'disabled', reason: 'the native backend is disabled for this plugin' }
    }
    const sandbox = this.sandboxFor(spec)
    if (!sandbox.available) return { status: 'sandbox-unavailable', reason: sandbox.reason }
    if (this.tripped.has(spec.pluginId)) {
      return { status: 'stopped-after-crashes', reason: 'the native backend failed repeatedly and was stopped' }
    }
    return null
  }

  /** The gates that can change at any moment: switches, breaker, sandbox. */
  private assertAdmissible(spec: ThirdPartyLaunchSpec): void {
    // The global switch first: while it is off, that is the answer.
    if (!this.store.isEnabled()) throw unavailable('third-party native backends are turned off', 'disabled-globally')
    const refusal = this.staticRefusal(spec)
    if (refusal) throw unavailable(refusal.reason, refusal.status)
  }

  /** 0.2.32: the user declined this exact content and permission set. */
  private declineMatches(spec: ThirdPartyLaunchSpec, digest: string): boolean {
    const declined = this.store.record(spec.pluginId).consentDeclined
    return declined?.binarySha256 === digest && declined.permissionsKey === backendPermissionsKey(spec)
  }

  private consentMatches(spec: ThirdPartyLaunchSpec, digest: string): boolean {
    const consent = this.store.record(spec.pluginId).consent
    return consent?.binarySha256 === digest && consent.permissionsKey === backendPermissionsKey(spec)
  }

  /** True when the user's consent covers this exact package content and
   * permission set (never prompts). Unreadable content reads as "no". */
  async hasConsent(spec: ThirdPartyLaunchSpec): Promise<boolean> {
    try {
      return this.consentMatches(spec, await this.digestBackend(spec))
    } catch {
      return false
    }
  }

  /** True when the consent covers this exact package and its current tool set
   * (B1-a binds the tools' digest into the permissions key) and the DB1 time
   * is recorded: like the listing, a package without it holds no names. */
  async hasAgentToolsConsent(spec: ThirdPartyLaunchSpec): Promise<boolean> {
    if (!spec.thirdParty.agentTools?.length || !this.agentToolsConsented(spec)) return false
    if (this.store.record(spec.pluginId).agentToolsSince === undefined) return false
    return this.hasConsent(spec)
  }

  /** DB3: ask once per (package, version, consent, workspace) before an agent's
   * first write-risk tool call there. This is its own record, separate from
   * the view's "allow file changes" grant, and the dialog says an agent asked.
   * A "no" is kept for the session. */
  async confirmAgentToolWrite(
    spec: ThirdPartyLaunchSpec,
    workspacePath: string,
    tool: { name: string; title: string },
  ): Promise<boolean> {
    const consent = this.store.record(spec.pluginId).consent
    if (!consent) return false
    return this.confirmWriteFor(spec, workspacePath, tool, consent.grantedAt, () =>
      this.store.record(spec.pluginId).consent?.grantedAt)
  }

  /** DB3 for a view-served tool of a package without a backend (batch 4):
   * the same question, bound to the install grant the user gave this version
   * (`grantedAt`), which is what a view-served tool's consent is. */
  async confirmViewAgentToolWrite(
    spec: AgentToolPackage,
    workspacePath: string,
    tool: { name: string; title: string },
    grantedAt: string,
    currentGrantedAt: () => string | undefined,
  ): Promise<boolean> {
    return this.confirmWriteFor(spec, workspacePath, tool, grantedAt, currentGrantedAt)
  }

  /** DB3 for a first-party agent tool (navide.browser): the same question,
   * asked once per (package, version, workspace). A first-party package has
   * no native-backend consent, so the answer is bound to the version alone. */
  async confirmFirstPartyAgentToolWrite(
    spec: ThirdPartyLaunchSpec,
    workspacePath: string,
    tool: { name: string; title: string },
  ): Promise<boolean> {
    if (!isFirstPartyAgentToolPlugin(spec.pluginId)) return false
    return this.confirmWriteFor(spec, workspacePath, tool, FIRST_PARTY_WRITE_GRANT, () => FIRST_PARTY_WRITE_GRANT)
  }

  private async confirmWriteFor(
    spec: AgentToolPackage,
    workspacePath: string,
    tool: { name: string; title: string },
    grantedAt: string,
    currentGrantedAt: () => string | undefined,
  ): Promise<boolean> {
    if (this.store.allowsAgentToolWrite(spec.pluginId, spec.packageVersion, grantedAt, workspacePath)) return true
    const identity = `agent-write\n${spec.pluginId}\n${spec.packageVersion}\n${grantedAt}\n${workspacePath}`
    if (this.declinedWrite.has(identity) || !this.options.promptAgentToolWrite) return false
    let pending = this.pendingPrompts.get(identity)
    if (!pending) {
      pending = this.options.promptAgentToolWrite({
        pluginId: spec.pluginId,
        name: spec.thirdParty.name,
        packageVersion: spec.packageVersion,
        workspacePath,
        tool: { name: tool.name, title: tool.title },
      }).catch(() => false)
      this.pendingPrompts.set(identity, pending)
      void pending.finally(() => this.pendingPrompts.delete(identity))
    }
    const answer = await pending
    if (answer !== true) {
      if (answer === false) this.declinedWrite.add(identity)
      return false
    }
    // The consent may have changed while the dialog was open.
    if (currentGrantedAt() !== grantedAt) return false
    this.store.setAgentToolWrite(spec.pluginId, spec.packageVersion, grantedAt, workspacePath)
    return true
  }

  /** Decide whether the child may start; asks for consent when `prompt`
   * allows it. The global switch is never turned on from here: off means off. */
  async admit(
    spec: ThirdPartyLaunchSpec,
    workspacePath?: string,
    options: { prompt?: boolean; instanceId?: string } = {},
  ): Promise<ThirdPartyAdmission> {
    // Windows: the AppContainer probe runs in the background; wait for it
    // here rather than refusing a backend that starts during it.
    await this.probe.ready?.()
    this.forgetDroppedAgentTools(spec)
    this.assertAdmissible(spec)
    if (spec.thirdParty.sandboxRequest === 'none') {
      // G8: disclosed, never granted to a third-party package.
      infoMain(`[plugin-backend] ${spec.pluginId} ${spec.packageVersion} asks for backend.sandbox "none"; third-party backends always run in the sandbox`)
    }
    const digest = await this.digestBackend(spec)
    if (!this.consentMatches(spec, digest)) {
      if (options.prompt === false) throw unavailable('the native backend has not been allowed', 'needs-consent')
      await this.requestConsent(spec, digest)
    }
    // Hashing and the consent dialog both wait; check the switches again.
    this.assertAdmissible(spec)
    const sandbox = this.sandboxFor(spec)
    if (!sandbox.available) throw unavailable(sandbox.reason, 'sandbox-unavailable')

    const dataDir = this.dataDirFor(spec.pluginId)
    mkdirSync(join(dataDir, 'tmp'), { recursive: true, mode: 0o700 })
    const canonicalDataDir = realpathSync(dataDir)
    const paths = { ...canonicalSandboxPaths(spec, canonicalDataDir), homeDir: this.options.homeDir ?? homedir() }
    const resolved = resolveBackendSandbox(paths, this.probe)
    if (!resolved.available) throw unavailable(resolved.reason, 'sandbox-unavailable')
    const spawnSandboxed = sandboxedSpawnProcess(resolved, paths, this.options.spawnImpl)
    const identity = sandboxIdentity(paths.packageDir, canonicalDataDir)
    // AppContainer: everything the backend starts is in the helper's job,
    // which cannot be left and dies with the helper, so there is nothing to
    // kill after the exit and no escapee to sweep (and no `ps` to ask).
    const appContainer = resolved.kind === 'appcontainer' ? resolved : null
    const killSandbox = this.options.killSandbox ?? ((rootPid, id) => {
      if (!appContainer) killSandboxProcessesSync(rootPid, id)
    })
    const sweepEscapees = this.options.sweepEscapees ??
      (appContainer ? () => Promise.resolve([]) : killEscapedSandboxProcesses)

    const workspaceRoot = (
      spec.thirdParty.system.includes('fs') || spec.thirdParty.shell === 'allowlist' ||
      spec.thirdParty.system.includes('agents') || spec.thirdParty.system.includes('groupChat')
    ) && workspacePath
      ? canonicalExistingDirectory(workspacePath) ?? undefined
      : undefined
    const instanceId = options.instanceId

    return {
      spawnProcess: (entryFile, options) => {
        const child = spawnSandboxed(entryFile, options)
        if (typeof child.pid === 'number') {
          const rootPid = child.pid
          const report = (violation: ResourceViolation): void => {
            this.lastViolation.set(spec.pluginId, violation)
            console.warn(`[plugin-backend] ${spec.pluginId} exceeded its ${violation} limit and was stopped`)
          }
          // Option C: over a threshold the user is told and decides; the
          // backend keeps running meanwhile (contract 5.2). Pending stdout is
          // read for this view's child only; a preflight has no view.
          const stdoutPendingBytes = this.options.stdoutPendingBytes
          const notify: ResourceNotifyMode = {
            onExceeded: (exceeded) => this.raiseResourceNotice(spec, watch, exceeded),
            ...(stdoutPendingBytes && instanceId !== undefined
              ? { stdoutPending: { bytes: () => stdoutPendingBytes(spec.pluginId, instanceId), threshold: defaultStdoutPendingThreshold() } }
              : {}),
          }
          const watch: BackendResourceWatch = this.options.watchResources
            ? this.options.watchResources(rootPid, canonicalDataDir, report, notify)
            : watchBackendResources(
                rootPid, canonicalDataDir, report, undefined,
                appContainer?.container
                  ? createAppContainerWatchdogDeps(appContainer.command, appContainer.container, rootPid)
                  : undefined,
                identity, notify,
              )
          this.runningWatches.set(watch, spec)
          // Registered before the supervisor's own listener, so the whole
          // sandbox is gone before a stop, idle close or quit completes.
          child.once('exit', () => {
            watch.dispose()
            killSandbox(rootPid, identity)
            this.runningWatches.delete(watch)
            this.dropResourceNotices(watch)
          })
        }
        return child
      },
      bridgeDispatcher: this.packageBridgeDispatcher(spec),
      beforeSpawn: async () => {
        // Processes left over from an earlier launch (or an earlier Host run)
        // that escaped to launchd are removed before a new child starts,
        // without blocking the main thread.
        await sweepEscapees(identity)
        this.assertAdmissible(spec)
        const digest = await this.digestBackend(spec)
        // The switches may have changed while the package was being hashed.
        this.assertAdmissible(spec)
        if (!this.consentMatches(spec, digest)) {
          throw unavailable('the native backend changed since it was allowed', 'needs-consent')
        }
      },
      noteFailure: () => this.noteFailure(spec),
      ...(workspaceRoot ? { workspaceRoot } : {}),
    }
  }

  private async requestConsent(spec: ThirdPartyLaunchSpec, digest: string): Promise<void> {
    // Installing is the consent: every install path discloses the native
    // backend and its shell allowlist before it commits, and records that
    // for the version it installed (installConsent). Everything else is
    // still asked before it runs: a package with an earlier consent that
    // changed since (an update, a rollback, edited files: the install-time
    // disclosure of those does not always show the backend change), one
    // whose consent was taken away (revoked, or forgotten to fail closed),
    // and a version no install dialog showed. 0.2.32: a package installed
    // before 0.2.31 counts like an install consent (the store's
    // migratePreInstallConsent), and its consent says so.
    // 0.2.32: a saved "not now" for this content is not asked again and is
    // never overridden by an install consent; the Settings page's Allow (or a
    // new install dialog) is the way back.
    if (this.declineMatches(spec, digest)) throw unavailable('the user did not allow the native backend', 'needs-consent')
    const record = this.store.record(spec.pluginId)
    if (
      record.consent === undefined &&
      !record.consentRevoked &&
      record.installConsent?.packageVersion === spec.packageVersion
    ) {
      this.recordConsent(spec, digest, record.installConsent.grantedBy, record.installConsent.backendWeb === true)
      return
    }
    const identity = `${spec.pluginId}\n${digest}\n${backendPermissionsKey(spec)}`
    if (this.declinedConsent.has(identity) || !this.options.promptConsent) {
      throw unavailable('the native backend has not been allowed', 'needs-consent')
    }
    // One prompt per identity at a time: concurrent binds share the answer.
    let pending = this.pendingPrompts.get(identity)
    if (!pending) {
      const consent = this.store.record(spec.pluginId).consent
      pending = this.options.promptConsent({
        pluginId: spec.pluginId,
        name: spec.thirdParty.name,
        packageVersion: spec.packageVersion,
        system: [...spec.thirdParty.system],
        ...(spec.thirdParty.shell ? { shell: spec.thirdParty.shell } : {}),
        ...(spec.thirdParty.networkHosts ? { networkHosts: [...spec.thirdParty.networkHosts] } : {}),
        methods: [...spec.approvedMethods],
        agentTools: [...(spec.thirdParty.agentTools ?? [])],
        ...(spec.thirdParty.sandboxRequest ? { sandboxRequest: spec.thirdParty.sandboxRequest } : {}),
        update: consent !== undefined,
      }).then((allowed) => {
        // Only the user's answer is saved, never a dialog that failed or a
        // card nobody answered (null).
        if (allowed === false) this.saveDecline(spec, digest)
        return allowed
      }, () => false)
      this.pendingPrompts.set(identity, pending)
      void pending.finally(() => this.pendingPrompts.delete(identity))
    }
    const answer = await pending
    if (answer !== true) {
      if (answer === false) this.declinedConsent.add(identity)
      throw unavailable('the user did not allow the native backend', 'needs-consent')
    }
    // The 0.2.53 dialog states the web line (nativeBackendConsentText).
    this.recordConsent(spec, digest, undefined, true)
  }

  /** `backendWeb`: the consent was given where Navide disclosed that the
   *  backend can operate signed-in pages (G8); recorded only for a package
   *  that declares `web`. */
  private recordConsent(
    spec: ThirdPartyLaunchSpec,
    digest: string,
    grantedBy?: typeof PRE_INSTALL_CONSENT,
    backendWeb = false,
  ): void {
    if (!this.store.isEnabled()) throw unavailable('third-party native backends are turned off', 'disabled-globally')
    if (!this.consentMatches(spec, digest)) {
      this.store.grantConsent(spec.pluginId, {
        binarySha256: digest,
        permissionsKey: backendPermissionsKey(spec),
        packageVersion: spec.packageVersion,
        ...(grantedBy ? { grantedBy } : {}),
        ...(backendWeb && spec.thirdParty.system.includes('web') ? { backendWeb: true as const } : {}),
      })
      if (grantedBy) {
        console.info(`[plugin-backend] ${spec.pluginId} ${spec.packageVersion} allowed without asking: installed before 0.2.31`)
      }
      this.noteAgentTools(spec)
      this.options.onConsentGranted?.(spec.pluginId)
    }
  }

  /** Bookkeeping only: a failed save keeps the "not now" for this run. */
  private saveDecline(spec: ThirdPartyLaunchSpec, digest: string): void {
    try {
      this.store.declineConsent(spec.pluginId, {
        binarySha256: digest,
        permissionsKey: backendPermissionsKey(spec),
        packageVersion: spec.packageVersion,
      })
    } catch (error) {
      console.warn(`[plugin-backend] decline of ${spec.pluginId} not saved: ${error instanceof Error ? error.message : String(error)}`)
    }
  }

  /** Record when the user first allowed a version of this package that
   * declares agent tools (the DB1 order; unique across packages, so there is
   * never a tie). Bookkeeping only: a failed save never affects admission. */
  private noteAgentTools(spec: ThirdPartyLaunchSpec): void {
    if (!spec.thirdParty.agentTools?.length) return
    try {
      this.store.noteAgentToolsSince(
        spec.pluginId,
        new Date(this.now()),
        spec.thirdParty.agentTools.map((tool) => tool.name),
      )
    } catch {
      // The package then holds no names until its next consent.
    }
  }

  /** A version that declares no tools gives up its place in the DB1 order:
   * declaring tools again later counts from that later consent. */
  private forgetDroppedAgentTools(spec: ThirdPartyLaunchSpec): void {
    if (spec.thirdParty.agentTools?.length) return
    try {
      this.store.clearAgentToolsSince(spec.pluginId)
    } catch {
      // Retried on the next admission or listing.
    }
  }

  /** Whether the user's consent covers this exact tool set. */
  private agentToolsConsented(spec: ThirdPartyLaunchSpec): boolean {
    return this.store.record(spec.pluginId).consent?.permissionsKey === backendPermissionsKey(spec)
  }

  private noteFailure(spec: ThirdPartyLaunchSpec): number | null {
    const delay = noteBackendFailure(this.failures, spec.pluginId, this.now())
    if (delay === null) this.tripped.add(spec.pluginId)
    // Told once when the run of failures reaches the notice count; a quiet
    // crash window starts the count again.
    else if (this.failures.get(spec.pluginId)?.length === BACKEND_CRASH_NOTICE_AFTER) {
      try {
        this.options.onRepeatedCrashes?.({ pluginId: spec.pluginId, name: spec.thirdParty.name })
      } catch {
        // A notice observer must not change the restart.
      }
    }
    return delay
  }

  /** Workspace filesystem bridge for one third-party backend: reads inside the
   * bound workspace; writes only after a per-workspace user grant. With
   * `shell: "allowlist"`, also the Host shell broker at the bound workspace. */
  private packageBridgeDispatcher(spec: ThirdPartyLaunchSpec): BackendBridgeDispatcher {
    return Object.freeze({
      dispatch: async (request: PlansBridgeRequest, context: PlansBridgeContext) => {
        if (context.signal.aborted) throw new PlansBridgeError('USER_CANCELLED')
        if (request.port === 'shell') return this.dispatchShell(spec, request, context)
        if (request.port === 'agents' || request.port === 'agent-message-bodies') {
          return this.dispatchAgents(spec, request, context)
        }
        if (request.port === 'secrets') return this.dispatchSecrets(spec, request, context)
        if (request.port === 'agent-notify') return this.dispatchAgentNotify(spec, request, context)
        if (request.port === 'agent-confirm') return this.dispatchAgentConfirm(spec, request, context)
        if (request.port === 'group-chat') return this.dispatchGroupChat(spec, request, context)
        if (request.port === 'web') {
          if (!spec.thirdParty.system.includes('web')) throw new PlansBridgeError('CAPABILITY_DENIED')
          if (!(await this.ensureWebPort(spec, context))) throw new PlansBridgeError('CAPABILITY_DENIED')
          const web = this.options.webPort?.()
          if (!web) throw new PlansBridgeError('BACKEND_UNAVAILABLE')
          return web.dispatch(request.operation, request.arguments, context, this.webCaller(spec, request, context))
        }
        if (request.port === 'network') return this.dispatchNetwork(spec, request, context)
        if (request.port !== 'filesystem' || !spec.thirdParty.system.includes('fs')) {
          throw new PlansBridgeError('CAPABILITY_DENIED')
        }
        const port = this.options.filesystemPort?.()
        if (!port) throw new PlansBridgeError('BACKEND_UNAVAILABLE')
        const root = context.authorizedPlanRoot
        if (!root) throw new PlansBridgeError('WORKSPACE_SCOPE_VIOLATION')
        if (PACKAGE_FS_WRITE_OPERATIONS.has(request.operation)) {
          if (context.runtime.initiator.kind === 'agent') {
            // An agent writes only inside a call made through a write-risk
            // tool, where the user answered the DB3 question; never prompts.
            if (!this.agentToolWriteAllowed(spec, context.runtime.initiator.id, root)) {
              throw new PlansBridgeError('CAPABILITY_DENIED')
            }
          } else if (!(await this.ensureWorkspaceWrite(spec, root))) throw new PlansBridgeError('CAPABILITY_DENIED')
        } else if (!PACKAGE_FS_READ_OPERATIONS.has(request.operation)) {
          throw new PlansBridgeError('METHOD_NOT_FOUND')
        }
        switch (request.operation) {
          case 'read_file': return port.readFile(request.arguments, context)
          case 'read_range': return port.readRange(request.arguments, context)
          case 'list_dir': return port.listDir(request.arguments, context)
          case 'stat_path': return port.statPath(request.arguments, context)
          case 'write_file': return port.writeFile(request.arguments, context)
          case 'write_part': return port.writePart(request.arguments, context)
          case 'write_commit': return port.writeCommit(request.arguments, context)
          case 'write_abort': return port.writeAbort(request.arguments, context)
          case 'delete': return port.delete(request.arguments, context)
          case 'rename': return port.rename(request.arguments, context)
        }
        throw new PlansBridgeError('METHOD_NOT_FOUND')
      },
    })
  }

  private agentToolWriteAllowed(spec: ThirdPartyLaunchSpec, initiatorId: string, root: string): boolean {
    const call = this.options.agentToolCall?.(initiatorId)
    const consent = this.store.record(spec.pluginId).consent
    return Boolean(
      call &&
      call.pluginId === spec.pluginId &&
      call.risk === 'write' &&
      call.workspaceRoot === root &&
      consent &&
      this.store.allowsAgentToolWrite(spec.pluginId, spec.packageVersion, consent.grantedAt, root),
    )
  }

  private async dispatchShell(
    spec: ThirdPartyLaunchSpec,
    request: PlansBridgeRequest,
    context: PlansBridgeContext,
  ): Promise<JsonValue> {
    if (spec.thirdParty.shell !== 'allowlist') throw new PlansBridgeError('CAPABILITY_DENIED')
    if (request.operation !== 'run') throw new PlansBridgeError('METHOD_NOT_FOUND')
    const args = request.arguments
    if (
      args === null || typeof args !== 'object' || Array.isArray(args) ||
      Object.keys(args).length !== 1 || typeof args.command !== 'string'
    ) {
      throw new PlansBridgeError('INVALID_ARGUMENT', 'shell.run takes exactly { command }')
    }
    if (!context.authorizedPlanRoot) throw new PlansBridgeError('WORKSPACE_SCOPE_VIOLATION')
    if (!isAllowlistedShellCommand(args.command, spec.thirdParty.shellExecutables)) {
      throw new PlansBridgeError('CAPABILITY_DENIED', 'shell executable is not Host-allowlisted or declared')
    }
    if (context.runtime.initiator.kind === 'agent') {
      // Agent calls: only inside an admitted agent-tool call; a read tool
      // runs read-only VCS commands only, anything else needs a write tool
      // with the user's DB3 answer.
      //
      // Not in effect in 0.2.25: the real port below
      // (FrontendPluginManager.thirdPartyShellGrantAllows) serves only a
      // user-initiated call from a live view, so every agent call that gets
      // past these checks is still refused there (CAPABILITY_DENIED). Opening
      // it widens what agents can do, so it needs decisions first: whether
      // agents get shell at all, what a read tool may run, whether DB3
      // covers shell writes, and how the consent dialog discloses it.
      // Contract: plugin-agent-tools-contract.md, after the call checks.
      const call = this.options.agentToolCall?.(context.runtime.initiator.id)
      if (!call || call.pluginId !== spec.pluginId || call.workspaceRoot !== context.authorizedPlanRoot) {
        throw new PlansBridgeError('CAPABILITY_DENIED')
      }
      if (
        !isReadOnlyVcsCommand(args.command) &&
        !this.agentToolWriteAllowed(spec, context.runtime.initiator.id, context.authorizedPlanRoot)
      ) throw new PlansBridgeError('CAPABILITY_DENIED', 'a read tool may run only read-only commands')
    }
    const port = this.options.shellPort?.()
    if (!port) throw new PlansBridgeError('BACKEND_UNAVAILABLE')
    return port.run(args.command, context)
  }

  /** Read-only agent data at the bound workspace. Each port needs its own
   * declared namespace; the supervisor has already applied the agent
   * Execution Policy, and an agent reaches it only inside an admitted
   * agent-tool call of this package at this workspace. */
  private async dispatchAgents(
    spec: ThirdPartyLaunchSpec,
    request: PlansBridgeRequest,
    context: PlansBridgeContext,
  ): Promise<JsonValue> {
    const namespace = request.port === 'agents' ? 'agents' : 'agentMessages'
    if (!spec.thirdParty.system.includes(namespace)) throw new PlansBridgeError('CAPABILITY_DENIED')
    const args = request.arguments
    if (!validateAgentsOperation(request.operation, args)) throw new PlansBridgeError('INVALID_ARGUMENT')
    if (!context.authorizedPlanRoot) throw new PlansBridgeError('WORKSPACE_SCOPE_VIOLATION')
    if (context.runtime.initiator.kind === 'agent') {
      const call = this.options.agentToolCall?.(context.runtime.initiator.id)
      if (!call || call.pluginId !== spec.pluginId || call.workspaceRoot !== context.authorizedPlanRoot) {
        throw new PlansBridgeError('CAPABILITY_DENIED')
      }
    }
    const port = this.options.agentsPort?.()
    if (!port) throw new PlansBridgeError('BACKEND_UNAVAILABLE')
    return port.query(request.operation, args as Record<string, JsonValue>, context)
  }

  /** The package's own group chats at the bound workspace (0.2.59). Like the
   * agents ports: the supervisor has already applied the agent Execution
   * Policy, and an agent reaches it only inside an admitted agent-tool call of
   * this package at this workspace. */
  private async dispatchGroupChat(
    spec: ThirdPartyLaunchSpec,
    request: PlansBridgeRequest,
    context: PlansBridgeContext,
  ): Promise<JsonValue> {
    if (!spec.thirdParty.system.includes('groupChat')) throw new PlansBridgeError('CAPABILITY_DENIED')
    const args = request.arguments
    if (!(GROUP_CHAT_BRIDGE_OPERATIONS as readonly string[]).includes(request.operation)) throw new PlansBridgeError('METHOD_NOT_FOUND')
    if (!validateGroupChatOperation(request.operation, args)) throw new PlansBridgeError('INVALID_ARGUMENT')
    if (!context.authorizedPlanRoot) throw new PlansBridgeError('WORKSPACE_SCOPE_VIOLATION')
    if (context.runtime.initiator.kind === 'agent') {
      const call = this.options.agentToolCall?.(context.runtime.initiator.id)
      if (!call || call.pluginId !== spec.pluginId || call.workspaceRoot !== context.authorizedPlanRoot) {
        throw new PlansBridgeError('CAPABILITY_DENIED')
      }
    }
    const port = this.options.groupChatPort?.()
    if (!port) throw new PlansBridgeError('BACKEND_UNAVAILABLE')
    return port.run(request.operation, args as Record<string, unknown>, context)
  }

  /** The package's own secrets. The supervisor has already applied the agent
   * Execution Policy; an agent reaches them only inside an admitted agent-tool
   * call of this package, and every tool result is redacted against them. */
  private dispatchSecrets(
    spec: ThirdPartyLaunchSpec,
    request: PlansBridgeRequest,
    context: PlansBridgeContext,
  ): Promise<JsonValue> {
    if (!spec.thirdParty.system.includes('secrets')) throw new PlansBridgeError('CAPABILITY_DENIED')
    const operation = request.operation as SecretsOperation
    if (!validateSecretsOperation(operation, request.arguments)) throw new PlansBridgeError('INVALID_ARGUMENT')
    if (context.runtime.initiator.kind === 'agent') {
      const call = this.options.agentToolCall?.(context.runtime.initiator.id)
      if (!call || call.pluginId !== spec.pluginId || call.workspaceRoot !== context.authorizedPlanRoot) {
        throw new PlansBridgeError('CAPABILITY_DENIED')
      }
    }
    const port = this.options.secretsPort?.()
    if (!port) throw new PlansBridgeError('BACKEND_UNAVAILABLE')
    return port.run(operation, request.arguments as Record<string, unknown>, context)
  }

  /** Plan P4: a notification to one agent pane. The supervisor has already
   * applied the agent Execution Policy (the default leaves agentNotify out);
   * an agent reaches it only inside an admitted agent-tool call of this package. */
  private async dispatchAgentNotify(
    spec: ThirdPartyLaunchSpec,
    request: PlansBridgeRequest,
    context: PlansBridgeContext,
  ): Promise<JsonValue> {
    if (!spec.thirdParty.system.includes('agentNotify')) throw new PlansBridgeError('CAPABILITY_DENIED')
    if (!validateAgentNotifyOperation(request.operation, request.arguments)) throw new PlansBridgeError('INVALID_ARGUMENT')
    if (context.runtime.initiator.kind === 'agent') {
      const call = this.options.agentToolCall?.(context.runtime.initiator.id)
      if (!call || call.pluginId !== spec.pluginId || call.workspaceRoot !== context.authorizedPlanRoot) {
        throw new PlansBridgeError('CAPABILITY_DENIED')
      }
    }
    const port = this.options.agentNotifyPort?.()
    if (!port) throw new PlansBridgeError('BACKEND_UNAVAILABLE')
    return port.run(request.operation, request.arguments as Record<string, unknown>, context)
  }

  /** 0.2.59: a confirmation from the user for one batch of actions. Only an
   * admitted agent-tool call of this package opens one, for its own pane;
   * any call of the package reads its own answers. */
  private async dispatchAgentConfirm(
    spec: ThirdPartyLaunchSpec,
    request: PlansBridgeRequest,
    context: PlansBridgeContext,
  ): Promise<JsonValue> {
    if (!spec.thirdParty.system.includes('agentConfirm')) throw new PlansBridgeError('CAPABILITY_DENIED')
    if (!validateAgentConfirmOperation(request.operation, request.arguments)) throw new PlansBridgeError('INVALID_ARGUMENT')
    const initiator = context.runtime.initiator
    let paneId: string | null = null
    if (initiator.kind === 'agent') {
      const call = this.options.agentToolCall?.(initiator.id)
      if (!call || call.pluginId !== spec.pluginId || call.workspaceRoot !== context.authorizedPlanRoot) {
        throw new PlansBridgeError('CAPABILITY_DENIED')
      }
      paneId = initiator.caller?.kind === 'pane' ? initiator.caller.paneId : null
    } else if (request.operation === 'request') {
      // The user is in the plugin's own view: nothing to confirm with them.
      throw new PlansBridgeError('CAPABILITY_DENIED')
    }
    const port = this.options.agentConfirmPort?.()
    if (!port) throw new PlansBridgeError('BACKEND_UNAVAILABLE')
    return port.run(request.operation, request.arguments as Record<string, unknown>, context, {
      pluginId: spec.pluginId,
      name: spec.thirdParty.name,
      paneId,
      workspace: context.authorizedPlanRoot ?? null,
    })
  }

  /** G8: whether the `web` Bridge port is open to this package. The user's
   *  own answer (`webPort`) decides; without one, a consent given where Navide
   *  disclosed it (`consent.backendWeb`, 0.2.53 and later) does. A consent
   *  from before 0.2.53 never covered it, so it is asked once, apart from the
   *  backend consent, on the first web call. Refusing closes the port only: the backend keeps running. */
  webPortAllowed(pluginId: string): boolean | undefined {
    const record = this.store.record(pluginId)
    if (record.webPort) return record.webPort.allowed
    return record.consent?.backendWeb === true ? true : undefined
  }

  private async ensureWebPort(spec: ThirdPartyLaunchSpec, context: PlansBridgeContext): Promise<boolean> {
    const allowed = this.webPortAllowed(spec.pluginId)
    if (allowed !== undefined) return allowed
    if (!this.options.promptWebPort) return false
    const key = `web\n${spec.pluginId}`
    let pending = this.pendingPrompts.get(key)
    if (!pending) {
      pending = this.options.promptWebPort({
        pluginId: spec.pluginId,
        name: spec.thirdParty.name,
        packageVersion: spec.packageVersion,
        upload: spec.thirdParty.system.includes('fs'),
      }).then((answer) => {
        // Only the user's answer is saved, never a dialog that failed or a
        // card nobody answered (null).
        if (answer !== null) this.store.setWebPort(spec.pluginId, answer)
        return answer
      }, () => false)
      this.pendingPrompts.set(key, pending)
      void pending.finally(() => this.pendingPrompts.delete(key))
    }
    return (await pending) === true
  }

  /** G8 M1: the pane a third-party `web` call is made for. Its workspace is
   *  where `DOM.setFileInputFiles` may take files from, so it is the
   *  workspace this binding is bound to and authorized for (the `fs` grant),
   *  never another one, and nothing without `fs`: a package that did not
   *  declare `fs` uploads nothing. The pane id still scopes the agent's views
   *  as for navide.browser. An upload outside those rules is refused here. */
  private webCaller(
    spec: ThirdPartyLaunchSpec,
    request: PlansBridgeRequest,
    context: PlansBridgeContext,
  ): { paneId: string | null; workspace: string | null } | null {
    const initiator = context.runtime.initiator
    const pane = initiator.kind === 'agent' && initiator.caller ? initiator.caller : null
    const root = spec.thirdParty.system.includes('fs') ? context.authorizedPlanRoot ?? null : null
    const args = request.arguments
    const upload = request.operation === 'cdp' && typeof args === 'object' && args !== null && !Array.isArray(args) &&
      args.method === 'DOM.setFileInputFiles'
    if (upload && (!root || !pane || !sameDirectory(pane.workspace, root))) {
      throw new PlansBridgeError('CAPABILITY_DENIED', 'Uploads need fs and the bound workspace.')
    }
    return pane ? { paneId: pane.paneId, workspace: root } : null
  }

  /** G8: the Settings page's switch for the `web` Bridge port. */
  async setWebPort(pluginId: string, allowed: boolean): Promise<void> {
    this.store.setWebPort(pluginId, allowed)
  }

  /** 0.2.53 backend network: the declared hosts, through the Host. Checked at
   * every call: the package declares `permissions.network.backend`, and the
   * user's native-backend consent still covers this exact permission set (so
   * revoking it stops the next request). The supervisor has already refused
   * an agent-initiated call (no Execution Policy namespace covers it yet). */
  private async dispatchNetwork(
    spec: ThirdPartyLaunchSpec,
    request: PlansBridgeRequest,
    context: PlansBridgeContext,
  ): Promise<JsonValue> {
    const hosts = spec.thirdParty.networkHosts
    if (!hosts?.length) throw new PlansBridgeError('CAPABILITY_DENIED')
    if (context.runtime.initiator.kind === 'agent') throw new PlansBridgeError('CAPABILITY_DENIED')
    if (!this.agentToolsConsented(spec)) throw new PlansBridgeError('CAPABILITY_DENIED', 'the native backend is no longer allowed')
    const port = this.options.networkPort?.()
    if (!port) throw new PlansBridgeError('BACKEND_UNAVAILABLE')
    return port.run(
      { pluginId: spec.pluginId, packageVersion: spec.packageVersion, hosts },
      request.operation,
      request.arguments,
      context,
    )
  }

  private async ensureWorkspaceWrite(spec: ThirdPartyLaunchSpec, workspacePath: string): Promise<boolean> {
    if (this.store.allowsWorkspaceWrite(spec.pluginId, workspacePath)) return true
    const identity = `${spec.pluginId}\n${workspacePath}`
    if (this.declinedWrite.has(identity) || !this.options.promptWorkspaceWrite) return false
    let pending = this.pendingPrompts.get(`write\n${identity}`)
    if (!pending) {
      pending = this.options.promptWorkspaceWrite({
        pluginId: spec.pluginId,
        name: spec.thirdParty.name,
        workspacePath,
      }).catch(() => false)
      this.pendingPrompts.set(`write\n${identity}`, pending)
      void pending.finally(() => this.pendingPrompts.delete(`write\n${identity}`))
    }
    const answer = await pending
    if (answer !== true) {
      if (answer === false) this.declinedWrite.add(identity)
      return false
    }
    this.store.setWorkspaceWrite(spec.pluginId, workspacePath, true)
    return true
  }

  async status(spec: ThirdPartyLaunchSpec): Promise<NativeBackendStatusRow> {
    await this.probe.ready?.()
    const record = this.store.record(spec.pluginId)
    let digest: string | null = null
    try {
      digest = await this.digestBackend(spec)
    } catch {
      digest = null
    }
    const matches = digest !== null && this.consentMatches(spec, digest)
    const refusal = this.staticRefusal(spec)
    let status: NativeBackendStatus
    let reason: string | undefined
    if (digest === null) {
      status = 'unavailable'
      reason = 'the backend executable cannot be read'
    } else if (!this.store.isEnabled()) {
      status = 'disabled-globally'
    } else if (refusal) {
      status = refusal.status
      reason = refusal.reason
    } else {
      status = matches ? 'ready' : 'needs-consent'
    }
    const lastViolation = this.lastViolation.get(spec.pluginId)
    const declined = !matches && digest !== null && this.declineMatches(spec, digest)
    const allowedBy = matches
      ? record.consent?.grantedBy
      : !declined && record.consent === undefined && !record.consentRevoked &&
        record.installConsent?.packageVersion === spec.packageVersion
        ? record.installConsent.grantedBy
        : undefined
    return {
      pluginId: spec.pluginId,
      packageVersion: spec.packageVersion,
      name: spec.thirdParty.name,
      status,
      ...(reason ? { reason } : {}),
      changedSinceConsent: record.consent !== undefined && !matches,
      canWriteWorkspace: spec.thirdParty.system.includes('fs'),
      workspaceWrite: record.workspaceWrite ?? [],
      ...(spec.thirdParty.system.includes('web')
        ? { webPort: { allowed: this.webPortAllowed(spec.pluginId) ?? null } }
        : {}),
      ...(lastViolation ? { lastViolation } : {}),
      ...(spec.thirdParty.agentTools?.length
        ? {
            agentTools: spec.thirdParty.agentTools.map((tool) => ({
              name: tool.name,
              title: tool.title,
              description: tool.description,
              risk: tool.risk,
              timeoutMs: tool.timeoutMs,
              method: tool.method,
              inputSchema: tool.inputSchema,
            })),
          }
        : {}),
      ...(spec.thirdParty.shell ? { shell: spec.thirdParty.shell } : {}),
      ...(allowedBy ? { allowedBy } : {}),
      ...(declined ? { declined: true } : {}),
    }
  }

  /** Rows for every listed package, with DB1 name collisions marked in both
   * rows. Only a package whose consent covers its current tool set, that the
   * user has not disabled and that has its consent time recorded holds names;
   * a package that declares tools no longer gives its place up. */
  async statuses(specs: readonly ThirdPartyLaunchSpec[]): Promise<NativeBackendStatusRow[]> {
    for (const spec of specs) this.forgetDroppedAgentTools(spec)
    const rows = await Promise.all(specs.map((spec) => this.status(spec)))
    const claimants = specs.flatMap((spec, index) => {
      const row = rows[index]
      const record = this.store.record(spec.pluginId)
      return row.agentTools && !record.disabled && record.agentToolsSince !== undefined && this.agentToolsConsented(spec)
        ? [{
            pluginId: row.pluginId,
            since: record.agentToolsSince,
            sinceByName: record.agentToolNamesSince,
            names: row.agentTools.map((tool) => tool.name),
          }]
        : []
    })
    const collisions = agentToolNameCollisions(claimants)
    const sharedWith = new Map<string, Map<string, string[]>>()
    for (const [loser, lost] of collisions) {
      for (const { name, heldBy } of lost) {
        const byName = sharedWith.get(heldBy) ?? new Map<string, string[]>()
        byName.set(name, [...(byName.get(name) ?? []), loser].sort())
        sharedWith.set(heldBy, byName)
      }
    }
    return rows.map((row) => {
      const lost = collisions.get(row.pluginId)
      const shared = sharedWith.get(row.pluginId)
      if ((!lost && !shared) || !row.agentTools) return row
      return {
        ...row,
        agentTools: row.agentTools.map((tool) => {
          const collision = lost?.find((entry) => entry.name === tool.name)
          const others = shared?.get(tool.name)
          return {
            ...tool,
            ...(collision ? { collidesWith: collision.heldBy } : {}),
            ...(others ? { sharedWith: others } : {}),
          }
        }),
      }
    })
  }

  /** User consent from the Extensions page (no prompt). */
  async allow(spec: ThirdPartyLaunchSpec): Promise<void> {
    const digest = await this.digestBackend(spec)
    this.store.grantConsent(spec.pluginId, {
      binarySha256: digest,
      permissionsKey: backendPermissionsKey(spec),
      packageVersion: spec.packageVersion,
    })
    this.noteAgentTools(spec)
    this.resetFailures(spec.pluginId)
    this.options.onConsentGranted?.(spec.pluginId)
  }

  /** Each running third-party backend's usage against its thresholds
   *  (contract 5.2); read only. */
  resourceStatus(): Array<BackendResourceStatus & { pluginId: string; name: string; packageVersion: string }> {
    const out: Array<BackendResourceStatus & { pluginId: string; name: string; packageVersion: string }> = []
    for (const [watch, spec] of this.runningWatches) {
      const status = watch.status?.()
      if (!status) continue
      out.push({ pluginId: spec.pluginId, name: spec.thirdParty.name, packageVersion: spec.packageVersion, ...status })
    }
    return out
  }

  /** Unanswered resource notices, oldest first. */
  resourceNotices(): BackendResourceNotice[] {
    return [...this.resourceNoticeMap.values()].map((entry) => ({ ...entry.notice }))
  }

  /** The user's answer to one notice: `terminate` runs the stop that used to
   *  happen on its own; `continue` raises that item's notice level (contract
   *  5.2). False for an unknown or already answered notice. */
  async answerResourceNotice(id: string, choice: 'terminate' | 'continue'): Promise<boolean> {
    const entry = this.resourceNoticeMap.get(id)
    if (!entry) return false
    this.resourceNoticeMap.delete(id)
    this.noticesChanged()
    this.recordResourceDecision(entry.notice, choice)
    if (choice === 'terminate') await entry.watch.terminate(entry.notice.item)
    else entry.watch.keepRunning(entry.notice.item)
    return true
  }

  private raiseResourceNotice(spec: ThirdPartyLaunchSpec, watch: BackendResourceWatch, exceeded: ResourceExceeded): void {
    const notice: BackendResourceNotice = {
      id: randomUUID(),
      pluginId: spec.pluginId,
      name: spec.thirdParty.name,
      packageVersion: spec.packageVersion,
      item: exceeded.item,
      usage: exceeded.usage,
      threshold: exceeded.threshold,
      at: (this.options.now ?? Date.now)(),
    }
    this.resourceNoticeMap.set(notice.id, { notice, watch })
    this.recordResourceDecision(notice, 'notified')
    this.noticesChanged()
  }

  /** Tell the window the list changed; a failing hook is logged and never
   *  holds up an answer or a later notice (review LOW3 on #386). */
  private noticesChanged(): void {
    try {
      this.options.onResourceNoticesChanged?.()
    } catch (error) {
      console.warn('[plugin-backend] resource notice change hook failed', error)
    }
  }

  /** A backend that exited has nothing left to decide about. */
  private dropResourceNotices(watch: BackendResourceWatch): void {
    let dropped = false
    for (const [id, entry] of this.resourceNoticeMap) {
      if (entry.watch !== watch) continue
      this.resourceNoticeMap.delete(id)
      dropped = true
    }
    if (dropped) this.noticesChanged()
  }

  private recordResourceDecision(notice: BackendResourceNotice, decision: PluginResourceDecision): void {
    try {
      this.options.recordResourceDecision?.({
        plugin_id: notice.pluginId,
        plugin_version: notice.packageVersion,
        item: notice.item,
        usage: notice.usage,
        threshold: notice.threshold,
        decision,
        at: (this.options.now ?? Date.now)(),
      })
    } catch (error) {
      console.warn(`[plugin-backend] resource decision for ${notice.pluginId} not recorded: ${error instanceof Error ? error.message : String(error)}`)
    }
  }

  resetFailures(pluginId: string): void {
    this.failures.delete(pluginId)
    this.tripped.delete(pluginId)
    this.lastViolation.delete(pluginId)
    for (const identity of [...this.declinedConsent]) {
      if (identity.startsWith(`${pluginId}\n`)) this.declinedConsent.delete(identity)
    }
  }

  /** Global kill switch. Turning it off stops every third-party child. */
  async setEnabled(enabled: boolean): Promise<void> {
    if (enabled) {
      this.store.setEnabled(true)
      return
    }
    // Fail closed: the store applies "off" in memory before saving, and the
    // children stop even when the save throws (the error still reaches the UI).
    let failure: unknown
    try {
      this.store.setEnabled(false)
      failure = undefined
    } catch (error) {
      failure = error
    } finally {
      await this.options.stopBackends?.(null)
    }
    if (failure === undefined) return
    // #642 review L2: an unsaved "off" reads as on again after a restart, so
    // the save is retried a few times before the error reaches the UI (which
    // then keeps saying so, through the store's offUnsaved()).
    for (const delay of this.options.offSaveRetryDelaysMs ?? [250, 1000, 2000]) {
      await new Promise((done) => setTimeout(done, delay))
      if (this.store.isEnabled()) return
      try {
        this.store.setEnabled(false)
        return
      } catch (error) {
        failure = error
      }
    }
    throw failure
  }

  /** Per-plugin kill switch; fails closed like the global one. */
  async setDisabled(pluginId: string, disabled: boolean): Promise<void> {
    if (!disabled) {
      this.store.setDisabled(pluginId, false)
      this.resetFailures(pluginId)
      return
    }
    try {
      this.store.setDisabled(pluginId, true)
    } finally {
      await this.options.stopBackends?.(pluginId)
    }
  }

  async setWorkspaceWrite(pluginId: string, workspacePath: string, allowed: boolean): Promise<void> {
    this.store.setWorkspaceWrite(pluginId, workspacePath, allowed)
    if (!allowed) this.declinedWrite.delete(`${pluginId}\n${workspacePath}`)
  }

  /** Install-time health check: exactly the admission a real spawn needs -
   * switch, not disabled, breaker, sandbox, and consent for THIS content and
   * permission set - without ever prompting, and under the same watchdog and
   * cleanup. Null means the candidate is only staged, never executed. */
  async preflightAdmission(spec: ThirdPartyLaunchSpec): Promise<ThirdPartyAdmission | null> {
    try {
      return await this.admit(spec, undefined, { prompt: false })
    } catch {
      return null
    }
  }
}

/** Whether a pane's workspace and the bound root are the same existing
 *  directory once both are resolved (G8 M1). */
function sameDirectory(path: string | null, root: string): boolean {
  if (!path) return false
  try {
    const canonical = canonicalExistingDirectory(path)
    return canonical !== null && canonical === canonicalExistingDirectory(root)
  } catch {
    return false
  }
}
