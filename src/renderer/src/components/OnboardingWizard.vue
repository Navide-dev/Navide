<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import type { useBackend } from '../composables/useBackend'
import { useOnboarding, type InstallFailure, type OnboardDep } from '../composables/useOnboarding'
import { manualPrerequisites, missingProviders, orderInstalls, type ManualPrerequisite } from '../lib/installPlan'
import { usePermissions, PERMISSION_KEYS } from '../composables/usePermissions'
import OnboardingStepCard from './OnboardingStepCard.vue'
import OnboardingPreview from './OnboardingPreview.vue'
import InstallTerminal from './InstallTerminal.vue'
import { useRunOwners } from '../composables/useRunOwners'
import { useSettings } from '../composables/useSettings'
import { AVAILABLE_UI_LOCALES, isBetaUiLocale } from '@navide/plugin-ui/foundation'

const props = defineProps<{ backend: ReturnType<typeof useBackend> }>()
const emit = defineEmits<{ (e: 'complete'): void; (e: 'close'): void }>()

const { t, locale } = useI18n()
const settings = useSettings()
function selectLanguage(event: Event): void {
  settings.setLanguage((event.target as HTMLSelectElement).value)
}

const ob = useOnboarding(props.backend)
const perms = usePermissions()

onMounted(() => {
  void ob.refresh()
  void perms.refresh()
  window.addEventListener('keydown', onKey)
})

// The wizard can be closed mid-install; its timers and a running command must
// not outlive it.
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKey)
  ob.dispose()
})

/** Install button label — carries the elapsed seconds of the running install. */
function installLabel(dep: OnboardDep): string {
  if (ob.installing.value !== dep.id) return t('onboard.install')
  const secs = ob.installElapsedSec.value
  return secs > 0 ? `${t('onboard.installing')} (${secs}s)` : t('onboard.installing')
}

// Re-detect during an install would race the refresh the install itself runs,
// and the loser's response overwrites the winner's status.
const detectBusy = computed(() => ob.loading.value || !!ob.installing.value || ob.runBusy.value)
/** A command is running in the install terminal: every other action waits. */
const busy = computed(() => !!ob.installing.value || ob.runBusy.value)

// ── Blockers ──────────────────────────────────────────────────────────────────
// The backend already reports each dep's prerequisites and their current state.
// The wizard used to drop that entirely, so `brew install python3` on a Mac
// without Homebrew failed in well under a second and said so only in the log
// pane — below the fold, and gone with the modal. That is what "I click Python
// and nothing happens" was.

/** Unmet prerequisites of `dep` that this app can install itself. */
function blockers(dep: OnboardDep): OnboardDep[] {
  return missingProviders(dep, ob.deps.value)
}

function listNames(names: string[]): string {
  return new Intl.ListFormat(locale.value, { style: 'long', type: 'conjunction' }).format(names)
}

/** Prerequisites the user has to install: the backend refuses Install until
 *  they are there, so the card offers a way to get them instead of the button.
 *  An installed CLI got here some other way and needs none of this. */
function manualBlockers(dep: OnboardDep): ManualPrerequisite[] {
  return dep.status === 'ok' ? [] : manualPrerequisites(dep, ob.deps.value)
}

/** The card whose Install ran last: shared prerequisites report only there. */
const installOwner = ref('')
/** Each card's install terminal sits under it, prerequisites included. */
const terminals = useRunOwners(ob.run, ob.runFallback, () => installOwner.value)

/**
 * The failure to show on `dep`'s card: its own, or a prerequisite's. Homebrew
 * and Node have no card of their own in the wizard, so a link of the chain
 * that failed has to be reported on the card whose Install ran it, and only
 * there: another card sharing that link has not been installed at all.
 */
function failureFor(dep: OnboardDep): { dep: OnboardDep; failure: InstallFailure } | null {
  const own = ob.installErrors.value[dep.id]
  if (own) return { dep, failure: own }
  if (dep.id !== installOwner.value) return null
  for (const link of orderInstalls([dep], ob.deps.value)) {
    const failure = ob.installErrors.value[link.id]
    if (failure) return { dep: link, failure }
  }
  return null
}

