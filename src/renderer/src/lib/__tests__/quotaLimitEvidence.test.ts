import { describe, expect, it } from 'vitest'
import { LIMIT_RESET_BUFFER_MS, matchSessionLimit, parseLimitEvidence } from '../loopPrompt'
import { detectUsageLimit, quotaExhaustedPayload, QUOTA_READING_VETO } from '../cliUsageLimit'
import { AGENT_SPECS } from '@navide/plugin-shell'

const NOW = Date.parse('2026-09-21T03:00:00Z')
function payload(message: string) {
  const hit = detectUsageLimit(undefined, message, NOW)
  expect(hit).not.toBeNull()
  expect(hit).not.toBe(QUOTA_READING_VETO)
  if (!hit || hit === QUOTA_READING_VETO) throw new Error('Expected a real detector hit')
  return quotaExhaustedPayload(hit, { agentKey: 'claude', paneId: 'pane-a' }, NOW)
}

describe('quota limit attribution evidence', () => {
  it('propagates a weekly clock without inventing a dated reset', () => {
    expect(payload("You've hit your weekly limit · resets 3:30pm (Asia/Taipei)")).toMatchObject({
      agent_key: 'claude', pane_id: 'pane-a', at: '2026-09-21T03:00:00.000Z',
      resets_at: null, window_kind: 'weekly', model_scope: null, reset_precision: 'clock_only'
    })
  })
  it('keeps explicit session clock-only attribution and cross-midnight rollover', () => {
    expect(payload("You've hit your session limit · resets 3:30pm (Asia/Taipei)")).toMatchObject({ resets_at: '2026-09-21T07:30:00.000Z', window_kind: 'session', reset_precision: 'clock_only' })
    expect(parseLimitEvidence('hit your session limit resets 1:00am (Asia/Taipei)', NOW).resetAt).toBe(Date.parse('2026-09-21T17:00:00Z'))
  })
  it('propagates exact UTC dates and explicit all-model identity', () => {
    expect(payload("You've hit your weekly (all models) limit · resets 2026-09-24T07:30:00Z")).toMatchObject({ resets_at: '2026-09-24T07:30:00.000Z', window_kind: 'weekly', model_scope: 'all', reset_precision: 'exact' })
  })
  it('resolves dated IANA clocks and keeps their model scope and precision', () => {
    const text = "You've hit your weekly (Fable only) limit · resets 2026-09-24 3:30pm (Asia/Taipei)"
    expect(matchSessionLimit(text)).toContain('2026-09-24')
    expect(payload(text)).toMatchObject({ resets_at: '2026-09-24T07:30:00.000Z', model_scope: 'Fable only', reset_precision: 'minute' })
  })
  it('does not lend an ambiguous usage clock to a session', () => {
    expect(payload("You've hit your usage limit · resets 3:30pm (Asia/Taipei)")).toMatchObject({ window_kind: null, resets_at: null, reset_precision: 'clock_only' })
  })
  it.each(['2026-02-30 3:30pm (Asia/Taipei)', '2026-09-24 13:30pm (Asia/Taipei)', '2026-09-24 3:30pm (Middle/Earth)'])('rejects an invalid dated reset: %s', (clock) => {
    expect(parseLimitEvidence('hit your weekly limit resets ' + clock, NOW)).toMatchObject({ resetAt: null, resetPrecision: 'unknown' })
  })
})

