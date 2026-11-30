import { describe, expect, it } from 'vitest'
import {
  addMenuLayout,
  addMenuNavTarget,
  agentMark,
  partitionRoster,
  splitAgentLabel,
  type NavEntry
} from '../addMenuRoster'

describe('splitAgentLabel', () => {
  it('takes the trailing "(…)" as the vendor', () => {
    expect(splitAgentLabel('Claude Code (Anthropic)')).toEqual({ name: 'Claude Code', vendor: 'Anthropic' })
    expect(splitAgentLabel('Qwen Code (Alibaba Cloud)')).toEqual({ name: 'Qwen Code', vendor: 'Alibaba Cloud' })
  })
  it('leaves a label without one whole', () => {
    expect(splitAgentLabel('GitHub Copilot CLI')).toEqual({ name: 'GitHub Copilot CLI', vendor: '' })
  })
})

describe('agentMark', () => {
  it('uses the initials of the words that name the tool', () => {
    expect(agentMark('copilot', 'GitHub Copilot CLI').text).toBe('GC')
    expect(agentMark('kimi', 'Kimi Code CLI (Moonshot AI)').text).toBe('K')
    expect(agentMark('claude', 'Claude Code (Anthropic)').text).toBe('C')
  })
  it('falls back to a neutral colour for a vendor it does not know', () => {
    expect(agentMark('claude', 'Claude Code').color).not.toBe(agentMark('someday', 'Someday CLI').color)
    expect(agentMark('someday', 'Someday CLI').color).toBe(agentMark('other', 'Other').color)
  })
})

describe('partitionRoster', () => {
  const specs = [
    { agentKey: 'claude', label: 'Claude Code (Anthropic)' },
    { agentKey: 'codex', label: 'Codex CLI (OpenAI)' },
    { agentKey: 'kimi', label: 'Kimi Code CLI (Moonshot AI)' },
    { agentKey: 'opencode', label: 'OpenCode (Anomaly)' }
  ]
  const keys = (xs: { agentKey: string }[]) => xs.map((s) => s.agentKey)

  it('puts installed CLIs first, each group in roster order', () => {
    const r = partitionRoster(specs, new Set(['codex', 'kimi']))
    expect(keys(r.installed)).toEqual(['claude', 'opencode'])
    expect(keys(r.missing)).toEqual(['codex', 'kimi'])
  })
  it('filters both groups by label or key, ignoring case and outer spaces', () => {
    const r = partitionRoster(specs, new Set(['codex']), '  OPEN ')
    expect(keys(r.installed)).toEqual(['opencode'])
    expect(keys(r.missing)).toEqual(['codex'])
    expect(keys(partitionRoster(specs, new Set(), 'moonshot').installed)).toEqual(['kimi'])
  })
})

describe('addMenuLayout', () => {
  it('fills the sidebar less 8px either side, up to 460px', () => {
    expect(addMenuLayout(360)).toEqual({ width: 344, columns: 2 })
    expect(addMenuLayout(700).width).toBe(460)
  })
  it('drops to one column below 300px', () => {
    expect(addMenuLayout(316)).toEqual({ width: 300, columns: 2 })
    expect(addMenuLayout(315)).toEqual({ width: 299, columns: 1 })
    expect(addMenuLayout(270)).toEqual({ width: 254, columns: 1 })
  })
})

describe('addMenuNavTarget', () => {
  // bot card, search, five cells in two columns, then the More toggle and Terminal.
  //   0 bot · 1 search · 2 3 / 4 5 / 6 · 7 more · 8 terminal
  const entries: NavEntry[] = ['row', 'row', 'cell', 'cell', 'cell', 'cell', 'cell', 'row', 'row']
  const go = (at: number, key: Parameters<typeof addMenuNavTarget>[2], cols = 2) =>
    addMenuNavTarget(entries, at, key, cols)

  it('moves down from the search box into the first cell, and back up', () => {
    expect(go(1, 'ArrowDown')).toBe(2)
    expect(go(2, 'ArrowUp')).toBe(1)
    expect(go(3, 'ArrowUp')).toBe(1)
    expect(go(1, 'ArrowUp')).toBe(0)
  })
  it('moves left and right within a grid row only', () => {
    expect(go(2, 'ArrowRight')).toBe(3)
    expect(go(3, 'ArrowRight')).toBe(-1)
    expect(go(4, 'ArrowLeft')).toBe(-1)
    expect(go(5, 'ArrowLeft')).toBe(4)
    expect(go(6, 'ArrowRight')).toBe(-1)
  })
  it('moves up and down by a whole row', () => {
    expect(go(2, 'ArrowDown')).toBe(4)
    expect(go(4, 'ArrowDown')).toBe(6)
    expect(go(6, 'ArrowUp')).toBe(4)
  })
  it('lands on the last cell from above a short last row, then leaves the grid', () => {
    expect(go(5, 'ArrowDown')).toBe(6)
    expect(go(6, 'ArrowDown')).toBe(7)
  })
  it('enters the grid at its last cell from the row below it', () => {
    expect(go(7, 'ArrowUp')).toBe(6)
    expect(go(7, 'ArrowDown')).toBe(8)
    expect(go(8, 'ArrowDown')).toBe(-1)
    expect(go(8, 'ArrowLeft')).toBe(-1)
  })
  it('in one column, ↑↓ step through every cell and ←→ do nothing', () => {
    expect(go(2, 'ArrowDown', 1)).toBe(3)
    expect(go(6, 'ArrowDown', 1)).toBe(7)
    expect(go(3, 'ArrowRight', 1)).toBe(-1)
  })
  it('Home and End go to the first and last entry', () => {
    expect(go(4, 'Home')).toBe(0)
    expect(go(4, 'End')).toBe(8)
  })
  it('enters the menu with ↓ when nothing in it has focus', () => {
    expect(go(-1, 'ArrowDown')).toBe(0)
    expect(go(-1, 'ArrowUp')).toBe(-1)
  })
  it('works without a grid', () => {
    expect(addMenuNavTarget(['row', 'row'], 0, 'ArrowDown', 2)).toBe(1)
    expect(addMenuNavTarget([], 0, 'ArrowDown', 2)).toBe(-1)
  })
})
