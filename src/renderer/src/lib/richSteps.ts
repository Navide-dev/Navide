/**
 * A turn's steps shaped for the Formatted view: each tool call paired with
 * its result into one card, a one-line summary of what the call was given,
 * and long output clipped until asked for. Pure, so the view only renders.
 */
import type { RichStep } from './richTurns'
import { lineDiff, type DiffLine } from './acpPane'

type TextStep = Extract<RichStep, { kind: 'text' }>
type CallStep = Extract<RichStep, { kind: 'tool_call' }>
type ResultStep = Extract<RichStep, { kind: 'tool_result' }>

/** `at`, `callAt`, `resultAt`: the step's index in the turn's steps, so the
 *  view can find a step's original text again (copying, see richCopyText). */
export type StepItem =
  | { key: string; kind: 'text'; step: TextStep; at: number }
  | { key: string; kind: 'tool'; call?: CallStep; callAt?: number; result?: ResultStep; resultAt?: number }
  | { key: string; kind: 'image'; label: string; path?: string }

/** The steps in order, each result folded into the card of the call it
 *  answers (by id); a result whose call is not here gets a card of its own. */
export function groupSteps(steps: readonly RichStep[]): StepItem[] {
  const items: StepItem[] = []
  const open = new Map<string, Extract<StepItem, { kind: 'tool' }>>()
  steps.forEach((step, i) => {
    if (step.kind === 'text') items.push({ key: `x${i}`, kind: 'text', step, at: i })
    else if (step.kind === 'image') items.push({ key: `i${i}`, kind: 'image', label: step.label, ...(step.path ? { path: step.path } : {}) })
    else if (step.kind === 'tool_call') {
      const item: Extract<StepItem, { kind: 'tool' }> = { key: step.id ? `t:${step.id}` : `t${i}`, kind: 'tool', call: step, callAt: i }
      if (step.id && !open.has(step.id)) open.set(step.id, item)
      items.push(item)
    } else {
      const card = step.id ? open.get(step.id) : undefined
      if (card && !card.result) {
        card.result = step
        card.resultAt = i
        open.delete(step.id)
      } else {
        items.push({ key: `r${i}`, kind: 'tool', result: step, resultAt: i })
      }
    }
  })
  return items
}

/** Arguments that say best what a call does, in the order looked for. */
const SUMMARY_KEYS = [
  'command', 'cmd', 'file_path', 'path', 'notebook_path', 'pattern', 'url', 'query',
  'description', 'prompt', 'skill', 'subject',
]
export const SUMMARY_MAX_CHARS = 140

function oneLine(s: string): string {
  const flat = s.replace(/\s+/g, ' ').trim()
  return flat.length > SUMMARY_MAX_CHARS ? `${flat.slice(0, SUMMARY_MAX_CHARS - 1)}…` : flat
}

function asText(v: unknown): string {
  if (typeof v === 'string') return v
  if (Array.isArray(v) && v.every((x) => typeof x === 'string')) return v.join(' ')
  return ''
}

/** One line for a call's header: its telling argument, else its input. */
export function toolSummary(input: string): string {
  let parsed: unknown
  try {
    parsed = JSON.parse(input)
  } catch {
    return oneLine(input)
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return oneLine(asText(parsed) || input)
  const args = parsed as Record<string, unknown>
  for (const key of SUMMARY_KEYS) {
    const text = asText(args[key])
    if (text.trim()) return oneLine(text)
  }
  for (const v of Object.values(args)) {
    const text = asText(v)
    if (text.trim()) return oneLine(text)
  }
  return oneLine(JSON.stringify(args))
}

/** A call's input as the full view shows it: the text itself when the input
 *  is one multi-line string (a patch, a script), else the input as logged. */
export function inputText(input: string): string {
  try {
    const parsed: unknown = JSON.parse(input)
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
      const values = Object.values(parsed)
      if (values.length === 1 && typeof values[0] === 'string' && values[0].includes('\n')) return values[0]
    }
  } catch {
    /* not JSON: shown as it is */
  }
  return input
}

