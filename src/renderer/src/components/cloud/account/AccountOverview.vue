<script setup lang="ts">
// The overview page of the signed-in account window: everything that is
// waiting on somebody (the link, pairings, questions, refusals in force, the
// unverified address), three summary tiles, and the connection itself.
//
// Nothing here acts on its own. Every button reports up to AccountModal, which
// owns the polling, the confirmations and the error line; the names below
// match the parent's handlers so each button reads the same in both files.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { vTruncate } from '@navide/plugin-ui/foundation'
import { failureKey, type PairingFailure } from '../../../composables/usePairingState'
import { ORG_SITE_LABEL } from '../../../../../shared/accountSite'
import { deviceLabel, paneGroupOf } from './paneGroups'
import { grouped, workspaceSummary } from './format'
import LimitNotice from './LimitNotice.vue'
import type {
  AccessRequest,
  DeviceLimits,
  LinkStatus,
  NetworkDevice,
  Pairing,
  PendingDevice,
  TrustNotice,
} from './types'

const props = withDefaults(
  defineProps<{
    signedIn: boolean
    status: LinkStatus | null
    state: string
    dotClass: string
    paused: boolean
    linkReady: boolean
    linkWaitReason: string
    linkErrorPlain: string
    linkErrorDetail: string
    linkRetryIn: number
    pending: string
    deciding: string
    pairings: Pairing[]
    pairingFailures: PairingFailure[]
    trustPending: PendingDevice[]
    accessRequests: AccessRequest[]
    needsYouCount: number
    standingNotices: TrustNotice[]
    alertKinds: string[]
    signingPolicy: boolean
    signedDefaultPolicy: boolean
    policySignError: string
    verifyPending: boolean
    checking: boolean
    resending: boolean
    checkedStillPending: boolean
    resent: boolean
    trustJournalProblem: string
    trustLocked: string
    trustFull: boolean
    trustDamaged: boolean
    trustLockedTransient: boolean
    rebuildDone: boolean
    devices: NetworkDevice[]
    /** Phones on this account, once the phone list is known here. */
    phoneCount?: number | null
    /** The server's caps; the tiles show "used / max" for each half present. */
    limits?: DeviceLimits | null
  }>(),
  { phoneCount: null, limits: null },
)

const computerCap = computed(() => props.limits?.devices ?? null)
const phoneCap = computed(() => props.limits?.phones ?? null)
/** The phones tile has a number to show: the cap's own count, else the list's. */
const phonesShown = computed(() => phoneCap.value?.used ?? props.phoneCount)

const emit = defineEmits<{
  (e: 'answer-pairing', row: Pairing, accept: boolean): void
  (e: 'dismiss-failure', failure: PairingFailure): void
  (e: 'block-pending', row: PendingDevice): void
  (e: 'defer-device', row: PendingDevice): void
  (e: 'approve-request', req: AccessRequest): void
  (e: 'dismiss-request', req: AccessRequest): void
  (e: 'block-request', req: AccessRequest): void
  (e: 'dismiss-notice', notice: TrustNotice): void
  (e: 'sign-policy'): void
  (e: 'open-rules'): void
  (e: 'check-verification'): void
  (e: 'resend-verification'): void
  (e: 'toggle-paused'): void
  (e: 'rebuild-trust'): void
}>()

/** The first press on "start over" only reveals what the second costs; the
 *  parent holds it so a finished rebuild can put it back. */
const rebuildArmed = defineModel<boolean>('rebuildArmed', { required: true })
/** Whether the waiting cards are open, or folded into a one-line banner. */
const needsOpen = defineModel<boolean>('needsOpen', { default: false })

const { t } = useI18n()

const answerPairing = (row: Pairing, accept: boolean): void => emit('answer-pairing', row, accept)
const blockPending = (row: PendingDevice): void => emit('block-pending', row)
const deferDevice = (row: PendingDevice): void => emit('defer-device', row)
const approveRequest = (req: AccessRequest): void => emit('approve-request', req)
const dismissRequest = (req: AccessRequest): void => emit('dismiss-request', req)
const blockRequest = (req: AccessRequest): void => emit('block-request', req)
const dismissNotice = (n: TrustNotice): void => emit('dismiss-notice', n)
const signPolicyNow = (): void => emit('sign-policy')
const checkVerification = (): void => emit('check-verification')
const resendVerification = (): void => emit('resend-verification')
const togglePaused = (): void => emit('toggle-paused')
const rebuildTrust = (): void => emit('rebuild-trust')

