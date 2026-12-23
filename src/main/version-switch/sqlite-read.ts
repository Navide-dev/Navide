import type { DatabaseSync } from 'node:sqlite'

/**
 * Read one column with db.exec, which finalizes its statement before it
 * returns. A prepared statement has no finalize in node:sqlite and lives
 * until garbage collection; until then close() leaves the connection open
 * (sqlite3_close_v2), and on Windows the file stays locked: the data dir
 * could not be moved or deleted. `expression` and `rest` are SQL written in
 * this module, never user input.
 */
export function sqlColumn(db: DatabaseSync, expression: string, rest: string): unknown[] {
  const values: unknown[] = []
  db.function('navide_collect', (value: unknown) => {
    values.push(value)
    return null
  })
  db.exec(`SELECT navide_collect(${expression}) ${rest}`)
  return values
}
