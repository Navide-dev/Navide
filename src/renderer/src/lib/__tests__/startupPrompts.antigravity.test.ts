// @vitest-environment happy-dom
// 12-26: Antigravity's folder trust screen has no numbers and marks its cursor
// with ">", so Navide did not know it and left the pane there with nothing said.
// The wording is the user's report; how the folder's row is laid out was not in
// it, so both layouts are read and anything else is left to the user.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import { answerStartupPrompt, decideStartupPrompt, readStartupPrompt } from '../startupPrompts'
import { parseMenuOptions, resolveAnswerKeys } from '../paneAnswerKeys'

const WORKSPACE = '/Users/alex/proj'
const YES = 'Yes, I trust this folder'
const NO = 'No, exit'
const MENU = [`> ${YES}`, `  ${NO}`]
const QUESTION = ['Do you trust the contents of this project?', '']
const sameRow = (folder: string, menu = MENU): string => [`Accessing workspace: ${folder}`, '', ...QUESTION, ...menu].join('\n')
const ownRow = (folder: string, menu = MENU): string => ['Accessing workspace:', '', `  ${folder}`, '', ...QUESTION, ...menu].join('\n')
const read = (screen: string, cols = 80) => readStartupPrompt('antigravity', screen, cols)
const decide = (screen: string, workspace = WORKSPACE, cols = 80) => {
  const prompt = read(screen, cols)
  expect(prompt).toMatchObject({ kind: 'workspace-trust' })
  return decideStartupPrompt(prompt!, { navideDirs: [], workspace })
}

