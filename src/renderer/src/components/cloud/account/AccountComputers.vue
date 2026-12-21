<script setup lang="ts">
// The computers page of the signed-in account window: every machine on the
// account with its CLI panes (tiles, search, folds, sections), the pairing
// buttons on each row, and the blocked list.
//
// How the list is drawn lives here; what its buttons do does not. Pairing,
// unpairing and unblocking report up to AccountModal, which asks for the
// confirmation and owns the error line. The search text and the tile filter
// are the parent's too, so switching pages and coming back keeps them.
import { computed, ref, toRefs } from 'vue'
import { useI18n } from 'vue-i18n'
import { vTruncate } from '@navide/plugin-ui/foundation'
import { relativeTime } from '../../../lib/relativeTime'
import PaneGitChip from '../../PaneGitChip.vue'
import { dockWindowLabelKey } from '../../../lib/dockWindow'
import {
  GROUP_ORDER,
  badgeOf,
  deviceLabel,
  groupsFor,
  paneGroupOf,
  type PaneGroup,
  type PaneGroupKey,
} from './paneGroups'
import LimitNotice from './LimitNotice.vue'
import type { BlockedEntry, DeviceLimits, NetworkDevice, NetworkPane, NetworkSnapshot, PendingDevice } from './types'

const props = defineProps<{
  signedIn: boolean
  network: NetworkSnapshot | null
  networkUnavailable: boolean
  readFailed: boolean
  devices: NetworkDevice[]
  trustPending: PendingDevice[]
  blocked: BlockedEntry[]
  pending: string
  deciding: string
  linkReady: boolean
  linkWaitReason: string
  /** Whether this account can sign another machine out from here. */
  canRemoveComputer: boolean
  /** The server's caps; the heading shows this account's own computers against it. */
  limits?: DeviceLimits | null
}>()

const emit = defineEmits<{
  (e: 'start-pairing', device: NetworkDevice): void
  (e: 'review-pending'): void
  (e: 'unpair-device', deviceId: string): void
  (e: 'unblock', entry: BlockedEntry): void
  (e: 'open-rules'): void
  (e: 'remove-computer', device: NetworkDevice): void
}>()

/** Which section the tiles have narrowed the list to; '' is all three. */
const paneFilter = defineModel<PaneGroupKey | ''>('paneFilter', { default: '' })
const paneQuery = defineModel<string>('paneQuery', { default: '' })

const { t } = useI18n()
const { devices, network, trustPending } = toRefs(props)

const startPairing = (device: NetworkDevice): void => emit('start-pairing', device)
const reviewPending = (): void => emit('review-pending')
const unpairDevice = (deviceId: string): void => emit('unpair-device', deviceId)
const unblock = (entry: BlockedEntry): void => emit('unblock', entry)

/** Whether the card below is currently asking about this device. */
function hasPendingRow(device: NetworkDevice): boolean {
  return trustPending.value.some((row) => row.deviceId === device.deviceId)
}

function statusLabel(value: string): string {
  const key = `paneStatus.${badgeOf(value)}`
  // A machine running a build newer than this one can send a word we have no
  // label for. Showing the raw word is better than showing the key, and far
  // better than hiding the pane.
  const label = t(key)
  return label === key ? value : label
}

function paneCountLabel(count: number): string {
  if (count === 0) return t('settings.p2p.network.panes-none')
  if (count === 1) return t('settings.p2p.network.panes-one')
  return t('settings.p2p.network.panes', { count })
}

/**
 * The second line of a device row.
 *
 * A machine that is not there has no current panes to report, so the two cases
 * say different things: offline rows answer "when was it last here", online
 * rows "what is it running".
 */
function deviceMeta(device: NetworkDevice): string {
  if (device.isLocal || device.online) return paneCountLabel(device.paneCount)
  const seen = lastSeenLabel(device.lastSeenAt)
  if (isStale(device)) return t('account.stale.last-seen', { ago: seen })
  const off = t('settings.p2p.network.device-offline')
  return seen ? `${off} · ${seen}` : off
}

/** Offline this long and a computer is marked as long gone (Q8). */
const STALE_AFTER_MS = 30 * 24 * 60 * 60 * 1000

/** Not here for over 30 days. Never this machine, never one that is online,
 *  and never one whose last visit is unknown: nothing says it is old. */
