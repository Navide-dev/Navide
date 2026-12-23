// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// Mounting App starts backend, terminal, settings, and onboarding lifecycles;
// keep these checks narrow source-text assertions like the other App tests.
const appSource = readFileSync(
  resolve(process.cwd(), 'src/renderer/src/App.vue'),
  'utf8'
)

describe('App change card placement', () => {
  it('puts a card on a pane only while that pane is really shown', () => {
    const at = appSource.indexOf('const changeCardPaneIds = computed')
    expect(at).toBeGreaterThan(-1)
    const body = appSource.slice(at, appSource.indexOf('const changeRequests = useChangeRequests', at))
    expect(body).toContain('onScreenPaneIds.value.has(p.id)')
    // Fullscreen keeps every pane in onScreenPaneIds and hides the others with
    // floatPaneStyle: a pane it hides sends its card to the bell.
    expect(body).toContain("floatPaneStyle(p.id).display !== 'none'")
  })
})