// The weekly banner names the reset by month and day. Real screen, 2026-11-27:
// the pane sat on this menu reading "idle" while its queue filled to the cap.
const WEEKLY_BANNER = "You've hit your weekly limit · resets Nov 28 at 9pm (Asia/Taipei)"
describe('weekly banner with a month-name reset', () => {
  const now = Date.parse('2026-11-27T05:30:00Z')
  it('is recognised by the Claude spec and the matcher', () => {
    expect(AGENT_SPECS.find((s) => s.agentKey === 'claude')?.quotaExhausted?.pattern.test(WEEKLY_BANNER)).toBe(true)
    expect(detectUsageLimit('claude', WEEKLY_BANNER, now)).toMatchObject({ windowKind: 'weekly', resetAt: Date.parse('2026-11-28T13:00:00Z'), resumeAt: Date.parse('2026-11-28T13:00:00Z') + LIMIT_RESET_BUFFER_MS })
    expect(matchSessionLimit(`  ⎿  ${WEEKLY_BANNER}\n\n What do you want to do?`)).toContain('Nov 28')
  })
  it('resolves the reset in the banner timezone', () => {
    expect(parseLimitEvidence(WEEKLY_BANNER, now)).toEqual({
      windowKind: 'weekly', modelScope: null, resetPrecision: 'hour', resetAt: Date.parse('2026-11-28T13:00:00Z')
    })
    expect(parseLimitEvidence("hit your weekly limit · resets Nov 28 at 9:15pm (Asia/Taipei)", now))
      .toMatchObject({ resetPrecision: 'minute', resetAt: Date.parse('2026-11-28T13:15:00Z') })
  })
  it('rolls a January reset seen in December into the next year', () => {
    expect(parseLimitEvidence('hit your weekly limit · resets Jan 2 at 9am (UTC)', Date.parse('2026-12-30T10:00:00Z')).resetAt)
      .toBe(Date.parse('2027-01-02T09:00:00Z'))
  })
  it.each(['Foo 28 at 9pm (Asia/Taipei)', 'Feb 30 at 9pm (Asia/Taipei)', 'Nov 28 at 13pm (Asia/Taipei)'])('rejects an invalid month-name reset: %s', (clock) => {
    expect(parseLimitEvidence('hit your weekly limit resets ' + clock, now)).toMatchObject({ resetAt: null, resetPrecision: 'unknown' })
  })
})

// An API key account at its monthly spend cap: Messages API 429 with
// error.details.error_code "enforced_spend_limit_reached" and no retry-after.
// The exact way Claude Code prints it is not captured; the code and the
// documented message are matched.
const SPEND_CAP =
  'API Error: 429 {"type":"error","error":{"type":"rate_limit_error","message":"You have reached your API usage limits: ...",' +
  '"details":{"error_code":"enforced_spend_limit_reached"}}}'
