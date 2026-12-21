import { credentialOrigin, type CredentialPromptBridge, type CredentialPromptInit, type CredentialPromptRisk } from '../../../../shared/credentialPrompt'

// The credential vault's sign-in dialog main lays over a window.
// Deliberately independent of the Host app, backend clients and vue-i18n: its
// preload exposes only submit and cancel, and its strings arrive from main.

export const CREDENTIAL_PROMPT_STYLE = `
  html, body, #app { margin: 0; height: 100%; background: transparent; }
  body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang TC", "Microsoft JhengHei", sans-serif; }
  .cp { --panel: #ffffff; --ink: #1d1d1f; --muted: #6e6e73; --group: #f2f2f5; --line: #dcdce1; --soft: #e8e8ed;
    --accent: #0a84ff; --accent-ink: #ffffff; --backdrop: rgba(0, 0, 0, 0.28); --shadow: 0 24px 60px rgba(0, 0, 0, 0.22);
    --danger: #d70015; }
  .cp.dark { --panel: #2c2c2e; --ink: #f5f5f7; --muted: #a1a1a6; --group: #3a3a3c; --line: #48484a; --soft: #48484a;
    --backdrop: rgba(0, 0, 0, 0.45); --shadow: 0 24px 60px rgba(0, 0, 0, 0.55); --danger: #ff6961; }
  .cp { position: fixed; inset: 0; display: flex; align-items: center; justify-content: center; background: var(--backdrop); color: var(--ink); }
  .cp-panel { position: relative; box-sizing: border-box; width: min(440px, calc(100vw - 32px)); padding: 28px 22px 20px;
    border-radius: 20px; background: var(--panel); box-shadow: var(--shadow); text-align: center; }
  .cp-close { position: absolute; top: 14px; right: 14px; width: 28px; height: 28px; border-radius: 50%; border: 0;
    background: var(--soft); color: var(--ink); display: flex; align-items: center; justify-content: center; cursor: pointer; padding: 0; }
  .cp-icon { width: 46px; height: 46px; margin: 0 auto 12px; border-radius: 12px; background: var(--group); color: var(--ink);
    display: flex; align-items: center; justify-content: center; }
  .cp h1 { font-size: 19px; font-weight: 700; margin: 0; line-height: 1.35; }
  .cp-sub { font-size: 15px; color: var(--muted); margin: 2px 0 20px; }
  .cp-group { background: var(--group); border-radius: 14px; text-align: left; }
  .cp-row { display: flex; align-items: center; gap: 8px; padding: 9px 14px 10px; }
  .cp-row + .cp-row { border-top: 1px solid var(--line); margin: 0 12px; padding-left: 2px; padding-right: 2px; }
  .cp-cell { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 3px; }
  .cp-label { font-size: 12px; font-weight: 600; color: var(--muted); }
  .cp input[type="text"], .cp input[type="password"] { all: unset; font-size: 15px; color: var(--ink); width: 100%; line-height: 1.4; }
  .cp input::placeholder { color: var(--muted); }
  .cp input[readonly] { cursor: default; }
  .cp-eye { border: 0; background: transparent; color: var(--muted); width: 30px; height: 30px; padding: 0; cursor: pointer;
    display: flex; align-items: center; justify-content: center; flex: none; }
  .cp-save { display: flex; align-items: center; gap: 9px; margin: 14px 4px 4px; font-size: 14px; text-align: left; cursor: pointer; }
  .cp-save input { appearance: none; width: 18px; height: 18px; margin: 0; border-radius: 5px; border: 1.5px solid var(--line);
    background: var(--panel); flex: none; display: grid; place-content: center; cursor: pointer; }
  .cp-save input:checked { background: var(--accent); border-color: var(--accent); }
  .cp-save input:checked::after { content: ""; width: 9px; height: 5px; border: solid var(--accent-ink); border-width: 0 0 2px 2px;
    transform: translateY(-1px) rotate(-45deg); }
  .cp-save input:disabled { opacity: 0.5; cursor: default; }
  .cp-note { font-size: 12.5px; color: var(--muted); margin: 6px 4px 0; text-align: left; }
  .cp-risk { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin: 12px 4px 0; font-size: 14px; }
  .cp-seg { display: flex; padding: 2px; border-radius: 9px; background: var(--group); flex: none; }
  .cp-seg button { display: flex; align-items: center; gap: 4px; height: 28px; padding: 0 12px; border: 0; border-radius: 7px;
    background: transparent; color: var(--muted); font: inherit; font-size: 13px; font-weight: 600; cursor: pointer; }
  .cp-seg button[aria-checked="true"] { background: var(--panel); color: var(--ink); box-shadow: 0 1px 3px rgba(0, 0, 0, 0.14); }
  .cp-seg .cp-seg-high[aria-checked="true"] { color: var(--danger); }
  .cp-seg button:disabled { opacity: 0.5; cursor: default; }
  .cp-risk-help { font-size: 12.5px; color: var(--muted); margin: 6px 4px 0; text-align: left; }
  .cp h1 + .cp-group { margin-top: 20px; }
  .cp-error { font-size: 12.5px; color: var(--danger); margin: 8px 4px 0; text-align: left; }
  .cp-actions { display: flex; gap: 10px; margin-top: 16px; }
  .cp-actions button { flex: 1; height: 42px; border-radius: 21px; border: 0; font-size: 15px; font-weight: 600; cursor: pointer; }
  .cp-cancel { background: var(--soft); color: var(--ink); }
  .cp-enter { background: var(--accent); color: var(--accent-ink); }
  .cp-enter:disabled { opacity: 0.45; cursor: default; }
  .cp button:focus-visible, .cp-save input:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
`

