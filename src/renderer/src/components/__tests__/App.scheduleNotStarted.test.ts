// A scheduled run that was not begun is said on the desktop, once: by the
// window that has its project. The handler is App.vue's own.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import ts from 'typescript'
import { describe, expect, it, vi } from 'vitest'

const source = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
const at = source.indexOf("backend.on('pipeline.not_started'")
const code = ts.transpileModule(source.slice(at, source.indexOf('\n})\n', at) + 4), {
  compilerOptions: { target: ts.ScriptTarget.ES2022 },
}).outputText

function heard(change: { isDetachedWindow?: boolean; on?: boolean; projects?: string[] } = {}): unknown[][] {
  const notify = vi.fn()
  const deps = {
    backend: { on: (_type: string, handler: (raw: unknown) => void) => handler({
      name: 'nightly', workspace: '/w/', about: { pipeline: 'P', account: 'K' },
    }) },
    isDetachedWindow: change.isDetachedWindow ?? false,
    systemNotifyOn: { value: change.on ?? true }, notifySoundOn: { value: false },
    workspaceOrder: { value: change.projects ?? ['/other', '/w'] },
    normWs: (path: string) => path.replace(/\/+$/, ''),
    i18n: { global: { t: (key: string, about: object) => `${key} ${JSON.stringify(about)}` } },
    window: { agentTeam: { notify } },
  }
  new Function(...Object.keys(deps), code)(...Object.values(deps))
  return notify.mock.calls
}

describe('a scheduled run that was not begun', () => {
  it('is said on the desktop under the name of the schedule', () => {
    expect(heard()).toEqual([[{
      paneId: '', title: 'nightly', body: 'scheduler.not-started-key {"pipeline":"P","account":"K"}', silent: true,
    }]])
  })

  it('is said by no other window, and not with desktop notifications off', () => {
    expect(heard({ projects: ['/other'] })).toEqual([])
    expect(heard({ isDetachedWindow: true })).toEqual([])
    expect(heard({ on: false })).toEqual([])
  })
})
