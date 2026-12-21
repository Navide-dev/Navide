import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useNotify } from '@navide/plugin-ui/foundation'
import { usePluginInventory } from './usePluginInventory'
import { usePluginUpdates } from './usePluginUpdates'
import { progress } from './useProgressIsland'
import { formatBytes } from '../lib/formatBytes'
import { localizeDeveloperModeError } from '../lib/developerModeErrors'
import { diffDisclosure, type ManifestDisclosure } from '../../../shared/pluginDisclosure'

// The verified install flow shared by the Marketplace (install/update) and the
// Extensions page (update): prepare → optional publisher/risk confirmation →
// commit. Sensitive capabilities, an unknown publisher and native backend
// executables hold the prepared package for PluginTrustDialog; nothing is
// written until the user confirms. Updating is the same flow — the main
// process replaces the installed version on commit.
export interface PendingInstall {
  /** `namespace.name`, shown in the risk copy. */
  label: string
  prepared: PreparedInstallSummary
  /** W1 (S2): an agent's file request this consent carries out; the dialog
   *  names who asked. Absent for the user's own pick. */
  agentRequest?: { requester: string }
  /** C4: a navide://dev link named this folder; the dialog says so and shows
   *  the full path. Absent for the user's own pick. */
  linkRequest?: { path: string }
  /** L4: this consent is for going back to the kept file version `prepared`
   *  describes, from the version named here; approving rolls back. */
  rollbackFrom?: string
  /** Why approving failed, shown in the dialog itself (it covers the pane's
   *  own error line). Set only after a failed approval. */
  commitError?: string
  /** A file's prepared copy is used up by a failed approval: approving again
   *  would only fail, so the dialog asks for the file to be chosen again. */
  needsFileAgain?: boolean
  /** #643 review L1/L2: what to do next, under the reason: choose the file
   *  again, ask the agent to send its request again, or start over. */
  commitNextStep?: string
  /** #643 review L3: failed approvals so far, so that a second failure in the
   *  same words is announced again instead of updating a silent alert. */
  commitFailures?: number
}

/** What an approved agent file request fails with (autoFailureReason reads them). */
export const AGENT_FILE_DIGEST_CHANGED = 'the file is not the one the request showed'
/** The verified package asks for more than the chat card the user approved
 *  listed: nothing is installed, and the chat is sent a card with the full list. */
export const APPROVED_DISCLOSURE_DIFFERS = 'disclosure-changed'
export class ApprovedDisclosureWidened extends Error {
  constructor(readonly verified: ManifestDisclosure) {
    super(APPROVED_DISCLOSURE_DIFFERS)
  }
}
/** The chat card listed permissions the package has nothing to confirm them
 *  by: nothing is installed, and the chat is sent a card that says so. */
export const APPROVED_DISCLOSURE_UNCONFIRMED = 'disclosure-unconfirmed'
export class ApprovedDisclosureUnconfirmed extends Error {
  constructor() {
    super(APPROVED_DISCLOSURE_UNCONFIRMED)
  }
}

/** How the user approved an agent's request: on a chat card that listed its
 *  permissions, or in their own words (no card). */
export type ApprovedConsent = 'card' | 'instruction'

/** The verified disclosure of a package an agent's approved request goes to;
 *  approved on a chat card that listed less, it is handed back instead. */
function checkApproved(
  prepared: PreparedInstallSummary, approved: ManifestDisclosure | null, consent: ApprovedConsent,
): ManifestDisclosure | null {
  const verified = (prepared.disclosure ?? null) as ManifestDisclosure | null
  // A card that said nothing could be listed was approved knowing so; one
  // that listed permissions was not, when nothing confirms them.
  if (consent === 'card' && approved && !verified) throw new ApprovedDisclosureUnconfirmed()
  if (consent === 'card' && verified && approved && (verified.plugin.id !== approved.plugin.id
    || verified.plugin.version !== approved.plugin.version || diffDisclosure(approved, verified).widened)) {
    throw new ApprovedDisclosureWidened(verified)
  }
  return verified
}

/** What the dialog says about a failed approval: a version installed already
 *  with other contents gets its own sentence, anything else a generic one
 *  (the main process's text can hold paths). */
