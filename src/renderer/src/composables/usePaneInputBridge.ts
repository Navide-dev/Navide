/**
 * The input side of a CLI pane, for the Formatted view laid over its
 * terminal. Formatted is another presentation of the same pane, never a second
 * way in: everything here is the terminal's own path — keys go through xterm
 * as typed input, text through the ⌘V / dictation paste, STOP through the
 * terminal's interrupt, a drop and the context menu through the terminal's
 * handlers. TerminalPane provides it; nothing else implements it.
 */
import type { InjectionKey, Ref } from 'vue'
import type { ScreenRow } from '@navide/terminal'

export interface PaneInputBridge {
  readonly paneId: string
  /** The pane's CLI ('claude', 'codex', …). */
  readonly agentKey: Readonly<Ref<string>>
  /** The terminal's display status (running, awaiting, idle, exited, …). */
  readonly displayStatus: Readonly<Ref<string>>
  /** What an awaiting pane waits on: a prompt the CLI opened ('permission') or
   *  a question in the text of its reply ('question'). Null when not awaiting. */
  readonly awaitingKind?: Readonly<Ref<'permission' | 'question' | null>>
  /** Keys as if typed in the terminal (Enter is '\r', Esc '\x1b', arrows '\x1b[A'…). */
  typeKeys(data: string): void
  /** Keys answering the prompt the CLI is waiting on: typeKeys, but not kept
   *  as the unsent line (draftText). */
  answerKeys(data: string): void
  /** The newline chord (⇧↩) exactly as the terminal sends it for this CLI. */
  typeNewline(): void
  /** Text through the paste path (⌘V, dictation); `submit` presses Enter after
   *  the paste is confirmed — unless `canSubmit`, asked right before it, says
   *  no — and `onSubmit` hears whether it was pressed. False when the pane
   *  cannot take input now. */
  insertText(text: string, opts?: { submit?: boolean; onSubmit?: (sent: boolean) => void; canSubmit?: () => boolean }): boolean
  /** Whether a paste of several lines reaches the CLI as one (bracketed paste);
   *  where it does not, each line break in it would press Enter. */
  pastesLinesAsOne?(): boolean
  /** STOP: the terminal's interrupt. */
  interrupt(): Promise<boolean>
  /** The sidebar's STOP button exactly: App's interrupt, which also stops the
   *  pane's loop and keeps the STOP badge across a restart. */
  stop(): void
  /** Whether a view that opens may take the keyboard: one the person opened, or
   *  the focused pane's when nothing else has it. */
  takesKeyboard?(): boolean
  /** The unsent line the terminal tracked the person typing ('' when none). */
  draftText(): string
  /** The bottom of the screen, as the awaiting-prompt watcher reads it. */
  readScreenTail(maxLines: number): string
  /** The whole visible screen, frame rows included. */
  readVisibleScreen(): string
  /** The visible screen's lines, rows the terminal wrapped joined back. */
  readVisibleLines?(): string[]
  /** The visible screen as styled rows, as the terminal draws it. */
  readStyledScreen(): ScreenRow[]
  /** Calls `listener` whenever the screen may have changed; returns its removal. */
  onScreenChange(listener: () => void): () => void
  /** Whether arrows go as ESC O A (application cursor keys) instead of ESC [ A. */
  cursorKeysApplication(): boolean
  /** A left click on a cell of the visible screen (0-based), sent to the CLI
   *  as the terminal sends one; false when the CLI does not take the mouse. */
  clickCell?(row: number, col: number): boolean
  /** The cursor's cell on the styled screen, or null while the CLI hides it. */
  cursorCell?(): { row: number; col: number } | null
  /** Whether the layout shows the pane (a paged-out pane stays mounted). */
  onScreen?(): boolean
  /** The terminal's font size in px. */
  readonly fontSize: Readonly<Ref<number>>
  /** A pasted screenshot written out the way the terminal's ⌘V writes it;
   *  the path to paste, or null when it could not be saved. */
  saveClipboardImage(image: File): Promise<string | null>
  /** A file, plan or CLI pane dropped on the view: the terminal's drop handler. */
  drop(e: DragEvent): Promise<void>
  /** The terminal's context menu, with the view's selected text. */
  contextMenu(selection: string): void
  /** A file path clicked in the view, opened as the terminal's ⌘-click
   *  opens it: a plan in the plan view, else the mini-IDE (with ':line'). */
  openPath(raw: string): void
  /** Give the keyboard back to the terminal. */
  focusTerminal(): void
  /** Set when a restore resumed this pane after the last quit cut its turn
   *  off; `continued` once its continue was sent. */
  readonly relaunchInterrupted?: Readonly<Ref<{ resumedAt: number; continued: boolean } | null>>
  /** Whether the restore's continue can be sent now, as the title bar's
   *  ↻ Continue shows. */
  readonly continueAvailable?: Readonly<Ref<boolean>>
  /** The title bar's ↻ Continue: send the restore's continue. */
  continueResume?(): void
  /** Whether the pane offers "Switch CLI" (App.vue's paneCanSwitchCli). */
  readonly canSwitchCli?: Readonly<Ref<boolean>>
  /** The pane's CLI by name ("Claude Code"), on the Switch CLI chip. */
  readonly cliLabel?: Readonly<Ref<string>>
  /** Open the window's Switch CLI dialog for this pane. */
  switchCli?(): void
}

export const paneInputKey: InjectionKey<PaneInputBridge> = Symbol('paneInput')
