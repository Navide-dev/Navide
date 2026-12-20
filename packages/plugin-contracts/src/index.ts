import manifestV2Schema from './schemas/plugin-manifest-v2.schema.json' with { type: 'json' }
import capabilitiesV1 from './schemas/capabilities-v1.json' with { type: 'json' }
import executionPolicyV1Schema from './schemas/execution-policy-v1.schema.json' with { type: 'json' }
import { canonicalHtmlPath, canonicalPackagePath } from './archive.js'
import type { EditorFilesystemParams, EditorFilesystemResults } from './editorFilesystem.js'
import type { EditorAiParams, EditorAiResults, EditorAiEvents } from './editorAi.js'
import type { AiTerminalParams, AiTerminalResults } from './aiTerminal.js'
import type { EditorNativeParams, EditorNativeResults, EditorNativeEvents } from './editorNative.js'
import type { GitCapabilityParams, GitCapabilityResults } from './gitCapabilities.js'
import type { GitAccountParams, GitAccountResults, GitCredentialEvents } from './gitAccounts.js'
import type { IssueParams, IssueResults } from './issues.js'
import { AGENTS_EVENTS, type AgentsEventAddress, type AgentsEventPayloads, type AgentsParams, type AgentsResults } from './agents.js'
import type { PluginsParams, PluginsResults } from './plugins.js'
import type { WebEventPayloads, WebParams, WebResults } from './web.js'
import type { SecretsParams, SecretsResults } from './secrets.js'
import type { AgentNotifyParams, AgentNotifyResults } from './agentNotify.js'
import type { AgentConfirmParams, AgentConfirmResults } from './agentConfirm.js'
import type { AiCliAgentParams, AiCliAgentResults } from './aiCliAgents.js'
import { GROUP_CHAT_EVENTS, type GroupChatEventAddress, type GroupChatEventPayloads, type GroupChatParams, type GroupChatResults } from './groupChat.js'
import type { EditorPreferenceParams, EditorPreferenceResults, EditorPreferenceEvents } from './editorPreferences.js'
import type { FilePickerRequest } from './filePicker.js'
import { parseChannelAdapters, type PluginChannelAdapter } from './channelAdapters.js'
export { validFilePickerRequest } from './filePicker.js'
export type { FilePickerRequest, FilePickerSearch, FilePickerTarget } from './filePicker.js'

export * from './archive.js'
export * from './aiTerminal.js'
export type { FileSearchOptions, EditorFilesystemParams, EditorFilesystemResults } from './editorFilesystem.js'
export type { EditorAiParams, EditorAiResults, EditorAiEvents, EditorReviewResult } from './editorAi.js'
export type { EditorNativeParams, EditorNativeResults, EditorNativeEvents, EditorFileSelection } from './editorNative.js'
export * from './gitCapabilities.js'
export * from './issues.js'
export * from './agents.js'
export * from './plugins.js'
export * from './web.js'
export * from './secrets.js'
export * from './agentNotify.js'
export * from './agentConfirm.js'
export * from './aiCliAgents.js'
export * from './groupChat.js'
export * from './channelAdapters.js'
export * from './editorPreferences.js'
export * from './staticScan.js'
export { agentToolViewId, AGENT_TOOL_VIEW_METHOD_PREFIX, deriveAgentToolPrefix, validateAgentTools } from './agentToolsValidation.js'
export type { AgentToolErrorCode, AgentToolValidationError } from './agentToolsValidation.js'
export type { GitAccountParams, GitAccountResults, GitAccountSummary } from './gitAccounts.js'

export type JsonPrimitive = string | number | boolean | null
export type JsonValue = JsonPrimitive | JsonValue[] | { [key: string]: JsonValue }
export type StoragePartitionScope = 'plugin' | 'workspace'
export type StorageGetResult =
  | { found: true; value: JsonValue }
  | { found: false; value: null }

export const V2_VIEW_LOCATIONS = ['top', 'bottom', 'right', 'left', 'main', 'window', 'detail'] as const
export const V2_RECEIVER_LOCATIONS = ['left', 'detail'] as const
export const V2_SYSTEM_NAMESPACES = ['fs', 'ui', 'aiCli', 'web', 'agents', 'agentMessages', 'secrets', 'agentNotify', 'gitAccounts', 'share', 'agentConfirm', 'groupChat'] as const
export const V2_SHELL_MODES = ['allowlist', 'full'] as const
/** Every Host event `permissions.agents.events` may declare. */
export const HOST_EVENTS = [...AGENTS_EVENTS, ...GROUP_CHAT_EVENTS] as const
export type HostEventAddress = AgentsEventAddress | GroupChatEventAddress
/** Most executables one package may declare in `permissions.shell.executables`. */
export const MAX_SHELL_EXECUTABLES = 32
/** One declared executable: a bare lowercase name as it is spelled on PATH
 *  (`npm`, `python3.12`), never a path or a shell word. */
export const V2_SHELL_EXECUTABLE = /^[a-z0-9][a-z0-9._+-]{0,63}$/
/** A declared name may not be a Host-family executable (those have their own
 *  policy and are always admitted) nor spell one through a Windows extension
 *  (`git.exe`, `gh.cmd`): the broker and the backend admit bare names only,
 *  and a suffixed spelling would reach the Git family's binary without its
 *  subcommand policy. Checked after the spelling rule. */
export function shellExecutableRefusal(name: string): string | null {
  const suffix = /\.(exe|cmd|bat|com|ps1)$/.exec(name)
  if (suffix) return `a declared executable is a bare name: ${JSON.stringify(name)} must not carry the ${suffix[0]} extension`
  if (HOST_SHELL_FAMILY.includes(name)) return `${JSON.stringify(name)} is always available to a shell: "allowlist" package and cannot be declared`
  return null
}
const HOST_SHELL_FAMILY: readonly string[] = ['git', 'gh', 'glab']
/** Executables that run any program handed to them (shells, interpreters,
 *  package runners, privilege wrappers). Disclosure only: a package may
 *  declare them; the card then says "can run any program" (TA-2, highest). */
export const SHELL_ANY_PROGRAM_EXECUTABLES: readonly string[] = [
  'sh', 'bash', 'zsh', 'fish', 'dash', 'ksh', 'pwsh', 'powershell', 'cmd',
  'node', 'deno', 'bun', 'python', 'python3', 'ruby', 'perl', 'php', 'lua', 'osascript',
  'npx', 'pnpm', 'npm', 'yarn', 'pip', 'pipx', 'uv', 'uvx', 'cargo', 'go', 'make', 'cmake', 'gradle', 'mvn',
  'docker', 'podman', 'kubectl', 'nix', 'brew', 'apt', 'winget', 'choco',
  'sudo', 'doas', 'su', 'runas',
  'env', 'xargs', 'nohup', 'timeout', 'nice', 'find', 'awk', 'ssh', 'busybox', 'setsid',
]
/** Most hosts one package may declare in `permissions.network.hosts`. */
export const MAX_NETWORK_HOSTS = 32
/** One declared network host: lowercase DNS labels, at most one leading `*.`
 *  wildcard standing for one label; no scheme, port, path or user info. */
