// The Formatted view of a CLI without a readable log: which panes are
// recorded, which injections are prompts, and what a turn added to the screen.
import { describe, expect, it } from 'vitest'
import { isRecordedPromptLabel, recordsScreenTurns, screenTurnText } from '../richScreenRecord'
import { applyActivity, mergeHistory, renderScreenText, type RichTurn } from '../richTurns'

describe('recordsScreenTurns', () => {
  it('records a CLI without a reader and any CLI out of its log’s reach', () => {
    expect(recordsScreenTurns({ agentKey: 'devin' })).toBe(true)
    expect(recordsScreenTurns({ agentKey: 'kiro' })).toBe(true)
    expect(recordsScreenTurns({ agentKey: 'claude', remote: { host: 'h' } })).toBe(true)
    expect(recordsScreenTurns({ agentKey: 'remote', sshRemote: { host: 'h' } })).toBe(true)
  })

  it('leaves a CLI whose log is read, and a plain terminal, alone', () => {
    expect(recordsScreenTurns({ agentKey: 'claude' })).toBe(false)
    expect(recordsScreenTurns({ agentKey: 'antigravity' })).toBe(false)
    expect(recordsScreenTurns({ agentKey: 'terminal' })).toBe(false)
    expect(recordsScreenTurns({})).toBe(false)
  })
})

describe('isRecordedPromptLabel', () => {
  it('keeps messages, kickoffs and roles; drops the commands Navide types to drive the CLI', () => {
    for (const label of ['agent-msg', 'kickoff:stage-1', 'role:Reviewer', 'skill-cast', 'agent-spawn']) {
      expect(isRecordedPromptLabel(label)).toBe(true)
    }
    for (const label of ['set-model', 'mcp-reconnect', 'login-fix', 'session-marker:abc', undefined, '']) {
      expect(isRecordedPromptLabel(label)).toBe(false)
    }
  })
})

describe('screenTurnText', () => {
  it('is what a CLI wrote below its earlier output, without the prompt echo', () => {
    const before = 'welcome\n> '
    const after = 'welcome\n> fix the build\n\nBuild fixed.\n2 files changed\n\n> '
    expect(screenTurnText(before, after, 'fix the build')).toBe('Build fixed.\n2 files changed')
  })

  it('keeps every line of a reply that shares nothing with the prompt', () => {
    expect(screenTurnText('a\nb', 'a\nb\nc\nd', 'something else')).toBe('c\nd')
  })

  it('is the lines a repainted screen did not show before', () => {
    const before = 'header\nold line 1\nold line 2\nstatus'
    const after = 'header\nnew answer\nsecond line\nstatus'
    expect(screenTurnText(before, after)).toBe('new answer\nsecond line')
  })

  it('is empty when the turn added nothing', () => {
    expect(screenTurnText('same\nscreen', 'same\nscreen')).toBe('')
  })
})

describe('screen turns in the rich view', () => {
  it('marks a reply recorded from the screen, live and read back', () => {
    const turns: RichTurn[] = []
    applyActivity(turns, { event_type: 'agent_active', detail: 'user', text: 'go', timestamp: 't1' })
    applyActivity(turns, { event_type: 'turn_complete', detail: 'screen', text: 'done' })
    expect(turns[0]).toMatchObject({ prompt: 'go', reply: 'done', screen: true })

    const read = mergeHistory([], [{ index: 3, prompt: 'go', reply: 'done', started_at: 't1', screen: true }], 'newest')
    expect(read[0]).toMatchObject({ seq: 3, screen: true })
    const merged = mergeHistory(turns, [{ index: 3, prompt: 'go', reply: 'done', started_at: 't1', screen: true }], 'newest')
    expect(merged).toHaveLength(1)
    expect(merged[0]).toMatchObject({ id: turns[0].id, seq: 3, screen: true })
  })

  it('shows screen text as it was, escaped', () => {
    expect(renderScreenText('<b>x</b>\n  y').html).toBe('<pre class="rich-screen">&lt;b&gt;x&lt;/b&gt;\n  y</pre>')
  })
})
