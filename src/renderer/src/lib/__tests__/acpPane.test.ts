import { describe, expect, it } from 'vitest'
import {
  ACP_PART_MAX,
  acpDisplayStatus,
  acpMessagingHoldKey,
  acpTerminalStatus,
  applyAcpUpdate,
  guardNotice,
  DIFF_MATCH_MAX_CELLS,
  diffStat,
  displayPath,
  lineDiff,
  modeName,
  modesFromSession,
  permissionFromEvent,
  planProgress,
  transcriptText,
  type TranscriptEntry,
} from '../acpPane'

describe('acpDisplayStatus', () => {
  it('maps the agent states onto the badge words', () => {
    expect(acpDisplayStatus('none', 0)).toBe('starting')
    expect(acpDisplayStatus('starting', 0)).toBe('starting')
    expect(acpDisplayStatus('idle', 0)).toBe('idle')
    expect(acpDisplayStatus('running', 0)).toBe('running')
    expect(acpDisplayStatus('exited', 0)).toBe('exited')
    expect(acpDisplayStatus('failed', 0)).toBe('error')
  })

  it('reads cancelling as running: still busy, no status of its own (decided 2026-10-23)', () => {
    expect(acpDisplayStatus('cancelling', 0)).toBe('running')
  })

  it('parks the pane on the user while a permission request is open', () => {
    expect(acpDisplayStatus('running', 1)).toBe('awaiting')
    expect(acpDisplayStatus('cancelling', 2)).toBe('awaiting')
    // A process that is gone is not waiting on anyone.
    expect(acpDisplayStatus('exited', 1)).toBe('exited')
  })
})

describe('acpTerminalStatus', () => {
  it('is running for as long as the agent process is up, turn or not', () => {
    expect(acpTerminalStatus('idle')).toBe('running')
    expect(acpTerminalStatus('running')).toBe('running')
    expect(acpTerminalStatus('cancelling')).toBe('running')
    expect(acpTerminalStatus('starting')).toBe('starting')
    expect(acpTerminalStatus('exited')).toBe('exited')
    expect(acpTerminalStatus('failed')).toBe('error')
  })
})

describe('acpMessagingHoldKey (risk 2: an ACP pane must not read busy forever)', () => {
  it('lets an idle ACP pane take messages', () => {
    expect(acpMessagingHoldKey('idle')).toBeNull()
  })

  it('holds while a turn runs, while starting, and while parked or gone', () => {
    expect(acpMessagingHoldKey('running')).toBe('mid-turn')
    expect(acpMessagingHoldKey('starting')).toBe('starting')
    expect(acpMessagingHoldKey(undefined)).toBe('starting')
    expect(acpMessagingHoldKey('awaiting')).toBe('not-ready')
    expect(acpMessagingHoldKey('exited')).toBe('not-ready')
  })
})

describe('applyAcpUpdate / transcriptText', () => {
  it('joins consecutive chunks of one role and counts the text added', () => {
    const entries: TranscriptEntry[] = []
    expect(applyAcpUpdate(entries, { sessionUpdate: 'user_message_chunk', content: { type: 'text', text: 'hi' } })).toBe(2)
    applyAcpUpdate(entries, { sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'Hello' } })
    applyAcpUpdate(entries, { sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: ', world' } })

    // Chunks join the last part while it stays under ACP_PART_MAX.
    expect(entries).toEqual([{ role: 'user', parts: ['hi'] }, { role: 'agent', parts: ['Hello, world'] }])
    expect(transcriptText(entries)).toBe('> hi\nHello, world')
  })

  it('starts a new part once the last one would pass ACP_PART_MAX', () => {
    const entries: TranscriptEntry[] = []
    applyAcpUpdate(entries, { sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'a'.repeat(ACP_PART_MAX - 1) } })
    applyAcpUpdate(entries, { sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'b' } })
    applyAcpUpdate(entries, { sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'c' } })

    expect(entries[0].parts.map((p) => p.length)).toEqual([ACP_PART_MAX, 1])
  })

  it('never cuts text: a chunk longer than ACP_PART_MAX is kept whole', () => {
    const entries: TranscriptEntry[] = []
    const long = 'z'.repeat(ACP_PART_MAX * 3 + 7)
    applyAcpUpdate(entries, { sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'head ' } })
    expect(applyAcpUpdate(entries, { sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: long } })).toBe(long.length)

    expect(entries[0].parts).toEqual(['head ', long])
    expect(transcriptText(entries)).toBe(`head ${long}`)
  })

  it('keeps an unconfirmed prompt in the pane text (the agent may have it), and a refused one out', () => {
    const entries: TranscriptEntry[] = [
      { role: 'user', parts: ['maybe'], delivery: 'unconfirmed' },
      { role: 'user', parts: ['lost'], delivery: 'unsent' },
    ]
    applyAcpUpdate(entries, { sessionUpdate: 'user_message_chunk', content: { type: 'text', text: 'again' } })

    expect(entries).toHaveLength(3)
    expect(transcriptText(entries)).toBe('> maybe\n> again')
  })

  it('keeps one entry per tool call, updated in place', () => {
    const entries: TranscriptEntry[] = []
    applyAcpUpdate(entries, { sessionUpdate: 'tool_call', toolCallId: 't1', title: 'Read notes.md', status: 'pending' })
    applyAcpUpdate(entries, { sessionUpdate: 'tool_call_update', toolCallId: 't1', status: 'completed' })

    expect(entries).toEqual([{ role: 'tool', parts: ['Read notes.md'], toolCallId: 't1', status: 'completed' }])
  })

  it('leaves thoughts out of the text other features read, and ignores what it does not know', () => {
    const entries: TranscriptEntry[] = []
    applyAcpUpdate(entries, { sessionUpdate: 'agent_thought_chunk', content: { type: 'text', text: 'pondering' } })
    expect(applyAcpUpdate(entries, { sessionUpdate: 'plan', entries: [] })).toBe(0)
    expect(applyAcpUpdate(entries, null)).toBe(0)

    expect(entries).toHaveLength(1)
    expect(transcriptText(entries)).toBe('')
  })
})

