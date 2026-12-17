/**
 * The rich output view's data and rendering: a pane's recent turns, gathered
 * from the `agent.activity` events the backend already broadcasts (its log
 * readers parse each CLI's own conversation log), and their Markdown rendered
 * to sanitized HTML. Nothing here reads the terminal screen.
 *
 *   prompt  agent_active whose detail is a user-prompt detail (<= 500 chars)
 *   reply   turn_complete text: the turn's final assistant message
 *
 * Turns from before this window opened are read back from the same log on
 * demand (`rich.history`, see mergeHistory); the terminal keeps everything.
 */
import { Marked, type Tokens } from 'marked'
import DOMPurify from 'dompurify'
import hljs from 'highlight.js/lib/core'
import bash from 'highlight.js/lib/languages/bash'
import css from 'highlight.js/lib/languages/css'
import diff from 'highlight.js/lib/languages/diff'
import go from 'highlight.js/lib/languages/go'
import java from 'highlight.js/lib/languages/java'
import javascript from 'highlight.js/lib/languages/javascript'
import json from 'highlight.js/lib/languages/json'
import markdown from 'highlight.js/lib/languages/markdown'
import python from 'highlight.js/lib/languages/python'
import rust from 'highlight.js/lib/languages/rust'
import sql from 'highlight.js/lib/languages/sql'
import typescript from 'highlight.js/lib/languages/typescript'
import xml from 'highlight.js/lib/languages/xml'
import yaml from 'highlight.js/lib/languages/yaml'
import { findUrlMatches } from '@navide/plugin-ui'
import { linkifyHtml } from './richLinks'

/** Vendors whose log reader emits turn_complete with the turn's text. */
export const RICH_OUTPUT_VENDORS: ReadonlySet<string> = new Set([
  'aider', 'antigravity', 'claude', 'codex', 'copilot', 'cursor', 'droid', 'goose',
  'grok', 'hermes', 'kimi', 'muse', 'openclaw', 'opencode', 'pi', 'qwen',
])

/** Turns kept per pane as they come in live; each earlier page read back on
 *  request raises it by its own turns, back to the conversation's start. */
export const RICH_TURNS_MAX = 50
/** A longer reply is cut here and marked truncated. */
export const RICH_TURN_MAX_CHARS = 100_000
/** Per pane, all live turns together; the oldest go first past this. Earlier
 *  pages read back on request raise it by their own size. */
export const RICH_PANE_MAX_CHARS = 1_500_000
/** Per turn, all its steps together (the backend's _HISTORY_STEPS_MAX_CHARS). */
export const RICH_STEPS_MAX_CHARS = 120_000
/** Code blocks longer than this are escaped but not highlighted. */
export const RICH_HIGHLIGHT_MAX_CHARS = 20_000

/** Same set as the backend's _USER_PROMPT_DETAILS. */
const USER_PROMPT_DETAILS = new Set(['user', 'prompt', 'user_message'])

/** One step of a turn between its prompt and its final reply, as the
 *  backend's log readers record it (log_readers/base.py *_entry). */
export type RichStep =
  | { kind: 'text'; text: string; truncated?: boolean }
  /** What the agent was thinking, as its log keeps it; `redacted`: kept
   *  only encrypted, no text. */
  | { kind: 'thinking'; text: string; redacted?: boolean; truncated?: boolean }
  /** `image` on a call or result: a screenshot it wrote or returned, as a local file. */
  | { kind: 'tool_call'; id: string; name: string; input: string; truncated?: boolean; image?: string }
  | { kind: 'tool_result'; id: string; output: string; is_error?: boolean; truncated?: boolean; image?: string }
  /** `path`: the local file the image is in, when the log names or carries it. */
  | { kind: 'image'; label: string; path?: string }

export interface RichTurn {
  id: number
  prompt: string
  /** The prompt in full when `prompt` (the 500-char copy) is cut. */
  promptFull?: string
  /** Tool calls and their output, mid-turn words, attached images. */
  steps?: RichStep[]
  /** Earliest steps left out to stay within RICH_STEPS_MAX_CHARS. */
  stepsDropped?: number
  reply: string
  /** The reply was cut at RICH_TURN_MAX_CHARS; the terminal has all of it. */
  truncated?: boolean
  /** Index of this turn in its session log, when it was read back from it
   *  (`rich.history`); absent for a turn only seen live. */
  seq?: number
  /** When the turn's prompt was logged (its activity event's timestamp, the
   *  history reply's started_at): with the prompt, the turn's identity across
   *  the live stream and a read-back of the log. */
  startedAt?: string
  /** Set while the log watcher re-sends a turn already read back: how many of
   *  its steps the re-sent ones have matched so far (see applyActivity). */
  replayAt?: number
  /** The reply is the screen text the turn added (a CLI without a readable
   *  log), shown as it was rather than as Markdown. */
  screen?: boolean
}

