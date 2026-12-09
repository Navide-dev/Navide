import { describe, expect, it } from 'vitest'
import {
  diagnosePane,
  missedMessageList,
  rescueAllowed,
  screenSaysWorkDone,
  screenShowsCliExited,
  MISSED_STALE_MS,
  RESCUE_MAX_ATTEMPTS,
  RESCUE_WINDOW_MS,
  type RescueInput,
} from '../paneRescue'

const healthy: RescueInput = {
  status: 'idle',
  hasPty: true,
  deadBefore: false,
  accountDialog: false,
  staleLimitMenu: false,
  loginExpired: false,
  wrongAccount: false,
  queued: 0,
  deliveryOpen: true,
  realized: true,
  updatePrompt: 'none',
  trustPrompt: 'none',
  quotaOut: false,
  hungSince: null,
  liveWork: false,
  taskDone: false,
}

describe('diagnosePane', () => {
  it('finds nothing on a healthy pane', () => {
    expect(diagnosePane(healthy)).toEqual({ problems: [], remedies: [], needsUser: [], waiting: [], suggestClose: false })
  })

  // A placeholder has no CLI on purpose: it is never stuck and never woken.
  it('leaves a placeholder alone, whatever its badge says', () => {
    expect(diagnosePane({ ...healthy, realized: false, hasPty: false, status: 'exited' }).problems).toEqual([])
  })

  it('reopens a CLI that exited', () => {
    const d = diagnosePane({ ...healthy, status: 'exited', hasPty: false })
    expect(d.problems).toEqual(['exited'])
    expect(d.remedies).toEqual(['reopen'])
    expect(d.suggestClose).toBe(false)
  })

  // 12-09: panes whose work was reported done were closed, not revived.
  it('suggests closing an exited pane whose work is done instead of reviving it', () => {
    const d = diagnosePane({ ...healthy, status: 'exited', hasPty: false, taskDone: true })
    expect(d.suggestClose).toBe(true)
    expect(d.remedies).toEqual([])
  })

  it('never suggests closing while messages still wait for the pane', () => {
    const d = diagnosePane({ ...healthy, status: 'exited', hasPty: false, taskDone: true, queued: 2 })
    expect(d.suggestClose).toBe(false)
    expect(d.remedies).toEqual(['reopen'])
  })

  it('answers the account dialog through its own path', () => {
    expect(diagnosePane({ ...healthy, accountDialog: true }).remedies).toEqual(['answer-dialog'])
  })

  it('skips a known update menu, and asks about one it only suspects', () => {
    expect(diagnosePane({ ...healthy, updatePrompt: 'known' }).remedies).toEqual(['skip-update'])
    const suspect = diagnosePane({ ...healthy, updatePrompt: 'suspect' })
    expect(suspect.remedies).toEqual([])
    expect(suspect.needsUser).toEqual(['update-prompt'])
  })

  it('accepts trust for the pane\'s own folder only', () => {
    expect(diagnosePane({ ...healthy, trustPrompt: 'own-folder' }).remedies).toEqual(['accept-trust'])
    expect(diagnosePane({ ...healthy, trustPrompt: 'other-folder' }).needsUser).toEqual(['trust-folder'])
  })

  it('asks the user about an expired login', () => {
    const d = diagnosePane({ ...healthy, loginExpired: true })
    expect(d.needsUser).toEqual(['login-expired'])
    expect(d.remedies).toEqual([])
  })

  it('waits out a real quota stop rather than calling it stuck', () => {
    const d = diagnosePane({ ...healthy, quotaOut: true })
    expect(d.problems).toEqual(['quota'])
    expect(d.waiting).toEqual(['quota'])
    expect(d.remedies).toEqual([])
    expect(d.needsUser).toEqual([])
  })

  it('reopens a pane busy with no sign of life, unless commands still run in it', () => {
    expect(diagnosePane({ ...healthy, status: 'running', hungSince: 1 }).remedies).toEqual(['reopen'])
    const live = diagnosePane({ ...healthy, status: 'running', hungSince: 1, liveWork: true })
    expect(live.remedies).toEqual([])
    expect(live.needsUser).toEqual(['hung-busy'])
  })

  it('keeps G4\'s own findings and remedies', () => {
    expect(diagnosePane({ ...healthy, staleLimitMenu: true }).remedies).toEqual(['leave-menu'])
    expect(diagnosePane({ ...healthy, queued: 1 }).remedies).toEqual(['pump'])
  })

  it('lists a still-starting CLI as waiting', () => {
    expect(diagnosePane({ ...healthy, status: 'starting' }).waiting).toEqual(['still-starting'])
  })
})