describe('permissionFromEvent', () => {
  it('keeps the agent options as given, with their ids', () => {
    expect(permissionFromEvent({
      request_id: 'r1',
      toolCall: { title: 'Write notes.md' },
      options: [{ optionId: 'yes', name: 'Allow once', kind: 'allow_once' }, { name: 'no id' }],
    })).toEqual({
      requestId: 'r1',
      title: 'Write notes.md',
      options: [{ optionId: 'yes', name: 'Allow once', kind: 'allow_once' }],
    })
    expect(permissionFromEvent({ options: [] })).toBeNull()
  })
})

describe('guardNotice', () => {
  it('names a guarded call by its most serious topic and only the file name it touches', () => {
    expect(guardNotice(['credential-access'], { locations: [{ path: '/private/tmp/w/id_ed25519' }] }))
      .toEqual({ topic: 'secret', file: 'id_ed25519' })
    expect(guardNotice(['git-push', 'credential-exfil'], {})).toEqual({ topic: 'secret', file: '' })
    expect(guardNotice(['rm-outside-workspace'], { rawInput: { file_path: 'C:\\w\\old.log' } }))
      .toEqual({ topic: 'delete', file: 'old.log' })
  })

  it('falls back to a plain warning and drops the file name when it is not one file', () => {
    expect(guardNotice(['my-own-rule'], { locations: [{ path: '/a/x' }, { path: '/a/y' }] })).toEqual({ topic: 'risky', file: '' })
    expect(guardNotice(undefined, null)).toEqual({ topic: 'risky', file: '' })
  })
})

describe('applyAcpUpdate: plan, mode and file changes', () => {
  const plan = (...statuses: string[]) => ({
    sessionUpdate: 'plan',
    entries: statuses.map((status, i) => ({ content: `step ${i + 1}`, priority: 'medium', status })),
  })

  it('keeps one plan card per turn, replaced whole by each plan update', () => {
    const entries: TranscriptEntry[] = [{ role: 'user', parts: ['go'] }]
    expect(applyAcpUpdate(entries, plan('in_progress', 'pending'))).toBe(0)
    applyAcpUpdate(entries, { sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'working' } })
    applyAcpUpdate(entries, plan('completed', 'in_progress'))

    const cards = entries.filter((e) => e.role === 'plan')
    expect(cards).toHaveLength(1)
    expect(cards[0].plan).toEqual([
      { content: 'step 1', status: 'completed' },
      { content: 'step 2', status: 'in_progress' },
    ])
  })

  it('starts a new card in the next turn and leaves the earlier one as it was', () => {
    const entries: TranscriptEntry[] = [{ role: 'user', parts: ['one'] }]
    applyAcpUpdate(entries, plan('completed'))
    entries.push({ role: 'user', parts: ['two'] })
    applyAcpUpdate(entries, plan('pending', 'pending'))

    const cards = entries.filter((e) => e.role === 'plan')
    expect(cards.map((c) => c.plan?.length)).toEqual([1, 2])
  })

  it('draws no empty card, reads an unknown step status as pending and drops steps without text', () => {
    const entries: TranscriptEntry[] = []
    applyAcpUpdate(entries, { sessionUpdate: 'plan', entries: [] })
    expect(entries).toEqual([])
    applyAcpUpdate(entries, { sessionUpdate: 'plan', entries: [{ content: 'a', status: 'weird' }, { content: '' }, null] })
    expect(entries[0].plan).toEqual([{ content: 'a', status: 'pending' }])
  })

  it('marks a mode change and leaves plan and mode out of the pane text', () => {
    const entries: TranscriptEntry[] = []
    applyAcpUpdate(entries, { sessionUpdate: 'current_mode_update', currentModeId: 'plan' })
    applyAcpUpdate(entries, { sessionUpdate: 'current_mode_update' })
    applyAcpUpdate(entries, plan('pending'))
    applyAcpUpdate(entries, { sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'hi' } })

    expect(entries.filter((e) => e.role === 'mode').map((e) => e.modeId)).toEqual(['plan'])
    expect(transcriptText(entries)).toBe('hi')
  })

  it('keeps the files a tool call changes, and their later replacement', () => {
    const entries: TranscriptEntry[] = []
    applyAcpUpdate(entries, {
      sessionUpdate: 'tool_call', toolCallId: 't1', title: 'Edit a.ts', kind: 'edit', status: 'in_progress',
      content: [
        { type: 'content', content: { type: 'text', text: 'note' } },
        { type: 'diff', path: '/w/a.ts', oldText: 'a\n', newText: 'b\n' },
        { type: 'diff', path: '/w/new.ts', newText: 'x' },
        { type: 'diff', path: '', newText: 'no path' },
      ],
    })
    expect(entries[0].diffs).toEqual([
      { path: '/w/a.ts', oldText: 'a\n', newText: 'b\n' },
      { path: '/w/new.ts', oldText: null, newText: 'x' },
    ])

    applyAcpUpdate(entries, { sessionUpdate: 'tool_call_update', toolCallId: 't1', status: 'completed' })
    expect(entries[0].diffs).toHaveLength(2)
    expect(entries[0].status).toBe('completed')

    applyAcpUpdate(entries, { sessionUpdate: 'tool_call_update', toolCallId: 't1', content: [] })
    expect(entries[0].diffs).toBeUndefined()
  })

  it('adds no diffs to a call that sent none', () => {
    const entries: TranscriptEntry[] = []
    applyAcpUpdate(entries, { sessionUpdate: 'tool_call', toolCallId: 't1', title: 'Read', status: 'pending' })
    expect(entries[0]).not.toHaveProperty('diffs')
  })
})

