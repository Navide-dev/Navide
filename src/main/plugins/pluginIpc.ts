// IPC surface for the Extensions view: list installed plugins, search the
// marketplace, and drive the verified install / remove flow. The security
// chain lives in `pluginInstaller` (download → digest → signature → scope →
// zip-slip); this module only wires it to `ipcMain` and the loader registry.
//
// Install is two-step so the renderer can interpose a trust confirmation for
// sensitive (fs/aiCli/shell) capabilities or native backend code:
// `plugins:prepareInstall` downloads +
// verifies and returns the trust facts WITHOUT writing to disk; the renderer
// shows the warning, then `plugins:commitInstall` writes the verified package.
// Download bytes never cross to the renderer — the prepared package is held
// main-side, keyed by id, until commit.

import { app, BrowserWindow, ipcMain, type IpcMainInvokeEvent } from 'electron'
import { backendCallAddress } from './pluginActivity'
import { existsSync, lstatSync, mkdirSync, readFileSync, realpathSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { dirname, isAbsolute, join, resolve } from 'node:path'
import {
  prepareInstall,
  prepareLocalInstall,
  stageInstallCandidate,
  commitInstallTransaction,
  removePlugin,
  isUpdateAvailable,
  defaultInstallerDeps,
  InstallError,
  localVersionAlreadyInstalled,
  type PreparedInstall,
  type InstallerTrustConfig,
} from './pluginInstaller'
import { developerRegistryDownload, developerRegistryFetch, registryError } from './developerAccount'
import { readBodyCapped } from './readBodyCapped'
import { fetchWithIdleTimeout } from './idleTimeoutFetch'
import type { DeveloperCallResult } from '../../shared/marketplaceDeveloper'
import { OFFICIAL_REGISTRY_API_URL } from '../../shared/marketplaceDeveloper'
import { registryClockRefusal, type RegistryClockRefusal } from '../../shared/registryClock'
import {
  sensitiveCapabilities,
  assertRegistryUrlAllowed,
  isOfficialPluginId,
  sha256Hex,
} from './pluginVerify'
import type { RegistryPackageEnvelope, RegistryTrustMetadata } from './pluginRegistryTrust'
import { verifyRegistryPackageTrust, verifyRegistryTrustMetadata } from './pluginRegistryTrust'
import {
  loadOfficialRegistryRootKey,
  resolveMarketplaceRegistryRoot,
} from './pluginRegistryRootApproval'
import {
  loadPluginDir,
  manifestCapabilities,
  manifestToInstalledPackageSummary,
  type PluginActivationCatalogEntry,
} from './installedPlugins'
import { isManifestV2, manifestHasViews, parseInstalledManifest } from './pluginManifest'
import { parseManifestJson } from './pluginManifestJson'
import { isValidManifestV2PluginId } from './pluginManifestV2'
import { PluginPublisherTrustStore } from './pluginPublisherTrust'
import {
  readRegistryReceiptArtifact,
  readRegistryReceiptChannel,
  readRegistryReceiptExpiresAt,
  readRegistryTrustSnapshot,
  discoverInstalledRegistryPackageIds,
  verifyInstalledRegistryPackage,
  writeRegistryTrustSnapshot,
  REGISTRY_ARTIFACT_NAME,
  REGISTRY_RECEIPT_NAME,
  REGISTRY_TRUST_SNAPSHOT_NAME,
  assertRegistryTrustSnapshotDoesNotRollback,
  registryReceiptFromEvidence,
  type InstalledTrustDecision,
  type RegistryInstallReceipt,
} from './pluginInstalledTrust'
import { swapRegistryReceipt } from './pluginReceiptPromotion'
import { pluginDeveloperModeEnabled } from './pluginDeveloperMode'
import { developerPermissionsDigest, PluginDeveloperModeStore, type DeveloperModeIntegrity } from './pluginDeveloperModeStore'
import { folderFingerprint } from './pluginFolderFingerprint'
import {
  PluginDeveloperFolderMetaStore,
  type DeveloperFolderLoadedBy,
  type DeveloperFolderLoadTrigger,
} from './pluginDeveloperFolderMeta'
import { watchDeveloperFolder, type FolderWatch, type WatchDeveloperFolder } from './pluginDeveloperWatch'
import {
  currentPluginHostTarget,
  isPluginTargetCompatible,
  selectPluginArtifact,
  UNIVERSAL_PLUGIN_TARGET,
} from './pluginTarget'
import { assertEngineCompatible, isEngineCompatible, minNavideVersion } from './pluginEngineCompat'
import { compareSemver } from './pluginManifestV2'
import { MAX_EXTENSION_PACK_MEMBERS } from '../../../packages/plugin-contracts/src/index'
import { PluginPrereleaseStore } from './pluginPrereleaseStore'
import { PluginTestplaceStore, testplaceJoinVia, type TestplaceJoinVia } from './pluginTestplaceStore'
import {
  forgetKeptNativeBackendDataSource,
  inspectNativeBackendData,
  keptNativeBackendDataSource,
  latestSetAsideNativeBackendData,
  recordedNativeBackendDataSource,
  recordKeptNativeBackendDataSource,
  reattachNativeBackendData,
  removeNativeBackendData,
  returnReattachedNativeBackendData,
  setAsideNativeBackendData,
} from './pluginNativeBackendData'
import { packOnlyMembers, PluginPackStore, type InstalledPackRecord } from './pluginPackStore'
import type {
  BackgroundAiSession,
  FrontendPluginManager,
  PluginLaunchDescriptor,
  PluginPackageRestartTransaction,
} from './frontendPluginManager'
import { BUILTIN_PLUGIN_NAMES, isReservedPluginId } from './frontendPluginManager'
import { agentInitiatorFor, answerPluginAgentAction, type PluginAgentActionNotice, type PluginAgentRequester } from './pluginAgentAction'
import { refreshBundledOfficialPlugins, type BundledRefreshOutcome } from './bundledOfficialRefresh'
import type { ContributionIcon } from './pluginContributionIcon'
import type { BackendCallConcurrency, BackendResourceUsage } from './pluginBackendHost'
import {
  type PluginStopRecord,
  type PluginStopSummary,
  PLUGIN_AUTO_PAUSE_THRESHOLDS,
  type PluginAutoPauseNotice,
  type PluginAutoPauseRule,
  type PluginGlobalStopRecord,
  type PluginGlobalStopSwitches,
  type PluginStopVia,
} from '../../shared/pluginStop'
import { PluginCapabilityGrantStore } from './pluginCapabilityGrantStore'
import { PluginNetworkStrictStore } from './pluginNetworkStrictStore'
import { PluginGuardMasterStore } from './pluginGuardMasterStore'
import { PluginDisabledStore } from './pluginDisabledStore'
import { PluginDisableSourceStore, type DisableSource, type DisablingAgent } from './pluginDisableSource'
import { PluginGlobalStopStore } from './pluginGlobalStopStore'
import { PluginNotifySwitchStore } from './agentNotify'
import { GitAccountUseConsentStore } from './pluginUserConsent'
import { answerMarketplaceQuery, MarketplaceHttpError, rowCard } from './marketplaceQuery'
import type { PluginIdStoreStatus } from './pluginFactoryOptOutStore'
import { PluginActivationSelector, type PluginPackageSelection } from './pluginActivationSelector'
import type { HostCapabilityGrant } from './pluginCapabilityBroker'
import {
  copyManifestPermissionsSummary,
  type ManifestPermissionsSummary,
  type PackageVersionGrantSummary,
} from '../../shared/executionPolicy'
import {
  parsePluginActivityOverview,
  parsePluginActivityReport,
  type PluginActivityOverview,
  type PluginActivityReport,
  type PluginActivityReportRequest,
} from '../../shared/pluginActivity'
import {
  computeDisclosure,
  diffDisclosure,
  disclosureItems,
  type DisclosureDiff,
  type DisclosureManifestInput,
  type DisclosureRiskLevel,
  type ManifestDisclosure,
} from '../../shared/pluginDisclosure'
import { cardRiskLevel, networkHostMatches, type ScanItem, type ScanReport } from '../../shared/pluginDisclosureScan'
import type { LocalPackageQueryReport } from '../../shared/pluginAgentTools'
import { pluginSourceFromLegacyProvenance, type LocalInstallDetails, type PluginSource } from '../../shared/pluginSource'
import { PluginInstallScanStore } from './pluginInstallScanStore'
import { pluginStorageDirName } from './pluginStorage'
import { rescanFinding } from './pluginRescanNotice'
import { createLocalTrustRecord, localTakedownDecision, readLocalTrustRecord, writeLocalTrustRecord } from './pluginLocalTrust'
import { secretsIdentity } from './pluginSecrets'
import { PackageStagingStore } from './pluginStagingStore'
import {
  agentPackagePath,
  packageLocalFolder,
  validateLocalBytes,
  validateLocalPackage,
  type LocalPackageToolDeps,
} from './pluginLocalPackageTools'
import {
  LOCAL_INSTALL_TRUST_PATH,
  LOCAL_SIGNATURE_SUFFIX,
  digestBlock,
  readLocalInstallTrust,
  recordedSignatureState,
  writeLocalInstallTrust,
} from './pluginLocalInstallTrust'
import { canonicalArchivePath } from './pluginPathPolicy'
import {
  DigestBlockNoticeStore,
  digestBlockAction,
  recordDigestBlock,
  type DigestBlockChoice,
  type DigestBlockPrompt,
  type LocalDigestBlock,
} from './pluginDigestBlock'
import type { LocalBlockReason } from './pluginLocalInstallTrust'
import {
  forgetLocalTrustRecords,
  isLocalInstalledPackage,
  localTrustRecordFor,
  localTrustRecordPath,
  promoteLocalCandidateRecord,
  retainActiveLocalRecordAsPrevious,
  swapLocalRecordsForRollback,
  verifyLocalInstalledPackage,
} from './pluginLocalInstall'

/** Development-only endpoint. It is intentionally not the official Registry
 * identity: a local Registry must establish trust through root approval. */
const DEV_MARKETPLACE_URL = 'http://localhost:8787'
/** App-shipped Official Registry identity. A normalized match is always
 * resolved through the independent packaged root pin and cannot be downgraded
 * by approval. The path is part of the identity: the Registry API is served
 * under the `/registry` prefix of the Navide server host, and stays there
 * although its website moved to marketplace.navide.dev and the account site. */
export const OFFICIAL_MARKETPLACE_URL = OFFICIAL_REGISTRY_API_URL

/** Packaged builds talk to the Official Registry; development builds keep the
 * local Registry. `AGENT_TEAM_MARKETPLACE_URL` overrides both. */
function defaultMarketplaceUrl(): string {
  return app.isPackaged ? OFFICIAL_MARKETPLACE_URL : DEV_MARKETPLACE_URL
}

/** Card K4 (D6): whether this Host honors `AGENT_TEAM_MARKETPLACE_URL` and
 * `AGENT_TEAM_REGISTRY_ROOT_APPROVAL_FILE`. A development build always does;
 * a packaged build only while the user's Developer Mode switch is on, which
 * the Host supplies at startup. Until it does, a packaged build ignores both. */
let marketplaceOverridesAllowed: () => boolean = () => !app.isPackaged

export function setMarketplaceOverridesAllowed(allowed: () => boolean): void {
  marketplaceOverridesAllowed = allowed
}

function marketplaceOverride(
  name: 'AGENT_TEAM_MARKETPLACE_URL' | 'AGENT_TEAM_REGISTRY_ROOT_APPROVAL_FILE',
): string | undefined {
  return marketplaceOverridesAllowed() ? process.env[name] : undefined
}

/** Resolve the marketplace registry URL, enforcing the transport policy
 *  (production forbids plaintext http except loopback). Throws before any
 *  fetch when the configured URL is disallowed. */
export function resolveConfiguredMarketplace(
  explicitTrust?: InstallerTrustConfig
): { registryUrl: string; trust: InstallerTrustConfig } {
  if (explicitTrust) {
    const registryUrl = marketplaceOverride('AGENT_TEAM_MARKETPLACE_URL') ?? defaultMarketplaceUrl()
    assertRegistryUrlAllowed(registryUrl, app.isPackaged)
    return {
      registryUrl,
      trust: {
        ...explicitTrust,
        registryAuthority: explicitTrust.registryAuthority ?? 'self-hosted',
        officialRegistryUrl: explicitTrust.officialRegistryUrl ?? OFFICIAL_MARKETPLACE_URL,
        expectedTarget: explicitTrust.expectedTarget ?? currentPluginHostTarget(),
      },
    }
  }
  const resolved = resolveMarketplaceRegistryRoot({
    registryUrlOverride: marketplaceOverride('AGENT_TEAM_MARKETPLACE_URL'),
    defaultRegistryUrl: defaultMarketplaceUrl(),
    officialRegistryUrl: OFFICIAL_MARKETPLACE_URL,
    officialRootPublicKey: loadOfficialRegistryRootKey(process.resourcesPath),
    approvalFile: marketplaceOverride('AGENT_TEAM_REGISTRY_ROOT_APPROVAL_FILE'),
  })
  assertRegistryUrlAllowed(resolved.registryUrl, app.isPackaged)
  return {
    registryUrl: resolved.registryUrl,
    trust: {
      pinnedRegistryRootKey: resolved.rootPublicKey,
      registryAuthority: resolved.authority,
      officialRegistryUrl: OFFICIAL_MARKETPLACE_URL,
      expectedTarget: currentPluginHostTarget(),
    },
  }
}

interface InstalledSummary {
  id: string
  /** The manifest's `name`, when the plugin is loaded. */
  displayName?: string
  requires: string[]
  sensitive: string[]
  packageVersion?: string
  manifestPermissions?: ManifestPermissionsSummary
  packageVersionGrant?: PackageVersionGrantSummary | null
  provenance?: 'official-registry' | 'developer-local-unpacked' | 'factory-bundled'
  /** Source and review state; see `shared/pluginSource.ts`. */
  source?: PluginSource
  /** Registry-signed expiry; present only when `source` is `testplace`. */
  expiresAt?: string
  /** How the user joined that test, when recorded; `source` testplace only. */
  testplaceVia?: TestplaceJoinVia
  /** A3, a local file only: `verified` while the vetted publisher key that
   * signed it is active, `revoked` once the Registry revoked it. */
  localSignature?: 'verified' | 'revoked'
  /** Decision d5, a local file only: Navide blocked the `.vsix` it was
   * installed from since; `reason` null when the list names none. */
  digestBlock?: { reason: LocalBlockReason | null }
  /** DX 9.4 A1, a local file only: its SHA-256 and install time. */
  localInstall?: LocalInstallDetails
  warning?: string
  pendingCandidateVersion?: string
  rollbackKind?: 'factory' | 'previous'
  rollbackToVersion?: string
  /** L4: the rollback target is a kept file version; going back asks again. */
  rollbackNeedsConsent?: true
  /** Lowest Navide release the installed version needs (label only). */
  minNavideVersion?: string
  /** False when this Navide release is older than that; the Host still runs
   *  the package — the Extensions page only labels it. */
  engineCompatible?: boolean
  /** The user's per-extension "Get pre-releases" switch (default off). */
  getsPrereleases?: boolean
  /** The user's "Disabled" switch; present only on rows it applies to. */
  disabled?: boolean
  /** C1: the user's "Only allow declared network hosts" switch (default off:
   *  an undeclared host is allowed and recorded); present with `disabled`. */
  networkStrict?: boolean
  /** P2: present while the package is disabled by a stop: where the stop came
   *  from and its activity then, shown before it is enabled again. */
  stopRecord?: PluginStopRecord
  /** P4: present when the installed manifest declares `agentNotify`: the
   *  user's "Notify agent panes" switch (off by default). */
  notifyAgents?: boolean
}

/** S8 LOW-R3-1: a stuck Registry delays no trust refresh longer than this. */
export const TESTPLACE_WITHDRAWAL_TIMEOUT_MS = 10_000
export const MARKETPLACE_FETCH_TIMEOUT_MS = 15_000

/** One test the user joined (plugins:testplaceList). */
export interface TestplaceListing {
  id: string
  namespace: string
  name: string
  displayName: string | null
  description: string | null
  publisher: string
  /** How the user joined, when this App recorded it. */
  via: TestplaceJoinVia | null
  versions: Array<{ version: string; target: string; expiresAt: string | null; installable: boolean; compatible: boolean | null }>
}

/** D3: an installed Testplace build stopped because it expired. */
export interface ExpiredTestplaceBuild {
  id: string
  version: string | null
  expiresAt: string | null
  /** Present when it can be kept: it fails on its expiry alone. */
  artifactDigest?: string
  canKeep: boolean
  /** Its developer or Navide took it back (S8 T-MED-1); never kept. */
  withdrawn?: true
  /** Why "keep using" is not offered: taken back, or why the Registry could
   *  not confirm it was not (S8 LOW-R3-2). */
  keepRefusal?: TestplaceKeepRefusal
}

/** Why an expired test build cannot be kept (each has its own advice). */
export type TestplaceKeepRefusal = 'withdrawn' | 'signed-out' | 'not-a-tester' | 'registry-outdated' | 'unreachable'
type TestplaceWithdrawalState = 'live' | TestplaceKeepRefusal

export interface FactoryPackageSummary {
  id: string
  version: string | null
  active: boolean
  optedOut: boolean
  /** The user's Disabled switch for this built-in. */
  disabled?: boolean
  /** Removed by an earlier Navide version, which deleted its stored data; the
   *  upgrade turned that removal into Disabled. */
  dataDeletedByEarlierRemoval?: boolean
}

const MARKETPLACE_SORTS = new Set(['updated', 'downloads', 'rating'])
const MARKETPLACE_CATEGORY_RE = /^[a-z0-9][a-z0-9-]{0,39}$/

/**
 * Newest non-yanked version with an artifact this Host can install. The
 * Registry's `latest_version` ignores targets, so a platform-only release for
 * another OS must not count as an installable update here. With `appVersion`,
 * a version whose `engines.navide` this Navide release does not meet is
 * skipped too (an unknown requirement is not). A pre-release (`2.5.0-beta.1`)
 * counts only with `includePrerelease`, the user's per-extension opt-in.
 */
function newestInstallableVersion(
  versions: ReadonlyArray<{
    version?: unknown
    target?: unknown
    yanked?: unknown
    engines_navide?: unknown
  }>,
  hostTarget: string,
  appVersion?: string,
  includePrerelease = false
): string | null {
  let newest: string | null = null
  for (const row of versions) {
    if (row.yanked === true || typeof row.version !== 'string') continue
    if (!includePrerelease && isPrereleaseVersion(row.version)) continue
    if (!isPluginTargetCompatible(row.target, hostTarget)) continue
    if (appVersion !== undefined && isEngineCompatible(row.engines_navide, appVersion) === false) continue
    if (newest === null || isUpdateAvailable(newest, row.version)) newest = row.version
  }
  return newest
}

/** SemVer prerelease suffix ⇒ pre-release channel (build metadata is not one). */
export function isPrereleaseVersion(version: string): boolean {
  return version.split('+', 1)[0].includes('-')
}

/** Source and review state of an installed package: its own `source` when a
 * loader set one, else read from the legacy provenance it carries and, for a
 * Registry install, the channel in its signed envelope. */
function installedSource(
  summary: {
    provenance?: 'official-registry' | 'developer-local-unpacked' | 'factory-bundled'
    source?: PluginSource
    packageVersion?: string
  },
  registryChannel?: string
): PluginSource | undefined {
  return summary.source ?? pluginSourceFromLegacyProvenance(
    summary.provenance,
    summary.packageVersion !== undefined && isPrereleaseVersion(summary.packageVersion),
    registryChannel
  )
}

/** The list card's disclosure and scan (plan B D1) from a Registry listing
 * item: display data, kept only when well formed and naming that item's
 * package and latest version (the MCP card's rule), else both null. */
function listingDisclosure(item: Record<string, unknown>): {
  disclosure: ManifestDisclosure | null
  scan: ScanReport | null
  listRisk: ListRisk | null
} {
  const id = `${String(item.namespace)}.${String(item.name)}`
  const card = rowCard(item, id, typeof item.latest_version === 'string' ? item.latest_version : '')
  return {
    disclosure: card?.manifest ?? null,
    scan: card?.scan ?? null,
    listRisk: card ? listRisk(cardRiskLevel(card.manifest, card.scan), item.risk_by_target) : null,
  }
}

const RISK_ORDER: readonly DisclosureRiskLevel[] = ['low', 'medium', 'high', 'highest']

/** What the installed manifest declares, for `declaredUnused` (contract 5.1).
 *  A backend method is keyed `backend.<method>`: a frontend's calls to its own
 *  backend (plugin:backend:call) are recorded under that address (#374). */
export function declaredForActivity(disclosure: ManifestDisclosure): NonNullable<PluginActivityReportRequest['declared']> {
  const out: NonNullable<PluginActivityReportRequest['declared']> = []
  for (const item of disclosureItems(disclosure)) {
    if (item.kind === 'system' || item.kind === 'shell' || item.kind === 'agentTool' || item.kind === 'networkHost') {
      out.push({ kind: item.kind, key: item.key })
    } else if (item.kind === 'backendMethod') {
      out.push({ kind: 'backendMethod', key: backendCallAddress(item.key) })
    }
  }
  return out
}

/** The level a list card shows (D-f): the highest of this App's own
 * `cardRiskLevel` and every platform's level the Registry lists, so the card
 * never reads lower than what some platform installs; `variesByPlatform` when
 * the platforms differ. The detail page and the consent dialog keep this
 * platform's own level. A malformed `risk_by_target` is ignored whole. */
export interface ListRisk {
  level: DisclosureRiskLevel
  variesByPlatform: boolean
}

function listRisk(own: DisclosureRiskLevel, byTarget: unknown): ListRisk {
  const listed = jsonObjectOrNull(byTarget)
  const levels = listed ? Object.values(listed) : []
  const valid = levels.length > 0 && levels.every((level) => RISK_ORDER.includes(level as DisclosureRiskLevel))
  const platform = valid ? (levels as DisclosureRiskLevel[]) : []
  const highest = [own, ...platform].reduce((a, b) => (RISK_ORDER.indexOf(b) > RISK_ORDER.indexOf(a) ? b : a))
  return { level: highest, variesByPlatform: new Set(platform).size > 1 }
}

/** A Registry-supplied JSON object (disclosure data), or null for anything
 * else. Display data only: install re-verifies the signed disclosure in
 * prepareInstall. */
function jsonObjectOrNull(value: unknown): Record<string, unknown> | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null
}

/** A Registry-supplied link, kept only when it is an https URL. */
function httpsLink(value: unknown): string | null {
  if (typeof value !== 'string' || value.length > 2048) return null
  try {
    return new URL(value).protocol === 'https:' ? value : null
  } catch {
    return null
  }
}

/** Largest icon the Marketplace will display; bigger ones fall back to the
 *  letter placeholder. */