/** One turn as `rich.history` returns it. */
export interface HistoryTurn {
  index: number
  prompt: string
  prompt_full?: string
  steps?: RichStep[]
  steps_dropped?: number
  reply: string
  truncated?: boolean
  started_at?: string
  /** See RichTurn.screen. */
  screen?: boolean
}

export interface ActivityLike {
  pane_id?: unknown
  event_type?: unknown
  detail?: unknown
  text?: unknown
  entries?: unknown
  timestamp?: unknown
}

let nextTurnId = 1

/** Whether a pane's turns may be kept: only a pane this window holds, and
 *  never a sign-in pane — its replies can quote its sign-in, the same text
 *  cli_get_status withholds (login_panes.is_login_pane on the backend). */
export function acceptsRichTurns(pane: { isLogin?: boolean } | undefined): boolean {
  return !!pane && !pane.isLogin
}

const STEP_KINDS = new Set(['text', 'thinking', 'tool_call', 'tool_result', 'image'])

/** The steps an event carries, keeping only well-formed known kinds. */
function stepsOf(entries: unknown): RichStep[] {
  if (!Array.isArray(entries)) return []
  return entries.filter(
    (e): e is RichStep => !!e && typeof e === 'object' && STEP_KINDS.has(String((e as { kind?: unknown }).kind))
  )
}

function stepSize(step: RichStep): number {
  return Object.values(step).reduce<number>((n, v) => n + String(v).length, 0)
}

/** `steps` within RICH_STEPS_MAX_CHARS, keeping the latest; how many went. */
function budgetSteps(steps: RichStep[]): { steps: RichStep[]; dropped: number } {
  let size = 0
  let at = steps.length
  while (at > 0) {
    size += stepSize(steps[at - 1])
    if (size > RICH_STEPS_MAX_CHARS && at < steps.length) break
    at--
  }
  return { steps: at ? steps.slice(at) : steps, dropped: at }
}

/** A turn's identity, or '' when its prompt carries no time to tell two
 *  turns with the same prompt apart. */
function turnKey(prompt: string, startedAt: string | undefined): string {
  return startedAt && prompt ? `${startedAt}\n${prompt}` : ''
}

function sameStep(a: RichStep, b: RichStep): boolean {
  return JSON.stringify(a) === JSON.stringify(b)
}

/** `steps` of a re-sent turn that `turn` does not hold yet. The watcher can
 *  report events the read already folded in (it lags the file it watches):
 *  each re-sent step is looked for from where the last one matched; the
 *  first one the turn does not hold ends the replay. While the turn's
 *  earliest steps were dropped to its budget, an unmatched step is taken to
 *  be one of those. */
function replaySteps(turn: RichTurn, steps: RichStep[]): RichStep[] {
  const held = turn.steps ?? []
  let at = turn.replayAt ?? 0
  let skippedDropped = 0
  for (let i = 0; i < steps.length; i++) {
    const found = held.findIndex((s, j) => j >= at && sameStep(s, steps[i]))
    if (found >= 0) {
      at = found + 1
    } else if (at === 0 && skippedDropped < (turn.stepsDropped ?? 0)) {
      skippedDropped++
    } else {
      delete turn.replayAt
      return steps.slice(i)
    }
  }
  turn.replayAt = at
  return []
}

export function turnSize(t: RichTurn | HistoryTurn): number {
  const full = 'promptFull' in t ? t.promptFull : (t as HistoryTurn).prompt_full
  return t.prompt.length + t.reply.length + (full?.length ?? 0) +
    (t.steps ?? []).reduce((n, s) => n + stepSize(s), 0)
}

/** Fold one `agent.activity` event into the pane's turn list, in place —
 *  the same fold the backend's _fold_history applies to a log read back.
 *  Returns true when the list changed. A prompt opens a turn, steps (tool
 *  calls, their output, mid-turn words) go into the open turn, the turn's
 *  end fills its reply. Events with neither text nor steps are ignored. */
