import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

// `backendStarting` means "a start is in flight". Every promise assigned to it
// must clear it once settled, or quit reads a long-running backend as still
// starting (`teardown-start backend=up starting=yes`, VM retest 0.2.52) and a
// backend that later died keeps quit off its native fast path. The first-launch
// start and the auto-restart are the two assignments; startup cannot be driven
// in a unit test (whenReady never resolves here), so the source is checked.
describe('backendStarting marker', () => {
  const source = readFileSync(resolve(__dirname, 'index.ts'), 'utf8')
    .split('\n')
    .filter((line) => !/^\s*(\/\/|\*|\/\*)/.test(line))
    .join('\n')

  it('every promise assigned to it clears its own marker when it settles', () => {
    const assigned = [...source.matchAll(/\bbackendStarting = (\w+)\s*$/gm)].map((m) => m[1])
      .filter((name) => name !== 'null')
    expect(assigned.sort()).toEqual(['inFlight', 'initialStart'])
    for (const name of assigned) {
      expect(source).toMatch(new RegExp(`if \\(backendStarting === ${name}\\) backendStarting = null`))
    }
  })

  it('the first-launch start clears it in a finally of the start chain', () => {
    const start = source.indexOf('const initialStart: Promise<void> = startBackend(')
    expect(start).toBeGreaterThan(-1)
    const assign = source.indexOf('backendStarting = initialStart', start)
    const clear = source.indexOf('.finally(', start)
    expect(clear).toBeGreaterThan(start)
    expect(clear).toBeLessThan(assign)
  })
})
