import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import ts from 'typescript'
import { computed, ref } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { i18n } from '@navide/plugin-ui/foundation'
import { reclaimNowConfirmDialog } from '../../lib/reclaimNowConfirm'

// The user's "reclaim now" (the status bar's resource panel, Settings) ends
// every idle pane at once, so it asks first and says how many. An agent's
// reclaim of one pane and the automatic reclaims never ask.
const source = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function block(startMarker: string, endMarker: string): string {
  const start = source.indexOf(startMarker)
  expect(start, startMarker).toBeGreaterThan(-1)
  const end = source.indexOf(endMarker, start + startMarker.length)
  expect(end, endMarker).toBeGreaterThan(start)
  return source.slice(start, end)
}

function harness(reclaimable: string[], answer: boolean) {
  const confirm = vi.fn(async (_message: string, _opts: unknown) => answer)
  const reclaimPanesNow = vi.fn(async () => reclaimable.length)
  i18n.global.locale.value = 'en-US'
  const deps = {
    reclaimableNowIds: computed(() => ref(reclaimable).value),
    notifyRestore: { confirm },
    reclaimNowConfirmDialog,
    i18n,
    reclaimPanesNow,
  }
  const javascript = ts.transpileModule(
    `${block('async function reclaimNowAfterConfirm(', '\n}\n')}\n}`,
    { compilerOptions: { target: ts.ScriptTarget.ES2022 } },
  ).outputText
  const run = new Function(...Object.keys(deps), `${javascript}; return reclaimNowAfterConfirm`)(
    ...Object.values(deps),
  ) as () => Promise<number>
  return { run, confirm, reclaimPanesNow }
}

describe('reclaim now asks first', () => {
  it('names how many panes will close and reclaims only on OK', async () => {
    const h = harness(['a', 'b', 'c'], true)
    expect(await h.run()).toBe(3)
    expect(h.confirm).toHaveBeenCalledTimes(1)
    const [message, opts] = h.confirm.mock.calls[0]
    expect(message).toBe('Close 3 idle panes now?')
    expect(opts).toMatchObject({ confirmText: 'OK', cancelText: 'Cancel' })
    expect(h.reclaimPanesNow).toHaveBeenCalledWith()
  })

  it('reclaims nothing on Cancel', async () => {
    const h = harness(['a', 'b'], false)
    expect(await h.run()).toBe(0)
    expect(h.reclaimPanesNow).not.toHaveBeenCalled()
  })

  it('asks nothing when no pane qualifies', async () => {
    const h = harness([], true)
    expect(await h.run()).toBe(0)
    expect(h.confirm).not.toHaveBeenCalled()
    expect(h.reclaimPanesNow).not.toHaveBeenCalled()
  })

  it('goes through the question from the status bar panel and from Settings', () => {
    expect(block('async function onResourceReclaim(', 'function openResourceManager(')).toContain(
      'await reclaimNowAfterConfirm()',
    )
    expect(source).toContain('@reclaim-now="() => void reclaimNowAfterConfirm()"')
    expect(source).not.toContain('@reclaim-now="() => void reclaimPanesNow()"')
  })

  it('leaves the agent reclaim and the automatic reclaims without a question', () => {
    expect(block('async function reclaimPanesNow(', '\n}\n')).not.toContain('confirm(')
    expect(block('async function autoReclaimPanes(', '\n}\n')).not.toContain('confirm(')
  })
})