export function applyActivity(
  turns: RichTurn[], ev: ActivityLike, maxTurns = RICH_TURNS_MAX, maxChars = RICH_PANE_MAX_CHARS,
): boolean {
  const raw = typeof ev.text === 'string' ? ev.text : ''
  const entries = Array.isArray(ev.entries) ? ev.entries : []
  const steps = stepsOf(entries)
  const isPrompt = ev.event_type === 'agent_active' && USER_PROMPT_DETAILS.has(String(ev.detail ?? '')) && !!raw.trim()
  const startedAt = typeof ev.timestamp === 'string' ? ev.timestamp : ''
  const last = turns[turns.length - 1]
  if (isPrompt) {
    const prompt = raw.slice(0, RICH_TURN_MAX_CHARS)
    const key = turnKey(prompt, startedAt)
    const known = key ? turns.findIndex((t) => turnKey(t.prompt, t.startedAt) === key) : -1
    if (known >= 0) {
      // A turn the log read already holds, re-sent by the watcher: its
      // steps and end follow and are matched against it, not added again.
      turns[known] = { ...turns[known], replayAt: 0 }
      return true
    }
    const turn: RichTurn = { id: nextTurnId++, prompt, reply: '' }
    if (startedAt) turn.startedAt = startedAt
    const full = entries.find((e) => (e as { kind?: unknown })?.kind === 'prompt') as { text?: unknown } | undefined
    if (typeof full?.text === 'string' && full.text !== turn.prompt) turn.promptFull = full.text
    const images = steps.filter((st) => st.kind === 'image')
    if (images.length) turn.steps = images
    turns.push(turn)
  } else if (steps.length && last?.replayAt !== undefined) {
    const replaying: RichTurn = { ...last }
    const fresh = replaySteps(replaying, steps)
    if (fresh.length) {
      const { steps: kept, dropped } = budgetSteps([...(replaying.steps ?? []), ...fresh])
      replaying.steps = kept
      if (dropped) replaying.stepsDropped = (replaying.stepsDropped ?? 0) + dropped
    } else if (replaying.replayAt === last.replayAt) {
      return false
    }
    // Kept even when nothing shows yet: the next re-sent step is matched
    // from here.
    turns[turns.length - 1] = replaying
  } else if (steps.length) {
    const open = last && !last.reply ? last : null
    const { steps: kept, dropped } = budgetSteps([...(open?.steps ?? []), ...steps])
    const stepsDropped = (open?.stepsDropped ?? 0) + dropped
    const next: RichTurn = open
      ? { ...open, steps: kept }
      : { id: nextTurnId++, prompt: '', reply: '', steps: kept }
    if (stepsDropped) next.stepsDropped = stepsDropped
    if (open) turns[turns.length - 1] = next
    else turns.push(next)
  } else if (ev.event_type === 'turn_complete' && raw.trim()) {
    const truncated = raw.length > RICH_TURN_MAX_CHARS
    const text = truncated ? raw.slice(0, RICH_TURN_MAX_CHARS) : raw
    const screen = ev.detail === 'screen' ? { screen: true } : {}
    // The same turn end can be reported twice (e.g. a resumed reader).
    if (last && last.reply === text) {
      if (last.replayAt !== undefined) {
        const done: RichTurn = { ...last }
        delete done.replayAt
        turns[turns.length - 1] = done
        return true
      }
      return false
    }
    if (last && (!last.reply || last.replayAt !== undefined)) {
      // An open turn, or a re-sent one the read caught before its end.
      const filled: RichTurn = { ...last, reply: text, truncated, ...screen }
      delete filled.replayAt
      dropReplyEcho(filled)
      turns[turns.length - 1] = filled
    } else {
      turns.push({ id: nextTurnId++, prompt: '', reply: text, truncated, ...screen })
    }
  } else {
    return false
  }
  trimTurns(turns, maxTurns, maxChars)
  return true
}

/** A vendor that logs its final words as a step too (codex's last
 *  agent_message) would show the reply twice: drop that last step. */
function dropReplyEcho(turn: RichTurn): void {
  const steps = turn.steps
  const lastStep = steps?.[steps.length - 1]
  if (lastStep?.kind === 'text' && lastStep.text === turn.reply) turn.steps = steps!.slice(0, -1)
}