function isStale(device: NetworkDevice): boolean {
  if (device.isLocal || device.online) return false
  const at = device.lastSeenAt ? Date.parse(device.lastSeenAt) : Number.NaN
  return Number.isFinite(at) && Date.now() - at > STALE_AFTER_MS
}

/** "8 minutes ago", in the window's language — the row printed the ISO string
 *  the server sent, which is not an answer to "when". */
function lastSeenLabel(iso: string | undefined): string {
  const at = iso ? Date.parse(iso) : Number.NaN
  if (!Number.isFinite(at)) return t('settings.p2p.network.last-seen-unknown')
  const { unit, count } = relativeTime(at, Date.now())
  // `count` is both the placeholder and the plural choice — vue-i18n reads it
  // as the number to select on — so this call was already right and only the
  // message was wrong: English said "38 minute(s) ago", a form written to avoid
  // choosing that nobody says out loud. It now carries both cases. Chinese
  // declines nothing and supplies one, which is what gets picked when there is
  // only one.
  return t(`time.ago-${unit}`, { count })
}

/** The exact moment, on hover. "8 minutes ago" is the right answer to read and
 *  the wrong one to compare against a log. */
function deviceMetaTitle(device: NetworkDevice): string {
  if (device.isLocal || device.online) return ''
  const at = device.lastSeenAt ? Date.parse(device.lastSeenAt) : Number.NaN
  return Number.isFinite(at) ? new Date(at).toLocaleString() : ''
}

/** The counts on the three tiles: every device, because the tiles sit above the
 *  device list and a number that only counted one machine would be a lie on a
 *  paired account. */
const paneTotals = computed<Record<PaneGroupKey, number>>(() => {
  const totals: Record<PaneGroupKey, number> = { running: 0, idle: 0, 'not-opened': 0 }
  for (const device of devices.value) {
    for (const pane of device.panes) totals[paneGroupOf(pane, device)] += 1
  }
  return totals
})

const paneTotal = computed(() => {
  const totals = paneTotals.value
  return totals.running + totals.idle + totals['not-opened']
})


function toggleFilter(key: PaneGroupKey): void {
  paneFilter.value = paneFilter.value === key ? '' : key
}

/**
 * Searching abandons the sections on purpose.
 *
 * A hit is meaningful across devices and across states, and once a row is out
 * of its section the section is no longer saying what state it is in — so these
 * rows carry the pill and the workspace back, the two things the grouped view
 * can leave out precisely because position says them.
 */
interface PaneHit {
  key: string
  pane: NetworkPane
  device: string
}

const paneHits = computed<PaneHit[]>(() => {
  const needle = paneQuery.value.trim().toLowerCase()
  if (!needle) return []
  const hits: PaneHit[] = []
  for (const device of devices.value) {
    const name = deviceLabel(device)
    const deviceMatches = name.toLowerCase().includes(needle)
    for (const pane of device.panes) {
      const hay = `${pane.title} ${pane.workspace} ${pane.agentKey}`.toLowerCase()
      if (deviceMatches || hay.includes(needle)) {
        hits.push({ key: `${device.deviceId}:${pane.sessionId || pane.paneId}`, pane, device: name })
      }
    }
  }
  return hits
})

const searching = computed(() => paneQuery.value.trim().length > 0)

/**
 * Folded sections, by key.
 *
 * Stored as explicit overrides rather than as "the set of folded things", so a
 * device that has not been touched still follows the default — and the defaults
 * are the whole point: the sixty-three panes that were never opened start
 * folded, and so does every machine that is not this one.
 */
const FOLD_STORE = 'navide.cloud.paneFolds'
const folds = ref<Record<string, boolean>>(readFolds())

function readFolds(): Record<string, boolean> {
  try {
    const raw = localStorage.getItem(FOLD_STORE)
    const parsed = raw ? JSON.parse(raw) : null
    return parsed && typeof parsed === 'object' ? (parsed as Record<string, boolean>) : {}
  } catch {
    // A blocked or corrupt store is not a reason to render nothing; the
    // defaults below are perfectly usable on their own.
    return {}
  }
}

function writeFolds(): void {
  try {
    localStorage.setItem(FOLD_STORE, JSON.stringify(folds.value))
  } catch {
    /* the fold still applies for this session */
  }
}

