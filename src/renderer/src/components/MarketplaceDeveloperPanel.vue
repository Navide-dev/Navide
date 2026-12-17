<script setup lang="ts">
/**
 * Settings > Navide Marketplace > Developer (plan mcp-navide-0-2-27, W3).
 *
 * The whole manual path, without an agent: sign in, apply to be a developer,
 * publish a version, follow its review, yank it. An agent's
 * marketplace_*_open opens the same forms here, and its marketplace_*_fill
 * opens them with its draft, every agent-written field marked; either way
 * only the user's Submit sends anything (useMarketplaceForms.ts).
 *
 * The Host keeps the Registry tokens and the signing key; this page sees
 * states and Registry answers only.
 */
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useNotify } from '@navide/plugin-ui/foundation'
import type { useBackend } from '../composables/useBackend'
import {
  closeMarketplaceForm,
  developerTestplaceFocus,
  decideFormRequest,
  openMarketplaceForm,
  setMarketplaceView,
  showMarketplaceForm,
  submitMarketplaceForm,
} from '../composables/useMarketplaceForms'
import { ipcErrorMessage } from '../composables/usePluginInstallFlow'
import { useCloudSignInFollow } from '../composables/useCloudSignInFollow'
import { DEVELOPER_APPLICATION_FIELDS, revealInvisibleText } from '../../../shared/pluginAgentTools'
import { ACCOUNT_SITE_HOST } from '../../../shared/accountSite'
import { diffDisclosure, type DisclosureDiff, type ManifestDisclosure } from '../../../shared/pluginDisclosure'
import type {
  DeveloperApplicationStatus,
  DeveloperCallResult,
  DeveloperMembers,
  DeveloperPublicState,
  DeveloperVersionRow,
  StagedPackage,
} from '../../../shared/marketplaceDeveloper'
import {
  BUILD_FOR_NAVIDE_URL,
  DEVELOPER_DOC_URLS,
  DEVELOPERS_URL,
  DEVELOPER_TERMS_URL,
  PLUGIN_CHECK_COMMAND,
  PLUGIN_INIT_COMMAND,
  PLUGIN_TEMPLATE_URL,
} from '../../../shared/marketplaceDeveloper'
import PluginDisclosureCard from './PluginDisclosureCard.vue'
import PluginDisclosureDiff from './PluginDisclosureDiff.vue'
import TestplaceInviteForm from './TestplaceInviteForm.vue'
import TestplaceManager from './TestplaceManager.vue'

const props = defineProps<{ backend: ReturnType<typeof useBackend> }>()
// 0.2.51: the developer account is the Navide Cloud account; signing in or
// out happens in the account window, which the parent opens.
const emit = defineEmits<{ (e: 'open-account'): void }>()
const { t, locale } = useI18n()
const notify = useNotify()

type FieldName = (typeof DEVELOPER_APPLICATION_FIELDS)[number]
const BOOLEAN_FIELDS: ReadonlySet<FieldName> = new Set(['agreed_terms', 'needs_native_backend'])
const LONG_FIELDS: ReadonlySet<FieldName> = new Set(['description'])
const ORGANIZATION_FIELDS: ReadonlySet<FieldName> = new Set(['organization_name', 'organization_id'])

const api = () => {
  const developer = window.agentTeam?.developer
  if (!developer) throw new Error(t('marketplace-developer.unavailable'))
  return developer
}

const state = ref<DeveloperPublicState | null>(null)
const busy = ref<string | null>(null)
const error = ref('')
/** The documentation page the Registry named for the error shown (c3); cleared with the error. */
const errorDoc = ref<string | null>(null)
watch(error, (text) => {
  if (!text) errorDoc.value = null
}, { flush: 'sync' })
const TESTPLACE_DOC_URL = `${DEVELOPER_DOC_URLS['marketplace-publishing']}#testplace`
const testplaceSection = ref<HTMLElement | null>(null)
watch(developerTestplaceFocus, () => {
  void nextTick(() => testplaceSection.value?.scrollIntoView?.({ block: 'start' }))
})
const application = ref<{
  status: DeveloperApplicationStatus
  reason: string | null
  fields: Record<string, unknown>
  /** Namespaces the Registry took back from this account (W2). */
  namespaces?: Array<{ namespace: string; frozen_at: string | null; frozen_reason: string | null }>
} | null>(null)
const versions = ref<DeveloperVersionRow[]>([])
/** Who may publish under the signed-in namespace; null until a publisher sign-in. */
const members = ref<DeveloperMembers | null>(null)
const newMemberId = ref('')

/** The entry card's one next step (plan v2_8714c5 b1): signed out it lists
 *  three steps instead; revoked has none. */
const entryStep = computed<'signed-out' | 'apply' | 'pending' | 'key' | 'publish' | null>(() => {
  const current = state.value
  if (!current || !(current.signedIn.account || current.signedIn.publisher)) return 'signed-out'
  const status = application.value?.status ?? 'none'
  if (status === 'none' || status === 'rejected') return 'apply'
  if (status === 'pending') return 'pending'
  if (status !== 'approved') return null
  return current.keyRegistered ? 'publish' : 'key'
})

