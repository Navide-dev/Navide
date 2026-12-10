/** Panes showing the Formatted view. Their header leaves out the "ready"
 *  startup label: in that view the status badge alone says what the CLI is
 *  doing. TerminalPane keeps it; App's pane subtitle reads it. */
import { reactive } from 'vue'

export const richViewPanes = reactive(new Set<string>())
