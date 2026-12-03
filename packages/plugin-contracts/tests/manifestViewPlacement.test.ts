import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { parseManifestV2 } from '../src/index'

// 0.2.53 (G1): a left view declares its own sidebar tab and a window view
// whether the titlebar offers a button for it. Both are optional.

const FIXTURES = join(process.cwd(), 'docs/plugin-contracts/fixtures')
const composition = (): Record<string, any> =>
  JSON.parse(readFileSync(join(FIXTURES, 'valid', 'composition-views.json'), 'utf8'))

function refusal(raw: unknown): string {
  try {
    parseManifestV2(raw)
  } catch (error) {
    return error instanceof Error ? error.message : String(error)
  }
  throw new Error('expected the manifest to be refused')
}

const view = (raw: Record<string, any>, id: string): Record<string, any> =>
  raw.contributes.views.find((entry: { id: string }) => entry.id === id)

describe('contributes.views sidebar and launcher', () => {
  it('keeps both declarations as written', () => {
    const raw = composition()
    view(raw, 'left').sidebar = { pinned: true, order: 12 }
    view(raw, 'window').launcher = { titlebar: false }
    const views = parseManifestV2(raw).contributes?.views ?? []
    expect(views.find((entry) => entry.id === 'left')?.sidebar).toEqual({ pinned: true, order: 12 })
    expect(views.find((entry) => entry.id === 'window')?.launcher).toEqual({ titlebar: false })
  })

  it('leaves an undeclared view without either field', () => {
    const views = parseManifestV2(composition()).contributes?.views ?? []
    expect(views.every((entry) => entry.sidebar === undefined && entry.launcher === undefined)).toBe(true)
  })

  it('refuses them on the wrong location, with the wrong types or unknown keys', () => {
    const onWindow = composition()
    view(onWindow, 'window').sidebar = { pinned: true }
    expect(refusal(onWindow)).toContain('sidebar is only valid for a left view')

    const onLeft = composition()
    view(onLeft, 'left').launcher = { titlebar: true }
    expect(refusal(onLeft)).toContain('launcher is only valid for a window view')

    const fraction = composition()
    view(fraction, 'left').sidebar = { order: 1.5 }
    expect(refusal(fraction)).toContain('sidebar.order must be an integer')

    const tooLarge = composition()
    view(tooLarge, 'left').sidebar = { order: 1001 }
    expect(refusal(tooLarge)).toContain('sidebar.order must be an integer')

    const notBoolean = composition()
    view(notBoolean, 'window').launcher = { titlebar: 'yes' }
    expect(refusal(notBoolean)).toContain('launcher.titlebar must be a boolean')

    const unknown = composition()
    view(unknown, 'left').sidebar = { slot: 'git' }
    expect(refusal(unknown)).toContain('slot')
  })
})