function formatDate(value: string | null | undefined): string {
  if (!value) return ''
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString(locale.value)
}

function openLink(url: string): void {
  void window.agentTeam?.openExternal?.(url)
}

/** The entry card's command last copied, for its button's "Copied". */
const copiedCommand = ref('')
async function copyCommand(command: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(command)
    copiedCommand.value = command
  } catch {
    copiedCommand.value = ''
    error.value = t('marketplace-developer.entry.copy-failed')
  }
}

const form = computed(() => openMarketplaceForm.value)
const request = computed(() => form.value?.request ?? null)
const requesterName = computed(() => {
  const r = form.value?.requester
  if (!r) return ''
  if (r.callerKind === 'pane') return r.paneName ? t('plugin-agent.caller.pane', { pane: r.paneName }) : t('plugin-agent.caller.pane-unknown')
  return r.callerKind === 'external' ? t('plugin-agent.caller.external') : t('plugin-agent.caller.host')
})
const reasonText = computed(() => (request.value?.reason ? revealInvisibleText(request.value.reason) : ''))

function message(result: DeveloperCallResult): string {
  if (result.ok) return ''
  errorDoc.value = result.doc ?? null
  if (result.code === 'NOT_SIGNED_IN' || result.status === 401) return t('marketplace-developer.error.not-signed-in')
  if (result.code === 'QUALIFICATION_REQUIRED') return t('marketplace-developer.error.qualification')
  return t('marketplace-developer.error.registry', { status: result.status, code: result.code ?? '', message: result.message })
}

async function run<T>(key: string, task: () => Promise<T>): Promise<T | null> {
  busy.value = key
  error.value = ''
  try {
    return await task()
  } catch (err) {
    error.value = ipcErrorMessage(err)
    return null
  } finally {
    busy.value = null
  }
}

async function refresh(): Promise<void> {
  const next = await run('refresh', () => api().state())
  if (!next) return
  state.value = next
  if (next.signedIn.account || next.signedIn.publisher) {
    const [app, list, team] = await Promise.all([
      api().application(),
      api().versions(),
      next.signedIn.publisher ? api().members() : Promise.resolve(null),
    ])
    application.value = app.ok ? (app.body as typeof application.value) : null
    const body = list.ok ? (list.body as { items?: DeveloperVersionRow[] }) : null
    versions.value = body?.items ?? []
    members.value = team?.ok ? (team.body as DeveloperMembers) : null
  } else {
    application.value = null
    versions.value = []
    members.value = null
  }
}

/** Owner only, and only by the user here: no agent tool adds or removes a member. */
async function addMember(): Promise<void> {
  const memberId = newMemberId.value.trim()
  if (!memberId) return
  const confirmed = await notify.confirm(
    t('marketplace-developer.members.add-confirm', { member: memberId, namespace: state.value?.namespace ?? '' }),
    { title: t('marketplace-developer.members.title'), confirmText: t('marketplace-developer.members.add') },
  )
  if (!confirmed) return
  const result = await run('add-member', () => api().addMember({ memberId }))
  if (!result) return
  if (!result.ok) {
    error.value = memberMessage(result)
    return
  }
  members.value = result.body as DeveloperMembers
  newMemberId.value = ''
  notify.toast(t('marketplace-developer.members.added', { member: memberId }), { type: 'success' })
}

async function removeMember(memberId: string): Promise<void> {
  const confirmed = await notify.confirm(
    t('marketplace-developer.members.remove-confirm', { member: memberId, namespace: state.value?.namespace ?? '' }),
    { title: t('marketplace-developer.members.title'), confirmText: t('marketplace-developer.members.remove'), danger: true },
  )
  if (!confirmed) return
  const result = await run('remove-member', () => api().removeMember({ memberId }))
  if (!result) return
  if (!result.ok) {
    error.value = memberMessage(result)
    return
  }
  members.value = result.body as DeveloperMembers
  notify.toast(t('marketplace-developer.members.removed', { member: memberId }), { type: 'success' })
}

function memberMessage(result: DeveloperCallResult): string {
  if (result.ok) return ''
  errorDoc.value = result.doc ?? null
  if (result.code === 'QUALIFICATION_REQUIRED') return t('marketplace-developer.members.error.not-developer')
  if (result.code === 'OWNER_ONLY') return t('marketplace-developer.members.error.owner-only')
  return message(result)
}

async function signIn(scope: 'account' | 'publish'): Promise<void> {
  const next = await run(`sign-in-${scope}`, () => api().signIn(scope))
  if (next) await refresh()
}

/** L1d: the user's explicit choice to make this Navide's key the publisher's
 *  key; the key the Registry held (the CLI's) stops publishing. */
async function replaceKey(): Promise<void> {
  const next = await run('replace-key', () => api().registerKey({ replace: true }))
  if (next) await refresh()
}

// ── the open form ─────────────────────────────────────────────────────────

const appFields = reactive<Record<string, string | boolean>>({})
/** Field -> the value the agent wrote; a field still equal to it is marked as the agent's. */
const agentValues = ref<Record<string, string | boolean>>({})
const staged = ref<StagedPackage | null>(null)
const publishTarget = ref('')
const previousDisclosure = ref<ManifestDisclosure | null>(null)
const yankId = ref('')
const yankVersion = ref('')
/** A navide://publish path the user has not confirmed yet: nothing reads it until they do. */
const linkedPath = ref('')