export function installFailureMessage(raw: string, t: (key: string) => string): string {
  return /immutable candidate already exists for /.test(raw)
    ? t('settings.extensions.localInstall.versionExists')
    : t('settings.extensions.localInstall.installFailed')
}

/** Card K3: the extra step a package of the same id asks for before it is
 *  replaced (D7), then the publisher or risk step as before. */
export type InstallStep = 'replace' | 'publisher' | 'risk'

function replacesAnother(prepared: PreparedInstallSummary): boolean {
  return prepared.replaces !== undefined || prepared.replacesLocal !== undefined
}

export function usePluginInstallFlow() {
  const { t } = useI18n()
  const notify = useNotify()
  const inventory = usePluginInventory()
  const pluginUpdates = usePluginUpdates()
  const busy = ref(false)
  const error = ref('')
  const pendingConfirm = ref<PendingInstall | null>(null)
  const pendingStep = ref<InstallStep | null>(null)
  const publisherConfirmed = ref(false)
  const replaceConfirmed = ref(false)
  // D7: take back data set aside earlier from this source; off unless chosen.
  const reattachBackendData = ref(false)

  function api() {
    return window.agentTeam?.plugins
  }

  function fail(err: unknown): void {
    const message = ipcErrorMessage(err)
    // Refused before the dialog (prepare) or by it (commit), in the same words.
    error.value = /immutable candidate already exists for /.test(message)
      ? t('settings.extensions.localInstall.versionExists')
      : localizeDeveloperModeError(message, t)
  }

  /** A failed approval: the pane's error line as before, and the reason in
   *  the dialog, which stays open over that line. A failed rollback (L4)
   *  says so in its own words and never asks for a file. */
  async function failCommit(err: unknown, options: { rollback?: boolean } = {}): Promise<void> {
    fail(err)
    const pending = pendingConfirm.value
    if (!pending) return
    const local = pending.prepared.source === 'local-unsigned' && options.rollback !== true
    // #643 review L1: a refusal before the copy was used leaves it with the
    // main process, which says so; an older Host cannot, and the copy counts
    // as used up, as before.
    const kept = local ? await preparedCopyKept(pending.prepared) : false
    if (pendingConfirm.value !== pending) return
    const fileUsedUp = local && !kept
    const nextStep = kept
      ? 'settings.extensions.localInstall.approveAgain'
      : pending.agentRequest
        ? 'settings.extensions.localInstall.askAgentAgain'
        : fileUsedUp
          ? 'settings.extensions.localInstall.chooseAgain'
          : 'settings.extensions.localInstall.startAgain'
    pendingConfirm.value = {
      ...pending,
      commitError: options.rollback === true
        ? t('settings.extensions.localInstall.rollbackFailed')
        : installFailureMessage(ipcErrorMessage(err), t),
      commitNextStep: t(nextStep),
      commitFailures: (pending.commitFailures ?? 0) + 1,
      ...(fileUsedUp ? { needsFileAgain: true } : {}),
    }
  }

  async function preparedCopyKept(prepared: PreparedInstallSummary): Promise<boolean> {
    const query = api()?.preparedLocalInstall
    if (!query || !prepared.digest) return false
    try {
      return (await query(prepared.id, prepared.digest)).present === true
    } catch {
      return false
    }
  }

  async function commit(
    id: string,
    approval: { publisherConfirmed?: boolean; riskConfirmed?: boolean; publisherTrustOnce?: boolean },
    // An approved agent request's package, committed without the dialog.
    held?: PreparedInstallSummary
  ): Promise<void> {
    const plugins = api()
    if (!plugins) return
    // An error from an earlier attempt must not outlive one that succeeds.
    error.value = ''
    const dialog = held ? undefined : pendingConfirm.value?.prepared.id === id ? pendingConfirm.value.prepared : undefined
    const pendingSource = (held ?? dialog)?.source
    const local = pendingSource === 'local-unsigned'
    const replace = replaceConfirmed.value
      ? { replaceConfirmed: true, ...(reattachBackendData.value ? { reattachBackendData: true } : {}) }
      : {}
    // The commit names the folder or file digest the dialog showed, so another
    // prepare of the same id meanwhile (an agent's request, a second pick)
    // is refused instead of installed.
    const shown = held ?? dialog
    let committed: { restartRequired?: boolean; activationError?: string } | undefined
    if (pendingSource === 'developer-unpacked') {
      if (!plugins.commitFolderLoad) throw new Error('loading from a folder is unavailable')
      await plugins.commitFolderLoad(id, {
        riskConfirmed: approval.riskConfirmed === true,
        ...(shown?.folder ? { expectedFolder: shown.folder } : {}),
      })
    } else if (local) {
      if (!plugins.commitLocalInstall) throw new Error('installing from a file is unavailable')
      committed = await plugins.commitLocalInstall(id, {
        riskConfirmed: approval.riskConfirmed === true,
        ...replace,
        ...(shown?.digest ? { expectedDigest: shown.digest } : {}),
      })
    } else {
      committed = await plugins.commitInstall(id, { ...approval, ...replace })
    }
    if (!held) {
      pendingConfirm.value = null
      pendingStep.value = null
    }
    await Promise.all([inventory.refresh(), pluginUpdates.refresh()])
    // L3: an approved update takes effect now, through the same Restart the
    // list offers (the dialog said so before approval, and the switch is
    // recorded with a way back). The main window refreshes once it is done.
    if (committed?.restartRequired === true && !committed.activationError && plugins.restart) {
      try {
        await plugins.restart(id)
      } catch (err) {
        committed = { ...committed, activationError: ipcErrorMessage(err) }
      }
      await Promise.all([inventory.refresh(), pluginUpdates.refresh()])
    }
    // L1: a first install is activated on approval; one that could not be
    // stays staged with Restart and Discard, and the reason is shown.
    if (committed?.activationError) {
      error.value = t('settings.extensions.activationFailed', { plugin: id, reason: committed.activationError })
    }
  }

  // `version` pins the artifact (an update names the newest version this Host
  // can install); omitted, the main process installs the Registry's latest.
  // `testplace` installs an invited test build with the user's Navide Cloud account.
  async function install(namespace: string, name: string, version?: string, options: { testplace?: boolean } = {}): Promise<void> {
    const plugins = api()
    if (!plugins) return
    busy.value = true
    error.value = ''
    // The status bar's progress island: a spinner while the package downloads
    // and installs. Held for the trust dialog, it leaves without a summary.
    const label = `${namespace}.${name}`
    const job = progress.start({ label: t('progressIsland.job.pluginInstall', { name: label }) })
    try {
      const prepared = await plugins.prepareInstall({
        namespace,
        name,
        ...(version ? { version } : {}),
        ...(options.testplace ? { testplace: true } : {}),
      })
      const requiresPublisherTrust = prepared.requiresPublisherTrust === true
      // A test build is never installed unseen: its source row says what review it had.
      const requiresRiskConfirmation =
        (prepared.requiresRiskConfirmation ?? prepared.requiresConfirmation) || prepared.source === 'testplace'
      if (requiresPublisherTrust || requiresRiskConfirmation || replacesAnother(prepared)) {
        // Hold for the trust dialog — nothing is written until the user confirms.
        pendingConfirm.value = { label: `${namespace}.${name}`, prepared }
        pendingStep.value = replacesAnother(prepared) ? 'replace' : requiresPublisherTrust ? 'publisher' : 'risk'
        publisherConfirmed.value = false
        replaceConfirmed.value = false
        reattachBackendData.value = false
        job.finish()
        return
      }
      await commit(prepared.id, {})
    } catch (err) {
      fail(err)
    } finally {
      busy.value = false
      if (error.value) job.fail({ summary: t('progressIsland.job.pluginInstallFailed', { name: label }), details: [error.value] })
      else job.finish({ summary: t('progressIsland.job.pluginInstalled', { name: label }) })
    }
  }

  /** An agent's request the user approved in a chat or by their own
   *  instruction, on a card that listed what this package may do: the
   *  package is prepared (and its signatures verified) as always, then
   *  committed with no dialog. Approved on a card that listed less than the
   *  verified disclosure asks for, it is not installed (the card is sent
   *  again); approved in the user's own words, it is, and the chat is told
   *  what it was given. Its publisher is trusted for this install only.
   *  Resolves with the verified disclosure; a failure is thrown as the main
   *  process words it. */
  async function commitApproved(
    prepared: PreparedInstallSummary, approved: ManifestDisclosure | null, consent: ApprovedConsent,
  ): Promise<ManifestDisclosure | null> {
    const verified = checkApproved(prepared, approved, consent)
    replaceConfirmed.value = replacesAnother(prepared)
    reattachBackendData.value = false
    try {
      await commit(prepared.id, {
        publisherConfirmed: prepared.requiresPublisherTrust === true,
        riskConfirmed: true,
        publisherTrustOnce: true,
      }, prepared)
    } finally {
      replaceConfirmed.value = false
    }
    return verified
  }

  /** An approved agent rollback: no confirmation and no consent dialog. A
   *  kept file version is read first, and goes back only if it asks for no
   *  more than the card listed (when approved on one). */
  async function rollbackApproved(
    id: string, approved: ManifestDisclosure | null, consent: ApprovedConsent,
  ): Promise<ManifestDisclosure | null> {
    const plugins = api()
    if (!plugins) throw new Error('rolling back is unavailable')
    busy.value = true
    try {
      const row = (await plugins.listInstalled()).find((p) => p.id === id)
      let verified: ManifestDisclosure | null = null
      if (row?.rollbackNeedsConsent === true) {
        if (!plugins.prepareLocalRollback) throw new Error('rolling back is unavailable')
        verified = checkApproved(await plugins.prepareLocalRollback(id), approved, consent)
        await plugins.rollback(id, { consentConfirmed: true })
      } else {
        await plugins.rollback(id)
      }
      await Promise.all([inventory.refresh(), pluginUpdates.refresh()])
      return verified
    } finally {
      busy.value = false
    }
  }

  async function installApproved(
    namespace: string, name: string, version: string, approved: ManifestDisclosure | null, consent: ApprovedConsent,
  ): Promise<ManifestDisclosure | null> {
    const plugins = api()
    if (!plugins) throw new Error('installing plugins is unavailable')
    busy.value = true
    try {
      return await commitApproved(await plugins.prepareInstall({ namespace, name, version }), approved, consent)
    } finally {
      busy.value = false
    }
  }

  /** An approved agent file request: the staged copy whose digest the card
   *  showed (the card warned when its signature was revoked). */
  async function installAgentFileApproved(
    stagingId: string,
    expectedDigest: string | null,
    approved: ManifestDisclosure | null,
    consent: ApprovedConsent,
    requesterIdentity?: { callerKind: string; paneName?: string },
  ): Promise<ManifestDisclosure | null> {
    const plugins = api()
    if (!plugins?.prepareAgentFileInstall) throw new Error('installing from a file is unavailable')
    busy.value = true
    try {
      const prepared = await plugins.prepareAgentFileInstall(stagingId, requesterIdentity)
      if (expectedDigest !== null && prepared.digest !== expectedDigest) throw new Error(AGENT_FILE_DIGEST_CHANGED)
      return await commitApproved(prepared, approved, consent)
    } finally {
      busy.value = false
    }
  }

  /** Card K3: install a `.vsix` the user picks in the main process's own
   *  file dialog. Always held for consent: the package is unreviewed. */
  async function installFromFile(): Promise<void> {
    const plugins = api()
    if (!plugins?.installFromFile) return
    busy.value = true
    error.value = ''
    try {
      const prepared = await plugins.installFromFile()
      if (!prepared) return
      pendingConfirm.value = { label: prepared.id, prepared }
      pendingStep.value = replacesAnother(prepared) ? 'replace' : 'risk'
      publisherConfirmed.value = false
      replaceConfirmed.value = false
      reattachBackendData.value = false
    } catch (err) {
      fail(err)
    } finally {
      busy.value = false
    }
  }

  /** W1 (S2): an approved agent file request. The Host staged the file (or
   *  folder) when the agent asked; this holds that copy for the same consent
   *  dialog as the user's own pick, naming who asked. A file whose digest is
   *  not the one the request card showed is refused. */
  async function prepareAgentFile(
    stagingId: string,
    expectedDigest: string | null,
    requester: string,
    requesterIdentity?: { callerKind: string; paneName?: string },
  ): Promise<void> {
    const plugins = api()
    if (!plugins?.prepareAgentFileInstall) throw new Error('installing from a file is unavailable')
    busy.value = true
    error.value = ''
    try {
      // G3: the Host keeps who asked with a developer folder after it loads.
      const prepared = await plugins.prepareAgentFileInstall(stagingId, requesterIdentity)
      if (expectedDigest !== null && prepared.digest !== expectedDigest) {
        throw new Error(t('plugin-request.file.digestChanged'))
      }
      pendingConfirm.value = { label: prepared.id, prepared, agentRequest: { requester } }
      pendingStep.value = replacesAnother(prepared) ? 'replace' : 'risk'
      publisherConfirmed.value = false
      replaceConfirmed.value = false
      reattachBackendData.value = false
    } catch (err) {
      fail(err)
    } finally {
      busy.value = false
    }
  }

  /** Card K4: load a developer folder the user picks in the main process's
   *  own folder dialog (Developer Mode on). Always held for consent. */
  async function loadFromFolder(): Promise<void> {
    const plugins = api()
    if (!plugins?.loadFromFolder) return
    await holdForConsent(() => plugins.loadFromFolder!())
  }

  /** C4: the folder a navide://dev link named, held for the same consent as
   *  the user's own pick. Returns the plugin id when that folder is already
   *  loaded with the same permissions (nothing to approve), otherwise null. */
  async function prepareLinkedFolder(path: string): Promise<string | null> {
    const plugins = api()
    if (!plugins?.prepareLinkedFolder) return null
    // Never swap the contents of a consent dialog that is already open.
    if (pendingConfirm.value || busy.value) return null
    let alreadyLoaded: string | null = null
    await holdForConsent(async () => {
      const result = await plugins.prepareLinkedFolder!(path)
      if (result.alreadyLoaded) {
        alreadyLoaded = result.pluginId
        return null
      }
      return result.prepared
    }, { path })
    return alreadyLoaded
  }

  /** Card K4: reload a developer folder; a change to its permissions or
   *  backend asks for consent again, a change to its files does not. */
  async function reloadDeveloperPlugin(id: string): Promise<void> {
    const plugins = api()
    if (!plugins?.reloadDeveloperPlugin) return
    await holdForConsent(async () => {
      const result = await plugins.reloadDeveloperPlugin!(id)
      if (!result.requiresConsent) await inventory.refresh()
      return result.requiresConsent ? result.prepared : null
    })
  }

  async function holdForConsent(
    prepare: () => Promise<PreparedInstallSummary | null>,
    linkRequest?: { path: string },
  ): Promise<void> {
    busy.value = true
    error.value = ''
    try {
      const prepared = await prepare()
      if (!prepared) return
      pendingConfirm.value = { label: prepared.id, prepared, ...(linkRequest ? { linkRequest } : {}) }
      pendingStep.value = 'risk'
      publisherConfirmed.value = false
      replaceConfirmed.value = false
      reattachBackendData.value = false
    } catch (err) {
      fail(err)
    } finally {
      busy.value = false
    }
  }

  /** D7: the user agreed to replace the installed package of this id. */
  async function confirmReplace(reattach = false): Promise<void> {
    const pending = pendingConfirm.value
    // An approval already committing is not sent again (a second click).
    if (!pending || busy.value) return
    replaceConfirmed.value = true
    reattachBackendData.value = reattach === true && pending.prepared.reattachableBackendData !== undefined
    const prepared = pending.prepared
    if (prepared.requiresPublisherTrust === true) {
      pendingStep.value = 'publisher'
      return
    }
    if (prepared.requiresRiskConfirmation ?? prepared.requiresConfirmation) {
      pendingStep.value = 'risk'
      return
    }
    busy.value = true
    try {
      await commit(prepared.id, {})
    } catch (err) {
      await failCommit(err)
    } finally {
      busy.value = false
    }
  }

  async function confirmPublisher(): Promise<void> {
    if (!pendingConfirm.value || busy.value) return
    publisherConfirmed.value = true
    if (
      pendingConfirm.value.prepared.requiresRiskConfirmation ??
      pendingConfirm.value.prepared.requiresConfirmation
    ) {
      pendingStep.value = 'risk'
      return
    }
    busy.value = true
    try {
      await commit(pendingConfirm.value.prepared.id, { publisherConfirmed: true })
    } catch (err) {
      await failCommit(err)
    } finally {
      busy.value = false
    }
  }

  /** L4 (review M3): going back to a kept file version shows that version's
   *  disclosure in the consent dialog first; approving it rolls back. */
  async function rollbackWithConsent(id: string): Promise<void> {
    const plugins = api()
    if (!plugins?.prepareLocalRollback) return
    busy.value = true
    error.value = ''
    try {
      const prepared = await plugins.prepareLocalRollback(id)
      pendingConfirm.value = { label: prepared.id, prepared, rollbackFrom: prepared.rollbackFrom }
      pendingStep.value = 'risk'
      publisherConfirmed.value = false
      replaceConfirmed.value = false
      reattachBackendData.value = false
    } catch (err) {
      fail(err)
    } finally {
      busy.value = false
    }
  }

  async function confirmRisk(): Promise<void> {
    if (!pendingConfirm.value || busy.value) return
    if (pendingConfirm.value.rollbackFrom !== undefined) {
      const id = pendingConfirm.value.prepared.id
      busy.value = true
      try {
        await api()?.rollback(id, { consentConfirmed: true })
        pendingConfirm.value = null
        pendingStep.value = null
        await Promise.all([inventory.refresh(), pluginUpdates.refresh()])
      } catch (err) {
        await failCommit(err, { rollback: true })
      } finally {
        busy.value = false
      }
      return
    }
    busy.value = true
    try {
      await commit(pendingConfirm.value.prepared.id, {
        publisherConfirmed: publisherConfirmed.value,
        riskConfirmed: true,
      })
    } catch (err) {
      await failCommit(err)
    } finally {
      busy.value = false
    }
  }

  function cancel(): void {
    pendingConfirm.value = null
    pendingStep.value = null
    publisherConfirmed.value = false
    replaceConfirmed.value = false
    reattachBackendData.value = false
  }

  async function uninstall(id: string): Promise<void> {
    const plugins = api()
    if (!plugins) return
    const answer = await askUninstall(t, notify, id)
    if (!answer) return
    busy.value = true
    error.value = ''
    try {
      await removeWithAnswer(plugins, id, answer)
      await Promise.all([inventory.refresh(), pluginUpdates.refresh()])
    } catch (err) {
      fail(err)
    } finally {
      busy.value = false
    }
  }

  return {
    busy,
    error,
    pendingConfirm,
    pendingStep,
    install,
    installFromFile,
    loadFromFolder,
    prepareLinkedFolder,
    prepareAgentFile,
    installApproved,
    installAgentFileApproved,
    rollbackApproved,
    reloadDeveloperPlugin,
    uninstall,
    confirmReplace,
    confirmPublisher,
    confirmRisk,
    rollbackWithConsent,
    cancel,
  }
}

