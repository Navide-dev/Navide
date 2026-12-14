import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { settingsViewMessage, verifySettingsView, type SettingsViewFields } from './signing.ts'

const vectors = JSON.parse(
  readFileSync(new URL('../../../../android/app/src/test/resources/settings-signing-vectors.json', import.meta.url), 'utf8'),
) as { cases: { kind: string; inputs: SettingsViewFields; message: string; signature: string; publicKey: string; valid: boolean }[] }

const views = vectors.cases.filter((c) => c.kind === 'view')

test('the shared vectors have signed views, one tampered', () => {
  assert.equal(views.length, 3)
  assert.deepEqual(views.map((c) => c.valid), [true, true, false])
})

for (const c of views) {
  test(`view vector: ${c.inputs.verb} ${c.valid ? 'verifies' : 'is refused'}`, () => {
    assert.equal(new TextDecoder().decode(settingsViewMessage(c.inputs)), c.message)
    assert.equal(verifySettingsView(c.publicKey, c.inputs, c.signature), c.valid)
  })
}

test('a view under another reqId does not verify', () => {
  const c = views[0]
  assert.equal(verifySettingsView(c.publicKey, { ...c.inputs, reqId: 'other' }, c.signature), false)
})

test('a view signed for another phone does not verify', () => {
  const c = views[0]
  assert.equal(verifySettingsView(c.publicKey, { ...c.inputs, phoneId: 'phone-test-2' }, c.signature), false)
})