function writtenByAgent(field: string): boolean {
  return field in agentValues.value && agentValues.value[field] === appFields[field]
}

function resetApplicationFields(): void {
  for (const field of DEVELOPER_APPLICATION_FIELDS) appFields[field] = BOOLEAN_FIELDS.has(field) ? false : ''
}

async function loadStaged(path?: string): Promise<void> {
  const next = await run('stage', () => api().stagePackage(path))
  if (!next) return
  staged.value = next
  publishTarget.value = form.value?.prefill.target || (request.value?.draft?.fields.target as string | undefined) || next.defaultTarget
  previousDisclosure.value = null
  try {
    const [namespace, ...rest] = next.id.split('.')
    const detail = await window.agentTeam?.plugins?.marketplaceDetail?.({ namespace, name: rest.join('.') })
    const previous = detail?.versions.find((v) => v.version !== next.version && !v.yanked && v.disclosure)
    previousDisclosure.value = previous?.disclosure ?? null
  } catch {
    previousDisclosure.value = null  // a first version, or the Navide Marketplace is unreachable
  }
}

watch(() => form.value?.seq, () => {
  const current = form.value
  error.value = ''
  agentValues.value = {}
  staged.value = null
  linkedPath.value = ''
  if (!current) return
  if (current.form === 'developer-application') {
    resetApplicationFields()
    // What the user already sent (e.g. after a rejection) comes in as theirs.
    for (const [key, value] of Object.entries(application.value?.fields ?? {})) {
      if (key in appFields && (typeof value === 'string' || typeof value === 'boolean')) appFields[key] = value
    }
    const draft: Record<string, string | boolean> = {}
    for (const [key, value] of Object.entries(current.request?.draft?.fields ?? {})) {
      if (key in appFields && (typeof value === 'string' || typeof value === 'boolean')) draft[key] = value
    }
    Object.assign(appFields, draft)
    agentValues.value = draft
  } else if (current.form === 'publish') {
    const path = current.prefill.path || (current.request?.draft?.fields.path as string | undefined)
    if (path) void loadStaged(path)
  } else if (current.form === 'publish-yank') {
    yankId.value = current.prefill.id ?? ''
    yankVersion.value = current.prefill.version ?? ''
  }
}, { immediate: true })

const isOrganization = computed(() => appFields.applicant_type === 'organization')
const shownApplicationFields = computed(() =>
  DEVELOPER_APPLICATION_FIELDS.filter((field) => !ORGANIZATION_FIELDS.has(field) || isOrganization.value))
const publishDiff = computed<DisclosureDiff | null>(() => {
  if (!previousDisclosure.value || !staged.value?.disclosure) return null
  try {
    return diffDisclosure(previousDisclosure.value, staged.value.disclosure)
  } catch {
    return null
  }
})

function readLinkedPackage(): void {
  const path = linkedPath.value
  linkedPath.value = ''
  void loadStaged(path)
}

async function discardForm(): Promise<void> {
  const pending = request.value
  closeMarketplaceForm()
  if (!pending) return
  try {
    await decideFormRequest(props.backend, pending.approval_id, false)
  } catch {
    // Already decided elsewhere or expired: nothing left to reject.
  }
}

async function submitApplication(): Promise<void> {
  const fields: Record<string, string | boolean> = {}
  const fieldSources: Record<string, 'user' | 'agent-draft'> = {}
  for (const field of shownApplicationFields.value) {
    const value = appFields[field]
    if (value === '') continue
    fields[field] = value
    fieldSources[field] = writtenByAgent(field) ? 'agent-draft' : 'user'
  }
  const result = await run('submit', () =>
    submitMarketplaceForm(props.backend, request.value, () => api().submitApplication({ fields, fieldSources })))
  if (!result) return
  if (!result.ok) {
    error.value = message(result)
    return
  }
  closeMarketplaceForm()
  notify.toast(t('marketplace-developer.application.sent'), { type: 'success' })
  await refresh()
}

async function submitPublish(): Promise<void> {
  const pkg = staged.value
  if (!pkg) return
  const result = await run('submit', () =>
    submitMarketplaceForm(props.backend, request.value, () => api().publish({ stageId: pkg.stageId, target: publishTarget.value })))
  if (!result) {
    // MED-5: the staged copy outlived its time; say so and let the package be chosen again.
    if (error.value.includes('PUBLISH_STAGE_EXPIRED')) {
      error.value = t('marketplace-developer.publish.stage-expired')
      staged.value = null
    }
    return
  }
  if (!result.ok) {
    error.value = message(result)
    return
  }
  closeMarketplaceForm()
  notify.toast(t('marketplace-developer.publish.sent', { plugin: pkg.id, version: pkg.version }), { type: 'success' })
  await refresh()
}

