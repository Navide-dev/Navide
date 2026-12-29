<script setup lang="ts">
/**
 * The embedded terminal an onboarding install / maintenance command runs in.
 *
 * Bound to one useOnboarding instance: it shows that instance's current run
 * (live output, keyboard input for sudo and prompts, the exit code) and, when
 * the PTY could not start, the external-terminal fallback. The run itself is
 * owned by the composable, so this component can mount after output began.
 *
 * A surface with one terminal per card passes `follows`: a run that does not
 * belong to this card freezes the screen on the last run it did follow, so a
 * failed install stays readable under its card while another card installs.
 *
 * Once the run exits, a summary replaces the raw output, which folds away: the
 * result, how long it took and, for an install, the steps up to the version it
 * found. A failure shows its last output lines and the ways on from there.
 */
import { FitAddon } from '@xterm/addon-fit'
import { Terminal } from '@xterm/xterm'
import '@xterm/xterm/css/xterm.css'
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { vTruncate } from '@navide/plugin-ui/foundation'
import { useI18n } from 'vue-i18n'
import type { ActiveRun, useOnboarding } from '../composables/useOnboarding'

const props = defineProps<{
  onboarding: ReturnType<typeof useOnboarding>
  /** Whether `run` is this terminal's to show; every run when omitted. */
  follows?: (run: ActiveRun) => boolean
  /** `@retry`: offers Retry on a failed run. A surface with its own Retry
   *  button leaves it out. */
  onRetry?: () => void
}>()

const emit = defineEmits<{ (e: 'close'): void }>()

const { t, locale } = useI18n()
const host = ref<HTMLElement | null>(null)
const followed = (current: ActiveRun | null): boolean =>
  !!current && (!props.follows || props.follows(current))
/** False once a run this terminal does not follow has taken over. */
const live = ref(followed(props.onboarding.run.value) || !props.onboarding.run.value)
/** The run on screen: the current one while live, the last followed one after. */
const shown = ref<ActiveRun | null>(live.value ? props.onboarding.run.value : null)
watch(() => props.onboarding.run.value, (current) => {
  if (current && !followed(current)) {
    if (live.value) {
      live.value = false
      detachOutput?.()
      detachOutput = null
    }
    return
  }
  live.value = true
  shown.value = current
}, { flush: 'sync' })
const run = computed(() => shown.value)
const fallback = computed(() => (live.value ? props.onboarding.runFallback.value : null))

let terminal: Terminal | null = null
let fitAddon: FitAddon | null = null
let resizeObserver: ResizeObserver | null = null
let detachOutput: (() => void) | null = null

/** Seconds of silence before the window says the run is still alive. */
const QUIET_NOTICE_SEC = 30
/** Seconds since the shown run last printed; reset by every chunk. */
const quietSec = ref(0)
let quietTimer: ReturnType<typeof setInterval> | null = null
// Some installers print nothing for minutes (Antigravity's install.ps1
// downloads ~250 MB with its progress off): say it is still running, and how
// to run it by hand, instead of a blank screen that reads as a hang.
const quiet = computed(() =>
  !!run.value && run.value.state !== 'exited' && live.value && quietSec.value >= QUIET_NOTICE_SEC)

// ── Summary ─────────────────────────────────────────────────────────────────
/** Output lines shown under a failure: enough to name the error, no more. */
const TAIL_LINES = 4
/** Decoded output kept for the tail; older text is dropped. */
const TAIL_CHARS = 8_000

const exited = computed(() => run.value?.state === 'exited')
const succeeded = computed(() => {
  const current = run.value
  return !!current && exited.value && current.exitCode === 0 && !current.cancelled && !current.lost && !current.signal
})
const failed = computed(() => exited.value && !succeeded.value)

/** The dep an install run installs; null for updates, model pulls and the like. */
const installedDep = computed(() => {
  const key = run.value?.key
  return key ? (props.onboarding.deps.value.find((d) => d.id === key) ?? null) : null
})

/** The install has exited and its own re-detect is still running. */
const detecting = computed(() =>
  exited.value && !!installedDep.value && props.onboarding.installing.value === run.value?.key)
