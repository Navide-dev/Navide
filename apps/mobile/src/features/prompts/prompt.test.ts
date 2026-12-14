import assert from 'node:assert/strict'
import { test } from 'node:test'
import { parsePrompt } from './prompt.ts'

test('keeps a well-formed prompt and drops bad options', () => {
  const p = parsePrompt({
    deviceId: 'd',
    workspace: 'w',
    paneName: 'n',
    promptId: 'q',
    kind: 'question',
    title: 'Pick one',
    body: '',
    options: [{ id: '1', label: 'A' }, { id: 2, label: 'B' }, null],
    allowText: true,
    extra: 'ignored',
  })
  assert.deepEqual(p, {
    deviceId: 'd',
    workspace: 'w',
    paneName: 'n',
    promptId: 'q',
    kind: 'question',
    title: 'Pick one',
    body: '',
    options: [{ id: '1', label: 'A' }],
    allowText: true,
  })
})

test('a prompt without an id or pane is dropped', () => {
  assert.equal(parsePrompt({ deviceId: 'd', paneName: 'n' }), null)
  assert.equal(parsePrompt({ deviceId: 'd', promptId: 'q' }), null)
})

test('unknown kinds read as permission, allowText only when true', () => {
  const p = parsePrompt({ deviceId: 'd', paneName: 'n', promptId: 'q', kind: 'x', allowText: 'yes' })
  assert.equal(p?.kind, 'permission')
  assert.equal(p?.allowText, false)
})