async function submitYank(): Promise<void> {
  const [namespace, ...rest] = yankId.value.split('.')
  const confirmed = await notify.confirm(
    t('marketplace-developer.yank.confirm', { plugin: yankId.value, version: yankVersion.value }),
    { title: t('marketplace-developer.yank.title'), confirmText: t('marketplace-developer.yank.submit'), danger: true },
  )
  if (!confirmed) return
  const result = await run('submit', () =>
    submitMarketplaceForm(props.backend, request.value, () =>
      api().yank({ namespace, name: rest.join('.'), version: yankVersion.value })))
  if (!result) return
  if (!result.ok) {
    error.value = message(result)
    return
  }
  closeMarketplaceForm()
  notify.toast(t('marketplace-developer.yank.done', { plugin: yankId.value, version: yankVersion.value }), { type: 'success' })
  await refresh()
}

function openForm(name: 'developer-application' | 'publish' | 'publish-yank' | 'testplace-invite', prefill: Record<string, string> = {}): void {
  showMarketplaceForm({ form: name, origin: 'user', prefill, requester: null, request: null })
}

function versionStatus(row: DeveloperVersionRow): string {
  if (row.yanked) return t('marketplace-developer.versions.status.yanked')
  return t(`marketplace-developer.versions.status.${row.status ?? 'pending'}`)
}

// 0.2.43 #2b / 0.2.51: the developer account follows the Navide Cloud sign-in.
// The main process keeps it in step in the background; opening the page only
// brings it up to date sooner.
async function syncCloudAccount(): Promise<void> {
  if (typeof api().syncCloudAccount !== 'function') return
  await run('refresh', () => api().syncCloudAccount())
}

// After a sign-in in the account window, pick the developer account up as soon as Cloud connects.
useCloudSignInFollow((next) => {
  const was = !!state.value && (state.value.signedIn.account || state.value.signedIn.publisher)
  state.value = next
  if (!was && (next.signedIn.account || next.signedIn.publisher)) void refresh()
})

onMounted(() => {
  void syncCloudAccount().then(refresh)
  if (developerTestplaceFocus.value) void nextTick(() => testplaceSection.value?.scrollIntoView?.({ block: 'start' }))
})
</script>