function deviceFoldKey(device: NetworkDevice): string {
  return `dev:${device.deviceId}`
}

function groupFoldKey(device: NetworkDevice, group: PaneGroupKey): string {
  return `${device.deviceId}:${group}`
}

function folded(key: string, fallback: boolean): boolean {
  const set = folds.value[key]
  return set === undefined ? fallback : set
}

function toggleFold(key: string, fallback: boolean): void {
  folds.value = { ...folds.value, [key]: !folded(key, fallback) }
  writeFolds()
}

/** This machine is what the user came to look at; the others start closed. */
function deviceFolded(device: NetworkDevice): boolean {
  return folded(deviceFoldKey(device), !device.isLocal)
}

/** Panes that were restored but never opened are history, not work in progress.
 *  Shown by default they were 85% of the list. */
function groupFolded(device: NetworkDevice, group: PaneGroupKey): boolean {
  return folded(groupFoldKey(device, group), group === 'not-opened')
}

/** Sections left after the tiles have had their say. */
function visibleGroups(device: NetworkDevice): PaneGroup[] {
  const groups = groupsFor(device)
  return paneFilter.value ? groups.filter((group) => group.key === paneFilter.value) : groups
}

/** "started 12 minutes ago" — the only new fact on a pane row, and the reason
 *  the workspace column could be given up without the row losing information. */
function startedLabel(pane: NetworkPane): string {
  const at = pane.startedAt ? Date.parse(pane.startedAt) : Number.NaN
  if (!Number.isFinite(at)) return ''
  const { unit, count } = relativeTime(at, Date.now())
  return t(`time.ago-${unit}`, { count })
}

function startedTitle(pane: NetworkPane): string {
  const at = pane.startedAt ? Date.parse(pane.startedAt) : Number.NaN
  if (!Number.isFinite(at)) return ''
  return t('settings.p2p.network.started-at', { at: new Date(at).toLocaleString() })
}

/** How a person recognises a blocked row: the name if the directory ever knew
 *  one, else whichever id the block was written against. */
function blockedLabel(entry: BlockedEntry): string {
  return entry.deviceName || entry.deviceId || entry.memberId
}
/** The common case for a new account, and the one a blank box would fail. */
const hasStale = computed(() => devices.value.some(isStale))
const soloDevice = computed(() => devices.value.length === 1 && devices.value[0].isLocal)
/** The link is down, so what is on screen is the last thing the server said. */
const networkStale = computed(
  () => network.value !== null && network.value.state !== 'connected'
)
</script>

