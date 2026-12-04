import { describe, expect, it } from 'vitest'
import {
  MSG_INTERRUPTED_PREFIX,
  isInjectedMessageText,
  renderInterruptedChildrenNotice,
} from '../agentMessaging'

describe('renderInterruptedChildrenNotice', () => {
  it('is labelled as something Navide injected', () => {
    const out = renderInterruptedChildrenNotice([{ name: 'worker-1', resumed: true }])
    expect(out.startsWith(MSG_INTERRUPTED_PREFIX)).toBe(true)
    // A reader echoing it back must not read as the parent's own words.
    expect(isInjectedMessageText(out)).toBe(true)
  })

  it('names each child and whether it came back', () => {
    const out = renderInterruptedChildrenNotice([
      { name: 'worker-1', resumed: true },
      { name: 'worker-2', resumed: false },
    ])
    expect(out).toContain('worker-1')
    expect(out).toContain('worker-2')
    expect(out).toMatch(/worker-1[^\n]*已接回/)
    expect(out).toMatch(/worker-2[^\n]*未接回/)
  })

  it('says the resumed children were not told to continue', () => {
    // Resuming only restores the conversation; continuing is the parent's call.
    const out = renderInterruptedChildrenNotice([{ name: 'worker-1', resumed: true }])
    expect(out).toContain('沒有自動續跑')
  })

  it('returns nothing for no children', () => {
    expect(renderInterruptedChildrenNotice([])).toBe('')
  })
})

describe('renderInterruptedChildrenNotice after a backend restart (H3)', () => {
  it('names the backend restart as the cause and keeps the relaunch text by default', () => {
    const children = [{ name: 'worker-1', resumed: true }, { name: 'worker-2', resumed: false }]
    const backend = renderInterruptedChildrenNotice(children, 'backend-restart')
    expect(backend).toContain('Navide 的後端重新啟動時')
    expect(backend.startsWith(MSG_INTERRUPTED_PREFIX)).toBe(true)
    expect(backend).toMatch(/worker-2[^\n]*未接回[^\n]*已結束/)
    expect(backend).toContain('沒有自動續跑')
    // The relaunch notice is unchanged.
    expect(renderInterruptedChildrenNotice(children)).toBe(renderInterruptedChildrenNotice(children, 'relaunch'))
    expect(renderInterruptedChildrenNotice(children)).toContain('— Navide 重新啟動時')
    expect(renderInterruptedChildrenNotice(children)).toMatch(/worker-2[^\n]*仍是還原佔位/)
  })
})

describe('renderInterruptedChildrenNotice names why a child was not resumed', () => {
  // 12-04 Windows report: two of ~25 panes stayed down after a relaunch under
  // load and the parent could not tell "over the cap" from "tried and failed".
  it('says over-limit, failed and crash-loop apart', () => {
    const out = renderInterruptedChildrenNotice([
      { name: 'w-over', resumed: false, reason: 'over-limit' },
      { name: 'w-failed', resumed: false, reason: 'failed' },
    ])
    expect(out).toMatch(/w-over[^\n]*仍是還原佔位[^\n]*上限[^\n]*沒有嘗試/)
    expect(out).toMatch(/w-failed[^\n]*背景重試 3 次仍沒有成功/)
    expect(out).toContain('open_target')
    const backend = renderInterruptedChildrenNotice(
      [{ name: 'w-loop', resumed: false, reason: 'crash-loop' }], 'backend-restart',
    )
    expect(backend).toMatch(/w-loop[^\n]*已結束[^\n]*反覆崩潰/)
    expect(backend).not.toContain('open_target')
  })

  it('says a queue timeout and a create timeout apart', () => {
    const out = renderInterruptedChildrenNotice([
      { name: 'w-queue', resumed: false, reason: 'queue-timeout' },
      { name: 'w-create', resumed: false, reason: 'create-timeout' },
    ])
    expect(out).toMatch(/w-queue[^\n]*排隊等候開啟逾時[^\n]*重試 3 次/)
    expect(out).toMatch(/w-create[^\n]*終端機建立逾時[^\n]*重試 3 次/)
  })

  it('tells the parent how to wake a placeholder only when one is left', () => {
    expect(renderInterruptedChildrenNotice([{ name: 'w', resumed: true }])).not.toContain('open_target')
  })
})

describe('the relaunch and backend-restart paths pass the reason', () => {
  it('hands failed and over-the-cap panes to the background retry', async () => {
    const { readFileSync } = await import('node:fs')
    const { resolve } = await import('node:path')
    const app = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
    // F: both waves hand what they left behind to the background retry and
    // tell parents only once it is over.
    expect(app).toContain("resumeLeftBehindInBackground(failed, overflow, false, (finals) => {")
    expect(app).toContain("notifyInterruptedOutcome(interruptedKids, 'relaunch', handedIn, finals)")
    expect(app).toContain("notifyInterruptedOutcome(kids, 'backend-restart', handedIn, outcome)")
    expect(app).toContain("for (const id of crashLooped) outcome.set(id, { resumed: false, id, reason: 'crash-loop' })")
  })
})