/** In-app confirmation before an installed plugin is removed. */
/** Removal always clears the browser data (site sign-ins, cookies, cache) of a
 *  Navide plugin that declares `web`; the confirmation says so. */
function withWebDataNote(
  t: (key: string, values?: Record<string, unknown>) => string,
  id: string,
  body: string,
): string {
  const declaresWeb = usePluginInventory().installed.value
    .find((plugin) => plugin.id === id)?.manifestPermissions?.system?.includes('web') === true
  return declaresWeb ? `${body} ${t('settings.extensions.marketplace.uninstallClearsWebData', { name: id })}` : body
}

export function confirmUninstall(
  t: (key: string, values?: Record<string, unknown>) => string,
  notify: ReturnType<typeof useNotify>,
  id: string
): Promise<boolean> {
  return notify.confirm(withWebDataNote(t, id, t('settings.extensions.marketplace.uninstallConfirmBody', { name: id })), {
    title: t('settings.extensions.marketplace.uninstallConfirmTitle'),
    confirmText: t('settings.extensions.marketplace.uninstall'),
    cancelText: t('settings.extensions.trust.cancel'),
    danger: true,
  })
}

export interface UninstallAnswer {
  /** Set only when the plugin's native backend left private data on this
   *  device and the dialog asked about it. */
  nativeBackendData?: 'keep' | 'delete'
  /** Set only when the plugin keeps secrets (`secrets`) on this device and
   *  the user was asked; keeping them is the default. */
  secrets?: 'keep' | 'delete'
}

