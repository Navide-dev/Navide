import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// Reads the source like the other App.*.test.ts files. The repeating itself is
// tested in composables/__tests__/useDeliveryReports.test.ts.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

describe('delivery verdicts are repeated until the backend answers', () => {
  it('sends every verdict through the repeater', () => {
    // The other one only asks what became of a message (askDelivery).
    expect(appSource.match(/'agent_msg\.delivered'/g)).toHaveLength(2)
    expect(appSource).toContain("send: (payload) => backend.send('agent_msg.delivered', payload),")
    expect(appSource).toContain("deliveryReports.report(msgKey, ok, reason ? encodeReason(reason) : '')")
  })

  it('repeats on the one-second tick and when the connection is back', () => {
    const tick = appSource.slice(appSource.indexOf('_msgPumpTimer = window.setInterval('))
    expect(tick.slice(0, tick.indexOf('}, 1000)'))).toContain('deliveryReports.retry()')
    expect(appSource).toContain("if (s === 'connected') deliveryReports.onConnected()")
  })
})