<template>
  <div class="acct-page">
    <h1 class="page-title">
      {{ t('account.nav.computers') }}
      <span v-if="limits?.devices" class="page-cap" data-page-cap>{{ t('account.limits.mine-computers', { ...limits.devices }) }}</span>
    </h1>
    <LimitNotice
      v-if="limits?.devices && limits.devices.used >= limits.devices.max"
      kind="computers"
      :pair="limits.devices"
      where="page"
    />
    <section v-if="signedIn" class="net">
      <!-- Search beside the rules link, above the tiles: the two things a
           person does to this list before reading it. -->
      <div class="cmp-bar">
        <div v-if="network && paneTotal" class="pane-search">
          <input
            v-model="paneQuery"
            type="search"
            class="pane-search-input"
            :placeholder="t('settings.p2p.network.search-placeholder')"
            :aria-label="t('settings.p2p.network.search-placeholder')"
          />
        </div>
        <!-- Being paired is identity, not permission: what a device may
             reach is decided by the rules, which live in another window. -->
        <button class="dev-review net-rules" @click="emit('open-rules')">
          {{ t('settings.p2p.network.who-can-command') }}
        </button>
      </div>

      <!-- Under the search, outside the list: three numbers before the
           first row, because "is anything running" was the question the
           list was being scrolled to answer. They are also the filter: a
           fourth row of chips saying the same three words would be the
           repetition this redesign exists to remove. -->
      <div v-if="network && paneTotal" class="pane-tiles">
        <button
          v-for="key in GROUP_ORDER"
          :key="key"
          type="button"
          class="pane-tile"
          :class="[`tile-${key}`, { on: paneFilter === key }]"
          :aria-pressed="paneFilter === key"
          @click="toggleFilter(key)"
        >
          <span class="tile-n">{{ paneTotals[key] }}</span>
          <span class="tile-l">
            <span class="dot" :class="key === 'running' ? 'ok' : 'idle'"></span>
            {{ t(`settings.p2p.network.group-${key}`) }}
          </span>
        </button>
      </div>

      <div class="card net-card">
        <p v-if="networkUnavailable" class="hint net-note">
          {{ t('settings.p2p.network.unavailable') }}
        </p>
        <p v-else-if="!network" class="hint net-note">
          {{ t('settings.p2p.network.loading') }}
        </p>
        <template v-else>
          <!-- Searching drops the sections: a hit means something across
               every machine and every state, and a section that has been
               filtered down to one row is no longer grouping anything. -->
          <template v-if="searching">
            <ul v-if="paneHits.length" class="panes flat">
              <li v-for="hit in paneHits" :key="hit.key" class="pane">
                <span class="pane-agent">{{ hit.pane.agentKey || '—' }}</span>
                <span class="pane-name" v-truncate>{{ hit.pane.title }}</span>
                <span v-if="dockWindowLabelKey(hit.pane.surface)" class="pane-window">{{ t(dockWindowLabelKey(hit.pane.surface)!) }}</span>
                <span class="pane-ws" v-truncate>{{ hit.device }} · {{ hit.pane.workspace }}</span>
                <!-- The pill comes back here and only here: out of its
                     section, the row has nothing else saying what state it
                     is in. -->
                <span class="pane-pill" :class="'st-' + badgeOf(hit.pane.status)">
                  {{ statusLabel(hit.pane.status) }}
                </span>
              </li>
            </ul>
            <p v-else class="hint net-note">{{ t('settings.p2p.network.no-match') }}</p>
          </template>

          <!-- No inner ceiling: the page itself scrolls, so a long roster
               scrolls with it instead of in a box of its own. -->
          <div v-else class="pane-roster">
          <div v-for="device in devices" :key="device.deviceId" class="dev">
            <div class="dev-head">
              <!-- The whole machine folds. On a paired account the other
                   machines' rosters are context, not the thing you opened
                   this for, so they start closed. -->
              <button
                type="button"
                class="dev-fold"
                :aria-expanded="!deviceFolded(device)"
                :title="t(deviceFolded(device) ? 'settings.p2p.network.expand' : 'settings.p2p.network.collapse')"
                @click="toggleFold(deviceFoldKey(device), !device.isLocal)"
              >
                {{ deviceFolded(device) ? '▸' : '▾' }}
              </button>
              <span
                class="dot"
                :class="device.online ? 'ok' : 'idle'"
                :title="t(device.online ? 'settings.p2p.network.device-online' : 'settings.p2p.network.device-offline')"
              ></span>
              <!-- The one thing on this row a person is looking for, so it
                   is the last thing to give up space; its pills follow it,
                   and the muted facts take the right. It used to share a
                   line with five other elements and was clipped to "M…"
                   while a two-line sentence about being offline sat beside
                   it. -->
              <span class="dev-name" v-truncate="device.deviceName || device.deviceId">{{ deviceLabel(device) }}</span>
              <span v-if="device.isLocal" class="dev-tag ts-local" v-truncate>
                {{ t('settings.p2p.network.this-device') }}
              </span>
              <!-- Without this the list said nothing about trust, so a
                   device you had never vouched for looked exactly like one
                   you had — while the card above was asking you to confirm
                   it. Two surfaces, one device, opposite stories. -->
              <!-- Presence moved to the line below. It is a fact that
                   changes on its own; trust is a decision somebody made,
                   and only the second one belongs beside the name. -->
              <span v-if="isStale(device)" class="dev-tag ts-stale" data-stale-tag v-truncate>
                {{ t('account.stale.tag') }}
              </span>
              <!-- A long-gone row says so instead of "not paired"; any other
                   trust state (paired, blocked) is still shown beside it. -->
              <span
                v-if="!device.isLocal && device.trustState && !(isStale(device) && device.trustState === 'pending')"
                class="dev-tag"
                v-truncate
                :class="'ts-' + device.trustState"
              >
                {{ t('settings.p2p.trust.state-' + device.trustState) }}
              </span>
              <!-- Where the machine is, or what it is running. Beside the
                   name rather than under it: a second line turned every row
                   into two, which is a lot of height for the secondary
                   half of the sentence. -->
              <span class="dev-meta" v-truncate :title="deviceMetaTitle(device)">
                {{ deviceMeta(device) }}
              </span>
              <!-- Asking, not granting. This used to pair the other
                   machine outright once you had typed four characters of
                   its fingerprint — one side deciding, the other finding
                   out when something started running on it. Now it puts a
                   card on both screens and nothing is written until two
                   people have compared the same six digits. -->
              <button
                v-if="device.canTrust"
                class="dev-review"
                :disabled="!!pending || !linkReady"
                :title="linkWaitReason || t('settings.p2p.pair.start-title')"
                @click="startPairing(device)"
              >
                {{ t('settings.p2p.pair.start') }}
              </button>
              <!-- It has knocked and the card above is asking about it, so
                   this points there rather than asking a second time. -->
              <!-- Only when that device is actually on the card below.
                   Otherwise it scrolled to a section that was not there and
                   nothing happened, which reads as a broken button. -->
              <button
                v-else-if="!device.isLocal && device.online && hasPendingRow(device)"
                class="dev-review"
                @click="reviewPending()"
              >
                {{ t('settings.p2p.trust.review') }}
              </button>
              <!-- Not on this machine's own row: there is no pairing with
                   yourself to undo, and the button would read as one.
                   Last, and quiet: on a row that is already settled this is
                   the one thing you are least likely to have come for. -->
              <!-- Kept on an offline row, unlike everything else: it is
                   the one act that does not need the other machine, and a
                   device you want rid of is often one that is not there. -->
              <button
                v-if="!device.isLocal && device.trustState === 'trusted'"
                class="dev-review dev-undo"
                :disabled="!!pending || !linkReady"
                :title="linkWaitReason || t('settings.p2p.trust.unpair-title')"
                @click="unpairDevice(device.deviceId)"
              >
                {{ t('settings.p2p.trust.unpair') }}
              </button>
              <!-- Signs that machine out of the account for good, so it is
                   red and separate from unpairing. Offered only where the
                   account can carry it out: a button that always failed would
                   read as a bug. -->
              <button
                v-if="canRemoveComputer && !device.isLocal"
                class="dev-review dev-remove"
                :disabled="!!pending || !linkReady"
                :title="linkWaitReason || undefined"
                @click="emit('remove-computer', device)"
              >
                {{ t('account.remove.row') }}
              </button>
            </div>
            <!-- A machine reached through an organization says whose it
                 is, so a paired one never reads as one of your own. On its
                 own line: beside the name it took the name's room. -->
            <p v-if="!device.isLocal && device.org" class="dev-org">
              <span class="dev-tag org-tag" data-org-tag v-truncate>
                {{ t(device.org.sameOrg ? 'settings.cloud.org.same-org-tag' : 'settings.cloud.org.from-org', { org: device.org.orgName }) }}<template
                  v-if="device.org.ownerName"> · {{ t('settings.cloud.org.owner', { name: device.org.ownerName }) }}</template>
              </span>
            </p>
            <template v-if="!deviceFolded(device)">
              <!-- One block per state, each foldable. The pane rows below
                   carry no status pill: the section they are in is the
                   status, and saying it again on every row is how the old
                   list spent a fifth of its width repeating itself. -->
              <div
                v-for="group in visibleGroups(device)"
                :key="group.key"
                class="pane-group"
              >
                <button
                  type="button"
                  class="grp-head"
                  :class="`grp-${group.key}`"
                  :aria-expanded="!groupFolded(device, group.key)"
                  @click="toggleFold(groupFoldKey(device, group.key), group.key === 'not-opened')"
                >
                  <span class="grp-caret">{{ groupFolded(device, group.key) ? '▸' : '▾' }}</span>
                  <span class="dot" :class="group.key === 'running' ? 'ok' : 'idle'"></span>
                  <span class="grp-name">{{ t(`settings.p2p.network.group-${group.key}`) }}</span>
                  <span class="grp-count">{{ group.count }}</span>
                </button>
                <ul v-if="!groupFolded(device, group.key)" class="panes">
                  <template v-for="row in group.rows" :key="row.key">
                    <!-- Not a third fold, a caption on the boundary: the
                         workspace used to be a column repeated on all
                         seventy-four rows. -->
                    <li v-if="!row.pane" class="pane-wsrule">{{ row.divider }}</li>
                    <li v-else class="pane">
                      <span class="pane-agent">{{ row.pane.agentKey || '—' }}</span>
                      <!-- `title` because the longest name is the one
                           carrying the most information, and it was the one
                           being clipped. -->
                      <span class="pane-name" v-truncate>{{ row.pane.title }}</span>
                      <!-- An embedded AI panel says which window it lives in. -->
                      <span v-if="dockWindowLabelKey(row.pane.surface)" class="pane-window">{{ t(dockWindowLabelKey(row.pane.surface)!) }}</span>
                      <PaneGitChip v-if="device.isLocal && row.pane.git" :git="row.pane.git" />
                      <span class="pane-time" :title="startedTitle(row.pane)">
                        {{ startedLabel(row.pane) }}
                      </span>
                    </li>
                  </template>
                </ul>
              </div>
              <p v-if="!device.panes.length" class="hint net-note">
                {{ t('settings.p2p.network.no-panes') }}
              </p>
            </template>
          </div>
          </div>
        </template>
      </div>
      <!-- One machine is not an error state, and it is what every new
           account looks like — so it gets the way forward, not a blank box. -->
      <!-- One machine is not an error, it is what every new account looks
           like — and "nobody else is here" is not an answer to "how do I
           get somebody else here". -->
      <!-- Points at the remove button, so it shows only where that button does. -->
      <p v-if="hasStale && canRemoveComputer" class="hint" data-stale-note>{{ t('account.stale.note') }}</p>
      <div v-if="soloDevice" class="solo-guide">
        <p class="hint">{{ t('settings.p2p.network.solo') }}</p>
        <p class="solo-title">{{ t('settings.p2p.first-pair-title') }}</p>
        <ol class="solo-steps">
          <li>{{ t('settings.p2p.first-pair-1') }}</li>
          <li>{{ t('settings.p2p.first-pair-2') }}</li>
          <li>{{ t('settings.p2p.first-pair-3') }}</li>
        </ol>
      </div>
      <!-- Two different reasons for the same picture, and naming the wrong
           one is worse than naming none: this said "the link is down" on a
           screen whose connection card was green, because the snapshot had
           failed to load while the socket was fine. -->
      <p v-if="readFailed" class="hint">{{ t('settings.p2p.network.not-current') }}</p>
      <p v-else-if="networkStale" class="hint">{{ t('settings.p2p.network.link-offline') }}</p>
    </section>

    <!-- Only when something is blocked: an empty list here would read as a
         feature the user has to configure, and it is the opposite — the
         absence of a block is the normal state. -->
    <section v-if="signedIn && blocked.length" class="net">
      <h2 class="net-title">{{ t('settings.p2p.trust.blocked-title') }}</h2>
      <div class="card net-card">
        <div v-for="entry in blocked" :key="entry.deviceId || entry.memberId" class="req">
          <div class="req-head">
            <span class="dev-name" v-truncate>{{ blockedLabel(entry) }}</span>
            <span v-if="entry.reason" class="dev-count">{{ entry.reason }}</span>
          </div>
          <div class="req-acts">
            <button class="btn ghost small" :disabled="!!deciding || !linkReady" @click="unblock(entry)" :title="linkWaitReason || undefined">
              {{ t('settings.p2p.trust.unblock') }}
            </button>
          </div>
        </div>
      </div>
      <p class="hint">{{ t('settings.p2p.trust.blocked-hint') }}</p>
    </section>
  </div>
</template>

<style scoped>
.cmp-bar { display: flex; align-items: center; gap: 8px; margin: 10px 0 8px; }
.cmp-bar .pane-search { flex: 1; min-width: 0; margin-bottom: 0; }
.cmp-bar .net-rules { margin-left: auto; }
/* Destructive and permanent, unlike unpairing beside it: red at rest. */
/* Doubled class so the red wins over the window-wide .acct-modal .dev-review. */
.dev-review.dev-remove { color: var(--danger-fg); }
.dev-review.dev-remove:hover { color: var(--danger-fg); border-color: var(--danger-fg); }
</style>