/** After the remove confirmation: when the plugin keeps secrets on this
 *  device, ask whether they go too. Cancel (or no answer) keeps them. */
async function askSecrets(
  t: (key: string, values?: Record<string, unknown>) => string,
  notify: ReturnType<typeof useNotify>,
  id: string,
  answer: UninstallAnswer
): Promise<UninstallAnswer> {
  let count = 0
  try {
    count = (await window.agentTeam?.plugins?.secretCount?.(id))?.count ?? 0
  } catch (err) {
    console.warn('[plugins] plugin secret count lookup failed', err)
  }
  if (count <= 0) return answer
  const deleteSecrets = await notify.confirm(
    t('settings.extensions.marketplace.uninstallSecretsBody', { name: id, count }),
    {
      title: t('settings.extensions.marketplace.uninstallSecretsTitle'),
      confirmText: t('settings.extensions.marketplace.uninstallSecretsDelete'),
      cancelText: t('settings.extensions.marketplace.uninstallSecretsKeep'),
      danger: true,
    }
  )
  return { ...answer, secrets: deleteSecrets ? 'delete' : 'keep' }
}

/** The in-app remove confirmation. When the plugin's native backend left
 *  private data on this device, the dialog also discloses its size and
 *  location and offers to keep it; unticked (the default) deletes it. Resolves
 *  null when the user cancels. */
