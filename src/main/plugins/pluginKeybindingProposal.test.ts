import { afterEach, describe, expect, it, vi } from 'vitest'
import { reviewKeybindingProposal } from './pluginKeybindingProposal'

const own = ['acme.tools.run', 'acme.tools.stop']
const userRule = { key: 'cmd+alt+y', command: 'workbench.action.openSettings' }

function propose(current: unknown[], proposed: unknown[]) {
  return reviewKeybindingProposal({
    current: JSON.stringify(current),
    proposed: JSON.stringify(proposed),
    ownCommands: own,
  })
}

describe('reviewKeybindingProposal', () => {
  it('keeps the user file as it is and appends the package additions', () => {
    const added = { key: 'ctrl+alt+shift+f9', command: 'acme.tools.run' }
    const result = propose([userRule], [userRule, added])
    expect(result).toEqual({
      ok: true,
      additions: [added],
      content: `${JSON.stringify([userRule, added], null, 2)}\n`,
    })
  })

  it('refuses a proposal that drops or changes a rule already in the file', () => {
    expect(propose([userRule], [{ key: 'ctrl+alt+shift+f9', command: 'acme.tools.run' }]))
      .toEqual({ ok: false, reason: 'removes-rules' })
    expect(propose([userRule], [{ ...userRule, key: 'cmd+alt+u' }, { key: 'ctrl+alt+shift+f9', command: 'acme.tools.run' }]))
      .toEqual({ ok: false, reason: 'removes-rules' })
  })

  it('refuses a key the user already bound, in any spelling', () => {
    expect(propose([userRule], [userRule, { key: 'alt+cmd+y', command: 'acme.tools.run' }]))
      .toMatchObject({ ok: false, reason: 'key-in-use' })
  })

  it('refuses an alias spelling of a taken key', () => {
    // The resolver reads esc as escape and up as arrowup: so must the check.
    expect(propose([{ key: 'ctrl+alt+escape', command: 'workbench.action.openSettings' }],
      [{ key: 'ctrl+alt+escape', command: 'workbench.action.openSettings' }, { key: 'alt+ctrl+esc', command: 'acme.tools.run' }]))
      .toMatchObject({ ok: false, reason: 'key-in-use' })
    expect(propose([{ key: 'ctrl+alt+arrowup', command: 'workbench.action.openSettings' }],
      [{ key: 'ctrl+alt+arrowup', command: 'workbench.action.openSettings' }, { key: 'ctrl+alt+up', command: 'acme.tools.run' }]))
      .toMatchObject({ ok: false, reason: 'key-in-use' })
    expect(propose([], [{ key: 'ctrl+alt+shift+f9', command: 'acme.tools.run' }, { key: 'shift+alt+control+f9', command: 'acme.tools.stop' }]))
      .toMatchObject({ ok: false, reason: 'key-in-use' })
  })

  it('refuses a layout character or shifted symbol standing for a taken physical key', () => {
    // ⌥Z types ω on a US Mac: the matcher's physical fallback fires alt+ω on ⌥Z.
    expect(propose([], [{ key: 'alt+ω', command: 'acme.tools.run' }])).toMatchObject({ ok: false, reason: 'key-in-use' })
    expect(propose([], [{ key: 'shift+alt+å', command: 'acme.tools.run' }])).toMatchObject({ ok: false, reason: 'key-in-use' })
    // ) is Shift+0: cmd+shift+) is the core cmd+shift+0.
    expect(propose([], [{ key: 'cmd+shift+)', command: 'acme.tools.run' }])).toMatchObject({ ok: false, reason: 'key-in-use' })
    expect(propose([], [{ key: 'cmd+)', command: 'acme.tools.run' }])).toMatchObject({ ok: false, reason: 'key-in-use' })
    // A free shifted symbol still goes through, under its own spelling.
    expect(propose([], [{ key: 'ctrl+alt+shift+(', command: 'acme.tools.run' }])).toMatchObject({ ok: true })
  })

  it('refuses a typing key without ⌃, ⌥ or ⌘, Shift or not', () => {
    for (const key of ['x', 'shift+x', 'enter', 'space', 'shift+space', 'tab', 'esc', 'backspace', 'delete', '/', 'x cmd+k']) {
      expect(propose([], [{ key, command: 'acme.tools.run' }]), key).toMatchObject({ ok: false, reason: 'key-in-use' })
    }
    expect(propose([], [{ key: 'f9', command: 'acme.tools.run' }])).toMatchObject({ ok: true })
  })

  it('refuses a bare navigation key, alone or first in a chord', () => {
    for (const key of ['arrowup', 'down', 'left', 'arrowright', 'home', 'end', 'pageup', 'pgdown', 'shift+home', 'arrowup x']) {
      expect(propose([], [{ key, command: 'acme.tools.run' }]), key).toMatchObject({ ok: false, reason: 'key-in-use' })
    }
    expect(propose([], [{ key: 'ctrl+alt+shift+home', command: 'acme.tools.run' }])).toMatchObject({ ok: true })
  })

  it('refuses a lone modifier or fn, which only the user may take', () => {
    for (const key of ['rightalt', 'leftcmd', 'fn']) {
      expect(propose([], [{ key, command: 'acme.tools.run' }]), key).toMatchObject({ ok: false, reason: 'key-in-use' })
    }
  })

  it('refuses a symbol that a layout types on a taken digit key', () => {
    // AZERTY: & " ' ( _ sit on the 1 3 4 5 8 keys, where cmd+1… are Navide's.
    for (const key of ['cmd+&', 'cmd+"', "cmd+'", 'cmd+(', 'cmd+_']) {
      expect(propose([], [{ key, command: 'acme.tools.run' }]), key).toMatchObject({ ok: false, reason: 'key-in-use' })
    }
    expect(propose([{ key: 'ctrl+alt+shift+7', command: 'workbench.action.openSettings' }], [
      { key: 'ctrl+alt+shift+7', command: 'workbench.action.openSettings' },
      { key: 'ctrl+alt+shift+;', command: 'acme.tools.run' },
    ])).toMatchObject({ ok: false, reason: 'key-in-use' })
  })

  it('lets a chord end in a plain letter: it is read only after its prefix', () => {
    expect(propose([], [{ key: 'cmd+k x', command: 'acme.tools.run' }])).toMatchObject({ ok: true })
    expect(propose([], [{ key: 'x', command: 'acme.tools.run' }])).toMatchObject({ ok: false, reason: 'key-in-use' })
  })

  it('refuses a key a user removal freed: the user chose to leave it unbound', () => {
    const removal = { key: 'cmd+p', command: '-workbench.action.quickOpen' }
    expect(propose([removal], [removal, { key: 'cmd+p', command: 'acme.tools.run' }]))
      .toMatchObject({ ok: false, reason: 'key-in-use' })
  })

  it('refuses a core key, its mod spelling, and either half of a core chord', () => {
    expect(propose([], [{ key: 'cmd+s', command: 'acme.tools.run' }])).toMatchObject({ reason: 'key-in-use' })
    expect(propose([], [{ key: 'shift+cmd+p', command: 'acme.tools.run' }])).toMatchObject({ reason: 'key-in-use' })
    expect(propose([], [{ key: 'mod+s', command: 'acme.tools.run' }])).toMatchObject({ reason: 'key-in-use' })
    // ⌘K is the first stroke of the core chords: taking it alone breaks them.
    expect(propose([], [{ key: 'cmd+k', command: 'acme.tools.run' }])).toMatchObject({ reason: 'key-in-use' })
    expect(propose([], [{ key: 'cmd+k cmd+s', command: 'acme.tools.run' }])).toMatchObject({ reason: 'key-in-use' })
    // A chord that starts with a core single key never gets past it.
    expect(propose([], [{ key: 'cmd+s f9', command: 'acme.tools.run' }])).toMatchObject({ reason: 'key-in-use' })
  })

  it('refuses the off-macOS core keys on every platform', () => {
    for (const key of ['ctrl+alt+1', 'ctrl+,', 'ctrl+shift+m', 'ctrl+shift+x']) {
      expect(propose([], [{ key, command: 'acme.tools.run' }])).toMatchObject({ ok: false, reason: 'key-in-use' })
    }
  })

  it('refuses two additions on one key', () => {
    expect(propose([], [
      { key: 'ctrl+alt+shift+f9', command: 'acme.tools.run' },
      { key: 'ctrl+alt+shift+f9', command: 'acme.tools.stop' },
    ])).toMatchObject({ ok: false, reason: 'key-in-use' })
  })

  it('binds only the package\'s own commands, never a removal', () => {
    expect(propose([], [{ key: 'ctrl+alt+shift+f9', command: 'workbench.action.openSettings' }]))
      .toEqual({ ok: false, reason: 'not-own-command', detail: 'workbench.action.openSettings' })
    expect(propose([], [{ key: 'ctrl+alt+shift+f9', command: 'other.pkg.run' }]))
      .toMatchObject({ ok: false, reason: 'not-own-command' })
    expect(propose([], [{ key: 'cmd+s', command: '-editor.action.save' }]))
      .toMatchObject({ ok: false, reason: 'removal-rule' })
  })

  it('refuses malformed content, keys and extra fields', () => {
    expect(reviewKeybindingProposal({ current: '[]', proposed: 'nope', ownCommands: own })).toEqual({ ok: false, reason: 'invalid-content' })
    expect(reviewKeybindingProposal({ current: '[]', proposed: '{}', ownCommands: own })).toEqual({ ok: false, reason: 'invalid-content' })
    expect(propose([], [{ key: 'cmmd+s', command: 'acme.tools.run' }])).toMatchObject({ reason: 'invalid-key' })
    expect(propose([], [{ key: 'a b c', command: 'acme.tools.run' }])).toMatchObject({ reason: 'invalid-key' })
    expect(propose([], [{ key: 'ctrl+alt+shift+f9', command: 'acme.tools.run', args: { x: 1 } }])).toEqual({ ok: false, reason: 'invalid-content' })
    expect(propose([], [])).toEqual({ ok: false, reason: 'nothing-to-add' })
  })

  it('leaves a keybindings.json the user broke by hand alone', () => {
    expect(reviewKeybindingProposal({ current: '[{', proposed: '[]', ownCommands: own }))
      .toEqual({ ok: false, reason: 'unreadable-current' })
  })
})

describe('the core keys cover both platforms', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.resetModules()
  })

  it.each([
    ['macOS', { platform: 'MacIntel', userAgent: 'Macintosh' }],
    ['Windows', { platform: 'Win32', userAgent: 'Windows NT' }],
    ['Linux', { platform: 'Linux x86_64', userAgent: 'X11; Linux' }],
  ])('every %s default key is refused', async (_name, navigator) => {
    vi.resetModules()
    vi.stubGlobal('navigator', navigator)
    const { defaults } = await import('../../../packages/plugin-ui/src/shared/keybindings/defaults')
    vi.unstubAllGlobals()
    vi.resetModules()
    const { reviewKeybindingProposal: review } = await import('./pluginKeybindingProposal')
    const free = defaults.filter((rule) => review({
      current: '[]',
      proposed: JSON.stringify([{ key: rule.key, command: 'acme.tools.run' }]),
      ownCommands: own,
    }).ok)
    expect(free).toEqual([])
  })
})