describe('planProgress', () => {
  it('counts the steps done and names the one under way', () => {
    expect(planProgress([
      { content: 'a', status: 'completed' },
      { content: 'b', status: 'in_progress' },
      { content: 'c', status: 'pending' },
      { content: 'd', status: 'pending' },
    ])).toEqual({ done: 1, total: 4, current: 'b' })
    expect(planProgress([{ content: 'a', status: 'completed' }, { content: 'b', status: 'pending' }]).current).toBe('b')
    expect(planProgress([{ content: 'a', status: 'completed' }])).toEqual({ done: 1, total: 1, current: '' })
  })
})

describe('lineDiff / diffStat', () => {
  it('lists unchanged lines, removals and additions in order', () => {
    const lines = lineDiff('a\nb\nc\n', 'a\nB\nc\nd\n')
    expect(lines).toEqual([
      { op: ' ', text: 'a' },
      { op: '-', text: 'b' },
      { op: '+', text: 'B' },
      { op: ' ', text: 'c' },
      { op: '+', text: 'd' },
    ])
    expect(diffStat(lines)).toEqual({ added: 2, removed: 1 })
  })

  it('reads a created file as all additions', () => {
    expect(diffStat(lineDiff(null, 'x\ny'))).toEqual({ added: 2, removed: 0 })
    expect(lineDiff('', '')).toEqual([])
  })

  it('lists a change too big to match as removed then added, without losing a line', () => {
    const n = Math.ceil(Math.sqrt(DIFF_MATCH_MAX_CELLS)) + 1
    const before = Array.from({ length: n }, (_, i) => `old ${i}`).join('\n')
    const after = Array.from({ length: n }, (_, i) => `new ${i}`).join('\n')
    const lines = lineDiff(`same\n${before}\nend`, `same\n${after}\nend`)
    expect(lines[0]).toEqual({ op: ' ', text: 'same' })
    expect(lines[lines.length - 1]).toEqual({ op: ' ', text: 'end' })
    expect(diffStat(lines)).toEqual({ added: n, removed: n })
    expect(lines[1].op).toBe('-')
    expect(lines[n + 1].op).toBe('+')
  })
})

describe('displayPath / modes', () => {
  it('shows a file inside the pane folder relative to it, and any other as sent', () => {
    expect(displayPath('/work/src/a.ts', '/work')).toBe('src/a.ts')
    expect(displayPath('/work/src/a.ts', '/work/')).toBe('src/a.ts')
    expect(displayPath('/workshop/a.ts', '/work')).toBe('/workshop/a.ts')
    expect(displayPath('C:\\w\\a.ts', 'C:\\w')).toBe('a.ts')
    expect(displayPath('/work/a.ts', '')).toBe('/work/a.ts')
  })

  it('reads the modes of an acp.create answer and names a mode', () => {
    const offered = modesFromSession({
      currentModeId: 'ask',
      availableModes: [{ id: 'ask', name: 'Ask' }, { id: 'code' }, { name: 'no id' }],
    })
    expect(offered).toEqual({ current: 'ask', available: [{ id: 'ask', name: 'Ask' }, { id: 'code', name: 'code' }] })
    expect(modeName(offered.available, 'ask')).toBe('Ask')
    expect(modeName(offered.available, 'other')).toBe('other')
    expect(modesFromSession(undefined)).toEqual({ current: '', available: [] })
  })
})