/** What the card must say after a click failed. */
function cardError(card: OnboardDep): string {
  const failed = failureFor(card)
  const dep = failed?.dep ?? card
  const failure = failed?.failure
  if (failure?.ranButUndetected) {
    // "Not detected" would be wrong when something WAS found and it is just too
    // old: `brew install python3` succeeds while /usr/bin/python3 (3.9) still
    // wins the PATH, and the card has to name that, not claim an empty result.
    // Python gets the two concrete repairs; they would mislead on any other dep.
    const outdatedKey =
      dep.id === 'python' ? 'onboard.installed-still-outdated-python' : 'onboard.installed-still-outdated'
    return dep.status === 'outdated'
      ? t(outdatedKey, { label: dep.label, version: dep.version })
      : t('onboard.installed-not-detected', { label: dep.label })
  }
  if (failure) {
    // Always leave a way forward: the exact command can be run by hand in a
    // terminal, which is the only escape when the in-app install keeps failing.
    const head = t('onboard.install-failed', { reason: failure.message })
    return failure.command ? `${head}\n\n${t('onboard.run-by-hand', { cmd: failure.command })}` : head
  }
  return ''
}

/** The card's error. An open card leaves out a failed exit the install
 *  terminal under it already shows with its last output lines; collapsed, the
 *  error still flags the card. */
function cardErrorShown(card: OnboardDep): string {
  const repeated = activeKey.value === card.id && terminals.hasTerminal(card.id) && failureFor(card)?.failure.exited
  return repeated ? '' : cardError(card)
}

/** A prerequisite this app can install joins the chain the Install button runs,
 *  so it is announced up front: a fresh machine has failed at nothing yet. */
function cardNotice(card: OnboardDep): string {
  if (card.status === 'ok' || failureFor(card) || manualBlockers(card).length) return ''
  const names = orderInstalls([card], ob.deps.value).filter((p) => p.id !== card.id).map((p) => p.label)
  return names.length ? t('onboard.installs-first', { names: listNames(names) }) : ''
}

function blockedNames(card: OnboardDep): string {
  return listNames(manualBlockers(card).map((m) => m.name))
}

/** One it cannot install (Node on Linux has no install command) blocks the card. */
function cardBlock(card: OnboardDep): string {
  const names = blockedNames(card)
  return names ? t('onboard.blocked-by', { names, action: t('action.re-detect') }) : ''
}

/** Jump the accordion to the prerequisite's own card so it can be installed. */
function goToBlocker(dep: OnboardDep): void {
  const first = blockers(dep)[0]
  if (first) picked.value = first.id
}

// An install's output lands in one burst; without this the pane stays pinned
// to the first line and the actual error scrolls out of sight.
const logEl = ref<HTMLElement | null>(null)
watch(
  () => ob.logLines.value.length,
  async () => {
    await nextTick()
    if (logEl.value) logEl.value.scrollTop = logEl.value.scrollHeight
  },
)

// ── Steps ─────────────────────────────────────────────────────────────────────
// No environment step: the packaged app never runs Homebrew, Node, pnpm,
// Python or uv itself, and a CLI that needs one installs it as a prerequisite
// (installMissing below). CLI management still detects and installs them.
type StepId = 'agents' | 'permissions' | 'ready'

// The permission step only exists where the OS has permissions to grant.
const steps = computed<StepId[]>(() =>
  perms.supported.value
    ? ['agents', 'permissions', 'ready']
    : ['agents', 'ready'],
)
const stepIndex = ref(0)
const current = computed<StepId>(() => steps.value[Math.min(stepIndex.value, steps.value.length - 1)])
const isLast = computed(() => stepIndex.value >= steps.value.length - 1)
const progress = computed(() => ((stepIndex.value + 1) / steps.value.length) * 100)

function stepDone(id: StepId): boolean {
  // Analyzer lives in Settings now (see compute_gate) — a CLI completes this step.
  if (id === 'agents') return ob.hasAnyCli.value
  if (id === 'permissions') return perms.allGranted.value
  return ob.allRequiredReady.value
}

// ── Accordion ─────────────────────────────────────────────────────────────────
interface Card {
  key: string
  done: boolean
}

const cards = computed<Card[]>(() => {
  if (current.value === 'agents') {
    return ob.cliDeps.value.map((d) => ({ key: d.id, done: d.status === 'ok' }))
  }
  if (current.value === 'permissions') {
    return PERMISSION_KEYS.map((k) => ({ key: k, done: perms.isSettled(k) }))
  }
  return []
})

const picked = ref('')
watch(current, () => {
  picked.value = ''
  infoKey.value = ''
})

