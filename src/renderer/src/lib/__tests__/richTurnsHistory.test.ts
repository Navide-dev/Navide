// mergeHistory: turns read back from the CLI's log (`rich.history`) merged
// with the turns the window saw live — no duplicates, ids kept so nothing
// re-renders or jumps, earlier pages in front.
import { describe, expect, it } from 'vitest'
import { applyActivity, mergeHistory, RICH_TURNS_MAX, type HistoryTurn, type RichTurn } from '../richTurns'

const h = (index: number, prompt: string, reply: string): HistoryTurn => ({ index, prompt, reply })

function live(...pairs: Array<[string, string]>): RichTurn[] {
  const turns: RichTurn[] = []
  for (const [prompt, reply] of pairs) {
    if (prompt) applyActivity(turns, { event_type: 'agent_active', detail: 'user', text: prompt })
    if (reply) applyActivity(turns, { event_type: 'turn_complete', text: reply })
  }
  return turns
}

describe('mergeHistory', () => {
  it('fills an empty view with the page, each turn tagged with its log index', () => {
    const next = mergeHistory([], [h(3, 'a', 'A'), h(4, 'b', 'B')], 'newest')
    expect(next.map((t) => [t.seq, t.prompt, t.reply])).toEqual([[3, 'a', 'A'], [4, 'b', 'B']])
  })

  it('does not repeat a turn seen live, and keeps its id', () => {
    const current = live(['a', 'A'], ['b', 'B'])
    const next = mergeHistory(current, [h(0, 'old', 'OLD'), h(1, 'a', 'A'), h(2, 'b', 'B')], 'newest')
    expect(next.map((t) => t.prompt)).toEqual(['old', 'a', 'b'])
    expect(next[1].id).toBe(current[0].id)
    expect(next[2].id).toBe(current[1].id)
  })

  it('keeps live turns that came in after the read, after it', () => {
    const current = live(['a', 'A'], ['new', 'NEW'])
    const next = mergeHistory(current, [h(0, 'a', 'A')], 'newest')
    expect(next.map((t) => [t.seq, t.prompt])).toEqual([[0, 'a'], [undefined, 'new']])
  })

  it('pairs a turn whose reply only one side has seen yet, taking the reply', () => {
    const running = live(['a', ''])
    expect(mergeHistory(running, [h(0, 'a', 'A')], 'newest').map((t) => [t.prompt, t.reply])).toEqual([['a', 'A']])
    const done = live(['a', 'A'])
    const next = mergeHistory(done, [h(0, 'a', '')], 'newest')
    expect(next.map((t) => [t.prompt, t.reply])).toEqual([['a', 'A']])
    expect(next[0].id).toBe(done[0].id)
  })

  it('pairs repeated prompts in order, one to one', () => {
    const current = live(['continue', 'one'], ['continue', 'two'])
    const next = mergeHistory(current, [h(0, 'continue', 'one'), h(1, 'continue', 'two')], 'newest')
    expect(next.map((t) => t.reply)).toEqual(['one', 'two'])
    expect(next.map((t) => t.id)).toEqual(current.map((t) => t.id))
  })

  it('a reload of the same log changes nothing it shows', () => {
    const first = mergeHistory([], [h(0, 'a', 'A'), h(1, 'b', 'B')], 'newest')
    const again = mergeHistory(first, [h(0, 'a', 'A'), h(1, 'b', 'B')], 'newest')
    expect(again[0]).toBe(first[0])
    expect(again[1]).toBe(first[1])
  })

  it('a reload keeps earlier pages in front of the newest one', () => {
    const shown = mergeHistory(mergeHistory([], [h(5, 'e', 'E')], 'newest'), [h(3, 'c', 'C'), h(4, 'd', 'D')], 'older', 100)
    const next = mergeHistory(shown, [h(5, 'e', 'E'), h(6, 'f', 'F')], 'newest', 100)
    expect(next.map((t) => t.seq)).toEqual([3, 4, 5, 6])
  })

  it('puts an earlier page in front, skipping what is already there', () => {
    const shown = mergeHistory([], [h(2, 'c', 'C'), h(3, 'd', 'D')], 'newest')
    const next = mergeHistory(shown, [h(0, 'a', 'A'), h(1, 'b', 'B'), h(2, 'c', 'C')], 'older', 100)
    expect(next.map((t) => t.seq)).toEqual([0, 1, 2, 3])
    expect(next[2]).toBe(shown[0])
  })

  it('holds at most maxTurns, dropping the oldest', () => {
    const page = Array.from({ length: RICH_TURNS_MAX + 5 }, (_, i) => h(i, `p${i}`, `r${i}`))
    const next = mergeHistory([], page, 'newest')
    expect(next).toHaveLength(RICH_TURNS_MAX)
    expect(next[0].seq).toBe(5)
  })

  it('carries a cut reply\'s mark', () => {
    const next = mergeHistory([], [{ index: 0, prompt: '', reply: 'x', truncated: true }], 'newest')
    expect(next[0].truncated).toBe(true)
  })
})