/** When that re-detect started and ended (0 = not seen here). */
const detectStart = ref(0)
const detectEnd = ref(0)
watch(detecting, (now) => {
  if (now) detectStart.value = Date.now()
  else if (detectStart.value) detectEnd.value = Date.now()
}, { flush: 'sync' })

type Outcome = 'checking' | 'installed' | 'undetected' | 'done' | 'failed' | 'cancelled'
const outcome = computed<Outcome | null>(() => {
  if (!exited.value) return null
  if (run.value?.cancelled) return 'cancelled'
  if (failed.value) return 'failed'
  if (!installedDep.value) return 'done'
  if (detecting.value) return 'checking'
  return installedDep.value.status === 'ok' ? 'installed' : 'undetected'
})

function formatDuration(ms: number): string {
  const total = Math.max(0, Math.round(ms / 1000))
  const unit = (value: number, name: 'second' | 'minute'): string =>
    new Intl.NumberFormat(locale.value, { style: 'unit', unit: name, unitDisplay: 'short' }).format(value)
  if (total < 60) return unit(total, 'second')
  const secs = total % 60
  return secs ? `${unit(Math.floor(total / 60), 'minute')} ${unit(secs, 'second')}` : unit(total / 60, 'minute')
}

const runTook = computed(() => {
  const current = run.value
  return current?.endedAt ? formatDuration(current.endedAt - current.startedAt) : ''
})
const detectTook = computed(() => (detectEnd.value ? formatDuration(detectEnd.value - detectStart.value) : ''))

/** Why the run ended badly, in a few words. */
const failReason = computed(() => {
  const current = run.value
  if (!current) return ''
  if (current.cancelled) return t('install-terminal.cancelled')
  if (current.lost) return t('install-terminal.lost')
  if (current.signal) return t('install-terminal.signal', { signal: current.signal })
  return t('install-terminal.detail-code', { code: current.exitCode ?? '?' })
})

const summaryDetail = computed(() => {
  const parts: string[] = []
  if (outcome.value === 'failed') parts.push(failReason.value)
  const version = installedDep.value?.version
  if (outcome.value === 'installed' && version) parts.push(t('install-terminal.detail-version', { version }))
  if (runTook.value) parts.push(t('install-terminal.detail-took', { duration: runTook.value }))
  return parts.join(' · ')
})

const summaryTitle = computed(() => {
  switch (outcome.value) {
    case 'checking': return t('install-terminal.checking')
    case 'installed': return t('install-terminal.installed')
    case 'undetected': return t('install-terminal.undetected', { label: installedDep.value?.label ?? '' })
    case 'done': return t('install-terminal.done')
    case 'cancelled': return t('install-terminal.cancelled')
    case 'failed':
      return installedDep.value ? t('install-terminal.install-failed') : t('install-terminal.failed')
    default: return ''
  }
})

/** `none`: the user stopped it, so the step neither passed nor failed. */
type StepState = 'ok' | 'fail' | 'busy' | 'none'
interface SummaryStep { key: string; state: StepState; label: string; code?: string; took?: string }
const steps = computed<SummaryStep[]>(() => {
  const dep = installedDep.value
  if (!dep || !exited.value) return []
  const list: SummaryStep[] = [{
    key: 'run',
    state: outcome.value === 'cancelled' ? 'none' : failed.value ? 'fail' : 'ok',
    label: t('install-terminal.step-run'),
    code: run.value?.command,
    took: runTook.value,
  }]
  if (failed.value) return list
  list.push({
    key: 'detect',
    state: detecting.value ? 'busy' : 'ok',
    label: t('install-terminal.step-detect'),
    took: detectTook.value,
  })
  if (detecting.value) return list
  list.push(dep.status === 'ok'
    ? { key: 'version', state: 'ok', label: t('install-terminal.step-version'), code: [dep.id, dep.version].filter(Boolean).join(' ') }
    : { key: 'version', state: 'fail', label: t('install-terminal.step-no-version', { label: dep.label }) })
  return list
})

/** Printable output kept for the failure tail and the line count. */
const outputText = ref('')
const outputLines = ref(0)
let decoder = new TextDecoder()
function keepText(data: Uint8Array): void {
  const text = decoder.decode(data, { stream: true })
  outputLines.value += text.split('\n').length - 1
  outputText.value = (outputText.value + text).slice(-TAIL_CHARS)
}

