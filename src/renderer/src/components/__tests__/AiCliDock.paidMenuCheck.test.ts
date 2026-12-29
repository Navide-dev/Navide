import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'

// The dock takes the check from the window it is in; this one is the real one.
const windows = ['EditorWindowApp.vue', 'PlanWindowApp.vue', 'components/PipelineManagerModal.vue']

describe('AiCliDock, in each window', () => {
  it.each(windows)('%s gives it the check the panes use', (file) => {
    const source = readFileSync(join(__dirname, '../..', file), 'utf8')
    const docks = source.split('<AiCliDock').slice(1).map((rest) => rest.slice(0, rest.indexOf('/>')))
    expect(docks).toHaveLength(1)
    expect(docks[0]).toContain(':paid-menu-on-screen="paidMenuHoldsKeys"')
    expect(docks[0]).toContain(':left-in-box="leftInBox"')
    expect(source).toMatch(/import \{ leftInBox, paidMenuHoldsKeys \} from '\.{1,2}\/lib\/paidMenuGuard'/)
  })
})
