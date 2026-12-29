import { readonly, ref } from 'vue'

/**
 * Modular notification system — Toast / Alert / Confirm / Prompt.
 *
 * Singleton module-level state so any component can `useNotify()` and fire
 * notifications without prop drilling. Rendering lives in NotificationHost.vue
 * (mounted once at the App root).
 */

export type ToastType = 'success' | 'error' | 'info'

/** Opt-in emphasis on top of the type: `external` for content from another
 *  machine, `channel` for a chat channel, `security` for Guard, `workspace`
 *  for another local workspace. Absent means the ordinary toast. */
export type ToastVariant = 'external' | 'channel' | 'security' | 'workspace'

export interface Toast {
  id: number
  message: string
  type: ToastType
  variant?: ToastVariant
  /** Header line above the message (the source of the toast). */
  title?: string
  /** Replaces the type's icon glyph. */
  icon?: string
  /** One button on the toast (e.g. Undo). Clicking it runs `run` and
   *  dismisses the toast. Absent means no button. */
  action?: ToastAction
  /** A second button beside `action` (e.g. Copy next to Restore). */
  secondaryAction?: ToastAction
  /** Set by a caller that wants one toast per subject: a later toast with the
   *  same key replaces this one in place rather than stacking under it. */
  key?: string
  /** Runs when the user closes the toast by clicking it: not for its buttons,
   *  a timeout or `dismissToast`. */
  onClose?: () => void
}

export interface ToastAction {
  label: string
  run: () => void
}

export interface DialogState {
  kind: 'alert' | 'confirm' | 'prompt'
  title: string
  message: string
  confirmText: string
  cancelText: string
  /** Prompt only: placeholder for the text field. */
  placeholder?: string
  /** Confirm only: label for an opt-out checkbox rendered under the message.
   *  Absent means no checkbox. Its state is read from `dialogCheckbox` after
   *  the promise settles. */
  checkboxLabel?: string
  /** Confirm only: the confirmed action is destructive (remove, uninstall), so
   *  the host renders the confirm button as a danger action. Absent means the
   *  default rendering. */
  danger?: boolean
  /** Confirm only: a literal (a URL, a path) shown on its own line in
   *  monospace, with the message then rendered as prose. Absent means the
   *  default rendering. */
  detail?: string
  /** alert/confirm resolve with a boolean; prompt with the entered string (or
   *  null when cancelled). */
  resolve: (value: boolean | string | null) => void
}

// ── Module-level singleton state ──────────────────────────────────────────
const toasts = ref<Toast[]>([])
const dialog = ref<DialogState | null>(null)
/** Live value of the prompt text field, bound by NotificationHost via v-model. */
const promptValue = ref('')
/** Live value of a confirm's opt-out checkbox, bound by NotificationHost via
 *  v-model. Reset on every confirm, so a caller reads it only for the dialog it
 *  just awaited. */
const dialogCheckbox = ref(false)
let seq = 0
const _toastTimers = new Map<number, ReturnType<typeof setTimeout>>()
/** When each running timer started and how long it was set for, so a pause
 *  can keep the time that is left. */
const _toastArmed = new Map<number, { at: number; ms: number }>()
/** Time left on a toast whose countdown is paused (pointer over it). */
const _toastPaused = new Map<number, number>()
const MAX_TOASTS = 6

function clearToastTimer(id: number): void {
  const h = _toastTimers.get(id)
  if (h != null) { clearTimeout(h); _toastTimers.delete(id) }
  _toastArmed.delete(id)
}

function armToast(id: number, ms: number): void {
  clearToastTimer(id)
  _toastTimers.set(id, setTimeout(() => { dismissToast(id) }, ms))
  _toastArmed.set(id, { at: Date.now(), ms })
}

/** What an error toast says it is, for its report: the i18n key its text came from.
 *  Only a toast that names one may reach the user's chat in its own words. */
export interface ToastReport {
  key: string
}

let _errorToastListener: ((message: string, title?: string, report?: ToastReport) => void) | null = null

/** Where every error toast is also reported: the host window points it at its
 *  error ledger, which tells the user's chat. */
export function setErrorToastListener(
  fn: ((message: string, title?: string, report?: ToastReport) => void) | null
): void {
  _errorToastListener = fn
}