describe("Antigravity's folder trust screen", () => {
  it.each([['on the title row', sameRow], ['on a row of its own', ownRow]])('is answered for the own workspace, its folder %s', (_name, screen) => {
    expect(read(screen(WORKSPACE))).toMatchObject({ options: [YES, NO], cursorOn: YES })
    expect(decide(screen(WORKSPACE))).toMatchObject({ action: 'auto', rule: 'workspace-trust.own-workspace', choose: YES })
    expect(decide(screen('~/proj'))).toMatchObject({ action: 'auto' })
    expect(decide(`${screen(WORKSPACE)}\n\n  ↑/↓ to move, enter to select`)).toMatchObject({ action: 'auto' })
  })

  // Recorded from Antigravity 1.6.4 at 120 columns (12-27), with another folder put in.
  const RECORDED = readFileSync(resolve(process.cwd(), 'src/renderer/src/lib/__tests__/fixtures/antigravity-1.6.4-trust.txt'), 'utf8').trimEnd()
  const STATUS = 'auto · Gemini Neon · high'
  const drawn = (folder: string, menu = MENU, status = STATUS): string =>
    RECORDED.replace(WORKSPACE, folder).replace(MENU.join('\n'), menu.join('\n')).replace(STATUS, status)

  it('is read as it is drawn, over the row that names the model', () => {
    expect(decide(drawn(WORKSPACE), WORKSPACE, 120)).toMatchObject({ action: 'auto', rule: 'workspace-trust.own-workspace', choose: YES })
    expect(decide(drawn('/Users/alex/other'), WORKSPACE, 120)).toMatchObject({ action: 'block' })
    expect(decide(drawn(WORKSPACE, [`  ${YES}`, `> ${NO}`]), WORKSPACE, 120)).toMatchObject({ action: 'block' })
    // Anything else under the hint, or that row with no hint over it: a screen that quotes the dialog.
    expect(read(drawn(WORKSPACE, MENU, 'I pressed Yes and went on.'), 120)).toBeNull()
    expect(read(`${sameRow(WORKSPACE)}\n\n  auto · Gemini Neon · high`)).toBeNull()
    expect(read(`${drawn(WORKSPACE)}\n> `, 120)).toBeNull()
  })

  it.each([
    'Upgrade to AI Ultra · high', 'auto · Payment required · high', 'AI Pro · quota limit reached', 'auto · Buy more credits', 'Pro · $20 a month', '升級方案 · 額度用完了',
  ])('is left to the user with "%s" where the model stands', (status) => {
    expect(drawn(WORKSPACE, MENU, status)).toContain(status)
    expect(read(drawn(WORKSPACE, MENU, status), 120)).toBeNull()
  })

  // Made up, with the same hint and model row under them.
  it.each([
    ['of a used-up quota', 'Quota limit reached', ['> Upgrade to AI Ultra', '  Add AI credits', '  Not now']],
    ['of a payment', 'Do you want to pay for more?', ['> Yes, buy more credits', '  No, exit']],
    ['of an update', 'A new version is available', ['> Yes, update now', '  No, exit']],
    ['to sign in', 'How do you want to sign in?', ['> Google', '  A token']],
  ])('a menu %s is not taken for it, not even under one answered before', (_name, title, menu) => {
    const screen = [title, '', ...menu, '', '  ↑/↓ Navigate · enter Confirm', `${' '.repeat(95)}${STATUS}`].join('\n')
    expect(read(screen, 120)).toBeNull()
    expect(read(`${drawn(WORKSPACE)}\n${screen}`, 120)).toBeNull()
  })

  it('is left to the user when the cursor is not on Yes, or cannot be read', () => {
    for (const menu of [[`  ${YES}`, `> ${NO}`], [`  ${YES}`, `  ${NO}`], [`> ${YES}`, `> ${NO}`], [`> ${NO}`, `  ${YES}`]]) {
      expect(decide(sameRow(WORKSPACE, menu)), menu.join('|')).toMatchObject({ action: 'block' })
    }
    // In either order: the cursor decides, not the row.
    expect(decide(sameRow(WORKSPACE, [`  ${NO}`, `> ${YES}`]))).toMatchObject({ action: 'auto' })
  })

  it('is left to the user for any other folder, or one it cannot read whole', () => {
    for (const folder of ['/Users/alex', `${WORKSPACE}/sub`, `${WORKSPACE}2`, '/Users/alex/other', '…', '/Users/alex/pr…', `${WORKSPACE} (new)`, '']) {
      for (const screen of [sameRow(folder), ownRow(folder)]) expect(decide(screen), folder).toMatchObject({ action: 'block' })
    }
    expect(decide(sameRow(WORKSPACE), '')).toMatchObject({ action: 'block' })
    // The workspace in the output above the screen is not the folder it asks about.
    expect(decide(`$ cd ${WORKSPACE}\n${sameRow('/Users/alex/other')}`)).toMatchObject({ action: 'block' })
    expect(decide([WORKSPACE, '', ...QUESTION, ...MENU].join('\n'))).toMatchObject({ action: 'block' })
  })

  it('reads a folder the terminal wrapped only at its full width', () => {
    const title = 'Accessing workspace: '
    const cols = title.length + 8
    const wrapped = `${WORKSPACE.slice(0, 8)}\n${WORKSPACE.slice(8)}`
    // The question row is longer than the pane here; only the folder is at test.
    expect(decide(sameRow(wrapped), WORKSPACE, cols)).toMatchObject({ action: 'auto' })
    expect(decide(sameRow(wrapped), WORKSPACE, cols + 1)).toMatchObject({ action: 'block' })
  })

  it('is not read off a screen that only quotes it, nor for another CLI', () => {
    expect(read(`${sameRow(WORKSPACE)}\n\nI pressed Yes and went on.`)).toBeNull()
    expect(read(`${sameRow(WORKSPACE)}\n\n> `)).toBeNull()
    expect(read(MENU.join('\n'))).toBeNull()
    expect(readStartupPrompt('codex', sameRow(WORKSPACE), 80)).toBeNull()
  })

  it('gets no key while the user is still to be asked about the folder (Guard on, a folder not used before)', async () => {
    const send = vi.fn(async () => true)
    const mayTrust = vi.fn(async () => false)
    const screen = drawn(WORKSPACE)
    const done = await answerStartupPrompt('antigravity', read(screen, 120)!, YES, { readScreen: () => screen, send, sleep: async () => {}, settleMs: 0, mayTrust })
    expect([done, mayTrust.mock.calls.length, send.mock.calls.length]).toEqual([false, 1, 0])
  })

  const answer = async (screens: string[]) => {
    const sent: string[] = []
    let at = 0
    const done = await answerStartupPrompt('antigravity', read(sameRow(WORKSPACE))!, YES, {
      readScreen: () => screens[Math.min(at, screens.length - 1)],
      send: async (keys) => { sent.push(keys); at = screens.length - 1; return true },
      sleep: async () => {}, settleMs: 0, mayTrust: async () => { at = Math.min(at + 1, screens.length - 1); return true },
    })
    return { sent, done }
  }

  it('gets one Enter, and none once the cursor has moved off Yes', async () => {
    expect(await answer([sameRow(WORKSPACE), sameRow(WORKSPACE), '> '])).toEqual({ sent: ['\r'], done: true })
    const moved = sameRow(WORKSPACE, [`  ${YES}`, `> ${NO}`])
    expect(await answer([sameRow(WORKSPACE), moved])).toEqual({ sent: [], done: false })
  })

  it('can be refused from a chat, and accepted only at the computer', () => {
    const screen = sameRow('/Users/alex/other')
    expect(parseMenuOptions(screen)).toEqual([YES, NO])
    const keys = (option: number) => resolveAnswerKeys({
      agentKey: 'antigravity', displayStatus: 'awaiting', awaitingKind: 'permission', screen,
      answer: { kind: 'question', option }, allowPermanent: true,
    })
    expect(keys(1)).toMatchObject({ ok: false })
    expect(keys(2)).toEqual({ ok: true, keys: '\x1b' })
  })
})