/** A call's name as its card shows it: an MCP tool as "server · tool"
 *  rather than "mcp__server__tool"; any other name as it is. */
export function toolDisplayName(name: string): string {
  const m = /^mcp__(.+?)__(.+)$/.exec(name)
  return m ? `${m[1]} · ${m[2]}` : name
}

/** What a header can say in words for a call whose input is a structure, not
 *  a telling string: a to-do list (its items, the one in progress marked) or
 *  questions for the user (their text). Null for anything else. */
export type HeadSummary =
  | { kind: 'todos'; items: { text: string; active: boolean }[] }
  | { kind: 'questions'; texts: string[] }

export function headSummary(input: string): HeadSummary | null {
  let args: unknown
  try {
    args = JSON.parse(input)
  } catch {
    return null
  }
  if (!args || typeof args !== 'object' || Array.isArray(args)) return null
  const { todos, questions } = args as Record<string, unknown>
  if (Array.isArray(todos)) {
    const items = todos
      .filter((x): x is Record<string, unknown> => !!x && typeof x === 'object' && typeof (x as Record<string, unknown>).content === 'string')
      .map((x) => ({ text: (x.content as string).trim(), active: x.status === 'in_progress' }))
      .filter((x) => x.text)
    return items.length ? { kind: 'todos', items } : null
  }
  if (Array.isArray(questions)) {
    const texts = questions
      .map((q) => (q && typeof q === 'object' ? (q as Record<string, unknown>).question : undefined))
      .filter((q): q is string => typeof q === 'string' && !!q.trim())
      .map((q) => q.trim())
    return texts.length ? { kind: 'questions', texts } : null
  }
  return null
}

/** The header line for a structured summary, flattened and capped like
 *  toolSummary; the words around it come from the caller (translated). */
export function summaryLine(text: string): string {
  return oneLine(text)
}

/** A file change as lines: each part of the change (one for Edit and Write,
 *  one per edit for MultiEdit) with its removed, added and unchanged lines. */
export interface EditDiff {
  parts: DiffLine[][]
  added: number
  removed: number
  /** Write: the whole file is new, so its lines are numbered. */
  newFile: boolean
}

const EDIT_TOOLS = new Set(['edit', 'multiedit', 'write'])

/** The change an Edit, MultiEdit or Write call makes, from its input; null
 *  when the call is something else, its input was cut short or cannot be
 *  read — the card then shows the input as it is. */
export function editDiff(name: string, input: string, truncated?: boolean): EditDiff | null {
  const tool = name.toLowerCase()
  if (truncated || !EDIT_TOOLS.has(tool)) return null
  let args: Record<string, unknown>
  try {
    const parsed: unknown = JSON.parse(input)
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null
    args = parsed as Record<string, unknown>
  } catch {
    return null
  }
  const pair = (o: unknown): DiffLine[] | null => {
    if (!o || typeof o !== 'object') return null
    const { old_string: a, new_string: b } = o as Record<string, unknown>
    return typeof a === 'string' && typeof b === 'string' ? lineDiff(a, b) : null
  }
  let parts: DiffLine[][]
  if (tool === 'write') {
    if (typeof args.content !== 'string') return null
    parts = [lineDiff(null, args.content)]
  } else if (tool === 'multiedit') {
    if (!Array.isArray(args.edits) || !args.edits.length) return null
    const all = args.edits.map(pair)
    if (all.some((p) => !p)) return null
    parts = all as DiffLine[][]
  } else {
    const one = pair(args)
    if (!one) return null
    parts = [one]
  }
  let added = 0
  let removed = 0
  for (const line of parts.flat()) {
    if (line.op === '+') added++
    else if (line.op === '-') removed++
  }
  return { parts, added, removed, newFile: tool === 'write' }
}

/** The first line with something on it, for a collapsed result's header. */
export function firstLine(output: string): string {
  const line = output.split('\n').find((l) => l.trim()) ?? ''
  return oneLine(line)
}

