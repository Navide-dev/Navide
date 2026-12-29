/**
 * A read that a timer repeats, without the timer stacking requests on a
 * backend that has not answered the previous one.
 *
 * `run` always sends: it is what an action calls to see its own effect. `poll`
 * is the timer's entry and sends only when nothing is outstanding. The
 * transport times every request out, so a lost answer frees the next poll.
 */
export function pendingRead(read: () => Promise<void>): {
  run: () => Promise<void>
  poll: () => Promise<void>
} {
  let outstanding = 0
  async function run(): Promise<void> {
    outstanding += 1
    try {
      await read()
    } finally {
      outstanding -= 1
    }
  }
  return { run, poll: async () => { if (outstanding === 0) await run() } }
}