/** The last lines the command printed, without colours or redrawn progress. */
const tail = computed(() => outputText.value
  // eslint-disable-next-line no-control-regex
  .replace(/\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-?]*[ -/]*[@-~]|\x1b[@-_]/g, '')
  .split('\n')
  .map((line) => (line.split('\r').filter((part) => part.trim()).pop() ?? '').trimEnd())
  .filter((line) => line.trim())
  .slice(-TAIL_LINES))

/** After the run exits the raw output folds away behind a toggle. */
const showOutput = ref(false)
const screenOpen = computed(() => !exited.value || showOutput.value)
watch(screenOpen, (open) => { if (open) void nextTick(fit) })

const canRetry = computed(() => !!props.onRetry && live.value && !props.onboarding.runBusy.value
  && !props.onboarding.installing.value)
const canOpenExternal = computed(() => !!run.value?.command && !!window.agentTeam?.openTerminal)

const copied = ref(false)
async function copyError(): Promise<void> {
  const text = [run.value?.command ?? '', failReason.value, ...tail.value].filter(Boolean).join('\n')
  try {
    await navigator.clipboard.writeText(text)
    copied.value = true
    setTimeout(() => { copied.value = false }, 1500)
  } catch {
    copied.value = false
  }
}

function fit(): void {
  if (!terminal || !fitAddon || !live.value) return
  try {
    fitAddon.fit()
  } catch {
    // Not laid out yet (zero size): the next observer tick fits it.
    return
  }
  props.onboarding.runResize(terminal.cols, terminal.rows)
}

/** The screen exists only while there is a run to show (the fallback view
 *  has none), so the terminal opens on the first run that needs it. */
function ensureTerminal(): Terminal | null {
  if (terminal) return terminal
  if (!host.value) return null
  terminal = new Terminal({
    cursorBlink: true,
    scrollback: 5_000,
    fontFamily: 'var(--font-mono, ui-monospace, monospace)',
    fontSize: 12,
    rows: 14,
  })
  fitAddon = new FitAddon()
  terminal.loadAddon(fitAddon)
  terminal.open(host.value)
  terminal.onData((data) => {
    if (live.value) props.onboarding.runInput(data)
  })
  resizeObserver = new ResizeObserver(() => fit())
  resizeObserver.observe(host.value)
  return terminal
}

/** A new run starts on a clean screen and replays its own output only. */
function bind(): void {
  detachOutput?.()
  detachOutput = null
  if (!run.value) return
  const term = ensureTerminal()
  if (!term) return
  term.reset()
  outputText.value = ''
  outputLines.value = 0
  decoder = new TextDecoder()
  showOutput.value = false
  detectStart.value = 0
  detectEnd.value = 0
  quietSec.value = 0
  if (quietTimer === null) quietTimer = setInterval(() => { quietSec.value += 1 }, 1000)
  detachOutput = props.onboarding.attachRunOutput((data) => {
    quietSec.value = 0
    keepText(data)
    terminal?.write(data)
  })
  fit()
  if (run.value.state !== 'exited') term.focus()
}

function teardown(): void {
  if (quietTimer !== null) clearInterval(quietTimer)
  quietTimer = null
  detachOutput?.()
  detachOutput = null
  resizeObserver?.disconnect()
  resizeObserver = null
  terminal?.dispose()
  fitAddon?.dispose()
  terminal = null
  fitAddon = null
}

onMounted(bind)

/** Close: a live run is dismissed for every view; a frozen one only here. */
function close(): void {
  if (live.value) props.onboarding.dismissRun()
  else emit('close')
}

watch(() => run.value?.runId, (id, previous) => {
  if (id === previous) return
  // A dismissed run takes its screen element with it; the next run opens a
  // terminal on the new one.
  if (!run.value) teardown()
  else void nextTick(bind)
})

onUnmounted(teardown)
</script>