// The watcher lags the file it watches: a turn the read already folded in
// can be re-sent live right after it. The prompt's logged time plus its text
// is the turn's identity on both sides.
describe('history read racing the live stream', () => {
  const T0 = '2026-11-29T10:00:00.000Z'
  const T1 = '2026-11-29T10:05:00.000Z'
  const call = { kind: 'tool_call' as const, id: 'c1', name: 'Bash', input: 'ls' }
  const out = { kind: 'tool_result' as const, id: 'c1', output: 'a.txt' }
  const read = (): HistoryTurn => ({ index: 0, prompt: 'go', reply: 'done', started_at: T0, steps: [call, out] })

  function resend(turns: RichTurn[], at = T0): void {
    applyActivity(turns, { event_type: 'agent_active', detail: 'user', text: 'go', timestamp: at })
    applyActivity(turns, { event_type: 'agent_active', entries: [call] })
    applyActivity(turns, { event_type: 'agent_active', entries: [out] })
    applyActivity(turns, { event_type: 'turn_complete', text: 'done' })
  }

  it('a turn re-sent after the read shows once, steps not doubled', () => {
    const turns = mergeHistory([], [read()], 'newest')
    resend(turns)
    expect(turns).toHaveLength(1)
    expect(turns[0].steps).toEqual([call, out])
    expect(turns[0].replayAt).toBeUndefined()
  })

  it('a re-sent turn the read caught mid-turn picks up what came after', () => {
    const turns = mergeHistory([], [{ index: 0, prompt: 'go', reply: '', started_at: T0, steps: [call] }], 'newest')
    resend(turns)
    expect(turns).toHaveLength(1)
    expect(turns[0].steps).toEqual([call, out])
    expect(turns[0].reply).toBe('done')
  })

  it('↻ clears a copy an earlier build left behind', () => {
    const turns = mergeHistory([], [read()], 'newest')
    // What the list looked like before the fix: the re-sent turn as a second one.
    turns.push({ id: 9999, prompt: 'go', reply: 'done', startedAt: T0 })
    const next = mergeHistory(turns, [read()], 'newest')
    expect(next.map((t) => t.prompt)).toEqual(['go'])
  })

  it('a newer turn with the same prompt is not eaten', () => {
    const turns = mergeHistory([], [read()], 'newest')
    resend(turns, T1)
    expect(turns.map((t) => [t.prompt, t.startedAt])).toEqual([['go', T0], ['go', T1]])
    const next = mergeHistory(turns, [read()], 'newest')
    expect(next.map((t) => [t.seq, t.startedAt])).toEqual([[0, T0], [undefined, T1]])
  })

  it('a live turn with the same prompt but another time is not paired with the read', () => {
    const turns: RichTurn[] = []
    applyActivity(turns, { event_type: 'agent_active', detail: 'user', text: 'go', timestamp: T1 })
    const next = mergeHistory(turns, [read()], 'newest')
    expect(next.map((t) => [t.seq, t.startedAt])).toEqual([[0, T0], [undefined, T1]])
  })

  it('new steps after a replayed turn ended open a turn of their own', () => {
    const turns = mergeHistory([], [read()], 'newest')
    resend(turns)
    applyActivity(turns, { event_type: 'agent_active', entries: [{ kind: 'text', text: 'later' }] })
    expect(turns).toHaveLength(2)
    expect(turns[0].steps).toEqual([call, out])
  })
})
