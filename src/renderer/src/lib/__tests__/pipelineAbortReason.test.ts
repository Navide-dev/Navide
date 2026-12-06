import { describe, expect, it } from 'vitest'
import { pipelineAbortLogLine, pipelineAbortReason } from '../pipelineAbortReason'

// 0.2.54 Linux VM (f2ceec56f a2): a webhook run stopped for an approval timeout
// was logged "Pipeline aborted by user" and stored with reason "user".
describe('pipelineAbortReason', () => {
  it('keeps the reasons the backend stops a webhook run for', () => {
    expect(pipelineAbortReason('approval-timeout')).toBe('approval-timeout')
    expect(pipelineAbortReason('run-timeout')).toBe('run-timeout')
  })

  it('reads anything else as the user', () => {
    for (const raw of [undefined, null, '', 'user', 'failed', 'made-up', 3, {}]) {
      expect(pipelineAbortReason(raw)).toBe('user')
    }
  })
})

describe('pipelineAbortLogLine', () => {
  it('says why the run stopped', () => {
    expect(pipelineAbortLogLine('user')).toBe('Pipeline aborted by user')
    expect(pipelineAbortLogLine('approval-timeout')).not.toMatch(/by user/)
    expect(pipelineAbortLogLine('run-timeout')).not.toMatch(/by user/)
  })
})
