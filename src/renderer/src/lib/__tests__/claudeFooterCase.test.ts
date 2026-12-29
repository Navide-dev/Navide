import { describe, expect, it } from 'vitest'
import { readAccountMismatch } from '../accountMismatch'
import { quotaHoldsMessages, screenAsksSignIn, screenShowsLimitMenu, screenShowsUserDialog } from '../claudeLimitMenu'
import { matchAwaitingInput } from '../cliAwaitingInput'
import {
  approvalBoxText, asksQuestionMenu, awaitingCommandText, awaitingPromptText, menuSpeaksOfPaying, modelPickerChoices,
  onModelPicker, onModelSwitchConfirm, parseMenuOptions, screenShowsPaidMenu,
} from '../paneAnswerKeys'
import { numberedMenuUp, resumeMenuAutoOption } from '../resumeMenuAuto'
import { screenShowsBlockingDialog } from '../sessionMarkerTurn'
import { readStartupPrompt } from '../startupPrompts'

// Claude Code draws the key hints under its boxes in capitals or in lower case,
// by version. What a box is read as does not depend on it.

const RULE = '─'.repeat(60)
const KEYS = /^( *(?:│ *)?)((?:Enter|Esc|Tab|↑\/↓) to .*)$/gm
const lower = (screen: string): string => screen.replace(KEYS, (_line, indent: string, keys: string) => indent + keys.toLowerCase())

/** As a pane showed it on 2026-12-28, its footer in lower case. */
const LIVE = [
  ' Bash command', ' Create an empty file', '╌'.repeat(60), ' touch phone-2.txt', '╌'.repeat(60),
  ' Do you want to proceed?', ' ❯ 1. Yes', '   2. Yes, and always allow access to /work/app from this project', '   3. No', '',
  ' tab to amend · esc to cancel',
].join('\n')
const permission = (footer: string): string => LIVE.replace('tab to amend · esc to cancel', footer)

const BOXES: [string, string][] = [
  ['a permission box', permission('Esc to cancel · Tab to amend')],
  ['a permission box with Tab first', permission('Tab to amend · Esc to cancel')],
  ['a permission box while background agents run', permission('Tab to amend · ctrl+x ctrl+k twice to stop background agents · Esc to cancel')],
  ['the limit menu', "You've hit your session limit · resets 7pm\n What do you want to do?\n ❯ 1. Stop and wait for limit to reset\n   2. Switch to usage credits\n\n Enter to confirm · Esc to cancel"],
  ['the limit menu with no paid row', "You've hit your session limit · resets 7pm\n What do you want to do?\n ❯ 1. Stop and wait for limit to reset\n   2. Switch model\n\n Enter to confirm · Esc to cancel"],
  ['the folder to trust', ` Accessing workspace:\n\n /work/app\n\n Quick safety check: Is this a project you created or one you trust?\n\n ❯ No, exit\n   Yes, I trust this folder\n\n Enter to confirm · Esc to cancel`],
  ['a folder added', ` Adding a new directory:\n\n /work/lib\n\n This session hasn't worked here before. Is this a directory you created or one you trust?\n\n ❯ No, exit\n   Yes, add it\n\n Enter to confirm · Esc to cancel`],
  ['a question of the agent', `${RULE}\n ☐ Size\n\n Which size?\n\n ❯ 1. Large\n   2. Small\n   3. Type something.\n${RULE}\n   4. Chat about this\n\n Enter to select · ↑/↓ to navigate · Esc to cancel`],
  ['a question of the agent, its keys in another order', `${RULE}\n  Ask · Color\n\n  Which color?\n  ❯ 1. Red\n       A warm one\n    2. Blue\n       A cool one\n    3. Type something else\n\n  ↑/↓ to navigate · Enter to select · Esc to cancel`],
  ['a menu that charges', ' You are out of usage. What now?\n ❯ 1. Wait\n   2. Buy more credits\n\n Enter to confirm · Esc to cancel'],
  ['the question on a model that costs extra', ' Switch model?\n Your next response uses extra usage.\n ❯ 1. Yes, switch to Opus 5.5\n   2. No, go back\n\n Enter to confirm · Esc to cancel'],
  ['the list of models', '   Select model\n   Switch between Claude models. Your pick becomes the default for new sessions.\n\n     1.  Default (recommended)  Sonnet 5.5 · Efficient for routine tasks\n   ❯ 2.  Opus 5.5 ✔             For complex work\n\n   Enter to set as default · s to use this session only · Esc to cancel'],
  ['the resume menu', ' This session is 3h old and 150k tokens.\n\n ❯ 1. Resume from summary (recommended)\n   2. Resume full session as-is\n   3. Don\'t ask me again\n\n Enter to confirm · Esc to cancel'],
  ['a session of another account', ' This session belongs to another account\n\n Started as  a@example.com\n Logged in as  b@example.com\n\n ❯ Exit Claude Code\n   Log in as a@example.com\n   Copy to b@example.com and continue\n\n Enter to confirm · Esc to exit'],
  ['a key found', ' Detected a custom API key in your environment\n Do you want to use this API key?\n ❯ 1. Yes\n   2. No (recommended)\n\n Enter to confirm · Esc to cancel'],
]

