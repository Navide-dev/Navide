// @vitest-environment happy-dom
// An answer to a pipeline question that could not be typed was lost: the
// question had left the screen already. These run the real App functions.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import { transformWithEsbuild } from 'vite'

const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
const KNOWN_GLOBALS = new Set(['Promise', 'Date', 'Array', 'Map', 'Set', 'Object', 'String', 'Number', 'JSON', 'Error', 'console', 'Math', 'undefined', 'RegExp'])

async function appFunction(name: string, scope: Record<string, unknown>): Promise<(...args: unknown[]) => any> {
  const start = appSource.search(new RegExp(`(?:async )?function ${name}\\(`))
  expect(start, `${name} should exist`).toBeGreaterThan(-1)
  const source = appSource.slice(start, appSource.indexOf('\n}\n', start) + 2)
  const { code } = await transformWithEsbuild(`${source}\nreturn ${name}`, 'AppQuestionAnswer.ts', { loader: 'ts' })
  const proxy = new Proxy(scope, {
    has: (target, key) => typeof key === 'string' && (key in target || !KNOWN_GLOBALS.has(key)),
    get: (target, key) => (key === Symbol.unscopables ? undefined : key in target ? target[key as string] : vi.fn()),
  })
  return new Function('scope', `with (scope) { return (function () {${code}})() }`)(proxy)
}

interface Question { paneId: string; stageIndex: number; slotLabel: string; questions: unknown[]; manual?: boolean }
const question = (paneId: string): Question => ({ paneId, stageIndex: 0, slotLabel: paneId, questions: [{}] })

/** p1's question on screen, `waiting` behind it; `type` stands for the typing. */
async function run(opts: { waiting?: Question[]; auto?: boolean; type: (watcher: { cancelled: boolean }) => boolean }) {
  const asked = question('p1')
  const watcher = { cancelled: false, waitingForAnswer: true, answeredAt: 0 }
  const scope = {
    activeQuestion: { value: asked as Question | null },
    questionQueue: [...(opts.waiting ?? [])],
    questionQueueLen: { value: opts.waiting?.length ?? 0 },
    autoAnswerEnabled: { value: opts.auto === true },
    autoAnswerPending: { value: false },
    triggerAutoAnswer: vi.fn(),
    stagesApi: { stages: { value: [{ id: '01' }] } },
    paneRefs: { p1: { sessionId: 's1', cleanBuffer: '' } },
    watchers: new Map([['p1', watcher]]),
    injectText: async () => opts.type(watcher),
  }
  const dequeueNextQuestion = await appFunction('dequeueNextQuestion', scope)
  const onAnswerQuestion = await appFunction('onAnswerQuestion', { ...scope, dequeueNextQuestion })
  await onAnswerQuestion('use the first one', ['use the first one'])
  return { ...scope, asked, watcher, dequeueNextQuestion }
}

describe('the answer to a pipeline question', () => {
  it('that did not go in brings the question back, still waited for', async () => {
    const { activeQuestion, asked, watcher } = await run({ type: () => false })
    expect(activeQuestion.value).toBe(asked)
    expect(watcher).toMatchObject({ waitingForAnswer: true, answeredAt: 0 })
  })

  it('that did not go in is asked again right after the question now on screen', async () => {
    const [second, third] = [question('p2'), question('p3')]
    const { activeQuestion, questionQueue, questionQueueLen, asked } = await run({ waiting: [second, third], type: () => false })
    expect(activeQuestion.value).toBe(second)
    expect(questionQueue).toEqual([asked, third])
    expect(questionQueueLen.value).toBe(2)
  })

  it('that did not go in is left to the user, not answered automatically over and over', async () => {
    const { activeQuestion, asked, triggerAutoAnswer, dequeueNextQuestion } = await run({ waiting: [question('p2')], auto: true, type: () => false })
    expect(triggerAutoAnswer).toHaveBeenCalledTimes(1)
    dequeueNextQuestion()
    expect(activeQuestion.value).toBe(asked)
    expect(triggerAutoAnswer).toHaveBeenCalledTimes(1)
  })

  it('does not bring the question back once its run has ended', async () => {
    const { activeQuestion } = await run({ type: (watcher) => { watcher.cancelled = true; return false } })
    expect(activeQuestion.value).toBeNull()
  })

  it('that went in is done with', async () => {
    const { activeQuestion, watcher } = await run({ type: () => true })
    expect(activeQuestion.value).toBeNull()
    expect(watcher.waitingForAnswer).toBe(false)
    expect(watcher.answeredAt).toBeGreaterThan(0)
  })
})
