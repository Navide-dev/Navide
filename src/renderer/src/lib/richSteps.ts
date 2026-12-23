/**
 * A turn's steps shaped for the Formatted view: each tool call paired with
 * its result into one card, a one-line summary of what the call was given,
 * and long output clipped until asked for. Pure, so the view only renders.
 */
import type { RichStep } from './richTurns'

type TextStep = Extract<RichStep, { kind: 'text' }>
type ThinkingStep = Extract<RichStep, { kind: 'thinking' }>
type CallStep = Extract<RichStep, { kind: 'tool_call' }>
type ResultStep = Extract<RichStep, { kind: 'tool_result' }>

/** `at`, `callAt`, `resultAt`: the step's index in the turn's steps, so the
 *  view can find a step's original text again (copying, see richCopyText). */
export type StepItem =
  | { key: string; kind: 'text'; step: TextStep; at: number }
  | { key: string; kind: 'thinking'; step: ThinkingStep; at: number }
  | { key: string; kind: 'tool'; call?: CallStep; callAt?: number; result?: ResultStep; resultAt?: number }
  | { key: string; kind: 'image'; label: string; path?: string }

/** The steps in order, each result folded into the card of the call it
 *  answers (by id); a result whose call is not here gets a card of its own. */
export function groupSteps(steps: readonly RichStep[]): StepItem[] {
  const items: StepItem[] = []
  const open = new Map<string, Extract<StepItem, { kind: 'tool' }>>()
  steps.forEach((step, i) => {
    if (step.kind === 'text') items.push({ key: `x${i}`, kind: 'text', step, at: i })
    else if (step.kind === 'thinking') items.push({ key: `h${i}`, kind: 'thinking', step, at: i })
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
