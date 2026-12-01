// @vitest-environment happy-dom
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { i18n } from '@navide/plugin-ui/foundation'

// Mounts the real App.vue with no workspace open, the state of every fresh
// start. App's <script setup> is one long top-level scope, so a watcher with
// `immediate: true` (or any other code that runs during setup) that touches a
// `const` declared further down throws a TDZ ReferenceError. Inside an async
// function that surfaces only as an unhandled rejection, so nothing else
// fails: the arena list watcher did exactly that with `answerRuns`. This test
// collects errors from every channel setup can raise them on and expects none.
describe('App mount without a workspace', () => {
  it('raises no error or unhandled rejection during setup', async () => {
    const errors: unknown[] = []
    const onRejection = (reason: unknown): void => { errors.push(reason) }
    process.on('unhandledRejection', onRejection)
    try {
      const { default: App } = await import('../../App.vue')
      const wrapper = mount(App, {
        global: { plugins: [i18n], config: { errorHandler: (err) => { errors.push(err) } } },
        attachTo: document.body,
      })
      // Let the setup-time promises settle so their rejections are reported.
      await new Promise((r) => setTimeout(r, 50))
      wrapper.unmount()
    } finally {
      process.off('unhandledRejection', onRejection)
    }
    expect(errors.map(String)).toEqual([])
  }, 60_000)
})