// ── Toast ─────────────────────────────────────────────────────────────────
function toast(
  message: string,
  opts: { type?: ToastType; duration?: number; variant?: ToastVariant; title?: string; icon?: string; action?: ToastAction; secondaryAction?: ToastAction; key?: string; onClose?: () => void; report?: ToastReport } = {}
): void {
  const existing = opts.key ? toasts.value.findIndex((t) => t.key === opts.key) : -1
  const id = existing >= 0 ? toasts.value[existing].id : ++seq
  // Evict oldest toasts when the list is full to prevent unbounded growth.
  // Timed toasts go first: a sticky one (duration 0) waits for the user or
  // its owner, such as a sign-in lapse, and a burst of passing notices must
  // not push it out.
  if (existing < 0 && toasts.value.length >= MAX_TOASTS) {
    const timed = (t: Toast): boolean => _toastArmed.has(t.id) || _toastPaused.has(t.id)
    const order = [...toasts.value.filter(timed), ...toasts.value.filter((t) => !timed(t))]
    const evicted = new Set(order.slice(0, toasts.value.length - MAX_TOASTS + 1))
    toasts.value = toasts.value.filter((t) => !evicted.has(t))
    for (const t of evicted) { clearToastTimer(t.id); _toastPaused.delete(t.id) }
  }
  const entry: Toast = {
    id,
    message,
    type: opts.type ?? 'info',
    // Only set when asked for, so every existing toast stays identical.
    ...(opts.variant ? { variant: opts.variant } : {}),
    ...(opts.title ? { title: opts.title } : {}),
    ...(opts.icon ? { icon: opts.icon } : {}),
    ...(opts.action ? { action: opts.action } : {}),
    ...(opts.secondaryAction ? { secondaryAction: opts.secondaryAction } : {}),
    ...(opts.key ? { key: opts.key } : {}),
    ...(opts.onClose ? { onClose: opts.onClose } : {}),
  }
  if (existing >= 0) toasts.value.splice(existing, 1, entry)
  else toasts.value.push(entry)
  if (entry.type === 'error' && _errorToastListener) {
    try {
      _errorToastListener(message, opts.title, opts.report)
    } catch {
      // Reporting a toast must never stop it from showing.
    }
  }
  const duration = opts.duration ?? 4000
  clearToastTimer(id)
  if (duration <= 0) _toastPaused.delete(id)
  else if (_toastPaused.has(id)) _toastPaused.set(id, duration) // still under the pointer
  else armToast(id, duration)
}

function dismissToast(id: number): void {
  clearToastTimer(id)
  _toastPaused.delete(id)
  toasts.value = toasts.value.filter((t) => t.id !== id)
}

/** Hold a toast's auto-dismiss countdown (the pointer is over it). */
function pauseToast(id: number): void {
  const armed = _toastArmed.get(id)
  if (!armed) return
  clearToastTimer(id)
  _toastPaused.set(id, Math.max(0, armed.ms - (Date.now() - armed.at)))
}

/** Restart a paused countdown with the time it had left. */
function resumeToast(id: number): void {
  const left = _toastPaused.get(id)
  if (left === undefined) return
  _toastPaused.delete(id)
  armToast(id, left)
}

/** Cancel-resolve any dialog currently on screen so its promise never hangs
 *  when a new one supersedes it (prompt → null, alert/confirm → false). */
function supersedeDialog(): void {
  const d = dialog.value
  if (!d) return
  dialog.value = null
  d.resolve(d.kind === 'prompt' ? null : false)
}

// ── Alert (blocking, single button) ────────────────────────────────────────
function alert(
  message: string,
  opts: { title?: string; confirmText?: string } = {}
): Promise<void> {
  return new Promise<void>((resolve) => {
    supersedeDialog()
    dialog.value = {
      kind: 'alert',
      title: opts.title ?? 'Alert',
      message,
      confirmText: opts.confirmText ?? 'OK',
      cancelText: '',
      resolve: () => resolve()
    }
  })
}

// ── Confirm (blocking, yes/no → Promise<boolean>) ──────────────────────────
function confirm(
  message: string,
  opts: {
    title?: string
    confirmText?: string
    cancelText?: string
    /** Renders an opt-out checkbox; read `dialogCheckbox.value` after awaiting. */
    checkboxLabel?: string
    /** Destructive action: rendered as a danger confirm. */
    danger?: boolean
    /** A literal shown in monospace under a prose message. */
    detail?: string
  } = {}
): Promise<boolean> {
  return new Promise<boolean>((resolve) => {
    supersedeDialog()
    dialogCheckbox.value = false
    dialog.value = {
      kind: 'confirm',
      title: opts.title ?? 'Confirm',
      message,
      confirmText: opts.confirmText ?? 'OK',
      cancelText: opts.cancelText ?? 'Cancel',
      checkboxLabel: opts.checkboxLabel,
      // Only set when asked for, so every existing confirm stays identical.
      ...(opts.danger ? { danger: true } : {}),
      ...(opts.detail !== undefined ? { detail: opts.detail } : {}),
      resolve: resolve as (v: boolean | string | null) => void
    }
  })
}

// ── Prompt (blocking, text input → Promise<string|null>) ────────────────────
function prompt(
  message: string,
  opts: {
    title?: string
    defaultValue?: string
    placeholder?: string
    confirmText?: string
    cancelText?: string
  } = {}
): Promise<string | null> {
  return new Promise<string | null>((resolve) => {
    supersedeDialog()
    promptValue.value = opts.defaultValue ?? ''
    dialog.value = {
      kind: 'prompt',
      title: opts.title ?? '',
      message,
      confirmText: opts.confirmText ?? 'OK',
      cancelText: opts.cancelText ?? 'Cancel',
      placeholder: opts.placeholder ?? '',
      resolve: resolve as (v: boolean | string | null) => void
    }
  })
}

/** Called by the host when a dialog button is pressed (or dismissed). For a
 *  prompt, `ok` maps to the entered text; cancel/backdrop maps to null. */
function resolveDialog(ok: boolean): void {
  const d = dialog.value
  dialog.value = null
  if (!d) return
  d.resolve(d.kind === 'prompt' ? (ok ? promptValue.value : null) : ok)
}

export function useNotify() {
  return {
    toasts: readonly(toasts),
    dialog: readonly(dialog),
    promptValue,
    dialogCheckbox,
    toast,
    dismissToast,
    pauseToast,
    resumeToast,
    alert,
    confirm,
    prompt,
    resolveDialog
  }
}