describe('missedMessageList', () => {
  const now = 10 * 60 * 60_000
  it('drops repeats of the same message from the same sender, keeping the latest', () => {
    const list = missedMessageList([
      { key: 'a', from: 'Navide指揮', text: 'deploy  now', at: now - 1000, status: 'failed' },
      { key: 'b', from: 'Navide指揮', text: 'deploy now', at: now - 500, status: 'queued' },
      { key: 'c', from: 'telegram:neil', text: 'deploy now', at: now - 400, status: 'queued' },
    ], now)
    expect(list.map((m) => [m.key, m.count])).toEqual([['b', 2], ['c', 1]])
  })

  it('marks an old message as possibly out of date, never drops it', () => {
    const list = missedMessageList([
      { key: 'old', from: 'x', text: 'one', at: now - MISSED_STALE_MS - 1, status: 'failed' },
      { key: 'new', from: 'x', text: 'two', at: now - 1, status: 'failed' },
    ], now)
    expect(list.map((m) => [m.key, m.stale])).toEqual([['old', true], ['new', false]])
  })

  it('orders oldest first', () => {
    const list = missedMessageList([
      { key: '2', from: 'x', text: 'b', at: 20, status: 'failed' },
      { key: '1', from: 'x', text: 'a', at: 10, status: 'queued' },
    ], 30)
    expect(list.map((m) => m.key)).toEqual(['1', '2'])
  })
})

describe('rescueAllowed', () => {
  it('backs off after repeated rescues of the same pane within the window', () => {
    const now = RESCUE_WINDOW_MS * 3
    const tries = Array.from({ length: RESCUE_MAX_ATTEMPTS }, (_, i) => now - 1000 * (i + 1))
    expect(rescueAllowed(tries.slice(1), now)).toBe(true)
    expect(rescueAllowed(tries, now)).toBe(false)
    expect(rescueAllowed(tries.map((t) => t - RESCUE_WINDOW_MS), now)).toBe(true)
  })
})

describe('screenSaysWorkDone', () => {
  it('reads a report as the last thing the pane did', () => {
    expect(screenSaysWorkDone('done\n---MSG-START--- to: x\nok\n---MSG-END---\n\nResume this session with: claude --resume abc\n[session] Process exited with code 0\n')).toBe(true)
  })
  it('does not when the pane went on after its report', () => {
    expect(screenSaysWorkDone('---MSG-END---\n> next task\nworking on it')).toBe(false)
    expect(screenSaysWorkDone('no report here')).toBe(false)
  })
})

describe('screenShowsCliExited', () => {
  // 12-09 09:35, 發版準備-0255-續 (pane 4db0454d): the CLI exited after a
  // message, no error printed, and the pane read busy / waiting for 50 minutes.
  it('reads the exit banner as a CLI that is gone', () => {
    const tail = 'some answer\n\nResume this session with:\nclaude --resume 0f3c2a1b-aaaa-bbbb-cccc-111122223333\n'
    expect(screenShowsCliExited(tail)).toBe(true)
    expect(screenShowsCliExited('done\nResume this session with: claude --resume abc\n[session] Process exited with code 0\n')).toBe(true)
    expect(screenShowsCliExited('Resume this session with: claude --resume abc\nneil@host ~ %\n')).toBe(true)
  })
  it('does not when a CLI came back after the banner', () => {
    expect(screenShowsCliExited('Resume this session with: claude --resume abc\n> hello\n✻ Working')).toBe(false)
    expect(screenShowsCliExited('nothing here')).toBe(false)
  })
})

describe('diagnosePane on a CLI that is gone behind a busy badge', () => {
  it('calls it exited and reopens it on its own session', () => {
    const d = diagnosePane({ ...healthy, status: 'waiting', hasPty: false })
    expect(d.problems).toEqual(['exited'])
    expect(d.remedies).toEqual(['reopen'])
  })
})