describe('API key spend cap', () => {
  const now = Date.parse('2026-12-20T03:00:00Z')
  it('is a quota hit with no reset for a key account (no reading)', () => {
    const spec = AGENT_SPECS.find((s) => s.agentKey === 'claude')?.quotaExhausted?.pattern
    expect(spec?.test(SPEND_CAP)).toBe(true)
    expect(
      spec?.test(
        '  \u23bf  API Error: 429 {"type":"error","error":{"type":"rate_limit_error",' +
          '"message":"You have reached your specified API usage limits. You will regain access on 2027-01-01 at 00:00 UTC."}}'
      )
    ).toBe(true)
    // The CLI's own matcher for this line leaves the status optional.
    expect(
      spec?.test('API Error: {"type":"error","error":{"type":"rate_limit_error","message":"x","details":{"error_code":"enforced_spend_limit_reached"}}}')
    ).toBe(true)
    // What Claude Code 2.1.339 prints (-p text and the json result), captured
    // against a local fake API answering 429 enforced_spend_limit_reached.
    const printed =
      'API Error: Request rejected (429) \u00b7 You have reached your specified API usage limits. You will regain access on 2027-01-01 at 00:00 UTC.'
    expect(spec?.test(printed)).toBe(true)
    expect(detectUsageLimit('claude', printed, now, { reading: undefined })).toMatchObject({ resetAt: null })
    expect(spec?.test('API Error: Request rejected (429) \u00b7 Number of request tokens has exceeded your per-minute rate limit')).toBe(false)
    const hit = detectUsageLimit('claude', SPEND_CAP, now, { reading: undefined })
    expect(hit).not.toBeNull()
    expect(hit).not.toBe(QUOTA_READING_VETO)
    expect(hit).toMatchObject({ resetAt: null })
  })
  it.each([
    'When the key is capped the API says: You have reached your specified API usage limits.',
    'API Error: Request rejected (429) and later the message You have reached your specified API usage limits',
    'API Error: Request was aborted. enforced_spend_limit_reached',
    'enforced_spend_limit_reached',
    'The 429 body names enforced_spend_limit_reached when a key hits its cap.',
    'You have reached your API usage limits',
    'if (code === "enforced_spend_limit_reached") failOver()',
    'API Error: 429 means a rate limit; the spend cap code is enforced_spend_limit_reached.',
    'API Error: 429 rate limited\nlater: "error_code":"enforced_spend_limit_reached"'
  ])('does not read the words in prose or code as a spend cap: %s', (text) => {
    const spec = AGENT_SPECS.find((s) => s.agentKey === 'claude')?.quotaExhausted?.pattern
    expect(spec?.test(text)).toBe(false)
    // The pane tail is read with its line breaks folded into spaces.
    expect(detectUsageLimit('claude', text, now, { reading: undefined })).toBeNull()
  })
  // Only the CLI's own line counts: at the start of a line, bare or after
  // the TUI's "⎿" marker. The same line quoted, listed, indented or after
  // other text is an agent talking about it, and must not switch accounts.
  const CODE_BODY = '{"type":"error","error":{"type":"rate_limit_error","message":"x","details":{"error_code":"enforced_spend_limit_reached"}}}'
  const REJECTED = 'Request rejected (429) \u00b7 You have reached your specified API usage limits.'
  it.each([
    ['after earlier output', 'Reading files\n  \u23bf  API Error: 429 ' + CODE_BODY],
    ['bare after earlier output', 'done\nAPI Error: ' + REJECTED],
    ['with its body wrapped by the TUI', 'Reading files\n  \u23bf  API Error: 429 {"type":"error","error":{"type":"rate_limit_error",\n     "details":{"error_code":"enforced_spend_limit_reached"}}}'],
    ['with the message wrapped by the TUI', 'ok\n  \u23bf  API Error: Request rejected (429) \u00b7 You have reached your\n     specified API usage limits.'],
  ])('reads the CLI line as a spend cap %s', (_label, text) => {
    expect(detectUsageLimit('claude', text, now, { reading: undefined })).toMatchObject({ resetAt: null })
  })
  it.each([
    ['a quote mark', '> API Error: 429 ' + CODE_BODY],
    ['a quote mark before the TUI marker', '> \u23bf  API Error: 429 ' + CODE_BODY],
    ['a list dash', '- API Error: 429 ' + CODE_BODY],
    ['a list star', '* API Error: ' + REJECTED],
    ['a numbered item', '1. API Error: 429 ' + CODE_BODY],
    ['indentation', '    API Error: 429 ' + CODE_BODY],
    ['indentation after earlier output', 'The pane said:\n    API Error: ' + REJECTED],
    ['other text on the line', 'The CLI printed API Error: 429 ' + CODE_BODY],
    ['other text after earlier output', 'ok\nIt failed with API Error: ' + REJECTED],
    ['a code span', '`API Error: 429 ' + CODE_BODY + '`'],
  ])('does not read the CLI line after %s as a spend cap', (_label, text) => {
    const spec = AGENT_SPECS.find((s) => s.agentKey === 'claude')?.quotaExhausted?.pattern
    expect(spec?.test(text)).toBe(false)
    expect(detectUsageLimit('claude', text, now, { reading: undefined })).toBeNull()
  })
  it('leaves a plain rate limit alone', () => {
    const spec = AGENT_SPECS.find((s) => s.agentKey === 'claude')?.quotaExhausted?.pattern
    expect(spec?.test('API Error: 429 {"type":"error","error":{"type":"rate_limit_error","message":"Number of request tokens has exceeded your per-minute rate limit"}}')).toBe(false)
  })
})