export async function askUninstall(
  t: (key: string, values?: Record<string, unknown>) => string,
  notify: ReturnType<typeof useNotify>,
  id: string
): Promise<UninstallAnswer | null> {
  let data: { exists: boolean; bytes: number; path: string } | null = null
  try {
    data = (await window.agentTeam?.plugins?.nativeBackendData?.(id)) ?? null
  } catch (err) {
    // Without the answer the dialog cannot disclose the data, so removal keeps
    // it, exactly as before the choice existed.
    console.warn('[plugins] native backend data lookup failed', err)
  }
  if (!data?.exists) return (await confirmUninstall(t, notify, id)) ? askSecrets(t, notify, id, {}) : null
  const confirmed = await notify.confirm(
    withWebDataNote(t, id, t('settings.extensions.marketplace.uninstallConfirmBodyWithData', { name: id, size: formatBytes(data.bytes) })),
    {
      title: t('settings.extensions.marketplace.uninstallConfirmTitle'),
      confirmText: t('settings.extensions.marketplace.uninstall'),
      cancelText: t('settings.extensions.trust.cancel'),
      danger: true,
      detail: data.path,
      checkboxLabel: t('settings.extensions.marketplace.uninstallKeepNativeData'),
    }
  )
  if (!confirmed) return null
  return askSecrets(t, notify, id, { nativeBackendData: notify.dialogCheckbox.value ? 'keep' : 'delete' })
}

/** Remove with the dialog's answer; no data choice keeps the old call shape. */
export function removeWithAnswer(
  plugins: { remove: (id: string, nativeBackendData?: 'keep' | 'delete', secrets?: 'keep' | 'delete') => Promise<unknown> },
  id: string,
  answer: UninstallAnswer
): Promise<unknown> {
  if (answer.secrets) return plugins.remove(id, answer.nativeBackendData, answer.secrets)
  return answer.nativeBackendData ? plugins.remove(id, answer.nativeBackendData) : plugins.remove(id)
}

// Electron prefixes a main-process throw with the channel it came through.
const IPC_ERROR_PREFIX = /^Error invoking remote method '[^']*': (?:[A-Za-z]*Error: )?/

/** The message to show for a failed plugin IPC call: the main process's own
 *  words, without Electron's wrapper. The full text still goes to the console. */
export function ipcErrorMessage(err: unknown): string {
  const raw = err instanceof Error ? err.message : String(err)
  const shown = raw.replace(IPC_ERROR_PREFIX, '')
  if (shown !== raw) console.error(raw)
  return shown
}
