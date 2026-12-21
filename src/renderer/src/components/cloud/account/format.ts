// Small text helpers the account window's pages share.

/**
 * A fingerprint in groups of four.
 *
 * The backend already spaces it, but a value that arrives ungrouped (an older
 * peer, or a pin taken before that) has to be grouped here too — comparing
 * sixteen unbroken hex characters across two screens is the step people give up
 * on, and letter-spacing looks like grouping without being it.
 */
export function grouped(value: string | undefined): string {
  const raw = (value ?? '').replace(/\s+/g, '')
  if (!raw) return ''
  return raw.match(/.{1,4}/g)?.join(' ') ?? raw
}

/** At most three workspace labels, then how many were left out. */
export function workspaceSummary(names: string[] | undefined): string {
  const list = names ?? []
  if (!list.length) return ''
  return list.length <= 3 ? list.join(', ') : `${list.slice(0, 3).join(', ')} +${list.length - 3}`
}


/**
 * A recovery code as two people compare it.
 *
 * Spaces and dashes are how it is printed, not part of it, and the letters
 * that read like digits are folded into them — someone copying the code off
 * paper writes O for 0 and l for 1, and that is not a different code.
 */
export function normalizeRecoveryCode(value: string): string {
  return value
    .toUpperCase()
    .replace(/[\s-]+/g, '')
    .replace(/O/g, '0')
    .replace(/[IL]/g, '1')
}