// Without an explicit pick, the first unfinished card is the open one. With
// every card finished none opens: falling back to the last card left it
// expanded with its install actions, reading as "this one is still missing".
const activeKey = computed(() => {
  if (picked.value && cards.value.some((c) => c.key === picked.value)) return picked.value
  return cards.value.find((c) => !c.done)?.key ?? ''
})

const infoKey = ref('')
function toggleInfo(key: string): void {
  infoKey.value = infoKey.value === key ? '' : key
}

// Clearing the pick hands the accordion back to "first unfinished card", which
// reads as a collapse. Needed now that finished cards expand too.
function togglePick(key: string): void {
  picked.value = picked.value === key ? '' : key
}

// ── Agent CLI sections ──────────────────────────────────────────────────────
// Detected CLIs come first, so what already works is visible without a
// scroll; the rest is a searchable grid of tiles. A CLI whose install terminal
// is still open stays in the grid, so its result stays where it was clicked.
/** Tiles shown before "Show all". */
const TILE_LIMIT = 8
const CLI_SECTIONS = ['detected', 'available'] as const
const cliQuery = ref('')
const showAllClis = ref(false)

const detectedClis = computed(() =>
  ob.cliDeps.value.filter((d) => d.status === 'ok' && !terminals.hasTerminal(d.id)))
const availableClis = computed(() =>
  ob.cliDeps.value.filter((d) => d.status !== 'ok' || terminals.hasTerminal(d.id)))
const matchingClis = computed(() => {
  const q = cliQuery.value.trim().toLowerCase()
  if (!q) return availableClis.value
  return availableClis.value.filter((d) =>
    [d.id, d.label, d.description].some((text) => text.toLowerCase().includes(q)))
})
/** A tile that is open or installing spans the grid's full width. */
function isWide(d: OnboardDep): boolean {
  return activeKey.value === d.id || terminals.hasTerminal(d.id)
}
const visibleClis = computed(() =>
  showAllClis.value || cliQuery.value.trim()
    ? matchingClis.value
    : matchingClis.value.filter((d, i) => i < TILE_LIMIT || isWide(d)))
const hiddenCliCount = computed(() => matchingClis.value.length - visibleClis.value.length)

/** "Claude Code (Anthropic)" → name "Claude Code", vendor "Anthropic". */
function splitLabel(label: string): { name: string; vendor: string } {
  const m = /^(.*?)\s*\(([^)]+)\)$/.exec(label)
  return m ? { name: m[1], vendor: m[2] } : { name: label, vendor: '' }
}

/** Two letters for a tile: the first letter and the next consonant. */
function badgeFor(label: string): string {
  const letters = splitLabel(label).name.replace(/[^A-Za-z0-9]/g, '')
  const next = letters.slice(1).split('').find((c) => !/[aeiou]/i.test(c)) ?? letters.charAt(1)
  return (letters.charAt(0) + next).toUpperCase()
}

/** Install straight from a collapsed tile: it opens, so the run shows under it. */
function installFromTile(d: OnboardDep): void {
  picked.value = d.id
  void installMissing([d])
}

// ── Permissions ───────────────────────────────────────────────────────────────
// Full Disk Access cannot be requested in-app; the user flips it in System
// Settings, so poll while the step is on screen to pick the change up.
watch(
  current,
  (id) => (id === 'permissions' ? perms.startPolling() : perms.stopPolling()),
  { immediate: true },
)

const PERM_PANES: Record<TccPermissionKey, string> = {
  automation: 'Privacy & Security › Automation',
  notifications: 'Notifications',
  folders: 'Privacy & Security › Files and Folders',
  fullDisk: 'Privacy & Security › Full Disk Access',
}
// Full Disk Access has no in-app request path — only System Settings.
const SETTINGS_ONLY: TccPermissionKey[] = ['fullDisk']

function requestPermission(key: TccPermissionKey): void {
  const payload =
    key === 'notifications'
      ? { title: t('onboard.notif-test-title'), body: t('onboard.notif-test-body') }
      : undefined
  void perms.request(key, payload)
}

// Open App is locked until a CLI is in, so "you're ready" would be false.
const readyLocked = computed(() => current.value === 'ready' && !ob.allRequiredReady.value)
const headKey = computed(() => (readyLocked.value ? 'onboard.head.ready-locked' : `onboard.head.${current.value}`))
const asideKey = computed(() => (readyLocked.value ? 'onboard.aside.ready-locked' : `onboard.aside.${current.value}`))