/** Machines that are here right now; this one always is. */
/** The first thing waiting, in a phrase, for the folded banner. */
const needsSummary = computed(() => {
  const device = props.trustPending[0]
  if (device) return t('account.overview.needs-pair', { device: device.deviceName || device.deviceId })
  const req = props.accessRequests[0]
  if (req) return t('account.overview.needs-access', { device: req.deviceName || req.deviceId })
  return ''
})

const onlineCount = computed(() => props.devices.filter((d) => d.isLocal || d.online).length)
/** Panes working on any machine, filed the same way the computers page files them. */
const runningCount = computed(() => {
  let count = 0
  for (const device of props.devices) {
    for (const pane of device.panes) if (paneGroupOf(pane, device) === 'running') count += 1
  }
  return count
})
/** This machine by the name the directory gives it, once the list has arrived. */
const localDeviceName = computed(() => {
  const local = props.devices.find((d) => d.isLocal)
  return local ? deviceLabel(local) : ''
})
</script>

<template>
  <div class="acct-page">
    <h1 class="page-title">{{ t('account.nav.overview') }}</h1>
    <p class="page-sub">{{ t('account.overview.subtitle') }}</p>
    <!-- Said once, above everything it disables: the state belongs to the
         panel, not to any one button. Three parts, in the order somebody
         needs them — what is happening, the transport's own words for why,
         and when it will try again. One sentence carried all three badly,
         and told every state to "retry shortly", which is right for one. -->
    <p v-if="signedIn && linkWaitReason" class="hint link-wait">
      {{ linkWaitReason }}
      <span v-if="linkErrorPlain" class="link-detail" :title="linkErrorDetail">
        {{ linkErrorPlain }}
      </span>
      <span v-if="linkRetryIn" class="link-detail">
        {{ t('settings.p2p.link-retry-in', { seconds: linkRetryIn }) }}
      </span>
    </p>

    <!-- Pairings in flight, at either end. Above everything else in this
         panel: it is the only thing here that another person is currently
         standing in front of, waiting on. -->
    <section v-if="signedIn && (pairings.length || pairingFailures.length)" class="net">
      <h2 class="net-title">{{ t('settings.p2p.pair.title') }}</h2>
      <div class="card net-card">
        <!-- A round that ended because one side refused a frame of it. The
             card that was waiting is gone; without this, its absence — or
             five minutes of "waiting" — was all anybody was told. -->
        <div
          v-for="f in pairingFailures"
          :key="'failed:' + f.deviceId + ':' + f.at"
          class="req pair-card"
        >
          <div class="req-head">
            <span class="dev-name" v-truncate>
              {{ t('settings.p2p.pair.failed-title', { device: f.deviceName || f.deviceId }) }}
            </span>
          </div>
          <p class="req-what danger-text">
            {{ t('settings.p2p.pair.' + failureKey(f), { device: f.deviceName || f.deviceId, reason: f.reason, site: ORG_SITE_LABEL }) }}
          </p>
          <div class="req-acts">
            <button class="btn ghost small" @click="emit('dismiss-failure', f)">
              {{ t('settings.p2p.pair.dismiss') }}
            </button>
          </div>
        </div>
        <div v-for="row in pairings" :key="row.deviceId" class="req pair-card">
          <div class="req-head">
            <!-- "Waiting for them to answer" stops being true the moment
                 they answer, and this heading used to say it anyway, over
                 six digits that only exist because they did. The prompt
                 now sits over this window rather than under it, so the two
                 were on screen together saying different things about the
                 same exchange — and this was the half that was wrong. -->
            <span class="dev-name" v-truncate>
              {{ row.role === 'responder'
                ? t('settings.p2p.pair.asked-by', { device: row.deviceName || row.deviceId })
                : t(row.code ? 'settings.p2p.pair.with-device' : 'settings.p2p.pair.asking',
                    { device: row.deviceName || row.deviceId }) }}
            </span>
          </div>
          <!-- Another organization's machine: say which, and whose, before
               anyone compares digits. Everything else on the card is the
               same as pairing one of your own machines. -->
          <template v-if="row.org">
            <span class="dev-tag org-tag" data-org-tag v-truncate>
              {{ t(row.org.sameOrg ? 'settings.cloud.org.same-org-tag' : 'settings.cloud.org.from-org', { org: row.org.orgName }) }}
            </span>
            <dl class="org-facts" data-org-facts>
              <dt>{{ t('settings.cloud.org.field-org') }}</dt><dd>{{ row.org.orgName }}</dd>
              <dt>{{ t('settings.cloud.org.field-owner') }}</dt><dd>{{ row.org.ownerName }}</dd>
              <dt>{{ t('settings.cloud.org.field-device') }}</dt><dd>{{ row.deviceName || row.deviceId }}</dd>
            </dl>
          </template>
          <!-- Nothing to compare yet: the other machine has not answered.
               A button that decided something here would be offered before
               the question it answers exists. -->
          <template v-if="!row.code">
            <!-- Two stages before there is anything to compare: the frame
                 has gone, and the other machine has not answered. They are
                 different waits and the second one is the one worth
                 mentioning to somebody standing at the other machine. -->
            <span class="dev-tag pair-step" v-truncate>
              {{ t(row.role === 'initiator' ? 'settings.p2p.pair.step-waiting-them'
                                            : 'settings.p2p.pair.step-sent') }}
            </span>
            <p class="req-what">{{ t('settings.p2p.pair.waiting-response') }}</p>
            <p class="hint">{{ t('settings.p2p.pair.auto-updates') }}</p>
            <!-- The way out of a wait. Without it the only end was the
                 five-minute deadline, and pressing "Pair" again in the
                 meantime only said one was already in progress. -->
            <div class="req-acts">
              <button
                class="btn ghost small"
                :disabled="!!pending || !linkReady"
                :title="linkWaitReason || undefined"
                @click="answerPairing(row, false)"
              >
                {{ t('settings.p2p.pair.cancel-request') }}
              </button>
            </div>
          </template>
          <template v-else>
            <!-- Labelled: six digits and sixteen hex characters, one above
                 the other, are two things a person is asked to do different
                 things with. -->
            <p class="pair-label">{{ t('settings.p2p.pair.code-label') }}</p>
            <p class="pair-code">{{ row.code }}</p>
            <p class="req-what">
              {{ t('settings.p2p.pair.compare', { device: row.deviceName || row.deviceId }) }}
            </p>
            <p class="pair-label">{{ t('settings.p2p.pair.fingerprint-label') }}</p>
            <p class="pend-facts"><code>{{ grouped(row.fingerprint) }}</code></p>
            <!-- This side answered; the other has not. Still not paired,
                 which is why this says waiting rather than done. -->
            <!-- Both roles answer, and the same way. The initiator used to
                 have no button here — comparing digits is one act by one
                 person at two screens, and pressing "Pair with…" had
                 already said what this side wanted. That reasoning assumes
                 there is another machine and another person at it. A relay
                 is what breaks the assumption: it can answer with its own
                 key and never forward the request, and this side would pin
                 it having compared nothing with nobody. The digits cannot
                 rescue it — a relay supplies half of what they are derived
                 from and receives the other half, so it knows them. Only a
                 person reading two screens is out of its reach.
                 See device_pairing.complete. -->
            <template v-if="row.state === 'awaiting-remote'">
              <span class="dev-tag pair-step" v-truncate>{{ t('settings.p2p.pair.step-you-confirmed') }}</span>
              <p class="req-what">{{ t('settings.p2p.pair.waiting-remote') }}</p>
              <p class="hint">{{ t('settings.p2p.pair.auto-updates') }}</p>
              <div class="req-acts">
                <button
                  class="btn ghost small"
                  :disabled="!!pending || !linkReady"
                  :title="linkWaitReason || undefined"
                  @click="answerPairing(row, false)"
                >
                  {{ t('settings.p2p.pair.cancel-request') }}
                </button>
              </div>
            </template>
            <!-- Whose turn it is, said plainly. The heading above says
                 which exchange this is, not who it is waiting on, so this
                 is the only thing on the card that answers "and now what". -->
            <template v-else>
            <span class="dev-tag pair-step" v-truncate>{{ t('settings.p2p.pair.step-your-turn') }}</span>
            <p class="req-what">{{ t('settings.p2p.pair.your-turn') }}</p>
            <div class="req-acts">
              <button class="btn small" :disabled="!!pending || !linkReady" @click="answerPairing(row, true)" :title="linkWaitReason || undefined">
                {{ t('settings.p2p.pair.match') }}
              </button>
              <button
                class="btn ghost small danger"
                :disabled="!!pending || !linkReady"
                :title="linkWaitReason || undefined"
                @click="answerPairing(row, false)"
              >
                {{ t('settings.p2p.pair.mismatch') }}
              </button>
            </div>
            </template>
          </template>
        </div>
      </div>
      <p class="hint">{{ t('settings.p2p.pair.hint') }}</p>
    </section>

    <!-- Everything waiting on a person, under one heading. Pairing and
         access requests are two shapes of one question, and they used to be
         two sections with two near-identical titles — which read as one
         list somebody had split in half. The first attempt at merging hid
         the second heading with CSS; that left the whole region untitled
         whenever there were only access requests, which is the common case.
         So: one section, one heading, two lists. -->
    <section v-if="signedIn && needsYouCount" class="net">
      <!-- Closed, the whole region is one line: how many, and the first of
           them. "Review" opens the cards below, unchanged, and so does the
           computers page's own "Review" (the parent sets the model). -->
      <div v-if="!needsOpen" class="needs-bar" data-needs-bar>
        <span class="dot needs-dot" aria-hidden="true"></span>
        <span class="needs-text" v-truncate>
          <b>{{ t('account.overview.needs-count', { count: needsYouCount }, needsYouCount) }}</b>
          <span v-if="needsSummary" class="needs-first">{{ needsSummary }}</span>
        </span>
        <button type="button" class="btn small ghost" data-needs-open @click="needsOpen = true">
          {{ t('settings.p2p.trust.review') }}
        </button>
      </div>
      <div v-show="needsOpen" data-needs-cards>
      <h2 class="net-title">
        {{ t('settings.p2p.trust.needs-you', { count: needsYouCount }) }}
      </h2>
      <div v-if="trustPending.length" class="card net-card">
        <p class="hint">{{ t('settings.p2p.trust.pending-body') }}</p>
        <div v-for="row in trustPending" :key="row.deviceId" class="req pending-card">
          <div class="req-head">
            <span class="dev-tag" v-truncate>{{ t('settings.p2p.trust.kind-device') }}</span>
            <!-- The name, at the same weight as the device list uses, so
                 the two surfaces name the same machine the same way. The id
                 is a tooltip: it is what the logs show, and it is not the
                 question anybody is being asked. -->
            <span class="dev-name" v-truncate :title="row.deviceId">
              {{ row.deviceName || row.deviceId }}
            </span>
          </div>
          <!-- The id stays, in full and underneath: it is what the logs and
               the other machine's own settings show, so it has to be
               matchable. It is not the question, though — a uuid is not a
               machine anybody recognises, which is why the name is above. -->
          <p class="pend-facts">
            <span :class="row.online ? 'ok-text' : 'muted-text'">
              {{ t(row.online ? 'settings.p2p.trust.pending-online'
                              : 'settings.p2p.trust.pending-offline') }}
            </span>
            <span>
              · {{ row.paneCount
                ? t('settings.p2p.trust.pending-panes', {
                    count: row.paneCount,
                    workspaces: workspaceSummary(row.workspaces),
                  })
                : t('settings.p2p.trust.pending-panes-none') }}
            </span>
          </p>
          <p class="req-what"><code>{{ grouped(row.fingerprint) }}</code></p>
          <div class="req-acts">
            <!-- The other half of the question. With approval as the only
                 button, somebody who did not recognise a machine could only
                 leave it alone — and doing nothing looked exactly like
                 refusing, while the row stayed listed forever. -->
            <button
              class="btn ghost small danger"
              :disabled="!!pending || !linkReady"
              :title="linkWaitReason || undefined"
              @click="blockPending(row)"
            >
              {{ t('settings.p2p.trust.pending-block') }}
            </button>
            <!-- The third answer, and the only one that decides nothing.
                 Without it the choice was decide now or be asked again in
                 three seconds, forever; unpairing looked like the way out
                 and was not — it dropped the pin and the row came back. -->
            <button
              class="btn ghost small"
              :disabled="!!pending || !linkReady"
              :title="linkWaitReason || t('settings.p2p.trust.pending-later-title')"
              @click="deferDevice(row)"
            >
              {{ t('settings.p2p.trust.pending-later') }}
            </button>
          </div>
        </div>
      </div>

      <!-- The other shape of the same question. Each row says which it is. -->
      <div v-if="accessRequests.length" class="card net-card">
        <div v-for="req in accessRequests" :key="req.key" class="req">
          <div class="req-head">
            <span class="dev-tag" v-truncate>{{ t('settings.p2p.trust.kind-access') }}</span>
            <span class="dev-name" v-truncate>{{ req.deviceName || req.deviceId }}</span>
            <span v-if="req.attempts > 1" class="dev-count">
              {{ t('settings.p2p.trust.attempts', { count: req.attempts }) }}
            </span>
          </div>
          <span v-if="req.org" class="dev-tag org-tag" data-org-tag v-truncate>
            {{ t(req.org.sameOrg ? 'settings.cloud.org.same-org-tag' : 'settings.cloud.org.from-org', { org: req.org.orgName }) }}
          </span>
          <p class="req-what">
            {{ t('settings.p2p.trust.wants', { workspace: req.workspace, pane: req.paneName }) }}
          </p>
          <p v-if="req.org" class="pend-facts" data-org-facts>
            <span class="ok-text">{{ t(req.org.sameOrg ? 'settings.cloud.org.knock-paired-same' : 'settings.cloud.org.knock-paired') }}</span>
            <span v-if="req.org.ownerName"> · {{ t('settings.cloud.org.owner', { name: req.org.ownerName }) }}</span>
          </p>
          <div class="req-acts">
            <button class="btn small" :disabled="!!deciding || !linkReady" @click="approveRequest(req)" :title="linkWaitReason || undefined">
              {{ req.org ? t('settings.cloud.org.allow-one') : t('settings.p2p.trust.approve') }}
            </button>
            <button class="btn ghost small" :disabled="!!deciding || !linkReady" @click="dismissRequest(req)" :title="linkWaitReason || undefined">
              {{ t('settings.p2p.trust.dismiss') }}
            </button>
            <button class="btn ghost small danger" :disabled="!!deciding || !linkReady" @click="blockRequest(req)" :title="linkWaitReason || undefined">
              {{ t('settings.p2p.trust.block') }}
            </button>
          </div>
        </div>
      </div>
      <p v-if="accessRequests.length" class="hint">{{ t('settings.p2p.trust.requests-hint') }}</p>
      <p v-if="accessRequests.some((r) => r.org)" class="hint" data-org-hint>{{ t('settings.cloud.org.knock-hint') }}</p>
      </div>
    </section>

    <!-- The three questions the window is opened to answer, before any list:
         how many machines, how many are working, how many phones. -->
    <div class="ov-tiles">
      <div class="ov-tile" data-tile="computers">
        <b v-if="computerCap">{{ t('account.limits.computers', computerCap) }}</b>
        <b v-else>{{ t('account.overview.computers-count', { count: devices.length }, devices.length) }}</b>
        <span v-if="computerCap && computerCap.used >= computerCap.max" class="ov-full">{{ t('account.limits.computers-full') }}</span>
        <template v-else>{{ t('account.overview.computers-online', { count: onlineCount }) }}</template>
      </div>
      <div class="ov-tile" data-tile="panes">
        <b>{{ t('account.overview.panes-count', { count: runningCount }, runningCount) }}</b>
        {{ t('account.overview.panes-running') }}
      </div>
      <div v-if="phonesShown !== null" class="ov-tile" data-tile="phones">
        <b v-if="phoneCap">{{ t('account.limits.phones', phoneCap) }}</b>
        <b v-else>{{ t('account.overview.phones-count', { count: phonesShown }, phonesShown) }}</b>
        <span v-if="phoneCap && phoneCap.used >= phoneCap.max" class="ov-full">{{ t('account.limits.phones-full') }}</span>
        <template v-else>{{ t('account.overview.phones-label') }}</template>
      </div>
    </div>
    <LimitNotice v-if="computerCap && computerCap.used >= computerCap.max" kind="computers" :pair="computerCap" where="overview" />
    <LimitNotice v-if="phoneCap && phoneCap.used >= phoneCap.max" kind="phones" :pair="phoneCap" where="overview" />

    <!-- Refusals in force. The receipts (pairings, first sightings, remote
         commands) are history and live on the account page; these are about
         traffic being stopped right now, so they stay where the eye lands. -->
    <section v-if="signedIn && standingNotices.length" class="net">
      <h2 class="net-title">{{ t('settings.p2p.trust.notices-title') }}</h2>
      <div class="card net-card">
        <div
          v-for="n in standingNotices"
          :key="n.key"
          class="req"
          :class="{ 'req-alert': alertKinds.includes(n.kind) }"
        >
          <template v-if="n.kind === 'device-key-changed'">
            <div class="req-head">
              <span class="dev-name danger-text" v-truncate>
                {{ t('settings.p2p.trust.key-changed', { device: n.deviceId }) }}
              </span>
              <!-- Present tense, and a standing state rather than a line of
                   prose further down: the refusal is in force while this is
                   on screen, which is the part that decides how urgent it
                   is. -->
              <span class="dev-tag ts-blocked" v-truncate>
                {{ t('settings.p2p.trust.key-changed-refusing') }}
              </span>
            </div>
            <p class="req-what">{{ t('settings.p2p.trust.key-changed-body') }}</p>
            <dl class="fp">
              <dt>{{ t('settings.p2p.trust.fp-pinned') }}</dt>
              <dd><code>{{ n.pinnedFingerprint }}</code></dd>
              <dt>{{ t('settings.p2p.trust.fp-offered') }}</dt>
              <dd><code>{{ n.offeredFingerprint }}</code></dd>
            </dl>
            <!-- No dismiss: the backend refuses it, and a button that
                 always failed would read as a bug rather than as a rule. -->
            <p class="hint">{{ t('settings.p2p.trust.key-changed-what-to-do') }}</p>
          </template>

          <template v-else-if="n.kind === 'plaintext-refused'">
            <div class="req-head">
              <span class="dev-name danger-text" v-truncate>
                {{ t('settings.p2p.trust.plaintext-refused', { device: n.deviceId }) }}
              </span>
            </div>
            <p class="req-what">{{ t('settings.p2p.trust.plaintext-refused-body') }}</p>
            <p class="hint">{{ t('settings.p2p.trust.plaintext-refused-what-to-do') }}</p>
          </template>

          <template v-else-if="n.kind === 'member-changed'">
            <div class="req-head">
              <span class="dev-name danger-text" v-truncate>
                {{ t('settings.p2p.trust.member-changed', { device: n.deviceId }) }}
              </span>
            </div>
            <p class="req-what">{{ t('settings.p2p.trust.member-changed-body') }}</p>
            <p v-if="n.reason" class="hint">{{ n.reason }}</p>
          </template>

          <template v-else-if="n.kind === 'policy-unverified'">
            <div class="req-head">
              <span class="dev-name danger-text" v-truncate>
                {{ t('settings.p2p.trust.policy-unverified') }}
              </span>
            </div>
            <p class="req-what">{{ t('settings.p2p.trust.policy-unverified-body') }}</p>
            <p v-if="n.reason" class="hint">{{ n.reason }}</p>
            <!-- This notice used to say "open the rules and save them
                 once" and point nowhere, in a window that does not contain
                 the rules. Worse, the rules section has no save button —
                 every change there writes immediately — so the instruction
                 described an act that does not exist. The button does the
                 thing the sentence was asking for. -->
            <div class="req-acts">
              <button
                class="btn ghost small"
                :disabled="signingPolicy || !linkReady"
                :title="linkWaitReason || undefined"
                @click="signPolicyNow"
              >
                {{ t('settings.p2p.trust.policy-sign') }}
              </button>
              <button class="btn ghost small" @click="emit('open-rules')">
                {{ t('settings.p2p.trust.policy-open-rules') }}
              </button>
            </div>
            <!-- One line instead of a paragraph: it is a repair for a
                 warning that is right there, not something to learn. -->
            <p class="hint">{{ t('settings.p2p.trust.policy-sign-when') }}</p>
            <p v-if="signedDefaultPolicy" class="hint">
              {{ t('settings.p2p.trust.policy-signed-default') }}
            </p>
            <p v-if="policySignError" class="hint danger-text">{{ policySignError }}</p>
          </template>

          <!-- Named rather than `v-else`. It used to be the fallthrough,
               which meant any kind without a branch above was announced as
               a first sighting — a sentence that is not merely unhelpful
               but false, and false in the reassuring direction. -->
          <!-- What the other machine did. All three describe something the
               person here did not do and would otherwise never learn — which
               is exactly the complaint the two-sided exchange answers. -->
          <template v-else-if="n.kind === 'device-pairing'">
            <div class="req-head">
              <span class="dev-name" v-truncate>
                {{ t('settings.p2p.pair.' + n.pairing, { device: n.deviceName || n.deviceId, minutes: n.minutes ?? '' }) }}
              </span>
            </div>
          </template>

          <template v-else-if="n.kind === 'device-first-seen'">
            <div class="req-head">
              <span class="dev-name" v-truncate>
                {{ t('settings.p2p.trust.first-seen', { device: n.deviceId }) }}
              </span>
              <span v-if="n.own" class="dev-tag" v-truncate>
                {{ t('settings.p2p.trust.first-seen-own') }}
              </span>
            </div>
            <p class="req-what">
              <code>{{ n.fingerprint }}</code>
            </p>
            <p v-if="n.own" class="hint">{{ t('settings.p2p.trust.first-seen-own-body') }}</p>
            <div class="req-acts">
              <button class="btn ghost small" :disabled="!!pending || !linkReady" @click="dismissNotice(n)" :title="linkWaitReason || undefined">
                {{ t('settings.p2p.trust.notice-ack') }}
              </button>
            </div>
          </template>

          <!-- A kind this build has no branch for. Showing it raw is ugly
               and deliberate: the alternatives are to render nothing, which
               hides a security notice the backend thought worth recording,
               or to borrow another branch's wording, which is how this
               panel came to announce member changes as first sightings. -->
          <template v-else>
            <div class="req-head">
              <span class="dev-name danger-text" v-truncate>
                {{ t('settings.p2p.trust.unknown-notice', { kind: n.kind }) }}
              </span>
            </div>
            <p class="req-what"><code>{{ n.deviceId }}</code></p>
          </template>
        </div>
      </div>
    </section>

    <!-- Soft gate: nothing here is blocked while unverified, so this is a
         notice with a way to act on it, not a wall. -->
    <div v-if="signedIn && verifyPending" class="verify">
      <p class="hint">{{ t('settings.p2p.account.verify-sent', { email: status?.accountEmail }) }}</p>
      <!-- The question somebody actually has after clicking the link and
           finding this sentence still here. Asking is cheap and the answer
           arrives on its own within half a minute anyway, so this is
           impatience rather than repair — but staring at a stale sentence
           is exactly what makes people think the click failed. -->
      <button
        class="btn ghost small"
        :disabled="checking || resending || !linkReady"
        :title="linkWaitReason || undefined"
        @click="checkVerification"
      >
        {{ t('settings.p2p.account.verify-check') }}
      </button>
      <button
        class="btn ghost small"
        :disabled="resending || !linkReady"
        :title="linkWaitReason || undefined"
        @click="resendVerification"
      >
        {{ t('settings.p2p.account.verify-resend') }}
      </button>
    </div>
    <p v-if="checkedStillPending" class="hint">
      {{ t('settings.p2p.account.verify-still-pending') }}
    </p>
    <p v-if="resent" class="hint">{{ t('settings.p2p.account.verify-resent') }}</p>

    <!-- Your network: the same card/kv/hint language as the account block
         above, one more section of the same panel. The box keeps its height
         whether it is waiting, empty or full, so the modal does not jump
         under the pointer when the first snapshot lands. -->
    <section v-if="signedIn" class="net">
      <div class="net-head">
        <h2 class="net-title">{{ t('settings.p2p.network.title') }}</h2>
        <!-- Being paired is identity, not permission: what a device may
             reach is decided by the rules, which live in another window.
             The pill said "Trusted" and people read it as "may drive this
             machine", which is one window away from true. -->
        <button class="dev-review net-rules" @click="emit('open-rules')">
          {{ t('settings.p2p.network.who-can-command') }}
        </button>
      </div>

      <!-- The switch and what it is doing, in one row. The state text is
           the link's own answer, not a guess: paused says the user did
           this, every other value says what the connection is actually
           doing, and `detail` carries the reason when there is one. A
           connection surface that rounded any of that off would be the one
           place in the app lying about the thing it exists to report. -->
      <div class="card link-card">
        <div class="link-row">
          <span class="dot" :class="paused ? 'idle' : dotClass"></span>
          <!-- The same words the footer and the Settings card use. Three
               surfaces on one screen saying three things about one fact is
               how "unauthorized" came to read as amber here and red there. -->
          <span class="link-state">
            {{ paused ? t('settings.p2p.link.paused') : t('settings.p2p.state-' + state) }}
          </span>
          <button class="btn ghost small link-btn" :disabled="!!pending" @click="togglePaused">
            {{ paused ? t('settings.p2p.link.resume') : t('settings.p2p.link.pause') }}
          </button>
        </div>
        <p v-if="paused" class="hint">{{ t('settings.p2p.link.paused-body') }}</p>
        <p v-else-if="status?.detail" class="hint">{{ status.detail }}</p>
        <!-- The address, and which machine this is by name. The device id
             and its fingerprint live on the account page: repeating identity
             here made this card look like a second account panel. -->
        <dl class="kv link-kv">
          <dt>{{ t('settings.p2p.link.server') }}</dt>
          <dd><code>{{ status?.serverUrl }}</code></dd>
        </dl>
        <dl v-if="localDeviceName" class="kv link-kv">
          <dt>{{ t('settings.p2p.device-id') }}</dt>
          <dd><code>{{ localDeviceName }}</code></dd>
        </dl>
      </div>

      <!-- The link has lost trust state it once had. It sits between the
           connection and the directory because that is what it is about:
           the list below cannot be trusted while this is unresolved. There
           is a way out, and it is one click behind a warning: "start over"
           is what an attacker who deleted that state is waiting for, so it
           must never happen by itself — but the only alternative on a
           machine that hits this was Keychain Access, which is the same
           reset performed with less information and leaves the two halves
           disagreeing. Loud and deliberate beats undiscoverable. -->
      <!-- There was a card here saying "no rules yet on this device —
           nothing from your other machines can reach this one until you
           write at least one rule". It was removed because that is not
           true, and it named the one audience for whom it is least true.
           Do not add it back in that form.

           Your own machines never reach the policy at all: a sender this
           device has paired with lands in RING_SELF, and RING_SELF skips
           the policy check outright (server_link `refused = ... trust_ring
           != RING_SELF and not pane_policy.is_allowed(...)`). A sender it
           has *not* paired with is refused earlier still, by
           `_authenticate_sender`, as NOT_PAIRED. Neither path reaches the
           state the card described.

           What the policy actually governs is devices belonging to *other
           people's* accounts. A card about an empty policy would have to
           say that, and would have to be worth interrupting somebody for.
           The backend still reports `policyEmpty`; it is a true fact with
           no honest use here yet. -->
      <div v-if="trustJournalProblem" class="card journal-card">
        <p class="req-what">{{ t('settings.p2p.trust.journal-problem') }}</p>
        <p class="hint">{{ trustJournalProblem }}</p>
      </div>
      <div v-if="trustLocked" class="card locked-card">
        <h2 class="net-title">{{ t('settings.p2p.trust.locked-title') }}</h2>
        <p v-if="trustFull" class="req-what">{{ t('settings.p2p.trust.full-body') }}</p>
        <template v-else>
          <p v-if="trustDamaged" class="req-what">{{ t('settings.p2p.trust.damaged-body') }}</p>
          <p v-else class="req-what">{{ t('settings.p2p.trust.locked-body') }}</p>
          <p class="hint">{{ trustLocked }}</p>
          <p v-if="trustLockedTransient" class="hint locked-warn">
            {{ t('settings.p2p.trust.locked-retrying') }}
          </p>
          <p v-else-if="rebuildDone" class="hint ok-text">
            {{ t('settings.p2p.trust.rebuild-done') }}
          </p>
          <template v-else-if="rebuildArmed">
            <p class="hint locked-warn">
              {{ t(trustDamaged ? 'settings.p2p.trust.damaged-rebuild-warn' : 'settings.p2p.trust.rebuild-warn') }}
            </p>
            <div class="locked-acts">
              <button
                class="dev-review locked-go"
                :disabled="!!pending"
                @click="rebuildTrust()"
              >
                {{ t('settings.p2p.trust.rebuild-confirm') }}
              </button>
              <button class="dev-review" :disabled="!!pending" @click="rebuildArmed = false">
                {{ t('settings.p2p.trust.rebuild-cancel') }}
              </button>
            </div>
          </template>
          <div v-else class="locked-acts">
            <button
              class="dev-review"
              :title="t('settings.p2p.trust.rebuild-title')"
              @click="rebuildArmed = true"
            >
              {{ t('settings.p2p.trust.rebuild') }}
            </button>
          </div>
        </template>
      </div>
    </section>
  </div>
</template>

<style scoped>
/* The folded "needs you" region, as one line (c-1). */
.needs-bar {
  display: flex; align-items: center; gap: 10px; margin: 12px 0 4px;
  padding: 9px 14px; font-size: 12.5px; color: var(--text-primary);
  border: 1px solid color-mix(in srgb, var(--accent-fg) 40%, transparent);
  border-radius: var(--radius-md, 8px); background: var(--accent-subtle);
}
.needs-bar .needs-dot { flex: none; margin: 0; background: var(--accent-fg); }
.needs-text { flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.needs-text b { color: var(--text-bright); font-weight: 600; }
.needs-first { margin-left: 10px; }
.needs-bar .btn { flex: none; }
/* Three equal tiles under the questions: a number, then what it counts. */
.ov-tiles { display: flex; gap: 6px; margin: 14px 0 4px; }
.ov-tile {
  flex: 1; min-width: 0; padding: 4px 8px;
  border: 1px solid var(--border-default); border-radius: var(--radius-sm);
  background: var(--bg-base); color: var(--text-secondary); font-size: 11.5px;
}
.ov-tile b { display: block; font-size: 15px; font-weight: 600; color: var(--text-bright); }
.ov-full { color: var(--attention-fg); }
</style>
