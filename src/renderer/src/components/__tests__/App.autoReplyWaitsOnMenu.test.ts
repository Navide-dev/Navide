// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { transformWithEsbuild } from 'vite'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { matchAwaitingInput } from '../../lib/cliAwaitingInput'
import { screenShowsBlockingDialog } from '../../lib/sessionMarkerTurn'
import { readStartupPrompt } from '../../lib/startupPrompts'
import { quotaHoldsMessages, screenAsksSignIn, screenShowsLimitMenu, screenShowsUserDialog } from '../../lib/claudeLimitMenu'
import { readAccountMismatch } from '../../lib/accountMismatch'
import { numberedMenuUp, resumeMenuAutoOption } from '../../lib/resumeMenuAuto'
import { accountDialogText, asksQuestionMenu, menuSpeaksOfPaying, otherRowsSpeakOfPaying, parseMenuOptions, screenShowsPaidMenu } from '../../lib/paneAnswerKeys'
import { rowsApprove } from '../../lib/signInScreen'
import { screenShowsLoginStep } from '../../lib/claudeLoginStep'
import { loginCommandFor } from '../../lib/cliLoginExpired'

// The two sends a run makes by itself, an automatic answer and the nudge after
// an answer. While Guard is on they wait on a permission menu, a folder question
// and Codex's hooks; while it is off those are answered as before. A menu that
// can charge and a sign-in wait either way. A question the agent asks, in text
// or in its own option box, and a plan it wants approved are always answered.

const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function between(from: string, to: string): string {
  const start = appSource.indexOf(from)
  expect(start, from).toBeGreaterThan(-1)
  const end = appSource.indexOf(to, start)
  expect(end, to).toBeGreaterThan(start)
  return appSource.slice(start, end)
}

