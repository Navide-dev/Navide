// Shared view of every VM acceptance probe. It is what makes a probe call a
// *user* call: C2 network, G6 Git accounts, G7 share and P6 aiCli refuse
// agent initiators, and a view's calls are the user's.
//
// Every 3 s it asks the backend for the plan (probe.plan). When the driver
// has written probe-config.json with a new runId, it runs each step in order:
//   kind "capability" -> window.nav.callCapability(ns, method, args) from this view
//   anything else     -> backend probe.step (native, bridge or ws), a user call
// ("$ref:" args are filled from earlier results; "appendRules" builds a
// ui.writeKeybindings proposal from the file "appendTo" names; "concurrent: n"
// sends n copies at once and records every answer), and hands the results to probe.save, which writes probe-results.json in the
// backend's data directory for the driver to collect.
window.nav.ready()
const out = document.getElementById('out')
const stateEl = document.getElementById('state')
let lastRun = null
let running = false

const id = () => crypto.randomUUID()
async function backend(name, args, timeoutMs) {
  try {
    return await window.nav.callBackend(id(), name, args, timeoutMs)
  } catch (error) {
    return { ok: false, error: { code: error && error.code ? error.code : 'VIEW_THROW', message: String(error) } }
  }
}
async function capability(ns, method, args) {
  try {
    return await window.nav.callCapability(ns, method, args || {})
  } catch (error) {
    return { ok: false, error: { code: error && error.code ? error.code : 'VIEW_THROW', message: String(error) } }
  }
}
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

// "$ref:<label>.<path>" in a step's args is replaced by that field of an
// earlier step's value, e.g. "$ref:add.account.id" (G6 bind after add).
function resolveRefs(value, done) {
  if (typeof value === 'string' && value.startsWith('$ref:')) {
    const [label, ...path] = value.slice(5).split('.')
    let v = (done.find((r) => r.label === label) || {}).value
    for (const k of path) v = v == null ? v : v[k]
    return v === undefined ? null : v
  }
  if (Array.isArray(value)) return value.map((v) => resolveRefs(v, done))
  if (value && typeof value === 'object') return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, resolveRefs(v, done)]))
  return value
}

// G7: the current keybindings content plus the step's rules, the whole file
// as ui.writeKeybindings wants it (existing rules unchanged, new ones added).
function withRules(content, rules) {
  const text = typeof content === 'string' && content.trim() ? content : '[]'
  try {
    const list = JSON.parse(text)
    if (Array.isArray(list)) return JSON.stringify(list.concat(rules), null, 2)
  } catch { /* JSONC: insert before the closing bracket */ }
  const end = text.lastIndexOf(']')
  const body = text.slice(0, end).trimEnd()
  const sep = /\[\s*$/.test(body) ? '' : ','
  return body + sep + '\n' + rules.map((r) => JSON.stringify(r)).join(',\n') + '\n' + text.slice(end)
}

const capRecord = (label, r) => ({ label, ok: !!r.ok, code: r.error ? r.error.code : undefined, message: r.error ? r.error.message : undefined, value: r.result })

async function runStep(rawStep, done) {
  const step = resolveRefs(rawStep, done)
  if (step.appendRules) step.args = { ...(step.args || {}), content: withRules(step.appendTo, step.appendRules) }
  const started = Date.now()
  let rec
  if (step.kind === 'capability' && step.concurrent > 1) {
    const all = await Promise.all(Array.from({ length: step.concurrent }, () => capability(step.ns, step.method, step.args)))
    rec = { label: step.label, ok: all.some((r) => r.ok), answers: all.map((r) => capRecord(step.label, r)) }
  } else if (step.kind === 'capability') {
    rec = capRecord(step.label, await capability(step.ns, step.method, step.args))
  } else {
    const r = await backend('probe.step', { step }, (step.timeoutMs || 30000) + 5000)
    rec = r.ok ? r.result : { label: step.label, ok: false, code: r.error ? r.error.code : 'NO_ANSWER', message: r.error ? r.error.message : undefined, transport: 'backend-call' }
  }
  rec.ms = Date.now() - started
  return rec
}

async function tick() {
  if (running) return
  const plan = await backend('probe.plan', {}, 10000)
  if (!plan.ok) { stateEl.textContent = 'probe.plan failed: ' + JSON.stringify(plan.error); return }
  const cfg = plan.result && plan.result.config
  if (!cfg || cfg.runId === lastRun) return
  running = true
  lastRun = cfg.runId
  const results = []
  stateEl.textContent = 'running ' + cfg.runId
  for (const step of cfg.steps || []) {
    const times = step.repeat || 1
    for (let i = 0; i < times; i++) {
      const rec = await runStep(step, results)
      if (times > 1) rec.attempt = i + 1
      results.push(rec)
      out.textContent = JSON.stringify(results, null, 1)
      if (step.pauseMs) await sleep(step.pauseMs)
    }
  }
  const saved = await backend('probe.save', { runId: cfg.runId, finishedAt: new Date().toISOString(), results }, 15000)
  stateEl.textContent = 'done ' + cfg.runId + (saved.ok ? '' : ' (save failed: ' + JSON.stringify(saved.error) + ')')
  // A probe whose backend is meant to stop (crash) cannot save; the view also
  // leaves the results in the page for the driver to read over CDP.
  document.body.dataset.probeRun = cfg.runId
  document.body.dataset.probeResults = JSON.stringify(results)
  running = false
}
setInterval(() => { void tick() }, 3000)
void tick()