/** Drop the oldest turns past `maxTurns` or past `maxChars`, in place. */
function trimTurns(turns: RichTurn[], maxTurns: number, maxChars: number): void {
  if (turns.length > maxTurns) turns.splice(0, turns.length - maxTurns)
  let total = turns.reduce((n, t) => n + turnSize(t), 0)
  while (total > maxChars && turns.length > 1) {
    total -= turnSize(turns.shift()!)
  }
}

/** Whether a turn seen live and a turn read back from the log are the same
 *  one. Either side may be a step behind: the read may predate the reply,
 *  or the live view may not have seen the turn end yet. */
function sameTurn(a: RichTurn, b: HistoryTurn): boolean {
  if (a.prompt !== b.prompt) return false
  // Both sides know when the prompt was logged: that decides it, so a newer
  // turn with the same prompt ("continue") is never taken for this one.
  if (a.startedAt && b.started_at) return a.startedAt === b.started_at
  if (a.reply === b.reply) return true
  return !!a.prompt && (!a.reply || !b.reply)
}

/** The pane's turns with one `rich.history` page merged in; a new array.
 *
 *  newest: the page replaces what the list held for that stretch of the log.
 *  A turn already shown keeps its id (no re-render, nothing jumps), turns
 *  seen live after the read stay after it, and earlier pages stay before it.
 *  older: the page goes in front of the oldest turn read back so far. */
export function mergeHistory(
  current: readonly RichTurn[],
  page: readonly HistoryTurn[],
  mode: 'newest' | 'older',
  maxTurns = RICH_TURNS_MAX,
  maxChars = RICH_PANE_MAX_CHARS,
): RichTurn[] {
  if (mode === 'older') {
    const first = current.find((t) => t.seq !== undefined)?.seq ?? Infinity
    const older = page.filter((h) => h.index < first).map((h) => fromHistory(h))
    const next = [...older, ...current]
    trimTurns(next, maxTurns, maxChars)
    return next
  }
  const pageStart = page.length ? page[0].index : Infinity
  const before = current.filter((t) => t.seq !== undefined && t.seq < pageStart)
  const rest = current.filter((t) => !before.includes(t))
  const used = new Set<RichTurn>()
  let from = 0
  const merged = page.map((h) => {
    // In order and one-to-one, so a repeated prompt ("continue") pairs with
    // its own turn rather than the first one like it.
    for (let i = from; i < rest.length; i++) {
      const t = rest[i]
      if (t.seq === h.index || (t.seq === undefined && sameTurn(t, h))) {
        used.add(t)
        from = i + 1
        const reply = h.reply || t.reply
        const truncated = h.reply ? h.truncated : t.truncated
        // The longer record of the turn's steps: the read may predate the
        // latest ones, or the live view may have joined mid-turn.
        const steps = (h.steps?.length ?? 0) >= (t.steps?.length ?? 0) ? h.steps : t.steps
        if (
          t.seq === h.index && t.reply === reply && t.prompt === h.prompt && t.truncated === truncated &&
          (t.steps?.length ?? 0) === (steps?.length ?? 0)
        ) return t
        const merged: RichTurn = { ...t, prompt: h.prompt, reply, truncated, seq: h.index }
        if (h.started_at) merged.startedAt = h.started_at
        if (steps?.length) merged.steps = steps
        if (h.prompt_full) merged.promptFull = h.prompt_full
        if (h.steps_dropped) merged.stepsDropped = h.steps_dropped
        if (h.screen) merged.screen = true
        return merged
      }
    }
    return fromHistory(h)
  })
  // Unmatched live turns came in after the read; an unmatched turn read back
  // earlier is superseded by this page. A live turn the page holds under the
  // same identity is a copy the watcher re-sent after an earlier read.
  const pageKeys = new Set(page.map((p) => turnKey(p.prompt, p.started_at)).filter(Boolean))
  const live = rest.filter(
    (t) => !used.has(t) && t.seq === undefined && !pageKeys.has(turnKey(t.prompt, t.startedAt))
  )
  const next = [...before, ...merged, ...live]
  trimTurns(next, maxTurns, maxChars)
  return next
}

/** Whether a cut reply's full text can be asked for: the backend finds the
 *  turn by its log index or by when its prompt was logged. */
export function canLoadFullReply(turn: RichTurn): boolean {
  return !!turn.truncated && (turn.seq !== undefined || (!!turn.startedAt && !!turn.prompt))
}

