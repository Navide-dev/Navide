import { describe, expect, it, vi } from 'vitest'
import type { StageSlot } from '../../data/stages'
import { resolveSlotPick } from '../slotPick'

const base: StageSlot = { agentKey: 'claude', roleKey: 'dev', label: 'Dev', kickoffBody: '' }

describe('resolveSlotPick', () => {
  it('opens a step without a category on its own CLI, model and effort, without asking', async () => {
    const send = vi.fn()
    const out = await resolveSlotPick({ ...base, model: 'opus', effort: 'high' }, '/ws', send)
    expect(out).toEqual({ ok: true, pick: { agentKey: 'claude', model: 'opus', effort: 'high' }, note: '' })
    expect(send).not.toHaveBeenCalled()
  })

  it('opens a step with a category on the table pick, with the step model as override', async () => {
    const send = vi.fn().mockResolvedValue({
      ok: true, matched: true, layer: 'project', rank: 2,
      pick: { agent: 'codex', model: 'gpt-x', effort: '', account: 'p1' },
      skipped: [{ rank: 1, agent: 'mcode', reason: 'signed-out' }],
    })
    const out = await resolveSlotPick({ ...base, category: 'Images', model: 'gpt-x' }, '/ws', send)
    expect(send).toHaveBeenCalledWith('task_routing.resolve', { workspace_path: '/ws', category: 'Images', model: 'gpt-x', effort: '' })
    expect(out.ok && out.pick).toEqual({ agentKey: 'codex', model: 'gpt-x', profileId: 'p1' })
    expect(out.ok && out.note).toContain('mcode (signed-out)')
  })

  it('leaves the account to the live one when the pick names none', async () => {
    const send = vi.fn().mockResolvedValue({ ok: true, matched: true, layer: 'global', rank: 1, pick: { agent: 'kimi', model: '', effort: '', account: 'active' } })
    const out = await resolveSlotPick({ ...base, category: 'Docs' }, '/ws', send)
    expect(out.ok && out.pick).toEqual({ agentKey: 'kimi' })
  })

  it('refuses when every pick is unusable', async () => {
    const send = vi.fn().mockResolvedValue({ ok: false, error: 'No pick is usable' })
    expect(await resolveSlotPick({ ...base, category: 'Images' }, '/ws', send)).toEqual({ ok: false, reason: 'No pick is usable' })
  })

  it('falls back to the step CLI when the category is in no table', async () => {
    const send = vi.fn().mockResolvedValue({ ok: true, matched: false, pick: { agent: '', model: '', effort: '', account: '' } })
    const out = await resolveSlotPick({ ...base, category: 'Nope' }, '/ws', send)
    expect(out.ok && out.pick).toEqual({ agentKey: 'claude' })
  })
})
