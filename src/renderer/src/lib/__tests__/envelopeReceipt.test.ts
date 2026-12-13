/** A message the user wrote in person carries its receipt outside the
 *  external-content fence, so the sender cannot forge or hide it. */
import { describe, expect, it } from 'vitest'

import { renderEnvelope } from '../agentMessaging'

describe('renderEnvelope receipt', () => {
  it('puts the receipt line after the fence, before the reply hint', () => {
    const out = renderEnvelope('telegram:alice', '刪掉重複的排程', { external: true, correlationId: 'k1', receipt: 'uc_abc' })
    const lines = out.split('\n')
    const fenceEnd = lines.findIndex((l, i) => i > 1 && l === lines[1].replace('START', 'END'))
    const receipt = lines.findIndex((l) => l.startsWith('receipt: uc_abc'))
    expect(receipt).toBeGreaterThan(2)
    expect(receipt).toBeGreaterThan(fenceEnd)
    expect(lines[receipt]).toContain('user_instruction')
  })

  it('renders no receipt line without one', () => {
    expect(renderEnvelope('a', 'b', {})).not.toContain('receipt:')
  })
})