const READERS: Record<string, (screen: string) => unknown> = {
  matchAwaitingInput: (s) => matchAwaitingInput('claude', s),
  screenShowsLimitMenu, screenShowsUserDialog, screenShowsPaidMenu, asksQuestionMenu, numberedMenuUp, parseMenuOptions,
  screenShowsBlockingDialog, onModelPicker, onModelSwitchConfirm, modelPickerChoices, awaitingPromptText,
  quotaHoldsMessages: (s) => quotaHoldsMessages({ agentKey: 'claude', screen: s }),
  screenAsksSignIn: (s) => screenAsksSignIn('claude', s),
  readAccountMismatch: (s) => readAccountMismatch('claude', s),
  readStartupPrompt: (s) => readStartupPrompt('claude', s),
  resumeMenuAutoOption: (s) => resumeMenuAutoOption('full', s),
  menuSpeaksOfPaying: (s) => menuSpeaksOfPaying(s, parseMenuOptions(s)),
  awaitingCommandText: (s) => awaitingCommandText('claude', s),
  approvalBoxText: (s) => approvalBoxText('claude', s),
}
/** Some reader takes it for what it is, so that alike is not two misses. */
const readsAsBox = (box: string): boolean => ['matchAwaitingInput', 'screenShowsLimitMenu', 'readStartupPrompt', 'readAccountMismatch', 'onModelPicker', 'onModelSwitchConfirm', 'screenShowsPaidMenu', 'screenAsksSignIn'].some((name) => !!READERS[name](box))
/** The box's text is told as drawn: only its footer differs. */
const plain = (read: unknown): string => (JSON.stringify(read) ?? 'undefined').toLowerCase()

describe("a box of Claude's with its key hints in lower case", () => {
  it('is up', () => {
    expect(matchAwaitingInput('claude', LIVE)).toBe(true)
  })

  it.each(BOXES)('%s is read as with capitals', (_name, box) => {
    expect(lower(box)).not.toBe(box)
    expect(readsAsBox(box)).toBe(true)
    const differ = Object.entries(READERS).filter(([, read]) => plain(read(lower(box))) !== plain(read(box))).map(([name]) => name)
    expect(differ).toEqual([])
  })

  // Quoted in a reply, or what a working pane shows, it is no box.
  const idle = `${RULE}\n❯ \n${RULE}\n  ? for shortcuts`
  it.each([
    ['a box quoted in a reply', `⏺ The box says:\n${LIVE}\n\n${idle}`],
    ['its hints in a sentence', `⏺ Press esc to cancel, or tab to amend · esc to cancel at the end.\n\n${idle}`],
    ['the limit menu quoted in a reply', `⏺ It shows:\n${lower(BOXES[3][1])}\n\n${idle}`],
    ['the trust question quoted in a reply', `⏺ It shows:\n${lower(BOXES[5][1])}\n\n${idle}`],
    ['a sentence while it works', `⏺ Use esc to cancel the dialog.\n\n✻ Thinking… (3s · esc to interrupt)\n\n${idle}`],
    ['its status line while it works', `✻ Nucleating… (2m 14s · ↓ 3.1k tokens · esc to interrupt)\n\n${RULE}\n❯ \n${RULE}\n  ⏵⏵ bypass permissions on (shift+tab to cycle) · esc to interrupt`],
    ['the hints typed and not sent', `${RULE}\n❯ tab to amend · esc to cancel\n${RULE}\n  ? for shortcuts`],
  ])('%s holds nothing back', (_name, screen) => {
    for (const read of ['matchAwaitingInput', 'screenShowsLimitMenu', 'screenShowsPaidMenu', 'quotaHoldsMessages', 'screenShowsUserDialog', 'readStartupPrompt']) {
      expect(READERS[read](screen) || false, read).toBe(false)
    }
  })
})
