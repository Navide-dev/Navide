// A turn's steps (tool calls, their output, mid-turn words, images) as the
// live agent.activity stream carries them — the same fold the backend uses
// for a log read back, so the two merge without repeats.
import { describe, expect, it } from 'vitest'
import { applyActivity, mergeHistory, RICH_STEPS_MAX_CHARS, type RichTurn } from '../richTurns'

const call = { kind: 'tool_call', id: 't1', name: 'Bash', input: '{"command":"ls"}' }
const result = { kind: 'tool_result', id: 't1', output: 'a.py' }

describe('applyActivity – steps', () => {
  it('puts tool calls and their output in the open turn, between prompt and reply', () => {
    const turns: RichTurn[] = []
    applyActivity(turns, { event_type: 'agent_active', detail: 'user', text: 'list', entries: [{ kind: 'prompt', text: 'list' }] })
    applyActivity(turns, { event_type: 'agent_active', detail: 'assistant', text: '', entries: [{ kind: 'text', text: 'Looking.' }, call] })
    applyActivity(turns, { event_type: 'agent_active', detail: 'user', text: '', entries: [result] })
    applyActivity(turns, { event_type: 'turn_complete', text: 'One file.' })
    expect(turns).toHaveLength(1)
    expect(turns[0]).toMatchObject({ prompt: 'list', reply: 'One file.' })
    expect(turns[0].steps).toEqual([{ kind: 'text', text: 'Looking.' }, call, result])
    expect(turns[0].promptFull).toBeUndefined()
  })

  it('keeps the full prompt when the 500-char copy is cut', () => {
    const turns: RichTurn[] = []
    const full = 'p'.repeat(800)
    applyActivity(turns, { event_type: 'agent_active', detail: 'user', text: full.slice(0, 500), entries: [{ kind: 'prompt', text: full }] })
    expect(turns[0].promptFull).toBe(full)
  })

  it('does not show a reply twice when the vendor logged it as a step too', () => {
    const turns: RichTurn[] = []
    applyActivity(turns, { event_type: 'agent_active', detail: 'user_message', text: 'go' })
    applyActivity(turns, { event_type: 'agent_active', detail: 'agent_message', text: '', entries: [{ kind: 'text', text: 'Done.' }] })
    applyActivity(turns, { event_type: 'turn_complete', text: 'Done.' })
    expect(turns[0].steps).toEqual([])
  })

  it('replaces the open turn rather than mutating it, so a view sees the change', () => {
    const turns: RichTurn[] = []
    applyActivity(turns, { event_type: 'agent_active', detail: 'user', text: 'go' })
    const before = turns[0]
    applyActivity(turns, { event_type: 'agent_active', detail: 'assistant', entries: [call] })
    expect(turns[0]).not.toBe(before)
    expect(turns[0].id).toBe(before.id)
    expect(before.steps).toBeUndefined()
  })

  it('keeps a turn\'s latest steps within its budget and counts the rest', () => {
    const turns: RichTurn[] = []
    applyActivity(turns, { event_type: 'agent_active', detail: 'user', text: 'go' })
    const big = { kind: 'tool_result', id: 'x', output: 'z'.repeat(RICH_STEPS_MAX_CHARS / 2) }
    for (let i = 0; i < 4; i++) applyActivity(turns, { event_type: 'agent_active', detail: 'user', text: '', entries: [big] })
    expect(turns[0].steps!.length).toBeLessThan(4)
    expect(turns[0].stepsDropped).toBe(4 - turns[0].steps!.length)
  })

  it('ignores unknown or malformed entries', () => {
    const turns: RichTurn[] = []
    expect(applyActivity(turns, { event_type: 'agent_active', detail: 'assistant', entries: [{ kind: 'nope' }, null, 'x'] })).toBe(false)
  })
})

describe('mergeHistory – steps', () => {
  it('takes the steps read back for a turn seen live without them', () => {
    const turns: RichTurn[] = []
    applyActivity(turns, { event_type: 'agent_active', detail: 'user', text: 'list' })
    applyActivity(turns, { event_type: 'turn_complete', text: 'One file.' })
    const next = mergeHistory(turns, [{ index: 0, prompt: 'list', reply: 'One file.', steps: [call as never, result as never], prompt_full: 'list!' }], 'newest')
    expect(next[0].id).toBe(turns[0].id)
    expect(next[0].steps).toEqual([call, result])
    expect(next[0].promptFull).toBe('list!')
  })

  it('keeps the live steps when the read predates the latest ones', () => {
    const turns: RichTurn[] = []
    applyActivity(turns, { event_type: 'agent_active', detail: 'user', text: 'list' })
    applyActivity(turns, { event_type: 'agent_active', detail: 'assistant', entries: [call] })
    applyActivity(turns, { event_type: 'agent_active', detail: 'user', entries: [result] })
    const next = mergeHistory(turns, [{ index: 0, prompt: 'list', reply: '', steps: [call as never] }], 'newest')
    expect(next[0].steps).toEqual([call, result])
  })
})