export const V2_NETWORK_HOST = /^(?:\*\.)?[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$/
/** Most members one Extension Pack may list. */
export const MAX_EXTENSION_PACK_MEMBERS = 20
export const EXECUTION_POLICY_SCHEMA_VERSION = 1 as const
export const EXECUTION_POLICY_MODES = ['full', 'allowlist', 'denylist'] as const

export type PluginSystemNamespace = (typeof V2_SYSTEM_NAMESPACES)[number]
export type PluginShellMode = (typeof V2_SHELL_MODES)[number]
export type ExecutionPolicyMode = (typeof EXECUTION_POLICY_MODES)[number]

export interface ExecutionPolicy {
  schemaVersion: typeof EXECUTION_POLICY_SCHEMA_VERSION
  mode: ExecutionPolicyMode
  system: PluginSystemNamespace[]
  shell: string[]
}

export const V2_FS_SCOPE_ROOTS = ['workspace', 'repository'] as const
export type PluginFsScopeRoot = (typeof V2_FS_SCOPE_ROOTS)[number]

/** Path patterns a package declares it reads or writes, relative to `root`
 *  (`workspace` by default; `repository` is the nearest enclosing Git root).
 *  `*` matches within one segment and `**` matches zero or more segments; a
 *  pattern covers only the paths it matches. A disclosure for the user: the
 *  Host grants and enforces nothing from it. */
export type PluginManifestV2FsScopes = {
  root?: PluginFsScopeRoot
  read?: string[]
  write?: string[]
}

export type PluginManifestV2Scopes = {
  fs: PluginManifestV2FsScopes
}

/** Hosts the package's views may connect to (fetch, XHR, WebSocket, EventSource).
 *  Enforced by the plugin frame's `connect-src`; a request to any other host
 *  is refused by the frame. The backend sandbox is not affected. */
export type PluginManifestV2Network = {
  hosts: string[]
  /** The native backend may reach the same hosts through the Host's `network`
   *  bridge port (API 1.5.0 / Navide 0.2.53+). Only `true`; omit it for none. */
  backend?: true
}

export type PluginManifestV2Permissions = {
  system?: PluginSystemNamespace[]
  /** The shell mode. The manifest may spell `allowlist` as
   *  `{ "mode": "allowlist", "executables": [...] }`; the parser keeps the
   *  mode here and the declared names in `shellExecutables`. */
  shell?: PluginShellMode
  /** Executables a `shell: "allowlist"` package declares beyond the Host's
   *  `git`, `gh`, `glab` (C2): bare names, enforced by the broker, each
   *  disclosed; names that run any program are disclosed as highest risk. */
  shellExecutables?: string[]
  /** Optional declared resource scopes; disclosure only, never a grant. */
  scopes?: PluginManifestV2Scopes
  /** Optional declared network hosts; enforced on views, disclosed everywhere. */
  network?: PluginManifestV2Network
  /** Host events declared one by one: `agents.*` need `agents` in `system`,
   *  `groupChat.*` need `groupChat`. */
  agents?: { events: HostEventAddress[] }
  /** Ids of the installed plugins whose `contributes.api` this one calls. */
  plugins?: string[]
}

/** One backend method other plugins may call (`plugins.call`); it must also be
 *  listed in `backend.methods`. */
export type PluginManifestV2ApiMethod = {
  method: string
  description: string
}

/** One setting the Host renders in Settings → Navide Plugins. Its value is kept
 *  in the plugin's own storage (scope `plugin`) under `settings.<key>`; until
 *  the user changes it the plugin reads `default` itself. */
export type PluginManifestV2Setting = {
  key: string
  title: string
  description?: string
  type: 'boolean' | 'string' | 'number' | 'enum'
  default: boolean | string | number
  /** enum only: the allowed values, default among them. */
  options?: string[]
  /** number only. */
  minimum?: number
  maximum?: number
  /** string only (default 1024). */
  maxLength?: number
}

/** A status bar item that runs `command` (one of this plugin's commands). */
export type PluginManifestV2StatusBarItem = { command: string; text: string; tooltip?: string }
/** An entry in a pane's context menu; the command gets `{ paneId }`. */
export type PluginManifestV2PaneAction = { command: string; title: string }
/** An entry in the Explorer's context menu; the command gets `{ path }`. */
export type PluginManifestV2ExplorerMenuItem = {
  command: string
  title: string
  when?: 'file' | 'directory' | 'any'
}

/** A deterministic pipeline step this plugin contributes. The Host calls
 *  `method` (also listed in `backend.methods`) with `{ input: string }`, the
 *  node's expanded input, and the JSON it returns becomes the node's output,
 *  treated as external content. No backend (Windows) means the node is
 *  unavailable there and fails at once. */
export type PluginManifestV2PipelineNode = {
  /** Unique within the plugin; what a pipeline graph's plugin node names. */
  id: string
  title: string
  description?: string
  method: string
  /** 1000..600000; the Host's backend call default when absent. */
  timeoutMs?: number
  /** n8n node types (e.g. `n8n-nodes-base.httpRequest`) this node can stand in
   *  for when a workflow is imported. */
  n8nTypes?: string[]
}

export type PluginManifestV2Receiver = {
  protocolVersion: 1
  locations: (typeof V2_RECEIVER_LOCATIONS)[number][]
  editorTargets?: { protocolVersion: 1 }
  closeGuard?: { protocolVersion: 1 }
}

export type PluginManifestV2CommandRun = { view: string; target?: Record<string, string> } | { method: string }

export type PluginManifestV2Command = {
  /** `<plugin id>.<name>`. The schema cannot express the prefix; the parser does. */
  id: string
  title: string
  run: PluginManifestV2CommandRun
  /** Shown as a suggestion in Settings; never bound without the user's click. */
  suggestedKey?: string
}

export type PluginManifestV2View = {
  id: string
  kind: 'custom'
  location: (typeof V2_VIEW_LOCATIONS)[number]
  title: string
  icon?: string
  entry: string
  detailView?: string
  targetSchema?: string
  receives?: PluginManifestV2Receiver
  /** 0.2.40: the Host may open this view hidden to answer its agent tools
   *  while it is not open (opt-in; a window or detail view cannot). */
  headless?: boolean
  /** 0.2.53: a left view asks for a sidebar tab of its own. Pinned tabs sort
   *  by `order` among plugin tabs only; every plugin tab stays after the
   *  Host's own tabs. */
  sidebar?: PluginManifestV2ViewSidebar
  /** 0.2.53: a window view says whether the titlebar offers a button for it. */
  launcher?: PluginManifestV2ViewLauncher
}

export type PluginManifestV2ViewSidebar = {
  pinned?: boolean
  order?: number
}

export type PluginManifestV2ViewLauncher = {
  titlebar?: boolean
}

export type PluginManifestV2 = {
  schemaVersion: 2
  apiVersion: string
  id: string
  name: string
  version: string
  publisher: string
  engines?: { navide: string }
  permissions: PluginManifestV2Permissions
  marketplace: {
    description: string
    license: string
    repository?: string
    homepage?: string
    categories?: string[]
    icon?: string
  }
  contributes?: {
    views: PluginManifestV2View[]
    commands?: PluginManifestV2Command[]
    agentTools?: PluginManifestV2ViewAgentTool[]
    api?: PluginManifestV2ApiMethod[]
    pipelineNodes?: PluginManifestV2PipelineNode[]
    /** Settings the Host shows as a form; values live in the plugin's storage. */
    settings?: PluginManifestV2Setting[]
    /** Batch 4 view slots: one of this plugin's own commands on a Host surface. */
    statusBar?: PluginManifestV2StatusBarItem[]
    paneActions?: PluginManifestV2PaneAction[]
    explorerMenu?: PluginManifestV2ExplorerMenuItem[]
  }
  backend?: {
    entry: string
    protocolVersion: 1
    activation: 'startup'
    /** Package-local methods the Host may forward to this backend. */
    methods?: string[]
    /** Package-local events this backend may publish. */
    events?: string[]
    /** Tools an agent may call through the core navide MCP server once the
     *  user consents. This parser applies what the manifest schema expresses;
     *  the rules it cannot (name prefix derived from the id, reserved names,
     *  method listed in `methods`, unique names, integers only in
     *  `inputSchema`, the 1 MiB cap) are applied by the Host and the Registry
     *  (docs/en-US/plugin-agent-tools-contract.md section 2). */
    agentTools?: PluginManifestV2AgentTool[]
    /** First-party handoff only: Plans duties this backend performs itself,
     *  so core stops doing them. Core honours it only for a running
     *  `navide.plans` package from the Official Registry or the App bundle;
     *  any other package may declare it and nothing changes. Grants nothing,
     *  so it is not part of the consent digest. */
    provides?: PluginManifestV2BackendDuty[]
    /** API 1.5.0 / Navide 0.2.53+: `"none"` asks to run the backend outside
     *  the OS sandbox. Navide grants it only to a `navide.*` package from the
     *  Official Registry or the App bundle (which need not declare it); any
     *  other package may declare it, is disclosed prominently that it asked,
     *  and runs in the sandbox as before. Grants nothing to such a package, so
     *  it is not part of the consent digest. */
    sandbox?: PluginManifestV2BackendSandbox
    /** API 1.5.0 / Navide 0.2.53+: chat platforms this backend speaks for
     *  Navide's chat channels (see channelAdapters.ts). */
    channelAdapters?: PluginChannelAdapter[]
  }
  /** 0.2.53: plain text for AI agents, appended to the Navide MCP server
   *  instructions after the core text, under a label naming this plugin, while
   *  it is enabled. Disclosed on the install card. */
  agentInstructions?: string
  /** Extension Pack members (package ids). A pack carries no runtime surface
   *  and no permissions of its own: every member is installed, verified and
   *  confirmed on its own. */
  extensionPack?: string[]
  /** Legacy fields are intentionally unavailable on a v2 manifest. */
  requires?: never
  entry?: never
}

/** One `backend.agentTools` entry (contract section 2.1). */
export type PluginManifestV2AgentTool = {
  name: string
  method: string
  risk: 'read' | 'write'
  title: string
  description: string
  inputSchema: Record<string, unknown>
  timeoutMs?: number
}

/** One `contributes.agentTools` entry (contract section 2.9): served by a declared view instead of a backend method. */
export type PluginManifestV2ViewAgentTool = Omit<PluginManifestV2AgentTool, 'method'> & { view: string }

export type PluginContractErrorCode =
  | 'INVALID_JSON'
  | 'INVALID_MANIFEST'
  | 'INVALID_EXECUTION_POLICY'
  | 'INVALID_PACKAGE'

export class PluginContractError extends Error {
  constructor(
    message: string,
    readonly code: PluginContractErrorCode = 'INVALID_MANIFEST'
  ) {
    super(message)
    this.name = 'PluginContractError'
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function fail(message: string, code: PluginContractErrorCode = 'INVALID_MANIFEST'): never {
  throw new PluginContractError(message, code)
}

function assertObject(value: unknown, label: string): Record<string, unknown> {
  if (!isRecord(value)) fail(`${label} must be a JSON object`)
  return value
}

function assertOnlyKeys(
  value: Record<string, unknown>,
  allowed: readonly string[],
  label: string
): void {
  const allowedKeys = new Set(allowed)
  for (const key of Object.keys(value)) {
    if (!allowedKeys.has(key)) fail(`${label} has unknown field '${key}'`)
  }
}

function required(value: Record<string, unknown>, key: string, label: string): unknown {
  if (!Object.prototype.hasOwnProperty.call(value, key)) {
    fail(`${label} is missing required field '${key}'`)
  }
  return value[key]
}

function stringValue(value: unknown, label: string, minLength = 0, maxLength?: number): string {
  if (typeof value !== 'string') fail(`${label} must be a string`)
  const length = Array.from(value).length
  if (length < minLength) fail(`${label} must be a string with at least ${minLength} character(s)`)
  if (maxLength !== undefined && length > maxLength) {
    fail(`${label} must be a string with at most ${maxLength} character(s)`)
  }
  return value
}

function displayText(value: unknown, label: string, maxLength = 80): string {
  const text = stringValue(value, label, 1, maxLength)
  if (/\r|\n|[<>]/.test(text)) fail(`${label} contains unsafe characters`)
  return text
}

function uniqueStringArray(
  value: unknown,
  label: string,
  minItems: number,
  maxItems: number
): string[] {
  if (!Array.isArray(value) || value.length < minItems || value.length > maxItems) {
    fail(`${label} must contain ${minItems}-${maxItems} item(s)`)
  }
  const result = value.map((item, index) => stringValue(item, `${label}[${index}]`))
  if (new Set(result).size !== result.length) fail(`${label} must not contain duplicate items`)
  return result
}

function requiredUniqueStringArray(value: unknown, label: string): string[] {
  if (!Array.isArray(value)) fail(`${label} must be an array`, 'INVALID_EXECUTION_POLICY')
  const result = value.map((item, index) => {
    if (typeof item !== 'string') {
      fail(`${label}[${index}] must be a string`, 'INVALID_EXECUTION_POLICY')
    }
    return item
  })
  if (new Set(result).size !== result.length) {
    fail(`${label} must not contain duplicate items`, 'INVALID_EXECUTION_POLICY')
  }
  return result
}

const EXECUTION_POLICY_SHELL_ENTRY = /^[A-Za-z0-9][A-Za-z0-9._+-]*$/

/** Return the stable lowercase spelling used for persisted shell names. */
export function canonicalizeExecutionPolicyShellName(value: unknown): string {
  if (typeof value !== 'string') {
    fail('execution policy.shell entry must be a string', 'INVALID_EXECUTION_POLICY')
  }
  if (!EXECUTION_POLICY_SHELL_ENTRY.test(value)) {
    fail(
      `execution policy.shell contains an unsafe executable spelling '${value}'`,
      'INVALID_EXECUTION_POLICY'
    )
  }
  return value.replace(/[A-Z]/g, (character) => character.toLowerCase())
}

/** Parse and validate the global, agent-oriented Execution Policy contract. */
export function parseExecutionPolicy(raw: unknown): ExecutionPolicy {
  if (!isRecord(raw)) fail('execution policy must be a JSON object', 'INVALID_EXECUTION_POLICY')
  const policy = raw
  const policyKeys = ['schemaVersion', 'mode', 'system', 'shell'] as const
  for (const key of Object.keys(policy)) {
    if (!policyKeys.includes(key as (typeof policyKeys)[number])) {
      fail(`execution policy has unknown field '${key}'`, 'INVALID_EXECUTION_POLICY')
    }
  }
  for (const key of policyKeys) {
    if (!Object.prototype.hasOwnProperty.call(policy, key)) {
      fail(`execution policy is missing required field '${key}'`, 'INVALID_EXECUTION_POLICY')
    }
  }
  if (policy.schemaVersion !== EXECUTION_POLICY_SCHEMA_VERSION) {
    fail(
      `execution policy schemaVersion must be ${EXECUTION_POLICY_SCHEMA_VERSION}`,
      'INVALID_EXECUTION_POLICY'
    )
  }
  if (!EXECUTION_POLICY_MODES.includes(policy.mode as ExecutionPolicyMode)) {
    fail('execution policy mode is invalid', 'INVALID_EXECUTION_POLICY')
  }

  const system = requiredUniqueStringArray(policy.system, 'execution policy.system')
  if (system.some((item) => !V2_SYSTEM_NAMESPACES.includes(item as PluginSystemNamespace))) {
    fail('execution policy.system contains an unknown namespace', 'INVALID_EXECUTION_POLICY')
  }

  if (!Array.isArray(policy.shell)) {
    fail('execution policy.shell must be an array', 'INVALID_EXECUTION_POLICY')
  }
  const shell = policy.shell.map((item, index) => {
    if (typeof item !== 'string') {
      fail(`execution policy.shell[${index}] must be a string`, 'INVALID_EXECUTION_POLICY')
    }
    return canonicalizeExecutionPolicyShellName(item)
  })
  if (new Set(shell).size !== shell.length) {
    fail('execution policy.shell must not contain duplicate items', 'INVALID_EXECUTION_POLICY')
  }

  const mode = policy.mode as ExecutionPolicyMode
  if (mode === 'full' && (system.length > 0 || shell.length > 0)) {
    fail('execution policy full mode must have empty system and shell arrays', 'INVALID_EXECUTION_POLICY')
  }

  return {
    schemaVersion: EXECUTION_POLICY_SCHEMA_VERSION,
    mode,
    system: system as PluginSystemNamespace[],
    shell,
  }
}

/** True when a policy grants unrestricted authority, whichever mode expresses
 * it.
 *
 * The judgement is about what a policy *grants*, never about how many entries
 * it lists. `full` grants everything and says so. An `allowlist` can only ever
 * name what it permits, so its grant is bounded by construction and is never
 * high risk — naming every namespace and every Host executable is still a
 * bounded grant, which is why the Host default policy needs no confirmation.
 *
 * A `denylist` is allow-by-default, and this contract cannot bound what
 * "everything except these" grants: `shell` entries are drawn from an open
 * vocabulary (any executable name that is not listed is permitted, including
 * every name the author never thought of, and entries need not name a binary
 * that exists), and the set of enforcement points is Host-defined. Listing a
 * few entries therefore does not demonstrably narrow the grant — a denylist of
 * `{ system: ['aiCli'], shell: ['zzz-not-a-binary'] }` still hands an agent two
 * system namespaces and every executable — so every denylist is high risk,
 * whatever its arrays contain. Counting empty arrays, as this used to, measured
 * the spelling of the policy instead of its authority. */
export function isHighRiskExecutionPolicy(policy: ExecutionPolicy): boolean {
  if (policy.mode === 'full') return true
  return policy.mode === 'denylist'
}

function safePath(value: unknown, label: string): string {
  const path = stringValue(value, label, 1)
  if (canonicalPackagePath(path) === null) {
    fail(`${label} is not a safe package-relative path`)
  }
  return path
}

function htmlPath(value: unknown, label: string): string {
  const path = safePath(value, label)
  if (canonicalHtmlPath(path) === null) {
    fail(`${label} is not a safe package-relative HTML path`)
  }
  return path
}

function httpsUri(value: unknown, label: string): string {
  const uri = stringValue(value, label, 1, 2048)
  if (!/^https:\/\/[^\s]+$/.test(uri)) fail(`${label} must be an https URL`)
  return uri
}

const SEMVER = /^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-((?:0|[1-9][0-9]*|[0-9A-Za-z-]*[A-Za-z-][0-9A-Za-z-]*)(?:\.(?:0|[1-9][0-9]*|[0-9A-Za-z-]*[A-Za-z-][0-9A-Za-z-]*))*))?(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$/
const VERSION_RANGE = /^[~^]?[0-9]+\.[0-9]+\.[0-9]+$/
const PLUGIN_ID = /^[a-z0-9][a-z0-9-]*(\.[a-z0-9][a-z0-9-]*)+$/
const PUBLISHER = /^[a-z0-9][a-z0-9-]*$/
const VIEW_ID = /^[a-z][a-z0-9-]*$/
const VIEW_ID_RULE = 'a view id is a lower-case letter followed by a-z, 0-9 and -'
const LICENSE = /^[A-Za-z0-9][A-Za-z0-9.()+ -]*$/
const SCRIPT_EXTENSIONS = new Set([
  '.py',
  '.pyw',
  '.js',
  '.mjs',
  '.cjs',
  '.ts',
  '.tsx',
  '.sh',
  '.bash',
  '.zsh',
  '.fish',
  '.ps1',
  '.cmd',
  '.bat',
])

/** Return whether a value is a canonical Manifest v2 package id. */
export function isValidManifestV2PluginId(value: unknown): value is string {
  return typeof value === 'string' && PLUGIN_ID.test(value)
}

type ParsedSemver = {
  core: [string, string, string]
  prerelease: string[]
}

function parseSemver(value: string): ParsedSemver | null {
  const match = SEMVER.exec(value)
  if (!match) return null
  return {
    core: [match[1], match[2], match[3]],
    prerelease: match[4] ? match[4].split('.') : [],
  }
}

function compareNumericIdentifiers(left: string, right: string): number {
  if (left.length !== right.length) return left.length < right.length ? -1 : 1
  if (left === right) return 0
  return left < right ? -1 : 1
}

/** Compare SemVer 2.0.0 precedence; build metadata is intentionally ignored. */
export function compareSemver(left: string, right: string): number | null {
  const a = parseSemver(left)
  const b = parseSemver(right)
  if (!a || !b) return null

  for (let index = 0; index < a.core.length; index += 1) {
    const result = compareNumericIdentifiers(a.core[index], b.core[index])
    if (result !== 0) return result
  }
  if (a.prerelease.length === 0 || b.prerelease.length === 0) {
    if (a.prerelease.length === b.prerelease.length) return 0
    return a.prerelease.length === 0 ? 1 : -1
  }
  for (let index = 0; index < Math.max(a.prerelease.length, b.prerelease.length); index += 1) {
    const leftIdentifier = a.prerelease[index]
    const rightIdentifier = b.prerelease[index]
    if (leftIdentifier === undefined || rightIdentifier === undefined) {
      return leftIdentifier === undefined ? -1 : 1
    }
    if (leftIdentifier === rightIdentifier) continue
    const leftNumeric = /^[0-9]+$/.test(leftIdentifier)
    const rightNumeric = /^[0-9]+$/.test(rightIdentifier)
    if (leftNumeric && rightNumeric) {
      return compareNumericIdentifiers(leftIdentifier, rightIdentifier)
    }
    if (leftNumeric !== rightNumeric) return leftNumeric ? -1 : 1
    return leftIdentifier < rightIdentifier ? -1 : 1
  }
  return 0
}

const MAX_SCOPE_PATHS = 16

function isScopePattern(pattern: string): boolean {
  // Wildcards aside, a pattern obeys the package safe-path rule; `**` must be
  // a whole segment.
  return (
    canonicalPackagePath(pattern.replace(/\*/g, '_')) !== null &&
    pattern.split('/').every((segment) => segment === '**' || !segment.includes('**'))
  )
}

function scopePaths(value: unknown, label: string): string[] {
  const paths = uniqueStringArray(value, label, 1, MAX_SCOPE_PATHS)
  paths.forEach((path, index) => {
    if (!isScopePattern(path)) {
      fail(`${label}[${index}] is not a safe relative path pattern`)
    }
  })
  return paths
}

function parseScopes(value: unknown): PluginManifestV2Scopes {
  const scopes = assertObject(value, 'manifest permissions.scopes')
  assertOnlyKeys(scopes, ['fs'], 'manifest permissions.scopes')
  const fs = assertObject(
    required(scopes, 'fs', 'manifest permissions.scopes'),
    'manifest permissions.scopes.fs'
  )
  assertOnlyKeys(fs, ['root', 'read', 'write'], 'manifest permissions.scopes.fs')
  if (fs.root !== undefined && !V2_FS_SCOPE_ROOTS.includes(fs.root as PluginFsScopeRoot)) {
    fail(`manifest permissions.scopes.fs.root must be workspace or repository, got ${JSON.stringify(fs.root)}`)
  }
  if (fs.read === undefined && fs.write === undefined) {
    fail('manifest permissions.scopes.fs must declare read or write')
  }
  return {
    fs: {
      ...(fs.root !== undefined ? { root: fs.root as PluginFsScopeRoot } : {}),
      ...(fs.read !== undefined ? { read: scopePaths(fs.read, 'manifest permissions.scopes.fs.read') } : {}),
      ...(fs.write !== undefined ? { write: scopePaths(fs.write, 'manifest permissions.scopes.fs.write') } : {}),
    },
  }
}

function parsePermissions(value: unknown): PluginManifestV2Permissions {
  const permissions = assertObject(value, 'manifest permissions')
  assertOnlyKeys(permissions, ['system', 'shell', 'scopes', 'network', 'agents', 'plugins'], 'manifest permissions')
  let system: PluginSystemNamespace[] | undefined
  if (Object.prototype.hasOwnProperty.call(permissions, 'system')) {
    const values = uniqueStringArray(permissions.system, 'manifest permissions.system', 1, V2_SYSTEM_NAMESPACES.length)
    const unknown = values.find((item) => !V2_SYSTEM_NAMESPACES.includes(item as PluginSystemNamespace))
    if (unknown !== undefined) {
      fail(`manifest permissions.system contains an unknown namespace ${JSON.stringify(unknown)}; allowed: ${V2_SYSTEM_NAMESPACES.join(', ')}`)
    }
    // Message text is disclosed on top of the agent metadata it belongs to.
    if (values.includes('agentMessages') && !values.includes('agents')) {
      fail('manifest permissions.system declares agentMessages without agents')
    }
    system = values as PluginSystemNamespace[]
  }
  let shell: PluginShellMode | undefined
  let shellExecutables: string[] | undefined
  if (Object.prototype.hasOwnProperty.call(permissions, 'shell')) {
    if (typeof permissions.shell === 'object' && permissions.shell !== null && !Array.isArray(permissions.shell)) {
      const declared = permissions.shell as Record<string, unknown>
      assertOnlyKeys(declared, ['mode', 'executables'], 'manifest permissions.shell')
      if (required(declared, 'mode', 'manifest permissions.shell') !== 'allowlist') {
        fail(`manifest permissions.shell.mode must be "allowlist" when executables are declared, got ${JSON.stringify(declared.mode)}; full mode runs any executable and declares none`)
      }
      const executables = uniqueStringArray(
        required(declared, 'executables', 'manifest permissions.shell'),
        'manifest permissions.shell.executables',
        1,
        MAX_SHELL_EXECUTABLES
      )
      const invalid = executables.find((name) => !V2_SHELL_EXECUTABLE.test(name))
      if (invalid !== undefined) {
        fail(`manifest permissions.shell.executables contains an invalid name ${JSON.stringify(invalid)}; a name is lowercase such as npm or terraform, as spelled on PATH, with no path or shell word`)
      }
      for (const name of executables) {
        const refusal = shellExecutableRefusal(name)
        if (refusal) fail(`manifest permissions.shell.executables: ${refusal}`)
      }
      shell = 'allowlist'
      shellExecutables = executables
    } else {
      if (!V2_SHELL_MODES.includes(permissions.shell as PluginShellMode)) {
        fail(`manifest permissions.shell contains an unknown mode ${JSON.stringify(permissions.shell)}; allowed: ${V2_SHELL_MODES.join(', ')}, or { "mode": "allowlist", "executables": [...] }`)
      }
      shell = permissions.shell as PluginShellMode
    }
  }
  const scopes = Object.prototype.hasOwnProperty.call(permissions, 'scopes')
    ? parseScopes(permissions.scopes)
    : undefined
  const network = Object.prototype.hasOwnProperty.call(permissions, 'network')
    ? parseNetwork(permissions.network)
    : undefined
  let agents: { events: HostEventAddress[] } | undefined
  if (Object.prototype.hasOwnProperty.call(permissions, 'agents')) {
    const declared = assertObject(permissions.agents, 'manifest permissions.agents')
    assertOnlyKeys(declared, ['events'], 'manifest permissions.agents')
    const events = uniqueStringArray(
      required(declared, 'events', 'manifest permissions.agents'),
      'manifest permissions.agents.events',
      1,
      HOST_EVENTS.length
    )
    const unknown = events.find((event) => !(HOST_EVENTS as readonly string[]).includes(event))
    if (unknown !== undefined) {
      fail(`manifest permissions.agents.events contains an unknown event ${JSON.stringify(unknown)}; allowed: ${HOST_EVENTS.join(', ')}`)
    }
    // Host events are disclosed on top of their namespace: agent metadata
    // needs `agents`, the package's own group chats need `groupChat`.
    if (events.some((event) => event.startsWith('agents.')) && !system?.includes('agents')) {
      fail('manifest permissions.agents declares events without agents in permissions.system')
    }
    if (events.some((event) => event.startsWith('groupChat.')) && !system?.includes('groupChat')) {
      fail('manifest permissions.agents declares groupChat events without groupChat in permissions.system')
    }
    agents = { events: events as HostEventAddress[] }
  }
  let plugins: string[] | undefined
  if (Object.prototype.hasOwnProperty.call(permissions, 'plugins')) {
    plugins = uniqueStringArray(permissions.plugins, 'manifest permissions.plugins', 1, MAX_PLUGIN_TARGETS)
    const invalid = plugins.find((target) => !PLUGIN_ID.test(target))
    if (invalid !== undefined) fail(`manifest permissions.plugins contains an invalid plugin id ${JSON.stringify(invalid)}`)
  }
  return {
    ...(system ? { system } : {}),
    ...(shell ? { shell } : {}),
    ...(shellExecutables ? { shellExecutables } : {}),
    ...(scopes ? { scopes } : {}),
    ...(network ? { network } : {}),
    ...(agents ? { agents } : {}),
    ...(plugins ? { plugins } : {}),
  }
}

const V2_NETWORK_IPV4 = /^(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(\.(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3}$/

/** A host no URL can mean as written: a numeric last label other than a whole
 *  IPv4 address (`*.0.0.1`, `2130706433`; URL parsing turns those into an
 *  address) (C2, 0.2.53). */
export function isUnreachableNetworkHost(host: string): boolean {
  if (!/(^|\.)\d+$/.test(host)) return false
  return !V2_NETWORK_IPV4.test(host)
}

/** A link-local / cloud metadata IPv4 host, which the backend's `network`
 *  port never reaches: refused only with `backend: true`, so a views-only
 *  declaration stays valid as before (C2, 0.2.53). */
export function isLinkLocalNetworkHost(host: string): boolean {
  return host.startsWith('169.254.') && V2_NETWORK_IPV4.test(host)
}

function parseNetwork(value: unknown): PluginManifestV2Network {
  const network = assertObject(value, 'manifest permissions.network')
  assertOnlyKeys(network, ['hosts', 'backend'], 'manifest permissions.network')
  if (network.backend !== undefined && network.backend !== true) {
    fail('manifest permissions.network.backend must be true when present; omit it for a backend without network')
  }
  const hosts = uniqueStringArray(
    required(network, 'hosts', 'manifest permissions.network'),
    'manifest permissions.network.hosts',
    1,
    MAX_NETWORK_HOSTS
  )
  const invalid = hosts.find((host) => host.length > 253 || !V2_NETWORK_HOST.test(host))
  if (invalid !== undefined) {
    fail(`manifest permissions.network.hosts contains an invalid host ${JSON.stringify(invalid)}; a host is lowercase DNS labels such as api.example.com, optionally starting with *. for one wildcard label, with no scheme, port or path`)
  }
  const numeric = hosts.find(isUnreachableNetworkHost)
  if (numeric !== undefined) {
    fail(`manifest permissions.network.hosts contains ${JSON.stringify(numeric)}; a numeric last label is allowed only as a whole IPv4 address without a wildcard`)
  }
  const linkLocal = network.backend === true ? hosts.find(isLinkLocalNetworkHost) : undefined
  if (linkLocal !== undefined) {
    fail(`manifest permissions.network.hosts contains the link-local address ${JSON.stringify(linkLocal)}; with backend: true a link-local (169.254.0.0/16) host is refused, because the backend's network port never reaches one`)
  }
  return { hosts, ...(network.backend === true ? { backend: true as const } : {}) }
}

function parseMarketplace(value: unknown): PluginManifestV2['marketplace'] {
  const marketplace = assertObject(value, 'manifest marketplace')
  assertOnlyKeys(
    marketplace,
    ['description', 'license', 'repository', 'homepage', 'categories', 'icon'],
    'manifest marketplace'
  )
  const description = displayText(required(marketplace, 'description', 'manifest marketplace'), 'manifest marketplace.description', 280)
  const license = stringValue(required(marketplace, 'license', 'manifest marketplace'), 'manifest marketplace.license', 1, 100)
  if (!LICENSE.test(license)) {
    fail(`manifest marketplace.license ${JSON.stringify(license)} contains invalid characters; allowed: letters, digits, spaces and . ( ) + -`)
  }
  const result: PluginManifestV2['marketplace'] = { description, license }
  if (marketplace.repository !== undefined) result.repository = httpsUri(marketplace.repository, 'manifest marketplace.repository')
  if (marketplace.homepage !== undefined) result.homepage = httpsUri(marketplace.homepage, 'manifest marketplace.homepage')
  if (marketplace.categories !== undefined) {
    const categories = uniqueStringArray(marketplace.categories, 'manifest marketplace.categories', 0, 5)
    const invalid = categories.find((category) => !/^[a-z0-9][a-z0-9-]{0,39}$/.test(category))
    if (invalid !== undefined) {
      fail(`manifest marketplace.categories contains an invalid category ${JSON.stringify(invalid)}; a category is 1-40 of a-z, 0-9 and -, starting with a letter or digit`)
    }
    result.categories = categories
  }
  if (marketplace.icon !== undefined) result.icon = safePath(marketplace.icon, 'manifest marketplace.icon')
  return result
}

function parseViews(value: unknown): { views: PluginManifestV2View[] } {
  const contributes = assertObject(value, 'manifest contributes')
  assertOnlyKeys(
    contributes,
    ['views', 'commands', 'agentTools', 'api', 'pipelineNodes', 'settings', 'statusBar', 'paneActions', 'explorerMenu'],
    'manifest contributes'
  )
  if (!Array.isArray(contributes.views) || contributes.views.length < 1 || contributes.views.length > 16) {
    fail('manifest contributes.views must contain 1-16 view(s)')
  }
  const views = contributes.views.map((raw, index) => {
    const view = assertObject(raw, `manifest contributes.views[${index}]`)
    assertOnlyKeys(view, ['id', 'kind', 'location', 'title', 'icon', 'entry', 'detailView', 'targetSchema', 'receives', 'headless', 'sidebar', 'launcher'], `manifest contributes.views[${index}]`)
    const id = stringValue(required(view, 'id', `manifest contributes.views[${index}]`), `manifest contributes.views[${index}].id`)
    if (!VIEW_ID.test(id)) fail(`manifest contributes.views[${index}].id ${JSON.stringify(id)} is invalid; ${VIEW_ID_RULE}`)
    if (view.kind !== 'custom') fail(`manifest contributes.views[${index}].kind must be 'custom'`)
    if (!V2_VIEW_LOCATIONS.includes(view.location as (typeof V2_VIEW_LOCATIONS)[number])) {
      fail(`manifest contributes.views[${index}].location ${JSON.stringify(view.location)} is invalid; allowed: ${V2_VIEW_LOCATIONS.join(', ')}`)
    }
    const title = displayText(required(view, 'title', `manifest contributes.views[${index}]`), `manifest contributes.views[${index}].title`)
    const entry = htmlPath(required(view, 'entry', `manifest contributes.views[${index}]`), `manifest contributes.views[${index}].entry`)
    const parsed: PluginManifestV2View = {
      id,
      kind: 'custom',
      location: view.location as PluginManifestV2View['location'],
      title,
      entry,
    }
    if (view.icon !== undefined) parsed.icon = safePath(view.icon, `manifest contributes.views[${index}].icon`)
    if (view.detailView !== undefined) {
      parsed.detailView = stringValue(view.detailView, `manifest contributes.views[${index}].detailView`)
      if (!VIEW_ID.test(parsed.detailView)) {
        fail(`manifest contributes.views[${index}].detailView ${JSON.stringify(parsed.detailView)} is invalid; ${VIEW_ID_RULE}`)
      }
    }
    if (view.targetSchema !== undefined) {
      parsed.targetSchema = safePath(view.targetSchema, `manifest contributes.views[${index}].targetSchema`)
      if (!parsed.targetSchema.endsWith('.json')) fail(`manifest contributes.views[${index}].targetSchema must be a JSON file`)
    }
    if (view.receives !== undefined) {
      const receives = assertObject(view.receives, `manifest contributes.views[${index}].receives`)
      assertOnlyKeys(receives, ['protocolVersion', 'locations', 'editorTargets', 'closeGuard'], `manifest contributes.views[${index}].receives`)
      if (receives.protocolVersion !== 1) fail(`manifest contributes.views[${index}].receives.protocolVersion must be 1`)
      const locations = uniqueStringArray(receives.locations, `manifest contributes.views[${index}].receives.locations`, 1, 2)
      const invalidLocation = locations.find((location) => !V2_RECEIVER_LOCATIONS.includes(location as (typeof V2_RECEIVER_LOCATIONS)[number]))
      if (invalidLocation !== undefined) {
        fail(`manifest contributes.views[${index}].receives.locations contains an invalid location ${JSON.stringify(invalidLocation)}; allowed: ${V2_RECEIVER_LOCATIONS.join(', ')}`)
      }
      const receiver: PluginManifestV2Receiver = {
        protocolVersion: 1,
        locations: locations as PluginManifestV2Receiver['locations'],
      }
      if (receives.editorTargets !== undefined) {
        const editorTargets = assertObject(receives.editorTargets, `manifest contributes.views[${index}].receives.editorTargets`)
        assertOnlyKeys(editorTargets, ['protocolVersion'], `manifest contributes.views[${index}].receives.editorTargets`)
        if (editorTargets.protocolVersion !== 1) fail(`manifest contributes.views[${index}].receives.editorTargets.protocolVersion must be 1`)
        receiver.editorTargets = { protocolVersion: 1 }
      }
      if (receives.closeGuard !== undefined) {
        const closeGuard = assertObject(receives.closeGuard, `manifest contributes.views[${index}].receives.closeGuard`)
        assertOnlyKeys(closeGuard, ['protocolVersion'], `manifest contributes.views[${index}].receives.closeGuard`)
        if (closeGuard.protocolVersion !== 1) fail(`manifest contributes.views[${index}].receives.closeGuard.protocolVersion must be 1`)
        receiver.closeGuard = { protocolVersion: 1 }
      }
      parsed.receives = receiver
    }
    if (parsed.detailView !== undefined && parsed.location !== 'left') fail(`manifest contributes.views[${index}].detailView is only valid for a left view`)
    if (parsed.targetSchema !== undefined && parsed.location !== 'detail') fail(`manifest contributes.views[${index}].targetSchema is only valid for a detail view`)
    if (parsed.receives !== undefined && parsed.location !== 'window') fail(`manifest contributes.views[${index}].receives is only valid for a window view`)
    if (view.headless !== undefined) {
      if (typeof view.headless !== 'boolean') fail(`manifest contributes.views[${index}].headless must be a boolean`)
      parsed.headless = view.headless
      if (view.headless && (parsed.location === 'window' || parsed.location === 'detail')) {
        fail(`manifest contributes.views[${index}].headless is not valid for a ${parsed.location} view`)
      }
    }
    if (view.sidebar !== undefined) {
      const sidebar = assertObject(view.sidebar, `manifest contributes.views[${index}].sidebar`)
      assertOnlyKeys(sidebar, ['pinned', 'order'], `manifest contributes.views[${index}].sidebar`)
      const declared: PluginManifestV2ViewSidebar = {}
      if (sidebar.pinned !== undefined) {
        if (typeof sidebar.pinned !== 'boolean') fail(`manifest contributes.views[${index}].sidebar.pinned must be a boolean`)
        declared.pinned = sidebar.pinned
      }
      if (sidebar.order !== undefined) {
        if (typeof sidebar.order !== 'number' || !Number.isInteger(sidebar.order) || sidebar.order < 0 || sidebar.order > 1000) {
          fail(`manifest contributes.views[${index}].sidebar.order must be an integer from 0 to 1000`)
        }
        declared.order = sidebar.order
      }
      if (parsed.location !== 'left') fail(`manifest contributes.views[${index}].sidebar is only valid for a left view`)
      parsed.sidebar = declared
    }
    if (view.launcher !== undefined) {
      const launcher = assertObject(view.launcher, `manifest contributes.views[${index}].launcher`)
      assertOnlyKeys(launcher, ['titlebar'], `manifest contributes.views[${index}].launcher`)
      const declared: PluginManifestV2ViewLauncher = {}
      if (launcher.titlebar !== undefined) {
        if (typeof launcher.titlebar !== 'boolean') fail(`manifest contributes.views[${index}].launcher.titlebar must be a boolean`)
        declared.titlebar = launcher.titlebar
      }
      if (parsed.location !== 'window') fail(`manifest contributes.views[${index}].launcher is only valid for a window view`)
      parsed.launcher = declared
    }
    return parsed
  })
  const ids = new Set<string>()
  for (const view of views) {
    if (ids.has(view.id)) fail(`manifest contributes.views contains duplicate id '${view.id}'`)
    ids.add(view.id)
  }
  for (const view of views) {
    if (view.detailView !== undefined && !views.some((candidate) => candidate.id === view.detailView && candidate.location === 'detail')) {
      fail(`manifest contributes.views detailView '${view.detailView}' must reference a detail view in the same package`)
    }
  }
  return { views }
}

/** The duties `backend.provides` may name (Plan P5). */
export const BACKEND_DUTIES = ['plans.provisioning', 'plans.history'] as const
export type PluginManifestV2BackendDuty = (typeof BACKEND_DUTIES)[number]

function backendDutyList(value: unknown): PluginManifestV2BackendDuty[] {
  if (!Array.isArray(value) || value.length === 0) fail('manifest backend.provides must be a non-empty array')
  const duties = value.map((duty) => {
    if (!(BACKEND_DUTIES as readonly unknown[]).includes(duty)) {
      fail(`manifest backend.provides must name only ${BACKEND_DUTIES.join(', ')}`)
    }
    return duty as PluginManifestV2BackendDuty
  })
  if (new Set(duties).size !== duties.length) fail('manifest backend.provides must not repeat a duty')
  return duties
}

/** The values `backend.sandbox` may take (G8): only the request to run
 *  outside the OS sandbox. */
export const BACKEND_SANDBOX_REQUESTS = ['none'] as const
export type PluginManifestV2BackendSandbox = (typeof BACKEND_SANDBOX_REQUESTS)[number]

function parseBackend(value: unknown): PluginManifestV2['backend'] {
  const backend = assertObject(value, 'manifest backend')
  assertOnlyKeys(backend, ['entry', 'protocolVersion', 'activation', 'methods', 'events', 'agentTools', 'provides', 'sandbox', 'channelAdapters'], 'manifest backend')
  const entry = safePath(required(backend, 'entry', 'manifest backend'), 'manifest backend.entry')
  const filename = entry.slice(entry.lastIndexOf('/') + 1).toLowerCase()
  const extension = filename.slice(filename.lastIndexOf('.'))
  if (SCRIPT_EXTENSIONS.has(extension)) {
    fail('manifest backend.entry must reference a packaged executable, not a raw script')
  }
  if (backend.protocolVersion !== 1) fail('manifest backend.protocolVersion must be 1')
  if (backend.activation !== 'startup') fail("manifest backend.activation must be 'startup'")
  const methods = backend.methods === undefined
    ? undefined
    : backendNameList(backend.methods, 'manifest backend.methods', MAX_BACKEND_METHODS)
  const events = backend.events === undefined
    ? undefined
    : backendNameList(backend.events, 'manifest backend.events', MAX_BACKEND_EVENTS)
  const agentTools = backend.agentTools === undefined ? undefined : agentToolList(backend.agentTools)
  const provides = backend.provides === undefined ? undefined : backendDutyList(backend.provides)
  if (backend.sandbox !== undefined && !(BACKEND_SANDBOX_REQUESTS as readonly unknown[]).includes(backend.sandbox)) {
    fail(`manifest backend.sandbox must be ${BACKEND_SANDBOX_REQUESTS.map((v) => `"${v}"`).join(' or ')}`)
  }
  const sandbox = backend.sandbox as PluginManifestV2BackendSandbox | undefined
  return {
    entry,
    protocolVersion: 1,
    activation: 'startup',
    ...(methods ? { methods } : {}),
    ...(events ? { events } : {}),
    ...(agentTools ? { agentTools } : {}),
    ...(provides ? { provides } : {}),
    ...(sandbox ? { sandbox } : {}),
  }
}

const AGENT_TOOL_KEYS = ['name', 'method', 'risk', 'title', 'description', 'inputSchema', 'timeoutMs'] as const
const VIEW_AGENT_TOOL_KEYS = ['name', 'view', 'risk', 'title', 'description', 'inputSchema', 'timeoutMs'] as const
const AGENT_TOOL_NAME_PATTERN = /^[a-z][a-z0-9]{1,15}_[a-z0-9_]{1,40}$/
// The Host backend supervisor's method-name rule (isMethodName in
// src/main/plugins/pluginBackendSupervisor.ts): stricter than the manifest
// schema's backend name pattern, and what activation enforces.
const AGENT_TOOL_METHOD_PATTERN = /^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$/
// eslint-disable-next-line no-control-regex
const AGENT_TOOL_TEXT_PATTERN = /^[^\u0000-\u001f\u007f-\u009f\u2028\u2029<>]+$/

/** The `agentTool` definition of plugin-manifest-v2.schema.json; returns copies. */
function agentToolList(value: unknown): PluginManifestV2AgentTool[] {
  if (!Array.isArray(value) || value.length === 0) fail('manifest backend.agentTools must be a non-empty array')
  return value.map((raw, index) => {
    const label = `manifest backend.agentTools[${index}]`
    const tool = assertObject(raw, label)
    assertOnlyKeys(tool, AGENT_TOOL_KEYS, label)
    for (const key of AGENT_TOOL_KEYS.slice(0, 6)) required(tool, key, label)
    if (typeof tool.method !== 'string' || tool.method.length > 128 || !AGENT_TOOL_METHOD_PATTERN.test(tool.method)) {
      fail(`${label}.method must be a lower-case backend method name (a-z, 0-9, _ and dots), as the Host accepts`)
    }
    checkAgentToolFields(tool, label)
    return structuredClone(tool) as PluginManifestV2AgentTool
  })
}

/** The `viewAgentTool` definition: a tool a declared view serves (contract section 2.9). */
function viewAgentToolList(value: unknown, viewIds: readonly string[]): PluginManifestV2ViewAgentTool[] {
  if (!Array.isArray(value) || value.length === 0) fail('manifest contributes.agentTools must be a non-empty array')
  return value.map((raw, index) => {
    const label = `manifest contributes.agentTools[${index}]`
    const tool = assertObject(raw, label)
    assertOnlyKeys(tool, VIEW_AGENT_TOOL_KEYS, label)
    for (const key of VIEW_AGENT_TOOL_KEYS.slice(0, 6)) required(tool, key, label)
    if (typeof tool.view !== 'string' || !VIEW_ID.test(tool.view)) fail(`${label}.view is invalid; ${VIEW_ID_RULE}`)
    if (!viewIds.includes(tool.view as string)) {
      fail(`${label}.view ${JSON.stringify(tool.view)} is not a declared view (declared: ${viewIds.join(', ')})`)
    }
    checkAgentToolFields(tool, label)
    return structuredClone(tool) as PluginManifestV2ViewAgentTool
  })
}

/** The fields a method-bound and a view-bound tool share. */
function checkAgentToolFields(tool: Record<string, unknown>, label: string): void {
  if (typeof tool.name !== 'string' || !AGENT_TOOL_NAME_PATTERN.test(tool.name)) fail(`${label}.name is invalid`)
  if (tool.risk !== 'read' && tool.risk !== 'write') fail(`${label}.risk must be 'read' or 'write'`)
  for (const key of ['title', 'description'] as const) {
    const text = tool[key]
    if (typeof text !== 'string' || !AGENT_TOOL_TEXT_PATTERN.test(text)) {
      fail(`${label}.${key} must be non-empty plain text without control characters or < >`)
    }
  }
  const schema = tool.inputSchema
  if (!isRecord(schema) || schema.type !== 'object') fail(`${label}.inputSchema must be a JSON Schema of type 'object'`)
  if (tool.timeoutMs !== undefined) {
    const timeout = tool.timeoutMs
    if (typeof timeout !== 'number' || !Number.isInteger(timeout) || timeout < 1 || timeout > 120_000) {
      fail(`${label}.timeoutMs must be an integer from 1 to 120000`)
    }
  }
}

/** Most package-local methods / events one backend may declare. */
export const MAX_BACKEND_METHODS = 64
export const MAX_BACKEND_EVENTS = 32
// Main's rule plus `_` (0.2.52), so a package can declare the snake_case
// names the backend supervisor serves (plans.list_docs); every name main
// accepted is still accepted. agentTools[].method has the stricter
// AGENT_TOOL_METHOD_PATTERN. Pinned by pluginBackendNameRule.test.ts.
const BACKEND_NAME_PATTERN = /^[a-z][a-zA-Z0-9_]*(\.[a-z][a-zA-Z0-9_]*)+$/

function backendNameList(value: unknown, label: string, maxItems: number): string[] {
  const names = uniqueStringArray(value, label, 1, maxItems)
  for (const name of names) {
    if (name.length > 128 || !BACKEND_NAME_PATTERN.test(name)) {
      fail(`${label} contains an invalid name ${JSON.stringify(name)}; a name is dot-separated segments that each start with a lower-case letter followed by letters, digits or underscores, for example files.search or files.index_progress`)
    }
  }
  return names
}

const MAX_COMMANDS = 32
const MAX_PLUGIN_TARGETS = 16
/** Control, zero-width and bidirectional formatting characters: never in text
 *  the Host shows on its own surfaces next to its own controls. */
const SLOT_TEXT_UNSAFE = /[\u0000-\u001f\u007f\u200b-\u200f\u202a-\u202e\u2066-\u2069]/
const BACKEND_METHOD_NAME = /^[a-z][a-zA-Z0-9._-]{0,63}$/
const PIPELINE_NODE_ID = /^[a-z][a-z0-9-]{0,39}$/
const N8N_TYPE = /^[A-Za-z0-9@][A-Za-z0-9@/._-]{0,127}$/
const SETTING_KEY = /^[a-z][a-zA-Z0-9]{0,31}(\.[a-z][a-zA-Z0-9]{0,31}){0,3}$/

function slotText(value: unknown, label: string, maxLength = 80): string {
  const text = displayText(value, label, maxLength)
  if (SLOT_TEXT_UNSAFE.test(text)) fail(`${label} contains control or bidirectional characters`)
  return text
}

function objectList(value: unknown, label: string, maxItems: number): Record<string, unknown>[] {
  if (!Array.isArray(value) || value.length < 1 || value.length > maxItems) {
    fail(`${label} must contain 1-${maxItems} item(s)`)
  }
  return value.map((item, index) => assertObject(item, `${label}[${index}]`))
}

/** contributes.api, pipelineNodes, settings and the view slots. A method must
 *  be one the backend declares; a slot's command one this package declares. */
function parseContributedExtras(
  raw: Record<string, unknown>,
  contributes: NonNullable<PluginManifestV2['contributes']>,
  backendMethods: string[] | undefined
): void {
  const backendMethod = (value: unknown, label: string): string => {
    const method = stringValue(value, label, 1, 64)
    if (!BACKEND_METHOD_NAME.test(method)) fail(`${label} ${JSON.stringify(method)} is not a backend method name`)
    if (!backendMethods?.includes(method)) fail(`${label} ${JSON.stringify(method)} is not listed in backend.methods`)
    return method
  }
  if (raw.api !== undefined) {
    const seen = new Set<string>()
    contributes.api = objectList(raw.api, 'manifest contributes.api', 32).map((entry, index) => {
      const label = `manifest contributes.api[${index}]`
      assertOnlyKeys(entry, ['method', 'description'], label)
      const method = backendMethod(required(entry, 'method', label), `${label}.method`)
      if (seen.has(method)) fail(`${label}.method ${JSON.stringify(method)} is listed twice`)
      seen.add(method)
      return { method, description: stringValue(required(entry, 'description', label), `${label}.description`, 1, 280) }
    })
  }
  if (raw.pipelineNodes !== undefined) {
    const seen = new Set<string>()
    contributes.pipelineNodes = objectList(raw.pipelineNodes, 'manifest contributes.pipelineNodes', 16).map((entry, index) => {
      const label = `manifest contributes.pipelineNodes[${index}]`
      assertOnlyKeys(entry, ['id', 'title', 'description', 'method', 'timeoutMs', 'n8nTypes'], label)
      const id = stringValue(required(entry, 'id', label), `${label}.id`)
      if (!PIPELINE_NODE_ID.test(id)) fail(`${label}.id ${JSON.stringify(id)} is invalid; a node id is a-z, 0-9 and -, starting with a letter`)
      if (seen.has(id)) fail(`${label}.id ${JSON.stringify(id)} is listed twice`)
      seen.add(id)
      const node: PluginManifestV2PipelineNode = {
        id,
        title: slotText(required(entry, 'title', label), `${label}.title`),
        method: backendMethod(required(entry, 'method', label), `${label}.method`),
      }
      if (entry.description !== undefined) node.description = stringValue(entry.description, `${label}.description`, 1, 280)
      if (entry.timeoutMs !== undefined) {
        if (typeof entry.timeoutMs !== 'number' || !Number.isInteger(entry.timeoutMs) || entry.timeoutMs < 1000 || entry.timeoutMs > 600000) {
          fail(`${label}.timeoutMs must be an integer 1000-600000`)
        }
        node.timeoutMs = entry.timeoutMs
      }
      if (entry.n8nTypes !== undefined) {
        node.n8nTypes = uniqueStringArray(entry.n8nTypes, `${label}.n8nTypes`, 1, 16)
        const invalid = node.n8nTypes.find((type) => !N8N_TYPE.test(type))
        if (invalid !== undefined) fail(`${label}.n8nTypes contains an invalid n8n node type ${JSON.stringify(invalid)}`)
      }
      return node
    })
  }
  if (raw.settings !== undefined) {
    const seen = new Set<string>()
    contributes.settings = objectList(raw.settings, 'manifest contributes.settings', 32).map((entry, index) =>
      parseSetting(entry, `manifest contributes.settings[${index}]`, seen))
  }
  const commands = new Set((contributes.commands ?? []).map((command) => command.id))
  const command = (value: unknown, label: string): string => {
    const id = stringValue(value, label)
    if (!commands.has(id)) fail(`${label} ${JSON.stringify(id)} is not one of this package's contributes.commands`)
    return id
  }
  if (raw.statusBar !== undefined) {
    contributes.statusBar = objectList(raw.statusBar, 'manifest contributes.statusBar', 4).map((entry, index) => {
      const label = `manifest contributes.statusBar[${index}]`
      assertOnlyKeys(entry, ['command', 'text', 'tooltip'], label)
      return {
        command: command(required(entry, 'command', label), `${label}.command`),
        text: slotText(required(entry, 'text', label), `${label}.text`),
        ...(entry.tooltip !== undefined ? { tooltip: slotText(entry.tooltip, `${label}.tooltip`, 200) } : {}),
      }
    })
  }
  if (raw.paneActions !== undefined) {
    contributes.paneActions = objectList(raw.paneActions, 'manifest contributes.paneActions', 8).map((entry, index) => {
      const label = `manifest contributes.paneActions[${index}]`
      assertOnlyKeys(entry, ['command', 'title'], label)
      return {
        command: command(required(entry, 'command', label), `${label}.command`),
        title: slotText(required(entry, 'title', label), `${label}.title`),
      }
    })
  }
  if (raw.explorerMenu !== undefined) {
    contributes.explorerMenu = objectList(raw.explorerMenu, 'manifest contributes.explorerMenu', 8).map((entry, index) => {
      const label = `manifest contributes.explorerMenu[${index}]`
      assertOnlyKeys(entry, ['command', 'title', 'when'], label)
      if (entry.when !== undefined && !['file', 'directory', 'any'].includes(entry.when as string)) {
        fail(`${label}.when must be file, directory or any`)
      }
      return {
        command: command(required(entry, 'command', label), `${label}.command`),
        title: slotText(required(entry, 'title', label), `${label}.title`),
        ...(entry.when !== undefined ? { when: entry.when as 'file' | 'directory' | 'any' } : {}),
      }
    })
  }
}

function parseSetting(entry: Record<string, unknown>, label: string, seen: Set<string>): PluginManifestV2Setting {
  assertOnlyKeys(entry, ['key', 'title', 'description', 'type', 'default', 'options', 'minimum', 'maximum', 'maxLength'], label)
  const key = stringValue(required(entry, 'key', label), `${label}.key`)
  if (!SETTING_KEY.test(key)) fail(`${label}.key ${JSON.stringify(key)} is invalid; a key is up to four dot-separated camelCase words`)
  if (seen.has(key)) fail(`${label}.key ${JSON.stringify(key)} is listed twice`)
  seen.add(key)
  const type = required(entry, 'type', label)
  if (type !== 'boolean' && type !== 'string' && type !== 'number' && type !== 'enum') {
    fail(`${label}.type must be boolean, string, number or enum`)
  }
  const setting: PluginManifestV2Setting = {
    key,
    title: slotText(required(entry, 'title', label), `${label}.title`),
    type,
    default: false,
  }
  if (entry.description !== undefined) setting.description = stringValue(entry.description, `${label}.description`, 1, 280)
  const only = (field: string, types: readonly string[]): void => {
    if (entry[field] !== undefined && !types.includes(type)) fail(`${label}.${field} is only for type ${types.join(' or ')}`)
  }
  only('options', ['enum'])
  only('minimum', ['number'])
  only('maximum', ['number'])
  only('maxLength', ['string'])
  const value = required(entry, 'default', label)
  if (type === 'boolean') {
    if (typeof value !== 'boolean') fail(`${label}.default must be a boolean`)
  } else if (type === 'number') {
    for (const bound of ['minimum', 'maximum'] as const) {
      if (entry[bound] !== undefined) {
        if (typeof entry[bound] !== 'number' || !Number.isFinite(entry[bound])) fail(`${label}.${bound} must be a number`)
        setting[bound] = entry[bound] as number
      }
    }
    if (setting.minimum !== undefined && setting.maximum !== undefined && setting.minimum > setting.maximum) {
      fail(`${label}.minimum is above its maximum`)
    }
    if (typeof value !== 'number' || !Number.isFinite(value) ||
      (setting.minimum !== undefined && value < setting.minimum) ||
      (setting.maximum !== undefined && value > setting.maximum)) {
      fail(`${label}.default must be a number within its bounds`)
    }
  } else if (type === 'string') {
    if (entry.maxLength !== undefined) {
      if (typeof entry.maxLength !== 'number' || !Number.isInteger(entry.maxLength) || entry.maxLength < 1 || entry.maxLength > 4096) {
        fail(`${label}.maxLength must be an integer 1-4096`)
      }
      setting.maxLength = entry.maxLength
    }
    stringValue(value, `${label}.default`, 0, setting.maxLength ?? 1024)
  } else {
    const options = optionList(required(entry, 'options', label), `${label}.options`)
    setting.options = options
    if (typeof value !== 'string' || !options.includes(value)) fail(`${label}.default must be one of its options`)
  }
  setting.default = value as boolean | string | number
  return setting
}

function optionList(value: unknown, label: string): string[] {
  const options = uniqueStringArray(value, label, 1, 32)
  options.forEach((option, index) => slotText(option, `${label}[${index}]`))
  return options
}
const COMMAND_NAME = /^[a-z][a-zA-Z0-9]*$/
const COMMAND_TARGET_KEY = /^[a-zA-Z][a-zA-Z0-9_-]*$/
/** First segments of the Host's own command ids. A publisher may be called any
 *  of these, so a prefix check on the plugin id alone would not keep a plugin
 *  command from reading as Navide's. */
const RESERVED_COMMAND_HEADS = ['workbench', 'ui', 'editor', 'git', 'navide']

function parseCommands(
  value: unknown,
  pluginId: string,
  views: PluginManifestV2View[],
  methods: string[] | undefined
): PluginManifestV2Command[] {
  if (!Array.isArray(value) || value.length < 1 || value.length > MAX_COMMANDS) {
    fail(`manifest contributes.commands must contain 1-${MAX_COMMANDS} command(s)`)
  }
  const head = pluginId.split('.', 1)[0]
  if (RESERVED_COMMAND_HEADS.includes(head)) {
    fail(`manifest contributes.commands cannot be declared under ${JSON.stringify(head)}, which is a namespace of Navide's own commands`)
  }
  const seen = new Set<string>()
  return value.map((raw, index) => {
    const label = `manifest contributes.commands[${index}]`
    const command = assertObject(raw, label)
    assertOnlyKeys(command, ['id', 'title', 'run', 'suggestedKey'], label)
    const id = stringValue(required(command, 'id', label), `${label}.id`)
    const prefix = `${pluginId}.`
    if (!id.startsWith(prefix) || !COMMAND_NAME.test(id.slice(prefix.length))) {
      fail(`${label}.id ${JSON.stringify(id)} is invalid; a command id is the plugin id, a dot, then a name of letters and digits starting with a lower-case letter, for example ${prefix}runTests`)
    }
    if (seen.has(id)) fail(`${label}.id ${JSON.stringify(id)} is declared twice`)
    seen.add(id)
    const title = displayText(required(command, 'title', label), `${label}.title`)
    const run = assertObject(required(command, 'run', label), `${label}.run`)
    let parsedRun: PluginManifestV2CommandRun
    if (run.view !== undefined) {
      assertOnlyKeys(run, ['view', 'target'], `${label}.run`)
      const view = stringValue(run.view, `${label}.run.view`)
      if (!views.some((candidate) => candidate.id === view)) {
        fail(`${label}.run.view ${JSON.stringify(view)} is not a view this manifest declares`)
      }
      parsedRun = { view }
      if (run.target !== undefined) {
        const target = assertObject(run.target, `${label}.run.target`)
        const entries = Object.entries(target)
        if (entries.length < 1 || entries.length > 16) fail(`${label}.run.target must contain 1-16 key(s)`)
        for (const [key, text] of entries) {
          if (!COMMAND_TARGET_KEY.test(key)) fail(`${label}.run.target key ${JSON.stringify(key)} is invalid`)
          stringValue(text, `${label}.run.target.${key}`, 0, 256)
        }
        parsedRun.target = target as Record<string, string>
      }
    } else if (run.method !== undefined) {
      assertOnlyKeys(run, ['method'], `${label}.run`)
      const method = stringValue(run.method, `${label}.run.method`)
      if (!methods?.includes(method)) fail(`${label}.run.method ${JSON.stringify(method)} is not listed in backend.methods`)
      parsedRun = { method }
    } else {
      fail(`${label}.run must name a view or a method`)
    }
    const parsed: PluginManifestV2Command = { id, title, run: parsedRun }
    if (command.suggestedKey !== undefined) {
      parsed.suggestedKey = stringValue(command.suggestedKey, `${label}.suggestedKey`, 1, 64)
    }
    return parsed
  })
}

/** Longest `agentInstructions`, in UTF-16 code units (backend twin: agent_instructions.MAX_LENGTH). */
export const AGENT_INSTRUCTIONS_MAX_LENGTH = 4000

// Control characters but LF and TAB, U+2028/U+2029, and the invisible
// characters of the agent-tools text rule (backend twin: agent_instructions._FORBIDDEN).
// eslint-disable-next-line no-control-regex
const AGENT_INSTRUCTIONS_FORBIDDEN = /[\u0000-\u0008\u000b-\u001f\u007f-\u009f\u2028\u2029\u00ad\u034f\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufe00-\ufe0f\ufeff]|\udb40[\udc00-\udc7f]/

/** A manifest's `agentInstructions`: non-empty plain text of at most
 *  AGENT_INSTRUCTIONS_MAX_LENGTH code units with no control (but LF and tab)
 *  or invisible characters. */
export function isValidAgentInstructions(value: unknown): value is string {
  return typeof value === 'string' && value.trim() !== '' && value.length <= AGENT_INSTRUCTIONS_MAX_LENGTH
    && !AGENT_INSTRUCTIONS_FORBIDDEN.test(value)
}

export function parseManifestV2(raw: unknown): PluginManifestV2 {
  const manifest = assertObject(raw, 'manifest')
  assertOnlyKeys(
    manifest,
    ['schemaVersion', 'apiVersion', 'id', 'name', 'version', 'publisher', 'engines', 'permissions', 'marketplace', 'agentInstructions', 'contributes', 'backend', 'extensionPack'],
    'manifest'
  )
  if (manifest.schemaVersion !== 2) fail('manifest schemaVersion must be 2')
  const apiVersion = stringValue(required(manifest, 'apiVersion', 'manifest'), 'manifest apiVersion')
  if (!VERSION_RANGE.test(apiVersion)) {
    fail(`manifest apiVersion must be a simple semver range such as ^1.0.0, got ${JSON.stringify(apiVersion)}`)
  }
  const id = stringValue(required(manifest, 'id', 'manifest'), 'manifest id')
  if (!PLUGIN_ID.test(id)) {
    fail(`manifest id must be lowercase dot-separated segments, got ${id}`)
  }
  const name = displayText(required(manifest, 'name', 'manifest'), 'manifest name')
  const version = stringValue(required(manifest, 'version', 'manifest'), 'manifest version')
  if (!SEMVER.test(version)) fail(`manifest version must be semver, got ${version}`)
  const publisher = stringValue(required(manifest, 'publisher', 'manifest'), 'manifest publisher')
  if (!PUBLISHER.test(publisher)) {
    fail(`manifest publisher must be lowercase (a-z, 0-9 and -, starting with a letter or digit), got ${JSON.stringify(publisher)}`)
  }
  if (id.split('.', 1)[0] !== publisher) {
    fail(`manifest publisher must match id namespace: publisher ${JSON.stringify(publisher)}, id namespace ${JSON.stringify(id.split('.', 1)[0])}`)
  }
  let engines: PluginManifestV2['engines'] | undefined
  if (manifest.engines !== undefined) {
    const parsedEngines = assertObject(manifest.engines, 'manifest engines')
    assertOnlyKeys(parsedEngines, ['navide'], 'manifest engines')
    engines = { navide: stringValue(required(parsedEngines, 'navide', 'manifest engines'), 'manifest engines.navide', 1) }
  }
  const permissions = parsePermissions(required(manifest, 'permissions', 'manifest'))
  const marketplace = parseMarketplace(required(manifest, 'marketplace', 'manifest'))
  if (manifest.agentInstructions !== undefined && !isValidAgentInstructions(manifest.agentInstructions)) {
    fail(
      `manifest agentInstructions must be non-empty plain text of at most ${AGENT_INSTRUCTIONS_MAX_LENGTH} characters ` +
      'with no control characters (line feed and tab excepted) and no invisible characters'
    )
  }
  const agentInstructions = manifest.agentInstructions as string | undefined
  let extensionPack: string[] | undefined
  if (manifest.extensionPack !== undefined) {
    extensionPack = uniqueStringArray(manifest.extensionPack, 'manifest extensionPack', 1, MAX_EXTENSION_PACK_MEMBERS)
    const invalidMember = extensionPack.find((member) => !PLUGIN_ID.test(member))
    if (invalidMember !== undefined) {
      fail(`manifest extensionPack contains an invalid package id ${JSON.stringify(invalidMember)}; a package id is lowercase dot-separated segments, for example acme.tool`)
    }
    if (extensionPack.includes(id)) fail('manifest extensionPack must not list the pack itself')
    if (manifest.contributes !== undefined || manifest.backend !== undefined || manifest.agentInstructions !== undefined) {
      fail('an extension pack must not declare contributes, backend or agentInstructions')
    }
    if (
      permissions.system !== undefined || permissions.shell !== undefined || permissions.scopes !== undefined ||
      permissions.network !== undefined || permissions.agents !== undefined || permissions.plugins !== undefined
    ) {
      fail('an extension pack must not request permissions')
    }
  } else if (manifest.contributes === undefined && manifest.backend === undefined) {
    fail('manifest must declare contributes or backend')
  }
  const contributes: PluginManifestV2['contributes'] = manifest.contributes === undefined ? undefined : parseViews(manifest.contributes)
  const backend = manifest.backend === undefined ? undefined : parseBackend(manifest.backend)
  if (permissions.network?.backend && backend === undefined) {
    fail('manifest permissions.network.backend needs a backend; a package without one has no backend to connect')
  }
  if (backend && isRecord(manifest.backend) && manifest.backend.channelAdapters !== undefined) {
    const network = permissions.network as { hosts?: string[]; backend?: unknown } | undefined
    backend.channelAdapters = parseChannelAdapters(manifest.backend.channelAdapters, {
      methods: backend.methods,
      events: backend.events,
      networkHosts: network?.hosts,
      networkBackend: network?.backend === true,
    }, fail)
  }
  const declaredCommands = isRecord(manifest.contributes) ? manifest.contributes.commands : undefined
  if (contributes && declaredCommands !== undefined) {
    contributes.commands = parseCommands(declaredCommands, id, contributes.views, backend?.methods)
  }
  const declaredViewTools = isRecord(manifest.contributes) ? manifest.contributes.agentTools : undefined
  if (contributes && declaredViewTools !== undefined) {
    contributes.agentTools = viewAgentToolList(declaredViewTools, contributes.views.map((view) => view.id))
  }
  if (contributes && isRecord(manifest.contributes)) {
    parseContributedExtras(manifest.contributes, contributes, backend?.methods)
  }
  return {
    schemaVersion: 2,
    apiVersion,
    id,
    name,
    version,
    publisher,
    ...(engines ? { engines } : {}),
    permissions,
    marketplace,
    ...(agentInstructions !== undefined ? { agentInstructions } : {}),
    ...(contributes ? { contributes } : {}),
    ...(backend ? { backend } : {}),
    ...(extensionPack ? { extensionPack } : {}),
  }
}

export function manifestReferencedFiles(manifest: PluginManifestV2): string[] {
  const paths: string[] = []
  for (const view of manifest.contributes?.views ?? []) {
    paths.push(view.entry)
    if (view.icon) paths.push(view.icon)
    if (view.targetSchema) paths.push(view.targetSchema)
  }
  if (manifest.marketplace.icon) paths.push(manifest.marketplace.icon)
  if (manifest.backend) paths.push(manifest.backend.entry)
  return [...new Set(paths)]
}

function parseJsonString(text: string, start: number): { value: string; next: number } {
  if (text[start] !== '"') throw new Error('invalid JSON string')
  let cursor = start + 1
  while (cursor < text.length) {
    const char = text[cursor++]
    if (char === '\\') {
      cursor++
      continue
    }
    if (char === '"') {
      const raw = text.slice(start, cursor)
      const value = JSON.parse(raw)
      if (typeof value !== 'string') throw new Error('invalid JSON string')
      return { value, next: cursor }
    }
    if (char < ' ') throw new Error('invalid JSON string')
  }
  throw new Error('unterminated JSON string')
}

function assertUniqueJsonKeys(text: string): void {
  let cursor = 0
  const skipWhitespace = (): void => {
    while (/\s/.test(text[cursor] ?? '')) cursor += 1
  }
  const parseValue = (): void => {
    skipWhitespace()
    const char = text[cursor]
    if (char === '{') return parseObject()
    if (char === '[') return parseArray()
    if (char === '"') {
      cursor = parseJsonString(text, cursor).next
      return
    }
    if (text.startsWith('true', cursor)) {
      cursor += 4
      return
    }
    if (text.startsWith('false', cursor)) {
      cursor += 5
      return
    }
    if (text.startsWith('null', cursor)) {
      cursor += 4
      return
    }
    const number = text.slice(cursor).match(/^-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?/)
    if (number) {
      cursor += number[0].length
      return
    }
    throw new Error('invalid JSON value')
  }
  const parseObject = (): void => {
    cursor += 1
    skipWhitespace()
    const keys = new Set<string>()
    if (text[cursor] === '}') {
      cursor += 1
      return
    }
    while (cursor < text.length) {
      skipWhitespace()
      const key = parseJsonString(text, cursor)
      cursor = key.next
      if (keys.has(key.value)) throw new PluginContractError(`duplicate JSON object key: ${key.value}`, 'INVALID_JSON')
      keys.add(key.value)
      skipWhitespace()
      if (text[cursor++] !== ':') throw new Error('invalid JSON object')
      parseValue()
      skipWhitespace()
      if (text[cursor] === '}') {
        cursor += 1
        return
      }
      if (text[cursor++] !== ',') throw new Error('invalid JSON object')
    }
    throw new Error('unterminated JSON object')
  }
  const parseArray = (): void => {
    cursor += 1
    skipWhitespace()
    if (text[cursor] === ']') {
      cursor += 1
      return
    }
    while (cursor < text.length) {
      parseValue()
      skipWhitespace()
      if (text[cursor] === ']') {
        cursor += 1
        return
      }
      if (text[cursor++] !== ',') throw new Error('invalid JSON array')
    }
    throw new Error('unterminated JSON array')
  }
  parseValue()
  skipWhitespace()
  if (cursor !== text.length) throw new Error('trailing JSON data')
}

export function parseStrictJson(text: string, label = 'JSON'): unknown {
  if (text.charCodeAt(0) === 0xfeff) fail(`${label} must not start with UTF-8 BOM`, 'INVALID_JSON')
  try {
    assertUniqueJsonKeys(text)
  } catch (error) {
    if (error instanceof PluginContractError) throw error
    fail(`${label} is not valid: ${error instanceof Error ? error.message : String(error)}`, 'INVALID_JSON')
  }
  try {
    return JSON.parse(text) as unknown
  } catch (error) {
    if (error instanceof PluginContractError) throw error
    fail(`${label} is not valid: ${error instanceof Error ? error.message : String(error)}`, 'INVALID_JSON')
  }
}

export function parseManifestJson(text: string): Record<string, unknown> {
  const parsed = parseStrictJson(text, 'manifest JSON')
  if (!isRecord(parsed)) fail('manifest must be a JSON object')
  return parsed
}

export function parseExecutionPolicyJson(text: string): ExecutionPolicy {
  return parseExecutionPolicy(parseStrictJson(text, 'execution policy JSON'))
}

export const PLUGIN_ERROR_CODES = [
  'CAPABILITY_DENIED',
  'METHOD_NOT_FOUND',
  'INVALID_ARGUMENT',
  'WORKSPACE_SCOPE_VIOLATION',
  'USER_CANCELLED',
  'TIMEOUT',
  'BACKEND_UNAVAILABLE',
  'PLUGIN_STOPPING',
  'STORAGE_QUOTA_EXCEEDED',
  'RESOURCE_LIMIT',
  'INTERNAL_ERROR',
] as const

export type PluginErrorCode = (typeof PLUGIN_ERROR_CODES)[number]

export class PluginError extends Error {
  constructor(
    readonly code: PluginErrorCode,
    message: string,
    readonly details?: JsonValue
  ) {
    super(message)
    this.name = 'PluginError'
  }
}

export interface PublicMethodParams extends EditorFilesystemParams, EditorAiParams, AiTerminalParams, EditorNativeParams, GitCapabilityParams, GitAccountParams, IssueParams, EditorPreferenceParams, AgentsParams, PluginsParams, WebParams, SecretsParams, AgentNotifyParams, AgentConfirmParams, AiCliAgentParams, GroupChatParams {
  'ui.openFilePicker': FilePickerRequest
  'fs.readFile': { path: string; encoding?: string; selectionGrant?: string }
  /** `encoding: 'base64'` (Navide 0.2.40+) writes binary: `content` is the base64 text of the bytes. */
  'fs.writeFile': { path: string; content: string; encoding?: string; expectedMtime?: number; selectionGrant?: string }
  'fs.readImage': { path: string; selectionGrant?: string }
  'fs.listDirectory': { path: string; showHidden?: boolean }
  'fs.listFilesFlat': { query?: string; maxResults?: number }
  'fs.queryFiles': {
    query: string
    matchOn?: 'name' | 'path'
    mode?: 'substring' | 'subsequence' | 'glob'
    exclude?: string[]
    respectGitignore?: boolean
    includeHidden?: boolean
    includeNoiseDirs?: boolean
    limit?: number
    cursor?: string
  }
  'fs.glob': { pattern: string }
  'fs.stat': { path: string; selectionGrant?: string }
  'fs.statPath': { path: string; selectionGrant?: string }
  'ui.openInEditor': { path: string; line?: number; column?: number }
  'ui.openPlansWindow': { path: string }
  'ui.shareCaps': Record<string, never>
  'ui.shareCreate': { path: string; ttlSeconds?: number; requireLogin?: boolean; sendToChat?: boolean; chatId?: string }
  'ui.shareChatTargets': Record<string, never>
  'ui.openExternal': { url: string }
  'ui.getLocale': Record<string, never>
  'aiCli.listProfiles': { terminalView?: boolean }
  'aiCli.startSession': { profileId: string; requestId?: string; cols: number; rows: number; yolo?: boolean; persistView?: boolean }
  'aiCli.resumeSession': { cols: number; rows: number; persistView?: boolean }
  'aiCli.cancelStart': { requestId: string }
  'aiCli.reattachSession': { sessionId: string; cols: number; rows: number }
  'aiCli.sendInput': { sessionId: string; data: string }
  'aiCli.resizeSession': { sessionId: string; cols: number; rows: number }
  'aiCli.redrawSession': { sessionId: string; cols: number; rows: number }
  'aiCli.interruptSession': { sessionId: string }
  'aiCli.stopSession': { sessionId: string; force: boolean }
  'shell.run': { command: string }
  'storage.get': { scope: StoragePartitionScope; key: string }
  'storage.set': { scope: StoragePartitionScope; key: string; value: JsonValue }
  'storage.delete': { scope: StoragePartitionScope; key: string }
}

export interface PublicMethodResults extends EditorFilesystemResults, EditorAiResults, AiTerminalResults, EditorNativeResults, GitCapabilityResults, GitAccountResults, IssueResults, EditorPreferenceResults, AgentsResults, PluginsResults, WebResults, SecretsResults, AgentNotifyResults, AgentConfirmResults, AiCliAgentResults, GroupChatResults {
  'ui.openFilePicker': { opened: boolean }
  'fs.readFile': {
    content: string
    ok?: boolean
    error?: string
    encoding?: string
    bom?: boolean
    mtime?: number
    is_binary?: boolean
    is_image?: boolean
    size?: number
    ext?: string
  }
  'fs.writeFile': { ok: boolean; error?: string; mtime?: number; conflict?: boolean }
  'fs.readImage': { ok: boolean; data_url?: string; mime?: string; size?: number; error?: string }
  'fs.listDirectory': {
    entries: Array<{ name: string; kind: 'file' | 'directory'; rel_path?: string; is_dir?: boolean; is_hidden?: boolean; is_noise?: boolean }>
    ok?: boolean
    truncated?: boolean
    error?: string
  }
  'fs.listFilesFlat': { files?: string[]; ok?: boolean; truncated?: boolean; error?: string }
  'fs.queryFiles': {
    ok: boolean
    files?: Array<{ path: string; name: string; matchSpans: Array<[number, number]>; size: number; mtime: number }>
    nextCursor?: string
    gitignoreApplied?: boolean
    listingTruncated?: boolean
    timedOut?: boolean
    error?: string
  }
  'fs.glob': { paths: string[] }
  'fs.stat': { kind: 'file' | 'directory'; size: number; modifiedAt: string }
  'fs.statPath': { exists: boolean }
  'ui.openInEditor': { opened: boolean }
  'ui.openPlansWindow': { opened: boolean }
  'ui.shareCaps': { ok: true } | { ok: false; code: string; message: string }
  'ui.shareCreate':
    | { ok: true; link: { linkId: string; url: string; expiresAt: string; masked: Array<{ line: number; category: string; action: string }> } }
    | { ok: false; code: string; message: string; reason?: string }
  'ui.shareChatTargets':
    | { ok: true; chats: Array<{ chatId: string; platform: string; name: string }> }
    | { ok: false; code: string; message: string }
  'ui.openExternal': { opened: boolean }
  /** The interface language now in effect, a BCP 47 tag such as `en-US` (Navide 0.2.40+). */
  'ui.getLocale': { locale: string }
  'aiCli.listProfiles': { profiles: Array<{ id: string; label: string; fullScreenTui?: boolean; bracketedPaste?: boolean; shiftEnterSequence?: string }> }
  'aiCli.startSession': { sessionId: string }
  'aiCli.resumeSession': { sessionId: string; profileId: string } | null
  'aiCli.cancelStart': Record<string, never>
  'aiCli.reattachSession': { sessionId: string }
  'aiCli.sendInput': Record<string, never>
  'aiCli.resizeSession': Record<string, never>
  'aiCli.redrawSession': Record<string, never>
  'aiCli.interruptSession': Record<string, never>
  'aiCli.stopSession': Record<string, never>
  /** stdout and stderr are cut at 8000 characters each; `truncated` and the
   *  full UTF-8 sizes say so (`stderrBytes` only when stderr was cut). */
  'shell.run': {
    exitCode: number; stdout: string; stderr: string
    truncated?: boolean; stdoutBytes?: number; stderrBytes?: number
  }
  'storage.get': StorageGetResult
  'storage.set': null
  'storage.delete': boolean
}

export type PublicMethod = keyof PublicMethodParams
export type Params<M extends PublicMethod> = PublicMethodParams[M]
export type Result<M extends PublicMethod> = PublicMethodResults[M]

export interface PublicEventPayloads extends EditorAiEvents, EditorNativeEvents, EditorPreferenceEvents, GitCredentialEvents, AgentsEventPayloads, GroupChatEventPayloads, WebEventPayloads {
  /** UI notification for a write to this receiver's own selected snapshot. */
  'ui.pluginStorageChanged': { scope: StoragePartitionScope; key: string; value: JsonValue; deleted: boolean }
  /** The interface switched language; `locale` is what `ui.getLocale` now returns (Navide 0.2.40+). */
  'ui.localeChanged': { locale: string }
  'workspace.filesChanged': {
    changes: Array<{ path: string; kind: 'created' | 'changed' | 'deleted' }>
  }
  /** The bound workspace opened in this Navide session (Navide 0.2.53+, API 1.5.0). */
  'workspace.opened': Record<string, never>
  'aiCli.output': { sessionId: string; data: string }
  'aiCli.exited': { sessionId: string; exitCode: number | null }
}

export type PublicEvent = keyof PublicEventPayloads
export type Payload<E extends PublicEvent> = PublicEventPayloads[E]

export interface Disposable {
  dispose(): void
}

export { manifestV2Schema, capabilitiesV1, executionPolicyV1Schema }
export { PLUGIN_API_VERSION, isPluginApiSupported, pluginApiMajor } from './apiVersion.js'
