import { describe, expect, it } from 'vitest'
import { RESTORE_ANSWER_TTL_MS, createRestoreAnswers, parseRestoreAnswer } from '../restoreScopeAnswers'

describe('parseRestoreAnswer', () => {
  it('reads the chat\'s pick for a workspace', () => {
    expect(parseRestoreAnswer({ workspace_path: '/ws', selection: 'page' })).toEqual({ workspacePath: '/ws', selection: 'page' })
    expect(parseRestoreAnswer({ workspace_path: '/ws', selection: 'fresh' })).toEqual({ workspacePath: '/ws', selection: 'fresh' })
  })

  it('takes nothing else', () => {
    for (const raw of [null, 'x', {}, { workspace_path: '', selection: 'all' }, { workspace_path: '/ws', selection: 'auto' }, { workspace_path: '/ws', selection: null }]) {
      expect(parseRestoreAnswer(raw)).toBeNull()
    }
  })
})

describe('createRestoreAnswers', () => {
  it('answers the next question of that workspace once', () => {
    let t = 1000
    const answers = createRestoreAnswers((p) => p.replace(/\/+$/, ''), () => t)
    answers.hold('/ws/', 'tab')
    expect(answers.take('/other')).toBeUndefined()
    expect(answers.take('/ws')).toBe('tab')
    expect(answers.take('/ws')).toBeUndefined()
    answers.hold('/ws', 'all')
    t += RESTORE_ANSWER_TTL_MS + 1
    expect(answers.take('/ws')).toBeUndefined()
  })
})