<template>
  <div class="dev-panel">
    <section class="dev-section dev-entry" data-testid="developer-entry" :aria-label="$t('marketplace-developer.entry.title')">
      <h2 class="dev-title">{{ $t('marketplace-developer.entry.title') }}</h2>
      <ol v-if="entryStep === 'signed-out'" class="dev-entry-steps">
        <li>
          {{ $t('marketplace-developer.entry.step-init') }} <code data-testid="developer-entry-init">{{ PLUGIN_INIT_COMMAND }}</code>
          <button class="nv-btn nv-btn--ghost nv-btn--sm dev-entry-copy" data-testid="developer-entry-copy-init" @click="copyCommand(PLUGIN_INIT_COMMAND)">{{ copiedCommand === PLUGIN_INIT_COMMAND ? $t('marketplace-developer.entry.copied') : $t('marketplace-developer.entry.copy') }}</button>
        </li>
        <li>{{ $t('marketplace-developer.entry.step-load') }}</li>
        <li>
          {{ $t('marketplace-developer.entry.step-check') }} <code data-testid="developer-entry-check">{{ PLUGIN_CHECK_COMMAND }}</code>
          <button class="nv-btn nv-btn--ghost nv-btn--sm dev-entry-copy" data-testid="developer-entry-copy-check" @click="copyCommand(PLUGIN_CHECK_COMMAND)">{{ copiedCommand === PLUGIN_CHECK_COMMAND ? $t('marketplace-developer.entry.copied') : $t('marketplace-developer.entry.copy') }}</button>
        </li>
        <li>{{ $t('marketplace-developer.entry.step-apply') }}</li>
        <li><i18n-t keypath="marketplace-developer.entry.step-publish" tag="span" scope="global"><template #command><code>npx --no-install navide-plugin publish</code></template></i18n-t></li>
      </ol>
      <p v-else-if="entryStep" class="dev-muted" data-testid="developer-entry-next">{{ $t(`marketplace-developer.entry.next.${entryStep}`) }}</p>
      <div class="dev-actions">
        <button class="nv-btn nv-btn--sm" data-testid="developer-entry-guide" @click="openLink(BUILD_FOR_NAVIDE_URL)">{{ $t('marketplace-developer.entry.guide') }}</button>
        <button class="nv-btn nv-btn--ghost nv-btn--sm" data-testid="developer-entry-template" @click="openLink(PLUGIN_TEMPLATE_URL)">{{ $t('marketplace-developer.entry.template') }}</button>
        <button class="nv-btn nv-btn--ghost nv-btn--sm" data-testid="developer-entry-console" @click="openLink(DEVELOPERS_URL)">{{ $t('marketplace-developer.entry.console', { site: ACCOUNT_SITE_HOST }) }}</button>
      </div>
    </section>

    <section class="dev-section" :aria-label="$t('marketplace-developer.account.title')">
      <h2 class="dev-title">{{ $t('marketplace-developer.account.title') }}</h2>
      <p class="dev-muted">{{ $t('marketplace-developer.account.desc') }}</p>
      <template v-if="state && (state.signedIn.account || state.signedIn.publisher)">
        <p class="dev-muted" data-testid="developer-via-cloud">{{ $t('marketplace-developer.account.via-cloud') }}</p>
        <dl class="dev-facts">
          <dt>{{ $t('marketplace-developer.account.namespace') }}</dt>
          <dd>{{ state.namespace ?? $t('marketplace-developer.account.no-namespace') }}</dd>
          <dt>{{ $t('marketplace-developer.account.key') }}</dt>
          <dd>
            <code v-if="state.keyFingerprint">{{ state.keyFingerprint }}</code>
            <span v-else>{{ $t('marketplace-developer.account.no-key') }}</span>
            <span v-if="state.keyFingerprint" class="dev-chip">{{ state.keyRegistered ? $t('marketplace-developer.account.key-registered') : $t('marketplace-developer.account.key-unregistered') }}</span>
            <!-- A publisher member signs with the namespace's key; only its owner can replace it. -->
            <template v-if="!state.keyRegistered && state.keyConflictFingerprint && members?.your_role !== 'publisher'">
              <p class="dev-muted dev-key-conflict">{{ $t('marketplace-developer.account.key-conflict', { fingerprint: state.keyConflictFingerprint }) }}</p>
              <button class="nv-btn nv-btn--sm" :disabled="busy !== null" @click="replaceKey()">
                {{ $t('marketplace-developer.account.replace-key') }}
              </button>
            </template>
          </dd>
          <dt>{{ $t('marketplace-developer.account.expires') }}</dt>
          <dd>{{ state.tokenExpiresAt.publisher ?? state.tokenExpiresAt.account ?? '—' }}</dd>
        </dl>
        <div class="dev-actions">
          <!-- Publishing rights: one native confirm, then they follow the Navide Cloud account. -->
          <button v-if="!state.signedIn.publisher" class="nv-btn nv-btn--primary nv-btn--sm" data-testid="developer-enable-publish" :disabled="busy !== null" @click="signIn('publish')">
            {{ $t('marketplace-developer.account.enable-publish') }}
          </button>
          <span v-else-if="state.publishAutoRenew" class="dev-chip" data-testid="developer-publish-auto-renew">{{ $t('marketplace-developer.account.publish-auto-renew') }}</span>
        </div>
        <p class="dev-muted" data-testid="developer-sign-out-hint">{{ $t('marketplace-developer.account.sign-out-hint') }}</p>
      </template>
      <template v-else>
        <!-- The Registry refused the kept token (401): the shared identity wording. -->
        <p v-if="state?.reauthRequired" class="dev-chip" data-testid="developer-needs-login">{{ $t('identity.status.needs-login') }}</p>
        <p class="dev-muted" data-testid="developer-cloud-needed">{{ $t('marketplace-developer.account.cloud-needed') }}</p>
        <div class="dev-actions">
          <button class="nv-btn nv-btn--primary nv-btn--sm" data-testid="developer-open-account" @click="emit('open-account')">
            {{ $t('marketplace-developer.account.open-account') }}
          </button>
        </div>
      </template>
    </section>

    <section v-if="members" class="dev-section" data-testid="developer-members" :aria-label="$t('marketplace-developer.members.title')">
      <h2 class="dev-title">{{ $t('marketplace-developer.members.title') }}</h2>
      <p class="dev-muted">{{ $t('marketplace-developer.members.desc') }}</p>
      <table class="dev-table">
        <thead>
          <tr>
            <th>{{ $t('marketplace-developer.members.account') }}</th>
            <th>{{ $t('marketplace-developer.members.role') }}</th>
            <th>{{ $t('marketplace-developer.members.added-at') }}</th>
            <th v-if="members.your_role === 'owner'" />
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in members.items" :key="row.member_id" data-testid="developer-member-row">
            <td><code>{{ row.member_id }}</code></td>
            <td><span class="dev-chip">{{ $t(`marketplace-developer.members.roles.${row.role}`) }}</span></td>
            <td>{{ row.added_at ? formatDate(row.added_at) : '—' }}</td>
            <td v-if="members.your_role === 'owner'">
              <button
                v-if="row.role === 'publisher'"
                class="nv-btn nv-btn--ghost nv-btn--sm"
                data-testid="developer-member-remove"
                :disabled="busy !== null"
                @click="removeMember(row.member_id)"
              >{{ $t('marketplace-developer.members.remove') }}</button>
            </td>
          </tr>
        </tbody>
      </table>
      <div v-if="members.your_role === 'owner'" class="dev-field">
        <label for="dev-member-id">{{ $t('marketplace-developer.members.add-label') }}</label>
        <div class="dev-actions">
          <input id="dev-member-id" v-model="newMemberId" class="nv-input" type="text" maxlength="128" data-testid="developer-member-id" />
          <button class="nv-btn nv-btn--sm" data-testid="developer-member-add" :disabled="busy !== null || !newMemberId.trim()" @click="addMember">
            {{ $t('marketplace-developer.members.add') }}
          </button>
        </div>
        <p class="dev-muted">{{ $t('marketplace-developer.members.add-hint') }}</p>
      </div>
      <p v-else class="dev-muted">{{ $t('marketplace-developer.members.publisher-note') }}</p>
    </section>

    <section class="dev-section">
      <h2 class="dev-title">{{ $t('marketplace-developer.application.title') }}</h2>
      <p class="dev-muted">
        {{ $t(`marketplace-developer.application.status.${application?.status ?? 'none'}`) }}
        <template v-if="application?.reason"> — {{ application.reason }}</template>
      </p>
      <div v-if="application?.namespaces?.length" class="dev-reclaimed" data-testid="developer-reclaimed-namespaces">
        <div class="dev-muted">{{ $t('marketplace-developer.application.reclaimed.title') }}</div>
        <ul>
          <li v-for="item in application.namespaces" :key="item.namespace">
            <code>{{ item.namespace }}</code>
            <template v-if="item.frozen_at"> · {{ formatDate(item.frozen_at) }}</template>
            — {{ item.frozen_reason ?? $t('marketplace-developer.application.reclaimed.no-reason') }}
          </li>
        </ul>
      </div>
      <div class="dev-actions">
        <button class="nv-btn nv-btn--sm" @click="openForm('developer-application')">{{ $t('marketplace-developer.application.open') }}</button>
        <button class="nv-btn nv-btn--sm" @click="openForm('publish')">{{ $t('marketplace-developer.publish.open') }}</button>
      </div>
    </section>

    <section ref="testplaceSection" class="dev-section" data-testid="developer-testplace" :aria-label="$t('marketplace-developer.testplace.title')">
      <h2 class="dev-title">{{ $t('marketplace-developer.testplace.title') }}</h2>
      <p class="dev-muted">{{ $t('marketplace-developer.testplace.desc') }}</p>
      <ul class="dev-testplace-list">
        <li>{{ $t('marketplace-developer.testplace.channel') }} <code>navide-plugin publish &lt;package.vsix&gt; --channel testplace</code></li>
        <li>{{ $t('marketplace-developer.testplace.invites') }}</li>
        <li>{{ $t('marketplace-developer.testplace.codes') }} <code>navide-plugin testplace code create &lt;namespace.name&gt; --max-testers &lt;n&gt;</code></li>
        <li>{{ $t('marketplace-developer.testplace.promote') }} <code>navide-plugin testplace promote &lt;namespace.name&gt; &lt;version&gt;</code></li>
      </ul>
      <p class="dev-notice" data-testid="developer-testplace-owner">
        {{ members?.your_role === 'publisher' ? $t('marketplace-developer.testplace.owner-only-member') : $t('marketplace-developer.testplace.owner-only') }}
      </p>
      <TestplaceManager />
      <div class="dev-actions">
        <button class="nv-btn nv-btn--sm" data-testid="developer-testplace-invite" @click="openForm('testplace-invite')">{{ $t('testplace.invite.open') }}</button>
        <button class="nv-btn nv-btn--ghost nv-btn--sm" data-testid="developer-testplace-joined" @click="setMarketplaceView('testplace')">{{ $t('marketplace-developer.testplace.joined') }}</button>
        <button class="nv-btn nv-btn--ghost nv-btn--sm" data-testid="developer-testplace-doc" @click="openLink(TESTPLACE_DOC_URL)">{{ $t('marketplace-developer.testplace.doc') }}</button>
      </div>
    </section>

    <section v-if="form && form.form !== 'testplace-invite'" class="dev-section dev-form" role="form" :aria-label="$t(`marketplace-developer.form.${form.form}`)">
      <h2 class="dev-title">{{ $t(`marketplace-developer.form.${form.form}`) }}</h2>
      <div v-if="form.origin !== 'user'" class="dev-callout">
        <template v-if="form.origin === 'link'">{{ $t('marketplace-developer.form.from-link') }}</template>
        <template v-else-if="form.origin === 'agent-open'">{{ $t('marketplace-developer.form.agent-opened', { agent: requesterName }) }}</template>
        <template v-else>
          {{ $t('marketplace-developer.form.agent-filled', { agent: requesterName }) }}
          <div v-if="reasonText" class="dev-reason">{{ $t('plugin-request.reason') }}: {{ reasonText }}</div>
        </template>
        <div v-if="form.requester?.tainted === true" class="dev-tainted" data-testid="developer-form-tainted">{{ $t('plugin-request.tainted') }}</div>
      </div>

      <template v-if="form.form === 'developer-application'">
        <p class="dev-notice">{{ $t('marketplace-developer.application.notice') }}</p>
        <div v-for="field in shownApplicationFields" :key="field" class="dev-field">
          <label :for="`dev-app-${field}`">
            <i18n-t v-if="field === 'agreed_terms'" keypath="marketplace-developer.application.field.agreed_terms" tag="span" scope="global"><template #terms><a :href="DEVELOPER_TERMS_URL" class="dev-link" data-testid="developer-terms-link" @click.prevent.stop="openLink(DEVELOPER_TERMS_URL)">{{ $t('marketplace-developer.application.terms') }}</a></template></i18n-t>
            <template v-else>{{ $t(`marketplace-developer.application.field.${field}`) }}</template>
            <span v-if="writtenByAgent(field)" class="dev-chip dev-chip--agent">{{ $t('marketplace-developer.form.by-agent') }}</span>
          </label>
          <select v-if="field === 'applicant_type'" :id="`dev-app-${field}`" v-model="appFields[field]" class="nv-select">
            <option value="">—</option>
            <option value="individual">{{ $t('marketplace-developer.application.individual') }}</option>
            <option value="organization">{{ $t('marketplace-developer.application.organization') }}</option>
          </select>
          <input v-else-if="BOOLEAN_FIELDS.has(field)" :id="`dev-app-${field}`" v-model="appFields[field]" type="checkbox" />
          <textarea v-else-if="LONG_FIELDS.has(field)" :id="`dev-app-${field}`" v-model="appFields[field] as string" class="nv-input dev-textarea" maxlength="1000" />
          <input v-else :id="`dev-app-${field}`" v-model="appFields[field] as string" class="nv-input" type="text" />
        </div>
        <div class="dev-actions">
          <button class="nv-btn nv-btn--primary" :disabled="busy !== null" @click="submitApplication">
            <template v-if="busy === 'submit'"><span class="dev-busy-spinner" aria-hidden="true"></span>{{ $t('label.processing') }}</template>
            <template v-else>{{ $t('marketplace-developer.form.submit') }}</template>
          </button>
          <button class="nv-btn nv-btn--ghost" :disabled="busy !== null" @click="discardForm">{{ $t('marketplace-developer.form.cancel') }}</button>
        </div>
      </template>

      <template v-else-if="form.form === 'publish'">
        <p v-if="state && !state.signedIn.publisher" class="dev-notice">{{ $t('marketplace-developer.publish.sign-in-first') }}</p>
        <div class="dev-actions">
          <button class="nv-btn nv-btn--sm" :disabled="busy !== null" @click="loadStaged()">{{ $t('marketplace-developer.publish.choose') }}</button>
        </div>
        <template v-if="staged">
          <dl class="dev-facts">
            <dt>{{ $t('marketplace-developer.publish.package') }}</dt>
            <dd>{{ staged.id }} {{ staged.version }}</dd>
            <dt>{{ $t('marketplace-developer.publish.file') }}</dt>
            <dd><code>{{ staged.path }}</code></dd>
            <dt>{{ $t('marketplace-developer.publish.digest') }}</dt>
            <dd><code>{{ staged.digest }}</code></dd>
          </dl>
          <div class="dev-field">
            <label for="dev-publish-target">
              {{ $t('marketplace-developer.publish.target') }}
              <span v-if="request && publishTarget === request.draft?.fields.target" class="dev-chip dev-chip--agent">{{ $t('marketplace-developer.form.by-agent') }}</span>
            </label>
            <input id="dev-publish-target" v-model="publishTarget" class="nv-input" type="text" />
          </div>
          <p class="dev-muted">{{ $t('marketplace-developer.publish.changelog-hint') }}</p>
          <PluginDisclosureDiff v-if="publishDiff" :diff="publishDiff" />
          <PluginDisclosureCard :disclosure="staged.disclosure" :local-source="true" />
        </template>
        <div class="dev-actions">
          <button class="nv-btn nv-btn--primary" :disabled="busy !== null || !staged" @click="submitPublish">{{ $t('marketplace-developer.publish.submit') }}</button>
          <button class="nv-btn nv-btn--ghost" :disabled="busy !== null" @click="discardForm">{{ $t('marketplace-developer.form.cancel') }}</button>
        </div>
      </template>

      <template v-else-if="form.form === 'publish-yank'">
        <p class="dev-notice">{{ $t('marketplace-developer.yank.notice') }}</p>
        <div class="dev-field">
          <label for="dev-yank-id">{{ $t('marketplace-developer.publish.package') }}</label>
          <input id="dev-yank-id" v-model="yankId" class="nv-input" type="text" placeholder="namespace.name" />
        </div>
        <div class="dev-field">
          <label for="dev-yank-version">{{ $t('marketplace-developer.yank.version') }}</label>
          <input id="dev-yank-version" v-model="yankVersion" class="nv-input" type="text" placeholder="1.0.0" />
        </div>
        <div class="dev-actions">
          <button class="nv-btn nv-btn--danger" :disabled="busy !== null || !yankId || !yankVersion" @click="submitYank">{{ $t('marketplace-developer.yank.submit') }}</button>
          <button class="nv-btn nv-btn--ghost" :disabled="busy !== null" @click="discardForm">{{ $t('marketplace-developer.form.cancel') }}</button>
        </div>
      </template>
    </section>

    <TestplaceInviteForm v-if="form?.form === 'testplace-invite'" :backend="backend" :form="form" />

    <p v-if="error" class="dev-error" role="alert">
      {{ error }}
      <button v-if="errorDoc" class="nv-btn nv-btn--ghost nv-btn--sm" data-testid="developer-error-doc" @click="openLink(errorDoc)">{{ $t('marketplace-developer.error.doc') }}</button>
    </p>

    <section class="dev-section">
      <div class="dev-row">
        <h2 class="dev-title">{{ $t('marketplace-developer.versions.title') }}</h2>
        <button class="nv-btn nv-btn--ghost nv-btn--sm" :disabled="busy !== null" @click="refresh">{{ $t('marketplace-developer.versions.refresh') }}</button>
      </div>
      <p v-if="versions.length === 0" class="dev-muted">{{ $t('marketplace-developer.versions.empty') }}</p>
      <table v-else class="dev-table">
        <thead>
          <tr>
            <th>{{ $t('marketplace-developer.publish.package') }}</th>
            <th>{{ $t('marketplace-developer.yank.version') }}</th>
            <th>{{ $t('marketplace-developer.versions.state') }}</th>
            <th />
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in versions" :key="`${row.namespace}.${row.name}@${row.version}`">
            <td>{{ row.namespace }}.{{ row.name }}</td>
            <td>{{ row.version }}</td>
            <td>
              {{ versionStatus(row) }}
              <div v-if="row.reason" class="dev-muted">{{ row.reason }}</div>
            </td>
            <td>
              <button
                v-if="!row.yanked"
                class="nv-btn nv-btn--ghost nv-btn--sm"
                @click="openForm('publish-yank', { id: `${row.namespace}.${row.name}`, version: row.version ?? '' })"
              >{{ $t('marketplace-developer.yank.submit') }}</button>
            </td>
          </tr>
        </tbody>
      </table>
    </section>
  </div>