const SHIELD_LOCK = '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3 5 6v5c0 4.4 3 8.3 7 9.5 4-1.2 7-5.1 7-9.5V6l-7-3Z"/><rect x="9" y="11" width="6" height="4.5" rx="1"/><path d="M10.2 11V9.6a1.8 1.8 0 0 1 3.6 0V11"/></svg>'
const LOCK = '<svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2.5" y="5.5" width="7" height="5" rx="1"/><path d="M4 5.5V4a2 2 0 0 1 4 0v1.5"/></svg>'
const CLOSE = '<svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="M2.5 2.5l7 7M9.5 2.5l-7 7"/></svg>'
const EYE = '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/></svg>'
const EYE_OFF = '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2 12s3.6-7 10-7c1.9 0 3.6.6 5 1.5M22 12s-3.6 7-10 7c-1.9 0-3.6-.6-5-1.5"/><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2"/><path d="M3 3l18 18"/></svg>'

function element<K extends keyof HTMLElementTagNameMap>(tag: K, props: Partial<HTMLElementTagNameMap[K]> = {}): HTMLElementTagNameMap[K] {
  return Object.assign(document.createElement(tag), props)
}

function row(label: string, control: HTMLElement, after?: HTMLElement): HTMLElement {
  const cell = element('label', { className: 'cp-cell' })
  cell.append(element('span', { className: 'cp-label', textContent: label }), control)
  const line = element('div', { className: 'cp-row' })
  line.append(cell)
  if (after) line.append(after)
  return line
}

