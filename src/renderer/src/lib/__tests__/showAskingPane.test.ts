import { describe, expect, it } from 'vitest'
import { showAskingPane } from '../showAskingPane'

function window_(panes: string[], minimized: string[] = []) {
  const did: string[] = []
  const min = new Set(minimized)
  const deps = {
    hasPane: (id: string) => panes.includes(id),
    closePopover: () => void did.push('close'),
    isMinimized: (id: string) => min.has(id),
    restore: (id: string) => { min.delete(id); did.push(`restore ${id}`) },
    revealTab: (id: string) => void did.push(`tab ${id}`),
    select: (id: string) => void did.push(`select ${id}`),
    revealGridPage: (id: string) => void did.push(`page ${id}`),
  }
  return { did, deps }
}

describe('showAskingPane', () => {
  it('closes the popover, shows the pane\'s tab and selects it', () => {
    const { did, deps } = window_(['p1', 'p2'])
    showAskingPane('p2', deps)
    expect(did).toEqual(['close', 'tab p2', 'select p2', 'page p2'])
  })

  it('brings a minimized pane back first', () => {
    const { did, deps } = window_(['p1'], ['p1'])
    showAskingPane('p1', deps)
    expect(did).toEqual(['close', 'restore p1', 'tab p1', 'select p1', 'page p1'])
  })

  it('leaves everything as it is for a pane this window does not have', () => {
    const { did, deps } = window_(['p1'])
    showAskingPane('p9', deps)
    expect(did).toEqual([])
  })
})
