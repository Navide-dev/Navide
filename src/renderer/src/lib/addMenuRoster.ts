/**
 * The ＋ (new pane) menu's CLI roster: how its tiles are labelled, ordered,
 * filtered and laid out, and how the arrow keys move between them
 * (plan .agent-team/plans/plan_0946ef.html, "C＋D").
 *
 * Pure functions on purpose: the menu is a two-column grid, and the tests run
 * in a DOM without layout, so the keyboard model works on indices rather than
 * measured positions.
 */

/** "Claude Code (Anthropic)" → { name: "Claude Code", vendor: "Anthropic" }.
 *  A label without a trailing "(…)" has no vendor. */
export function splitAgentLabel(label: string): { name: string; vendor: string } {
  const m = /^(.*?)\s*\(([^()]*)\)\s*$/.exec(label)
  return m ? { name: m[1], vendor: m[2] } : { name: label, vendor: '' }
}

/** Tile colours: an approximate brand colour per vendor, not a logo. A CLI
 *  without one gets NEUTRAL, so a new vendor still renders. */
const MARK_COLOR: Record<string, string> = {
  claude: '#d97757',
  codex: '#10a37f',
  antigravity: '#4285f4',
  grok: '#3f3f46',
  kimi: '#6e56cf',
  opencode: '#ea580c',
  qwen: '#615ced',
  kilo: '#ca8a04',
  pi: '#0284c7',
  copilot: '#2563eb',
  cursor: '#27272a',
  aider: '#0d9488',
  muse: '#0866ff',
  droid: '#dc2626',
  mcode: '#e5484d',
  goose: '#52525b',
  devin: '#0f766e',
  kiro: '#7c3aed'
}
const NEUTRAL = '#64748b'

/** Words that name the kind of tool rather than the tool, skipped for the
 *  tile's initials ("Kimi Code CLI" → "K", "GitHub Copilot CLI" → "GC"). */
const GENERIC = /^(cli|code|build)$/i

export function agentMark(agentKey: string, label: string): { text: string; color: string } {
  const words = splitAgentLabel(label).name.split(/\s+/).filter((w) => w && !GENERIC.test(w))
  const text = words.slice(0, 2).map((w) => w[0].toUpperCase()).join('') || '?'
  return { text, color: MARK_COLOR[agentKey] ?? NEUTRAL }
}

/** Installed CLIs first, then the missing ones, each in roster order (the
 *  order of Settings → CLI Agents). A non-empty query keeps only the entries
 *  whose label or key contains it, ignoring case. */
export function partitionRoster<T extends { agentKey: string; label: string }>(
  specs: readonly T[],
  missing: ReadonlySet<string>,
  query = ''
): { installed: T[]; missing: T[] } {
  const q = query.trim().toLowerCase()
  const hit = (s: T): boolean =>
    !q || s.label.toLowerCase().includes(q) || s.agentKey.toLowerCase().includes(q)
  const shown = specs.filter(hit)
  return {
    installed: shown.filter((s) => !missing.has(s.agentKey)),
    missing: shown.filter((s) => missing.has(s.agentKey))
  }
}

/** Two columns once the menu is at least this wide; one below it. */
export const ADD_MENU_GRID_MIN_W = 300
/** Widest the menu gets, however wide the sidebar is. */
export const ADD_MENU_MAX_W = 460
/** Gap kept between the menu and either edge of the sidebar. */
export const ADD_MENU_SIDE_GAP = 8

/** The menu fills the sidebar less a gap either side, up to ADD_MENU_MAX_W,
 *  so it never covers the sidebar's edge or the pane area beside it. */
export function addMenuLayout(sidebarWidth: number): { width: number; columns: 1 | 2 } {
  const width = Math.max(0, Math.min(ADD_MENU_MAX_W, sidebarWidth - 2 * ADD_MENU_SIDE_GAP))
  return { width, columns: width >= ADD_MENU_GRID_MIN_W ? 2 : 1 }
}

/** What the arrow keys move between: the menu's focusable entries in DOM
 *  order, each either a cell of the CLI grid or an ordinary row. */
export type NavEntry = 'cell' | 'row'
export type NavKey = 'ArrowUp' | 'ArrowDown' | 'ArrowLeft' | 'ArrowRight' | 'Home' | 'End'

/**
 * Where focus goes from entry `at` on `key`, or -1 to stay put.
 *
 * - Grid cells: ←/→ move within the row; ↑/↓ move by a whole row. ↓ from a
 *   row with no cell below goes to the last cell when a later grid row exists
 *   (a short last row), else to the first entry after the grid. ↑ from the
 *   first grid row goes to the entry before the grid (the search box).
 * - Rows: ↑/↓ move to the previous/next entry; ↑ into the grid lands on its
 *   last cell, ↓ into it on its first. ←/→ do nothing.
 * - Home/End go to the first/last entry.
 * - Nothing wraps.
 */
export function addMenuNavTarget(entries: readonly NavEntry[], at: number, key: NavKey, columns: number): number {
  const n = entries.length
  if (!n) return -1
  if (key === 'Home') return 0
  if (key === 'End') return n - 1
  if (at < 0 || at >= n) return key === 'ArrowDown' ? 0 : -1
  const first = entries.indexOf('cell')
  const cells = first < 0 ? 0 : entries.slice(first).findIndex((e) => e !== 'cell')
  const count = first < 0 ? 0 : cells < 0 ? n - first : cells
  const last = first + count - 1
  const cols = Math.max(1, columns)

  if (entries[at] === 'cell') {
    const i = at - first
    const col = i % cols
    switch (key) {
      case 'ArrowLeft':
        return col > 0 ? at - 1 : -1
      case 'ArrowRight':
        return col < cols - 1 && i + 1 < count ? at + 1 : -1
      case 'ArrowUp':
        return i - cols >= 0 ? at - cols : first > 0 ? first - 1 : -1
      case 'ArrowDown': {
        if (i + cols < count) return at + cols
        const row = Math.floor(i / cols)
        const lastRow = Math.floor((count - 1) / cols)
        if (row < lastRow) return last
        return last + 1 < n ? last + 1 : -1
      }
    }
  }
  if (key === 'ArrowUp') return at > 0 ? at - 1 : -1
  if (key === 'ArrowDown') return at + 1 < n ? at + 1 : -1
  return -1
}
