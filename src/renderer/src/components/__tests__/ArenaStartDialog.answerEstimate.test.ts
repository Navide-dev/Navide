// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import ArenaStartDialog from '../ArenaStartDialog.vue'
import type { ArenaEstimate } from '../../lib/arena'

// Ask several, P2: the estimate is advice. A row near its quota shows the
// account the failover ranking would pick and one click takes it; going over
// the budget says so, and the send button stays enabled (plan c2c210; the
// commander's rule: suggest, never stop the user).

const modelArgs = (m: string) => `--model ${m}`
const specs = [{ agentKey: 'claude', label: 'Claude Code', modelArgs }, { agentKey: 'codex', label: 'Codex', modelArgs }]

function estimate(over: boolean): ArenaEstimate {
  const row = (index: number, level: 'ok' | 'warn') => ({
    index, agent: 'claude', model: '', account: '__default__', input_tokens: 12_010, output_tokens: 1500,
    from_history: false, usd: 0.1, quota: { used_pct: level === 'warn' ? 86 : 20, level, exhausted: false },
    suggest_account: level === 'warn' ? 'spare' : null,
    accounts: [{ slot_id: '__default__', name: 'Main' }, { slot_id: 'spare', name: 'Spare' }],
  })
  return { candidates: [row(0, 'warn'), row(1, 'ok')], total_tokens: 27_020, total_usd: 0.2, unpriced: 0, budget_usd: 0.1, over_budget: over }
}

describe('ArenaStartDialog – answer mode estimate', () => {
  let wrapper: VueWrapper
  afterEach(() => wrapper?.unmount())

  async function mountWith(over: boolean) {
    vi.useFakeTimers()
    const est = vi.fn().mockResolvedValue(estimate(over))
    wrapper = mount(ArenaStartDialog as never, {
      attachTo: document.body,
      props: { open: true, workspace: '/w', agentSpecs: specs, answerEnabled: true, codeEnabled: false, prefill: { mode: 'answer', task: 'Which DB?' }, estimate: est } as never,
      global: { mocks: { $t: (k: string, a?: Record<string, unknown>) => (a?.name ? `${k}:${a.name}` : k) }, directives: { truncate: {} } },
    })
    await vi.advanceTimersByTimeAsync(500)
    vi.useRealTimers()
    await flushPromises()
    return est
  }

  it('asks for an estimate of the lineup and colours a row near its quota', async () => {
    const est = await mountWith(false)
    expect(est).toHaveBeenCalled()
    const sent = est.mock.calls.at(-1)?.[0] as { task: string; candidates: { agent: string; model: string; account: string }[] }
    expect(sent.task).toBe('Which DB?')
    expect(sent.candidates.map((c) => [c.agent, c.account])).toEqual([['claude', ''], ['claude', ''], ['claude', '']])
    const quotas = document.querySelectorAll('[data-testid="arena-answerer-quota"]')
    expect(quotas[0].classList.contains('lv-warn')).toBe(true)
    expect(quotas[1].classList.contains('lv-ok')).toBe(true)
  })

  it('takes the suggested account with one click and sends it with the row', async () => {
    await mountWith(false)
    const suggest = document.querySelector<HTMLButtonElement>('[data-testid="arena-answerer-suggest"]')!
    expect(suggest.textContent).toContain('arena.answer.suggest-account:Spare')
    suggest.click()
    await flushPromises()
    document.querySelector<HTMLButtonElement>('[data-testid="arena-start"]')!.click()
    const req = (wrapper.emitted('start')?.[0]?.[0]) as { answerers: { account: string; estTokens: number }[] }
    expect(req.answerers[0].account).toBe('spare')
    expect(req.answerers[0].estTokens).toBe(13_510)
  })

  it('says when the estimate is over the budget but still lets the user send', async () => {
    await mountWith(true)
    expect(document.querySelector('[data-testid="arena-estimate-over"]')).not.toBeNull()
    const send = document.querySelector<HTMLButtonElement>('[data-testid="arena-start"]')!
    expect(send.disabled).toBe(false)
    send.click()
    expect(wrapper.emitted('start')).toHaveLength(1)
  })
})