/** Characters per piece a full reply is rendered in, one piece at a time. */
export const RICH_FULL_CHUNK_CHARS = 20_000

/** `src` cut into pieces of about `target` characters, each one Markdown
 *  that renders on its own: cuts fall on a blank line outside any code
 *  fence, so no block is split (a block longer than `target` stays whole). */
export function splitMarkdownChunks(src: string, target = RICH_FULL_CHUNK_CHARS): string[] {
  const chunks: string[] = []
  const lines = src.split('\n')
  let fence = ''
  let start = 0
  let size = 0
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i]
    size += line.length + 1
    const mark = /^\s{0,3}(`{3,}|~{3,})/.exec(line)?.[1]
    if (mark) {
      if (!fence) fence = mark
      else if (mark[0] === fence[0] && mark.length >= fence.length && !line.trim().slice(mark.length).trim()) fence = ''
    }
    if (!fence && size >= target && !line.trim() && i + 1 < lines.length) {
      chunks.push(lines.slice(start, i + 1).join('\n'))
      start = i + 1
      size = 0
    }
  }
  chunks.push(lines.slice(start).join('\n'))
  return chunks
}

function fromHistory(h: HistoryTurn): RichTurn {
  const turn: RichTurn = { id: nextTurnId++, prompt: h.prompt, reply: h.reply, seq: h.index }
  if (h.started_at) turn.startedAt = h.started_at
  if (h.truncated) turn.truncated = true
  if (h.prompt_full) turn.promptFull = h.prompt_full
  if (h.steps?.length) turn.steps = h.steps
  if (h.steps_dropped) turn.stepsDropped = h.steps_dropped
  if (h.screen) turn.screen = true
  return turn
}

// ── Markdown ────────────────────────────────────────────────────────────────

const LANGUAGES: Record<string, Parameters<typeof hljs.registerLanguage>[1]> = {
  bash, css, diff, go, java, javascript, json, markdown, python, rust, sql, typescript, xml, yaml,
}
for (const [name, lang] of Object.entries(LANGUAGES)) hljs.registerLanguage(name, lang)
hljs.registerAliases(['sh', 'shell', 'zsh', 'console'], { languageName: 'bash' })
hljs.registerAliases(['js', 'jsx', 'mjs', 'cjs'], { languageName: 'javascript' })
hljs.registerAliases(['ts', 'tsx'], { languageName: 'typescript' })
hljs.registerAliases(['py'], { languageName: 'python' })
hljs.registerAliases(['html', 'vue', 'svg'], { languageName: 'xml' })
hljs.registerAliases(['yml'], { languageName: 'yaml' })
hljs.registerAliases(['md'], { languageName: 'markdown' })
hljs.registerAliases(['rs'], { languageName: 'rust' })
hljs.registerAliases(['patch'], { languageName: 'diff' })

/** Only these open (externally); anything else renders as plain text. */
export function isSafeLinkHref(href: string): boolean {
  return /^https?:\/\/[^\s]+$/i.test(href.trim())
}

function escapeHtml(s: string): string {
  return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')
}

export interface RenderedMarkdown {
  html: string
  /** Raw text of each code block, indexed by the copy button's data-code. */
  codes: string[]
}

export interface RenderLabels {
  copy: string
}

/** Markdown to HTML. The renderer itself is the first line of defense: raw
 *  HTML is escaped, only http(s) links survive, images load nothing. */
// The inter-CLI protocol lines (---MSG-START--- to: …, ---ATTACH--- <path>,
// ---MSG-END---), written one per line and meant to be read that way.
const PROTOCOL_LINE_RE = /^---(?:MSG-START|MSG-END|ATTACH)---/
const FENCE_RE = /^ {0,3}(`{3,}|~{3,})/

/** Each protocol line as a paragraph of its own, outside code fences, so
 *  Markdown's soft breaks do not join them into one line. */
export function separateProtocolLines(src: string): string {
  if (!src.includes('---')) return src
  const lines = src.split('\n')
  const out: string[] = []
  let fence = ''
  for (const line of lines) {
    const f = line.match(FENCE_RE)?.[1]
    if (f && (!fence || (f[0] === fence[0] && f.length >= fence.length))) fence = fence ? '' : f
    if (!fence && PROTOCOL_LINE_RE.test(line)) {
      if (out.length && out[out.length - 1].trim() !== '') out.push('')
      out.push(line, '')
      continue
    }
    out.push(line)
  }
  return out.join('\n')
}