<template>
  <section class="install-terminal" data-testid="install-terminal">
    <div v-if="fallback && !run" class="it-fallback" data-testid="install-terminal-fallback">
      <strong>{{ t('install-terminal.fallback-title') }}</strong>
      <p>{{ t('install-terminal.fallback-desc') }}</p>
      <code class="it-command" v-truncate>{{ fallback.command }}</code>
      <p v-if="fallback.error" class="it-error">{{ fallback.error }}</p>
      <button
        type="button"
        class="it-btn"
        data-testid="install-terminal-open-external"
        @click="onboarding.openFallbackInTerminal()"
      >{{ t('install-terminal.open-in-terminal') }}</button>
    </div>
    <template v-if="run">
      <header v-if="!exited" class="it-head">
        <span class="it-label">{{ run.label }}</span>
        <code class="it-command" v-truncate>{{ run.command }}</code>
      </header>
      <div
        v-if="outcome"
        class="it-summary"
        :class="`is-${outcome}`"
        :role="outcome === 'failed' ? 'alert' : 'status'"
        data-testid="install-terminal-summary"
      >
        <div class="it-result">
          <span v-if="outcome !== 'cancelled'" class="it-mark" aria-hidden="true">{{
            outcome === 'failed' ? '✕' : outcome === 'checking' ? '…' : outcome === 'undetected' ? '!' : '✓'
          }}</span>
          <span class="it-result-text">
            <strong data-testid="install-terminal-status">{{ summaryTitle }}</strong>
            <span v-if="summaryDetail" class="it-result-detail">{{ summaryDetail }}</span>
          </span>
        </div>
        <ul v-if="steps.length" class="it-steps">
          <li v-for="step in steps" :key="step.key" :class="`is-${step.state}`">
            <span class="it-step-mark" aria-hidden="true">{{
              step.state === 'ok' ? '✓' : step.state === 'fail' ? '✕' : step.state === 'none' ? '' : '…'
            }}</span>
            <span class="it-step-label">{{ step.label }}</span>
            <code v-if="step.code" class="it-step-code" v-truncate>{{ step.code }}</code>
            <span v-if="step.took" class="it-step-took">{{ step.took }}</span>
          </li>
        </ul>
        <pre v-if="outcome === 'failed' && tail.length" class="it-tail" data-testid="install-terminal-tail">{{ tail.join('\n') }}</pre>
        <div v-if="outcome === 'failed' || outcome === 'cancelled' || outcome === 'undetected'" class="it-actions">
          <button
            v-if="canRetry"
            type="button"
            class="it-btn is-primary"
            data-testid="install-terminal-retry"
            @click="onRetry?.()"
          >{{ t('install-terminal.retry') }}</button>
          <button
            v-if="canOpenExternal"
            type="button"
            class="it-btn"
            data-testid="install-terminal-run-external"
            @click="onboarding.openInTerminal(run.command)"
          >{{ t('install-terminal.open-in-terminal') }}</button>
          <button
            v-if="outcome === 'failed' || outcome === 'cancelled'"
            type="button"
            class="it-btn"
            data-testid="install-terminal-copy"
            @click="copyError"
          >{{ copied ? t('install-terminal.copied') : t('install-terminal.copy-error') }}</button>
        </div>
      </div>
      <div v-show="screenOpen" ref="host" class="it-screen" />
      <p v-if="run.inputError" class="it-error" role="alert" data-testid="install-terminal-input-error">
        {{ t('install-terminal.input-lost', { error: run.inputError }) }}
      </p>
      <p v-if="quiet" class="it-quiet" role="status" data-testid="install-terminal-quiet">
        {{ t('install-terminal.quiet', { seconds: quietSec }) }}
      </p>
      <footer class="it-foot">
        <span v-if="!exited" class="it-status" data-testid="install-terminal-status">{{ t('install-terminal.running') }}</span>
        <button
          v-else
          type="button"
          class="it-link"
          :aria-expanded="showOutput"
          data-testid="install-terminal-toggle-output"
          @click="showOutput = !showOutput"
        >{{ showOutput ? t('install-terminal.hide-output') : t('install-terminal.show-output', outputLines) }}</button>
        <button
          v-if="run.state !== 'exited' && live"
          type="button"
          class="it-btn it-cancel"
          data-testid="install-terminal-cancel"
          :disabled="run.state !== 'running' || run.cancelled"
          @click="onboarding.cancelRun()"
        >{{ t('install-terminal.cancel') }}</button>
        <button
          v-else
          type="button"
          class="it-btn"
          data-testid="install-terminal-close"
          @click="close"
        >{{ t('install-terminal.close') }}</button>
      </footer>
    </template>
  </section>