export const MARKETPLACE_ICON_MAX_BYTES = 256 * 1024
/** Largest screenshot the detail page will display; bigger ones are left out. */
export const MARKETPLACE_SCREENSHOT_MAX_BYTES = 2 * 1024 * 1024
/** Screenshots the detail page shows at most. */
const MARKETPLACE_SCREENSHOT_LIMIT = 8
const VERIFIED_DOMAIN_RE = /^(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/i
const ICON_PATH_RE = /^[A-Za-z0-9_-][A-Za-z0-9._-]*(?:\/[A-Za-z0-9_-][A-Za-z0-9._-]*)*$/

/** Raster type by magic bytes; the Registry's Content-Type is not trusted. */
function sniffIconMime(bytes: Uint8Array): string | null {
  const starts = (sig: number[], at = 0): boolean => sig.every((b, i) => bytes[at + i] === b)
  if (starts([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])) return 'image/png'
  if (starts([0xff, 0xd8, 0xff])) return 'image/jpeg'
  if (starts([0x47, 0x49, 0x46, 0x38])) return 'image/gif'
  if (starts([0x52, 0x49, 0x46, 0x46]) && starts([0x57, 0x45, 0x42, 0x50], 8)) return 'image/webp'
  return null
}

/** Validate one Registry URL path segment supplied by the renderer. */
function marketplacePathSegment(value: unknown): string {
  if (typeof value !== 'string' || value.length === 0 || value.length > 128) {
    throw new Error('invalid marketplace extension identifier')
  }
  return encodeURIComponent(value)
}

export interface PackMemberSummary {
  id: string
  /** ready: will be offered for install; installed: already on this device;
   *  missing: not in the Registry; nested: itself a pack (refused);
   *  unavailable: no artifact for this platform; incompatible: needs a newer
   *  Navide; error: the Registry could not be read for it. */
  status: 'ready' | 'installed' | 'missing' | 'nested' | 'unavailable' | 'incompatible' | 'error'
  display_name: string | null
  version: string | null
  capabilities: string[]
  sensitive_capabilities: string[]
  min_navide_version: string | null
}

export interface PluginUpdateInfo {
  id: string
  namespace: string
  name: string
  installedVersion: string
  latestVersion: string
  /** Plan B D2 badge: whether the latest version adds permissions, from the
   *  Registry's listing (unverified; prepareInstall computes the binding diff
   *  from the package itself). Absent when the listing carries no disclosure. */
  permissionChange?: 'more' | 'same'
}

export type DeveloperFolderEvent =
  | { pluginId: string; kind: 'reloaded' }
  | { pluginId: string; kind: 'needs-consent' }
  /** `running`: whether a version of the folder still runs (the previous one
   *  when the new one did not load), so the card says what runs. */
  | { pluginId: string; kind: 'reload-failed'; error: string; running: boolean }

export interface PluginTrustRefreshController {
  refreshRegistryTrust(): Promise<{
    decisions: Array<{ pluginId: string; action: 'allow' | 'quarantine'; reason?: string }>
    activationCatalog: ReturnType<FrontendPluginManager['loadInstalledPlugins']>['activationCatalog']
  }>
  /** Detect newer installable Registry versions of installed packages and
   *  remember the answer for `plugins:pendingUpdates`. Detection only.
   *  Rejects when the Registry did not answer for some package, after
   *  remembering the merged answer (those packages keep their last update). */
  checkUpdates(): Promise<PluginUpdateInfo[]>
  /** P3: stage newer official Marketplace versions of bundled plugins that
   *  disclose exactly what the bundled copy does, for the next launch; the
   *  others join the update list. Never throws for one plugin. */
  refreshBundledOfficial(): Promise<BundledRefreshOutcome[]>
  /** D-f: rescans of installed versions that found new items since the last
   *  call, each reported once. Notice only. */
  takeRescanNotices(): PluginRescanNotice[]
  /** Run one periodic pass (trust refresh, bundled refresh, update check) so
   *  that each extension's Registry detail is read once and shared; a read
   *  that failed is not shared. Results are the same as reading per step. */
  shareExtensionDetails<T>(run: () => Promise<T>): Promise<T>
  /** Card K4: at startup, load the developer folders the user consented to,
   *  when Developer Mode is on. A folder whose permissions or backend changed
   *  since is left unloaded until the user consents again. */
  loadDeveloperFolders(): Promise<void>
  /** At startup, promote each first install staged without Restart, exactly
   *  as Restart would; returns those that could not be (they stay staged). */
  activateStagedFirstInstalls(): Promise<Array<{ pluginId: string; version: string; reason: string }>>
  /** Packages staged beside the active one (an update waiting for Restart, or
   *  one a rollback displaced). Disclosure only. */
  stagedUpdates(): Array<{ pluginId: string; activeVersion: string; stagedVersion: string }>
  /** Put back notices no window received, to be sent after the next check. */
  restoreRescanNotices(notices: PluginRescanNotice[]): void
  /** Decision d5: refresh the local-install trust and check every local
   *  install's `.vsix` digest against it; returns the ids a security block
   *  quarantined. The one-time dialogs run after it returns. */
  revalidateLocalInstalls(): Promise<{ quarantined: string[] }>
}

/** A rescan of an installed version found these new scan items (D-f). */
export interface PluginRescanNotice {
  id: string
  version: string
  added: ScanItem[]
}

export interface PluginIpcOptions {
  /** How long the bundled-plugin Marketplace check waits for the Registry. */
  bundledRefreshTimeoutMs?: number
  /** Deadline for every Marketplace Registry read; tests shorten it. */
  marketplaceFetchTimeoutMs?: number
  /** How long a Testplace withdrawal check may take before it counts as
   *  unreachable (S8 LOW-R3-1); tests shorten it. */
  testplaceWithdrawalTimeoutMs?: number
  /** Convert a Host-verified icon file into renderer-safe image bytes. */
  resolveContributionIcon?: (iconFile: string) => ContributionIcon | null
  verifyCommittedInstall?: (
    pluginDir: string,
    pluginId: string,
    trust: InstallerTrustConfig
  ) => InstalledTrustDecision
  onActivationChange?: (change: {
    pluginId: string
    activation?: PluginActivationCatalogEntry
  }) => void
  /** Actual uninstall boundary; rollback/quarantine paths deliberately do not call this. */
  cleanupPluginStorage?: (pluginId: string) => Promise<void>
  /** `<userData>/plugin-native-backends/data`: third-party native backends keep
   *  their private data in `<root>/<pluginId>/`. Removal deletes that directory
   *  only when the caller passes `nativeBackendData: 'delete'`. */
  nativeBackendDataRoot?: string
  /** L3: a restart switched an installed plugin from one version to another
   *  (an approved update taking effect, or Restart). The main window records
   *  every switch with a one-click way back. */
  onPackageSwitched?: (notice: {
    pluginId: string
    fromVersion: string
    toVersion: string
    source: 'marketplace' | 'local-unsigned'
    at: number
    /** Set when an agent's automatic update (O1) drove the switch. */
    agent?: PluginAgentRequester
  }) => void
  /** H1: a switch between installed versions (Restart, an update taking
   *  effect, Back to) passed its readiness check and is about to drain the
   *  running views ('start'), then settled, switched or not ('end'). Lets the
   *  main window show the plugin's views as switching. */
  onPackageSwitching?: (notice: {
    pluginId: string
    toVersion: string
    phase: 'start' | 'end'
  }) => void
  /** O1: an agent's automatic update was staged but its switch failed; the
   *  old version runs again and the main window keeps a row to apply it. */
  onPackageSwitchFailed?: (notice: {
    pluginId: string
    activeVersion: string
    stagedVersion: string
    reason: string
  }) => void
  factoryPackageIds?: readonly string[]
  /** Why rolling this id back to its factory package is refused right now, or
   *  undefined when it is allowed. Checked before a rollback is offered or its
   *  views are drained. */
  factoryRollbackRefusal?: (pluginId: string) => string | undefined
  listFactoryPackages?: () => FactoryPackageSummary[]
  /** Current and peak in-flight backend calls and dropped Host event notifications per plugin; calls are never capped. */
  backendCallConcurrency?: () => BackendCallConcurrency[]
  /** Plan P5: how often the anomaly rules are checked; none (the default in
   *  tests) checks only on demand. The Host passes 30 s. */
  autoPauseIntervalMs?: number
  /** Plan P5's R4: the watchdog's unanswered resource notices. */
  resourceNotices?: () => Array<{ pluginId: string; item: string; usage: number; threshold: number }>
  /** Plan P5: a plugin was paused on an anomaly rule (the main windows are told). */
  onPluginAutoPaused?: (notice: PluginAutoPauseNotice) => void
  /** Plan P3: the third-party switches a global stop turns off (native
   *  backends, DB8, DB4) and "Resume all" puts back. */
  globalStopSwitches?: {
    read: () => PluginGlobalStopSwitches
    turnOff: () => Promise<void>
    restore: (previous: PluginGlobalStopSwitches) => Promise<void>
  }
  /** Backend children, subscriptions, Bridge requests and queue backlog, now and at the most; none are capped. */
  backendResourceUsage?: () => BackendResourceUsage
  restoreFactoryPackage?: (pluginId: string) => Promise<void> | void
  /** Host side of the Disabled switch for the built-in Plans, Git and
   *  Mini-IDE, called after the switch is recorded: drain on disable, reload
   *  on enable. Its storage, grant and package stay either way. */
  setBuiltinDisabled?: (pluginId: string, disabled: boolean) => Promise<void> | void
  /** Called after the user reset an unreadable Disabled store: the built-ins
   *  it held off are enabled again. `resumed` names them, so the Host can
   *  finish enabling each one as the Enable switch does. */
  onBuiltinSwitchReset?: (resumed: string[]) => void
  /** Runs the built-in switch and the reset, so the Host's own check of the
   *  Disabled store never interleaves with them. */
  holdBuiltinSwitch?: <T>(task: () => Promise<T>) => Promise<T>
  onFactoryPackageRemoved?: (pluginId: string) => void
  /** Load the App-bundled package and its grant after an installed package
   *  that replaced it was unregistered; the rollback path back to the factory. */
  loadFactoryPackage?: (pluginId: string) =>
    | { loaded: true; packageVersion: string; activation: PluginActivationCatalogEntry }
    | { loaded: false; reason: string }
  onPackageInstalled?: (pluginId: string) => void
  /** Host-only hidden-window preflight. The candidate must not enter catalog state. */
  preflightCandidateFrontend?: (descriptor: PluginLaunchDescriptor) => Promise<void>
  /** Host-only standalone backend health check with no production bridge route. */
  preflightCandidateBackend?: (activation: PluginActivationCatalogEntry) => Promise<void>
  /** Card K3: the Host's own file dialog, parented to the window that asked.
   * The path it returns is the only path a local install ever reads; nothing
   * the renderer sends is used as a path. Absent, installing from a file is
   * unavailable. */
  pickLocalPackageFile?: (event: IpcMainInvokeEvent) => Promise<string | null>
  /** Card K3 (D7): drop the native backend consent and the agent tool write
   * answers of a package whose source changed, so nothing carries over. */
  forgetBackendConsent?: (pluginId: string, keepInstallConsentFor?: string) => void
  /** 0.2.31: the user confirmed this version's install dialog, which
   *  discloses its native backend; its first start counts that as consent. */
  noteInstallConsent?: (pluginId: string, packageVersion: string) => void
  /** `<userData>/plugin-storage-v2`: view storage, set aside with the native
   * backend data when a package's source changes (card K3, D7). */
  pluginStorageRoot?: string
  /** H1: copy only the SDK view state (`view-state:` keys) of one version's
   * storage over the same keys of another's. Called for a switch within one
   * source only; a failure is logged and never fails the switch. */
  carryPluginViewState?: (pluginId: string, fromVersion: string, toVersion: string) => Promise<void>
  /** Card K4: the Host's own folder dialog, parented to the window that
   * asked. Absent, loading from a folder is unavailable. */
  pickDeveloperFolder?: (event: IpcMainInvokeEvent) => Promise<string | null>
  /** DESIGN-A2 G1: watch a loaded developer folder for automatic reload.
   *  Defaults to a recursive file system watch. */
  watchDeveloperFolder?: WatchDeveloperFolder
  /** DESIGN-A2 G1: an automatic reload ran (`reloaded`), stopped because the
   *  permissions or backend changed (`needs-consent`; nothing is loaded until
   *  the user consents again), or could not read the folder and kept the
   *  running version (`reload-failed`). */
  onDeveloperFolderEvent?: (event: DeveloperFolderEvent) => void
  /** A2-5 (G5): wraps the HMAC key of the Developer Mode settings (Electron
   * safeStorage in the app). Absent, the settings are not checked, as on 0.2.27. */
  developerModeIntegrity?: DeveloperModeIntegrity
  /** The static scan run on a package installed from a file (the scanner the
   * Registry and `navide-plugin scan` share). Absent, the consent dialog says
   * the scan is not available. Never decides the install. */
  scanLocalPackage?: LocalPackageScanner
  /** The running Navide release that `engines.navide` is checked against. */
  appVersion?: () => string
  /** An agent disabled or enabled an installed Marketplace package (B2-c):
   *  tell the user who, with a one-click undo. */
  onPluginAgentAction?: (notice: PluginAgentActionNotice) => void
  /** plan_set_pinned: pin or unpin one plan of a workspace in the Plans
   *  storage; null while that storage is unavailable. */
  setPlanPinned?: (workspacePath: string, relPath: string, pinned: boolean) => Promise<{ before: string[]; after: string[] } | null>
  /** Decision d5: the one-time dialog about a local install whose `.vsix`
   *  Navide blocked since; resolves to the user's choice. Absent, nobody is
   *  asked and only the list labels it. */
  promptDigestBlock?: (prompt: DigestBlockPrompt) => Promise<DigestBlockChoice>
}

/** Input of the shared static scanner: the package's files by archive path,
 * manifest.json included. Null result: the scanner does not cover it. */
export type LocalPackageScanner = (input: {
  files: ReadonlyMap<string, Uint8Array>
  artifactDigest: string
  target: string
  manifest: unknown
}) => ScanReport | null | Promise<ScanReport | null>

/** What an agent's file request staged besides the bytes (W1, S2). */
type AgentStagedMeta = { kind: 'file'; signature: string | null } | { kind: 'folder'; path: string }
/** A staged copy outlives its request (15 minutes, PLUGIN_APPROVAL_TTL_S)
 * by a minute, so a card the user can still approve always finds its copy.
 * The copies are files (PackageStagingStore), so there is no count limit
 * (review MED-5 on W1): a copy goes when the user decides or its request
 * expires, never because other requests came after it. */
const AGENT_STAGED_TTL_MS = 16 * 60 * 1000

/** The largest `<file>.sig` read: a base64 Ed25519 signature is 88 bytes. */
const MAX_SIGNATURE_BYTES = 4096

/** The `navide-plugin sign` sidecar beside a local package, or null. Only a
 * small regular file is read; a symlink or anything else is ignored. */
function readSidecarSignature(packagePath: string): string | null {
  const path = `${packagePath}${LOCAL_SIGNATURE_SUFFIX}`
  try {
    const stat = lstatSync(path)
    if (!stat.isFile() || stat.size > MAX_SIGNATURE_BYTES) return null
    return readFileSync(path, 'utf8').trim() || null
  } catch {
    return null
  }
}

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

function assertPluginRemovalTarget(pluginsRoot: string, value: unknown): string {
  if (!isValidManifestV2PluginId(value)) throw new Error('invalid plugin id')
  const root = resolve(pluginsRoot)
  const target = resolve(root, value)
  if (dirname(target) !== root) throw new Error('invalid plugin id')
  return value
}

function installedPackageVersion(
  manager: FrontendPluginManager,
  pluginsRoot: string,
  pluginId: string,
): string | null {
  const descriptorVersion = manager.getDescriptor(pluginId)?.packageVersion
  if (typeof descriptorVersion === 'string' && descriptorVersion.length > 0) {
    return descriptorVersion
  }
  try {
    const activation = loadPluginDir(join(pluginsRoot, pluginId)).activation
    return activation?.packageVersion ?? null
  } catch {
    return null
  }
}

async function revokeInstalledPackageRuntime(
  manager: FrontendPluginManager,
  pluginsRoot: string,
  pluginId: string,
): Promise<void> {
  const packageVersion = installedPackageVersion(manager, pluginsRoot, pluginId)
  if (packageVersion) {
    await manager.revokePackageVersion(pluginId, packageVersion)
  } else {
    manager.preparePluginRemoval(pluginId)
  }
}

/** Best-effort runtime cleanup after a failed install: the install failure stays
 *  the reported error, and a cleanup failure must not mask it. */
function cleanupFailedPluginInstall(
  manager: FrontendPluginManager,
  onActivationChange: PluginIpcOptions['onActivationChange'],
  pluginId: string
): void {
  try {
    manager.removeInstalledPlugin(pluginId)
  } catch {
    // Best-effort; the install failure remains the reported error.
  }
  try {
    onActivationChange?.({ pluginId })
  } catch {
    // Keep manager cleanup and the original install failure from being masked.
  }
}

/** Restrict plugin management to the owning WebContents of a live Host window. */
export function isTrustedPluginManagementSender(
  event: Pick<IpcMainInvokeEvent, 'sender' | 'senderFrame'>,
  trustedWindows: ReadonlySet<BrowserWindow>
): boolean {
  const window = BrowserWindow.fromWebContents(event.sender)
  return Boolean(
    window &&
      !window.isDestroyed() &&
      trustedWindows.has(window) &&
      window.webContents === event.sender &&
      !event.senderFrame?.parent
  )
}

/** Register every `plugins:*` handler exactly once. `pluginsRoot` is where
 *  verified packages are written (`userData/plugins`). */
/** Plan P3: the agent a `stop-all` from plugins_disable_all names (the
 *  backend resolved it from the MCP credential), or null when malformed. */
function requestingAgent(value: unknown): DisablingAgent | null {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return null
  const record = value as Record<string, unknown>
  const text = (v: unknown): v is string | null => v === null || typeof v === 'string'
  if (record.callerKind !== 'pane' && record.callerKind !== 'external' && record.callerKind !== 'host') return null
  if (!text(record.paneId) || !text(record.paneName) || !text(record.workspace)) return null
  return { callerKind: record.callerKind, paneId: record.paneId, paneName: record.paneName }
}

/** Plan P5: present while the user has turned the anomaly notices off. */
export const AUTO_PAUSE_OFF_FILE = '.navide-plugins-auto-pause-off'
/** The same plugin and anomaly rule are told at most this often. */
export const ANOMALY_NOTICE_INTERVAL_MS = 10 * 60_000

export function registerPluginIpc(
  manager: FrontendPluginManager,
  pluginsRoot: string,
  authorizeSender: (event: IpcMainInvokeEvent) => boolean,
  trust?: InstallerTrustConfig,
  publisherTrust = new PluginPublisherTrustStore(
    join(pluginsRoot, '.navide-publisher-trust.json')
  ),
  options: PluginIpcOptions = {}
): PluginTrustRefreshController {
  // Every Marketplace Registry read carries a deadline: a stalled connection
  // otherwise never settles, and a detail page waiting on it stays a skeleton.
  const marketplaceFetchTimeoutMs = options.marketplaceFetchTimeoutMs ?? MARKETPLACE_FETCH_TIMEOUT_MS
  const registryFetch = (url: string | URL, init: RequestInit = {}): Promise<Response> =>
    fetch(url, { ...init, signal: AbortSignal.timeout(marketplaceFetchTimeoutMs) })
  // Extension details read during one periodic pass (shareExtensionDetails),
  // keyed by URL; null outside a pass. Only successful reads are kept.
  let passDetails: Map<string, { status: number; detail: unknown }> | null = null
  const extensionDetailFetch = async (
    url: string,
    load: () => Promise<Response>,
  ): Promise<Pick<Response, 'ok' | 'status' | 'json'>> => {
    const details = passDetails
    const shared = details?.get(url)
    if (shared) return { ok: true, status: shared.status, json: async () => shared.detail }
    const res = await load()
    if (!details || !res.ok) return res
    const detail: unknown = await res.json()
    details.set(url, { status: res.status, detail })
    return { ok: true, status: res.status, json: async () => detail }
  }
  // Packages verified by prepareInstall, awaiting a commit, keyed by plugin id.
  const prepared = new Map<string, { pkg: PreparedInstall }>()
  // The entry a prepare replaced, so the bundled refresh can hand back a
  // package the user prepared while it was downloading the same id.
  const preparedReplaced = new WeakMap<{ pkg: PreparedInstall }, { pkg: PreparedInstall }>()
  // Local packages awaiting consent (card K3). Kept apart from Registry
  // prepares so commitInstall can never commit one, nor the reverse.
  const preparedLocal = new Map<string, PreparedInstall>()
  // D7: a set-aside native backend data directory the user chose to take back
  // when this id returns to that source; applied at its restart, never assumed.
  const pendingReattach = new Set<string>()
  /** Review LOW-11: whose data an installed package's data is. Only a
   * Registry-verified id (Marketplace, pre-release, or a Registry install
   * that carries no source) may hand its data on; every other source, a
   * developer folder and any unknown value included, is treated as local. */
  const dataSourceOf = (pkg: { source?: PluginSource; provenance?: string } | undefined): 'marketplace' | 'local-unsigned' =>
    pkg !== undefined && (
      pkg.source === 'marketplace' ||
      pkg.source === 'prerelease' ||
      (pkg.source === undefined && pkg.provenance === 'official-registry')
    )
      ? 'marketplace'
      : 'local-unsigned'
  /** D7: every per-plugin data location a change of source sets aside: the
   * native backend's private folder and the view storage (all versions, so a
   * package of the same version but another target never shares it). */
  const dataPlaces = (id: string): Array<{ root: string; name: string }> => [
    ...(options.nativeBackendDataRoot ? [{ root: options.nativeBackendDataRoot, name: id }] : []),
    ...(options.pluginStorageRoot ? [{ root: options.pluginStorageRoot, name: pluginStorageDirName(id) }] : []),
  ]
  /** D7: what replacing `id` with `incoming` does to its data: whether some is
   * set aside (only when the source changes) and whether data set aside from
   * `incoming` earlier may be taken back. */
  const backendDataOnReplace = (id: string, incoming: 'marketplace' | 'local-unsigned') => {
    const installed = manager.listInstalledPackages().find((pkg) => pkg.id === id)
    if (!installed) {
      // HIGH-3: data a removal kept from another source is set aside, too.
      const root = options.nativeBackendDataRoot
      const kept = root ? keptNativeBackendDataSource(root, id) : null
      // MED-4: data a local file kept is never handed on, even to another
      // local file: its id is only what each file claims.
      return kept !== null && (kept === 'local-unsigned' || kept !== incoming) ? { backendDataSetAside: true } : {}
    }
    const current = dataSourceOf(installed)
    if (current === incoming && current !== 'local-unsigned') return {}
    const places = dataPlaces(id)
    // Only data of a Marketplace package can be taken back: its id is the
    // Registry's, while a local file's id is only what the file claims.
    const reattachable = incoming === 'marketplace' &&
      places.some((place) => latestSetAsideNativeBackendData(place.root, place.name, 'marketplace') !== null)
    return {
      ...(places.some((place) => existsSync(join(place.root, place.name))) ? { backendDataSetAside: true } : {}),
      ...(reattachable ? { reattachableBackendData: true } : {}),
    }
  }
  const rememberReattach = (id: string, incoming: 'marketplace' | 'local-unsigned', wanted: unknown): void => {
    pendingReattach.delete(id)
    if (wanted !== true) return
    if (backendDataOnReplace(id, incoming).reattachableBackendData !== true) {
      throw new Error(`there is no set-aside data of ${id} to take back`)
    }
    pendingReattach.add(id)
  }
  const activeTransactions = new Set<string>()
  const capabilityGrants = new PluginCapabilityGrantStore(pluginsRoot)
  const lifecycleSelector = new PluginActivationSelector(pluginsRoot)
  /** The signed envelope channel of the active Registry package, read from
   * the receipt beside the package that load-time verification checked. */
  const activeRegistryPackageDir = (summary: {
    id: string
    provenance?: 'official-registry' | 'developer-local-unpacked' | 'factory-bundled'
  }): string | undefined => {
    if (summary.provenance !== 'official-registry') return undefined
    try {
      const active = lifecycleSelector.read(summary.id)?.active
      return active ? lifecycleSelector.packageDir(summary.id, active) : join(pluginsRoot, summary.id)
    } catch {
      return undefined
    }
  }
  const activeRegistryChannel = (summary: {
    id: string
    provenance?: 'official-registry' | 'developer-local-unpacked' | 'factory-bundled'
  }): string | undefined => {
    const dir = activeRegistryPackageDir(summary)
    return dir === undefined ? undefined : readRegistryReceiptChannel(dir)
  }
  /** `source`, plus the signed testplace expiry when the source is testplace. */
  // A3: a file a vetted publisher signed is labelled signed while that key
  // stays active, and "signature no longer valid" once the Registry revokes it.
  const recordedLocalSignature = (summary: { id: string; packageVersion?: string }): 'verified' | 'revoked' | undefined => {
    if (!summary.packageVersion) return undefined
    const path = localTrustRecordFor(pluginsRoot, summary.id, summary.packageVersion)
    if (!path) return undefined
    try {
      const signer = readLocalTrustRecord(path).signer
      if (!signer) return undefined
      const pinned = resolveConfiguredMarketplace(trust).trust.pinnedRegistryRootKey
      return recordedSignatureState(readLocalInstallTrust(pluginsRoot, pinned), summary.id, signer)
    } catch {
      return undefined
    }
  }
  // The trust identity a package's own secrets (`secrets`) are bound to: its
  // installed source; for a local file the publisher key that signed it, or
  // its exact content when unsigned; for a developer folder, the folder
  // (MED-4: neither id is vouched for). A Registry install whose channel this
  // release does not know still comes through the Registry. Null (refused)
  // when nothing says where it came from.
  manager.setPluginSecretIdentityResolver?.((pluginId) => {
    const summary = manager.listInstalledPackages().find((pkg) => pkg.id === pluginId)
    if (!summary) return null
    const source = installedSource(summary, activeRegistryChannel(summary))
    if (source === 'developer-unpacked') {
      return secretsIdentity(source, { folderPath: developerMode.folder(pluginId)?.path })
    }
    if (source === 'local-unsigned' || source === 'local-signed') {
      const path = summary.packageVersion ? localTrustRecordFor(pluginsRoot, pluginId, summary.packageVersion) : null
      if (!path) return null
      try {
        const record = readLocalTrustRecord(path)
        return record.signer
          ? secretsIdentity('local-signed', { signer: record.signer })
          : secretsIdentity('local-unsigned', { contentDigest: record.contentDigest })
      } catch {
        return null
      }
    }
    return secretsIdentity(source) ?? (summary.provenance === 'official-registry' ? secretsIdentity('marketplace') : null)
  })
  // Decision d5 (W6): the block on the `.vsix` a local install came from.
  const localDigestBlockFor = (summary: { id: string; packageVersion?: string }): LocalDigestBlock | null => {
    if (!summary.packageVersion) return null
    const path = localTrustRecordFor(pluginsRoot, summary.id, summary.packageVersion)
    if (!path) return null
    try {
      const pinned = resolveConfiguredMarketplace(trust).trust.pinnedRegistryRootKey
      return recordDigestBlock(readLocalTrustRecord(path), readLocalInstallTrust(pluginsRoot, pinned))
    } catch {
      return null
    }
  }
  // DX 9.4 A1: what the user consented to for a local file, and when.
  const localInstallFor = (summary: { id: string; packageVersion?: string }): LocalInstallDetails | null => {
    if (!summary.packageVersion) return null
    const path = localTrustRecordFor(pluginsRoot, summary.id, summary.packageVersion)
    if (!path) return null
    try {
      const record = readLocalTrustRecord(path)
      return {
        ...(record.artifactDigest ? { fileDigest: record.artifactDigest } : {}),
        contentDigest: record.contentDigest,
        installedAt: record.consentedAt,
      }
    } catch {
      return null
    }
  }
  // 0.2.28: a Registry install whose receipt digest the root-signed
  // local-install document lists as `testplace-withdrawn` (a Testplace build
  // taken back), or whose version the signed-in tester detail last listed as
  // withdrawn (the 15-minute fast path). Either way it is the same block on
  // the same digest, so the notice is shown once across both. Only that
  // reason applies to Registry installs; the others keep applying to local
  // installs alone.
  const registryWithdrawnBlockFor = (summary: {
    id: string
    provenance?: 'official-registry' | 'developer-local-unpacked' | 'factory-bundled'
  }): (LocalDigestBlock & { version: string }) | null => {
    const dir = activeRegistryPackageDir(summary)
    const artifact = dir === undefined ? undefined : readRegistryReceiptArtifact(dir)
    if (!artifact || dir === undefined) return null
    try {
      const pinned = resolveConfiguredMarketplace(trust).trust.pinnedRegistryRootKey
      const block = digestBlock(readLocalInstallTrust(pluginsRoot, pinned), artifact.artifactDigest)
      const listed = block?.reason === 'testplace-withdrawn'
      const told = readRegistryReceiptChannel(dir) === 'testplace' && testplaceStore.isWithdrawn(summary.id, artifact.version)
      if (!listed && !told) return null
      const reason = 'testplace-withdrawn' as const
      return { digest: artifact.artifactDigest, reason, action: digestBlockAction(reason), version: artifact.version }
    } catch {
      return null
    }
  }
  const sourceFields = (summary: {
    id: string
    provenance?: 'official-registry' | 'developer-local-unpacked' | 'factory-bundled'
    source?: PluginSource
    packageVersion?: string
  }): {
    source?: PluginSource
    expiresAt?: string
    testplaceVia?: TestplaceJoinVia
    localSignature?: 'verified' | 'revoked'
    digestBlock?: { reason: LocalBlockReason | null }
    localInstall?: LocalInstallDetails
  } => {
    const source = installedSource(summary, activeRegistryChannel(summary))
    if (!source) return {}
    if (source === 'local-unsigned') {
      const signature = recordedLocalSignature(summary)
      const block = localDigestBlockFor(summary)
      const install = localInstallFor(summary)
      return {
        source,
        ...(signature ? { localSignature: signature } : {}),
        ...(block ? { digestBlock: { reason: block.reason } } : {}),
        ...(install ? { localInstall: install } : {}),
      }
    }
    const dir = source === 'testplace' ? activeRegistryPackageDir(summary) : undefined
    const expiresAt = dir === undefined ? undefined : readRegistryReceiptExpiresAt(dir)
    const via = source === 'testplace' ? testplaceStore.joinVia(summary.id) : null
    const withdrawn = registryWithdrawnBlockFor(summary)
    return {
      source,
      ...(expiresAt !== undefined ? { expiresAt } : {}),
      ...(via ? { testplaceVia: via } : {}),
      ...(withdrawn ? { digestBlock: { reason: withdrawn.reason } } : {}),
    }
  }
  // Plan B D2 (D-d): what an update changes, computed by the Host from the
  // active version's installed manifest and the verified package's own
  // manifest, never from Registry data. Null when there is nothing to
  // compare: a first install, a Manifest v1 package on either side, or an
  // active version whose manifest cannot be read (that update asks as before).
  const activeDisclosure = (id: string): ManifestDisclosure | null => {
    const active = lifecycleSelector.read(id)?.active
    if (!active) return null
    try {
      const dir = lifecycleSelector.packageDir(id, active)
      const installed = parseInstalledManifest(parseManifestJson(readFileSync(join(dir, 'manifest.json'), 'utf8')))
      return isManifestV2(installed) ? computeDisclosure(installed as unknown as DisclosureManifestInput) : null
    } catch {
      return null
    }
  }
  /** R2 MED-6 on #436: whether the active package has views, for the
   *  disclosure card; absent when its manifest cannot be read. */
  const activeHasViews = (id: string): { hasViews?: boolean } => {
    const active = lifecycleSelector.read(id)?.active
    if (!active) return {}
    try {
      const dir = lifecycleSelector.packageDir(id, active)
      return { hasViews: manifestHasViews(parseInstalledManifest(parseManifestJson(readFileSync(join(dir, 'manifest.json'), 'utf8')))) }
    } catch {
      return {}
    }
  }
  const updateDisclosureDiff = (pkg: PreparedInstall): DisclosureDiff | null => {
    if (!isManifestV2(pkg.manifest)) return null
    const from = activeDisclosure(pkg.id)
    if (!from) return null
    try {
      return diffDisclosure(from, computeDisclosure(pkg.manifest as unknown as DisclosureManifestInput))
    } catch {
      return null
    }
  }
  const hostAppVersion = options.appVersion ?? ((): string => app.getVersion())
  const prereleases = new PluginPrereleaseStore(pluginsRoot)
  // Testplace joins and kept expired builds (D3).
  const testplaceStore = new PluginTestplaceStore(pluginsRoot)
  const keepsExpiredTestplace = (packageId: string, artifactDigest: string): boolean =>
    testplaceStore.keepsExpired(packageId, artifactDigest)
  const withdrawnTestplace = (packageId: string, version: string): boolean =>
    testplaceStore.isWithdrawn(packageId, version)
  // D-f: the scan verified at install, per version; a record for the rescan
  // notice only. Its failures never fail an install or a removal.
  const installScans = new PluginInstallScanStore(pluginsRoot)
  let rescanNotices: PluginRescanNotice[] = []
  // #373 follow-up: installedAt is recorded when a fresh install becomes
  // active: the restart found no version of the id in place (no registered
  // descriptor, no selector active, no legacy backend-only install), so an
  // update over any layout, a rollback, or a staged-then-discarded candidate
  // never records one (review MED-1, LOW1 on #380). Record only.
  const recordFreshInstall = (id: string): void => {
    try {
      installScans.markInstalled(id, Date.now())
    } catch (error) {
      console.warn(`[plugins] installedAt for ${id} not recorded: ${error instanceof Error ? error.message : String(error)}`)
    }
  }
  const packs = new PluginPackStore(pluginsRoot)
  // The manager reads the same file through the resolver the Host installs
  // before the first package load; this handle only records the user's switch.
  const disabledPlugins = new PluginDisabledStore(pluginsRoot)
  // C1: the per-package network switch; the manager reads it on every request.
  const networkStrictPlugins = new PluginNetworkStrictStore(pluginsRoot)
  // Guard's master switch: off, no package's network switch applies.
  const guardMaster = new PluginGuardMasterStore(pluginsRoot)
  // Optional call: the tests' partial managers do not implement it.
  manager.setNetworkStrictResolver?.((pluginId) => guardMaster.on() && networkStrictPlugins.has(pluginId))
  // Who disabled each Marketplace package (B2-c option B). A write that fails
  // leaves an older entry behind, but the Disabled list changed since, so an
  // agent's entry then reads as the user: the conservative side.
  const disableSources = new PluginDisableSourceStore(pluginsRoot)
  // Plan P3: the global stop in effect, kept across restarts.
  const globalStops = new PluginGlobalStopStore(pluginsRoot)
  // Plan P5: the anomaly notices are on unless the user turned them off.
  const autoPauseOff = join(pluginsRoot, AUTO_PAUSE_OFF_FILE)
  const autoPauseOn = (): boolean => !existsSync(autoPauseOff)
  // Plan P4: the user's per-plugin "Notify agent panes" switch, off by default.
  const notifySwitches = new PluginNotifySwitchStore(pluginsRoot)
  manager.setAgentNotifyAllowedResolver?.((pluginId) => notifySwitches.has(pluginId))
  // G6: the Git accounts the user let each third-party plugin use.
  const gitAccountConsents = new GitAccountUseConsentStore(pluginsRoot)
  manager.setGitAccountUseConsentStore?.(gitAccountConsents)
  const recordDisableSource = (id: string, disabled: boolean | null, source?: DisableSource): void => {
    try {
      if (disabled && source) disableSources.set(id, source)
      else disableSources.remove(id)
    } catch (error) {
      console.warn(`[plugins] who disabled ${id} was not recorded: ${errorText(error)}`)
    }
  }
  // Update, rollback and restart re-register a package. While it is disabled
  // they may change which version is selected, but they never hand the Host an
  // activation to start.
  const activationChange = options.onActivationChange
  if (activationChange) {
    options = {
      ...options,
      onActivationChange: (change) =>
        activationChange(manager.isPluginDisabled(change.pluginId) ? { pluginId: change.pluginId } : change),
    }
  }
  // Pack installs in progress, keyed by pack id: the verified member list and
  // which members were installed before the pack flow started.
  const packSessions = new Map<
    string,
    { version: string; displayName: string | null; members: string[]; preInstalled: Set<string> }
  >()

  /** Post-write verification of an installed package tree, shared by the staged
   *  (v2) and legacy (v1) commit paths. */
  const verifyCommittedInstall = (
    pluginDir: string,
    pluginId: string,
    trustConfig: InstallerTrustConfig
  ): InstalledTrustDecision =>
    // A local install (no Registry receipt, a consent record for this exact
    // id and version) is verified against that record; everything else takes
    // the Registry path exactly as before.
    verifyLocalInstalledPackage(pluginsRoot, pluginDir, pluginId, {
      pinnedRootKey: trustConfig.pinnedRegistryRootKey,
      snapshot: readRegistryTrustSnapshot(pluginsRoot),
      now: trustConfig.now,
    }) ??
    (
      options.verifyCommittedInstall ??
      ((dir: string, id: string, config: InstallerTrustConfig) =>
        verifyInstalledRegistryPackage(dir, id, {
          pinnedRootKey: config.pinnedRegistryRootKey,
          snapshot: readRegistryTrustSnapshot(pluginsRoot),
          registryAuthority: config.registryAuthority,
          officialRegistryUrl: config.officialRegistryUrl,
          expectedTarget: config.expectedTarget ?? currentPluginHostTarget(),
          now: config.now,
        }))
    )(pluginDir, pluginId, trustConfig)

  const assertAuthorized = (event: IpcMainInvokeEvent): void => {
    if (!authorizeSender(event)) throw new Error('unauthorized plugin management request')
  }

  // The rollback the Extensions page may offer, derived from the same selector
  // preconditions `plugins:rollback` enforces so a visible button can never
  // reach a refusal; a parity test pins the two together. `factory` returns the
  // id to the App bundle, which keeps no selector record of its own.
  function rollbackTargetFor(
    id: string,
  ): { kind: 'factory' } | { kind: 'previous'; version: string; local: boolean } | null {
    const selected = lifecycleSelector.read(id)
    if (!selected?.active || selected.candidate || selected.activation) return null
    if (!selected.previous) {
      return options.factoryPackageIds?.includes(id) && !options.factoryRollbackRefusal?.(id)
        ? { kind: 'factory' }
        : null
    }
    // The handler also refuses a retained package with no grant to restore.
    // What stays unprojected is everything that needs the package on disk:
    // trust re-verification, the artifact digest, and a readable manifest. Those
    // can change after the row is drawn, so a refusal is still reachable and its
    // message is shown to the user rather than swallowed.
    if (!selected.previousGrant) return null
    return {
      kind: 'previous',
      version: selected.previous.packageVersion,
      local: isLocalInstalledPackage(pluginsRoot, lifecycleSelector.packageDir(id, selected.previous), id),
    }
  }

  // The installed package when it came from a local file (card K3).
  const installedLocalPackage = (id: unknown) =>
    typeof id === 'string'
      ? manager.listInstalledPackages().find((pkg) => pkg.id === id && pkg.source === 'local-unsigned')
      : undefined
  // Card K4: a developer folder holding an id is removed before anything else
  // installs that id, so no install replaces it without the D7 rules.
  const assertNoDeveloperFolder = (id: string): void => {
    // A consented folder counts while Developer Mode is off and it is unloaded:
    // its backend data is the developer's and goes to no other install.
    if (developerMode.anyFolder(id) ||
        manager.listInstalledPackages().some((pkg) => pkg.id === id && pkg.provenance === 'developer-local-unpacked')) {
      throw new Error(`DEVELOPER_FOLDER_HOLDS_ID [${id}]: ${id} is loaded from a developer folder; remove that folder in Developer Mode first`)
    }
  }
  /** Review MED-2 on #428: a package registered again after a failed restart
   * or by a rollback keeps the source its own evidence shows: a directory a
   * local consent record covers is local, anything else is a Registry package
   * as on main. */
  const evidenceSource = (dir: string, id: string) =>
    isLocalInstalledPackage(pluginsRoot, dir, id)
      ? { fields: { source: 'local-unsigned' as const }, registration: {} }
      : { fields: { provenance: 'official-registry' as const }, registration: { official: true } }

  // A file install committed but not restarted yet (review LOW-6).
  const stagedLocalCandidate = (id: string): boolean => {
    const candidate = lifecycleSelector.read(id)?.candidate
    return candidate !== undefined && isLocalInstalledPackage(pluginsRoot, lifecycleSelector.packageDir(id, candidate), id)
  }

  // The installed inventory, shared by the Extensions page and the agent's
  // read-only `plugins_list_installed` (marketplace.query, B2-a).
  const listInstalledSummaries = (): InstalledSummary[] => {
    const summaries = new Map<
      string,
      {
        id: string
        requires: string[]
        packageVersion?: string
        manifestPermissions?: ManifestPermissionsSummary
        provenance?: 'official-registry' | 'developer-local-unpacked' | 'factory-bundled'
        source?: PluginSource
        warning?: string
        enginesNavide?: string
      }
    >()
    for (const descriptor of manager.listDescriptors()) {
      const manifestPermissions = descriptor.capabilityPolicy?.kind === 'manifest-v2'
        ? {
            system: [...descriptor.capabilityPolicy.system],
            ...(descriptor.capabilityPolicy.shell
              ? { shell: descriptor.capabilityPolicy.shell }
              : {}),
          }
        : undefined
      summaries.set(descriptor.id, {
        id: descriptor.id,
        requires: [...descriptor.requires],
        ...(descriptor.packageVersion ? { packageVersion: descriptor.packageVersion } : {}),
        ...(manifestPermissions ? { manifestPermissions } : {}),
      })
    }
    for (const pkg of manager.listInstalledPackages()) summaries.set(pkg.id, pkg)
    // A first install has no selected descriptor yet, so project a staged
    // candidate into the inventory without treating that query result as an
    // activation authority. Restart independently re-verifies its package.
    for (const record of lifecycleSelector.list()) {
      if (!record.candidate || summaries.has(record.pluginId)) continue
      try {
        const staged = loadPluginDir(lifecycleSelector.packageDir(record.pluginId, record.candidate))
        if (staged.packageSummary) summaries.set(record.pluginId, staged.packageSummary)
      } catch {
        // A malformed candidate remains unavailable; its selector is not a grant.
      }
    }
    const optedIn = new Set(prereleases.list())
    return [...summaries.values()].map((summary) => {
      const candidate = lifecycleSelector.read(summary.id)?.candidate
      return {
      id: summary.id,
      requires: summary.requires,
      sensitive: sensitiveCapabilities(summary.requires),
      ...(summary.packageVersion ? { packageVersion: summary.packageVersion } : {}),
      ...(summary.manifestPermissions
        ? { manifestPermissions: copyManifestPermissionsSummary(summary.manifestPermissions) }
        : {}),
      ...(summary.packageVersion
        ? {
            packageVersionGrant: (() => {
              const grant = capabilityGrants.get(summary.id, summary.packageVersion)
              return grant
                ? {
                    packageVersion: grant.packageVersion,
                    system: [...grant.system],
                    ...(grant.shell ? { shell: grant.shell } : {}),
                    ...(grant.shellExecutables ? { shellExecutables: [...grant.shellExecutables] } : {}),
                    ...(grant.highRiskShellConfirmed !== undefined
                      ? { highRiskShellConfirmed: grant.highRiskShellConfirmed }
                      : {}),
                    ...(grant.storage !== undefined ? { storage: grant.storage } : {}),
                  }
                : null
            })(),
          }
        : {}),
      ...(summary.provenance ? { provenance: summary.provenance } : {}),
      ...sourceFields(summary),
      ...(summary.warning ? { warning: summary.warning } : {}),
      ...(candidate ? { pendingCandidateVersion: candidate.packageVersion } : {}),
      ...(() => {
        const floor = minNavideVersion(summary.enginesNavide)
        const compatible = isEngineCompatible(summary.enginesNavide, hostAppVersion())
        return floor !== null && compatible !== null
          ? { minNavideVersion: floor, engineCompatible: compatible }
          : {}
      })(),
      ...(summary.provenance === 'official-registry'
        ? { getsPrereleases: optedIn.has(summary.id) }
        : {}),
      ...(activeDisclosure(summary.id)?.permissions.system.includes('agentNotify')
        ? { notifyAgents: notifySwitches.has(summary.id) }
        : {}),
      // d5: a blocked local install gets the switch too, so a user who chose
      // "Disable" in its warning can enable it again.
      ...((summary.provenance === 'official-registry' || localDigestBlockFor(summary) !== null) &&
        manager.canDisablePlugin(summary.id)
        ? {
            disabled: disabledPlugins.has(summary.id),
            networkStrict: networkStrictPlugins.has(summary.id),
            ...(() => {
              const stop = disabledPlugins.has(summary.id) ? disableSources.get(summary.id).stop : undefined
              return stop ? { stopRecord: stop } : {}
            })(),
          }
        : {}),
      ...(() => {
        const rollback = rollbackTargetFor(summary.id)
        if (!rollback) return {}
        return rollback.kind === 'factory'
          ? { rollbackKind: 'factory' as const }
          : {
              rollbackKind: 'previous' as const,
              rollbackToVersion: rollback.version,
              ...(rollback.local ? { rollbackNeedsConsent: true as const } : {}),
            }
      })(),
    }
    })
  }

  ipcMain.handle('plugins:listInstalled', (event): InstalledSummary[] => {
    assertAuthorized(event)
    // The manifest's own name, for surfaces that name a plugin the user did not open.
    const names = new Map(manager.listDescriptors().map((d) => [d.id, d.displayName]))
    return listInstalledSummaries().map((summary) => {
      const displayName = names.get(summary.id)
      return typeof displayName === 'string' ? { ...summary, displayName } : summary
    })
  })

  ipcMain.handle('plugins:listCommands', (event) => {
    assertAuthorized(event)
    return manager.listCommandCatalog()
  })

  ipcMain.handle('plugins:listSlots', (event) => {
    assertAuthorized(event)
    return manager.listSlotCatalog()
  })

  // Settings → Navide Plugins: a package's declared settings (contributes.settings).
  ipcMain.handle('plugins:settings:read', async (event, args: { id?: unknown } | null) => {
    assertAuthorized(event)
    return typeof args?.id === 'string' ? manager.readPluginSettings(args.id) : null
  })
  ipcMain.handle('plugins:settings:write', async (event, args: { id?: unknown; key?: unknown; value?: unknown } | null) => {
    assertAuthorized(event)
    if (typeof args?.id !== 'string' || typeof args.key !== 'string') return false
    return manager.writePluginSetting(args.id, args.key, args.value)
  })

  ipcMain.handle('plugins:listContributions', (event) => {
    assertAuthorized(event)
    const installed = new Map(manager.listInstalledPackages().map((pkg) => [pkg.id, pkg] as const))
    return manager.listContributionCatalog().map(({ iconFile, ...entry }) => {
      const icon = iconFile ? options.resolveContributionIcon?.(iconFile) ?? null : null
      const pkg = installed.get(entry.pluginId)
      // Only the selected package's own record may label its views. A test
      // build also carries its signed expiry and how the user joined (W5b).
      const fields = pkg && pkg.packageVersion === (entry.packageVersion ?? undefined)
        ? sourceFields(pkg)
        : {}
      return {
        ...entry,
        icon: icon?.url ?? null,
        // A silhouette is painted in the current text colour by the renderer,
        // so it follows the theme the way the built-in SVG icons do.
        iconMonochrome: icon?.monochrome ?? false,
        ...fields,
      }
    })
  })

  ipcMain.handle('plugins:listFactoryPackages', (event): FactoryPackageSummary[] => {
    assertAuthorized(event)
    return options.listFactoryPackages?.() ?? []
  })

  ipcMain.handle('plugins:backendCallConcurrency', (event): BackendCallConcurrency[] => {
    assertAuthorized(event)
    return options.backendCallConcurrency?.() ?? []
  })

  // A third-party package's AI CLI sessions that keep running after their view
  // closed, and ending one of them. Disclosure, not a limit: nothing is ended
  // unless the user asks.
  ipcMain.handle('plugins:backgroundAiSessions', (event, args: { id?: unknown } | null): BackgroundAiSession[] => {
    assertAuthorized(event)
    return typeof args?.id === 'string' ? manager.backgroundAiSessions(args.id) : []
  })

  ipcMain.handle('plugins:endBackgroundAiSession', (
    event,
    args: { id?: unknown; sessionId?: unknown } | null,
  ): { ok: boolean } => {
    assertAuthorized(event)
    if (typeof args?.id !== 'string' || typeof args.sessionId !== 'string') return { ok: false }
    return { ok: manager.endBackgroundAiSession(args.id, args.sessionId) }
  })

  // Plan B D-f: one installed plugin's activity report. The Host fills
  // `declared` from the installed manifest (the backend has none) and asks the
  // backend over its authenticated session; the answer is rebuilt from
  // validated fields before it reaches the page. Read only.
  ipcMain.handle('plugins:activityReport', async (event, args: { id?: unknown } | null): Promise<
    { ok: true; report: PluginActivityReport } | { ok: false; error: string }
  > => {
    assertAuthorized(event)
    const id = typeof args?.id === 'string' ? args.id : ''
    if (!manager.listInstalledPackages().some((pkg) => pkg.id === id)) {
      return { ok: false, error: `${id || '(none)'} is not an installed Navide plugin` }
    }
    const disclosure = activeDisclosure(id)
    const declared = disclosure ? declaredForActivity(disclosure) : []
    try {
      // Sent only when known: an id installed before this was recorded has
      // none, and the backend then keeps its earlier behaviour (#373).
      const installedAt = installScans.installedAt(id)
      const report = parsePluginActivityReport(await manager.requestPluginActivityReport({
        plugin_id: id,
        declared,
        ...(installedAt !== null ? { installedAt } : {}),
      }))
      return report ? { ok: true, report } : { ok: false, error: 'the activity report was malformed' }
    } catch (error) {
      return { ok: false, error: error instanceof Error ? error.message : String(error) }
    }
  })

  // Plan P1: the Settings monitor, one row per installed package. The backend
  // counts; the Host marks each host its manifest declares (null when there
  // is no Manifest v2 disclosure to compare against). Read only.
  ipcMain.handle('plugins:activityOverview', async (event): Promise<
    { ok: true; overview: PluginActivityOverview } | { ok: false; error: string }
  > => {
    assertAuthorized(event)
    const ids = manager.listInstalledPackages().map((pkg) => pkg.id)
    try {
      const parsed = parsePluginActivityOverview(await manager.requestPluginActivityOverview(ids))
      if (!parsed) return { ok: false, error: 'the activity overview was malformed' }
      return {
        ok: true,
        overview: {
          ...parsed,
          plugins: parsed.plugins.map((row) => {
            const disclosure = activeDisclosure(row.pluginId)
            const declared = disclosure?.networkHosts ?? []
            const headlessViews = manager.headlessViewCount?.(row.pluginId) ?? 0
            return {
              ...row,
              ...(headlessViews > 0 ? { headlessViews } : {}),
              hosts: row.hosts.map((entry) => ({
                ...entry,
                declared: disclosure ? declared.some((pattern) => networkHostMatches(pattern, entry.host)) : null,
              })),
            }
          }),
        },
      }
    } catch (error) {
      return { ok: false, error: error instanceof Error ? error.message : String(error) }
    }
  })

  // D-f disclosure overview: each installed Registry package's disclosure,
  // computed from its installed manifest, and the scan verified at install.
  ipcMain.handle('plugins:installedDisclosures', (event): Array<{
    id: string
    version: string
    disclosure: ManifestDisclosure | null
    scan: ScanReport | null
    source?: PluginSource
    expiresAt?: string
    hasViews?: boolean
  }> => {
    assertAuthorized(event)
    return manager.listInstalledPackages()
      .filter((pkg) => pkg.provenance === 'official-registry' && pkg.packageVersion)
      .map((pkg) => ({
        id: pkg.id,
        version: pkg.packageVersion!,
        disclosure: activeDisclosure(pkg.id),
        ...activeHasViews(pkg.id),
        scan: installScans.get(pkg.id, pkg.packageVersion!),
        ...sourceFields(pkg),
      }))
  })

  ipcMain.handle('plugins:backendResourceUsage', (event): BackendResourceUsage => {
    assertAuthorized(event)
    return options.backendResourceUsage?.() ?? { children: { current: 0, peak: 0, retained: 0 }, views: [], plugins: [] }
  })

  ipcMain.handle(
    'plugins:restoreFactoryPackage',
    async (event, args: { id?: unknown } | null) => {
      assertAuthorized(event)
      const id = assertPluginRemovalTarget(pluginsRoot, args?.id)
      // Built-ins are never removed any more; only the Host's factory packages
      // (the Git recovery panel's reinstall) are restored from their bundled bytes.
      if (isReservedPluginId(id) && !options.factoryPackageIds?.includes(id)) {
        throw new Error(`first-party plugin ${id} cannot be removed or restored`)
      }
      if (!options.restoreFactoryPackage) throw new Error('factory package restore is unavailable')
      await options.restoreFactoryPackage(id)
      return { ok: true }
    }
  )

  // The Marketplace search, shared by the Marketplace page and the agent's
  // read-only `marketplace_search` (marketplace.query, B2-a).
  const marketplaceSearch = async (
      query?: string,
      sort?: string,
      options?: { category?: unknown; offset?: unknown; limit?: unknown; hideIncompatible?: unknown } | null
    ) => {
      const marketplace = resolveConfiguredMarketplace(trust)
      const appVersion = hostAppVersion()
      // Resolve relative to the base path: the Registry may be served under a
      // path prefix (the Official Registry lives at `/registry`).
      const url = new URL(`${marketplace.registryUrl.replace(/\/+$/, '')}/api/extensions`)
      if (query) url.searchParams.set('q', query)
      if (sort && MARKETPLACE_SORTS.has(sort)) url.searchParams.set('sort', sort)
      if (typeof options?.category === 'string' && MARKETPLACE_CATEGORY_RE.test(options.category)) {
        url.searchParams.set('category', options.category)
      }
      if (Number.isSafeInteger(options?.offset) && (options?.offset as number) > 0) {
        url.searchParams.set('offset', String(options?.offset))
      }
      if (Number.isSafeInteger(options?.limit) && (options?.limit as number) > 0) {
        url.searchParams.set('limit', String(Math.min(options?.limit as number, 100)))
      }
      // The Registry only needs the client release to filter; the per-item
      // verdict below is computed here from `engines_navide`.
      if (options?.hideIncompatible === true) {
        url.searchParams.set('navide_version', appVersion)
        url.searchParams.set('compatible_only', 'true')
      }
      const res = await registryFetch(url)
      if (!res.ok) throw new MarketplaceHttpError(`marketplace search failed: HTTP ${res.status}`, res.status)
      const body = (await res.json()) as { items?: Array<Record<string, unknown>> }
      // Target and engine compatibility are decided here, with the same rules
      // install uses, so the renderer never re-derives them. A Registry that
      // predates per-target artifacts sends no `latest_targets`; those stay
      // installable, and one without `engines_navide` reports compatibility
      // as unknown (null), which never blocks.
      const hostTarget = marketplace.trust.expectedTarget ?? currentPluginHostTarget()
      return {
        ...body,
        items: (body.items ?? []).map((item) => ({
          ...item,
          installable: Array.isArray(item.latest_targets)
            ? item.latest_targets.some((target) => isPluginTargetCompatible(target, hostTarget))
            : true,
          compatible: isEngineCompatible(item.engines_navide, appVersion),
          min_navide_version: minNavideVersion(item.engines_navide),
          app_version: appVersion,
          license: typeof item.license === 'string' ? item.license : null,
          repository: httpsLink(item.repository),
          homepage: httpsLink(item.homepage),
          icon_path: typeof item.icon_path === 'string' ? item.icon_path : null,
          // Plan B D1 list card: display data, kept only when well formed and
          // naming this item's package and latest version (as for the MCP card).
          ...listingDisclosure(item),
        })),
      }
    }

  ipcMain.handle(
    'plugins:marketplaceSearch',
    async (
      event,
      query?: string,
      sort?: string,
      options?: { category?: unknown; offset?: unknown; limit?: unknown; hideIncompatible?: unknown } | null
    ) => {
      assertAuthorized(event)
      const result = await marketplaceSearch(query, sort, options)
      // The Registry website, for the page footer's links.
      return { ...result, site_url: resolveConfiguredMarketplace(trust).registryUrl.replace(/\/+$/, '') }
    }
  )

  // The closed category list; a Registry that predates it yields none, and
  // the renderer then shows no category chips.
  ipcMain.handle('plugins:marketplaceCategories', async (event) => {
    assertAuthorized(event)
    const marketplace = resolveConfiguredMarketplace(trust)
    const res = await registryFetch(`${marketplace.registryUrl.replace(/\/+$/, '')}/api/categories`)
    if (res.status === 404) return []
    if (!res.ok) throw new Error(`marketplace categories failed: HTTP ${res.status}`)
    const body = (await res.json()) as { items?: Array<Record<string, unknown>> }
    return (body.items ?? [])
      .filter((item) => typeof item.slug === 'string' && MARKETPLACE_CATEGORY_RE.test(item.slug))
      .map((item) => ({
        slug: item.slug as string,
        label: typeof item.label === 'string' ? item.label : (item.slug as string),
        count: typeof item.count === 'number' ? item.count : 0,
      }))
  })

  // Marketplace icons are display-only bytes that the signed package digest
  // does not cover on this path, so they are treated as untrusted: fetched
  // from the configured Registry origin only (no redirects), capped in size,
  // typed by magic bytes (raster only, never SVG) and handed to the renderer
  // as a data: URL for an <img>. Any failure yields null (letter placeholder).
  const iconCache = new Map<string, string | null>()
  ipcMain.handle(
    'plugins:marketplaceIcon',
    async (
      event,
      args: { namespace?: unknown; name?: unknown; version?: unknown; path?: unknown; kind?: unknown } | null
    ) => {
      assertAuthorized(event)
      // A screenshot is the same kind of untrusted package image, only larger.
      const screenshot = args?.kind === 'screenshot'
      const maxBytes = screenshot ? MARKETPLACE_SCREENSHOT_MAX_BYTES : MARKETPLACE_ICON_MAX_BYTES
      const namespace = marketplacePathSegment(args?.namespace)
      const name = marketplacePathSegment(args?.name)
      const version = args?.version
      const path = args?.path
      if (typeof version !== 'string' || compareSemver(version, version) !== 0) return null
      if (typeof path !== 'string' || path.length > 256 || !ICON_PATH_RE.test(path)) return null
      if (path.split('/').some((segment) => segment === '.' || segment === '..')) return null
      const key = `${screenshot ? 'shot:' : ''}${namespace}/${name}/${version}/${path}`
      if (iconCache.has(key)) return iconCache.get(key) ?? null
      const marketplace = resolveConfiguredMarketplace(trust)
      const encodedPath = path.split('/').map(encodeURIComponent).join('/')
      let dataUrl: string | null = null
      try {
        // A screenshot can be megabytes: slow but steady must still finish.
        const res = await fetchWithIdleTimeout(
          `${marketplace.registryUrl.replace(/\/+$/, '')}/extensions/${namespace}/${name}/${encodeURIComponent(version)}/assets/${encodedPath}`,
          { redirect: 'error' }
        )
        const declared = Number(res.headers.get('content-length') ?? '0')
        if (res.ok && declared <= maxBytes) {
          const bytes = await readBodyCapped(res, maxBytes)
          const mime = bytes ? sniffIconMime(bytes) : null
          if (bytes && mime) dataUrl = `data:${mime};base64,${Buffer.from(bytes).toString('base64')}`
        }
      } catch {
        dataUrl = null
      }
      if (iconCache.size >= 256) iconCache.clear()
      iconCache.set(key, dataUrl)
      return dataUrl
    }
  )

  // Raw CHANGELOG markdown of the latest version; rendered as text nodes.
  ipcMain.handle(
    'plugins:marketplaceChangelog',
    async (event, args: { namespace?: unknown; name?: unknown } | null) => {
      assertAuthorized(event)
      const namespace = marketplacePathSegment(args?.namespace)
      const name = marketplacePathSegment(args?.name)
      const marketplace = resolveConfiguredMarketplace(trust)
      const res = await registryFetch(
        `${marketplace.registryUrl.replace(/\/+$/, '')}/api/extensions/${namespace}/${name}/changelog`
      )
      if (!res.ok) throw new Error(`marketplace changelog failed: HTTP ${res.status}`)
      const body = (await res.json()) as { markdown?: unknown }
      return typeof body.markdown === 'string' ? body.markdown : null
    }
  )

  // Read-only detail for the Marketplace detail view. Trust metadata and
  // signed envelopes stay main-side: the renderer only needs display fields,
  // and install still re-fetches and verifies through prepareInstall.
  // Shared with the agent's read-only `marketplace_detail` (marketplace.query, B2-a).
  const marketplaceDetail = async (args: { namespace?: unknown; name?: unknown } | null) => {
      const namespace = marketplacePathSegment(args?.namespace)
      const name = marketplacePathSegment(args?.name)
      const marketplace = resolveConfiguredMarketplace(trust)
      const hostTarget = marketplace.trust.expectedTarget ?? currentPluginHostTarget()
      const appVersion = hostAppVersion()
      const getsPrereleases = prereleases.has(`${args?.namespace}.${args?.name}`)
      const base = `${marketplace.registryUrl.replace(/\/+$/, '')}/api/extensions/${namespace}/${name}`
      // Compatibility is computed here from each row's `engines_navide`, so
      // the Registry's own verdict (and its `navide_version` input) is unused.
      const res = await registryFetch(base)
      if (!res.ok) throw new MarketplaceHttpError(`marketplace detail failed: HTTP ${res.status}`, res.status)
      const detail = (await res.json()) as Record<string, unknown> & {
        versions?: Array<Record<string, unknown>>
      }
      // A Registry without the README endpoint (or a package without a
      // README) still yields a usable detail view.
      let readme: string | null = null
      try {
        const readmeRes = await registryFetch(`${base}/readme`)
        if (readmeRes.ok) {
          const body = (await readmeRes.json()) as { markdown?: unknown }
          if (typeof body.markdown === 'string') readme = body.markdown
        }
      } catch {
        readme = null
      }
      return {
        namespace: detail.namespace,
        name: detail.name,
        identity: detail.identity,
        display_name: detail.display_name ?? null,
        description: detail.description ?? null,
        categories: detail.categories ?? [],
        latest_version: detail.latest_version ?? null,
        updated_at: detail.updated_at ?? null,
        download_count: detail.download_count ?? 0,
        rating_average: detail.rating_average ?? 0,
        rating_count: detail.rating_count ?? 0,
        featured: detail.featured ?? false,
        publisher: detail.publisher ?? detail.namespace,
        host_target: hostTarget,
        app_version: appVersion,
        latest_installable_version: newestInstallableVersion(detail.versions ?? [], hostTarget, undefined, getsPrereleases),
        latest_compatible_version: newestInstallableVersion(
          detail.versions ?? [],
          hostTarget,
          appVersion,
          getsPrereleases
        ),
        latest_prerelease_version: typeof detail.latest_prerelease_version === 'string'
          ? detail.latest_prerelease_version
          : null,
        gets_prereleases: getsPrereleases,
        compatible: isEngineCompatible(detail.engines_navide, appVersion),
        min_navide_version: minNavideVersion(detail.engines_navide),
        license: typeof detail.license === 'string' ? detail.license : null,
        repository: httpsLink(detail.repository),
        homepage: httpsLink(detail.homepage),
        icon_path: typeof detail.icon_path === 'string' ? detail.icon_path : null,
        has_changelog: detail.has_changelog === true,
        // Newer Registries only: absent fields hide their block on the page.
        verified_domain:
          typeof detail.verified_domain === 'string' && VERIFIED_DOMAIN_RE.test(detail.verified_domain)
            ? detail.verified_domain
            : null,
        screenshots: Array.isArray(detail.screenshots)
          ? detail.screenshots
            .filter(
              (path): path is string =>
                typeof path === 'string' &&
                path.length <= 256 &&
                ICON_PATH_RE.test(path) &&
                !path.split('/').some((segment) => segment === '.' || segment === '..')
            )
            .slice(0, MARKETPLACE_SCREENSHOT_LIMIT)
          : [],
        extension_pack: Array.isArray(detail.extension_pack)
          ? detail.extension_pack.filter((member): member is string => typeof member === 'string')
          : null,
        versions: (detail.versions ?? []).map((v) => ({
          version: v.version,
          published_at: v.published_at,
          target: v.target,
          yanked: v.yanked,
          trust_tier: v.trust_tier,
          capabilities: v.capabilities ?? [],
          sensitive_capabilities: v.sensitive_capabilities ?? [],
          download_count: v.download_count ?? 0,
          installable: isPluginTargetCompatible(v.target, hostTarget),
          compatible: isEngineCompatible(v.engines_navide, appVersion),
          min_navide_version: minNavideVersion(v.engines_navide),
          channel: typeof v.version === 'string' && isPrereleaseVersion(v.version) ? 'pre-release' : 'stable',
          // Contract 3.4/3.5: shown before download, verified at prepareInstall.
          disclosure: jsonObjectOrNull(v.disclosure),
          scan: jsonObjectOrNull(v.scan),
          registry: jsonObjectOrNull(v.registry),
        })),
        readme,
      }
    }

  ipcMain.handle(
    'plugins:marketplaceDetail',
    async (event, args: { namespace?: unknown; name?: unknown } | null) => {
      assertAuthorized(event)
      const detail = await marketplaceDetail(args)
      // The extension's page on the Registry website, where rating and
      // reporting happen (both need a Navide Cloud sign-in there).
      const site = resolveConfiguredMarketplace(trust).registryUrl.replace(/\/+$/, '')
      return {
        ...detail,
        web_url: `${site}/extensions/${marketplacePathSegment(args?.namespace)}/${marketplacePathSegment(args?.name)}`,
      }
    }
  )

  // B2-a: the backend's read-only Marketplace MCP tools ask through the
  // authenticated Host session; the answer comes from the functions above.
  manager.setMarketplaceQueryHandler?.((query) =>
    answerMarketplaceQuery(query, {
      search: (text, searchOptions) => marketplaceSearch(text, undefined, searchOptions),
      detail: (namespace, name) => marketplaceDetail({ namespace, name }),
      installed: () => {
        // The manifest's own name, for telling same-named plugins apart on a card.
        const names = new Map(manager.listDescriptors().map((d) => [d.id, d.displayName]))
        return listInstalledSummaries().map((summary) => ({
          id: summary.id,
          ...(typeof names.get(summary.id) === 'string' ? { name: names.get(summary.id) as string } : {}),
          packageVersion: summary.packageVersion,
          disabled: summary.disabled,
          hasBackend: manager.installedPackageHasBackend(summary.id),
          ...(summary.source
            ? { source: summary.localSignature === 'verified' ? 'local-signed' : summary.source }
            : {}),
          ...(summary.localSignature === 'revoked' ? { signatureRevoked: true } : {}),
          // A local file version waiting for a restart, which a Marketplace
          // update replaces (stagedLocalCandidate): for the approval card.
          ...(summary.source !== 'local-unsigned' && stagedLocalCandidate(summary.id)
            ? { stagedLocalVersion: lifecycleSelector.read(summary.id)?.candidate?.packageVersion ?? '' }
            : {}),
        }))
      },
      // W1 (S1, S1b): plugins_validate_package and plugins_package. The same
      // checks a local install applies, with the lists refreshed first.
      localValidate: async (path) => {
        await Promise.all([refreshTakedownList(), refreshLocalInstallTrust()])
        return validateLocalPackage(path, localPackageToolDeps())
      },
      localPackage: async (path, packageOptions) => {
        await Promise.all([refreshTakedownList(), refreshLocalInstallTrust()])
        return packageLocalFolder(path, packageOptions, localPackageToolDeps())
      },
      localStage: (path) => stageAgentPackage(path),
    })
  )
  // Staged copies of agent file requests, on disk under Navide's data folder
  // (never the plugins root). Made when the Host starts, which removes what an
  // earlier run left: its requests did not survive the restart.
  const agentStagingStore = new PackageStagingStore<AgentStagedMeta>(
    join(dirname(pluginsRoot), 'plugin-staging', 'agent-file'),
    AGENT_STAGED_TTL_MS,
    'AGENT_STAGING_EXPIRED',
  )
  const agentStaging = (): PackageStagingStore<AgentStagedMeta> => agentStagingStore
  const takeAgentStaged = (stagingId: string) => agentStaging().take(stagingId)
  const stageAgentPackage = async (requested: string): Promise<LocalPackageQueryReport & { stagingId?: string }> => {
    await Promise.all([refreshTakedownList(), refreshLocalInstallTrust()])
    const deps = localPackageToolDeps()
    const { path, folder } = agentPackagePath(requested, deps.protectedRoots)
    if (folder && !developerModeOn()) {
      throw new Error('DEVELOPER_MODE_OFF: a folder loads only with Developer Mode on, which the user turns on in Settings')
    }
    // One read: the report, the approval card and the install all use these bytes.
    const bytes = folder ? null : new Uint8Array(readFileSync(path))
    const signature = folder ? null : readSidecarSignature(path)
    // A folder is checked as Developer Mode loads it (K4), in place.
    const report = folder ? developerFolderReport(path) : await validateLocalBytes(path, bytes!, signature, deps)
    if (!report.valid) return report
    // A request for a version already installed could only fail once approved.
    if (!folder && report.id && report.version && report.target &&
      localVersionAlreadyInstalled({ id: report.id, version: report.version, localTarget: report.target }, pluginsRoot)) {
      return {
        ...report,
        valid: false,
        errors: [`${report.id}@${report.version} is already installed; raise the version to install a changed package`],
      }
    }
    const { id: stagingId } = agentStaging().stage(
      folder ? null : bytes,
      folder ? { kind: 'folder', path } : { kind: 'file', signature },
    )
    return { ...report, stagingId }
  }
  const developerFolderReport = (path: string): LocalPackageQueryReport => {
    const base: LocalPackageQueryReport = {
      path, packageKind: 'folder', valid: false, errors: [], id: null, version: null, target: null,
      digest: null, signature: 'none', disclosure: null, risk: null, scan: null,
    }
    try {
      const described = describeFolder(path)
      assertFolderIdFree(described.pluginId, path)
      const disclosure = described.summary.disclosure as ManifestDisclosure
      return {
        ...base, valid: true, id: described.pluginId, name: described.name, version: String(described.summary.version),
        disclosure, risk: cardRiskLevel(disclosure, null),
      }
    } catch (error) {
      return { ...base, errors: [errorText(error)] }
    }
  }
  const localPackageToolDeps = (): LocalPackageToolDeps => ({
    trust: () => {
      const marketplace = resolveConfiguredMarketplace(trust)
      return {
        pinnedRegistryRootKey: marketplace.trust.pinnedRegistryRootKey,
        trustSnapshot: readRegistryTrustSnapshot(pluginsRoot),
        expectedTarget: marketplace.trust.expectedTarget,
        localInstallTrust: readLocalInstallTrust(pluginsRoot, marketplace.trust.pinnedRegistryRootKey),
      }
    },
    readSignature: readSidecarSignature,
    ...(options.scanLocalPackage ? { scan: options.scanLocalPackage } : {}),
    // Navide's data folder: plugins, consent records, stores.
    protectedRoots: [dirname(pluginsRoot)],
    assertInstallable: (pkg) => {
      const manifest = pkg.manifest as Parameters<typeof assertEngineCompatible>[2]
      if (isManifestV2(manifest as never) && (manifest as { extensionPack?: unknown }).extensionPack) {
        throw new Error(`${pkg.id} is an extension pack; packs install only from the Marketplace`)
      }
      assertEngineCompatible(pkg.id, pkg.version, manifest, hostAppVersion())
    },
  })

  // Update detection for installed Registry packages: compares each installed
  // version against the newest version this Host can install. Detection only —
  // installing the update goes through the normal prepareInstall/commitInstall
  // consent path. The last answer is kept for windows that open later.
  let pendingUpdates: PluginUpdateInfo[] = []
  // Newer official versions of bundled plugins that disclose more than the
  // bundled copy (refreshBundledOfficial): offered like any other update.
  let bundledPendingUpdates: PluginUpdateInfo[] = []
  // The update badge only: a malformed listing disclosure means no badge.
  const listedPermissionChange = (id: string, listed: unknown): 'more' | 'same' | undefined => {
    const from = activeDisclosure(id)
    if (!from || !jsonObjectOrNull(listed)) return undefined
    try {
      return diffDisclosure(from, listed as ManifestDisclosure).widened ? 'more' : 'same'
    } catch {
      return undefined
    }
  }
  const checkInstalledUpdates = async (): Promise<PluginUpdateInfo[]> => {
    const candidates = manager
      .listInstalledPackages()
      .filter((pkg) => pkg.provenance === 'official-registry' && pkg.packageVersion)
    if (candidates.length === 0) {
      pendingUpdates = [...bundledPendingUpdates]
      return pendingUpdates
    }
    const marketplace = resolveConfiguredMarketplace(trust)
    const base = marketplace.registryUrl.replace(/\/+$/, '')
    const hostTarget = marketplace.trust.expectedTarget ?? currentPluginHostTarget()
    const appVersion = hostAppVersion()
    const optedIn = new Set(prereleases.list())
    const checked = await Promise.all(
      candidates.map(async (pkg) => {
        const dot = pkg.id.indexOf('.')
        if (dot <= 0) return null
        const namespace = pkg.id.slice(0, dot)
        const name = pkg.id.slice(dot + 1)
        try {
          const url = `${base}/api/extensions/${encodeURIComponent(namespace)}/${encodeURIComponent(name)}`
          const res = await extensionDetailFetch(url, () => registryFetch(url))
          // A Testplace build is not listed publicly until it is promoted.
          if (res.status === 404 && activeRegistryChannel(pkg) === 'testplace') return null
          if (!res.ok) return { failed: pkg.id, reason: `HTTP ${res.status}` }
          const detail = (await res.json()) as {
            versions?: Array<{
              version?: unknown
              target?: unknown
              yanked?: unknown
              engines_navide?: unknown
              disclosure?: unknown
              scan?: unknown
            }>
          }
          // D-f: a rescan of the installed version that found new items is
          // noticed once, from this same answer (no request of its own).
          try {
            const finding = rescanFinding(
              installScans.get(pkg.id, pkg.packageVersion!), detail.versions ?? [], pkg.packageVersion!, hostTarget
            )
            if (finding && installScans.noticeOnce(pkg.id, pkg.packageVersion!, finding.digest)) {
              rescanNotices.push({ id: pkg.id, version: pkg.packageVersion!, added: finding.added })
            }
          } catch (error) {
            console.warn(`[plugins] rescan check for ${pkg.id} failed: ${error instanceof Error ? error.message : String(error)}`)
          }
          // A stable user is never offered a pre-release. Switching the opt-in
          // off again never downgrades: a newer stable release is offered
          // once it exists.
          const latestVersion = newestInstallableVersion(
            detail.versions ?? [],
            hostTarget,
            appVersion,
            optedIn.has(pkg.id)
          )
          if (!latestVersion || !isUpdateAvailable(pkg.packageVersion!, latestVersion)) return null
          const permissionChange = listedPermissionChange(
            pkg.id,
            (detail.versions ?? []).find((row) => row.version === latestVersion && jsonObjectOrNull(row.disclosure))
              ?.disclosure
          )
          return {
            id: pkg.id,
            namespace,
            name,
            installedVersion: pkg.packageVersion!,
            latestVersion,
            ...(permissionChange ? { permissionChange } : {}),
          }
        } catch (error) {
          // One unreachable package must not hide updates for the others.
          return { failed: pkg.id, reason: error instanceof Error ? error.message : String(error) }
        }
      })
    )
    // A package the Registry did not answer for keeps its last known update
    // (while it is still newer than what is installed) instead of reading as
    // "up to date".
    const failures = checked.filter(
      (entry): entry is { failed: string; reason: string } => entry !== null && 'failed' in entry
    )
    const next: PluginUpdateInfo[] = []
    for (const [index, entry] of checked.entries()) {
      if (entry === null) continue
      if (!('failed' in entry)) {
        next.push(entry)
        continue
      }
      const pkg = candidates[index]
      const previous = pendingUpdates.find((update) => update.id === pkg.id)
      if (previous && isUpdateAvailable(pkg.packageVersion!, previous.latestVersion)) {
        next.push({ ...previous, installedVersion: pkg.packageVersion! })
      }
    }
    pendingUpdates = [...next, ...bundledPendingUpdates]
    // The merged answer is kept for `plugins:pendingUpdates`; the caller still
    // learns that the check was incomplete.
    if (failures.length > 0) {
      throw new Error(
        `update check failed for ${failures
          .map((failure) => `${failure.failed} (${failure.reason})`)
          .join(', ')}; their last known updates were kept`
      )
    }
    return pendingUpdates
  }

  // P3 (0.2.45): a bundled first-party plugin follows the Marketplace. A newer
  // official version that discloses exactly what the bundled copy does is
  // verified and staged for the next launch; one that discloses more is
  // offered as an update. Offline or unverifiable: the bundled copy serves.
  const bundledRefreshTimeoutMs = options.bundledRefreshTimeoutMs ?? 15_000
  // A version that needed approval or failed is downloaded once per launch,
  // not on every pass; the user's own update flow does not read this.
  const bundledRefreshSettled = new Map<string, BundledRefreshOutcome>()
  const refreshBundledOfficial = async (): Promise<BundledRefreshOutcome[]> => {
    const marketplace = resolveConfiguredMarketplace(trust)
    const base = marketplace.registryUrl.replace(/\/+$/, '')
    const hostTarget = marketplace.trust.expectedTarget ?? currentPluginHostTarget()
    // The prepared entries this refresh made: discard drops only these.
    const own = new Map<string, { pkg: PreparedInstall }>()
    const outcomes = await refreshBundledOfficialPlugins({
      candidates: () => manager.listInstalledPackages()
        .filter((pkg) => pkg.provenance === 'factory-bundled' && pkg.packageVersion && isOfficialPluginId(pkg.id))
        .filter((pkg) => !disabledPlugins.has(pkg.id) && !prepared.has(pkg.id) && !activeTransactions.has(pkg.id))
        .filter((pkg) => !lifecycleSelector.read(pkg.id)?.candidate)
        .map((pkg) => {
          const dir = manager.getDescriptor(pkg.id)?.packageDir
          let manifest: ReturnType<typeof parseInstalledManifest> | null = null
          try {
            if (dir) manifest = parseInstalledManifest(parseManifestJson(readFileSync(join(dir, 'manifest.json'), 'utf8')))
          } catch {
            manifest = null
          }
          return {
            id: pkg.id,
            version: pkg.packageVersion!,
            disclosure: manifest && isManifestV2(manifest)
              ? computeDisclosure(manifest as unknown as DisclosureManifestInput)
              : null,
            hasViews: manifest ? manifestHasViews(manifest) : undefined,
          }
        }),
      marketplaceIsOfficial: () => marketplace.trust.registryAuthority === 'official',
      newestVersion: async (id) => {
        const dot = id.indexOf('.')
        const url = `${base}/api/extensions/${encodeURIComponent(id.slice(0, dot))}/${encodeURIComponent(id.slice(dot + 1))}`
        const res = await extensionDetailFetch(url, () => fetch(url, { signal: AbortSignal.timeout(bundledRefreshTimeoutMs) }))
        if (!res.ok) throw new Error(`HTTP ${res.status}`)
        const detail = (await res.json()) as { versions?: Parameters<typeof newestInstallableVersion>[0] }
        // Stable versions only: the pre-release opt-in is per installed package.
        return newestInstallableVersion(detail.versions ?? [], hostTarget, hostAppVersion(), false)
      },
      isNewer: isUpdateAvailable,
      prepare: async (id, version) => {
        const dot = id.indexOf('.')
        const summary = await prepareRegistryInstall({ namespace: id.slice(0, dot), name: id.slice(dot + 1), version })
        const entry = prepared.get(id)
        if (entry) own.set(id, entry)
        const held = entry?.pkg
        return {
          official: held?.official === true,
          disclosure: held && isManifestV2(held.manifest)
            ? computeDisclosure(held.manifest as unknown as DisclosureManifestInput)
            : null,
          hasViews: summary.hasViews,
        }
      },
      diff: diffDisclosure,
      // The disclosure equals the one the user runs, so the risk the commit
      // confirms is the one already accepted with the App (as O1).
      commit: async (id) => {
        await commitRegistryInstall({ id, riskConfirmed: true })
      },
      // As remove does: a package the user prepared meanwhile is never
      // dropped, and one this refresh replaced is put back.
      discard: (id) => {
        const entry = own.get(id)
        own.delete(id)
        if (!entry || prepared.get(id) !== entry) return
        const replaced = preparedReplaced.get(entry)
        if (replaced) prepared.set(id, replaced)
        else prepared.delete(id)
      },
      warn: (message) => console.warn(message),
      settled: bundledRefreshSettled,
    })
    bundledPendingUpdates = outcomes.flatMap((outcome) => {
      if (outcome.result !== 'needs-approval') return []
      const dot = outcome.id.indexOf('.')
      return [{
        id: outcome.id,
        namespace: outcome.id.slice(0, dot),
        name: outcome.id.slice(dot + 1),
        installedVersion: outcome.from,
        latestVersion: outcome.to,
        permissionChange: 'more' as const,
      }]
    })
    return outcomes
  }

  // D2: the per-extension "Get pre-releases" switch, default off. Turning it
  // on or off only changes which versions count as candidates; nothing is
  // installed until the user runs the normal update/install flow.
  const setPrereleaseFor = (args: { id?: unknown; enabled?: unknown } | null) => {
    if (!isValidManifestV2PluginId(args?.id)) throw new Error('invalid plugin id')
    if (typeof args?.enabled !== 'boolean') throw new Error('invalid pre-release setting')
    prereleases.set(args.id, args.enabled)
    return { id: args.id, enabled: args.enabled }
  }
  ipcMain.handle(
    'plugins:setPrerelease',
    async (event, args: { id?: unknown; enabled?: unknown } | null) => {
      assertAuthorized(event)
      return setPrereleaseFor(args)
    }
  )

  /** Every plugin id this Host has installed, including staged candidates. */
  const installedPluginIds = (): Set<string> => {
    const ids = new Set<string>()
    for (const descriptor of manager.listDescriptors()) ids.add(descriptor.id)
    for (const pkg of manager.listInstalledPackages()) ids.add(pkg.id)
    for (const record of lifecycleSelector.list()) if (record.candidate) ids.add(record.pluginId)
    return ids
  }

  /** What installing each pack member would do, from the Registry listing.
   *  Display only: every member is still verified by prepareInstall before
   *  anything is written, and a member that is itself a pack is refused. */
  const resolvePackMembers = async (memberIds: readonly string[]): Promise<PackMemberSummary[]> => {
    const marketplace = resolveConfiguredMarketplace(trust)
    const base = marketplace.registryUrl.replace(/\/+$/, '')
    const hostTarget = marketplace.trust.expectedTarget ?? currentPluginHostTarget()
    const appVersion = hostAppVersion()
    const installed = installedPluginIds()
    const optedIn = new Set(prereleases.list())
    return Promise.all(
      memberIds.map(async (id): Promise<PackMemberSummary> => {
        const none: PackMemberSummary = {
          id,
          status: 'missing',
          display_name: null,
          version: null,
          capabilities: [],
          sensitive_capabilities: [],
          min_navide_version: null,
        }
        if (!isValidManifestV2PluginId(id)) return none
        const dot = id.indexOf('.')
        let detail: Record<string, unknown> & { versions?: Array<Record<string, unknown>> }
        try {
          const res = await registryFetch(
            `${base}/api/extensions/${encodeURIComponent(id.slice(0, dot))}/${encodeURIComponent(id.slice(dot + 1))}`
          )
          if (res.status === 404) return none
          if (!res.ok) return { ...none, status: 'error' }
          detail = (await res.json()) as typeof detail
        } catch {
          return { ...none, status: 'error' }
        }
        const versions = detail.versions ?? []
        const displayName = typeof detail.display_name === 'string' ? detail.display_name : null
        if (Array.isArray(detail.extension_pack) && detail.extension_pack.length > 0) {
          return { ...none, status: 'nested', display_name: displayName }
        }
        const pick = (version: string | null) =>
          versions.find((v) => v.version === version && !v.yanked && isPluginTargetCompatible(v.target, hostTarget))
        const compatibleVersion = newestInstallableVersion(versions, hostTarget, appVersion, optedIn.has(id))
        const targetVersion = newestInstallableVersion(versions, hostTarget, undefined, optedIn.has(id))
        const row = pick(compatibleVersion) ?? pick(targetVersion)
        const summary: PackMemberSummary = {
          ...none,
          display_name: displayName,
          version: typeof row?.version === 'string' ? row.version : null,
          capabilities: Array.isArray(row?.capabilities) ? (row.capabilities as string[]) : [],
          sensitive_capabilities: Array.isArray(row?.sensitive_capabilities)
            ? (row.sensitive_capabilities as string[])
            : [],
          min_navide_version: minNavideVersion(row?.engines_navide),
        }
        if (installed.has(id)) return { ...summary, status: 'installed' }
        if (targetVersion === null) return { ...summary, status: 'unavailable' }
        if (compatibleVersion === null) return { ...summary, status: 'incompatible' }
        return { ...summary, status: 'ready' }
      })
    )
  }

  // Pack detail: each member's name, version and permissions before install.
  ipcMain.handle('plugins:marketplacePackMembers', async (event, args: { members?: unknown } | null) => {
    assertAuthorized(event)
    const members = args?.members
    if (!Array.isArray(members) || members.length > MAX_EXTENSION_PACK_MEMBERS) {
      throw new Error('invalid extension pack members')
    }
    return resolvePackMembers(members.filter((id): id is string => typeof id === 'string'))
  })

  // D5: start a pack install. The pack package itself is downloaded and
  // verified like any Registry package, so its member list is the signed
  // one, but it is never written: the renderer then installs each "ready"
  // member through plugins:prepareInstall/commitInstall, each with its own
  // confirmation. A pack carries no permissions (Manifest v2 refuses them),
  // so it can never widen what a member is granted.
  ipcMain.handle(
    'plugins:preparePack',
    async (event, args: { namespace?: unknown; name?: unknown } | null) => {
      assertAuthorized(event)
      const namespace = marketplacePathSegment(args?.namespace)
      const name = marketplacePathSegment(args?.name)
      const packId = `${String(args?.namespace)}.${String(args?.name)}`
      if (!isValidManifestV2PluginId(packId)) throw new Error('invalid extension pack id')
      const marketplace = resolveConfiguredMarketplace(trust)
      const base = marketplace.registryUrl.replace(/\/+$/, '')
      const hostTarget = marketplace.trust.expectedTarget ?? currentPluginHostTarget()
      const detailRes = await registryFetch(`${base}/api/extensions/${namespace}/${name}`)
      if (!detailRes.ok) throw new Error(`extension not found: HTTP ${detailRes.status}`)
      const detail = (await detailRes.json()) as { display_name?: unknown; versions?: Array<Record<string, unknown>> }
      const version = newestInstallableVersion(
        detail.versions ?? [],
        hostTarget,
        hostAppVersion(),
        prereleases.has(packId)
      )
      if (!version) throw new Error(`no installable version of ${packId} found`)
      const verified = await verifyRegistryPackage({
        namespace: String(args?.namespace),
        name: String(args?.name),
        version,
      })
      const members = isManifestV2(verified.manifest) ? verified.manifest.extensionPack : undefined
      if (!members) throw new Error(`${packId} is not an extension pack`)
      const displayName = typeof detail.display_name === 'string' ? detail.display_name : null
      packSessions.set(packId, {
        version: verified.version,
        displayName,
        members: [...members],
        preInstalled: installedPluginIds(),
      })
      return {
        id: packId,
        version: verified.version,
        display_name: displayName,
        trustTier: verified.trustTier,
        publisherId: verified.publisherId,
        members: await resolvePackMembers(members),
      }
    }
  )

  // End a pack install (finished, or cancelled part-way): record the pack
  // when any member is installed, remembering which members this pack
  // installed. Members already installed before the flow are never counted.
  ipcMain.handle('plugins:finishPack', async (event, args: { id?: unknown } | null) => {
    assertAuthorized(event)
    const id = args?.id
    if (!isValidManifestV2PluginId(id)) throw new Error('invalid extension pack id')
    const session = packSessions.get(id)
    if (!session) throw new Error(`no extension pack install in progress for ${id}`)
    packSessions.delete(id)
    const installed = installedPluginIds()
    const previous = packs.get(id)
    const installedByPack = session.members.filter(
      (member) =>
        installed.has(member) &&
        (!session.preInstalled.has(member) || previous?.installedByPack.includes(member) === true)
    )
    if (!session.members.some((member) => installed.has(member))) {
      return { recorded: false }
    }
    const record: InstalledPackRecord = {
      id,
      ...(session.displayName ? { displayName: session.displayName } : {}),
      version: session.version,
      members: session.members,
      installedByPack,
    }
    packs.put(record)
    return { recorded: true, pack: record }
  })

  const listPacks = (): InstalledPackRecord[] => {
    const installed = installedPluginIds()
    const all = packs.list()
    // A member the user already removed on its own, or that another installed
    // pack still uses, is not offered.
    return all.map((pack) => ({ ...pack, installedByPack: packOnlyMembers(pack, all, installed) }))
  }
  ipcMain.handle('plugins:listPacks', (event): InstalledPackRecord[] => {
    assertAuthorized(event)
    return listPacks()
  })

  // D8: uninstalling a pack removes the pack record and only the members the
  // user chose. The Host removes those members itself, so no caller can take
  // out a member this pack did not install or another pack still uses.
  const removePackFor = async (args: { id?: unknown; members?: unknown } | null) => {
    const id = args?.id
    if (!isValidManifestV2PluginId(id)) throw new Error('invalid extension pack id')
    const members = args?.members ?? []
    if (!Array.isArray(members) || !members.every(isValidManifestV2PluginId)) {
      throw new Error('invalid extension pack members')
    }
    const all = packs.list()
    const pack = all.find((record) => record.id === id)
    const removable = pack ? packOnlyMembers(pack, all, installedPluginIds()) : []
    const refused = members.find((member) => !removable.includes(member))
    if (refused) throw new Error(`${refused} is not removable with ${id}`)
    for (const member of new Set(members)) await uninstallPlugin(member)
    return { removed: packs.remove(id) !== null }
  }
  ipcMain.handle('plugins:removePack', async (event, args: { id?: unknown; members?: unknown } | null) => {
    assertAuthorized(event)
    return removePackFor(args)
  })

  ipcMain.handle('plugins:checkUpdates', async (event) => {
    assertAuthorized(event)
    return checkInstalledUpdates()
  })

  ipcMain.handle('plugins:pendingUpdates', (event) => {
    assertAuthorized(event)
    return pendingUpdates
  })

  /** Download and verify one Registry package (digest, Registry signature,
   *  trust metadata, target and engine) without writing anything. */
  // Testplace (DX report §9.5, plan mcp-navide-0-2-27 W5b). A tester's calls
  // carry the user's Navide Cloud account, which the Host keeps
  // (developerAccount.ts): the renderer never holds the token. Registry
  // refusals reach the window as `TESTPLACE_ERROR [code]: message`.
  const testplaceRegistryCall = async <T = unknown>(
    path: string,
    init: { method?: string; json?: unknown } = {},
  ): Promise<T> => {
    const res = await developerRegistryFetch<T>(path, init, 'account')
    if (res.status >= 200 && res.status < 300) return res.body
    const { code, message } = registryError(res.body)
    throw new Error(`TESTPLACE_ERROR [${code ?? `HTTP_${res.status}`}]: ${message}`)
  }
  const testplaceInstallerDeps = (namespace: string, name: string, version: string, target: string) => ({
    ...defaultInstallerDeps,
    async download() {
      const query = target && target !== 'universal' ? `?target=${encodeURIComponent(target)}` : ''
      const res = await developerRegistryDownload(
        `/api/testplace/${encodeURIComponent(namespace)}/${encodeURIComponent(name)}/${encodeURIComponent(version)}/download${query}`,
        'account',
      )
      if (res.status !== 200) throw new InstallError(`download failed: HTTP ${res.status}`)
      return { bytes: new Uint8Array(res.body), digestHeader: res.digest }
    },
  })

  /** The tests the user joined, newest version first, as the Testplace page shows them. */
  ipcMain.handle('plugins:testplaceList', async (event): Promise<TestplaceListing[]> => {
    assertAuthorized(event)
    const marketplace = resolveConfiguredMarketplace(trust)
    const hostTarget = marketplace.trust.expectedTarget ?? currentPluginHostTarget()
    const appVersion = hostAppVersion()
    const body = await testplaceRegistryCall<{ items?: Array<Record<string, unknown>> }>('/api/testplace')
    return (body.items ?? []).flatMap((item) => {
      if (typeof item.namespace !== 'string' || typeof item.name !== 'string') return []
      const id = `${item.namespace}.${item.name}`
      const versions = Array.isArray(item.versions) ? (item.versions as Array<Record<string, unknown>>) : []
      return [{
        id,
        namespace: item.namespace,
        name: item.name,
        displayName: typeof item.display_name === 'string' ? item.display_name : null,
        description: typeof item.description === 'string' ? item.description : null,
        publisher: typeof item.publisher === 'string' ? item.publisher : item.namespace,
        via: testplaceStore.joinVia(id),
        versions: versions.flatMap((v) => typeof v.version === 'string' ? [{
          version: v.version,
          target: typeof v.target === 'string' ? v.target : 'universal',
          expiresAt: typeof v.expires_at === 'string' ? v.expires_at : null,
          installable: isPluginTargetCompatible(v.target, hostTarget),
          compatible: isEngineCompatible(v.engines_navide, appVersion),
        }] : []),
      }]
    })
  })

  /** Join with what the user pasted: a personal invite (`tpi_`) or a public test code (`tpc_`). */
  const testplaceJoinFor = async (args: { code?: unknown } | null): Promise<{ id: string }> => {
    const token = typeof args?.code === 'string' ? /\btp[ic]_[A-Za-z0-9_-]+/.exec(args.code)?.[0] : undefined
    const via = token ? testplaceJoinVia(token) : null
    if (!token || !via) throw new Error('TESTPLACE_ERROR [BAD_CODE]: not a Testplace invite or test code')
    const joined = await testplaceRegistryCall<{ namespace?: unknown; name?: unknown }>(
      '/api/testplace/join',
      { method: 'POST', json: { token } },
    )
    const id = `${joined.namespace}.${joined.name}`
    if (!isValidManifestV2PluginId(id)) throw new Error('TESTPLACE_ERROR [BAD_RESPONSE]: the Registry did not name a Navide plugin')
    testplaceStore.recordJoin(id, via)
    return { id }
  }
  ipcMain.handle('plugins:testplaceJoin', async (event, args: { code?: unknown } | null): Promise<{ id: string }> => {
    assertAuthorized(event)
    return testplaceJoinFor(args)
  })

  /** Leave a test. An installed build stays installed; it just stops getting new test builds. */
  const testplaceLeaveFor = async (args: { id?: unknown } | null): Promise<{ ok: true }> => {
    if (!isValidManifestV2PluginId(args?.id)) throw new Error('invalid plugin id')
    const dot = args.id.indexOf('.')
    await testplaceRegistryCall(
      `/api/testplace/${encodeURIComponent(args.id.slice(0, dot))}/${encodeURIComponent(args.id.slice(dot + 1))}/leave`,
      { method: 'POST' },
    )
    testplaceStore.forgetJoin(args.id)
    return { ok: true }
  }
  ipcMain.handle('plugins:testplaceLeave', async (event, args: { id?: unknown } | null): Promise<{ ok: true }> => {
    assertAuthorized(event)
    return testplaceLeaveFor(args)
  })

  /** The invite form's Send (the user's, never an agent's): one invitation per
   *  label. The join tokens go back to that form only; nothing here logs them. */
  ipcMain.handle(
    'plugins:testplaceInvite',
    async (event, args: { id?: unknown; labels?: unknown } | null): Promise<DeveloperCallResult> => {
      assertAuthorized(event)
      if (!isValidManifestV2PluginId(args?.id)) throw new Error('invalid plugin id')
      const labels = args?.labels
      if (
        !Array.isArray(labels) ||
        labels.length < 1 ||
        labels.some((label) => typeof label !== 'string' || !label.trim() || label.length > 120)
      ) {
        throw new Error('invitees must be one or more non-empty labels of up to 120 characters')
      }
      const dot = args.id.indexOf('.')
      const res = await developerRegistryFetch(
        `/api/testplace/${encodeURIComponent(args.id.slice(0, dot))}/${encodeURIComponent(args.id.slice(dot + 1))}/invites`,
        { method: 'POST', json: { labels: labels.map((label: string) => label.trim()) } },
        'account',
      )
      if (res.status === 201 || res.status === 200) return { ok: true, status: res.status, body: res.body }
      const { code, message, doc } = registryError(res.body)
      return { ok: false, status: res.status, code, message, doc }
    }
  )

  /** The developer page's Testplace manager (the user's own presses, never an
   *  agent's): list a package's test builds and public test codes, send a
   *  build to Marketplace review, create or revoke a code. A created code is
   *  returned to that page only; nothing here logs it. */
  const testplaceManageFor = async (
      args: { id?: unknown; action?: unknown; version?: unknown; codeId?: unknown; maxTesters?: unknown } | null,
    ): Promise<DeveloperCallResult> => {
      if (!isValidManifestV2PluginId(args?.id)) throw new Error('invalid plugin id')
      const dot = args.id.indexOf('.')
      const base = `/api/testplace/${encodeURIComponent(args.id.slice(0, dot))}/${encodeURIComponent(args.id.slice(dot + 1))}`
      const text = (value: unknown, what: string): string => {
        if (typeof value !== 'string' || !value.trim() || value.length > 128) throw new Error(`invalid ${what}`)
        return encodeURIComponent(value.trim())
      }
      let path: string
      let init: { method?: string; json?: unknown } = {}
      switch (args.action) {
        case 'versions':
          path = `${base}/versions`
          break
        case 'codes':
          path = `${base}/codes`
          break
        case 'promote':
          path = `${base}/versions/${text(args.version, 'version')}/promote`
          init = { method: 'POST' }
          break
        case 'code-create': {
          const maxTesters = args.maxTesters
          if (typeof maxTesters !== 'number' || !Number.isInteger(maxTesters) || maxTesters < 1) {
            throw new Error('maxTesters must be a positive whole number')
          }
          path = `${base}/codes`
          init = { method: 'POST', json: { max_testers: maxTesters } }
          break
        }
        case 'code-revoke':
          path = `${base}/codes/${text(typeof args.codeId === 'number' ? String(args.codeId) : args.codeId, 'code id')}/revoke`
          init = { method: 'POST' }
          break
        default:
          throw new Error('invalid testplace action')
      }
      const res = await developerRegistryFetch(path, init, 'account')
      if (res.status === 201 || res.status === 200) return { ok: true, status: res.status, body: res.body }
      const { code, message, doc } = registryError(res.body)
      return { ok: false, status: res.status, code, message, doc }
    }
  ipcMain.handle(
    'plugins:testplaceManage',
    async (
      event,
      args: { id?: unknown; action?: unknown; version?: unknown; codeId?: unknown; maxTesters?: unknown } | null,
    ): Promise<DeveloperCallResult> => {
      assertAuthorized(event)
      return testplaceManageFor(args)
    }
  )

  const verifyRegistryPackage = async (args: {
    namespace: string
    name: string
    version?: string
    /** A Testplace build: detail and download use the user's Navide Cloud
     *  account (held by the Host), and only an invited tester gets either. */
    testplace?: boolean
  }): Promise<PreparedInstall & { registryFacts: Record<string, unknown> | null }> => {
    const marketplace = resolveConfiguredMarketplace(trust)
    const base = marketplace.registryUrl.replace(/\/+$/, '')
    const detail = (args.testplace
      ? await testplaceRegistryCall(`/api/testplace/${args.namespace}/${args.name}`)
      : await (async () => {
          const detailRes = await registryFetch(`${base}/api/extensions/${args.namespace}/${args.name}`)
          if (!detailRes.ok) throw new Error(`extension not found: HTTP ${detailRes.status}`)
          return detailRes.json()
        })()) as {
      /** Absent on a Testplace detail, whose versions come newest first. */
      latest_version?: string | null
      trust_metadata: RegistryTrustMetadata
      trust_metadata_signature: string
      versions: Array<{
        version: string
        package_digest: string
        target: string
        registry_envelope: RegistryPackageEnvelope
        registry_signature: string
        trust_tier: string
        yanked: boolean
        engines_navide?: string | null
        disclosure?: unknown
        disclosure_envelope?: unknown
        disclosure_signature?: unknown
        scan?: unknown
        registry?: unknown
      }>
    }
    const wanted = args.version ?? (args.testplace ? detail.versions[0]?.version : detail.latest_version)
    const artifacts = detail.versions.filter((v) => v.version === wanted && !v.yanked)
    if (artifacts.length === 0) throw new Error(`no installable version ${wanted ?? '(latest)'} found`)
    // One row per target artifact: take this Host's platform build, else the
    // universal one.
    const versionRow = selectPluginArtifact(
      artifacts,
      marketplace.trust.expectedTarget ?? currentPluginHostTarget()
    )
    // Engine compatibility is checked before anything is downloaded, from
    // the listing, and again below on the verified manifest itself.
    const appVersion = hostAppVersion()
    assertEngineCompatible(
      `${args.namespace}.${args.name}`,
      versionRow.version,
      { engines: { navide: versionRow.engines_navide ?? undefined } },
      appVersion
    )

    // The selected Registry envelope and current root-signed trust metadata
    // are verified against the Host-owned root pin before any install write.
    const result = await prepareInstall({
      registryUrl: marketplace.registryUrl,
      namespace: args.namespace,
      name: args.name,
      version: versionRow.version,
      expectedDigest: versionRow.package_digest,
      target: versionRow.target,
      registryEnvelope: versionRow.registry_envelope,
      registrySignature: versionRow.registry_signature,
      trustMetadata: detail.trust_metadata,
      trustMetadataSignature: detail.trust_metadata_signature,
      claimedTrustTier: versionRow.trust_tier,
      disclosure: versionRow.disclosure,
      disclosureEnvelope: versionRow.disclosure_envelope,
      disclosureSignature: versionRow.disclosure_signature,
      scan: versionRow.scan,
      provenance: 'official-registry',
    }, args.testplace ? testplaceInstallerDeps(args.namespace, args.name, versionRow.version, versionRow.target) : undefined, { ...marketplace.trust, guardOn: guardMaster.on() })
    assertEngineCompatible(result.id, result.version, result.manifest, appVersion)
    // The `registry` facts are unsigned Registry information (contract 3.4).
    return { ...result, registryFacts: jsonObjectOrNull(versionRow.registry) }
  }

  // Shared by the window's install flow and an agent's update whose
  // disclosure is unchanged (O1, setPluginAgentActionHandler below).
  const prepareRegistryInstall = async (args: { namespace: string; name: string; version?: string; testplace?: boolean }) => {
      const result = await verifyRegistryPackage({
        namespace: args.namespace,
        name: args.name,
        ...(args.version !== undefined ? { version: args.version } : {}),
        ...(args.testplace === true ? { testplace: true } : {}),
      })
      assertNoDeveloperFolder(result.id)
      // A pack is never installed as a package: its members are installed one
      // by one through plugins:preparePack and the ordinary install flow.
      if (isManifestV2(result.manifest) && result.manifest.extensionPack) {
        throw new Error(`${result.id} is an extension pack; install it from its Marketplace page`)
      }
      const replaced = prepared.get(result.id)
      const entry = { pkg: result }
      prepared.set(result.id, entry)
      if (replaced) preparedReplaced.set(entry, replaced)
      const disclosureDiff = updateDisclosureDiff(result)
      // Declared agent tools, for the trust dialog; absent when there are none.
      const agentTools = isManifestV2(result.manifest) ? computeDisclosure(result.manifest).agentTools : []
      // From the envelope verifyRegistryPackageTrust just verified, never a file.
      const source = result.registryEvidence
        ? pluginSourceFromLegacyProvenance(
            'official-registry',
            isPrereleaseVersion(result.version),
            result.registryEvidence.receipt.envelope.channel
          )
        : undefined
      return {
        id: result.id,
        version: result.version,
        trustTier: result.trustTier,
        sensitive: result.sensitive,
        containsBackendExecutable: result.containsBackendExecutable,
        hasViews: manifestHasViews(result.manifest),
        ...(agentTools.length > 0 ? { agentTools } : {}),
        requiresConfirmation: result.requiresConfirmation,
        publisherId: result.publisherId,
        requiresPublisherTrust:
          result.registryEvidence !== undefined &&
          !result.official &&
          !publisherTrust.isTrusted(result.publisherId, result.id),
        // Asked exactly as before D-d (user ruling 2026-10-17, option B): the
        // diff is shown in the dialog, never used to skip the confirmation.
        requiresRiskConfirmation: result.requiresConfirmation,
        disclosureDiff,
        disclosure: result.disclosure ?? null,
        scan: result.scan ?? null,
        registry: result.registryFacts,
        ...(source ? { source } : {}),
        ...(source === 'testplace' && result.registryEvidence?.receipt.envelope.expiresAt
          ? { expiresAt: result.registryEvidence.receipt.envelope.expiresAt }
          : {}),
        ...(source === 'testplace' && testplaceStore.joinVia(result.id)
          ? { testplaceVia: testplaceStore.joinVia(result.id)! }
          : {}),
        // D7: a Marketplace install over a local one asks first.
        ...(() => {
          const local = installedLocalPackage(result.id)
          return local
            ? { replacesLocal: { version: local.packageVersion ?? null }, ...backendDataOnReplace(result.id, 'marketplace') }
            : stagedLocalCandidate(result.id)
              ? { replacesLocal: { version: lifecycleSelector.read(result.id)?.candidate?.packageVersion ?? null } }
              : manager.listInstalledPackages().some((pkg) => pkg.id === result.id)
                ? {}
                : backendDataOnReplace(result.id, 'marketplace')
        })(),
      }
  }
  ipcMain.handle(
    'plugins:prepareInstall',
    async (event, args: { namespace: string; name: string; version?: string; testplace?: boolean }) => {
      assertAuthorized(event)
      return prepareRegistryInstall(args)
    }
  )

  /** Manifest v1 packages carry no activation to stage, so they keep the mutable
   *  install path: the verified package is written into `<pluginsRoot>/<id>` and
   *  registered immediately, with no restart. That path revokes the previous
   *  version before writing, so its failure path restores the captured runtime
   *  state (summary, descriptor, grant, backend activation). Manifest v2
   *  installs are staged as an immutable candidate and promoted on restart. */
  const commitLegacyInstall = async (
    pkg: PreparedInstall,
    publisherRequiresTrust: boolean,
    commitTrust: InstallerTrustConfig
  ): Promise<{ id: string; requires: string[] }> => {
    const previousSummary = manager.listInstalledPackages().find((item) => item.id === pkg.id)
    const previousDescriptor = manager.getDescriptor(pkg.id)
    const previousGrant = previousDescriptor?.packageVersion
      ? capabilityGrants.get(pkg.id, previousDescriptor.packageVersion)
      : null
    const previousActivation =
      previousSummary?.provenance === 'official-registry'
        ? loadPluginDir(join(pluginsRoot, pkg.id)).activation
        : undefined
    const previousArtifactDigest = previousActivation
      ? (() => {
          try {
            return sha256Hex(
              new Uint8Array(
                readFileSync(join(pluginsRoot, pkg.id, REGISTRY_ARTIFACT_NAME))
              )
            )
          } catch {
            return undefined
          }
        })()
      : undefined
    const previousPackageVersion = installedPackageVersion(manager, pluginsRoot, pkg.id)
    const previousBackend = previousPackageVersion
      ? manager.getBackendActivation(pkg.id, previousPackageVersion)
      : undefined
    let transaction: ReturnType<typeof commitInstallTransaction> | undefined
    let publisherConsentPersisted = false
    try {
      if (previousPackageVersion) {
        await manager.revokePackageVersion(pkg.id, previousPackageVersion)
      }
      transaction = commitInstallTransaction(pkg, pluginsRoot)
      const descriptor = transaction.descriptor
      if (pkg.registryEvidence) {
        const decision = verifyCommittedInstall(join(pluginsRoot, pkg.id), pkg.id, commitTrust)
        if (decision.action === 'quarantine') {
          throw new Error(`installed plugin quarantined: ${decision.reason}`)
        }
      }
      const summary = manifestToInstalledPackageSummary(pkg.manifest, pkg.provenance)
      // `official` was earned in prepareInstall (Host-authorized Official
      // Registry check); it is what allows a verified `navide.` install to
      // claim its reserved id.
      options.onActivationChange?.({ pluginId: pkg.id })
      manager.registerInstalledPackage(summary, descriptor, { official: pkg.official })
      capabilityGrants.remove(pkg.id)
      if (publisherRequiresTrust) {
        publisherTrust.trust(pkg.publisherId, pkg.id)
        publisherConsentPersisted = true
      }
      options.onPackageInstalled?.(pkg.id)
      // The v1 package now owns `<pluginsRoot>/<id>`; its atomic write moved any
      // staged/active v2 candidate aside, so the selection record must not keep
      // pointing at a directory this install replaced.
      lifecycleSelector.clear(pkg.id)
      transaction.finalize()
      return { id: pkg.id, requires: summary.requires }
    } catch (error) {
      if (publisherConsentPersisted) {
        try {
          publisherTrust.revoke(pkg.publisherId, pkg.id)
        } catch {
          // Preserve the original install failure if consent cleanup fails.
        }
      }
      try {
        // Drain a candidate activated earlier in this transaction before
        // restoring files underneath its launch specification.
        if (manager.hasBackendActivation(pkg.id, pkg.version)) {
          await manager.revokePackageVersion(pkg.id, pkg.version)
        }
        transaction?.rollback()
      } catch (rollbackError) {
        cleanupFailedPluginInstall(manager, options.onActivationChange, pkg.id)
        throw new AggregateError([error, rollbackError], 'Plugin install and rollback failed; runtime remains unavailable.')
      }
      cleanupFailedPluginInstall(manager, options.onActivationChange, pkg.id)
      try {
        if (previousGrant) capabilityGrants.set(pkg.id, previousGrant)
        else capabilityGrants.remove(pkg.id)
      } catch (grantError) {
        throw new AggregateError([error, grantError], 'Plugin install and grant restoration failed; runtime remains unavailable.')
      }
      // Each restoration step is gated on the state it actually replaces: the
      // package summary restores the package, the captured activation restores
      // the backend. A Host can hold a descriptor and an approved backend
      // without an installed-package summary, and that backend must still come
      // back after the revocation this transaction performed.
      try {
        let restoredFactoryActivation: PluginActivationCatalogEntry | undefined
        if (previousSummary) {
          if (previousSummary.provenance === 'factory-bundled' && previousDescriptor?.packageDir) {
            const restored = manager.loadFactoryPlugin(previousDescriptor.packageDir, pkg.id)
            if (!restored.loaded) throw new Error(`Factory package restoration failed: ${restored.reason}`)
            restoredFactoryActivation = restored.activation
          } else {
            manager.registerInstalledPackage(
              previousSummary,
              previousDescriptor,
              { official: previousSummary.provenance === 'official-registry' }
            )
          }
        } else if (previousBackend && previousDescriptor) {
          // Without a summary there is no package registration to carry the
          // descriptor back, and cleanupFailedPluginInstall dropped it. A
          // backend activation is refused without its matching descriptor, so
          // put back the one this Host held before the install. `builtin`
          // records that the Host call site, not package data, is the identity
          // source — as it was for the original registration.
          manager.registerDescriptor(previousDescriptor, { builtin: true })
        }
        if (previousBackend && !manager.hasBackendActivation(pkg.id, previousBackend.packageVersion)) {
          manager.registerBackendActivation(previousBackend)
        }
        if (restoredFactoryActivation) options.onActivationChange?.({ pluginId: pkg.id, activation: restoredFactoryActivation })
        if (previousSummary?.provenance === 'official-registry') {
          if (previousActivation && previousArtifactDigest) {
            const activation = {
              ...previousActivation,
              provenance: 'official-registry' as const,
              artifactDigest: previousArtifactDigest,
            }
            options.onActivationChange?.({ pluginId: pkg.id, activation })
          }
        }
      } catch (restoreError) {
        cleanupFailedPluginInstall(manager, options.onActivationChange, pkg.id)
        throw new AggregateError([error, restoreError], 'Plugin install and runtime restoration failed.')
      }
      throw error
    }
  }

  type CommitInstallArgs = {
    id: string; publisherConfirmed?: boolean; riskConfirmed?: boolean; replaceConfirmed?: boolean; reattachBackendData?: boolean
    /** The user agreed to this install only (an agent's request approved in a
     *  chat): its publisher is not added to the trusted publishers. */
    publisherTrustOnce?: boolean
  }
  // Bookkeeping only: a failed save means the first start asks instead.
  const noteInstallConsent = (pluginId: string, packageVersion: string): void => {
    try {
      options.noteInstallConsent?.(pluginId, packageVersion)
    } catch (error) {
      console.warn(`[plugins] install consent for ${pluginId} not recorded: ${errorText(error)}`)
    }
  }
  // Shared by the window's install flow and an agent's unchanged update (O1).
  const commitRegistryInstall = async (args: CommitInstallArgs) => {
      assertNoDeveloperFolder(args.id)
      // D7: never replace a local install with the Marketplace version unasked.
      if (installedLocalPackage(args.id) && args.replaceConfirmed !== true) {
        throw new Error(`replacing the local file version of ${args.id} requires confirmation`)
      }
      if (installedLocalPackage(args.id)) rememberReattach(args.id, 'marketplace', args.reattachBackendData)
      if (activeTransactions.has(args.id)) {
        throw new Error(`plugin transaction already in progress for ${args.id}`)
      }
      const pending = prepared.get(args.id)
      if (!pending) throw new Error(`no prepared install for ${args.id}; call prepareInstall first`)
      const { pkg } = pending
      // Re-resolve Host-owned trust at commit time. Prepare-time evidence is
      // retained for the transaction, but expiry, root approval, and target
      // policy must not be frozen across the renderer confirmation round trip.
      const commitTrust = resolveConfiguredMarketplace(trust).trust
      const publisherRequiresTrust =
        pkg.registryEvidence !== undefined &&
        !pkg.official &&
        !publisherTrust.isTrusted(pkg.publisherId, pkg.id)
      if (publisherRequiresTrust && args.publisherConfirmed !== true) {
        throw new Error(`publisher trust confirmation is required for ${pkg.publisherId}`)
      }
      const rememberPublisher = publisherRequiresTrust && args.publisherTrustOnce !== true
      if (pkg.requiresConfirmation && args.riskConfirmed !== true) {
        throw new Error(`capability and backend risk confirmation is required for ${args.id}`)
      }
      // Commit deliberately stages only. It never drains the selected package,
      // registers a candidate descriptor, or changes a production grant.
      activeTransactions.add(pkg.id)
      // A v2 commit that fails before its candidate is selected (a preflight
      // that timed out, say) keeps the prepared package, so the user can
      // retry from the same dialog; every retry re-resolves trust and
      // verifies again. A v1 install is used up at once, as before.
      if (!isManifestV2(pkg.manifest)) prepared.delete(args.id)
      try {
        // Manifest v1 packages have no activation to stage, so they keep the
        // mutable install path; v2 installs are staged immutably below.
        if (!isManifestV2(pkg.manifest)) {
          return await commitLegacyInstall(pkg, rememberPublisher, commitTrust)
        }
        const staged = stageInstallCandidate(pkg, pluginsRoot)
        const scanned = loadPluginDir(staged.candidateDir)
        if (scanned.error) throw new Error(`staged candidate is invalid: ${scanned.error}`)
        if (!scanned.activation || !scanned.packageSummary) {
          throw new Error('immutable activation requires a Manifest v2 candidate')
        }
        const decision = verifyCommittedInstall(staged.candidateDir, pkg.id, commitTrust)
        if (decision.action === 'quarantine') {
          throw new Error(`staged candidate quarantined: ${decision.reason}`)
        }
        const activation: PluginActivationCatalogEntry = {
          ...scanned.activation,
          provenance: 'official-registry',
          artifactDigest: decision.artifactDigest,
        }
        if (scanned.descriptor) {
          if (!options.preflightCandidateFrontend) {
            throw new Error('candidate frontend preflight is unavailable')
          }
          await options.preflightCandidateFrontend(scanned.descriptor)
        }
        if (activation.backend) {
          if (!options.preflightCandidateBackend) {
            throw new Error('candidate backend preflight is unavailable')
          }
          await options.preflightCandidateBackend(activation)
        }
        const candidate: PluginPackageSelection = {
          packageVersion: pkg.version,
          target: staged.target,
          artifactDigest: decision.artifactDigest,
        }
        let candidateGrant: HostCapabilityGrant
        if (scanned.descriptor) {
          const policy = scanned.descriptor.capabilityPolicy
          if (!policy || policy.kind !== 'manifest-v2') {
            throw new Error('invalid Manifest v2 capability policy')
          }
          candidateGrant = {
            packageVersion: candidate.packageVersion,
            system: [...policy.system],
            ...(policy.shell ? { shell: policy.shell } : {}),
            ...(policy.shellExecutables ? { shellExecutables: [...policy.shellExecutables] } : {}),
            ...(policy.shell === 'full' && args.riskConfirmed === true
              ? { highRiskShellConfirmed: true as const }
              : {}),
            storage: true,
          }
        } else {
          candidateGrant = { packageVersion: candidate.packageVersion, system: [], storage: true }
        }
        // Used up from here on: a selected candidate is never committed twice.
        // A package prepared anew meanwhile stays.
        if (prepared.get(args.id) === pending) prepared.delete(args.id)
        lifecycleSelector.stageCandidate(pkg.id, candidate, {
          candidateGrant: { selection: candidate, grant: candidateGrant },
        })
        try {
          if (pkg.scan) installScans.record(pkg.id, pkg.version, pkg.scan)
          const kept = lifecycleSelector.read(pkg.id)
          installScans.keepVersions(pkg.id, [kept?.active, kept?.previous, kept?.candidate]
            .filter((selection) => selection !== undefined && selection !== null)
            .map((selection) => selection!.packageVersion))
        } catch (error) {
          console.warn(`[plugins] install scan record for ${pkg.id} failed: ${error instanceof Error ? error.message : String(error)}`)
        }
        if (rememberPublisher) {
          publisherTrust.trust(pkg.publisherId, pkg.id)
        }
        return {
          id: pkg.id,
          requires: scanned.packageSummary.requires,
          restartRequired: true,
        }
      } finally {
        activeTransactions.delete(pkg.id)
      }
  }
  ipcMain.handle('plugins:commitInstall', async (event, args: CommitInstallArgs) => {
    assertAuthorized(event)
    const version = prepared.get(args.id)?.pkg.version
    const committed = await commitRegistryInstall(args)
    if (version !== undefined) noteInstallConsent(committed.id, version)
    return activateIfFirstInstall(committed)
  })

  // DX report A1 (card K3): install a `.vsix` the user picked in this window.
  // The file comes only from the Host's own dialog; the call takes no
  // arguments, so neither a plugin, an agent nor the environment can name
  // one. The file is read once, here; every later step uses those bytes.
  // MED-1 on #425: fetch the root-signed takedown list before a file install,
  // so a Host that never stored one still checks it. Any failure leaves the
  // stored list as it was; the dialog then says the check could not be done.
  const refreshTakedownList = async (): Promise<void> => {
    try {
      const marketplace = resolveConfiguredMarketplace(trust)
      const base = marketplace.registryUrl.replace(/\/+$/, '')
      const listing = await registryFetch(`${base}/api/extensions?limit=1`)
      if (!listing.ok) return
      const item = ((await listing.json()) as { items?: Array<Record<string, unknown>> }).items?.[0]
      if (typeof item?.namespace !== 'string' || typeof item.name !== 'string') return
      const res = await registryFetch(`${base}/api/extensions/${encodeURIComponent(item.namespace)}/${encodeURIComponent(item.name)}`)
      if (!res.ok) return
      const detail = (await res.json()) as { trust_metadata: RegistryTrustMetadata; trust_metadata_signature: string }
      verifyRegistryTrustMetadata(
        detail.trust_metadata,
        detail.trust_metadata_signature,
        marketplace.trust.pinnedRegistryRootKey,
        marketplace.trust.now,
      )
      const snapshot = {
        schemaVersion: 1 as const,
        metadata: detail.trust_metadata,
        metadataSignature: detail.trust_metadata_signature,
      }
      let stored: Uint8Array | null = null
      try {
        stored = new Uint8Array(readFileSync(join(pluginsRoot, REGISTRY_TRUST_SNAPSHOT_NAME)))
      } catch {
        stored = null
      }
      assertRegistryTrustSnapshotDoesNotRollback(stored, snapshot)
      writeRegistryTrustSnapshot(pluginsRoot, snapshot)
    } catch (error) {
      console.warn(`[plugins] takedown list not refreshed before a file install: ${errorText(error)}`)
    }
  }

  // W1 (A3, digest takedown): the root-signed document a local install checks
  // its file against. Refreshed before every file install like the takedown
  // list; any failure keeps the stored one, and without one the file is shown
  // as unsigned-or-unverifiable and no digest is refused.
  const refreshLocalInstallTrust = async (): Promise<void> => {
    try {
      const marketplace = resolveConfiguredMarketplace(trust)
      const base = marketplace.registryUrl.replace(/\/+$/, '')
      const res = await registryFetch(`${base}${LOCAL_INSTALL_TRUST_PATH}`)
      if (!res.ok) return
      const body = (await res.json()) as { local_trust_metadata?: unknown; local_trust_metadata_signature?: unknown }
      writeLocalInstallTrust(
        pluginsRoot,
        body.local_trust_metadata,
        body.local_trust_metadata_signature,
        marketplace.trust.pinnedRegistryRootKey,
      )
    } catch (error) {
      console.warn(`[plugins] local install trust not refreshed: ${errorText(error)}`)
    }
  }

  /** Verify one local `.vsix` already read into memory and hold it for the
   * consent dialog. Shared by the user's own file dialog (K3) and an agent's
   * prefilled request (plugins_install_file_fill); both commit through
   * plugins:commitLocalInstall, so what is installed is these bytes. */
  const prepareLocalFile = async (bytes: Uint8Array, signature: string | null) => {
    await Promise.all([refreshTakedownList(), refreshLocalInstallTrust()])
    const marketplace = resolveConfiguredMarketplace(trust)
    const pkg = prepareLocalInstall(bytes, {
      pinnedRegistryRootKey: marketplace.trust.pinnedRegistryRootKey,
      trustSnapshot: readRegistryTrustSnapshot(pluginsRoot),
      expectedTarget: marketplace.trust.expectedTarget,
      localInstallTrust: readLocalInstallTrust(pluginsRoot, marketplace.trust.pinnedRegistryRootKey),
      signature,
    })
    const localSignature = pkg.localSignature ?? { state: 'none' as const }
    let scan: ScanReport | null = null
    if (options.scanLocalPackage) {
      try {
        scan = await options.scanLocalPackage({
          files: new Map(pkg.entries.flatMap((entry) => {
            const path = entry.type === 'regular' ? canonicalArchivePath(entry.path, 'regular') : null
            return path === null ? [] : [[path, new Uint8Array(entry.data)] as const]
          })),
          artifactDigest: pkg.digest,
          target: pkg.localTarget ?? UNIVERSAL_PLUGIN_TARGET,
          manifest: pkg.manifest,
        })
      } catch (error) {
        // The scan informs the dialog; it never decides the install.
        console.warn(`[plugins] local scan of ${pkg.id} failed: ${errorText(error)}`)
      }
    }
    if (isManifestV2(pkg.manifest) && pkg.manifest.extensionPack) {
      throw new Error(`${pkg.id} is an extension pack; packs install only from the Marketplace`)
    }
    assertNoDeveloperFolder(pkg.id)
    assertEngineCompatible(pkg.id, pkg.version, pkg.manifest, hostAppVersion())
    // Said now, before the consent dialog, in the words staging would use.
    if (localVersionAlreadyInstalled(pkg, pluginsRoot)) {
      throw new InstallError(`immutable candidate already exists for ${pkg.id}@${pkg.version}`)
    }
    preparedLocal.set(pkg.id, pkg)
    const replaced = manager.listInstalledPackages().find((item) => item.id === pkg.id)
    const agentTools = isManifestV2(pkg.manifest) ? computeDisclosure(pkg.manifest).agentTools : []
    return {
      id: pkg.id,
      version: pkg.version,
      trustTier: pkg.trustTier,
      sensitive: pkg.sensitive,
      containsBackendExecutable: pkg.containsBackendExecutable,
      hasViews: manifestHasViews(pkg.manifest),
      ...(agentTools.length > 0 ? { agentTools } : {}),
      requiresConfirmation: true,
      publisherId: pkg.publisherId,
      requiresPublisherTrust: false,
      requiresRiskConfirmation: true,
      disclosureDiff: updateDisclosureDiff(pkg),
      disclosure: pkg.disclosure ?? null,
      scan,
      localScan: options.scanLocalPackage ? 'ran' : 'unavailable',
      registry: null,
      source: pkg.source,
      localSignature: localSignature.state === 'none'
        ? { state: 'none' }
        : {
            state: localSignature.state,
            publisherId: localSignature.publisherId,
            ...('keyId' in localSignature ? { keyId: localSignature.keyId } : {}),
          },
      digest: pkg.digest,
      takedownChecked: pkg.takedownChecked === true,
      ...(replaced
        ? {
            replaces: {
              version: replaced.packageVersion ?? null,
              source: replaced.source === 'local-unsigned' ? 'local-unsigned' : 'marketplace',
            },
            ...backendDataOnReplace(pkg.id, 'local-unsigned'),
          }
        : backendDataOnReplace(pkg.id, 'local-unsigned')),
    }
  }

  // #643 review L1: after a failed approval of a file install, whether the
  // copy the dialog showed (its digest) is still held here, refused before it
  // was used, so the dialog asks for the file again only once it is gone.
  ipcMain.handle('plugins:preparedLocalInstall', (event, args: { id?: unknown; digest?: unknown } | null) => {
    assertAuthorized(event)
    const pkg = typeof args?.id === 'string' ? preparedLocal.get(args.id) : undefined
    return { present: pkg !== undefined && typeof args?.digest === 'string' && pkg.digest === args.digest }
  })

  ipcMain.handle('plugins:installFromFile', async (event) => {
    assertAuthorized(event)
    const pickFile = options.pickLocalPackageFile
    if (!pickFile) throw new Error('installing from a file is unavailable')
    const path = await pickFile(event)
    if (!path) return null
    // Review LOW-1: only a regular file is read (never a FIFO or a device).
    if (!statSync(path).isFile()) throw new Error('the chosen path is not a regular file')
    const bytes = new Uint8Array(readFileSync(path))
    return prepareLocalFile(bytes, readSidecarSignature(path))
  })

  ipcMain.handle(
    'plugins:commitLocalInstall',
    async (
      event,
      args: { id?: unknown; riskConfirmed?: unknown; replaceConfirmed?: unknown; reattachBackendData?: unknown; expectedDigest?: unknown } | null,
    ) => {
      assertAuthorized(event)
      const id = typeof args?.id === 'string' ? args.id : ''
      const pkg = preparedLocal.get(id)
      if (!pkg) throw new Error(`no prepared local install for ${id}; choose the file again`)
      // An agent's request was approved for the digest its card showed; a file
      // of the same id prepared since (another request, the user's own pick)
      // is not what was approved.
      if (args?.expectedDigest !== undefined && args.expectedDigest !== pkg.digest) {
        throw new Error(`the prepared file of ${id} is not the one that was approved; ask again`)
      }
      assertNoDeveloperFolder(id)
      if (activeTransactions.has(id)) {
        throw new Error(`plugin transaction already in progress for ${id}`)
      }
      // Unreviewed code: consent is always required, whatever it declares.
      if (args?.riskConfirmed !== true) {
        throw new Error(`consent is required to install ${id} from a file`)
      }
      // D7: replacing an installed package of the same id is asked first.
      const installedNow = manager.listInstalledPackages().some((item) => item.id === id) ||
        lifecycleSelector.read(id)?.active !== undefined
      if (installedNow && args?.replaceConfirmed !== true) {
        throw new Error(`replacing the installed ${id} with the file version requires confirmation`)
      }
      rememberReattach(id, 'local-unsigned', args?.reattachBackendData)
      const commitTrust = resolveConfiguredMarketplace(trust).trust
      activeTransactions.add(id)
      preparedLocal.delete(id)
      const candidateRecord = localTrustRecordPath(pluginsRoot, id, 'candidate')
      let committed: { id: string; requires: string[]; restartRequired: true }
      try {
        const staged = stageInstallCandidate(pkg, pluginsRoot)
        const scanned = loadPluginDir(staged.candidateDir)
        if (scanned.error) throw new Error(`staged candidate is invalid: ${scanned.error}`)
        if (!scanned.activation || !scanned.packageSummary) {
          throw new Error('immutable activation requires a Manifest v2 candidate')
        }
        // The consent covers exactly the copy just written under the plugins
        // root, never the file the user picked (which may change later).
        const record = createLocalTrustRecord(staged.candidateDir, {
          source: 'file',
          consentedAt: new Date().toISOString(),
          signer: pkg.localSignature?.state === 'verified' ? pkg.localSignature.signer : null,
          // d5: checked again against the blocked digests at every load.
          artifactDigest: pkg.digest,
        })
        // Review LOW-2: the record must cover exactly the bytes read from the
        // chosen file, not whatever the staged directory holds by now.
        const expected = new Map(pkg.entries
          .filter((entry) => entry.type === 'regular')
          .map((entry) => [canonicalArchivePath(entry.path, 'regular'), sha256Hex(entry.data)] as const))
        const recorded = Object.entries(record.fileDigests)
        if (recorded.length !== expected.size || recorded.some(([path, digest]) => expected.get(path) !== digest)) {
          throw new Error(`the staged copy of ${id} does not match the chosen file`)
        }
        writeLocalTrustRecord(candidateRecord, record)
        const decision = verifyCommittedInstall(staged.candidateDir, id, commitTrust)
        if (decision.action === 'quarantine') {
          throw new Error(`staged candidate refused: ${decision.reason}`)
        }
        const activation: PluginActivationCatalogEntry = {
          ...scanned.activation,
          source: 'local-unsigned',
          artifactDigest: decision.artifactDigest,
        }
        if (scanned.descriptor) {
          if (!options.preflightCandidateFrontend) {
            throw new Error('candidate frontend preflight is unavailable')
          }
          await options.preflightCandidateFrontend(scanned.descriptor)
        }
        if (activation.backend) {
          if (!options.preflightCandidateBackend) {
            throw new Error('candidate backend preflight is unavailable')
          }
          await options.preflightCandidateBackend(activation)
        }
        const candidate: PluginPackageSelection = {
          packageVersion: pkg.version,
          target: staged.target,
          artifactDigest: decision.artifactDigest,
        }
        // The same version-bound grant a Registry candidate gets; it only
        // takes effect when the user restarts the package.
        let candidateGrant: HostCapabilityGrant
        if (scanned.descriptor) {
          const policy = scanned.descriptor.capabilityPolicy
          if (!policy || policy.kind !== 'manifest-v2') {
            throw new Error('invalid Manifest v2 capability policy')
          }
          candidateGrant = {
            packageVersion: candidate.packageVersion,
            system: [...policy.system],
            ...(policy.shell ? { shell: policy.shell } : {}),
            ...(policy.shellExecutables ? { shellExecutables: [...policy.shellExecutables] } : {}),
            ...(policy.shell === 'full' ? { highRiskShellConfirmed: true as const } : {}),
            storage: true,
          }
        } else {
          candidateGrant = { packageVersion: candidate.packageVersion, system: [], storage: true }
        }
        lifecycleSelector.stageCandidate(id, candidate, {
          candidateGrant: { selection: candidate, grant: candidateGrant },
        })
        committed = { id, requires: scanned.packageSummary.requires, restartRequired: true }
      } catch (error) {
        try {
          forgetLocalTrustRecords(pluginsRoot, id, ['candidate'])
        } catch {
          // The install failure stays the reported error.
        }
        throw error
      } finally {
        activeTransactions.delete(id)
      }
      noteInstallConsent(id, pkg.version)
      return activateIfFirstInstall(committed)
    }
  )

  // ---- Card K4 (DX report A2): Developer Mode and developer folders ----
  // The switch lives in a main-process file; only this window's settings page
  // changes it, and every change is audited in the plugin activity log. With
  // it on, the user may load a folder they pick in the Host dialog: it is not
  // reviewed, its content may change at any time, and its consent is bound to
  // the folder and its declared permissions and backend.
  const developerMode = new PluginDeveloperModeStore(pluginsRoot, options.developerModeIntegrity)
  const developerModeOn = (): boolean =>
    pluginDeveloperModeEnabled(process.env, app.isPackaged, developerMode.isEnabled())
  // DESIGN-A2 G3: who asked for each prepared folder travels with it to the
  // consent, and the record beside the store keeps it after the load.
  const preparedFolders = new Map<string, { dir: string; permissionsDigest: string; loadedBy: DeveloperFolderLoadedBy }>()
  const folderMeta = new PluginDeveloperFolderMetaStore(pluginsRoot, developerMode)

  /** What the consent dialog shows for a developer folder, from its manifest. */
  const describeFolder = (dir: string): {
    pluginId: string
    name: string
    permissionsDigest: string
    summary: Record<string, unknown>
  } => {
    const scanned = loadPluginDir(dir)
    if (scanned.error) throw new Error(scanned.error)
    const manifest = parseInstalledManifest(parseManifestJson(readFileSync(join(dir, 'manifest.json'), 'utf8')))
    if (!isManifestV2(manifest) || !scanned.activation) {
      throw new Error('DEVELOPER_FOLDER_V2_ONLY: Developer Mode loads Manifest v2 folders only')
    }
    if (isReservedPluginId(manifest.id)) {
      throw new Error(`DEVELOPER_FOLDER_RESERVED_ID [${manifest.id}]: Developer Mode cannot claim reserved plugin id '${manifest.id}'`)
    }
    // Review MED-1 on #428: the root-signed takedown list applies to a
    // folder as to a file, on every load, reload and start.
    const takedown = localTakedownDecision(manifest, {
      pinnedRootKey: resolveConfiguredMarketplace(trust).trust.pinnedRegistryRootKey,
      snapshot: readRegistryTrustSnapshot(pluginsRoot),
    })
    if (takedown.action === 'blocked') {
      throw new Error(`DEVELOPER_FOLDER_TAKEN_DOWN [${manifest.id}]: ${takedown.reason}`)
    }
    const disclosure = computeDisclosure(manifest as unknown as DisclosureManifestInput)
    const permissionsDigest = developerPermissionsDigest(manifest)
    return {
      pluginId: manifest.id,
      name: manifest.name,
      permissionsDigest,
      summary: {
        id: manifest.id,
        version: manifest.version,
        trustTier: 'unsigned',
        sensitive: sensitiveCapabilities(manifestCapabilities(manifest)),
        containsBackendExecutable: manifest.backend !== undefined,
        hasViews: manifestHasViews(manifest),
        ...(disclosure.agentTools.length > 0 ? { agentTools: disclosure.agentTools } : {}),
        requiresConfirmation: true,
        publisherId: manifest.publisher,
        requiresPublisherTrust: false,
        requiresRiskConfirmation: true,
        disclosureDiff: null,
        disclosure,
        scan: null,
        registry: null,
        source: 'developer-unpacked',
        folder: dir,
        takedownChecked: takedown.blocklistChecked,
      },
    }
  }

  /** A developer folder may not take an id something else installed holds:
   * the grant and the package registration are per id. */
  const assertFolderIdFree = (pluginId: string, dir?: string): void => {
    // A2-5: an entry another program wrote holds its id too, until the user
    // consents to it again or removes it.
    const prior = developerMode.anyFolder(pluginId)
    if (dir !== undefined && prior && resolve(prior.path) !== resolve(dir)) {
      throw new Error(`ANOTHER_DEVELOPER_FOLDER [${pluginId}]: ${pluginId} is loaded from another developer folder (${prior.path}); remove that folder first`)
    }
    const installed = manager.listInstalledPackages().find((pkg) => pkg.id === pluginId)
    if ((installed && installed.provenance !== 'developer-local-unpacked') || lifecycleSelector.read(pluginId)) {
      throw new Error(`DEVELOPER_FOLDER_ID_INSTALLED [${pluginId}]: ${pluginId} is installed; remove it before loading a developer folder with the same id`)
    }
  }

  // ---- DESIGN-A2 G1: automatic reload on file change ----
  // A loaded folder whose record says autoReload (on unless the user turned
  // it off) is watched while Developer Mode is on. A change runs the same
  // checks as the Reload button: same permissions and backend reload it with
  // no consent; anything else unloads it and waits for the user's consent in
  // the main window, however often files change. A folder that cannot be read
  // mid-edit keeps its running version. One reload runs at a time per folder,
  // and changes made during it run one more.
  const folderWatches = new Map<string, FolderWatch>()
  // Review MED-2 on #543: one queue per folder for every reload, manual and
  // automatic, so an unload and a load of the same id never interleave.
  const folderQueues = new Map<string, Promise<void>>()
  const autoReloadQueued = new Set<string>()
  const autoReloading = new Set<string>()
  const reloadErrors = new Map<string, string>()
  const startFolderWatch = options.watchDeveloperFolder ?? watchDeveloperFolder
  const enqueueFolderTask = <T>(pluginId: string, task: () => Promise<T>): Promise<T> => {
    const prior = folderQueues.get(pluginId)
    const run = prior ? prior.then(task) : task()
    const tail = run.then(() => undefined, () => undefined)
    folderQueues.set(pluginId, tail)
    void tail.then(() => {
      if (folderQueues.get(pluginId) === tail) folderQueues.delete(pluginId)
    })
    return run
  }
  const stopWatchingFolder = (pluginId: string): void => {
    folderWatches.get(pluginId)?.close()
    folderWatches.delete(pluginId)
  }
  const syncFolderWatch = (pluginId: string): void => {
    const consent = developerMode.folder(pluginId)
    const loaded = manager.listInstalledPackages().some(
      (pkg) => pkg.id === pluginId && pkg.provenance === 'developer-local-unpacked',
    )
    if (!consent || !loaded || !developerModeOn() || !folderMeta.get(pluginId, consent.path).autoReload) {
      stopWatchingFolder(pluginId)
      return
    }
    if (folderWatches.has(pluginId)) return
    try {
      const watched = startFolderWatch(
        consent.path,
        () => scheduleAutoReload(pluginId),
        // Review LOW-3 on #543: a watch that fails is dropped and said on the
        // card; the next load of the folder starts a new one.
        (error) => {
          if (folderWatches.get(pluginId) !== watched) return
          stopWatchingFolder(pluginId)
          reloadErrors.set(pluginId, `automatic reload stopped: ${errorText(error)}`)
          options.onDeveloperFolderEvent?.({ pluginId, kind: 'reload-failed', error: reloadErrors.get(pluginId)!, running: true })
        },
      )
      folderWatches.set(pluginId, watched)
    } catch (error) {
      reloadErrors.set(pluginId, `automatic reload unavailable: ${errorText(error)}`)
    }
  }
  const developerFolderLoaded = (pluginId: string): boolean => manager.listInstalledPackages().some(
    (pkg) => pkg.id === pluginId && pkg.provenance === 'developer-local-unpacked',
  )
  const autoReloadDeveloperFolder = async (pluginId: string): Promise<void> => {
    const consent = developerMode.folder(pluginId)
    if (!consent || !developerModeOn() || !folderWatches.has(pluginId)) return
    const failed = (error: unknown): void => {
      const running = developerFolderLoaded(pluginId)
      reloadErrors.set(pluginId, errorText(error))
      options.onDeveloperFolderEvent?.({ pluginId, kind: 'reload-failed', error: errorText(error), running })
    }
    // Review MED-3 on #543: the whole folder is checked (manifest, entries,
    // backend executable) before the running version is touched; a folder
    // that fails keeps it.
    let described: ReturnType<typeof describeFolder>
    try {
      described = describeFolder(consent.path)
    } catch (error) {
      failed(error)
      return
    }
    // Review LOW-2 on #543: a file change has no proposer; whoever proposed
    // the folder stays named on the consent it now needs again.
    // Review R2 LOW-1 on #543: every failure on the way to consent is
    // reported like any other (card + event), never only logged.
    const needsConsent = async (permissionsDigest?: string): Promise<void> => {
      stopWatchingFolder(pluginId)
      await unloadDeveloperFolder(pluginId)
      preparedFolders.set(pluginId, {
        dir: consent.path,
        permissionsDigest: permissionsDigest ?? describeFolder(consent.path).permissionsDigest,
        loadedBy: folderMeta.get(pluginId, consent.path).loadedBy,
      })
      reloadErrors.delete(pluginId)
      options.onDeveloperFolderEvent?.({ pluginId, kind: 'needs-consent' })
    }
    if (described.pluginId !== pluginId || described.permissionsDigest !== consent.permissionsDigest) {
      try {
        await needsConsent(described.pluginId === pluginId ? described.permissionsDigest : undefined)
      } catch (error) {
        failed(error)
      }
      return
    }
    try {
      await preflightDeveloperFolder(consent.path)
    } catch (error) {
      failed(error)
      return
    }
    autoReloading.add(pluginId)
    let loaded = false
    try {
      await unloadDeveloperFolder(pluginId)
      loaded = activateDeveloperFolder(pluginId, 'auto-reload')
    } catch (error) {
      failed(error)
      return
    } finally {
      autoReloading.delete(pluginId)
    }
    if (loaded) {
      reloadErrors.delete(pluginId)
      options.onDeveloperFolderEvent?.({ pluginId, kind: 'reloaded' })
      return
    }
    // Review MED-1/MED-3 on #543: activate refused. Say why, honestly: the
    // switch went off, the consent went, or the declaration changed after
    // the check (consent needed); nothing claims "reloaded".
    stopWatchingFolder(pluginId)
    if (!developerModeOn()) {
      options.onDeveloperFolderEvent?.({ pluginId, kind: 'reload-failed', error: 'DEVELOPER_MODE_OFF: Developer Mode was turned off during the reload', running: false })
      return
    }
    if (!developerMode.folder(pluginId)) {
      options.onDeveloperFolderEvent?.({ pluginId, kind: 'reload-failed', error: `${pluginId} is no longer a developer folder`, running: false })
      return
    }
    try {
      await needsConsent()
    } catch (error) {
      failed(error)
    }
  }
  const scheduleAutoReload = (pluginId: string): void => {
    // Changes before a queued run starts are covered by it; changes during a
    // run queue exactly one more.
    if (autoReloadQueued.has(pluginId)) return
    autoReloadQueued.add(pluginId)
    void enqueueFolderTask(pluginId, async () => {
      autoReloadQueued.delete(pluginId)
      await autoReloadDeveloperFolder(pluginId)
    }).catch((error: unknown) => {
      console.warn(`[plugins] automatic reload of ${pluginId} failed: ${errorText(error)}`)
    })
  }

  /** Plan 4a05af P1: before the running version is unloaded, the folder's
   * views are opened hidden and must report ready(), the check an install or
   * update preflight makes; one that does not keeps the running version. The
   * backend is not started here, so two versions of it never run at once: it
   * still stops and starts with the switch. */
  const preflightDeveloperFolder = async (dir: string): Promise<void> => {
    await preflightViews(loadPluginDir(dir).descriptor)
  }

  /** The hidden-view readiness check of a package about to become active:
   * a developer folder before its reload, and (H1) an installed version right
   * before a switch drains the running one. A package without views has
   * nothing to check; its backend is never started early. */
  const preflightViews = async (descriptor: PluginLaunchDescriptor | undefined): Promise<void> => {
    if (descriptor?.views?.length && options.preflightCandidateFrontend) {
      await options.preflightCandidateFrontend(descriptor)
    }
  }

  /** H1: tell the main window a switch drains views now, or has settled. A
   * failure to tell never affects the switch. */
  const reportSwitching = (pluginId: string, toVersion: string, phase: 'start' | 'end'): void => {
    try {
      options.onPackageSwitching?.({ pluginId, toVersion, phase })
    } catch (error) {
      console.warn(`[plugins] switching notice of ${pluginId} was not sent: ${errorText(error)}`)
    }
  }

  /** H1: within one source, a switch hands the SDK view state of the version
   * that ran to the one that runs next, so remounted views restore it. A
   * failed copy is logged; the switch goes on. */
  const carryViewState = async (pluginId: string, fromVersion: string, toVersion: string): Promise<void> => {
    if (!options.carryPluginViewState || fromVersion === toVersion) return
    try {
      await options.carryPluginViewState(pluginId, fromVersion, toVersion)
    } catch (error) {
      console.warn(`[plugins] view state of ${pluginId} was not carried to ${toVersion}: ${errorText(error)}`)
    }
  }

  const unloadDeveloperFolder = async (pluginId: string): Promise<void> => {
    if (!autoReloading.has(pluginId)) stopWatchingFolder(pluginId)
    const installed = manager.listInstalledPackages().find((pkg) => pkg.id === pluginId)
    if (installed?.provenance !== 'developer-local-unpacked') return
    await revokeInstalledPackageRuntime(manager, pluginsRoot, pluginId)
    manager.removeInstalledPlugin(pluginId)
    capabilityGrants.remove(pluginId)
    options.onActivationChange?.({ pluginId })
  }

  /** Load one consented folder: the view's grant and the backend activation.
   * Returns false, loading nothing, when its permissions or backend changed. */
  const activateDeveloperFolder = (pluginId: string, trigger: DeveloperFolderLoadTrigger = 'startup'): boolean => {
    // Review MED-1 on #543: callers await an unload first, during which the
    // user may turn Developer Mode off or remove the folder; nothing loads then.
    if (!developerModeOn()) return false
    const consent = developerMode.folder(pluginId)
    if (!consent) return false
    const described = describeFolder(consent.path)
    if (described.pluginId !== pluginId || described.permissionsDigest !== consent.permissionsDigest) return false
    assertFolderIdFree(pluginId)
    const result = manager.loadExplicitDeveloperPlugin(consent.path, true, { allowBackend: true })
    if (!result.loaded) throw new Error(result.error)
    const scanned = loadPluginDir(consent.path)
    const policy = scanned.descriptor?.capabilityPolicy
    if (scanned.descriptor && policy?.kind === 'manifest-v2' && scanned.descriptor.packageVersion) {
      capabilityGrants.set(pluginId, {
        packageVersion: scanned.descriptor.packageVersion,
        system: [...policy.system],
        ...(policy.shell ? { shell: policy.shell } : {}),
        ...(policy.shellExecutables ? { shellExecutables: [...policy.shellExecutables] } : {}),
        ...(policy.shell === 'full' ? { highRiskShellConfirmed: true as const } : {}),
        storage: true,
      })
    }
    if (scanned.activation) {
      options.onActivationChange?.({
        pluginId,
        activation: { ...scanned.activation, provenance: 'developer-local-unpacked' },
      })
    }
    const lastLoad = { at: new Date().toISOString(), trigger }
    folderMeta.recordLoad(pluginId, consent.path, lastLoad)
    syncFolderWatch(pluginId)
    // A2-3 (G2): the content fingerprint of this load, taken off the load's
    // path and added only while it is still the last load. Disclosed in the
    // "Local folder" info card; never compared, never blocks a load.
    void folderFingerprint(consent.path).then((taken) => {
      if (!existsSync(pluginsRoot) || folderMeta.get(pluginId, consent.path).lastLoad?.at !== lastLoad.at) return
      folderMeta.recordLoad(pluginId, consent.path, { ...lastLoad, ...taken })
    }).catch((error: unknown) => {
      console.warn(`[plugins] fingerprint of developer folder ${pluginId} was not taken: ${errorText(error)}`)
    })
    return true
  }

  const developerModeState = () => ({
    enabled: developerMode.isEnabled(),
    // A2-5 (G5): entries another program wrote, listed until the user consents
    // to them again or removes them; never loaded.
    ...(() => {
      const change = developerMode.externalChange()
      return change ? { externalChange: change } : {}
    })(),
    folders: [
      ...developerMode.folders().map((folder) => ({ ...folder, externallyChanged: false })),
      ...developerMode.untrustedFolders().map((folder) => ({ ...folder, externallyChanged: true })),
    ].map((folder) => ({
      pluginId: folder.pluginId,
      path: folder.path,
      consentedAt: folder.consentedAt,
      ...(({ loadedBy, loadedByUnverified, loadedByUnsigned, autoReload, lastLoad }) => ({
        loadedBy,
        ...(loadedByUnverified ? { loadedByUnverified } : {}),
        ...(loadedByUnsigned ? { loadedByUnsigned } : {}),
        autoReload,
        ...(lastLoad ? { lastLoad } : {}),
      }))(
        folderMeta.get(folder.pluginId, folder.path),
      ),
      ...(reloadErrors.has(folder.pluginId) ? { reloadError: reloadErrors.get(folder.pluginId) } : {}),
      loaded: manager.listInstalledPackages().some(
        (pkg) => pkg.id === folder.pluginId && pkg.provenance === 'developer-local-unpacked',
      ),
      ...(folder.externallyChanged ? { externallyChanged: true } : {}),
      ...(() => {
        try {
          describeFolder(folder.path)
          return {}
        } catch (error) {
          return { unavailable: errorText(error) }
        }
      })(),
    })),
  })

  ipcMain.handle('plugins:developerMode', (event) => {
    assertAuthorized(event)
    return developerModeState()
  })

  // Card K4: the launch reminder closes for this launch in every window, since
  // each workspace window mounts its own copy. Memory only, so the next launch
  // reminds again.
  let developerModeReminderDismissed = false
  ipcMain.handle('plugins:developerModeReminderDismissed', (event) => {
    assertAuthorized(event)
    return developerModeReminderDismissed
  })
  ipcMain.handle('plugins:dismissDeveloperModeReminder', (event) => {
    assertAuthorized(event)
    developerModeReminderDismissed = true
    for (const win of BrowserWindow.getAllWindows()) {
      if (!win.isDestroyed()) win.webContents.send('plugins:developerModeReminderDismissed')
    }
  })

  ipcMain.handle('plugins:setDeveloperMode', async (event, args: { enabled?: unknown } | null) => {
    assertAuthorized(event)
    if (typeof args?.enabled !== 'boolean') throw new Error('invalid Developer Mode switch value')
    const enabled = args.enabled
    if (developerMode.isEnabled() !== enabled) {
      await developerMode.setEnabled(enabled)
      manager.recordDeveloperModeChange(enabled, hostAppVersion())
      if (!developerModeOn()) {
        try {
          // Review MED-1 on #543: each unload waits behind that folder's
          // reload, which sees the switch off and loads nothing. A2-5: the
          // entries another program wrote are unloaded too.
          for (const folder of [...developerMode.folders(), ...developerMode.untrustedFolders()]) {
            await enqueueFolderTask(folder.pluginId, () => unloadDeveloperFolder(folder.pluginId))
          }
        } finally {
          // G4: a folder chosen but not yet consented to does not outlive the
          // switch, even when an unload fails; turning it on again means
          // choosing the folder again. Review R2 LOW-2 on #543: the watches
          // stop and the reload errors go in the same case.
          preparedFolders.clear()
          for (const pluginId of [...folderWatches.keys()]) stopWatchingFolder(pluginId)
          reloadErrors.clear()
        }
      } else {
        await loadDeveloperFolders('developer-mode-on')
      }
    } else if (!enabled) {
      // A2-5: off already, but another program's "on" may still be in the
      // file; the user's "off" replaces it and its notice goes.
      await developerMode.setEnabled(false)
    }
    return developerModeState()
  })

  ipcMain.handle('plugins:loadFromFolder', async (event) => {
    assertAuthorized(event)
    if (!developerModeOn()) throw new Error('DEVELOPER_MODE_OFF: turn on Developer Mode to load a Navide plugin from a folder')
    const pickFolder = options.pickDeveloperFolder
    if (!pickFolder) throw new Error('loading from a folder is unavailable')
    const dir = await pickFolder(event)
    if (!dir) return null
    const described = describeFolder(dir)
    assertFolderIdFree(described.pluginId, dir)
    preparedFolders.set(described.pluginId, { dir, permissionsDigest: described.permissionsDigest, loadedBy: { kind: 'user' } })
    return described.summary
  })

  // C4: a navide://dev link (navide-plugin dev) names a folder in place of the
  // folder dialog. Any web page can open such a link, so this only describes the
  // folder for the same consent dialog and commit as the user's own pick: it
  // records nothing, loads nothing and never reloads. A folder that is missing
  // or does not check is only refused; a folder already loaded with the same
  // permissions and backend is only reported, its watcher already reloads it.
  // The main window calls this only after the user presses Review on the link.
  ipcMain.handle('plugins:prepareLinkedFolder', async (event, args: { path?: unknown } | null) => {
    assertAuthorized(event)
    if (!developerModeOn()) throw new Error('DEVELOPER_MODE_OFF: turn on Developer Mode to load a Navide plugin from a folder')
    const raw = typeof args?.path === 'string' ? args.path : ''
    if (!raw || raw.length > 1024 || /^[\\/]{2}/.test(raw) || !isAbsolute(raw)) {
      throw new Error('DEVELOPER_FOLDER_NOT_FOUND: the link does not name a local absolute folder')
    }
    // macOS mounts network shares on first access below /net and /Network:
    // refused before the path is touched, and again once it is resolved.
    const networkMount = (path: string): boolean => /^\/(net|Network)(\/|$)/i.test(path)
    if (networkMount(resolve(raw))) throw new Error('DEVELOPER_FOLDER_NOT_FOUND: the link names a network folder')
    let dir: string
    let isDir = false
    try {
      dir = realpathSync(resolve(raw))
      isDir = statSync(dir).isDirectory()
    } catch {
      throw new Error('DEVELOPER_FOLDER_NOT_FOUND: the folder the link names does not exist')
    }
    if (networkMount(dir) || /^[\\/]{2}/.test(dir)) throw new Error('DEVELOPER_FOLDER_NOT_FOUND: the link names a network folder')
    if (!isDir) throw new Error('DEVELOPER_FOLDER_NOT_A_FOLDER: the link names a file, not a folder')
    const described = describeFolder(dir)
    const loaded = developerMode.folder(described.pluginId)
    if (loaded && resolve(loaded.path) === dir && loaded.permissionsDigest === described.permissionsDigest) {
      return { alreadyLoaded: true as const, pluginId: described.pluginId }
    }
    assertFolderIdFree(described.pluginId, dir)
    preparedFolders.set(described.pluginId, { dir, permissionsDigest: described.permissionsDigest, loadedBy: { kind: 'user' } })
    return { alreadyLoaded: false as const, prepared: described.summary }
  })

  /** The user's consent to a developer folder as it is now: recorded, with
   *  who loaded it, after the plugin is unloaded. The caller activates it. */
  const consentToFolder = async (
    id: string,
    dir: string,
    permissionsDigest: string,
    loadedBy: DeveloperFolderLoadedBy,
    version: unknown,
  ): Promise<void> => {
    // No install prepared for this id before the folder took it may commit.
    prepared.delete(id)
    preparedLocal.delete(id)
    await unloadDeveloperFolder(id)
    // The first load of an id takes no data an earlier package of it kept
    // (review HIGH-3 / MED-4 on #425): a developer folder's id is only what
    // its manifest claims. A reload of the same folder keeps its own data.
    const dataRoot = options.nativeBackendDataRoot
    if (!developerMode.folder(id) && dataRoot) {
      const kept = keptNativeBackendDataSource(dataRoot, id)
      if (kept !== null) {
        setAsideNativeBackendData(dataRoot, id, kept)
        forgetKeptNativeBackendDataSource(dataRoot, id)
      }
    }
    await developerMode.consent({
      path: dir,
      pluginId: id,
      permissionsDigest,
      consentedAt: new Date().toISOString(),
    })
    folderMeta.setLoadedBy(id, dir, loadedBy)
    if (typeof version === 'string') noteInstallConsent(id, version)
  }

  ipcMain.handle('plugins:commitFolderLoad', async (event, args: { id?: unknown; riskConfirmed?: unknown; expectedFolder?: unknown } | null) => {
    assertAuthorized(event)
    if (!developerModeOn()) throw new Error('DEVELOPER_MODE_OFF: turn on Developer Mode to load a Navide plugin from a folder')
    const id = typeof args?.id === 'string' ? args.id : ''
    const pending = preparedFolders.get(id)
    if (!pending) throw new Error(`no prepared developer folder for ${id}; choose the folder again`)
    // The folder the consent dialog showed; another prepare of the same id
    // since then (an agent's request, the user's own pick) is not it.
    if (args?.expectedFolder !== undefined && args.expectedFolder !== pending.dir) {
      throw new Error(`DEVELOPER_FOLDER_CHANGED [${id}]: the prepared folder of ${id} is not the one that was approved; choose the folder again`)
    }
    if (args?.riskConfirmed !== true) throw new Error(`consent is required to load ${id} from a folder`)
    preparedFolders.delete(id)
    // What the user saw is what they consent to: a permissions or backend
    // change while the dialog was open asks again.
    const described = describeFolder(pending.dir)
    if (described.pluginId !== id || described.permissionsDigest !== pending.permissionsDigest) {
      throw new Error(`DEVELOPER_FOLDER_CHANGED [${id}]: the permissions or backend of ${id} changed; choose the folder again`)
    }
    assertFolderIdFree(id, pending.dir)
    await consentToFolder(id, pending.dir, pending.permissionsDigest, pending.loadedBy, described.summary.version)
    activateDeveloperFolder(id, 'user-load')
    return developerModeState()
  })

  // W1 (S2): an agent's plugins_install_file_fill. The backend asks the Host
  // to stage the path the agent named (localStage): a `.vsix` is read once,
  // checked and its bytes held here; a folder (Developer Mode on) is checked
  // and its path held. The approval card and the consent dialog show that
  // staged copy, and the main window names it only by its stagingId, never by
  // a path. Nothing is installed here: the same consent dialog and commit as
  // the user's own pick (plugins:commitLocalInstall / plugins:commitFolderLoad)
  // install it, after the user presses. Developer Mode stays the user's switch.
  ipcMain.handle('plugins:prepareAgentFileInstall', async (event, args: { stagingId?: unknown; requester?: unknown } | null) => {
    assertAuthorized(event)
    const stagingId = typeof args?.stagingId === 'string' ? args.stagingId : ''
    const staged = takeAgentStaged(stagingId)
    if (!staged) throw new Error('the staged package of this request is gone; ask the agent to send it again')
    // The user approved: the copy is used now (its bytes are held for the
    // consent dialog like the user's own pick) and its file goes.
    agentStaging().discard(stagingId)
    const meta = staged.meta
    if (meta.kind === 'folder') {
      if (!developerModeOn()) {
        throw new Error('DEVELOPER_MODE_OFF: turn on Developer Mode to load a Navide plugin from a folder')
      }
      const described = describeFolder(meta.path)
      assertFolderIdFree(described.pluginId, meta.path)
      // G3: the caller the approval card named; the main window approved it now.
      const requester = args?.requester !== null && typeof args?.requester === 'object'
        ? args.requester as { callerKind?: unknown; paneName?: unknown }
        : {}
      preparedFolders.set(described.pluginId, {
        dir: meta.path,
        permissionsDigest: described.permissionsDigest,
        loadedBy: {
          kind: 'agent',
          callerKind: typeof requester.callerKind === 'string' ? requester.callerKind : 'unknown',
          ...(typeof requester.paneName === 'string' ? { paneName: requester.paneName } : {}),
          approvedAt: new Date().toISOString(),
        },
      })
      return described.summary
    }
    return prepareLocalFile(staged.bytes!, meta.signature)
  })

  // The user rejected an agent's file request: its staged copy goes now.
  ipcMain.handle('plugins:discardAgentStaged', (event, args: { stagingId?: unknown } | null) => {
    assertAuthorized(event)
    if (typeof args?.stagingId === 'string') agentStaging().discard(args.stagingId)
  })

  const reloadDeveloperPluginFor = async (args: { id?: unknown } | null) => {
    if (!developerModeOn()) throw new Error('DEVELOPER_MODE_OFF: turn on Developer Mode to reload a developer folder')
    const id = typeof args?.id === 'string' ? args.id : ''
    // A2-5 (G5): an entry another program wrote is consented to again, from
    // the folder it names, in the same dialog as a changed permission set.
    // Review MED-2 on #543: behind any automatic reload of the same folder.
    const untrusted = developerMode.folder(id) ? undefined : developerMode.untrustedFolders().find((folder) => folder.pluginId === id)
    if (untrusted) {
      return await enqueueFolderTask(id, async () => {
        const described = describeFolder(untrusted.path)
        if (described.pluginId !== id) throw new Error(`DEVELOPER_FOLDER_CHANGED [${id}]: the permissions or backend of ${id} changed; choose the folder again`)
        await unloadDeveloperFolder(id)
        preparedFolders.set(id, { dir: untrusted.path, permissionsDigest: described.permissionsDigest, loadedBy: { kind: 'user' } })
        return { reloaded: false as const, requiresConsent: true as const, prepared: described.summary }
      })
    }
    if (!developerMode.folder(id)) throw new Error(`${id} is not a developer folder`)
    // Review MED-2 on #543: behind any automatic reload of the same folder.
    return await enqueueFolderTask(id, async () => {
      const consent = developerMode.folder(id)
      if (!consent) throw new Error(`${id} is not a developer folder`)
      if (!developerModeOn()) throw new Error('DEVELOPER_MODE_OFF: turn on Developer Mode to reload a developer folder')
      const described = describeFolder(consent.path)
      if (described.pluginId !== id || described.permissionsDigest !== consent.permissionsDigest) {
        // Changed permissions or backend: unload and ask again. File content
        // alone never asks; it is expected to change during development.
        await unloadDeveloperFolder(id)
        preparedFolders.set(described.pluginId, { dir: consent.path, permissionsDigest: described.permissionsDigest, loadedBy: { kind: 'user' } })
        return { reloaded: false as const, requiresConsent: true as const, prepared: described.summary }
      }
      await preflightDeveloperFolder(consent.path)
      await unloadDeveloperFolder(id)
      if (activateDeveloperFolder(id, 'manual-reload')) {
        reloadErrors.delete(id)
        return { reloaded: true as const, requiresConsent: false as const }
      }
      // Review MED-3 on #543: activate refused after the unload; say why.
      if (!developerModeOn()) throw new Error('DEVELOPER_MODE_OFF: Developer Mode was turned off during the reload')
      if (!developerMode.folder(id)) throw new Error(`${id} is no longer a developer folder`)
      const changed = describeFolder(consent.path)
      preparedFolders.set(changed.pluginId, { dir: consent.path, permissionsDigest: changed.permissionsDigest, loadedBy: { kind: 'user' } })
      return { reloaded: false as const, requiresConsent: true as const, prepared: changed.summary }
    })
  }
  ipcMain.handle('plugins:reloadDeveloperPlugin', async (event, args: { id?: unknown } | null) => {
    assertAuthorized(event)
    return reloadDeveloperPluginFor(args)
  })

  // An agent's plugins_dev_reload, through the change gate. The folder it
  // would reload, as the consent dialog would show it; nothing is unloaded.
  const developerReloadFolder = (id: string): { path: string; consented: string | null } => {
    if (!developerModeOn()) throw new Error('DEVELOPER_MODE_OFF: turn on Developer Mode to reload a developer folder')
    const consent = developerMode.folder(id)
    if (consent) return { path: consent.path, consented: consent.permissionsDigest }
    const untrusted = developerMode.untrustedFolders().find((folder) => folder.pluginId === id)
    if (untrusted) return { path: untrusted.path, consented: null }
    throw new Error(`${id} is not a developer folder`)
  }
  const previewDeveloperReloadFor = async (id: string) => {
    const { path, consented } = developerReloadFolder(id)
    const described = describeFolder(path)
    if (described.pluginId !== id) throw new Error(`DEVELOPER_FOLDER_CHANGED [${id}]: the folder of ${id} now holds ${described.pluginId}`)
    const disclosure = described.summary.disclosure as ManifestDisclosure
    return {
      changed: described.permissionsDigest !== consented,
      permissionsDigest: described.permissionsDigest,
      folder: path,
      trusted: consented !== null,
      capabilities: disclosure.summary.clauses,
      risk: disclosure.risk.level,
    }
  }
  // The approved card is the user's consent to what it showed: the folder is
  // read again and loaded only while its folder and digest are still the card's. A changed
  // permission set is recorded as consented to, by the agent's request the
  // user approved, as plugins:commitFolderLoad records the dialog's.
  const reloadDeveloperPluginForAgent = async (
    id: string, expectedDigest: string, expectedFolder: string, requester: PluginAgentRequester,
  ) => {
    developerReloadFolder(id)
    // Review MED-2 on #543: behind any automatic reload of the same folder.
    return await enqueueFolderTask(id, async () => {
      const { path, consented } = developerReloadFolder(id)
      if (path !== expectedFolder) {
        throw new Error(`DEVELOPER_FOLDER_CHANGED [${id}]: ${id} now loads from another folder than the approved request showed; it was not reloaded`)
      }
      const described = describeFolder(path)
      if (described.pluginId !== id || described.permissionsDigest !== expectedDigest) {
        throw new Error(`DEVELOPER_FOLDER_CHANGED [${id}]: the permissions or backend of ${id} changed after the request was approved; it was not reloaded`)
      }
      await preflightDeveloperFolder(path)
      if (consented === expectedDigest) {
        await unloadDeveloperFolder(id)
      } else {
        assertFolderIdFree(id, path)
        await consentToFolder(id, path, expectedDigest, {
          kind: 'agent',
          callerKind: requester.callerKind,
          ...(requester.paneName ? { paneName: requester.paneName } : {}),
          approvedAt: new Date().toISOString(),
        }, described.summary.version)
      }
      if (!activateDeveloperFolder(id, 'manual-reload')) {
        if (!developerModeOn()) throw new Error('DEVELOPER_MODE_OFF: Developer Mode was turned off during the reload')
        throw new Error(`DEVELOPER_FOLDER_CHANGED [${id}]: the permissions or backend of ${id} changed during the reload; it was not reloaded`)
      }
      reloadErrors.delete(id)
      return { reloaded: true as const }
    })
  }

  // G1: the per-folder automatic reload switch, on by default.
  ipcMain.handle('plugins:setDeveloperFolderAutoReload', async (event, args: { id?: unknown; enabled?: unknown } | null) => {
    assertAuthorized(event)
    const id = typeof args?.id === 'string' ? args.id : ''
    if (typeof args?.enabled !== 'boolean') throw new Error('invalid automatic reload switch value')
    const consent = developerMode.folder(id)
    if (!consent) throw new Error(`${id} is not a developer folder`)
    folderMeta.setAutoReload(id, consent.path, args.enabled)
    syncFolderWatch(id)
    return developerModeState()
  })

  const removeDeveloperFolderFor = async (args: { id?: unknown } | null) => {
    const id = typeof args?.id === 'string' ? args.id : ''
    await unloadDeveloperFolder(id)
    // Its backend data stays, recorded as local, so no later install of the
    // id takes it over. Review LOW-3 on #552: also for an entry another
    // program wrote.
    if (developerMode.anyFolder(id) && options.nativeBackendDataRoot) {
      recordKeptNativeBackendDataSource(options.nativeBackendDataRoot, id, 'local-unsigned')
    }
    await developerMode.forget(id)
    folderMeta.forget(id)
    stopWatchingFolder(id)
    reloadErrors.delete(id)
    return developerModeState()
  }
  ipcMain.handle('plugins:removeDeveloperFolder', async (event, args: { id?: unknown } | null) => {
    assertAuthorized(event)
    return removeDeveloperFolderFor(args)
  })

  // D6: a package installed from a self-hosted Registry is quarantined in a
  // packaged build while Developer Mode is off. Say so instead of letting it
  // disappear: the Extensions page lists these with that reason.
  ipcMain.handle('plugins:selfHostedQuarantine', (event): Array<{ id: string; version: string | null }> => {
    assertAuthorized(event)
    if (marketplaceOverridesAllowed()) return []
    const loaded = new Set(manager.listInstalledPackages().map((pkg) => pkg.id))
    return discoverInstalledRegistryPackageIds(pluginsRoot).flatMap((id) => {
      if (loaded.has(id)) return []
      try {
        const active = lifecycleSelector.read(id)?.active
        const dir = active ? lifecycleSelector.packageDir(id, active) : join(pluginsRoot, id)
        const receipt = JSON.parse(readFileSync(join(dir, REGISTRY_RECEIPT_NAME), 'utf8')) as Record<string, unknown>
        return receipt.registryAuthority === 'self-hosted'
          ? [{ id, version: typeof receipt.version === 'string' ? receipt.version : null }]
          : []
      } catch {
        return []
      }
    })
  })

  // D3 (DX report §9.5): an expired Testplace build is stopped, never
  // silently dropped. Its files, storage and grants stay; the Extensions page
  // lists it with three choices: install the Marketplace version, keep using
  // it (marked expired), or remove it. Keeping is offered only when the build
  // fails on its expiry alone, so a takedown is never kept.
  const currentRegistryTrustContext = (keepAnyExpired = false) => {
    const marketplace = resolveConfiguredMarketplace(trust)
    return {
      pinnedRootKey: marketplace.trust.pinnedRegistryRootKey,
      snapshot: readRegistryTrustSnapshot(pluginsRoot),
      registryAuthority: marketplace.trust.registryAuthority,
      officialRegistryUrl: marketplace.trust.officialRegistryUrl,
      expectedTarget: marketplace.trust.expectedTarget ?? currentPluginHostTarget(),
      now: marketplace.trust.now,
      keepsExpiredTestplace: keepAnyExpired ? () => true : keepsExpiredTestplace,
      withdrawnTestplace,
    }
  }
  const expiredTestplaceBuilds = (): ExpiredTestplaceBuild[] => {
    const loaded = new Set(manager.listInstalledPackages().map((pkg) => pkg.id))
    return discoverInstalledRegistryPackageIds(pluginsRoot).flatMap((id): ExpiredTestplaceBuild[] => {
      if (loaded.has(id)) return []
      try {
        const active = lifecycleSelector.read(id)?.active
        const dir = active ? lifecycleSelector.packageDir(id, active) : join(pluginsRoot, id)
        const decision = verifyInstalledRegistryPackage(dir, id, currentRegistryTrustContext())
        if (decision.action !== 'quarantine') return []
        if (decision.code !== 'TESTPLACE_EXPIRED' && decision.code !== 'TESTPLACE_WITHDRAWN') return []
        const expiresAt = readRegistryReceiptExpiresAt(dir)
        const receipt = JSON.parse(readFileSync(join(dir, REGISTRY_RECEIPT_NAME), 'utf8')) as Record<string, unknown>
        const version = typeof receipt.version === 'string' ? receipt.version : null
        if (decision.code === 'TESTPLACE_WITHDRAWN') {
          // 0.2.28 (review #551 LOW): a withdrawn build the tester disabled is
          // not loaded but has not expired; only expired ones are listed here.
          const now = resolveConfiguredMarketplace(trust).trust.now ?? new Date()
          if (expiresAt !== undefined && Date.parse(expiresAt) > now.getTime()) return []
          return [{ id, version, expiresAt: expiresAt ?? null, canKeep: false, withdrawn: true as const, keepRefusal: 'withdrawn' as const }]
        }
        const kept = verifyInstalledRegistryPackage(dir, id, currentRegistryTrustContext(true))
        return [{
          id,
          version,
          expiresAt: expiresAt ?? null,
          ...(kept.action === 'allow' ? { artifactDigest: kept.artifactDigest } : {}),
          canKeep: kept.action === 'allow',
        }]
      } catch {
        return []
      }
    })
  }

  // S8 T-MED-1 / R-MED-3: whether a test build was taken back, from the
  // Registry's withdrawal list for this tester (never public metadata). The
  // answer is recorded, so every load and spawn refuses a withdrawn build.
  // `unconfirmed` (not signed in, offline, no longer a tester) records nothing.
  const checkTestplaceWithdrawn = async (id: string, version: string): Promise<TestplaceWithdrawalState> => {
    const dot = id.indexOf('.')
    let res: { status: number; body: { withdrawn?: unknown } | null }
    let timer: ReturnType<typeof setTimeout> | undefined
    try {
      const call = developerRegistryFetch<{ withdrawn?: unknown } | null>(
        `/api/testplace/${encodeURIComponent(id.slice(0, dot))}/${encodeURIComponent(id.slice(dot + 1))}/withdrawn`,
        {},
        'account',
      )
      const timeout = new Promise<'timeout'>((resolve) => {
        timer = setTimeout(() => resolve('timeout'), options.testplaceWithdrawalTimeoutMs ?? TESTPLACE_WITHDRAWAL_TIMEOUT_MS)
      })
      const answer = await Promise.race([call, timeout])
      if (answer === 'timeout') return 'unreachable'
      res = answer
    } catch (error) {
      // No developer account in this Host means nobody is signed in.
      return /account is not available/.test(errorText(error)) ? 'signed-out' : 'unreachable'
    } finally {
      clearTimeout(timer)
    }
    if (res.status === 401) return 'signed-out'
    // The Registry's own 404 carries a code: this account is not (or no longer)
    // a tester. A Registry without the route answers 404/405 without one.
    if (res.status === 404 && registryError(res.body).code === 'NOT_FOUND') return 'not-a-tester'
    if (res.status === 404 || res.status === 405) return 'registry-outdated'
    if (res.status !== 200) return 'unreachable'
    if (!Array.isArray(res.body?.withdrawn)) return 'registry-outdated'
    const versions = (res.body.withdrawn as Array<{ version?: unknown }>).flatMap((row) =>
      typeof row?.version === 'string' ? [row.version] : [])
    testplaceStore.setWithdrawn(id, versions)
    return versions.includes(version) ? 'withdrawn' : 'live'
  }
  /** The D3 list, with "keep using" offered only when the Registry confirms
   *  this tester's build was not taken back (fail closed). */
  const checkedExpiredTestplaceBuilds = async (): Promise<ExpiredTestplaceBuild[]> =>
    Promise.all(expiredTestplaceBuilds().map(async (build) => {
      if (!build.canKeep || !build.version) return build
      const state = await checkTestplaceWithdrawn(build.id, build.version)
      if (state === 'live') return build
      const { artifactDigest: _digest, ...rest } = build
      return state === 'withdrawn'
        ? { ...rest, canKeep: false, withdrawn: true as const, keepRefusal: 'withdrawn' as const }
        : { ...rest, canKeep: false, keepRefusal: state }
    }))

  // DX report §9.5: a Testplace build the Registry promoted keeps its bytes,
  // so testers do not reinstall. When the public listing has this exact
  // version, target and digest under a non-testplace envelope that verifies,
  // only the receipt is swapped (pluginReceiptPromotion.ts): a staged copy
  // with the new receipt, verified, then renamed into place. The selection,
  // grant and stored data stay; the source reads marketplace from then on.
  // Answers whether it adopted the release; never installs anything else.
  const adoptTestplaceRelease = async (id: string, reload: boolean): Promise<boolean> => {
    const active = lifecycleSelector.read(id)?.active
    if (!active || active.layout === 'legacy-mutable') return false
    const dir = lifecycleSelector.packageDir(id, active)
    if (readRegistryReceiptChannel(dir) !== 'testplace') return false
    const current = JSON.parse(readFileSync(join(dir, REGISTRY_RECEIPT_NAME), 'utf8')) as RegistryInstallReceipt
    const marketplace = resolveConfiguredMarketplace(trust)
    const base = marketplace.registryUrl.replace(/\/+$/, '')
    const dot = id.indexOf('.')
    const url = `${base}/api/extensions/${encodeURIComponent(id.slice(0, dot))}/${encodeURIComponent(id.slice(dot + 1))}`
    const res = await extensionDetailFetch(url, () => registryFetch(url))
    if (!res.ok) return false
    const detail = (await res.json()) as {
      trust_metadata: RegistryTrustMetadata
      trust_metadata_signature: string
      versions?: Array<{ version?: unknown; target?: unknown; package_digest?: unknown; yanked?: unknown; registry_envelope?: RegistryPackageEnvelope; registry_signature?: string }>
    }
    const row = (detail.versions ?? []).find((v) =>
      v.version === current.version && v.target === current.target && v.package_digest === current.artifactDigest && v.yanked !== true)
    const envelope = row?.registry_envelope
    if (!row || !envelope || !row.registry_signature || envelope.channel === 'testplace') return false
    verifyRegistryPackageTrust({
      envelope,
      envelopeSignature: row.registry_signature,
      trustMetadata: detail.trust_metadata,
      trustMetadataSignature: detail.trust_metadata_signature,
      pinnedRootKey: marketplace.trust.pinnedRegistryRootKey,
      expected: {
        artifactDigest: current.artifactDigest,
        packageId: current.packageId,
        version: current.version,
        target: current.target,
        publisherId: current.publisherId,
      },
      expectedHostTarget: marketplace.trust.expectedTarget ?? currentPluginHostTarget(),
      now: marketplace.trust.now,
    })
    const snapshot = { schemaVersion: 1 as const, metadata: detail.trust_metadata, metadataSignature: detail.trust_metadata_signature }
    let stored: Uint8Array | null = null
    try {
      stored = new Uint8Array(readFileSync(join(pluginsRoot, REGISTRY_TRUST_SNAPSHOT_NAME)))
    } catch {
      stored = null
    }
    assertRegistryTrustSnapshotDoesNotRollback(stored, snapshot)
    writeRegistryTrustSnapshot(pluginsRoot, snapshot)
    swapRegistryReceipt(
      pluginsRoot,
      dir,
      id,
      registryReceiptFromEvidence({
        packageId: current.packageId,
        version: current.version,
        publisherId: current.publisherId,
        target: current.target,
        artifactDigest: current.artifactDigest,
        envelope,
        envelopeSignature: row.registry_signature,
        registryAuthority: current.registryAuthority,
      }),
      (staged) => verifyInstalledRegistryPackage(staged, id, currentRegistryTrustContext()),
    )
    testplaceStore.forget(id)
    if (reload && !manager.listInstalledPackages().some((pkg) => pkg.id === id)) {
      const reloaded = manager.loadInstalledPlugins(
        pluginsRoot,
        { provenance: 'official-registry', trust: currentRegistryTrustContext() },
        new Set([id])
      )
      for (const activation of reloaded.activationCatalog) {
        options.onActivationChange?.({ pluginId: activation.pluginId, activation })
      }
    }
    return true
  }

  /** "Install the Navide Marketplace version" first tries this: no download, no new consent. */
  ipcMain.handle('plugins:adoptTestplaceRelease', async (event, args: { id?: unknown } | null): Promise<{ adopted: boolean }> => {
    assertAuthorized(event)
    if (!isValidManifestV2PluginId(args?.id)) throw new Error('invalid plugin id')
    if (activeTransactions.has(args.id)) throw new Error(`plugin transaction already in progress for ${args.id}`)
    activeTransactions.add(args.id)
    try {
      return { adopted: await adoptTestplaceRelease(args.id, true) }
    } finally {
      activeTransactions.delete(args.id)
    }
  })

  ipcMain.handle('plugins:expiredTestplace', async (event): Promise<ExpiredTestplaceBuild[]> => {
    assertAuthorized(event)
    return checkedExpiredTestplaceBuilds()
  })

  // Disclose, don't restrict: an installed Registry package that is stopped
  // because its trust data fails against this computer's clock. Only the
  // console said so before; the Extensions page lists these and points at the
  // clock. The check itself is the unchanged startup / refresh check.
  ipcMain.handle('plugins:clockQuarantine', (event): Array<{ id: string; version: string | null; clock: RegistryClockRefusal }> => {
    assertAuthorized(event)
    const loaded = new Set(manager.listInstalledPackages().map((pkg) => pkg.id))
    return discoverInstalledRegistryPackageIds(pluginsRoot).flatMap((id) => {
      if (loaded.has(id)) return []
      try {
        const active = lifecycleSelector.read(id)?.active
        const dir = active ? lifecycleSelector.packageDir(id, active) : join(pluginsRoot, id)
        const decision = verifyInstalledRegistryPackage(dir, id, currentRegistryTrustContext())
        if (decision.action !== 'quarantine') return []
        const clock = registryClockRefusal(decision.reason)
        if (!clock) return []
        const receipt = JSON.parse(readFileSync(join(dir, REGISTRY_RECEIPT_NAME), 'utf8')) as Record<string, unknown>
        return [{ id, version: typeof receipt.version === 'string' ? receipt.version : null, clock }]
      } catch {
        return []
      }
    })
  })

  // "Keep using (expired)": the user's choice for this exact artifact. It is
  // loaded again at once; an update or a new install of the id asks again.
  ipcMain.handle('plugins:keepExpiredTestplace', async (event, args: { id?: unknown } | null): Promise<{ ok: true }> => {
    assertAuthorized(event)
    if (!isValidManifestV2PluginId(args?.id)) throw new Error('invalid plugin id')
    const id = args.id
    const build = (await checkedExpiredTestplaceBuilds()).find((item) => item.id === id)
    if (!build) throw new Error(`${id} is not an expired Testplace build`)
    if (build.keepRefusal === 'withdrawn') throw new Error(`${id} cannot be kept: its developer or Navide withdrew it`)
    if (build.keepRefusal) {
      throw new Error(`${id} cannot be kept: the Navide Marketplace could not confirm it was not withdrawn (${build.keepRefusal})`)
    }
    if (!build.canKeep || !build.artifactDigest) {
      throw new Error(`${id} cannot be kept: it was taken down or no longer verifies`)
    }
    testplaceStore.keepExpired(id, build.artifactDigest, build.expiresAt ?? '')
    const reloaded = manager.loadInstalledPlugins(
      pluginsRoot,
      { provenance: 'official-registry', trust: currentRegistryTrustContext() },
      new Set([id])
    )
    for (const activation of reloaded.activationCatalog) {
      options.onActivationChange?.({ pluginId: activation.pluginId, activation })
    }
    return { ok: true }
  })

  async function loadDeveloperFolders(trigger: DeveloperFolderLoadTrigger = 'startup'): Promise<void> {
    // A2-5: the signatures are checked from here on (secure storage is asynchronous).
    await developerMode.prepare()
    if (!developerModeOn()) return
    for (const folder of developerMode.folders()) {
      try {
        activateDeveloperFolder(folder.pluginId, trigger)
      } catch (error) {
        console.warn(`[plugins] developer folder ${folder.pluginId} was not loaded: ${errorText(error)}`)
      }
    }
  }

  const restartFor = async (args: { id?: unknown } | null) => {
    const id = assertPluginRemovalTarget(pluginsRoot, args?.id)
    // L1: a first install is active once approved, so a Restart that still
    // follows the commit (an older flow, a second click) has nothing to do.
    const selected = lifecycleSelector.read(id)
    if (selected?.active && !selected.candidate && !selected.activation && !activeTransactions.has(id)) {
      return { id, packageVersion: selected.active.packageVersion, restoredInstances: 0, skippedDestroyedHostWindows: 0 }
    }
    return restartStagedCandidate(id)
  }
  ipcMain.handle('plugins:restart', async (event, args: { id?: unknown } | null) => {
    assertAuthorized(event)
    return restartFor(args)
  })

  /** A first install staged and not yet promoted: a candidate with no active
   * package, no activation in progress and nothing loaded under its id (a
   * factory rollback also leaves only a candidate; the bundled package runs). */
  function isStagedFirstInstall(
    record: ReturnType<PluginActivationSelector['read']>,
  ): record is NonNullable<ReturnType<PluginActivationSelector['read']>> & { candidate: PluginPackageSelection } {
    if (!record?.candidate || record.active || record.activation) return false
    return !manager.getDescriptor(record.pluginId) &&
      !manager.listInstalledPackages().some((pkg) => pkg.id === record.pluginId)
  }

  /** P3: the first Marketplace version of a first-party plugin, staged over
   * the App-bundled copy (by refreshBundledOfficial, or by the user's own
   * install), nothing selected yet. A launch switches to it before the
   * bundled copy has been in use, exactly as Restart would; the bundled copy
   * stays in the installer as the fallback. Only a newer Registry version
   * qualifies, never a local file. */
  function isStagedOverBundled(
    record: ReturnType<PluginActivationSelector['read']>,
  ): record is NonNullable<ReturnType<PluginActivationSelector['read']>> & { candidate: PluginPackageSelection } {
    if (!record?.candidate || record.active || record.activation || !isOfficialPluginId(record.pluginId)) return false
    const bundled = manager.listInstalledPackages().find((pkg) => pkg.id === record.pluginId)
    if (bundled?.provenance !== 'factory-bundled' || !bundled.packageVersion) return false
    if (!isUpdateAvailable(bundled.packageVersion, record.candidate.packageVersion)) return false
    return !isLocalInstalledPackage(pluginsRoot, lifecycleSelector.packageDir(record.pluginId, record.candidate), record.pluginId)
  }

  /** L1: a first install takes effect when the user approves it, through the
   * same cutover Restart runs; nothing runs under the id yet, so nothing is
   * drained. A native backend still asks for its own consent before it
   * starts. One that cannot be activated stays staged (Restart and Discard
   * remain) and the answer says why. An update is left for Restart. */
  async function activateIfFirstInstall<T extends { id: string }>(
    committed: T,
  ): Promise<T | (T & { restartRequired: false; activatedVersion: string }) | (T & { activationError: string })> {
    if (!isStagedFirstInstall(lifecycleSelector.read(committed.id))) return committed
    try {
      const activated = await restartStagedCandidate(committed.id)
      return { ...committed, restartRequired: false, activatedVersion: activated.packageVersion }
    } catch (error) {
      return { ...committed, activationError: errorText(error) }
    }
  }

  /** L3: record a version switch for the main window. A first install is not
   * a switch, and a failure to report never undoes the switch. */
  function reportSwitch(
    id: string,
    fromVersion: string | undefined,
    toVersion: string,
    local: boolean,
    agent?: PluginAgentRequester,
  ): void {
    if (!fromVersion || fromVersion === toVersion) return
    try {
      options.onPackageSwitched?.({
        pluginId: id,
        fromVersion,
        toVersion,
        source: local ? 'local-unsigned' : 'marketplace',
        at: Date.now(),
        ...(agent ? { agent } : {}),
      })
    } catch (error) {
      console.warn(`[plugins] version switch of ${id} was not reported: ${errorText(error)}`)
    }
  }

  /** Promote the staged candidate of `id`: what the Restart button does, and
   * what a launch does for a first install the user never restarted. */
  async function restartStagedCandidate(id: string, trigger: { agent?: PluginAgentRequester } = {}) {
    assertNoDeveloperFolder(id)
    if (activeTransactions.has(id)) {
      throw new Error(`plugin transaction already in progress for ${id}`)
    }
    const selectedBeforeRestart = lifecycleSelector.read(id)
    if (!selectedBeforeRestart?.candidate) {
      throw new Error(`plugin ${id} has no staged candidate to restart`)
    }
    const candidateDir = lifecycleSelector.packageDir(id, selectedBeforeRestart.candidate)
    const restartTrust = resolveConfiguredMarketplace(trust).trust
    const currentTrust = verifyCommittedInstall(candidateDir, id, restartTrust)
    if (currentTrust.action === 'quarantine') {
      throw new Error(`staged candidate quarantined: ${currentTrust.reason}`)
    }
    if (currentTrust.artifactDigest !== selectedBeforeRestart.candidate.artifactDigest) {
      throw new Error('staged candidate artifact identity changed before restart')
    }
    const scanned = loadPluginDir(candidateDir)
    if (scanned.error || !scanned.activation || !scanned.packageSummary) {
      throw new Error(`staged candidate is invalid${scanned.error ? `: ${scanned.error}` : ''}`)
    }
    // Card K3: a candidate installed from a file carries its local source,
    // never the Registry provenance or the official registration.
    const localCandidate = isLocalInstalledPackage(pluginsRoot, candidateDir, id)
    const candidateSource = localCandidate
      ? { source: 'local-unsigned' as const }
      : { provenance: 'official-registry' as const }
    const activation: PluginActivationCatalogEntry = {
      ...scanned.activation,
      ...candidateSource,
      artifactDigest: currentTrust.artifactDigest,
    }
    const previousDescriptor = manager.getDescriptor(id)
    const installedSummary = manager.listInstalledPackages().find((item) => item.id === id)
    const isFactory = installedSummary?.provenance === 'factory-bundled'
    // D7: a change to or from a local source keeps nothing of the replaced
    // package's consent: grant, rollback grant, backend and agent tool answers.
    const sourceReplaced = localCandidate || installedSummary?.source === 'local-unsigned'
    // L4 (D7 decided 2026-10-20): a file update over a file install keeps the
    // replaced version as the rollback target; going back to it asks again.
    const localToLocal = localCandidate && installedSummary?.source === 'local-unsigned'
    // D7: the native backend data moves aside only when the source changes
    // (Marketplace ↔ local file); an update within one source keeps it as on main.
    const replacedSource = dataSourceOf(installedSummary)
    const sourceChanged = installedSummary !== undefined && !isFactory &&
      (replacedSource === 'local-unsigned') !== localCandidate
    // MED-4: one local file replacing another hands over no data either.
    const dataMoves = sourceChanged ||
      (installedSummary !== undefined && localCandidate && replacedSource === 'local-unsigned')
    const incomingSource = localCandidate ? 'local-unsigned' as const : 'marketplace' as const
    const moved: Array<{ root: string; name: string; setAside: string | null; reattached: string | null }> = []
    /** Put every data location back as it was before this restart. Never
     * throws: each failure is returned, and whatever is then at a live path
     * is set aside so the package rolled back to never gets the new source's
     * data (review of cd04b987d). */
    const undoDataMove = (): unknown[] => {
      const errors: unknown[] = []
      for (const place of moved.splice(0).reverse()) {
        try {
          if (place.reattached) returnReattachedNativeBackendData(place.root, place.name, place.reattached)
          if (place.setAside) {
            // A backend of the new source that already started may have made
            // a folder of its own: that one is set aside too, never merged.
            if (existsSync(join(place.root, place.name))) setAsideNativeBackendData(place.root, place.name, incomingSource)
            reattachNativeBackendData(place.root, place.name, place.setAside)
          }
        } catch (error) {
          errors.push(error)
          try {
            if (existsSync(join(place.root, place.name))) setAsideNativeBackendData(place.root, place.name, incomingSource)
          } catch (isolationError) {
            errors.push(isolationError)
          }
        }
      }
      return errors
    }
    const finishSourceReplacement = (): void => {
      if (!sourceReplaced) return
      if (!localToLocal) lifecycleSelector.forgetPrevious(id)
      // The candidate's own install dialog (0.2.31) is not the replaced
      // package's consent, so it stays.
      options.forgetBackendConsent?.(id, selectedBeforeRestart.candidate?.packageVersion)
      if (!localCandidate) forgetLocalTrustRecords(pluginsRoot, id)
    }
    const legacyDir = join(pluginsRoot, id)
    // A v0.2.9 backend-only install has neither a descriptor nor a selector
    // record; its installed summary still names the version living at the
    // mutable legacy path.
    const legacyBackendOnly = !previousDescriptor && !selectedBeforeRestart.active && !isFactory &&
      installedSummary?.provenance === 'official-registry'
    // Backend-only packages deliberately have no frontend descriptor. The
    // durable active selector remains the authoritative runtime identity, so
    // it must still be drained before candidate promotion.
    const previousVersion = previousDescriptor?.packageVersion ?? selectedBeforeRestart.active?.packageVersion ??
      (legacyBackendOnly ? installedSummary?.packageVersion : undefined)
    const previousGrant = previousVersion ? capabilityGrants.get(id, previousVersion) : null
    if (previousVersion && !previousGrant && !isFactory) {
      throw new Error(`active package grant is unavailable for ${id}`)
    }
    let promotedGrant: HostCapabilityGrant
    if (scanned.descriptor) {
      const policy = scanned.descriptor.capabilityPolicy
      if (!policy || policy.kind !== 'manifest-v2') {
        throw new Error('invalid Manifest v2 capability policy')
      }
      const candidateProof = selectedBeforeRestart.candidateGrant
      const fullShellConfirmed = policy.shell === 'full' &&
        (candidateProof
          ? candidateProof.highRiskShellConfirmed === true
          : selectedBeforeRestart.candidateFullShellConfirmed === true)
      if (policy.shell === 'full' && !fullShellConfirmed) {
        throw new Error('staged candidate full-shell approval is unavailable')
      }
      promotedGrant = {
        packageVersion: selectedBeforeRestart.candidate.packageVersion,
        system: [...policy.system],
        ...(policy.shell ? { shell: policy.shell } : {}),
        ...(policy.shellExecutables ? { shellExecutables: [...policy.shellExecutables] } : {}),
        ...(fullShellConfirmed ? { highRiskShellConfirmed: true as const } : {}),
        storage: true,
      }
      if (candidateProof && JSON.stringify(candidateProof) !== JSON.stringify(promotedGrant)) {
        throw new Error('staged candidate grant does not match the current capability policy')
      }
    } else {
      promotedGrant = {
        packageVersion: selectedBeforeRestart.candidate.packageVersion,
        system: [],
        storage: true,
      }
      if (
        selectedBeforeRestart.candidateGrant &&
        JSON.stringify(selectedBeforeRestart.candidateGrant) !== JSON.stringify(promotedGrant)
      ) {
        throw new Error('staged candidate grant does not match the current backend policy')
      }
    }
    activeTransactions.add(id)
    let restartTransaction: PluginPackageRestartTransaction | undefined
    let drainedBackendOnly = false
    let promoted = false
    let switching = false
    try {
      if (!selectedBeforeRestart.active && previousVersion && previousGrant &&
          (previousDescriptor?.packageDir === legacyDir || legacyBackendOnly)) {
        const legacyScanned = loadPluginDir(legacyDir)
        if (!legacyScanned.activation || legacyScanned.activation.packageVersion !== previousVersion) {
          throw new Error('legacy active package is unavailable for migration')
        }
        const legacyTrust = verifyCommittedInstall(legacyDir, id, resolveConfiguredMarketplace(trust).trust)
        if (legacyTrust.action === 'quarantine' || !legacyTrust.target) {
          throw new Error(`legacy active package cannot be verified: ${legacyTrust.action === 'quarantine' ? legacyTrust.reason : 'Registry target is unavailable'}`)
        }
        lifecycleSelector.adoptLegacyActive(id, {
          packageVersion: previousVersion,
          target: legacyTrust.target,
          artifactDigest: legacyTrust.artifactDigest,
          layout: 'legacy-mutable',
        }, previousGrant)
      }
      // H1: the version about to run proves its views report ready before
      // anything of the running one is drained; a failure here leaves it
      // running and the update staged. The backend is never started early.
      await preflightViews(scanned.descriptor)
      if (previousVersion) {
        switching = true
        reportSwitching(id, selectedBeforeRestart.candidate.packageVersion, 'start')
      }
      lifecycleSelector.beginActivation(id, previousGrant && !isFactory ? { previousGrant } : {})
      if (previousVersion) {
        if (previousDescriptor) {
          restartTransaction = await manager.beginPackageRestart(id, previousVersion)
        } else {
          await manager.revokePackageVersion(id, previousVersion)
          drainedBackendOnly = true
        }
      }
      // D7: with the old backend stopped, set its data aside before cutover.
      // A failed move stops the restart here; nothing has been promoted yet.
      // HIGH-3: a fresh install never takes data a removal kept from another
      // source; data kept from its own source is reused exactly as on main.
      // A recorded source applies whatever is installed now: an install path
      // that does not restart (a Manifest v1 package) leaves the record in place.
      const keptRoot = options.nativeBackendDataRoot
      const recordedSource = keptRoot ? recordedNativeBackendDataSource(keptRoot, id) : null
      const keptSource = recordedSource ?? (!installedSummary && keptRoot ? keptNativeBackendDataSource(keptRoot, id) : null)
      if (keptRoot && keptSource !== null && (keptSource === 'local-unsigned' || keptSource !== incomingSource)) {
        const entry: (typeof moved)[number] = { root: keptRoot, name: id, setAside: null, reattached: null }
        moved.push(entry)
        entry.setAside = setAsideNativeBackendData(keptRoot, id, keptSource)
      }
      if (dataMoves) {
        const reattach = pendingReattach.delete(id)
        for (const place of dataPlaces(id)) {
          const entry: (typeof moved)[number] = { ...place, setAside: null, reattached: null }
          moved.push(entry)
          entry.setAside = setAsideNativeBackendData(place.root, place.name, replacedSource)
          const back = reattach ? latestSetAsideNativeBackendData(place.root, place.name, 'marketplace') : null
          if (back) {
            reattachNativeBackendData(place.root, place.name, back)
            entry.reattached = back
          }
        }
      }
      // The old runtime may take time to drain. Re-check the exact candidate
      // bytes and current Registry authority at the cutover seam, not only
      // before the drain started.
      const cutoverSelection = lifecycleSelector.read(id)
      if (
        !cutoverSelection?.candidate ||
        cutoverSelection.candidate.packageVersion !== selectedBeforeRestart.candidate.packageVersion ||
        cutoverSelection.candidate.target !== selectedBeforeRestart.candidate.target ||
        cutoverSelection.candidate.artifactDigest !== selectedBeforeRestart.candidate.artifactDigest
      ) {
        throw new Error('staged candidate identity changed during restart')
      }
      const cutoverTrust = verifyCommittedInstall(candidateDir, id, resolveConfiguredMarketplace(trust).trust)
      if (cutoverTrust.action === 'quarantine') {
        throw new Error(`staged candidate quarantined: ${cutoverTrust.reason}`)
      }
      if (cutoverTrust.artifactDigest !== selectedBeforeRestart.candidate.artifactDigest) {
        throw new Error('staged candidate artifact identity changed during restart')
      }
      const selected = lifecycleSelector.activateCandidate(id)
      promoted = true
      if (localToLocal) retainActiveLocalRecordAsPrevious(pluginsRoot, id)
      if (localCandidate) promoteLocalCandidateRecord(pluginsRoot, id)
      const summary = { ...scanned.packageSummary, ...candidateSource }
      const registration = localCandidate ? {} : { official: true }
      if (scanned.descriptor) {
        manager.registerInstalledPackage(summary, scanned.descriptor, registration)
        capabilityGrants.set(id, promotedGrant)
        manager.setPluginStorageSnapshotSelection(id, {
          activeVersion: selected.active!.packageVersion,
          // D7: the replacing source never reads the replaced one's storage.
          ...(selected.previous && !sourceReplaced ? { previousVersion: selected.previous.packageVersion } : {}),
        })
      } else {
        // Backend-only packages have no frontend descriptor, but they still
        // need a version-bound grant for their next update or rollback.
        manager.registerInstalledPackage(summary, undefined, registration, candidateDir)
        capabilityGrants.set(id, promotedGrant)
        manager.setPluginStorageSnapshotSelection(id, {
          activeVersion: selected.active!.packageVersion,
          // D7: the replacing source never reads the replaced one's storage.
          ...(selected.previous && !sourceReplaced ? { previousVersion: selected.previous.packageVersion } : {}),
        })
      }
      options.onActivationChange?.({ pluginId: id, activation })
      // H1: within one source, the remounted views restore the view state the
      // replaced version left; a change of source hands over nothing (D7).
      if (previousVersion && scanned.descriptor && !sourceReplaced && !isFactory) {
        await carryViewState(id, previousVersion, selected.active!.packageVersion)
      }
      if (restartTransaction && !scanned.descriptor) {
        manager.completePackageRestartWithoutFrontend(restartTransaction)
        restartTransaction = undefined
      }
      if (restartTransaction) {
        const report = await manager.restorePackageRestart(
          restartTransaction,
          selected.active!.packageVersion,
        )
        manager.completePackageRestart(restartTransaction)
        lifecycleSelector.completeActivation(id, { activeGrant: promotedGrant })
        finishSourceReplacement()
        if (options.nativeBackendDataRoot) forgetKeptNativeBackendDataSource(options.nativeBackendDataRoot, id)
        if (!previousVersion) recordFreshInstall(id)
        options.onPackageInstalled?.(id)
        reportSwitch(id, previousVersion, selected.active!.packageVersion, localCandidate, trigger.agent)
        return {
          id,
          packageVersion: selected.active!.packageVersion,
          restoredInstances: report.restoredInstances,
          skippedDestroyedHostWindows: report.skippedDestroyedHostWindows,
        }
      }
      lifecycleSelector.completeActivation(id, { activeGrant: promotedGrant })
      finishSourceReplacement()
      if (options.nativeBackendDataRoot) forgetKeptNativeBackendDataSource(options.nativeBackendDataRoot, id)
      if (!previousVersion) recordFreshInstall(id)
      options.onPackageInstalled?.(id)
      reportSwitch(id, previousVersion, selected.active!.packageVersion, localCandidate, trigger.agent)
      return { id, packageVersion: selected.active!.packageVersion, restoredInstances: 0, skippedDestroyedHostWindows: 0 }
    } catch (error) {
      // A failed data move back is reported with the restart's own error,
      // after the package rollback below has run, never instead of it.
      // The data move back and the package rollback below never depend on
      // each other: both run, and every failure is reported (LOW-7).
      const moveErrors = undoDataMove()
      // Only a move this restart made can fail to come back.
      if (moveErrors.length > 0) {
        // Fail closed until the user sorts the data out: no backend of this
        // id runs again on an earlier consent.
        try {
          options.forgetBackendConsent?.(id)
        } catch (forgetError) {
          moveErrors.push(forgetError)
        }
      }
      // L4 (review M1): a file-over-file switch renamed the consent records at
      // promotion; put them back (the kept version's active again, the
      // candidate's candidate again), so a retry neither overwrites the kept
      // version's record nor loses the one-click way back.
      if (promoted && localToLocal) {
        try {
          swapLocalRecordsForRollback(pluginsRoot, id)
        } catch (recordError) {
          // Fail-closed: a version without its record verifies as a Registry
          // package, which it is not, so it cannot load or be rolled back to.
          console.warn(`[plugins] consent records of ${id} were not restored: ${errorText(recordError)}`)
        }
      }
      if (promoted) {
        try {
          const promotedSelection = lifecycleSelector.read(id)
          const previous = promotedSelection?.previous
          if (previous) {
            const previousDir = lifecycleSelector.packageDir(id, previous)
            const previousTrust = verifyCommittedInstall(
              previousDir,
              id,
              resolveConfiguredMarketplace(trust).trust,
            )
            if (previousTrust.action === 'quarantine') {
              throw new Error(`previous package is unavailable for rollback: ${previousTrust.reason}`)
            }
            if (previousTrust.artifactDigest !== previous.artifactDigest) {
              throw new Error('previous package artifact identity changed before rollback')
            }
            const previousScanned = loadPluginDir(previousDir)
            if (
              previousScanned.error ||
              !previousScanned.activation ||
              !previousScanned.packageSummary
            ) {
              throw new Error(
                `previous package is invalid for rollback${previousScanned.error ? `: ${previousScanned.error}` : ''}`,
              )
            }
            await manager.revokePackageVersion(id, promotedSelection.active!.packageVersion)
            lifecycleSelector.rollbackPromotedActivation(id)
            const retainedGrant = promotedSelection.previousGrant
            if (!retainedGrant) throw new Error('previous package grant is unavailable for rollback')
            capabilityGrants.set(id, retainedGrant)
            const previousSource = evidenceSource(previousDir, id)
            manager.registerInstalledPackage(
              { ...previousScanned.packageSummary, ...previousSource.fields },
              previousScanned.descriptor,
              previousSource.registration,
              previousDir,
            )
            manager.setPluginStorageSnapshotSelection(id, { activeVersion: previous.packageVersion })
            options.onActivationChange?.({
              pluginId: id,
              activation: {
                ...previousScanned.activation,
                ...previousSource.fields,
                artifactDigest: previousTrust.artifactDigest,
              },
            })
            if (restartTransaction && previousScanned.descriptor) {
              await manager.restorePackageRestart(restartTransaction, previous.packageVersion)
              manager.completePackageRestart(restartTransaction)
              restartTransaction = undefined
            }
          } else {
            await manager.revokePackageVersion(id, promotedSelection?.active?.packageVersion ?? selectedBeforeRestart.candidate.packageVersion)
            lifecycleSelector.rollbackPromotedActivation(id)
            manager.removeInstalledPlugin(id, { restoreBuiltin: false })
            if (isFactory && previousDescriptor?.packageDir) {
              // A factory package has no retained Registry selection; its
              // return path is the App bundle it was loaded from.
              const restored = manager.loadFactoryPlugin(previousDescriptor.packageDir, id)
              if (!restored.loaded) throw new Error(`Factory package restoration failed: ${restored.reason}`)
              if (previousGrant) capabilityGrants.set(id, previousGrant)
              else capabilityGrants.remove(id)
              manager.setPluginStorageSnapshotSelection(id, { activeVersion: restored.packageVersion })
              options.onActivationChange?.({ pluginId: id, activation: restored.activation })
              if (restartTransaction) {
                await manager.restorePackageRestart(restartTransaction, restored.packageVersion)
                manager.completePackageRestart(restartTransaction)
                restartTransaction = undefined
              }
            } else {
              options.onActivationChange?.({ pluginId: id })
            }
          }
        } catch (rollbackError) {
          if (restartTransaction) manager.cancelPackageRestart(restartTransaction)
          // Fail closed: a source-changing candidate left promoted keeps none
          // of the replaced package's native backend permissions.
          if (sourceReplaced) {
            try {
              options.forgetBackendConsent?.(id)
            } catch {
              // The rollback failure stays the reported error.
            }
          }
          throw new AggregateError(
            [error, rollbackError, ...moveErrors],
            'Plugin restart and rollback failed.',
          )
        }
      }
      if (!promoted) {
        try {
          lifecycleSelector.recoverInterruptedActivation(id)
          if (restartTransaction && previousVersion) {
            await manager.restorePackageRestart(restartTransaction, previousVersion)
            manager.completePackageRestart(restartTransaction)
            restartTransaction = undefined
          }
          if (drainedBackendOnly && selectedBeforeRestart.active) {
            const priorDir = lifecycleSelector.packageDir(id, selectedBeforeRestart.active)
            const priorScanned = loadPluginDir(priorDir)
            if (priorScanned.activation) {
              options.onActivationChange?.({
                pluginId: id,
                activation: {
                  ...priorScanned.activation,
                  ...evidenceSource(priorDir, id).fields,
                  artifactDigest: selectedBeforeRestart.active.artifactDigest,
                },
              })
            }
          }
        } catch (recoveryError) {
          if (restartTransaction) manager.cancelPackageRestart(restartTransaction)
          throw new AggregateError([error, recoveryError, ...moveErrors], 'Plugin restart recovery failed.')
        }
      }
      if (restartTransaction) manager.cancelPackageRestart(restartTransaction)
      if (moveErrors.length > 0) {
        throw new AggregateError([error, ...moveErrors], 'Plugin restart failed and its data could not be put back.')
      }
      throw error
    } finally {
      activeTransactions.delete(id)
      if (switching) reportSwitching(id, selectedBeforeRestart.candidate.packageVersion, 'end')
    }
  }

  /** A first install staged without Restart has nothing running and nothing
   * selected, so a launch promotes it the way Restart would. An update or a
   * package displaced by a rollback stays staged beside its active package:
   * the selector does not tell the two apart, and the user decides. Returns
   * every candidate that could not be promoted, which stays staged. */
  async function activateStagedFirstInstalls(): Promise<Array<{ pluginId: string; version: string; reason: string }>> {
    const failures: Array<{ pluginId: string; version: string; reason: string }> = []
    for (const record of lifecycleSelector.list()) {
      if (!isStagedFirstInstall(record) && !isStagedOverBundled(record)) continue
      try {
        await restartStagedCandidate(record.pluginId)
      } catch (error) {
        failures.push({ pluginId: record.pluginId, version: record.candidate.packageVersion, reason: errorText(error) })
      }
    }
    return failures
  }

  /** Every package staged beside the one that runs: an update waiting for
   * Restart, or a package a rollback displaced (the selector does not tell
   * them apart). Disclosure only; applying one is plugins:restart. */
  function stagedUpdates(): Array<{ pluginId: string; activeVersion: string; stagedVersion: string }> {
    const staged: Array<{ pluginId: string; activeVersion: string; stagedVersion: string }> = []
    for (const record of lifecycleSelector.list()) {
      if (!record.candidate || !record.active || record.activation) continue
      staged.push({
        pluginId: record.pluginId,
        activeVersion: record.active.packageVersion,
        stagedVersion: record.candidate.packageVersion,
      })
    }
    return staged
  }

  // Leaves the selected package running; the only exit from a candidate that
  // cannot be activated (for example over an unverifiable legacy install).
  ipcMain.handle('plugins:discardCandidate', async (event, args: { id?: unknown } | null) => {
    assertAuthorized(event)
    const id = assertPluginRemovalTarget(pluginsRoot, args?.id)
    if (activeTransactions.has(id)) {
      throw new Error(`plugin transaction already in progress for ${id}`)
    }
    lifecycleSelector.discardCandidate(id)
    forgetLocalTrustRecords(pluginsRoot, id, ['candidate'])
    return { ok: true }
  })

  // A rollback that fails before selecting its target leaves the drained
  // version selected again; remount its views instead of leaving it closed.
  async function restoreDrainedViews(
    transaction: PluginPackageRestartTransaction,
    packageVersion: string,
    cause: unknown,
  ): Promise<void> {
    try {
      await manager.restorePackageRestart(transaction, packageVersion)
      manager.completePackageRestart(transaction)
    } catch (restoreError) {
      manager.cancelPackageRestart(transaction)
      // IPC carries only the message, so it names both causes itself.
      throw new AggregateError(
        [cause, restoreError],
        `Plugin rollback failed and its views could not be restored: ${errorText(cause)}; ${errorText(restoreError)}`,
      )
    }
  }

  // A factory package has no selection to retain as `previous`, so rolling
  // back the package that replaced it returns the id to the App bundle. The
  // displaced package stays staged as a candidate plugins:restart re-activates.
  async function rollbackToFactoryPackage(id: string, active: PluginPackageSelection) {
    const loadFactoryPackage = options.loadFactoryPackage
    if (!loadFactoryPackage) throw new Error('factory package rollback is unavailable')
    const refusal = options.factoryRollbackRefusal?.(id)
    if (refusal) throw new Error(refusal)
    const currentDescriptor = manager.getDescriptor(id)
    const currentVersion = currentDescriptor?.packageVersion ?? active.packageVersion
    const currentGrant = capabilityGrants.get(id, currentVersion)
    if (!currentGrant) throw new Error(`active package grant is unavailable for ${id}`)
    activeTransactions.add(id)
    let restartTransaction: PluginPackageRestartTransaction | undefined
    let journaled = false
    let factoryLoaded = false
    let factorySelected = false
    // Nothing replaces the drained package until the factory package loads, so
    // every failure before that has to select the displaced package again.
    // A backend-only plugin is the case that cannot be left alone: its child is
    // already revoked, and without this its selector would keep calling a
    // version active that no longer runs.
    const reselectDisplacedPackage = (): void => {
      if (journaled) {
        lifecycleSelector.recoverInterruptedActivation(id)
        journaled = false
      }
      // The factory package loaded but could not be made the durable selection.
      if (factoryLoaded) manager.removeInstalledPlugin(id, { restoreBuiltin: false })
      capabilityGrants.set(id, currentGrant)
      const activeDir = lifecycleSelector.packageDir(id, active)
      const activeScanned = loadPluginDir(activeDir)
      if (!activeScanned.packageSummary) {
        // Its descriptor is already gone and nothing can re-register it, so say
        // so instead of leaving the renderer holding contributions that no
        // longer resolve. The caller reports this alongside the original cause.
        options.onActivationChange?.({ pluginId: id })
        throw new Error(
          `displaced package is no longer readable${activeScanned.error ? `: ${activeScanned.error}` : ''}`,
        )
      }
      const activeSource = evidenceSource(activeDir, id)
      manager.registerInstalledPackage(
        { ...activeScanned.packageSummary, ...activeSource.fields },
        activeScanned.descriptor,
        activeSource.registration,
        activeDir,
      )
      manager.setPluginStorageSnapshotSelection(id, { activeVersion: active.packageVersion })
      if (activeScanned.activation) {
        options.onActivationChange?.({
          pluginId: id,
          activation: {
            ...activeScanned.activation,
            ...activeSource.fields,
            artifactDigest: active.artifactDigest,
          },
        })
      }
    }
    try {
      // Journaled like the previous-version rollback, so a crash before the
      // factory package is durably selected recovers to the displaced package.
      lifecycleSelector.beginFactoryRollback(id)
      journaled = true
      if (currentDescriptor) {
        restartTransaction = await manager.beginPackageRestart(id, currentVersion)
      } else {
        await manager.revokePackageVersion(id, currentVersion)
      }
      manager.removeInstalledPlugin(id, { restoreBuiltin: false })
      const restored = loadFactoryPackage(id)
      if (!restored.loaded) {
        throw new Error(`Factory package restoration failed: ${restored.reason}`)
      }
      factoryLoaded = true
      lifecycleSelector.demoteActiveToCandidate(id)
      journaled = false
      factorySelected = true
      manager.setPluginStorageSnapshotSelection(id, { activeVersion: restored.packageVersion })
      options.onActivationChange?.({ pluginId: id, activation: restored.activation })
      if (restartTransaction) {
        const report = await manager.restorePackageRestart(restartTransaction, restored.packageVersion)
        manager.completePackageRestart(restartTransaction)
        restartTransaction = undefined
        return { id, packageVersion: restored.packageVersion, ...report }
      }
      return { id, packageVersion: restored.packageVersion, restoredInstances: 0, skippedDestroyedHostWindows: 0 }
    } catch (error) {
      if (factorySelected) throw error
      try {
        reselectDisplacedPackage()
      } catch (recoveryError) {
        if (restartTransaction) manager.cancelPackageRestart(restartTransaction)
        restartTransaction = undefined
        // IPC carries only the message, so it names both causes itself.
        throw new AggregateError(
          [error, recoveryError],
          `Factory package rollback recovery failed: ${errorText(error)}; ${errorText(recoveryError)}`,
        )
      }
      if (restartTransaction) {
        const transaction = restartTransaction
        restartTransaction = undefined
        await restoreDrainedViews(transaction, currentVersion, error)
      }
      throw error
    } finally {
      if (restartTransaction) manager.cancelPackageRestart(restartTransaction)
      activeTransactions.delete(id)
    }
  }

  /** The grant a consent to a file package writes for exactly this version:
   * its declared policy plus Host storage (the dialog asked the risk
   * acknowledgement, which covers a declared full shell). */
  function localConsentGrant(scanned: ReturnType<typeof loadPluginDir>, packageVersion: string): HostCapabilityGrant {
    const policy = scanned.descriptor?.capabilityPolicy
    if (scanned.descriptor && policy?.kind === 'manifest-v2') {
      return {
        packageVersion,
        system: [...policy.system],
        ...(policy.shell ? { shell: policy.shell } : {}),
        ...(policy.shellExecutables ? { shellExecutables: [...policy.shellExecutables] } : {}),
        ...(policy.shell === 'full' ? { highRiskShellConfirmed: true as const } : {}),
        storage: true,
      }
    }
    return { packageVersion, system: [], storage: true }
  }

  /** L4 (review M3, D7): going back to a kept file version is consented to
   * again with that version's own disclosure, in the dialog a file install
   * shows: permissions, backend, agent tools, source and digest. Read only. */
  ipcMain.handle('plugins:prepareLocalRollback', async (event, args: { id?: unknown } | null) => {
    assertAuthorized(event)
    const id = assertPluginRemovalTarget(pluginsRoot, args?.id)
    const selected = lifecycleSelector.read(id)
    const previous = selected?.previous
    if (!selected?.active || !previous || selected.candidate || selected.activation) {
      throw new Error(`plugin ${id} has no completed activation to roll back`)
    }
    const previousDir = lifecycleSelector.packageDir(id, previous)
    const recordPath = localTrustRecordFor(pluginsRoot, id, previous.packageVersion)
    if (!recordPath || !isLocalInstalledPackage(pluginsRoot, previousDir, id)) {
      throw new Error(`${id} ${previous.packageVersion} is not a kept file version`)
    }
    const scanned = loadPluginDir(previousDir)
    if (scanned.error || !scanned.packageSummary) {
      throw new Error(`previous package is unavailable for rollback${scanned.error ? `: ${scanned.error}` : ''}`)
    }
    const manifest = parseInstalledManifest(parseManifestJson(readFileSync(join(previousDir, 'manifest.json'), 'utf8')))
    const disclosure = isManifestV2(manifest) ? computeDisclosure(manifest as unknown as DisclosureManifestInput) : null
    const record = readLocalTrustRecord(recordPath)
    const signature = recordedLocalSignature({ id, packageVersion: previous.packageVersion })
    return {
      id,
      version: previous.packageVersion,
      trustTier: 'unsigned' as const,
      sensitive: sensitiveCapabilities(scanned.packageSummary.requires),
      containsBackendExecutable: Boolean(scanned.activation?.backend),
      hasViews: manifestHasViews(manifest),
      ...(disclosure && disclosure.agentTools.length > 0 ? { agentTools: disclosure.agentTools } : {}),
      requiresConfirmation: true,
      publisherId: record.signer?.publisherId ?? id.split('.')[0],
      requiresPublisherTrust: false,
      requiresRiskConfirmation: true,
      disclosure,
      scan: null,
      localScan: 'unavailable' as const,
      registry: null,
      source: 'local-unsigned' as const,
      localSignature: signature && record.signer
        ? { state: signature, publisherId: record.signer.publisherId, keyId: record.signer.keyId }
        : { state: 'none' as const },
      ...(record.artifactDigest ? { digest: record.artifactDigest } : {}),
      rollbackFrom: selected.active.packageVersion,
    }
  })

  ipcMain.handle('plugins:rollback', async (event, args: { id?: unknown; consentConfirmed?: unknown } | null) => {
    assertAuthorized(event)
    const id = assertPluginRemovalTarget(pluginsRoot, args?.id)
    if (activeTransactions.has(id)) {
      throw new Error(`plugin transaction already in progress for ${id}`)
    }
    const selectedBeforeRollback = lifecycleSelector.read(id)
    if (
      selectedBeforeRollback?.active &&
      !selectedBeforeRollback.previous &&
      !selectedBeforeRollback.candidate &&
      !selectedBeforeRollback.activation &&
      options.factoryPackageIds?.includes(id)
    ) {
      return rollbackToFactoryPackage(id, selectedBeforeRollback.active)
    }
    if (
      !selectedBeforeRollback?.active ||
      !selectedBeforeRollback.previous ||
      selectedBeforeRollback.candidate ||
      selectedBeforeRollback.activation
    ) {
      throw new Error(`plugin ${id} has no completed activation to roll back`)
    }
    const previous = selectedBeforeRollback.previous
    const previousDir = lifecycleSelector.packageDir(id, previous)
    const verifyPrevious = () => {
      const decision = verifyCommittedInstall(previousDir, id, resolveConfiguredMarketplace(trust).trust)
      if (decision.action === 'quarantine') {
        throw new Error(`previous package is unavailable for rollback: ${decision.reason}`)
      }
      if (decision.artifactDigest !== previous.artifactDigest) {
        throw new Error('previous package artifact identity changed before rollback')
      }
      return decision
    }
    verifyPrevious()
    const previousScanned = loadPluginDir(previousDir)
    if (
      previousScanned.error ||
      !previousScanned.activation ||
      !previousScanned.packageSummary ||
      !selectedBeforeRollback.previousGrant
    ) {
      throw new Error(
        `previous package is unavailable for rollback${previousScanned.error ? `: ${previousScanned.error}` : ''}`,
      )
    }
    // L4: the kept file version is unreviewed code the user replaced; going
    // back to it is consented to again, and its native backend asks again.
    const previousIsLocal = isLocalInstalledPackage(pluginsRoot, previousDir, id)
    if (previousIsLocal && args?.consentConfirmed !== true) {
      throw new Error(
        `ROLLBACK_CONSENT_REQUIRED [${id}]: going back to the file version ${previous.packageVersion} of ${id} needs your consent again`,
      )
    }
    const currentDescriptor = manager.getDescriptor(id)
    // A backend-only activation has no descriptor, but its exact active
    // selector identity still owns a live runtime that must drain first.
    const currentVersion = currentDescriptor?.packageVersion ?? selectedBeforeRollback.active.packageVersion
    // H1: going back within one source carries the view state; a kept file
    // version never takes another file's data (MED-4).
    const sameSource = !previousIsLocal &&
      dataSourceOf(manager.listInstalledPackages().find((pkg) => pkg.id === id)) === 'marketplace'
    activeTransactions.add(id)
    let restartTransaction: PluginPackageRestartTransaction | undefined
    let drainedBackendOnly = false
    let promoted = false
    let switching = false
    try {
      // H1: the version gone back to proves its views report ready before the
      // running one is drained; a failure here leaves the running one as is.
      await preflightViews(previousScanned.descriptor)
      switching = true
      reportSwitching(id, previous.packageVersion, 'start')
      lifecycleSelector.beginRollback(id)
      if (currentDescriptor) {
        restartTransaction = await manager.beginPackageRestart(id, currentVersion)
      } else {
        await manager.revokePackageVersion(id, currentVersion)
        drainedBackendOnly = true
      }
      const currentPreviousTrust = verifyPrevious()
      const selected = lifecycleSelector.activatePrevious(id)
      promoted = true
      if (previousIsLocal) {
        swapLocalRecordsForRollback(pluginsRoot, id)
        options.forgetBackendConsent?.(id)
      }
      // L4 (review M3): the renewed consent writes the grant of what the kept
      // version declares, as a file install's consent does; the grant it had
      // before is not carried back.
      capabilityGrants.set(id, previousIsLocal
        ? localConsentGrant(previousScanned, previous.packageVersion)
        : selectedBeforeRollback.previousGrant!)
      const previousSource = evidenceSource(previousDir, id)
      manager.registerInstalledPackage(
        { ...previousScanned.packageSummary, ...previousSource.fields },
        previousScanned.descriptor,
        previousSource.registration,
        previousDir,
      )
      manager.setPluginStorageSnapshotSelection(id, { activeVersion: selected.active!.packageVersion })
      options.onActivationChange?.({
        pluginId: id,
        activation: {
          ...previousScanned.activation,
          ...previousSource.fields,
          artifactDigest: currentPreviousTrust.artifactDigest,
        },
      })
      if (sameSource && previousScanned.descriptor) {
        await carryViewState(id, currentVersion, selected.active!.packageVersion)
      }
      if (restartTransaction && previousScanned.descriptor) {
        const report = await manager.restorePackageRestart(restartTransaction, selected.active!.packageVersion)
        manager.completePackageRestart(restartTransaction)
        restartTransaction = undefined
        lifecycleSelector.completeRollback(id)
        return {
          id,
          packageVersion: selected.active!.packageVersion,
          restoredInstances: report.restoredInstances,
          skippedDestroyedHostWindows: report.skippedDestroyedHostWindows,
        }
      }
      if (restartTransaction) {
        manager.completePackageRestartWithoutFrontend(restartTransaction)
        restartTransaction = undefined
      }
      lifecycleSelector.completeRollback(id)
      return { id, packageVersion: selected.active!.packageVersion, restoredInstances: 0, skippedDestroyedHostWindows: 0 }
    } catch (error) {
      if (promoted && restartTransaction) {
        // The durable journal retains the verified promoted selection for cold recovery.
        manager.cancelPackageRestart(restartTransaction)
        restartTransaction = undefined
      }
      try {
        if (!promoted) {
          lifecycleSelector.recoverInterruptedActivation(id)
          if (drainedBackendOnly) {
            const currentDir = lifecycleSelector.packageDir(id, selectedBeforeRollback.active)
            const currentScanned = loadPluginDir(currentDir)
            if (currentScanned.activation) {
              options.onActivationChange?.({
                pluginId: id,
                activation: {
                  ...currentScanned.activation,
                  ...evidenceSource(currentDir, id).fields,
                  artifactDigest: selectedBeforeRollback.active.artifactDigest,
                },
              })
            }
          }
        }
      } catch (recoveryError) {
        if (restartTransaction) manager.cancelPackageRestart(restartTransaction)
        throw new AggregateError([error, recoveryError], 'Plugin rollback recovery failed.')
      }
      if (!promoted && restartTransaction) {
        const transaction = restartTransaction
        restartTransaction = undefined
        await restoreDrainedViews(transaction, currentVersion, error)
      }
      throw error
    } finally {
      activeTransactions.delete(id)
      if (switching) reportSwitching(id, previous.packageVersion, 'end')
    }
  })

  const uninstallPlugin = async (rawId: unknown, rawDataChoice?: unknown, rawSecretsChoice?: unknown): Promise<{ ok: true }> => {
    const id = assertPluginRemovalTarget(pluginsRoot, rawId)
    // Plans, Git, Mini-IDE and Browser ship with Navide and can only be
    // disabled; no other `navide.` package is removable, so its storage and
    // grant always stay. A Marketplace first-party package that is not bundled
    // is the one exception: it installs from the Official Registry and is
    // removed like any Marketplace package.
    if (isReservedPluginId(id) && !manager.isMarketplaceFirstPartyPackage(id)) {
      throw new Error(`first-party plugin ${id} cannot be removed or restored`)
    }
    // No choice means keep, exactly as before this option existed.
    if (rawDataChoice !== undefined && rawDataChoice !== 'keep' && rawDataChoice !== 'delete') {
      throw new Error('invalid native backend data choice')
    }
    const deleteNativeBackendData = rawDataChoice === 'delete'
    // The plugin's own secrets (`secrets`) are kept unless the user chose to
    // delete them too, so a reinstall finds them again.
    if (rawSecretsChoice !== undefined && rawSecretsChoice !== 'keep' && rawSecretsChoice !== 'delete') {
      throw new Error('invalid plugin secrets choice')
    }
    const nativeBackendDataRoot = options.nativeBackendDataRoot
    if (deleteNativeBackendData && !nativeBackendDataRoot) {
      throw new Error('native backend data cleanup is unavailable')
    }
    if (activeTransactions.has(id)) {
      throw new Error(`plugin transaction already in progress for ${id}`)
    }
    const cleanupPluginStorage = options.cleanupPluginStorage
    if (!cleanupPluginStorage) {
      throw new Error('plugin storage cleanup is unavailable')
    }
    // Stop live instances before storage cleanup. The storage adapter drains
    // operations already admitted for this plugin; this phase also prevents
    // new renderer calls from being admitted while cleanup is in progress.
    const previousVersion = installedPackageVersion(manager, pluginsRoot, id)
    const previousBackend = previousVersion ? manager.getBackendActivation(id, previousVersion) : undefined
    const removedSource = dataSourceOf(manager.listInstalledPackages().find((pkg) => pkg.id === id))
    const pending = prepared.get(id)
    activeTransactions.add(id)
    try {
      await revokeInstalledPackageRuntime(manager, pluginsRoot, id)
      // Storage cleanup is an explicit uninstall operation. On failure retain
      // the package and restore its approved backend tuple for this session.
      try {
        await cleanupPluginStorage(id)
        // Its browser partition (sign-ins, cookies, cache) goes with it.
        await manager.clearPluginWebData(id)
        // Storage a source change set aside goes with the plugin's storage.
        if (options.pluginStorageRoot) removeNativeBackendData(options.pluginStorageRoot, pluginStorageDirName(id))
        // The backend child was stopped with the runtime above. Deleting its
        // data here keeps a refused deletion on the same fail-closed path:
        // the package stays installed and its backend registration returns.
        if (deleteNativeBackendData) removeNativeBackendData(nativeBackendDataRoot!, id)
        if (rawSecretsChoice === 'delete') manager.clearPluginSecrets(id)
      } catch (error) {
        if (previousBackend) {
          try {
            manager.registerBackendActivation(previousBackend)
          } catch (restoreError) {
            throw new AggregateError([error, restoreError], 'Plugin storage cleanup and runtime restoration failed.')
          }
        }
        throw error
      }
      // Drop the grant before the package files. The grant store lives beside
      // the package directory, not inside it, so it does not need those files;
      // ordering it first keeps a package whose directory removal fails
      // fail-closed instead of leaving a full grant over wiped storage.
      capabilityGrants.remove(id)
      removePlugin(pluginsRoot, id)
      lifecycleSelector.clear(id)
      forgetLocalTrustRecords(pluginsRoot, id)
      testplaceStore.forget(id)
      // Review LOW-1 on #428: removing a developer folder's plugin (also by an
      // agent's request) forgets its consent, so the next start does not load
      // it again. The folder itself is never touched.
      await developerMode.forget(id)
      folderMeta.forget(id)
      stopWatchingFolder(id)
      // HIGH-3: kept data remembers whose it is, so only an install of the
      // same source takes it over. If that cannot be recorded, the data is
      // set aside instead of being left for any later install of the id.
      if (!deleteNativeBackendData && nativeBackendDataRoot) {
        try {
          recordKeptNativeBackendDataSource(nativeBackendDataRoot, id, removedSource)
        } catch (error) {
          console.warn(`[plugins] source of the kept data of ${id} not recorded: ${errorText(error)}; setting it aside`)
          setAsideNativeBackendData(nativeBackendDataRoot, id, removedSource)
        }
      }
      disabledPlugins.remove(id)
      // A reinstalled package starts with no record of who disabled it.
      recordDisableSource(id, null)
      // P4: and with "Notify agent panes" off again.
      try {
        notifySwitches.remove(id)
      } catch (error) {
        console.warn(`[plugins] notification switch of ${id} not cleared: ${errorText(error)}`)
      }
      // G6: and with no Git account approved for it.
      try {
        gitAccountConsents.removePlugin(id)
      } catch (error) {
        console.warn(`[plugins] Git account approvals of ${id} not cleared: ${errorText(error)}`)
      }
      try {
        installScans.removePlugin(id)
      } catch (error) {
        console.warn(`[plugins] install scan record for ${id} not removed: ${error instanceof Error ? error.message : String(error)}`)
      }
      // Its activity "first write in a workspace" rows go with it (D-e).
      manager.forgetPluginActivity(id)
      // The panes it opened (aiCli.openAgents) stay open; the user is told.
      manager.releaseAiCliOpenedPanes(id)
      if (options.factoryPackageIds?.includes(id)) {
        if (!options.onFactoryPackageRemoved) {
          throw new Error('factory package removal is unavailable')
        }
        options.onFactoryPackageRemoved(id)
        manager.removeInstalledPlugin(id, { restoreBuiltin: false })
      } else {
        manager.removeInstalledPlugin(id)
      }
      if (prepared.get(id) === pending) prepared.delete(id)
      options.onActivationChange?.({ pluginId: id })
      return { ok: true }
    } finally {
      activeTransactions.delete(id)
    }
  }

  ipcMain.handle(
    'plugins:remove',
    async (event, args: { id?: unknown; nativeBackendData?: unknown; secrets?: unknown } | null) => {
      assertAuthorized(event)
      return uninstallPlugin(args?.id, args?.nativeBackendData, args?.secrets)
    },
  )

  // An agent's plugin-clear-secrets request the user approved in this main
  // window: delete the package's own secrets (the Host tells the user).
  ipcMain.handle('plugins:clearSecrets', async (event, args: { id?: unknown } | null) => {
    assertAuthorized(event)
    manager.clearPluginSecrets(assertPluginRemovalTarget(pluginsRoot, args?.id))
    return { ok: true }
  })

  // What the remove dialog asks about: how many secrets (`secrets`) the plugin
  // keeps on this device. Never their names or values.
  ipcMain.handle('plugins:secretCount', async (event, args: { id?: unknown } | null) => {
    assertAuthorized(event)
    return { count: manager.pluginSecretCount(assertPluginRemovalTarget(pluginsRoot, args?.id)) }
  })

  // What the remove dialog discloses: whether this plugin's native backend left
  // private data on this device, how large it is and where.
  ipcMain.handle('plugins:nativeBackendData', async (event, args: { id?: unknown } | null) => {
    assertAuthorized(event)
    const id = assertPluginRemovalTarget(pluginsRoot, args?.id)
    const root = options.nativeBackendDataRoot
    if (!root) return { exists: false, bytes: 0, path: '' }
    return inspectNativeBackendData(root, id)
  })

  // The installed (active) version's disclosure, for the agent request card's
  // permission diff (B2): from the installed manifest, never Registry data.
  // Null when nothing is installed or the package is Manifest v1.
  ipcMain.handle('plugins:installedDisclosure', async (event, args: { id?: unknown } | null) => {
    assertAuthorized(event)
    return activeDisclosure(assertPluginRemovalTarget(pluginsRoot, args?.id))
  })

  // A pipeline run in a Navide window reached a plugin node (contributes.pipelineNodes).
  ipcMain.handle('plugins:runPipelineNode', async (event, args: unknown) => {
    assertAuthorized(event)
    return manager.runPipelineNode(args)
  })

  // The Disabled switch for the built-in Plans, Git and Mini-IDE. Same store as
  // the Marketplace switch below; the package stays loaded and the Host stops
  // offering, mounting and serving it (FrontendPluginManager.isBuiltinPluginDisabled).
  // Nothing here touches its storage, grant or lifecycle selection.
  const holdBuiltinSwitch = options.holdBuiltinSwitch ?? (<T>(task: () => Promise<T>) => task())
  async function setBuiltinDisabled(id: string, disabled: boolean): Promise<{ id: string; disabled: boolean }> {
    return holdBuiltinSwitch(() => switchBuiltin(id, disabled))
  }
  async function switchBuiltin(id: string, disabled: boolean): Promise<{ id: string; disabled: boolean }> {
    const hostSwitch = options.setBuiltinDisabled
    if (!hostSwitch) throw new Error('built-in plugin disable is unavailable')
    if (activeTransactions.has(id)) {
      throw new Error(`plugin transaction already in progress for ${id}`)
    }
    if (disabledPlugins.has(id) === disabled) return { id, disabled }
    activeTransactions.add(id)
    try {
      if (disabled) {
        // Recorded first, so nothing can mount it again while it drains.
        disabledPlugins.add(id)
        await hostSwitch(id, true)
      } else {
        disabledPlugins.remove(id)
        try {
          await hostSwitch(id, false)
        } catch (error) {
          disabledPlugins.add(id)
          throw error
        }
      }
      return { id, disabled }
    } finally {
      activeTransactions.delete(id)
    }
  }

  // Which built-ins are disabled, for the main window's tabs, commands and
  // "open in editor" entries.
  // C1: the user's "Only allow declared network hosts" switch for one package.
  // It takes effect on the next request a view makes (the session hook) and on
  // the next load of a composed frame (its CSP).
  const setNetworkStrictFor = (args: { id?: unknown; strict?: unknown } | null) => {
    const id = assertPluginRemovalTarget(pluginsRoot, args?.id)
    const strict = args?.strict
    if (typeof strict !== 'boolean') throw new Error('invalid plugin network setting')
    if (strict) networkStrictPlugins.add(id)
    else networkStrictPlugins.remove(id)
    return { id, networkStrict: networkStrictPlugins.has(id) }
  }
  ipcMain.handle(
    'plugins:setNetworkStrict',
    (event, args: { id?: unknown; strict?: unknown } | null) => {
      assertAuthorized(event)
      return setNetworkStrictFor(args)
    },
  )
  // The main window reports Guard's master switch (the backend keeps it).
  ipcMain.handle('plugins:setGuardMaster', (event, on: unknown) => {
    assertAuthorized(event)
    if (typeof on !== 'boolean') throw new Error('invalid Guard switch')
    guardMaster.set(on)
    return { on: guardMaster.on() }
  })

  // Plan P4: the user's "Notify agent panes" switch for a package that
  // declares `agentNotify`. Turning it on lets the plugin notify the agent
  // panes of its workspace; off (the default), every notification is refused.
  const setNotifyAgentsFor = (args: { id?: unknown; allowed?: unknown } | null) => {
    const id = assertPluginRemovalTarget(pluginsRoot, args?.id)
    const allowed = args?.allowed
    if (typeof allowed !== 'boolean') throw new Error('invalid plugin notification setting')
    if (allowed && !activeDisclosure(id)?.permissions.system.includes('agentNotify')) {
      throw new Error(`${id} does not declare agentNotify`)
    }
    if (allowed) notifySwitches.add(id)
    else notifySwitches.remove(id)
    return { id, notifyAgents: notifySwitches.has(id) }
  }
  ipcMain.handle(
    'plugins:setNotifyAgents',
    (event, args: { id?: unknown; allowed?: unknown } | null) => {
      assertAuthorized(event)
      return setNotifyAgentsFor(args)
    },
  )

  ipcMain.handle('plugins:disabledBuiltins', (event): string[] => {
    assertAuthorized(event)
    return manager.listDisabledBuiltinPlugins()
  })

  // Whether the Disabled store read normally, was rebuilt from its backup, or
  // cannot be read (the built-ins then count as disabled until a reset).
  ipcMain.handle('plugins:disabledStoreStatus', (event): { status: PluginIdStoreStatus } => {
    assertAuthorized(event)
    return { status: disabledPlugins.status() }
  })

  // The user's one-click reset of an unreadable Disabled store. Both damaged
  // copies are kept aside; every switch starts from enabled.
  ipcMain.handle('plugins:resetDisabledStore', async (event): Promise<{ status: PluginIdStoreStatus }> => {
    assertAuthorized(event)
    return holdBuiltinSwitch(async () => {
      if (disabledPlugins.status() !== 'unreadable') return { status: disabledPlugins.status() }
      disabledPlugins.resetUnreadable()
      const resumed: string[] = []
      for (const id of BUILTIN_PLUGIN_NAMES.keys()) {
        if (!manager.isBuiltinPluginDisabled(id)) {
          manager.resumeBuiltinPlugin(id)
          resumed.push(id)
        }
      }
      options.onBuiltinSwitchReset?.(resumed)
      return { status: disabledPlugins.status() }
    })
  })

  // The user's "Disabled" switch for an installed Marketplace package. Disable
  // stops the package and unregisters its views and backend; its files, grant,
  // storage and lifecycle selection stay. Enable re-verifies the selected
  // package and registers it again under the grant it already holds.
  ipcMain.handle(
    'plugins:setDisabled',
    async (event, args: { id?: unknown; disabled?: unknown } | null) => {
      assertAuthorized(event)
      const id = assertPluginRemovalTarget(pluginsRoot, args?.id)
      const disabled = args?.disabled
      if (typeof disabled !== 'boolean') throw new Error('invalid plugin disabled setting')
      if (BUILTIN_PLUGIN_NAMES.has(id)) return setBuiltinDisabled(id, disabled)
      const result = await setInstalledPackageDisabled(id, disabled)
      // The user's own switch (and the undo on an agent notice).
      if (result.changed) recordDisableSource(id, disabled, { by: 'user', at: Date.now(), agent: null })
      return { id: result.id, disabled: result.disabled }
    }
  )

  // The Disabled switch for an installed Marketplace package, shared by the
  // user's Extensions page (above) and an agent's plugins_disable /
  // plugins_enable (B2-c, below).
  const setInstalledPackageDisabled = async (
    id: string,
    disabled: boolean,
  ): Promise<{ id: string; disabled: boolean; changed: boolean }> => {
      if (!manager.canDisablePlugin(id)) throw new Error(`first-party plugin ${id} cannot be disabled`)
      if (activeTransactions.has(id)) {
        throw new Error(`plugin transaction already in progress for ${id}`)
      }
      const installed = manager.listInstalledPackages().find((pkg) => pkg.id === id)
      // d5: a local install Navide blocked since can be disabled too.
      if (!installed || (installed.provenance !== 'official-registry' && localDigestBlockFor(installed) === null)) {
        throw new Error(`plugin ${id} is not an installed Marketplace package`)
      }
      if (disabledPlugins.has(id) === disabled) return { id, disabled, changed: false }
      activeTransactions.add(id)
      try {
        if (disabled) {
          // Recorded first so that nothing re-registered during the drain can
          // start again.
          disabledPlugins.add(id)
          await revokeInstalledPackageRuntime(manager, pluginsRoot, id)
          manager.suspendDisabledPlugin(id)
          options.onActivationChange?.({ pluginId: id })
          return { id, disabled, changed: true }
        }
        const selected = lifecycleSelector.read(id)
        const packageDir = selected?.active
          ? lifecycleSelector.packageDir(id, selected.active)
          : join(pluginsRoot, id)
        const decision = verifyCommittedInstall(packageDir, id, resolveConfiguredMarketplace(trust).trust)
        if (decision.action === 'quarantine') {
          throw new Error(`plugin ${id} cannot be enabled: ${decision.reason}`)
        }
        if (selected?.active && decision.artifactDigest !== selected.active.artifactDigest) {
          throw new Error(`plugin ${id} cannot be enabled: artifact identity changed`)
        }
        const scanned = loadPluginDir(packageDir)
        if (scanned.error || !scanned.packageSummary) {
          throw new Error(`plugin ${id} cannot be enabled${scanned.error ? `: ${scanned.error}` : ''}`)
        }
        disabledPlugins.remove(id)
        const enabledSource = evidenceSource(packageDir, id)
        try {
          manager.registerInstalledPackage(
            { ...scanned.packageSummary, ...enabledSource.fields },
            scanned.descriptor,
            // A Marketplace first-party package claims its reserved id again
            // on the Official Registry evidence just verified.
            isReservedPluginId(id) ? enabledSource.registration : {},
            packageDir,
          )
        } catch (error) {
          disabledPlugins.add(id)
          throw error
        }
        if (scanned.activation) {
          options.onActivationChange?.({
            pluginId: id,
            activation: {
              ...scanned.activation,
              ...enabledSource.fields,
              artifactDigest: decision.artifactDigest,
            },
          })
        }
        return { id, disabled, changed: true }
      } finally {
        activeTransactions.delete(id)
      }
  }

  // Plan P2: what a plugin was doing when it was stopped. Read beside the
  // stop, never before it: the activity counts wait at most
  // STOP_SUMMARY_WAIT_MS and are null when the backend did not answer in time.
  const STOP_SUMMARY_WAIT_MS = 2_000
  const stopSummary = async (id: string, inFlightCalls: number): Promise<PluginStopSummary> => {
    const empty: PluginStopSummary = {
      inFlightCalls, toolCallsLastMinute: null, capabilityCallsLastMinute: null, consecutiveFailures: null, undeclaredHosts: [],
    }
    let timer: ReturnType<typeof setTimeout> | undefined
    try {
      const answer = await Promise.race([
        manager.requestPluginActivityOverview([id]),
        new Promise<null>((resolve) => { timer = setTimeout(() => resolve(null), STOP_SUMMARY_WAIT_MS) }),
      ])
      const row = answer === null ? undefined : parsePluginActivityOverview(answer)?.plugins.find((entry) => entry.pluginId === id)
      if (!row) return empty
      const declared = activeDisclosure(id)?.networkHosts ?? []
      return {
        inFlightCalls,
        toolCallsLastMinute: row.toolCallsLastMinute,
        capabilityCallsLastMinute: row.capabilityCallsLastMinute,
        consecutiveFailures: row.consecutiveFailures,
        undeclaredHosts: row.hosts
          .filter((entry) => entry.refused || !declared.some((pattern) => networkHostMatches(pattern, entry.host)))
          .map((entry) => entry.host),
      }
    } catch {
      return empty
    } finally {
      if (timer) clearTimeout(timer)
    }
  }

  // Plan P2: stop one third-party plugin at once. The stop is the Disabled
  // switch (the drain settles calls in flight with PLUGIN_STOPPING, stops its
  // event routes, closes its views and stops its backend), recorded with where
  // it came from and the activity summary taken as it happened. Bundled
  // Navide plugins keep their own switch and are never stopped here.
  // G8 review: a Marketplace navide.* package with a backend is disabled
  // like any installed package, so the stops handle it too. The four bundled
  // plugins and every other reserved id keep their own switch.
  const stoppableId = (id: string): boolean =>
    !BUILTIN_PLUGIN_NAMES.has(id) && (!isReservedPluginId(id) || manager.isMarketplaceFirstPartyPackage(id))
  const stopPlugin = async (
    id: string,
    via: PluginStopVia,
    who: Pick<DisableSource, 'by' | 'agent'>,
    // P3: a global stop stamps each plugin's record with its own time, which
    // is how Resume all tells its stops from any later disable.
    at = Date.now(),
  ): Promise<{ id: string; disabled: true; changed: boolean; summary: PluginStopSummary }> => {
    if (!stoppableId(id)) {
      throw new Error(`the bundled Navide plugin ${id} is turned off with its own Disabled switch`)
    }
    const inFlightCalls = options.backendCallConcurrency?.().find((row) => row.pluginId === id)?.current ?? 0
    const [summary, result] = await Promise.all([stopSummary(id, inFlightCalls), setInstalledPackageDisabled(id, true)])
    // A user's stop of a package an agent had disabled takes that disable over:
    // otherwise the agent could enable what the user meant to stop. A package
    // the user already disabled keeps its first record.
    const takesOver = !result.changed && who.by === 'user' && disableSources.get(id).by !== 'user'
    if (result.changed || takesOver) recordDisableSource(id, true, { ...who, at, stop: { at, via, summary } })
    return { id: result.id, disabled: true, changed: result.changed, summary }
  }

  // The Settings Activity monitor's and the status bar's Stop: the user's own.
  ipcMain.handle('plugins:stop', async (event, args: { id?: unknown; via?: unknown } | null) => {
    assertAuthorized(event)
    const id = assertPluginRemovalTarget(pluginsRoot, args?.id)
    const via = args?.via
    if (via !== 'settings' && via !== 'status-bar') throw new Error('invalid plugin stop request')
    return stopPlugin(id, via, { by: 'user', agent: null })
  })

  // Plan P3: stop every running third-party plugin at once. The third-party
  // switches go off first (native backends, DB8 and DB4), so nothing starts
  // again while the plugins drain; each plugin is then stopped as in P2. The
  // switches' earlier state and the stopped ids are kept on disk until the
  // user chooses "Resume all" in Settings. Bundled Navide plugins, and the
  // switch for agents calling their tools, are not touched.
  const stoppableRows = () => listInstalledSummaries()
    .filter((row) => row.disabled !== undefined && stoppableId(row.id))
  const stopAllPlugins = async (
    via: PluginStopVia,
    who: Pick<DisableSource, 'by' | 'agent'>,
  ): Promise<{ stopped: string[]; failed: Array<{ id: string; error: string }>; record: PluginGlobalStopRecord }> => {
    const existing = globalStops.get()
    const switches = options.globalStopSwitches
    const previous = existing?.previous ?? switches?.read() ?? { nativeBackends: false, agentTools: false, externalCallers: false }
    const at = Date.now()
    // Recorded before anything changes, so a crash mid-way still restarts as stopped.
    const pending: PluginGlobalStopRecord = existing
      ? { ...existing, ...(who.by === 'user' ? { by: 'user' as const } : {}) }
      : { at, via, by: who.by, stopped: [], previous }
    globalStops.set(pending)
    const failed: Array<{ id: string; error: string }> = []
    try {
      await switches?.turnOff()
    } catch (error) {
      failed.push({ id: '', error: error instanceof Error ? error.message : String(error) })
    }
    // A user's stop takes over what an agent's global stop disabled (as a
    // single stop does), so the agent cannot enable it again by itself.
    const targets = stoppableRows()
      .filter((row) => row.disabled === false || (who.by === 'user' && pending.stopped.includes(row.id)))
      .map((row) => row.id)
    const results = await Promise.allSettled(targets.map((id) => stopPlugin(id, pending.via, who, pending.at)))
    const stopped: string[] = []
    results.forEach((result, index) => {
      if (result.status === 'fulfilled') stopped.push(targets[index]!)
      else failed.push({ id: targets[index]!, error: result.reason instanceof Error ? result.reason.message : String(result.reason) })
    })
    const record: PluginGlobalStopRecord = { ...pending, stopped: [...new Set([...pending.stopped, ...stopped])] }
    globalStops.set(record)
    return { stopped, failed, record }
  }

  // The plugins the global stop disabled that "Resume all" would enable
  // again: only one whose disable is still this global stop's own record. One
  // removed, enabled meanwhile, or disabled again since for any other reason
  // (a block, the user's or an agent's own disable) is left. `byUser` is who
  // that plugin's disable belongs to: a user's stop (or a user's stop-all that
  // took an agent's over) is the user's; an agent's plugins_disable_all is the
  // agent's.
  const globalStopTargets = (record: PluginGlobalStopRecord): Array<{ id: string; byUser: boolean }> => {
    const installed = new Set(stoppableRows().map((row) => row.id))
    return record.stopped.flatMap((id) => {
      const source = disableSources.get(id)
      const stop = source.stop
      if (!installed.has(id) || !disabledPlugins.has(id) || stop?.at !== record.at || stop.via !== record.via) return []
      return [{ id, byUser: source.by === 'user' }]
    })
  }

  // "Resume all". The window's button resumes everything (includeUserStopped
  // true): the plugins are enabled again, then the switches are put back as
  // they were. An agent may resume only what an agent stopped: with
  // includeUserStopped false the user's stops stay, and so does the global
  // stop (switches still off) while any of them, or the user's own stop-all,
  // is left.
  const resumeAllPlugins = async (includeUserStopped: boolean): Promise<{ resumed: string[]; failed: Array<{ id: string; error: string }> }> => {
    const record = globalStops.get()
    if (!record) return { resumed: [], failed: [] }
    const targets = globalStopTargets(record)
    const kept = includeUserStopped ? [] : targets.filter((target) => target.byUser).map((target) => target.id)
    const ending = kept.length === 0 && (includeUserStopped || record.by !== 'user')
    const resumed: string[] = []
    const failed: Array<{ id: string; error: string }> = []
    if (ending) {
      try {
        await options.globalStopSwitches?.restore(record.previous)
      } catch (error) {
        failed.push({ id: '', error: error instanceof Error ? error.message : String(error) })
      }
    }
    for (const { id, byUser } of targets) {
      if (byUser && !includeUserStopped) continue
      try {
        const result = await setInstalledPackageDisabled(id, false)
        if (result.changed) {
          recordDisableSource(id, false)
          resumed.push(id)
        }
      } catch (error) {
        failed.push({ id, error: error instanceof Error ? error.message : String(error) })
      }
    }
    if (ending) globalStops.clear()
    else globalStops.set({ ...record, stopped: kept })
    return { resumed, failed }
  }

  ipcMain.handle('plugins:stopAll', async (event, args: { via?: unknown } | null) => {
    assertAuthorized(event)
    const via = args?.via
    if (via !== 'settings' && via !== 'status-bar') throw new Error('invalid plugin stop request')
    const { stopped, failed } = await stopAllPlugins(via, { by: 'user', agent: null })
    return { stopped, failed }
  })

  ipcMain.handle('plugins:resumeAll', async (event) => {
    assertAuthorized(event)
    return resumeAllPlugins(true)
  })

  ipcMain.handle('plugins:globalStopState', (event): PluginGlobalStopRecord | null => {
    assertAuthorized(event)
    return globalStops.get()
  })

  // Plan P5: the anomaly rules (section 4.2), with the fixed thresholds of
  // 0.2.40. A rule that trips only tells the user (2026-12-13, the user's
  // decision): it is recorded in Activity with the number that tripped it and
  // told to the main windows and the bound chats, whose notice offers to
  // disable the plugin; the plugin keeps running. The same plugin and rule are
  // told at most once per ANOMALY_NOTICE_INTERVAL_MS. Nothing is told while a
  // global stop is in effect or while the user has turned these notices off;
  // R1 to R3 read only what happened since the previous check.
  const lastAnomalyNotice = new Map<string, number>()
  const autoPause = async (id: string, rule: PluginAutoPauseRule, value: number, threshold: number, detail: string): Promise<void> => {
    if (!autoPauseOn() || globalStops.get()) return
    const row = stoppableRows().find((entry) => entry.id === id && entry.disabled === false)
    if (!row) return
    const key = `${id}\u0000${rule}`
    const now = Date.now()
    const last = lastAnomalyNotice.get(key)
    if (last !== undefined && now - last < ANOMALY_NOTICE_INTERVAL_MS) return
    lastAnomalyNotice.set(key, now)
    manager.reportPluginAutoPause?.({ plugin_id: id, plugin_version: row.packageVersion ?? '', rule, value, threshold, detail })
    options.onPluginAutoPaused?.({ pluginId: id, rule, value, threshold, detail })
  }
  manager.setAgentNotifyLimitHandler?.((pluginId) => {
    void autoPause(pluginId, 'R5', PLUGIN_AUTO_PAUSE_THRESHOLDS.notificationsPerMinute + 1,
      PLUGIN_AUTO_PAUSE_THRESHOLDS.notificationsPerMinute, 'notifications')
  })
  let lastAutoPauseCheck = Date.now()
  const checkAutoPause = async (): Promise<void> => {
    const since = lastAutoPauseCheck
    lastAutoPauseCheck = Date.now()
    if (!autoPauseOn() || globalStops.get()) return
    const running = stoppableRows().filter((row) => row.disabled === false)
    if (running.length === 0) return
    const ids = new Set(running.map((row) => row.id))
    const T = PLUGIN_AUTO_PAUSE_THRESHOLDS
    for (const notice of options.resourceNotices?.() ?? []) {
      if (ids.has(notice.pluginId)) await autoPause(notice.pluginId, 'R4', notice.usage, notice.threshold, notice.item)
    }
    let overview: ReturnType<typeof parsePluginActivityOverview>
    try {
      overview = parsePluginActivityOverview(await manager.requestPluginActivityOverview([...ids]))
    } catch {
      return
    }
    for (const row of overview?.plugins ?? []) {
      if (!ids.has(row.pluginId)) continue
      const declared = activeDisclosure(row.pluginId)?.networkHosts ?? []
      const host = row.hosts.find((entry) => entry.lastAt > since &&
        (entry.refused || !declared.some((pattern) => networkHostMatches(pattern, entry.host))))
      if (row.toolCallsLastMinute > T.toolCallsPerMinute) {
        await autoPause(row.pluginId, 'R1', row.toolCallsLastMinute, T.toolCallsPerMinute, 'toolCalls')
      } else if (row.capabilityCallsLastMinute > T.capabilityCallsPerMinute) {
        await autoPause(row.pluginId, 'R1', row.capabilityCallsLastMinute, T.capabilityCallsPerMinute, 'capabilityCalls')
      } else if (host) {
        await autoPause(row.pluginId, 'R2', 1, 0, host.host)
      } else if (row.consecutiveFailures >= T.consecutiveFailures && (row.lastToolCallAt ?? 0) > since) {
        await autoPause(row.pluginId, 'R3', row.consecutiveFailures, T.consecutiveFailures, 'failures')
      } else if (row.backendRestartsLast10Minutes >= T.restartsInTenMinutes) {
        await autoPause(row.pluginId, 'R3', row.backendRestartsLast10Minutes, T.restartsInTenMinutes, 'restarts')
      }
    }
  }
  if (options.autoPauseIntervalMs && options.autoPauseIntervalMs > 0) {
    let running = false
    const timer = setInterval(() => {
      if (running) return
      running = true
      void checkAutoPause().finally(() => { running = false })
    }, options.autoPauseIntervalMs)
    timer.unref?.()
  }

  // The Settings switch, and what the monitor discloses.
  ipcMain.handle('plugins:autoPauseState', (event) => {
    assertAuthorized(event)
    return { enabled: autoPauseOn(), thresholds: { ...PLUGIN_AUTO_PAUSE_THRESHOLDS } }
  })
  ipcMain.handle('plugins:setAutoPause', (event, args: { enabled?: unknown } | null) => {
    assertAuthorized(event)
    if (typeof args?.enabled !== 'boolean') throw new Error('invalid automatic pause setting')
    if (args.enabled) rmSync(autoPauseOff, { force: true })
    else {
      mkdirSync(pluginsRoot, { recursive: true, mode: 0o700 })
      writeFileSync(autoPauseOff, 'off\n', { mode: 0o600 })
    }
    return { enabled: autoPauseOn(), thresholds: { ...PLUGIN_AUTO_PAUSE_THRESHOLDS } }
  })
  // plugins_developer_backend_call (0.2.40): only a plugin the user loaded
  // from a folder, only while Developer Mode is on and nothing stopped it. An
  // installed plugin (any other source) is refused, so its behaviour is unchanged.
  manager.setDeveloperBackendGate?.((pluginId) => {
    if (!developerModeOn()) return 'developer-mode-off'
    const row = listInstalledSummaries().find((summary) => summary.id === pluginId)
    if (!row || installedSource(row) !== 'developer-unpacked') return 'not-developer-plugin'
    if (globalStops.get() || row.disabled === true) return 'plugin-stopped'
    return 'ok'
  })
  // A chat command (`/plugins status`, `/plugins stop <id>`) or a chat
  // notice's Resume button, relayed by the backend over the Host session.
  // Every one is the user's own, like the switches in this window.
  manager.setPluginStopHandler?.(async (request) => {
    const record = typeof request === 'object' && request !== null && !Array.isArray(request)
      ? request as Record<string, unknown>
      : {}
    const stoppable = listInstalledSummaries().filter((row) => row.disabled !== undefined && stoppableId(row.id))
    if (record.action === 'status' && Object.keys(record).length === 1) {
      return { ok: true, plugins: stoppable.map((row) => ({ id: row.id, version: row.packageVersion ?? '', disabled: row.disabled === true })) }
    }
    if (record.action === 'stop-all') {
      // From a chat: the user's own. From MCP (plugins_disable_all): the agent
      // the backend resolved from its credential, recorded as an agent's stop.
      const agent = record.requester === undefined ? null : requestingAgent(record.requester)
      if (Object.keys(record).length !== (record.requester === undefined ? 1 : 2) || (record.requester !== undefined && !agent)) {
        return { ok: false, error: 'plugin stop request is malformed', error_code: 'BAD_REQUEST' }
      }
      try {
        const { stopped, failed } = await stopAllPlugins(agent ? 'mcp' : 'telegram', agent ? { by: 'agent', agent } : { by: 'user', agent: null })
        if (agent) {
          for (const id of stopped) {
            const pluginVersion = stoppable.find((row) => row.id === id)?.packageVersion ?? ''
            options.onPluginAgentAction?.({
              action: 'disable', pluginId: id, pluginVersion,
              requester: record.requester as PluginAgentActionNotice['requester'],
            })
          }
        }
        return { ok: true, stopped, failed: failed.map((entry) => entry.id).filter((id) => id !== '') }
      } catch (error) {
        return { ok: false, error: error instanceof Error ? error.message : String(error), error_code: 'ACTION_FAILED' }
      }
    }
    const id = record.plugin_id
    if ((record.action !== 'stop' && record.action !== 'resume') || typeof id !== 'string' || Object.keys(record).length !== 2) {
      return { ok: false, error: 'plugin stop request is malformed', error_code: 'BAD_REQUEST' }
    }
    if (!stoppable.some((row) => row.id === id)) {
      return { ok: false, error: `${id} is not an installed third-party Navide plugin`, error_code: 'NOT_INSTALLED' }
    }
    try {
      if (record.action === 'resume') {
        // The Extensions page's own switch, recorded the same way.
        const result = await setInstalledPackageDisabled(id, false)
        if (result.changed) recordDisableSource(id, false, { by: 'user', at: Date.now(), agent: null })
        return { ok: true, pluginId: id, changed: result.changed }
      }
      const result = await stopPlugin(id, 'telegram', { by: 'user', agent: null })
      return { ok: true, pluginId: id, changed: result.changed }
    } catch (error) {
      return { ok: false, error: error instanceof Error ? error.message : String(error), error_code: 'ACTION_FAILED' }
    }
  })

  manager.setPluginAgentActionHandler?.((request) =>
    answerPluginAgentAction(request, {
      // The same rule as the user's stops (stoppableId): a Marketplace navide.*
      // package with a backend is not a bundled plugin; the four bundled ones are.
      isBuiltin: (pluginId) => !stoppableId(pluginId),
      installedVersion: (pluginId) => {
        const installed = manager.listInstalledPackages().find((pkg) => pkg.id === pluginId)
        return installed?.provenance === 'official-registry' ? installed.packageVersion ?? null : null
      },
      setDisabled: async (pluginId, disabled, source) => {
        // P2: an agent's plugins_disable is a stop from MCP, recorded with its summary.
        if (disabled) return stopPlugin(pluginId, 'mcp', source ?? { by: 'agent', agent: null })
        const result = await setInstalledPackageDisabled(pluginId, disabled)
        if (result.changed) recordDisableSource(pluginId, disabled)
        return result
      },
      notify: (notice) => options.onPluginAgentAction?.(notice),
      readSetting: async (pluginId, key) => {
        const current = await manager.readPluginSettings(pluginId)
        return current && current.settings.some((setting) => setting.key === key) ? current.values[key] : undefined
      },
      writeSetting: (pluginId, key, value, requester) =>
        manager.writePluginSetting(pluginId, key, value, agentInitiatorFor(requester)),
      describeSetting: (pluginId, key) => manager.describePluginSetting(pluginId, key),
      setPlanPinned: options.setPlanPinned,
      isDisabled: (pluginId) => disabledPlugins.has(pluginId),
      disableSource: (pluginId) => disableSources.get(pluginId),
      now: () => Date.now(),
      // O1: the same verification, disclosure diff and commit as the window's
      // own update; only the confirmation is skipped, and only when
      // agentUpdateNeedsApproval finds nothing that changed.
      prepareUpdate: async (pluginId, version) => {
        // A user's install of the same id in progress is theirs to finish.
        if (prepared.has(pluginId) || activeTransactions.has(pluginId)) {
          throw new Error(`an install of ${pluginId} is in progress`)
        }
        const dot = pluginId.indexOf('.')
        const summary = await prepareRegistryInstall({
          namespace: pluginId.slice(0, dot),
          name: pluginId.slice(dot + 1),
          version,
        })
        const installed = manager.listInstalledPackages().find((pkg) => pkg.id === pluginId)
        return {
          installedSource: installed ? sourceFields(installed).source : undefined,
          installedHasViews: activeHasViews(pluginId).hasViews,
          candidatePending: Boolean(lifecycleSelector.read(pluginId)?.candidate),
          prepared: summary,
        }
      },
      commitUpdate: async (pluginId, requester) => {
        await commitRegistryInstall({ id: pluginId, riskConfirmed: true })
        // User decision A (2026-10-21): an agent's update that discloses
        // exactly what the running version does switches at once, recorded
        // with the agent and a way back. A failed switch restores the old
        // version, keeps the update staged and says so in the main window.
        try {
          await restartStagedCandidate(pluginId, requester ? { agent: requester } : {})
        } catch (error) {
          const record = lifecycleSelector.read(pluginId)
          if (record?.active && record.candidate) {
            try {
              options.onPackageSwitchFailed?.({
                pluginId,
                activeVersion: record.active.packageVersion,
                stagedVersion: record.candidate.packageVersion,
                reason: errorText(error),
              })
            } catch {
              // The update stays staged; #505's launch notice lists it again.
            }
          }
          // Review M2: the agent is told the switch failed, not that it is updated.
          return { switchError: errorText(error) }
        }
        return { switched: true as const }
      },
      discardUpdate: (pluginId) => {
        prepared.delete(pluginId)
      },
      // The change gate decided; each action runs the window's own handler body.
      admin: {
        resumeAll: (includeUserStopped) => resumeAllPlugins(includeUserStopped),
        globalStopState: async () => {
          const record = globalStops.get()
          return record ? globalStopTargets(record) : []
        },
        setNetworkStrict: async (pluginId, strict) => {
          const before = networkStrictPlugins.has(pluginId)
          return { before, networkStrict: setNetworkStrictFor({ id: pluginId, strict }).networkStrict }
        },
        setPrerelease: async (pluginId, enabled) => {
          const before = prereleases.has(pluginId)
          return { before, enabled: setPrereleaseFor({ id: pluginId, enabled }).enabled }
        },
        setNotifyAgents: async (pluginId, allowed) => {
          const before = notifySwitches.has(pluginId)
          return { before, notifyAgents: setNotifyAgentsFor({ id: pluginId, allowed }).notifyAgents }
        },
        restart: (pluginId) => restartFor({ id: pluginId }),
        listPacks: async () => listPacks(),
        removePack: (packId, members) => removePackFor({ id: packId, members }),
        previewDeveloperReload: (pluginId) => previewDeveloperReloadFor(pluginId),
        reloadDeveloperPlugin: (pluginId, expectedDigest, expectedFolder, requester) =>
          reloadDeveloperPluginForAgent(pluginId, expectedDigest, expectedFolder, requester),
        removeDeveloperFolder: (pluginId) => removeDeveloperFolderFor({ id: pluginId }),
        testplaceJoin: (code) => testplaceJoinFor({ code }),
        testplaceLeave: (pluginId) => testplaceLeaveFor({ id: pluginId }),
        testplaceManage: (args) => testplaceManageFor(args),
      },
    })
  )

  // Decision d5 (W6), at startup and after every trust refresh: refresh the
  // local-install trust, then check every local install's `.vsix` digest
  // against it. A security block quarantines the running copy through the
  // same re-verification a Registry takedown uses; the others are told once.
  const digestBlockNotices = new DigestBlockNoticeStore(pluginsRoot)
  let revalidatingLocalInstalls: Promise<{ quarantined: string[] }> | null = null
  const askAboutDigestBlocks = async (
    prompt: (ask: DigestBlockPrompt) => Promise<DigestBlockChoice>,
    asks: DigestBlockPrompt[],
  ): Promise<void> => {
    for (const ask of asks) {
      const choice = await prompt(ask)
      try {
        if (choice === 'remove') {
          await uninstallPlugin(ask.pluginId)
        } else if (choice === 'disable') {
          await setInstalledPackageDisabled(ask.pluginId, true)
          // Recorded even when it was already disabled (a stop, a global stop):
          // the disable is now the user's own answer to the block, so a later
          // Resume all or an agent's enable leaves it alone.
          recordDisableSource(ask.pluginId, true, { by: 'user', at: Date.now(), agent: null })
        }
      } catch (error) {
        console.warn(`[plugins] ${choice} of blocked ${ask.pluginId} failed: ${errorText(error)}`)
      }
    }
  }
  const revalidateLocalInstalls = async (): Promise<{ quarantined: string[] }> => {
    await refreshLocalInstallTrust()
    const marketplace = resolveConfiguredMarketplace(trust)
    const prompt = options.promptDigestBlock
    const quarantined: string[] = []
    const asks: DigestBlockPrompt[] = []
    // The selector, not the loaded list: a copy the load already
    // quarantined for a security block is told about too.
    for (const record of lifecycleSelector.list()) {
      if (!record.active) continue
      const summary = { id: record.pluginId, packageVersion: record.active.packageVersion }
      const block = localDigestBlockFor(summary)
      if (!block || block.action === 'label') continue
      if (block.action === 'disable' && manager.listInstalledPackages().some((pkg) => pkg.id === summary.id)) {
        const decisions = manager.refreshInstalledPluginTrust(pluginsRoot, {
          pinnedRootKey: marketplace.trust.pinnedRegistryRootKey,
          snapshot: readRegistryTrustSnapshot(pluginsRoot),
          registryAuthority: marketplace.trust.registryAuthority,
          officialRegistryUrl: marketplace.trust.officialRegistryUrl,
          expectedTarget: marketplace.trust.expectedTarget ?? currentPluginHostTarget(),
          now: marketplace.trust.now,
        }, new Set([summary.id]))
        for (const decision of decisions) {
          if (decision.action !== 'quarantine') continue
          options.onActivationChange?.({ pluginId: decision.pluginId })
          quarantined.push(decision.pluginId)
        }
      }
      if (!prompt || digestBlockNotices.shown(summary.id, block)) continue
      // Recorded before asking, so a second refresh during the dialog does not ask again.
      digestBlockNotices.record(summary.id, block)
      asks.push({ pluginId: summary.id, version: summary.packageVersion, reason: block.reason, action: block.action })
    }
    // 0.2.28: a withdrawn Testplace build is told once, by digest, and keeps
    // running until the tester chooses; nothing is disabled for it.
    for (const pkg of manager.listInstalledPackages()) {
      if (pkg.provenance !== 'official-registry') continue
      const block = registryWithdrawnBlockFor(pkg)
      if (!block || !prompt || digestBlockNotices.shown(pkg.id, block)) continue
      digestBlockNotices.record(pkg.id, block)
      asks.push({ pluginId: pkg.id, version: block.version, reason: block.reason, action: 'warn', testBuild: true })
    }
    // The dialogs do not hold up the refresh (or the update check after it).
    if (prompt && asks.length > 0) void askAboutDigestBlocks(prompt, asks)
    return { quarantined }
  }

  return {
    checkUpdates: checkInstalledUpdates,
    refreshBundledOfficial,
    loadDeveloperFolders,
    activateStagedFirstInstalls,
    stagedUpdates,
    /** Decision d5: one run at a time; a call during a run joins it. */
    revalidateLocalInstalls(): Promise<{ quarantined: string[] }> {
      revalidatingLocalInstalls ??= revalidateLocalInstalls().finally(() => {
        revalidatingLocalInstalls = null
      })
      return revalidatingLocalInstalls
    },
    async shareExtensionDetails(run) {
      const details = new Map<string, { status: number; detail: unknown }>()
      passDetails = details
      try {
        return await run()
      } finally {
        // A pass that overlapped this one keeps its own map.
        if (passDetails === details) passDetails = null
      }
    },
    takeRescanNotices() {
      const taken = rescanNotices
      rescanNotices = []
      return taken
    },
    restoreRescanNotices(notices) {
      rescanNotices = [...notices, ...rescanNotices]
    },
    async refreshRegistryTrust() {
      const packageIds = discoverInstalledRegistryPackageIds(pluginsRoot)
      const activeRegistryPackages = new Set(
        manager
          .listInstalledPackages()
          .filter((pkg) => pkg.provenance === 'official-registry')
          .map((pkg) => pkg.id)
      )
      const decisions: Array<{
        pluginId: string
        action: 'allow' | 'quarantine'
        reason?: string
      }> = []
      const safePackageIds = new Set(packageIds)
      for (const pluginId of activeRegistryPackages) {
        if (safePackageIds.has(pluginId)) continue
        // A package that disappeared or no longer has a coherent Host-owned
        // manifest is not a refresh candidate. It is nevertheless an active
        // Registry package in memory and must be stopped before this refresh
        // can return, including when there are no network candidates.
        manager.removeInstalledPlugin(pluginId)
        options.onActivationChange?.({ pluginId })
        decisions.push({
          pluginId,
          action: 'quarantine',
          reason:
            'installed Registry package is missing or has a malformed/identity-mismatched manifest',
        })
      }
      if (packageIds.length === 0) return { decisions, activationCatalog: [] }
      // S8 T-MED-1: learn which installed test builds were taken back, so the
      // trust check below stops them. The checks run alongside the public
      // trust fetch, each bounded by a timeout (LOW-R3-1); every trust
      // decision below waits for them. A check that fails records nothing.
      const withdrawalsChecked = Promise.all(packageIds.map(async (packageId) => {
        try {
          const active = lifecycleSelector.read(packageId)?.active
          if (!active || active.layout === 'legacy-mutable') return
          const dir = lifecycleSelector.packageDir(packageId, active)
          if (readRegistryReceiptChannel(dir) !== 'testplace') return
          await checkTestplaceWithdrawn(packageId, active.packageVersion)
        } catch (error) {
          console.warn(`[plugins] withdrawal of the Testplace build ${packageId} not checked: ${errorText(error)}`)
        }
      }))
      // A promoted Testplace build takes its new receipt before the trust
      // check, which then loads it again if it had expired (W5b).
      for (const packageId of packageIds) {
        if (activeTransactions.has(packageId)) continue
        try {
          await adoptTestplaceRelease(packageId, false)
        } catch (error) {
          console.warn(`[plugins] promoted Testplace build of ${packageId} not adopted: ${errorText(error)}`)
        }
      }

      const marketplace = resolveConfiguredMarketplace(trust)
      const base = marketplace.registryUrl.replace(/\/+$/, '')
      const fallbackToCachedTrust = async () => {
        await withdrawalsChecked
        const snapshot = readRegistryTrustSnapshot(pluginsRoot)
        const refreshed = manager.refreshInstalledPluginTrust(pluginsRoot, {
          pinnedRootKey: marketplace.trust.pinnedRegistryRootKey,
          snapshot,
          registryAuthority: marketplace.trust.registryAuthority,
          officialRegistryUrl: marketplace.trust.officialRegistryUrl,
          expectedTarget: marketplace.trust.expectedTarget ?? currentPluginHostTarget(),
          now: marketplace.trust.now,
          keepsExpiredTestplace,
          // 0.2.28 (user, 10-21): a withdrawal never stops a running build;
          // registryWithdrawnBlockFor labels it and asks once instead.
        }, new Set([...packageIds, ...activeRegistryPackages]))
        for (const decision of refreshed) {
          if (decision.action === 'quarantine') {
            options.onActivationChange?.({ pluginId: decision.pluginId })
          }
        }
        return refreshed
      }

      let detail: {
        trust_metadata: RegistryTrustMetadata
        trust_metadata_signature: string
      } | null = null
      let lastRefreshError: Error | null = null
      for (const packageId of packageIds) {
        const [namespace, ...nameParts] = packageId.split('.')
        if (!namespace || nameParts.length === 0) continue
        try {
          const url = `${base}/api/extensions/${namespace}/${nameParts.join('.')}`
          const response = await extensionDetailFetch(url, () => registryFetch(url))
          if (!response.ok) {
            lastRefreshError = new Error(
              `trust metadata refresh failed: HTTP ${response.status}`
            )
            continue
          }
          const candidate = (await response.json()) as {
            trust_metadata: RegistryTrustMetadata
            trust_metadata_signature: string
          }
          verifyRegistryTrustMetadata(
            candidate.trust_metadata,
            candidate.trust_metadata_signature,
            marketplace.trust.pinnedRegistryRootKey,
            marketplace.trust.now
          )
          detail = candidate
          break
        } catch (error) {
          lastRefreshError = error instanceof Error ? error : new Error(String(error))
        }
      }
      if (!detail) {
        await fallbackToCachedTrust()
        throw lastRefreshError ?? new Error('trust metadata refresh failed')
      }

      try {
        const snapshot = {
          schemaVersion: 1 as const,
          metadata: detail.trust_metadata,
          metadataSignature: detail.trust_metadata_signature,
        }
        writeRegistryTrustSnapshot(pluginsRoot, snapshot)
        const currentTrust = {
          pinnedRootKey: marketplace.trust.pinnedRegistryRootKey,
          snapshot,
          registryAuthority: marketplace.trust.registryAuthority,
          officialRegistryUrl: marketplace.trust.officialRegistryUrl,
          expectedTarget: marketplace.trust.expectedTarget ?? currentPluginHostTarget(),
          now: marketplace.trust.now,
          keepsExpiredTestplace,
          // 0.2.28 (user, 10-21): a withdrawal never stops a running build;
          // registryWithdrawnBlockFor labels it and asks once instead.
        }
        const activeBeforeRefresh = new Set(
          manager
            .listInstalledPackages()
            .filter((pkg) => pkg.provenance === 'official-registry')
            .map((pkg) => pkg.id)
        )
        await withdrawalsChecked
        const refreshedDecisions = manager.refreshInstalledPluginTrust(
          pluginsRoot,
          currentTrust,
          new Set([...packageIds, ...activeBeforeRefresh])
        )
        for (const decision of refreshedDecisions) {
          if (decision.action === 'quarantine') {
            options.onActivationChange?.({ pluginId: decision.pluginId })
          }
        }
        decisions.push(...refreshedDecisions)
        const restoreIds = new Set(
          refreshedDecisions
            .filter(
              (decision) => decision.action === 'allow' && !activeBeforeRefresh.has(decision.pluginId)
            )
            .map((decision) => decision.pluginId)
        )
        const reloaded =
          restoreIds.size > 0
            ? manager.loadInstalledPlugins(
                pluginsRoot,
                { provenance: 'official-registry', trust: currentTrust },
                restoreIds
              )
            : { activationCatalog: [] }
        return { decisions, activationCatalog: reloaded.activationCatalog }
      } catch (error) {
        await fallbackToCachedTrust()
        throw error
      }
    },
  }
}