/** Builds the dialog into `root`; exported for tests. */
export function mountCredentialPrompt(root: HTMLElement, bridge: CredentialPromptBridge, init: CredentialPromptInit): void {
  const s = init.strings
  // fill: a page asked; add and edit: Settings › Saved sign-ins (always saved).
  const mode = init.mode ?? 'fill'
  const title = mode === 'add' ? s.addTitle : mode === 'edit' ? s.editTitle : s.title
  const shell = element('div', { className: init.dark ? 'cp dark' : 'cp' })
  const panel = element('form', { className: 'cp-panel' })
  panel.setAttribute('role', 'dialog')
  panel.setAttribute('aria-modal', 'true')
  panel.setAttribute('aria-label', title)
  panel.autocomplete = 'off'

  const close = element('button', { type: 'button', className: 'cp-close' })
  close.innerHTML = CLOSE
  close.setAttribute('aria-label', s.close)
  const icon = element('div', { className: 'cp-icon' })
  icon.innerHTML = SHIELD_LOCK

  const site = mode === 'add'
    ? element('input', { type: 'text', value: init.origin, placeholder: 'https://', autocomplete: 'off', spellcheck: false })
    : element('input', { type: 'text', value: init.origin, readOnly: true, tabIndex: -1 })
  // Edit shows the masked user name it was saved with; it is not sent back.
  const username = mode === 'edit'
    ? element('input', { type: 'text', value: init.username ?? '', readOnly: true, tabIndex: -1 })
    : element('input', { type: 'text', placeholder: s.usernamePlaceholder, autocomplete: 'off', spellcheck: false })
  // Edit: always hidden, and empty keeps the saved password.
  const password = element('input', { type: 'password', placeholder: mode === 'edit' ? s.keepPassword : s.password, autocomplete: 'off', spellcheck: false })
  const eye = element('button', { type: 'button', className: 'cp-eye' })
  const showing = (visible: boolean): void => {
    password.type = visible ? 'text' : 'password'
    eye.innerHTML = visible ? EYE : EYE_OFF
    eye.setAttribute('aria-label', visible ? s.hidePassword : s.showPassword)
    eye.setAttribute('aria-pressed', String(visible))
  }
  showing(false)
  eye.addEventListener('click', () => {
    showing(password.type === 'password')
    password.focus()
  })

  const group = element('div', { className: 'cp-group' })
  group.append(row(s.site, site), row(s.username, username), row(s.password, password, mode === 'edit' ? undefined : eye))

  const save = element('input', { type: 'checkbox', checked: init.canSave, disabled: !init.canSave })
  const saveRow = element('label', { className: 'cp-save' })
  saveRow.append(save, element('span', { textContent: s.save }))

  // How a saved sign-in is guarded when filled; only means something when saving.
  let risk: CredentialPromptRisk = init.risk ?? 'normal'
  const riskNormal = element('button', { type: 'button', className: 'cp-seg-normal', textContent: s.riskNormal })
  const riskHigh = element('button', { type: 'button', className: 'cp-seg-high' })
  riskHigh.innerHTML = LOCK
  riskHigh.append(s.riskHigh)
  const seg = element('div', { className: 'cp-seg' })
  seg.setAttribute('role', 'radiogroup')
  seg.setAttribute('aria-label', s.risk)
  seg.append(riskNormal, riskHigh)
  const riskRow = element('div', { className: 'cp-risk' })
  riskRow.append(element('span', { textContent: s.risk }), seg)
  const riskHelp = element('p', { className: 'cp-risk-help' })
  const showRisk = (): void => {
    for (const [button, value] of [[riskNormal, 'normal'], [riskHigh, 'high']] as const) {
      button.setAttribute('role', 'radio')
      button.setAttribute('aria-checked', String(risk === value))
      button.disabled = mode === 'fill' && !save.checked
    }
    riskHelp.textContent = risk === 'high' ? s.riskHighHelp : s.riskNormalHelp
  }
  riskNormal.addEventListener('click', () => { risk = 'normal'; showRisk() })
  riskHigh.addEventListener('click', () => { risk = 'high'; showRisk() })
  save.addEventListener('change', showRisk)
  showRisk()

  const cancel = element('button', { type: 'button', className: 'cp-cancel', textContent: s.cancel })
  const enter = element('button', {
    type: 'submit',
    className: 'cp-enter',
    textContent: mode === 'add' ? s.add : mode === 'edit' ? s.saveChanges : s.enter,
    disabled: mode !== 'edit',
  })
  const actions = element('div', { className: 'cp-actions' })
  actions.append(cancel, enter)

  const error = element('p', { className: 'cp-error' })
  error.setAttribute('role', 'alert')
  error.hidden = true
  panel.append(close, icon, element('h1', { textContent: title }))
  if (mode === 'fill') panel.append(element('p', { className: 'cp-sub', textContent: s.subtitle }))
  if (mode === 'edit') panel.append(element('p', { className: 'cp-sub', textContent: hostOf(init.origin) }))
  panel.append(group)
  if (mode === 'add') panel.append(error)
  if (mode === 'fill') panel.append(saveRow)
  panel.append(riskRow, riskHelp)
  if (mode === 'fill' && !init.canSave) panel.append(element('p', { className: 'cp-note', textContent: s.saveUnavailable }))
  panel.append(actions)
  shell.append(panel)

  let done = false
  const finish = (submit: boolean): void => {
    if (done) return
    done = true
    const saving = save.checked && init.canSave
    if (!submit) bridge.cancel(init.promptId)
    else if (mode === 'edit') bridge.submit(init.promptId, { username: '', password: password.value, save: true, risk })
    else if (mode === 'add') {
      bridge.submit(init.promptId, { origin: credentialOrigin(site.value.trim()) ?? '', username: username.value, password: password.value, save: true, risk })
    } else bridge.submit(init.promptId, { username: username.value, password: password.value, save: saving, risk: saving ? risk : 'normal' })
    // Nothing typed stays in this page once it is handed over.
    username.value = ''
    password.value = ''
  }
  password.addEventListener('input', () => { if (mode !== 'edit') enter.disabled = password.value === '' })
  site.addEventListener('input', () => { error.hidden = true })
  panel.addEventListener('submit', event => {
    event.preventDefault()
    if (mode === 'add' && credentialOrigin(site.value.trim()) === null) {
      error.textContent = s.badOrigin
      error.hidden = false
      site.focus()
      return
    }
    if (password.value !== '' || mode === 'edit') finish(true)
  })
  cancel.addEventListener('click', () => finish(false))
  close.addEventListener('click', () => finish(false))
  shell.addEventListener('keydown', event => {
    if (event.key === 'Escape') finish(false)
  })

  root.replaceChildren(shell)
  if (mode === 'add') site.focus()
  else if (mode === 'edit') password.focus()
  else (username.value === '' ? username : password).focus()
}

function hostOf(origin: string): string {
  try {
    return new URL(origin).host
  } catch {
    return origin
  }
}

const bridge = (window as unknown as { navideCredentialPrompt?: CredentialPromptBridge }).navideCredentialPrompt
if (bridge) {
  document.head.append(element('style', { textContent: CREDENTIAL_PROMPT_STYLE }))
  const root = document.getElementById('app') ?? document.body
  root.replaceChildren()
  bridge.ready(init => mountCredentialPrompt(root, bridge, init))
}