</template>

<style scoped>
.install-terminal {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
  color: var(--text-primary, inherit);
}
.it-quiet {
  margin: 0;
  font-size: 12px;
  color: var(--text-secondary, inherit);
}
.it-head {
  display: flex;
  align-items: baseline;
  gap: 8px;
  min-width: 0;
}
.it-label {
  font-weight: 600;
  white-space: nowrap;
}
.it-command {
  font-family: var(--font-mono, ui-monospace, monospace);
  font-size: 11px;
  opacity: 0.8;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  min-width: 0;
}
.it-screen {
  height: 220px;
  padding: 6px;
  border-radius: 6px;
  background: #0d1117;
  overflow: hidden;
}
.it-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.it-status {
  font-size: 12px;
  opacity: 0.85;
}
.it-summary {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid var(--border-muted, #30363d);
  background: var(--bg-muted, transparent);
  min-width: 0;
}
.it-summary.is-installed,
.it-summary.is-done {
  border-color: var(--success-emphasis, #238636);
  background: var(--success-subtle, transparent);
}
.it-summary.is-failed {
  border-color: var(--danger-emphasis, #da3633);
  background: var(--danger-subtle, transparent);
}
.it-summary.is-undetected {
  border-color: var(--attention-emphasis, #9e6a03);
  background: var(--attention-subtle, transparent);
}
.it-result {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  min-width: 0;
}
.it-mark {
  flex: none;
  width: 18px;
  font-weight: 700;
  text-align: center;
  color: var(--text-muted, inherit);
}
.is-installed .it-mark,
.is-done .it-mark {
  color: var(--success-fg, #3fb950);
}
.is-failed .it-mark {
  color: var(--danger-fg, #f85149);
}
.is-undetected .it-mark {
  color: var(--attention-fg, #d29922);
}
.it-result-text {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  font-size: 13px;
}
.it-result-detail {
  font-size: 12px;
  color: var(--text-secondary, inherit);
}
.it-steps {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.it-steps li {
  display: flex;
  align-items: baseline;
  gap: 8px;
  min-width: 0;
  font-size: 12px;
  color: var(--text-secondary, inherit);
}
.it-step-mark {
  flex: none;
  width: 18px;
  text-align: center;
  font-weight: 700;
}
.it-steps li.is-ok .it-step-mark {
  color: var(--success-fg, #3fb950);
}
.it-steps li.is-fail .it-step-mark {
  color: var(--danger-fg, #f85149);
}
.it-step-label {
  flex: none;
}
.it-step-code {
  font-family: var(--font-mono, ui-monospace, monospace);
  font-size: 11px;
  color: var(--text-muted, inherit);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  min-width: 0;
}
.it-step-took {
  margin-left: auto;
  flex: none;
  font-variant-numeric: tabular-nums;
  color: var(--text-muted, inherit);
}
.it-tail {
  margin: 0;
  padding: 8px 10px;
  border-radius: 6px;
  background: #0d1117;
  color: #f0b4ae;
  font: 11px/1.5 var(--font-mono, ui-monospace, monospace);
  white-space: pre-wrap;
  word-break: break-word;
}
.it-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.it-btn.is-primary {
  background: var(--accent-emphasis, #1f6feb);
  border-color: var(--accent-emphasis, #1f6feb);
  color: var(--text-on-emphasis, #fff);
  font-weight: 600;
}
.it-link {
  font: inherit;
  font-size: 12px;
  padding: 0;
  border: 0;
  background: none;
  color: var(--accent-fg, #58a6ff);
  cursor: pointer;
}
.it-btn {
  font: inherit;
  font-size: 12px;
  padding: 4px 10px;
  border-radius: 6px;
  border: 1px solid var(--color-border, #30363d);
  background: transparent;
  color: inherit;
  cursor: pointer;
}
.it-btn:disabled {
  opacity: 0.5;
  cursor: default;
}
.it-fallback {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.it-fallback p {
  margin: 0;
  font-size: 12px;
}
.it-error {
  margin: 0;
  font-size: 12px;
  color: var(--color-danger, #f85149);
}
</style>