const activePermission = computed<TccPermissionKey | null>(() =>
  current.value === 'permissions' ? ((activeKey.value || null) as TccPermissionKey | null) : null,
)

// ── Footer ────────────────────────────────────────────────────────────────────
async function installMissing(deps: OnboardDep[]): Promise<void> {
  installOwner.value = deps[0]?.id ?? ''
  // The cards hold what was detected when the wizard opened: a tool installed
  // outside Navide since then (Node from nodejs.org) would be installed again.
  // Re-detect first, and plan from the fresh entries.
  await ob.refresh({ fresh: true })
  deps = deps.map((d) => ob.deps.value.find((x) => x.id === d.id) ?? d)
  // In list order, `brew install node` runs before Homebrew exists and exits
  // 127. orderInstalls pulls each prerequisite ahead of whatever needs it —
  // the helper existed already but nothing was calling it.
  for (const d of orderInstalls(deps, ob.deps.value)) {
    if (d.status === 'ok' || !d.can_install) continue
    // Resolves once the command has exited and a fresh re-detect has run.
    const result = await ob.install(d)
    // A failed, cancelled or blocked link blocks everything downstream of it.
    if (!result?.ok) break
    // Exit 0 but still undetected: continuing would run the next command
    // (which may need this one) against a machine that cannot see it — on a
    // fresh Mac every `brew install …` after Homebrew failed with exit 127.
    if (ob.deps.value.find((x) => x.id === d.id)?.status !== 'ok') break
  }
}

// Escape hatch: the wizard must never be a dead end. Skipping persists the
// complete flag so it doesn't re-block every launch — later gaps are covered
// in-app (missing-CLI badges in the spawn dropdown, the exit=127 install
// prompt), and Settings → General re-opens this wizard on demand.
function skipForNow(): void {
  void saveComplete().then((saved) => { if (saved) emit('close') })
}

