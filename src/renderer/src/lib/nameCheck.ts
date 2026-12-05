// Live checks for a name typed into a rename or "new" dialog: the field turns
// red and the confirm button waits while the name is blank or already taken.

export type NameProblem = 'empty' | 'taken' | 'separator'

export interface NameCheckOptions {
  /** Names already in use next to this one (other panes, sibling files). */
  taken: Iterable<string>
  /** Reject `/` and `\`, for file and folder names. */
  noSeparators?: boolean
  /** Compare ignoring case (pane names are message addresses). */
  ignoreCase?: boolean
}

export function checkName(raw: string, opts: NameCheckOptions): NameProblem | null {
  const name = raw.trim()
  if (!name) return 'empty'
  if (opts.noSeparators && /[/\\]/.test(name)) return 'separator'
  const norm = (s: string): string => (opts.ignoreCase ? s.trim().toLocaleLowerCase() : s.trim())
  const want = norm(name)
  for (const other of opts.taken) {
    if (norm(other) === want) return 'taken'
  }
  return null
}