export const OUTPUT_CLIP_LINES = 30
export const OUTPUT_CLIP_CHARS = 3_000

/** Output as first shown: at most OUTPUT_CLIP_LINES lines / _CHARS chars. */
export function clipOutput(output: string): { text: string; clipped: boolean } {
  let text = output.length > OUTPUT_CLIP_CHARS ? output.slice(0, OUTPUT_CLIP_CHARS) : output
  const lines = text.split('\n')
  if (lines.length > OUTPUT_CLIP_LINES) text = lines.slice(0, OUTPUT_CLIP_LINES).join('\n')
  return { text, clipped: text.length < output.length }
}

/** A tool card as copied whole: its name, its input and its output, as
 *  written — none of the view's own labels. */
export function toolCopyText(call?: CallStep, result?: ResultStep): string {
  return [call?.name, call && inputText(call.input), result?.output].filter((s) => s && s.trim()).join('\n')
}

/** Items a turn shows before "show earlier steps": the latest ones. */
export const STEPS_WINDOW = 60

/** Tool names by what they do, across the CLIs, lowercased and without an
 *  MCP server prefix ("developer__shell" is "shell"). Others (search, web,
 *  sub-agents, MCP tools) count only as steps. */
const READ_TOOLS = new Set(['read', 'read_file', 'read_many_files', 'view', 'view_file', 'notebookread'])
const CHANGE_TOOLS = new Set([
  'edit', 'multiedit', 'write', 'write_file', 'create', 'create_file', 'edit_file', 'replace',
  'str_replace', 'str_replace_editor', 'apply_patch', 'patch', 'notebookedit',
])
const COMMAND_TOOLS = new Set(['bash', 'shell', 'local_shell', 'exec_command', 'run_shell_command', 'execute', 'run_terminal_cmd'])
const PATH_KEYS = ['file_path', 'path', 'absolute_path', 'notebook_path', 'filename']
const PATCH_FILE = /^\*\*\* (?:Add|Update|Delete) File: (.+)$/gm

export interface StepsSummary {
  /** Every item the turn shows: words, tool calls, images. */
  total: number
  /** Files read and files changed, each counted once. */
  read: number
  changed: number
  /** Commands run, each call counted. */
  commands: number
}

/** The files a call names: its path argument, or the files of a patch; a
 *  call that names none counts as one file of its own. */
function callFiles(call: CallStep, key: string): string[] {
  const patched = [...call.input.matchAll(PATCH_FILE)].map((m) => m[1].trim())
  if (patched.length) return patched
  try {
    const args: unknown = JSON.parse(call.input)
    if (args && typeof args === 'object' && !Array.isArray(args)) {
      for (const k of PATH_KEYS) {
        const v = (args as Record<string, unknown>)[k]
        if (typeof v === 'string' && v.trim()) return [v.trim()]
      }
      for (const v of Object.values(args)) {
        const files = typeof v === 'string' ? [...v.matchAll(PATCH_FILE)].map((m) => m[1].trim()) : []
        if (files.length) return files
      }
    }
  } catch {
    /* not JSON: the call stands for one file */
  }
  return [`\0${key}`]
}

/** A finished turn in one line: how many steps, files read and changed, commands run. */
export function stepsSummary(items: readonly StepItem[]): StepsSummary {
  const read = new Set<string>()
  const changed = new Set<string>()
  let commands = 0
  for (const item of items) {
    if (item.kind !== 'tool' || !item.call) continue
    const name = item.call.name.toLowerCase().split('__').pop() ?? ''
    if (COMMAND_TOOLS.has(name)) commands++
    else if (READ_TOOLS.has(name)) callFiles(item.call, item.key).forEach((f) => read.add(f))
    else if (CHANGE_TOOLS.has(name)) callFiles(item.call, item.key).forEach((f) => changed.add(f))
  }
  return { total: items.length, read: read.size, changed: changed.size, commands }
}
