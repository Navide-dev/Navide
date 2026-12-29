// @vitest-environment happy-dom
import { expect, it } from 'vitest'
import { harness } from './followLoginHarness'

it('a pane the user made follow is told why it is fixed to another subscription instead', async () => {
  const one = harness('other')
  await one.fns.toggleAccountPin('p1')
  expect(one.said()).toEqual(['account-follow.login-spent-fixed:other'])
  const all = harness('other', 3)
  await all.fns.unpinAllAccountPanes()
  expect(all.said()).toEqual(['account-follow.login-spent-fixed:other'])
})
