/**
 * Bounded waits for shutdown steps.
 *
 * Each step gets its OWN deadline. Sharing one timer across several awaits (the
 * shape this replaced) silently rebudgets them: a slow first step consumes the
 * allowance the later ones were sized for — and the step that pays for it here
 * is stopping the backend, which must outlast its own SIGTERM grace or its PTY
 * children are orphaned.
 */

/**
 * Await `work`, giving up after `ms`. Resolves either way — a rejection is a
 * finished step, not a reason to abort the shutdown — and always clears its
 * timer so a pending wait cannot keep the process alive. Answers false when
 * the deadline, not the work, ended the wait.
 */
export async function withDeadline(work: Promise<unknown>, ms: number): Promise<boolean> {
  let timer: ReturnType<typeof setTimeout> | undefined
  try {
    return await Promise.race([
      work.then(() => true, () => true),
      new Promise<boolean>((resolve) => { timer = setTimeout(() => resolve(false), ms) }),
    ])
  } finally {
    if (timer !== undefined) clearTimeout(timer)
  }
}