// Enter moves on, Esc skips, as the footer buttons say. Keys typed into a
// field, a button or the install terminal (a sudo password) stay there.
function onKey(event: KeyboardEvent): void {
  if (event.defaultPrevented || event.isComposing || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
  if (event.key !== 'Enter' && event.key !== 'Escape') return
  const target = event.target as HTMLElement | null
  if (target?.closest('input, textarea, select, button, a, [contenteditable], .xterm')) return
  if (busy.value) return
  if (event.key === 'Escape') {
    event.preventDefault()
    skipForNow()
  } else if (!isLast.value) {
    event.preventDefault()
    stepIndex.value++
  } else if (ob.allRequiredReady.value) {
    event.preventDefault()
    finish()
  }
}

function finish(): void {
  void saveComplete().then((saved) => { if (saved) emit('complete') })
}

/** Why the complete flag could not be saved; '' while it has not failed. */
const completeError = ref('')

// Closing on a failed save would bring the wizard back next launch with no
// word why, so it stays open with the error and the same button retries.
async function saveComplete(): Promise<boolean> {
  completeError.value = ''
  let error = ''
  try {
    const resp = await props.backend.send<{ ok: boolean; error?: string }>(
      'onboarding.complete', { complete: true })
    if (resp.payload?.ok === false) error = resp.payload.error || 'unknown'
  } catch (e) {
    error = e instanceof Error ? e.message : String(e)
  }
  completeError.value = error ? t('onboard.complete-failed', { error }) : ''
  return !error
}
</script>

<template>
  <div class="ob-page">
    <header class="ob-top">
      <ol class="ob-steps">
        <li v-for="(s, i) in steps" :key="s" :class="{ active: current === s, done: stepDone(s) }">
          <button type="button" :aria-current="current === s ? 'step' : undefined" @click="stepIndex = i">
            <span class="ob-step-num" aria-hidden="true">{{ stepDone(s) && current !== s ? '✓' : i + 1 }}</span>
            {{ $t(`onboard.step.${s}`) }}
          </button>
          <span v-if="i < steps.length - 1" class="ob-chev" aria-hidden="true">›</span>
        </li>
        <li class="ob-step-count" aria-hidden="true">{{ stepIndex + 1 }} / {{ steps.length }}</li>
      </ol>
      <select class="ob-lang-btn" :value="settings.language.value" :aria-label="$t('settings.appearance.language')" @change="selectLanguage">
        <option v-for="code in AVAILABLE_UI_LOCALES" :key="code" :value="code">
          {{ $t(`settings.appearance.language-${code}`) }}{{ isBetaUiLocale(code) ? ` (${$t('settings.appearance.language-beta')})` : '' }}
        </option>
      </select>
      <div class="ob-progress"><span :style="{ width: `${progress}%` }" /></div>
    </header>

    <div class="ob-split">
      <!-- ── Left: guided cards ───────────────────────────────────────────── -->
      <main class="ob-main">
        <h1 class="ob-head">{{ $t(headKey) }}</h1>

        <!-- Agents -->
        <template v-if="current === 'agents'">
          <template v-for="sec in CLI_SECTIONS" :key="sec">
          <section
            v-if="sec === 'detected' ? detectedClis.length : availableClis.length"
            class="ob-cli-section"
            :class="`is-${sec}`"
          >
            <header class="ob-section-head">
              <span class="ob-section-title">
                {{ sec === 'detected'
                  ? $t('onboard.detected-title', { count: detectedClis.length })
                  : $t('onboard.available-title', { count: availableClis.length }) }}
              </span>
              <input
                v-if="sec === 'available'"
                v-model="cliQuery"
                type="search"
                class="ob-search"
                :placeholder="$t('onboard.search-placeholder')"
                :aria-label="$t('onboard.search-placeholder')"
              >
            </header>
            <div class="ob-cli-list" :class="{ 'ob-cli-grid': sec === 'available' }">
              <div
                v-for="d in sec === 'detected' ? detectedClis : visibleClis"
                :key="d.id"
                class="ob-cli-cell"
                :class="{ wide: sec === 'detected' || isWide(d) }"
              >
          <OnboardingStepCard
            compact
            :title="splitLabel(d.label).name"
            :subtitle="splitLabel(d.label).vendor"
            :badge="badgeFor(d.label)"
            :description="d.description"
            :meta="d.version"
            :done="d.status === 'ok'"
            :expanded="activeKey === d.id"
            :notice="cardNotice(d)"
            :warning="cardBlock(d)"
            :blocked-tag="blockedNames(d) && $t('onboard.needs-prereq', { names: blockedNames(d) })"
            :error="cardErrorShown(d)"
            @toggle="togglePick(d.id)"
          >
            <template v-if="d.status !== 'ok'" #inline>
              <button
                v-if="d.can_install && !manualBlockers(d).length"
                class="ob-btn ob-tile-btn"
                :disabled="busy"
                @click="installFromTile(d)"
              >
                {{ installLabel(d) }}
              </button>
              <a
                v-else-if="d.docs_url"
                class="ob-btn ob-tile-btn"
                :href="d.docs_url"
                target="_blank"
                rel="noreferrer"
              >
                {{ $t('onboard.install-guide') }}
              </a>
            </template>
            <template #actions>
              <!-- Prerequisites (Homebrew, Node) have no card of their own any
                   more: Install runs them first, in order. -->
              <a
                v-for="m in manualBlockers(d).filter((b) => b.url)"
                :key="m.name"
                class="ob-btn primary"
                :href="m.url"
                target="_blank"
                rel="noreferrer"
              >
                {{ $t('onboard.manual-guide', { name: m.name }) }}
              </a>
              <button
                v-if="d.can_install && d.status !== 'ok' && !manualBlockers(d).length"
                class="ob-btn primary"
                :disabled="busy"
                @click="installMissing([d])"
              >
                {{ installLabel(d) }}
              </button>
              <a
                v-else-if="d.docs_url && d.status !== 'ok'"
                class="ob-btn"
                :class="manualBlockers(d).some((b) => b.url) ? 'ghost' : 'primary'"
                :href="d.docs_url"
                target="_blank"
                rel="noreferrer"
              >
                {{ $t('onboard.install-guide') }}
              </a>
              <!-- Installed by hand, the prerequisite may only be on the login
                   shell's PATH (nvm), which a plain status read reuses for 5 min. -->
              <button
                class="ob-btn ghost"
                :disabled="detectBusy"
                @click="ob.refresh(manualBlockers(d).length ? { fresh: true } : undefined)"
              >
                {{ ob.loading.value ? $t('label.detecting') : $t('action.re-detect') }}
              </button>
            </template>
          </OnboardingStepCard>
          <!-- The install this card started: live output, prompts, exit code. -->
          <InstallTerminal
            v-if="terminals.hasTerminal(d.id)"
            class="ob-install-terminal"
            :onboarding="ob"
            :follows="terminals.follows(d.id)"
            @close="terminals.release(d.id)"
            @retry="installMissing([d])"
          />
              </div>
            </div>
            <template v-if="sec === 'available'">
              <p v-if="!matchingClis.length" class="ob-hint ob-no-match">
                {{ $t('onboard.search-empty', { query: cliQuery.trim() }) }}
              </p>
              <button v-if="hiddenCliCount" type="button" class="ob-linkbtn ob-show-all" @click="showAllClis = true">
                {{ $t('onboard.show-all', { count: matchingClis.length }) }}
              </button>
            </template>
          </section>
          </template>
        </template>

        <!-- Permissions -->
        <template v-else-if="current === 'permissions'">
          <OnboardingStepCard
            v-for="k in PERMISSION_KEYS"
            :key="k"
            :title="$t(`onboard.perm.${k}.title`)"
            :description="$t(`onboard.perm.${k}.desc`)"
            :optional="SETTINGS_ONLY.includes(k)"
            :done="perms.statuses.value[k] === 'granted'"
            :expanded="activeKey === k"
            :warning="perms.statuses.value[k] === 'denied' ? $t(`onboard.perm.${k}.denied`) : ''"
            @toggle="togglePick(k)"
          >
            <template #actions>
              <button
                v-if="!SETTINGS_ONLY.includes(k) && perms.statuses.value[k] !== 'denied'"
                class="ob-btn primary"
                :disabled="!!perms.requesting.value"
                @click="requestPermission(k)"
              >
                {{ perms.requesting.value === k ? $t('onboard.requesting') : $t('onboard.allow') }}
              </button>
              <button
                v-else
                class="ob-btn primary"
                @click="perms.openSettings(k)"
              >
                {{ $t('onboard.open-settings') }}
              </button>
              <button class="ob-btn ghost" @click="perms.refresh()">{{ $t('action.re-detect') }}</button>
              <button
                class="ob-info"
                type="button"
                :aria-label="$t('onboard.why')"
                @click="toggleInfo(k)"
              >
                ⓘ
              </button>
              <p v-if="infoKey === k" class="ob-note">{{ $t(`onboard.perm.${k}.why`) }}</p>
            </template>
          </OnboardingStepCard>
        </template>

        <!-- Ready -->
        <template v-else>
          <p class="ob-hint">{{ $t('hint.ready-check') }}</p>
          <ul class="ob-gate">
            <li :class="{ ok: ob.hasAnyCli.value }">
              <span>{{ ob.hasAnyCli.value ? '✓' : '○' }}</span> {{ $t('label.at-least-one-cli') }}
            </li>
            <li v-if="perms.supported.value" :class="{ ok: perms.allGranted.value }">
              <span>{{ perms.allGranted.value ? '✓' : '○' }}</span> {{ $t('onboard.perm-gate') }} ·
              {{ $t('label.optional') }}
            </li>
          </ul>
          <button class="ob-linkbtn" :disabled="detectBusy" @click="ob.refresh()">
            {{ ob.loading.value ? $t('label.detecting') : $t('action.re-detect') }}
          </button>
        </template>

        <!-- Install log -->
        <div v-if="ob.logLines.value.length" ref="logEl" class="ob-log">
          <div v-for="(l, i) in ob.logLines.value" :key="i" class="ob-log-line">{{ l }}</div>
        </div>
      </main>

      <!-- ── Right: illustration ──────────────────────────────────────────── -->
      <aside class="ob-aside">
        <OnboardingPreview
          v-if="activePermission"
          variant="settings"
          :pane="PERM_PANES[activePermission]"
          :caption="$t(`onboard.perm.${activePermission}.pane-hint`)"
          :granted="perms.statuses.value[activePermission] === 'granted'"
        />
        <OnboardingPreview v-else variant="app" :caption="$t(asideKey)" />
      </aside>
    </div>

    <footer class="ob-footer">
      <button class="ob-btn ghost" :disabled="busy" @click="skipForNow">
        {{ $t('action.skip-for-now') }}<kbd class="ob-kbd" aria-hidden="true">Esc</kbd>
      </button>
      <button v-if="stepIndex > 0" class="ob-btn ghost" :disabled="busy" @click="stepIndex--">{{ $t('action.back') }}</button>
      <span class="ob-spacer" />
      <span v-if="completeError" class="ob-complete-error" role="alert">{{ completeError }}</span>
      <button
        v-if="!isLast"
        class="ob-btn primary"
        :disabled="busy"
        @click="stepIndex++"
      >
        {{ $t('action.next') }}<kbd class="ob-kbd" aria-hidden="true">↵</kbd>
      </button>
      <button
        v-else
        class="ob-btn primary"
        :disabled="!ob.allRequiredReady.value"
        :title="ob.allRequiredReady.value ? '' : $t('hint.not-ready')"
        @click="finish"
      >
        {{ $t('action.open-app') }}<kbd class="ob-kbd" aria-hidden="true">↵</kbd>
      </button>
    </footer>
  </div>
</template>

<style scoped>
.ob-page {
  position: fixed;
  inset: 0;
  z-index: calc(var(--z-modal) + 140);
  display: flex;
  flex-direction: column;
  background: var(--bg-base);
  /* A sibling of `.app`, so the shell's font does not reach it. */
  font-family: var(--font-ui);
  -webkit-app-region: no-drag;
}

/* ── Top stepper ────────────────────────────────────────────────────────────── */
.ob-top {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 18px 22px 16px;
}
.ob-steps {
  display: flex;
  align-items: center;
  gap: 14px;
  list-style: none;
  margin: 0;
  padding: 0;
}
.ob-steps li {
  display: flex;
  align-items: center;
  gap: 14px;
}
.ob-steps button {
  background: none;
  border: 0;
  padding: 0;
  cursor: pointer;
  font-size: 15px;
  font-weight: 600;
  color: var(--text-muted);
  transition: color 0.15s;
}
.ob-steps li.done button {
  color: var(--text-secondary);
}
.ob-steps li.active button {
  color: var(--text-bright);
}
.ob-step-num {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 18px;
  margin-right: 6px;
  border-radius: 50%;
  border: 1px solid currentColor;
  font-size: 10.5px;
  font-weight: 700;
  vertical-align: 1px;
}
.ob-steps li.active .ob-step-num {
  background: var(--accent-emphasis);
  border-color: var(--accent-emphasis);
  color: var(--text-on-emphasis);
}
.ob-step-count {
  font-size: var(--font-xs);
  font-variant-numeric: tabular-nums;
  color: var(--text-muted);
}
.ob-chev {
  font-size: 15px;
  color: var(--text-disabled);
}
.ob-lang-btn {
  position: absolute;
  right: 22px;
  display: flex;
  align-items: center;
  gap: 2px;
  background: none;
  border: 1px solid var(--border-default);
  border-radius: 6px;
  padding: 3px 8px;
  cursor: pointer;
  font-size: var(--font-2xs);
  color: var(--text-muted);
}
/* Windows and Linux: clear of the three 46px window buttons drawn over the top
   right corner (WindowControls.vue). In a narrow window the steps start at the
   left, or the menu would reach them. macOS never gets the attribute. */
html[data-window-controls='drawn'] .ob-lang-btn {
  right: calc(3 * 46px + 22px);
}
@media (max-width: 1000px) {
  html[data-window-controls='drawn'] .ob-top {
    justify-content: flex-start;
  }
}
.ob-progress {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  height: 3px;
  background: var(--border-muted);
}
.ob-progress span {
  display: block;
  height: 100%;
  background: var(--accent-emphasis);
  transition: width 0.25s ease;
}

/* ── Split layout ───────────────────────────────────────────────────────────── */
.ob-split {
  flex: 1;
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  min-height: 0;
}
.ob-main {
  overflow-y: auto;
  padding: 48px 56px 32px;
}
/* Its scrollbar follows the theme where it takes up room; macOS is left as is. */
html[data-window-controls='drawn'] .ob-main {
  color-scheme: var(--nv-color-scheme);
}
.ob-aside {
  overflow: hidden;
  border-left: 1px solid var(--border-muted);
  background: var(--bg-inset);
}
@media (max-width: 1000px) {
  .ob-split {
    grid-template-columns: minmax(0, 1fr);
  }
  .ob-aside {
    display: none;
  }
  .ob-main {
    padding: 32px 28px;
  }
}

.ob-head {
  margin: 0 0 32px;
  font-size: 34px;
  line-height: 1.2;
  font-weight: 750;
  letter-spacing: -0.02em;
  color: var(--text-bright);
}
.ob-hint {
  font-size: 13.5px;
  color: var(--text-secondary);
  margin: 0 0 16px;
  line-height: 1.55;
}

/* ── Card actions ───────────────────────────────────────────────────────────── */
.ob-btn {
  font-size: var(--font-sm);
  padding: 9px 18px;
  border: 1px solid var(--border-default);
  border-radius: 999px;
  background: transparent;
  color: var(--text-secondary);
  cursor: pointer;
  text-decoration: none;
  line-height: var(--lh-tight);
}
.ob-btn:hover:not(:disabled) {
  background: var(--bg-muted);
  color: var(--text-bright);
}
.ob-btn:disabled {
  opacity: 0.5;
  cursor: default;
}
.ob-btn.primary {
  background: var(--accent-emphasis);
  border-color: var(--accent-emphasis);
  color: var(--text-on-emphasis);
  font-weight: 600;
}
.ob-btn.primary:hover:not(:disabled) {
  background: var(--accent-focus);
  color: var(--text-on-emphasis);
}
.ob-info {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  border: 0;
  background: none;
  color: var(--text-muted);
  font-size: 15px;
  cursor: pointer;
}
.ob-info:hover {
  color: var(--text-bright);
}
.ob-note {
  flex-basis: 100%;
  margin: 4px 0 0;
  font-size: var(--font-xs);
  line-height: 1.55;
  color: var(--text-muted);
}
.ob-linkbtn {
  background: none;
  border: 0;
  padding: 4px 0;
  font-size: 12.5px;
  color: var(--accent-fg);
  cursor: pointer;
}
.ob-linkbtn:disabled {
  opacity: 0.5;
  cursor: default;
}

/* ── Ready gate ─────────────────────────────────────────────────────────────── */
.ob-gate {
  list-style: none;
  margin: 0 0 12px;
  padding: 0;
}
.ob-gate li {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 4px;
  font-size: var(--font-md);
  color: var(--text-muted);
  border-bottom: 1px solid var(--border-muted);
}
.ob-gate li.ok {
  color: var(--success-fg);
}
.ob-gate li span {
  font-weight: 700;
}

.ob-install-terminal {
  margin: 8px 0 4px;
}

/* ── Agent CLI sections ─────────────────────────────────────────────────────── */
.ob-cli-section {
  margin-bottom: 22px;
}
.ob-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}
.ob-section-title {
  font-size: var(--font-sm);
  font-weight: 650;
  color: var(--text-secondary);
}
.ob-cli-section.is-detected .ob-section-title {
  color: var(--success-fg);
}
.ob-search {
  width: 200px;
  max-width: 50%;
  padding: 6px 10px;
  border-radius: 8px;
  border: 1px solid var(--border-default);
  background: var(--bg-inset);
  color: var(--text-primary);
  font-size: var(--font-xs);
}
.ob-cli-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.ob-cli-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  /* A card opened full width leaves no hole beside the tile before it. */
  grid-auto-flow: row dense;
}
.ob-cli-cell {
  min-width: 0;
}
.ob-cli-cell.wide {
  grid-column: 1 / -1;
}
.ob-tile-btn {
  padding: 5px 12px;
  font-size: var(--font-xs);
}
.ob-no-match {
  margin-top: 10px;
}
.ob-show-all {
  display: block;
  margin: 10px auto 0;
}
.ob-kbd {
  margin-left: 8px;
  padding: 1px 5px;
  border-radius: 4px;
  border: 1px solid currentColor;
  font: 10px/1.4 ui-monospace, Menlo, monospace;
  opacity: 0.7;
}
.ob-log {
  margin-top: 20px;
  max-height: 140px;
  overflow-y: auto;
  background: var(--bg-inset);
  border: 1px solid var(--border-muted);
  border-radius: 8px;
  padding: 8px 10px;
  font: 11px/1.5 ui-monospace, Menlo, monospace;
  color: var(--text-secondary);
}
.ob-log-line {
  white-space: pre-wrap;
  word-break: break-word;
}

/* ── Footer ─────────────────────────────────────────────────────────────────── */
.ob-footer {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 14px 22px;
  border-top: 1px solid var(--border-muted);
}
.ob-spacer {
  flex: 1;
}
.ob-complete-error {
  color: var(--danger-fg);
  font-size: 12px;
}
</style>