</template>

<style scoped>
/* The same look as the Navide Marketplace page's links (.mkt-link). */
.dev-link {
  color: var(--accent-fg);
  text-decoration: none;
}
.dev-link:hover {
  text-decoration: underline;
}
.dev-link:focus-visible {
  outline: 2px solid var(--accent-focus);
  outline-offset: 2px;
  border-radius: 2px;
}
.dev-busy-spinner {
  width: 11px;
  height: 11px;
  border: 1.6px solid currentColor;
  border-right-color: transparent;
  border-radius: 50%;
  animation: dev-busy-spin 0.8s linear infinite;
}
@keyframes dev-busy-spin {
  to { transform: rotate(360deg); }
}
@media (prefers-reduced-motion: reduce) {
  .dev-busy-spinner {
    animation: none;
    border-right-color: currentColor;
    opacity: 0.6;
  }
}
.dev-panel { display: flex; flex-direction: column; gap: var(--space-5); padding: var(--space-4) var(--space-5); }
.dev-section { display: flex; flex-direction: column; gap: var(--space-2); }
.dev-form { border: 1px solid var(--border-default); border-radius: var(--radius-md); padding: var(--space-4); background: var(--bg-subtle); }
.dev-title { margin: 0; font-size: var(--font-md); color: var(--text-bright); }
.dev-muted { margin: 0; color: var(--text-secondary); font-size: var(--font-xs); }
.dev-notice { margin: 0; font-size: var(--font-xs); color: var(--text-primary); }
.dev-callout { border-left: 3px solid var(--accent-fg); padding: var(--space-2) var(--space-3); background: var(--accent-subtle); font-size: var(--font-xs); }
.dev-reclaimed ul { margin: var(--space-1, 4px) 0 0; padding-left: var(--space-4); font-size: var(--font-xs); }
.dev-tainted { margin-top: var(--space-1, 4px); color: var(--risk-fg, var(--text-primary)); font-weight: 600; }
.dev-reason { margin-top: var(--space-1, 4px); white-space: pre-wrap; color: var(--text-secondary); }
.dev-facts { display: grid; grid-template-columns: max-content 1fr; gap: var(--space-1, 4px) var(--space-3); margin: 0; font-size: var(--font-xs); }
.dev-facts dt { color: var(--text-secondary); }
.dev-facts dd { margin: 0; word-break: break-all; }
.dev-actions { display: flex; gap: var(--space-2); flex-wrap: wrap; }
.dev-entry-steps { margin: 0; padding-left: 1.2em; display: grid; gap: var(--space-1); font-size: var(--font-xs); color: var(--text-secondary); }
.dev-entry-steps code { overflow-wrap: anywhere; }
.dev-entry-copy { margin-left: var(--space-1); vertical-align: baseline; }
.dev-testplace-list { margin: 0; padding-left: 1.2em; display: grid; gap: var(--space-1); font-size: var(--font-xs); color: var(--text-secondary); }
.dev-testplace-list code { overflow-wrap: anywhere; }
.dev-row { display: flex; align-items: center; justify-content: space-between; gap: var(--space-2); }
.dev-field { display: flex; flex-direction: column; gap: var(--space-1, 4px); font-size: var(--font-xs); }
.dev-field label { display: flex; align-items: center; gap: var(--space-2); color: var(--text-secondary); }
.dev-textarea { min-height: 88px; resize: vertical; }
.dev-chip { font-size: var(--font-2xs); padding: 0 6px; border-radius: var(--radius-sm); border: 1px solid var(--border-muted); color: var(--text-secondary); }
.dev-chip--agent { border-color: var(--accent-fg); color: var(--accent-fg); }
.dev-error { margin: 0; color: var(--danger-bright); font-size: var(--font-xs); white-space: pre-wrap; }
.dev-table { width: 100%; border-collapse: collapse; font-size: var(--font-xs); }
.dev-table th, .dev-table td { text-align: left; padding: var(--space-2); border-bottom: 1px solid var(--border-muted); vertical-align: top; }
</style>