export function markdownToHtml(src: string, labels: RenderLabels): RenderedMarkdown {
  const codes: string[] = []
  const md = new Marked({ gfm: true, breaks: false, async: false })
  md.use({
    renderer: {
      // Raw HTML in agent output is shown as text, never passed through.
      html({ text }: Tokens.HTML | Tokens.Tag): string {
        return escapeHtml(text)
      },
      code({ text, lang }: Tokens.Code): string {
        const language = (lang ?? '').trim().split(/\s+/)[0]?.toLowerCase() ?? ''
        const known = language && text.length <= RICH_HIGHLIGHT_MAX_CHARS && hljs.getLanguage(language)
        const body = known
          ? hljs.highlight(text, { language, ignoreIllegals: true }).value
          : escapeHtml(text)
        const index = codes.push(text) - 1
        return (
          `<div class="rich-code"><div class="rich-code-bar">` +
          `<span class="rich-code-lang">${escapeHtml(language)}</span>` +
          `<button type="button" class="rich-copy" data-code="${index}">${escapeHtml(labels.copy)}</button>` +
          `</div><pre><code class="hljs">${body}</code></pre></div>`
        )
      },
      link({ href, title, tokens, raw, text }: Tokens.Link): string {
        // A bare URL marked linked itself runs on into the full-width
        // punctuation and CJK after it: cut it where the terminal would.
        if (raw === text) {
          const u = findUrlMatches(raw)[0]
          if (u && u.index === 0 && u.text.length < raw.length) {
            return `<a href="${escapeHtml(u.href)}" rel="noopener noreferrer">${escapeHtml(u.text)}</a>${escapeHtml(raw.slice(u.text.length))}`
          }
        }
        const inner = this.parser.parseInline(tokens)
        if (!isSafeLinkHref(href)) return inner
        const t = title ? ` title="${escapeHtml(title)}"` : ''
        return `<a href="${escapeHtml(href)}"${t} rel="noopener noreferrer">${inner}</a>`
      },
      // No remote loads from agent output: an image becomes a link to it.
      image({ href, text }: Tokens.Image): string {
        const label = escapeHtml(text || href)
        return isSafeLinkHref(href) ? `<a href="${escapeHtml(href)}" rel="noopener noreferrer">${label}</a>` : label
      },
    },
  })
  return { html: linkifyHtml(md.parse(separateProtocolLines(src)) as string), codes }
}

/** Second line of defense over markdownToHtml's output. */
export function sanitizeRichHtml(html: string): string {
  return DOMPurify.sanitize(html, {
    ALLOWED_URI_REGEXP: /^https?:\/\//i,
    FORBID_TAGS: ['style', 'img', 'form', 'input', 'iframe', 'object', 'embed'],
    FORBID_ATTR: ['style'],
  })
}

const PURIFY_PROBE = '<p onclick="x()">a</p><script>x()</script>'

let sanitizerProbe: boolean | null = null

/** Whether DOMPurify actually sanitizes in this DOM, probed once per window.
 *  `isSupported` is not enough: under happy-dom it is true and markup passes
 *  through unchanged. */
export function sanitizerWorks(): boolean {
  if (sanitizerProbe === null) {
    try {
      sanitizerProbe = sanitizeRichHtml(PURIFY_PROBE) === '<p>a</p>'
    } catch {
      sanitizerProbe = false
    }
  }
  return sanitizerProbe
}

/** Tests only: forget the probe result so a stubbed sanitizer is re-probed. */
export function resetSanitizerProbe(): void {
  sanitizerProbe = null
}

/** Screen text as it was: escaped, monospace, nothing interpreted. */
export function renderScreenText(src: string): RenderedMarkdown {
  return { html: `<pre class="rich-screen">${escapeHtml(src)}</pre>`, codes: [] }
}

export function renderMarkdown(src: string, labels: RenderLabels): RenderedMarkdown {
  // Fail closed: without a working sanitizer the reply is shown as plain text.
  if (!sanitizerWorks()) return { html: `<p class="rich-plain">${escapeHtml(src)}</p>`, codes: [] }
  const out = markdownToHtml(src, labels)
  return { html: sanitizeRichHtml(out.html), codes: out.codes }
}