const fn = (head: string): string => `${between(`\n${head}(`, '\n}\n')}\n}\n`

const CLAUDE_PERMISSION = [
  ' Bash command',
  '   touch RAN.txt',
  ' Do you want to proceed?',
  ' ❯ 1. Yes',
  "   2. Yes, and don't ask again for touch commands in /ws",
  '   3. No, and tell Claude what to do differently (esc)',
].join('\n')
const CLAUDE_TWO_ROWS = ['Do you want to proceed?', '❯ 1. Yes', '  2. No', 'Esc to cancel · Tab to amend'].join('\n')
// As a pane showed it on 2026-12-28: this version draws the footer in lower case.
const CLAUDE_LOWER_FOOTER = [
  ' Bash command', ' Create an empty file', '╌'.repeat(40), ' touch phone-2.txt', '╌'.repeat(40),
  ' Do you want to proceed?', ' ❯ 1. Yes', '   2. Yes, and always allow access to /work/app from this project', '   3. No', '',
  ' tab to amend · esc to cancel',
].join('\n')
const CLAUDE_LOWER_CHOICE = [
  '─'.repeat(40), '  Ask · Color', '', '  Which color?', '  ❯ 1. Red', '       A warm one', '    2. Blue', '       A cool one', '    3. Type something else', '',
  '  ↑/↓ to navigate · enter to select · esc to cancel',
].join('\n')
const CLAUDE_CHOICE = [
  'Which size?',
  '❯ 1. Large',
  '  2. Small',
  '  3. Type something.',
  'Enter to select · Tab/Arrow keys to navigate · Esc to cancel',
].join('\n')
const CLAUDE_REVIEW = [
  'Review your answers',
  ' ● Which size?',
  '   → Large',
  'Ready to submit your answers?',
  '❯ 1. Submit answers',
  '  2. Cancel',
].join('\n')
const CLAUDE_PLAN = ['Ready to code?', 'Would you like to proceed?', '❯ 1. Yes', '  2. No, keep planning'].join('\n')
const CLAUDE_MODELS = [
  '   Select model',
  '   Switch between Claude models. Your pick becomes the default for new sessions.',
  '',
  '     1.  Default (recommended)  Sonnet 5.5 · Efficient for routine tasks',
  '   ❯ 2.  Opus 5.5 ✔             For complex work and everyday tasks',
  '     3.  Haiku 5.5              Fastest for quick answers',
  '',
  '   Enter to set as default · s to use this session only · Esc to cancel',
].join('\n')
const CLAUDE_RESUME = ['Resume this conversation?', '❯ 1. Resume', '  2. Start a new conversation'].join('\n')
const CODEX_PERMISSION = [
  'Would you like to run the following command?',
  '› 1. Yes, proceed (y)',
  '  2. No, and tell Codex what to do differently (esc)',
].join('\n')
const QWEN_PERMISSION = ['› 1. Yes, allow once', '  2. No, suggest changes (esc)'].join('\n')
const QWEN_PLAN = ['› 1. Yes, and auto-accept edits', '  2. No, keep planning (esc)'].join('\n')
const KIMI_PERMISSION = [
  '  ▶ 1. Approve once',
  '    2. Approve for this session',
  '    3. Reject',
  '    4. Reject with feedback',
  '  ↑/↓ select · 1/2/3/4 choose · ↵ confirm',
].join('\n')
const KIMI_CHOICE = [
  '──────────',
  ' question',
  '  ? Which file should I write the probe to?',
  '     → [1] navide-probe.txt',
  '       [2] Other',
  '  ↑↓ select  1-2 / ↵ choose  ←/→/tab switch  esc cancel',
].join('\n')
const MCODE_PERMISSION = [
  '╭─ ◆ Approval required ──────────── Bash ─╮',
  '│ Run this command?                        │',
  '│ › 1 Allow for this conversation           │',
  '│   3 Deny and guide MCode                  │',
  '├──────────────────────────────────────────┤',
  '│ ↑/↓ choose · Enter confirm · Esc deny     │',
].join('\n')
const MCODE_CHOICE = ['› 1  Large', '  2  Small', '↑↓ move · 1-2 select · Enter send'].join('\n')
const ANTIGRAVITY_CHOICE = ['> 1. Large', '  2. Small', '↑/↓ Navigate · enter Select · esc Skip'].join('\n')
const MCP_FORM = ['MCP server "tickets" requests your input', 'Title: ', 'Accept   Decline'].join('\n')
const ANTIGRAVITY_IDLE = ['Which size?', '─────────────', '> ', '─────────────', '? for shortcuts      Gemini 3.8 Flash · medium'].join('\n')
const fixture = (name: string): string => readFileSync(resolve(process.cwd(), 'src/renderer/src/lib/__tests__/fixtures', name), 'utf8')
// Not a capture: a CLI asking about the folder in words Navide knows (startupPrompts).
const TRUST = [' Trust this folder? It can be read, edited and run from here.', '', ' › 1. Trust and continue', '   2. Open restricted'].join('\n')
const CODEX_HOOKS = ['Hooks need review', '› 1. Review hooks', 'Press enter to confirm or esc to go back'].join('\n')
const OPENCODE_PERMISSION = '┃ Allow once   Allow always   Reject   ctrl+f fullscreen'

const SIGN_IN = fixture('claude-2.1.327-first-run-login-method.txt')
const CODE_PROMPT = ['Browser did not open? Use the url below to sign in', 'Paste code here if prompted > '].join('\n')
const CODEX_SIGN_IN = ['Sign in with ChatGPT to use Codex', '> 1. Sign in with ChatGPT', '  2. Provide your own API key', 'Press Enter to continue'].join('\n')
// Not a capture: the row shape is the one noted in agents/devin.ts.
const DEVIN_SIGN_IN = ['How would you like to log in?', '❭ 1 Browser', '  2 Paste a token', '↑↓ select · ↵ confirm'].join('\n')
const HELD = { held: 'Bash:0123456789abcdef' }
// Not captures: the words are what each CLI is known to say.
const CLAUDE_KEY_FOUND = ['Detected a custom API key in your environment', 'Do you want to use this API key?', '❯ 1. Yes', '  2. No (recommended)', 'Enter to confirm · Esc to cancel'].join('\n')
const CLAUDE_SIGN_IN_LIST = ['Select login method:', '❯ 1. Claude account with subscription', '  2. Anthropic Console account', 'Enter to select · Esc to cancel'].join('\n')
const DEVIN_SIGN_IN_YES_NO = ['Do you want to log in now?', '❭ 1 Yes', '  2 No', '↑↓ select · ↵ confirm'].join('\n')
const ANTIGRAVITY_SIGN_IN = ['How do you want to sign in?', '> 1. Google', '  2. A token', '↑/↓ Navigate · enter Select · esc Skip'].join('\n')
const CODEX_KEY_PAGE = ['> Use your own OpenAI API key for usage-based billing', '', '  Paste or type your API key below.', '', '╭API key──────────╮', '│                 │', '╰─────────────────╯', '  Press Enter to save', '  Press Esc to go back'].join('\n')
const CODEX_DEVICE_CODE = ['  Finish signing in via your browser', '', '  1. Open this link in your browser', '  2. Enter this one-time code', '', '  Press Esc to cancel'].join('\n')
const DEVIN_PERMISSION = fixture('devin-command-approval.composed.txt')
const DEVIN_YES_NO = ['Keep the old file?', '❭ 1 Yes', '  2 No', '↑↓ select · ↵ confirm'].join('\n')
const PAID = ['You have used all of it. What now?', '❯ 1. Wait', '  2. Buy more credits', 'Enter to select · Esc to cancel'].join('\n')
// Made up: it speaks of paying, and no row is known for the one that charges.
const plans = (rows: string[], question = 'Choose your plan'): string =>
  [question, '', ...rows.map((row, i) => `${i ? ' ' : '❯'} ${i + 1}. ${row}`), '', 'Enter to confirm · Esc to cancel'].join('\n')
const OTHER_ACCOUNT = [
  'This session belongs to another account', 'Copy this session to b@example.com?', 'Continuing this conversation in a new account re-reads all of it.',
  '❯ Continue', '  Go Back', 'Enter to confirm · Esc to cancel',
].join('\n')
const guard = { settled: { value: true }, enabled: { value: true } }

/** `unnamed`: a permission request whose tool the hook did not name. */
interface Pane { agentKey: string; screen: string; held: string; unnamed: boolean; status: string }
const pane: Pane = { agentKey: 'claude', screen: '', held: '', unnamed: false, status: 'idle' }
const typed: string[] = []
const log: string[] = []
const told: string[] = []
const automatically: (boolean | undefined)[] = []
const question = { paneId: 'p1', stageIndex: 0, questions: [{ type: 'text', prompt: 'Which size?', options: [] }] }
const activeQuestion = { value: question as typeof question | null }
const watcher: { answeredAt: number; scanFrom: number; menuToldAt?: number } = { answeredAt: 0, scanFrom: 0 }

const paneRefs = {
  p1: {
    sessionId: 's1',
    lastActivityAt: 0,
    get displayStatus() { return pane.status },
    awaitingHeld: () => ({ since: pane.held || pane.unnamed ? 1 : 0, key: pane.held }),
    readScreenTail: () => pane.screen,
    readVisibleScreen: () => pane.screen,
  },
}

const deps: Record<string, unknown> = {
  paneRefs,
  panes: { value: [{ id: 'p1', get agentKey() { return pane.agentKey } }] },
  SSH_TERMINAL: 'terminal',
  guardStore: guard,
  quotaHoldsMessages, screenAsksSignIn, screenShowsLimitMenu, screenShowsUserDialog,
  readAccountMismatch, resumeMenuAutoOption, asksQuestionMenu, screenShowsLoginStep, loginCommandFor,
  numberedMenuUp, accountDialogText, menuSpeaksOfPaying, otherRowsSpeakOfPaying, parseMenuOptions, screenShowsPaidMenu, rowsApprove,
  TERMINAL_AGENT_KEY: 'terminal',
  text: 'continue',
  shellTarget: false,
  readStartupPrompt,
  AWAITING_SCREEN_LINES: 25,
  matchAwaitingInput,
  screenShowsBlockingDialog,
  stagesApi: { stages: { value: [{ id: '01', title: 'Plan' }] } },
  autoAnswerPending: { value: false },
  autoAnswerText: { value: '' },
  activeQuestion,
  analyzerModel: { value: '' },
  pipeline: { task: 't', workspacePath: '/ws' },
  pipelineLog: (line: string) => { log.push(line) },
  notifyAttention: (paneId: string) => { told.push(paneId) },
  i18n: { global: { t: (key: string) => key } },
  backend: { send: async () => ({ ok: true, payload: { ok: true, answer: 'Large', answers: ['Large'] } }) },
  sleep: async () => {},
  tellAnswerNotSent: () => {},
  onAnswerQuestion: async (answer: string, _all: string[], automatic?: boolean) => { typed.push(answer); automatically.push(automatic); activeQuestion.value = null },
  injectText: async (_session: string, text: string) => { typed.push(text) },
  continueNudgeText: () => 'continue',
}

async function load(): Promise<{
  showsMenu: (id: string) => boolean
  parked: (id: string) => boolean
  charges: (id: string) => boolean
  /** What cli_answer_prompt is told of the screen. */
  unreadable: (agentKey: string, screen: string) => boolean
  answer: (q: unknown) => Promise<void>
  tick: () => void
  /** What injectText asks before it writes and before each Enter. */
  held: (label: string, fromAgent?: boolean) => boolean
}> {
  const nudge = between('      const ANSWER_STALL_MS = 8_000', '      // 1. Question detection')
  const { code } = await transformWithEsbuild(
    [
      fn('function paneScreenAgentKey'), fn('function paneVisibleScreen'), fn('function workspaceTrustShown'), fn('function paneScreenBlocked'), fn('function paneParkedOnPrompt'),
      fn('function switchAsksQuestion'), fn('function userDialogShown'), fn('function paidMenuOnScreen'), fn('function lowerCaseKeys'), fn('function lowerCaseList'), fn('function menuAsksToPay'), fn('function menuMayCharge'),
      between('const QUESTION_BOX: ', '/** An automatic reply is the user'), fn('function paneShowsPermissionMenu'),
      fn('async function triggerAutoAnswer'),
      `function tick(paneId, watcher, ref, stage, buf, turnTextVendor) {\n${nudge}\n}`,
      `function held(paneId, logLabel, evidence) {\nconst renderedScreen = () => paneVisibleScreen(paneId)\n${between('  const automaticReply = ', '  // Tail of OUR text')}\nreturn accountDialogUp() || limitMenuUp()\n}`,
      'return { held, showsMenu: paneShowsPermissionMenu, parked: paneParkedOnPrompt, charges: menuMayCharge, unreadable: menuAsksToPay, answer: triggerAutoAnswer, tick }',
    ].join('\n'),
    'AppAutoReply.ts',
    { loader: 'ts' },
  )
  const api = new Function(...Object.keys(deps), code)(...Object.values(deps))
  return { ...api, held: (label: string, fromAgent?: boolean) => api.held('p1', label, { fromAgent }), tick: () => api.tick('p1', watcher, paneRefs.p1, { id: '01', allowQuestions: true }, '', false) }
}

const show = (next: Partial<Pane>): void => { Object.assign(pane, { agentKey: 'claude', screen: '', held: '', unnamed: false, status: 'idle' }, next) }

/** Menus nobody but the user answers. */
const MENUS: [string, Partial<Pane>][] = [
  ["Claude's permission box, named by its hook", { held: 'Bash:0123456789abcdef', screen: CLAUDE_TWO_ROWS }],
  ["Claude's permission box, before it is drawn", { held: 'Bash:0123456789abcdef' }],
  ["Claude's permission box, without the hook", { screen: CLAUDE_PERMISSION }],
  ["Claude's two-row box, without the hook", { screen: CLAUDE_TWO_ROWS }],
  ["Claude's permission box with its footer in lower case", { screen: CLAUDE_LOWER_FOOTER }],
  ["Claude's permission box with its footer in lower case, while the hook last named a question", { held: 'AskUserQuestion', screen: CLAUDE_LOWER_FOOTER }],
  ["Claude's permission box with its footer in lower case, under talk of a plan", { screen: `Would you like to proceed?\n${CLAUDE_LOWER_FOOTER}` }],
  ["Kimi's approval", { agentKey: 'kimi', screen: KIMI_PERMISSION }],
  ["MCode's approval", { agentKey: 'mcode', screen: MCODE_PERMISSION }],
  ["OpenCode's approval", { agentKey: 'opencode', screen: OPENCODE_PERMISSION }],
  ["Qwen's approval", { agentKey: 'qwen', screen: QWEN_PERMISSION }],
  ["Claude's permission box, for a tool the hook did not name", { unnamed: true }],
  ["Claude's permission box, while the hook last named a question", { held: 'AskUserQuestion', screen: CLAUDE_TWO_ROWS }],
  ["Claude's permission box under talk of a plan and a menu", { screen: `Would you like to proceed? Enter to select · one\n${CLAUDE_TWO_ROWS}` }],
  ["Qwen's approval under talk of a plan", { agentKey: 'qwen', screen: `Pick No, keep planning (esc)\n${QWEN_PERMISSION}` }],
  ["Kimi's approval under a rule and the word question", { agentKey: 'kimi', screen: `──── question one\n${KIMI_PERMISSION}` }],
  ["MCode's approval under talk of a menu", { agentKey: 'mcode', screen: `Type your answer · then\n${MCODE_PERMISSION}` }],
  ["Devin's approval", { agentKey: 'devin', screen: DEVIN_PERMISSION }],
  ["Codex's approval", { agentKey: 'codex', screen: CODEX_PERMISSION }],
]
/** Drawn, but not by the pattern of an option box: known by the hook alone, or no menu at all. */
const UNREAD = new Set([
  'a question in plain text', "an MCP server's form", "Antigravity's question in plain text",
  "Claude's plan, named by its hook", "Claude's plan, without the hook",
  "Antigravity's screen in the middle of a turn", "Antigravity's screen on a list in words nobody listed", "Antigravity's screen past a box answered before",
  "Antigravity's screen on a question under such a list in its answer", "Antigravity's screen on such a question with no input box in sight",
])
/** Screens of Antigravity that are not known for a permission box: answered. */
const ANTIGRAVITY_UNKNOWN = ([
  ['in the middle of a turn', '─────\n> \n─────\nesc to cancel   Gemini 3.8 Flash · medium'], ['with nothing drawn', ''],
  ['on a list in words nobody listed', 'Go on?\n> 1. Yes\n  2. No'], ['on a question that names one of the two', 'Which rule?\n> 1. Allow list\n  2. Block list\n↑/↓ Navigate · enter Select · esc Skip'],
  ['on a question under such a list in its answer', `Two rules fit:\n  1. Allow list\n  2. Deny list\nWhich one should I write?\n${ANTIGRAVITY_IDLE}`],
  ['on such a question with no input box in sight', 'Two rules fit:\n  1. Allow list\n  2. Deny list\nWhich one should I write?'],
  ['past a box answered before', `Run this command?\n> 1. Allow once\n  2. Deny\n${ANTIGRAVITY_IDLE}`],
] as const).map(([name, screen]): [string, Partial<Pane>] => [`Antigravity's screen ${name}`, { agentKey: 'antigravity', screen }])
/** The agent's own questions and plans, and an MCP server's form: answered as before. */
const QUESTIONS: [string, Partial<Pane>][] = [
  ['a question in plain text', { screen: 'Shall I go ahead?\n❯ ' }],
  ["an MCP server's form", { screen: MCP_FORM }],
  ["Codex's question in plain text", { agentKey: 'codex', screen: 'Would you like to run the tests first?\n› ' }],
  ["Claude's option box, named by its hook", { held: 'AskUserQuestion', screen: CLAUDE_CHOICE }],
  ["Claude's option box, without the hook", { screen: CLAUDE_CHOICE }],
  ["Claude's option box, for a tool the hook did not name", { unnamed: true, screen: CLAUDE_CHOICE }],
  ["Claude's option box with its footer in lower case", { screen: CLAUDE_CHOICE.replace('Enter to', 'enter to').replace('Tab/Arrow', 'tab/arrow').replace('Esc to', 'esc to') }],
  ["Claude's option box as the version with lower-case footers draws it", { screen: CLAUDE_LOWER_CHOICE }],
  ["Claude's review step", { screen: CLAUDE_REVIEW }],
  ["Claude's plan, named by its hook", { held: 'ExitPlanMode', screen: CLAUDE_PLAN }],
  ["Claude's plan, without the hook", { screen: CLAUDE_PLAN }],
  ["Claude's resume menu", { screen: CLAUDE_RESUME }],
  ["Claude's resume menu under talk of a plan", { screen: `Would you like to proceed?\n${CLAUDE_RESUME}` }],
  ["Devin's yes or no list", { agentKey: 'devin', screen: DEVIN_YES_NO }],
  ["Qwen's plan", { agentKey: 'qwen', screen: QWEN_PLAN }],
  ["Kimi's option box", { agentKey: 'kimi', screen: KIMI_CHOICE }],
  ["MCode's option box", { agentKey: 'mcode', screen: MCODE_CHOICE }],
  ["Antigravity's option box", { agentKey: 'antigravity', screen: ANTIGRAVITY_CHOICE }],
  ["Antigravity's option box, for a tool nothing named", { agentKey: 'antigravity', unnamed: true, screen: ANTIGRAVITY_CHOICE }],
  ["Antigravity's question in plain text", { agentKey: 'antigravity', screen: ANTIGRAVITY_IDLE }],
  ...ANTIGRAVITY_UNKNOWN,
]

beforeEach(() => {
  typed.length = 0
  log.length = 0
  told.length = 0
  automatically.length = 0
  guard.settled.value = true
  guard.enabled.value = true
  activeQuestion.value = question
  watcher.answeredAt = 0
  watcher.menuToldAt = undefined
  paneRefs.p1.lastActivityAt = 0
  show({})
})

describe('the samples are boxes the screen reader knows', () => {
  it.each([...MENUS, ...QUESTIONS].filter(([name, p]) => p.screen && !UNREAD.has(name)))('%s', (_name, p) => {
    expect(matchAwaitingInput(p.agentKey ?? 'claude', p.screen!)).toBe(true)
  })
})

describe('an automatic answer', () => {
  it.each(MENUS)('types nothing into %s and leaves the question to the user', async (_name, p) => {
    const api = await load()
    show({ ...p, status: 'awaiting' })
    await api.answer(question)
    expect(typed).toEqual([])
    expect(activeQuestion.value).toBe(question)
    expect((deps.autoAnswerPending as { value: boolean }).value).toBe(false)
    expect(log.at(-1)).toContain('label.pipeline-log-answer-manually')
  })

  it.each(QUESTIONS)('still answers %s', async (_name, p) => {
    const api = await load()
    show({ ...p, status: 'awaiting' })
    await api.answer(question)
    expect(typed).toEqual(['Large'])
    expect(automatically).toEqual([true])
    expect(api.held('auto-answer:stage-01')).toBe(false)
    expect(api.held('nudge:01')).toBe(false)
  })

  it('looks at the screen as it is when the answer is ready', async () => {
    const api = await load()
    const send = vi.spyOn(deps.backend as { send: () => Promise<unknown> }, 'send').mockImplementation(async () => {
      show({ screen: CLAUDE_TWO_ROWS, status: 'awaiting' })
      return { ok: true, payload: { ok: true, answer: 'Large', answers: ['Large'] } }
    })
    await api.answer(question)
    send.mockRestore()
    expect(typed).toEqual([])
  })
})

describe('a dialog that Enter would answer for the user', () => {
  // How Antigravity draws a permission box is not known: a list that allows and denies stands for it.
  const DIALOGS: [string, string, string][] = [
    ["Antigravity's permission box", 'antigravity', 'Run this command?\n> 1. Allow once\n  2. Deny'],
    ["a box in Antigravity's own list that allows or denies", 'antigravity', 'Run this command?\n> 1. Yes, allow once\n  2. Always run it\n  3. No, reject\n↑/↓ Navigate · enter Select · esc Skip'],
    ["such a box under Antigravity's answered list", 'antigravity', `${ANTIGRAVITY_CHOICE}\n─────\nRun this command?\n> 1. Approve\n  2. Don't allow`],
    ["Copilot's folder question", 'copilot', fixture('cli-prompts/copilot-folder-trust.txt')],
    ["Pi's folder question", 'pi', fixture('pi-0.84.0-project-trust.txt')],
    ...['antigravity', 'codex', 'kimi', 'qwen', 'mcode'].map((key): [string, string, string] => [`the folder question of ${key}`, key, TRUST]),
    ["Codex's hooks", 'codex', CODEX_HOOKS],
  ]
  const HOOKS: [string, Partial<Pane>][] = [
    ['named by its hook', { held: 'run_command:0123456789abcdef', status: 'awaiting' }],
    ['with a hook that named nothing', { unnamed: true, status: 'awaiting' }],
    ['before anything noticed it', {}],
  ]
  it.each(DIALOGS.flatMap(([name, agentKey, screen]) => HOOKS.map(([when, held]) => [`${name}, ${when}`, { agentKey, screen, ...held }] as const)))('%s: nothing is typed', async (_name, p) => {
    const api = await load()
    watcher.answeredAt = 1
    show(p)
    await api.answer(question)
    api.tick()
    expect(typed).toEqual([])
    expect(activeQuestion.value).toBe(question)
  })
})

/** Never answered, whatever Guard is set to. */
const NEVER: [string, Partial<Pane>][] = [
  ['a menu that can charge', { screen: PAID }],
  ['such a menu of another CLI', { agentKey: 'codex', screen: PAID }],
  ...['claude', 'codex', 'gemini', 'copilot'].flatMap((agentKey): [string, Partial<Pane>][] => [
    [`a menu of plans in ${agentKey}`, { agentKey, screen: plans(['Pro', 'Max']) }],
    [`a trial that ended in ${agentKey}`, { agentKey, screen: plans(['Continue', 'Exit'], 'Your trial has ended') }],
    [`a price under a row in ${agentKey}`, { agentKey, screen: plans(['Pro\n      $20 a month', 'Free'], 'Pick one') }],
  ]),
  ["Claude's sign-in", { screen: SIGN_IN }],
  ["Claude's sign-in code", { screen: CODE_PROMPT }],
  ["Codex's sign-in", { agentKey: 'codex', screen: CODEX_SIGN_IN }],
  ["Devin's sign-in", { agentKey: 'devin', screen: DEVIN_SIGN_IN }],
  ["Claude's sign-in, while the hook still names a tool", { screen: SIGN_IN, ...HELD }],
  ["Claude's sign-in code, while the hook still names a tool", { screen: CODE_PROMPT, ...HELD }],
  ["Claude's question about a key it found", { screen: CLAUDE_KEY_FOUND }],
  ["Claude's question about a key it found, while the hook still names a tool", { screen: CLAUDE_KEY_FOUND, ...HELD }],
  ["Codex's sign-in, while the hook still names a tool", { agentKey: 'codex', screen: CODEX_SIGN_IN, ...HELD }],
  ["Claude's sign-in with the footer of its question", { screen: CLAUDE_SIGN_IN_LIST }],
  ["Claude's sign-in, while the hook last named a question", { screen: SIGN_IN, held: 'AskUserQuestion' }],
  ["Devin's sign-in as a yes or no", { agentKey: 'devin', screen: DEVIN_SIGN_IN_YES_NO }],
  ["Antigravity's sign-in with the footer of its question", { agentKey: 'antigravity', screen: ANTIGRAVITY_SIGN_IN }],
  ["Copilot's sign-in", { agentKey: 'copilot', screen: ['What account do you want to log into?', '❯ 1. GitHub.com', '  2. GitHub Enterprise Cloud', '↑↓ to navigate'].join('\n') }],
  ["Codex's page for a key", { agentKey: 'codex', screen: CODEX_KEY_PAGE }],
  ["Codex's page for a device code", { agentKey: 'codex', screen: CODEX_DEVICE_CODE }],
  ["Codex's page for a device code under a box answered before", { agentKey: 'codex', screen: `${CODEX_PERMISSION}\n\n${CODEX_DEVICE_CODE}` }],
]
/** Answered only while Guard is off. */
const GUARDED: [string, Partial<Pane>][] = [
  ...MENUS,
  ['a folder question', { screen: TRUST, agentKey: 'codex' }],
  ["Codex's hooks", { agentKey: 'codex', screen: CODEX_HOOKS }],
  ["Antigravity's permission box", { agentKey: 'antigravity', screen: 'Run this command?\n> 1. Allow once\n  2. Deny' }],
]

/** Permission boxes for a command that names a sign-in or a key. */
const NAMES_A_KEY: [string, Partial<Pane>][] = [
  ['Claude', { screen: CLAUDE_PERMISSION.replace('touch RAN.txt', 'gh auth login --with-token  # an API key').replace('touch commands', 'gh auth login commands'), ...HELD }],
  ['Claude, without the hook', { screen: CLAUDE_PERMISSION.replace('touch RAN.txt', 'npm login') }],
  ['Codex', { agentKey: 'codex', screen: CODEX_PERMISSION.replace('command?', 'command?\n  $ codex login --api-key') }],
  ['Kimi', { agentKey: 'kimi', screen: `Run: aws sso login\n${KIMI_PERMISSION}` }],
  ['MCode', { agentKey: 'mcode', screen: MCODE_PERMISSION.replace('Run this command? ', 'Run docker login?  ') }],
  ['Qwen', { agentKey: 'qwen', screen: `Run: npm login\n${QWEN_PERMISSION}` }],
  ['Devin', { agentKey: 'devin', screen: ['Run gh auth login?', '❭ 1 Yes, allow once', '  2 No, deny', '↑↓ select · ↵ confirm'].join('\n') }],
  ['Copilot', { agentKey: 'copilot', screen: ['gh auth login', 'Do you want to run this command?', '❯ 1. Yes', '  2. No, and tell Copilot what to do differently (Esc)', '↑/↓ to navigate · enter to select · esc to cancel'].join('\n') }],
  ['Antigravity', { agentKey: 'antigravity', screen: 'Run gcloud auth login?\n> 1. Allow once\n  2. Deny' }],
]

describe('what only speaks of a sign-in is not one', () => {
  it('a reply above an input box', () => {
    const box = ['─'.repeat(40), '❯ ', '─'.repeat(40)]
    expect(screenAsksSignIn('claude', ['⏺ Then paste the code into login.ts', ...box].join('\n'))).toBe(false)
    expect(screenAsksSignIn('claude', 'Paste the code here if prompted >')).toBe(true)
  })

  it('a list with no marked row', () => {
    const list = (mark: string): string => ['How to log in:', `${mark} 1. Open the site`, '  2. Enter your API key'].join('\n')
    expect(screenAsksSignIn('kiro', list(' '))).toBe(false)
    expect(screenAsksSignIn('kiro', list('❯'))).toBe(true)
  })
})

describe('a permission box for a command that names a sign-in or a key', () => {
  it.each(NAMES_A_KEY)('of %s waits while Guard is on, and is answered as before while it is off', async (_name, p) => {
    const api = await load()
    show({ ...p, status: 'awaiting' })
    expect(api.showsMenu('p1')).toBe(true)
    guard.enabled.value = false
    expect(api.showsMenu('p1')).toBe(false)
    await api.answer(question)
    expect(typed).toEqual(['Large'])
  })
})

describe('while Guard is off', () => {
  beforeEach(() => { guard.enabled.value = false })

  it.each([...GUARDED, ...QUESTIONS])('%s is answered as before', async (_name, p) => {
    const api = await load()
    show({ ...p, status: 'awaiting' })
    expect(api.held('auto-answer:stage-01')).toBe(false)
    expect(api.held('nudge:01')).toBe(false)
    await api.answer(question)
    expect(typed).toEqual(['Large'])
    watcher.answeredAt = 1
    api.tick()
    expect(typed).toEqual(['Large', 'continue'])
  })

  it('a permission menu waits until Guard is known to be off', async () => {
    const api = await load()
    guard.settled.value = false
    show({ screen: CLAUDE_TWO_ROWS, status: 'awaiting' })
    await api.answer(question)
    expect(typed).toEqual([])
  })
})

describe.each([true, false])('with Guard on: %s', (on) => {
  beforeEach(() => { guard.enabled.value = on })

  it.each(NEVER)('%s waits for the user', async (_name, p) => {
    const api = await load()
    watcher.answeredAt = 1
    show(p)
    await api.answer(question)
    api.tick()
    expect(typed).toEqual([])
    expect(api.held('auto-answer:stage-01')).toBe(true)
    expect(api.held('nudge:01')).toBe(true)
  })

  it("Claude's question about another account's conversation waits for the user", async () => {
    expect(readAccountMismatch('claude', OTHER_ACCOUNT)).not.toBeNull()
    const api = await load()
    show({ screen: OTHER_ACCOUNT, status: 'awaiting' })
    await api.answer(question)
    expect(typed).toEqual([])
  })

  it('what is not an automatic reply is held by a folder question as before', async () => {
    const api = await load()
    show({ agentKey: 'codex', screen: TRUST })
    expect(api.held('user-answer:stage-01')).toBe(true)
    expect(api.held('kickoff')).toBe(true)
  })
})

describe('a menu that speaks of paying', () => {
  // Known not to be done: such a menu in words of the CLI's own does not read as a wait on screen, so
  // that alone brings no badge and no chat card. First batch of 0.2.61: a payment menu shows it waits for you.
  it.fails.each(['claude', 'codex', 'gemini', 'copilot'])('is one the pane is seen to wait on in %s', (agentKey) => {
    expect(matchAwaitingInput(agentKey, plans(['Pro', 'Max']))).toBe(true)
  })

  it.each([['confirm', plans(['Pro', 'Max'])], ['select', PAID], ['select, one of its rows known', plans(['Buy more credits', 'Upgrade the plan']).replace('to confirm', 'to select')]])('is read alike with its keys to %s in lower case', async (_keys, screen) => {
    const api = await load()
    const read = (shown: string): boolean[] => { show({ screen: shown }); return [api.charges('p1'), api.showsMenu('p1')] }
    const lower = screen.replace(/Enter to .*$/, (keys) => keys.toLowerCase())
    expect(lower).not.toBe(screen)
    expect(read(screen)[1]).toBe(true)
    expect(read(lower)).toEqual(read(screen))
  })

  // What an agent may answer, and what another pane sends, is as it was on every ordinary menu.
  it.each([
    ["Claude's /model", 'claude', CLAUDE_MODELS],
    ["Codex's /model", 'codex', plans(['gpt-5.6-codex  Best for coding', 'gpt-5.6  General'], 'Select Model and Effort')],
    ["Claude's permission box", 'claude', CLAUDE_PERMISSION],
    ["Claude's two-row permission box", 'claude', CLAUDE_TWO_ROWS],
    ["Codex's permission box", 'codex', CODEX_PERMISSION],
    ["Qwen's permission box", 'qwen', QWEN_PERMISSION],
    ["Kimi's permission box", 'kimi', KIMI_PERMISSION],
    ["MCode's permission box", 'mcode', MCODE_PERMISSION],
    ["Devin's permission box", 'devin', DEVIN_PERMISSION],
    ['a folder to trust', 'codex', TRUST],
    ["Claude's resume menu", 'claude', CLAUDE_RESUME],
    ["Claude's resume menu on a long session", 'claude', plans(['Resume from summary (recommended)', 'Resume full session as-is', "Don't ask me again"], 'This session is 3h old and 354.4k tokens. Resuming the full session uses a lot of your usage limits.')],
    ["Claude's question about another account", 'claude', OTHER_ACCOUNT],
    ['Claude asking about its plan', 'claude', CLAUDE_PLAN],
  ])('nothing changes on %s', async (_name, agentKey, screen) => {
    const api = await load()
    for (const status of ['idle', 'awaiting']) {
      show({ agentKey, screen, status })
      expect(api.unreadable(agentKey, screen)).toBe(false)
      expect(api.charges('p1')).toBe(false)
      expect(api.held('agent-msg', true)).toBe(api.held('agent-msg'))
    }
  })

  it('holds the message of another pane as well, and lets it in once it was answered', async () => {
    const api = await load()
    for (const agentKey of ['codex', 'gemini']) {
      show({ agentKey, screen: plans(['Pro', 'Max']) })
      expect(api.charges('p1')).toBe(true)
      expect(api.held('agent-msg', true)).toBe(true)
      expect(api.held('agent-msg')).toBe(false) // the user's, from a chat
      show({ agentKey, screen: '› ' })
      expect(api.held('agent-msg', true)).toBe(false)
    }
  })

  it("leaves the user's own sends as they were", async () => {
    const api = await load()
    show({ agentKey: 'gemini', screen: plans(['Pro', 'Max']) })
    expect(api.held('continue-button')).toBe(false)
    expect(api.held('user-answer:stage-01')).toBe(false)
  })

  it.each([...MENUS, ...QUESTIONS, ...NAMES_A_KEY,
    ['a theme', { agentKey: 'gemini', screen: plans(['Dark', 'Light'], 'Pick a theme') }],
    ['a list with prices in words, over an input box', { agentKey: 'codex', screen: 'Which one?\n  1. Pro, $20 a month\n  2. Max, $100 a month\n\n› ' }],
    ['a list with prices, and no box in sight', { agentKey: 'gemini', screen: 'Which plan should the page show?\n  1. Pro, $20\n  2. Max, $100' }],
    ["Claude's option box about prices", { screen: CLAUDE_CHOICE.replace('Which size?', 'Which plan should the page sell?').replace('Large', 'Pro, $20') }],
    ['an approval of a command that names a payment', { agentKey: 'codex', screen: CODEX_PERMISSION.replace('command?', 'command?\n  $ npm run payment') }],
    ["Claude's approval of a file that names one", { screen: CLAUDE_PERMISSION.replace('touch RAN.txt', 'touch payment.ts') }],
    ['the resume menu', { screen: CLAUDE_RESUME }],
  ] as [string, Partial<Pane>][])('is not %s', async (_name, p) => {
    const api = await load()
    show({ ...p, status: 'awaiting' })
    expect(api.charges('p1')).toBe(false)
  })

  it.each([
    ['antigravity', ANTIGRAVITY_CHOICE.replace('1. Large', '1. Stripe, $20').replace('2. Small', '2. Write-in...'), 'Which payment provider first?\n'],
    ['kimi', KIMI_CHOICE.replace('Which file should I write the probe to?', 'Which payment provider first?'), ''],
    ['mcode', MCODE_CHOICE.replace('Large', 'Stripe, $20'), 'Which payment provider first?\n'],
    ['claude', CLAUDE_CHOICE.replace('Which size?', 'Which payment provider first?'), ''],
  ])("%s's own question about a payment is an agent's to answer", async (agentKey, box, asked) => {
    const api = await load()
    // Kimi's bracketed rows are not read as a menu at all.
    if (agentKey !== 'kimi') expect(parseMenuOptions(asked + box).length).toBeGreaterThan(0)
    expect(api.unreadable(agentKey, asked + box)).toBe(false)
    expect(api.unreadable(agentKey, plans(['Pro', 'Max']))).toBe(true)
  })

  it('no shell is asked about it', async () => {
    const api = await load()
    show({ agentKey: 'terminal', screen: plans(['Pro', 'Max']) })
    expect(api.charges('p1')).toBe(false)
  })
})

it('a reply that speaks of a sign-in is no sign-in', async () => {
  const api = await load()
  for (const p of [
    { screen: 'Two ways:\n  1. Log in by email\n  2. An API key\nWhich one?\n─────────────\n❯ \n─────────────' },
    { agentKey: 'codex', screen: 'Two ways:\n  1. Log in by email\n  2. An API key\nWhich one?\n\n› ' },
    { agentKey: 'codex', screen: '• The sign in page now asks for an API key.\n\n› Ask Codex to do anything\n\n  gpt-5.5 high · ~/ws' },
    { held: 'AskUserQuestion', screen: CLAUDE_CHOICE.replace('Large', 'Log in by email').replace('Small', 'API key') },
    { held: 'ExitPlanMode', screen: CLAUDE_PLAN.replace('Ready to code?', 'Add the log in page') },
  ]) {
    show(p)
    expect(api.showsMenu('p1'), p.screen).toBe(false)
  }
})

it("Claude's own question about a sign-in is answered when no hook says it is one", async () => {
  const api = await load()
  for (guard.enabled.value of [true, false]) {
    show({ screen: CLAUDE_CHOICE.replace('Large', 'Log in by email').replace('Small', 'API key') })
    expect(api.showsMenu('p1')).toBe(false)
  }
})

describe("a menu of Claude's with lower-case keys that names a price", () => {
  const KEYS = '\n\n↑/↓ to navigate · enter to select · esc to cancel'
  const PLAN = `Choose a plan\n\n❯ 1. Pro ($20/month)\n  2. Max${KEYS}`
  const GO_ON = `Pro costs $20 per month.\nContinue?\n❯ 1. Yes\n  2. No${KEYS}`

  const COSTS = 'This action costs $20.\nDo you want to proceed?\n❯ 1. Yes\n  2. No\n\ntab to amend · esc to cancel'

  it.each([['of plans', PLAN], ['to go on', GO_ON], ['to approve', COSTS]])('%s is left to the user, whatever Guard says', async (_what, screen) => {
    for (const on of [true, false]) {
      guard.enabled.value = on
      const api = await load()
      show({ screen, status: 'awaiting' })
      expect(api.unreadable('claude', screen)).toBe(true)
      expect(api.charges('p1')).toBe(true)
      await api.answer(question)
      watcher.answeredAt = 1
      api.tick()
      expect(typed).toEqual([])
    }
  })

  it("the agent's own list is answered as before, and a box that names no price reads as one", async () => {
    const api = await load()
    show({ screen: CLAUDE_LOWER_CHOICE })
    expect([api.unreadable('claude', CLAUDE_LOWER_CHOICE), api.charges('p1'), api.showsMenu('p1')]).toEqual([false, false, false])
    expect(api.unreadable('claude', `Go on?\n❯ 1. Yes\n  2. No${KEYS}`)).toBe(false)
    show({ screen: CLAUDE_LOWER_FOOTER })
    expect([api.unreadable('claude', CLAUDE_LOWER_FOOTER), api.charges('p1')]).toEqual([false, false])
  })
})

describe.each([
  ['a permission box', '\n\ntab to amend · esc to cancel'], ['an option list', '\n\n↑/↓ to navigate · enter to select · esc to cancel'], ['a box with one key in capitals', '\n\nTab to amend · esc to cancel'],
])('a price in %s of Claude\'s with lower-case keys', (_box, keys) => {
  const box = (asked: string, rows = ['Yes', 'No'], under = ''): string => `${asked}\n${rows.map((row, i) => `${i ? ' ' : '❯'} ${i + 1}. ${row}`).join('\n')}${under}${keys}`
  const KEEP = 'No, and tell Claude what to do differently (esc)'

  it.each([
    ['in the question', box('Pay $20 now?')],
    ['above the question', box('This action costs $20.\nDo you want to proceed?')],
    ['in a question folded in two', box('Do you want to go on and spend $20 of the\nteam budget on this?')],
    ['in a row', box('Do you want to proceed?', ['Yes, $20 a month', 'No'])],
    ['under the last row', box('Do you want to proceed?', ['No', 'Yes'], '\n     $20/month')],
    ['as a word of the question', box('Do you want to charge it?', ['Yes', KEEP])],
    ['as a card to charge', box('Charge the card on file?')],
    ['as a word about billing', box('Open billing and go on?')],
  ])('%s leaves it to the user', async (_where, screen) => {
    for (const on of [true, false]) {
      guard.enabled.value = on
      const api = await load()
      show({ screen, status: 'awaiting' })
      expect(api.unreadable('claude', screen)).toBe(true)
      expect(api.showsMenu('p1')).toBe(true)
      watcher.answeredAt = 1
      api.tick()
      await api.answer(question)
      expect(typed).toEqual([])
    }
  })

  it.each([
    ['in the command over the line', box(`Bash command\n${'╌'.repeat(40)}\nnpm run payment\n${'╌'.repeat(40)}\nDo you want to proceed?`)],
    ['in the talk above', box('⏺ The plan costs $20 a month.\n\nDo you want to proceed?')],
    ['nowhere', box('Do you want to proceed?')],
  ])('%s does not count', async (_where, screen) => {
    const api = await load()
    show({ screen, status: 'awaiting' })
    expect([api.unreadable('claude', screen), api.charges('p1')]).toEqual([false, false])
  })
})

it("Claude's option list with lower-case keys waits for the user while Guard is on and its hook named no tool", async () => {
  const far = 'The plan costs $20 a month.\n\nGo on?\n❯ 1. Yes\n  2. No\n\n↑/↓ to navigate · enter to select · esc to cancel'
  for (const screen of [far, CLAUDE_LOWER_CHOICE]) {
    for (const on of [true, false]) {
      typed.length = 0
      guard.enabled.value = on
      const api = await load()
      show({ screen, unnamed: true, status: 'awaiting' })
      expect(api.showsMenu('p1')).toBe(on)
      watcher.answeredAt = 1
      api.tick()
      expect(typed).toEqual(on ? [] : ['continue'])
    }
  }
})

it('a paid row that is known holds the reply by itself', async () => {
  const api = await load()
  for (const keys of ['tab to amend · esc to cancel', '↑/↓ to navigate · enter to select · esc to cancel']) {
    show({ screen: `Do you want to proceed?\n❯ 1. Yes, pay $20\n  2. No\n\n${keys}` })
    expect(api.showsMenu('p1')).toBe(true)
  }
})

it("Claude's own list with lower-case keys is answered when its question names a price", async () => {
  const api = await load()
  const screen = CLAUDE_LOWER_CHOICE.replace('Which color?', 'Which color, at $20 each?')
  show({ screen })
  expect([api.unreadable('claude', screen), api.charges('p1'), api.showsMenu('p1')]).toEqual([false, false, false])
})

describe('the nudge after an answer', () => {
  it.each(MENUS)('waits for %s and tells the user once, then goes out once', async (_name, p) => {
    const api = await load()
    watcher.answeredAt = 1
    show({ ...p, status: 'awaiting' })
    api.tick()
    api.tick()
    expect(typed).toEqual([])
    expect(watcher.answeredAt).toBe(1)
    expect(told).toEqual(['p1'])
    expect(log).toEqual([expect.stringContaining('label.pipeline-log-answer-manually')])
    show({})
    api.tick()
    api.tick()
    expect(typed).toEqual(['continue'])
  })

  it("types nothing while Claude's permission box is up with its footer in lower case", async () => {
    const api = await load()
    watcher.answeredAt = 1
    show({ screen: CLAUDE_LOWER_FOOTER, status: 'awaiting' })
    for (let i = 0; i < 20; i++) api.tick()
    expect(typed).toEqual([])
    // Said again in a reply, over an input box with nothing in it, it is no box.
    show({ screen: `⏺ The box said:\n${CLAUDE_LOWER_FOOTER}\n\n${'─'.repeat(40)}\n❯ \n${'─'.repeat(40)}\n  ? for shortcuts` })
    api.tick()
    expect(typed).toEqual(['continue'])
  })

  it.each(QUESTIONS)('still goes out on %s', async (_name, p) => {
    const api = await load()
    watcher.answeredAt = 1
    show({ ...p, status: 'awaiting' })
    api.tick()
    expect(typed).toEqual(['continue'])
    expect(told).toEqual([])
  })

  it('does not tell the user again while the menu stays', async () => {
    const api = await load()
    watcher.answeredAt = 1
    show({ agentKey: 'kimi', screen: KIMI_PERMISSION, status: 'awaiting' })
    for (let i = 0; i < 20; i++) api.tick()
    expect(told).toEqual(['p1'])
    expect(log).toHaveLength(1)
  })

  it('tells the user again when another menu stops it after the first was answered', async () => {
    const api = await load()
    watcher.answeredAt = 1
    show({ agentKey: 'kimi', screen: KIMI_PERMISSION, status: 'awaiting' })
    api.tick()
    api.tick()
    expect(told).toEqual(['p1'])
    show({ agentKey: 'kimi', status: 'running' })
    paneRefs.p1.lastActivityAt = Date.now()
    api.tick()
    show({ agentKey: 'kimi', screen: KIMI_PERMISSION.replace('Approve once', 'Approve once '), status: 'awaiting' })
    paneRefs.p1.lastActivityAt = 2
    api.tick()
    api.tick()
    expect(told).toEqual(['p1', 'p1'])
    expect(log).toHaveLength(2)
    expect(typed).toEqual([])
  })

  it('a menu just answered starts the quiet time again', async () => {
    const api = await load()
    watcher.answeredAt = 1
    paneRefs.p1.lastActivityAt = Date.now()
    api.tick()
    paneRefs.p1.lastActivityAt = 0
    expect(typed).toEqual([])
  })
})

it("tells Claude's plan, option box and permission box apart, with the hook and without", async () => {
  const api = await load()
  const boxes = [
    { hook: 'ExitPlanMode', screen: CLAUDE_PLAN, sent: ['Large', 'continue'] },
    { hook: 'AskUserQuestion', screen: CLAUDE_CHOICE, sent: ['Large', 'continue'] },
    { hook: 'Bash:0123456789abcdef', screen: CLAUDE_PERMISSION, sent: [] },
  ]
  for (const { hook, screen, sent } of boxes) {
    for (const held of [hook, '']) {
      typed.length = 0
      activeQuestion.value = question
      watcher.answeredAt = 1
      show({ held, screen, status: 'awaiting' })
      await api.answer(question)
      api.tick()
      expect(typed, `${hook}, ${held ? 'hook' : 'screen'}`).toEqual(sent)
    }
  }
})

describe('the other sends', () => {
  it('wait on every prompt, a question included, as before', async () => {
    const api = await load()
    for (const [, p] of [...MENUS, ...QUESTIONS]) {
      show({ ...p, status: 'awaiting' })
      expect(api.parked('p1')).toBe(true)
    }
    show({ screen: '❯ ' })
    expect(api.parked('p1')).toBe(false)
  })

  it('the menu check is asked for these two sends only', () => {
    // Its own head, the two sends, and injectText right before their keys go in.
    expect(appSource.match(/paneShowsPermissionMenu\(/g)).toHaveLength(4)
    expect(fn('function paneParkedOnPrompt')).not.toContain('paneShowsPermissionMenu')
  })
})
