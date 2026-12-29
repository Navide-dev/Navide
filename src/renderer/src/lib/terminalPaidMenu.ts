import { isPaidOption, paidMenuRows } from './paidOption'

/** How far up from the end of the screen a menu's cursor or keys can be. */
const TAIL = 10
const CURSOR = /^\s*(?:[│┃]\s*)?[❯›>❭▶⟩→]\s*(?=\S)/
/** The line that names a menu's keys, folded or not. An input box names its own: send, submit, history. */
const KEYS = /\b(?:enter|return|esc)\b.{0,40}?(?:\b(?:confirm|select|choose|continue|open|cancel|close|go back|exit|dismiss|skip)\b|確認|确认|選|选|択|決定|確定|确定|取消|キャンセル|선택|확인|취소|s[eé]lec|valid[ae]r|bestätig|auswähl|abbrech|выб[ио]?р|подтверд|отмен|chọn|xác nhận|hủy)|↑.{0,3}↓(?!.{0,12}histor)/i
/** Antigravity's own line of keys, read however many status lines are under it. */
const AGY_KEYS = /^\s*(?:[│┃]\s*)?Keyboard:\s*↑/
const PAID = /\bcredits?\b|\bextra usage\b|\bon-demand\b|\bpay\b|\bpa(?:id|yment)\b|\bbill(?:ed|ing)\b|\bcharged?\b|\bbuy\b|\bpurchas|\bsubscri|\bupgrad|\btop up\b|\bspend|額外用量|额外用量|購買|购买|加購|加购|儲值|充值|升級|升级|訂閱|订阅|計費|计费|付費|付费|クレジット|アップグレード|購入|課金|크레딧|업그레이드|구매|결제|cr[eé]dit|compr|achet|kauf|guthaben|кредит|купить|тариф|tín dụng|nâng cấp/i
/** A key to press, said in a sentence. */
const PRESS = /\b(?:press|hit)\s+(?:enter|return|esc)\b/i
const NUMBERED = /^\d+[.)]?\s/
/** The mark of an input box, with or without words in it. */
const BOX = /^\s*(?:[│┃]\s*)?[❯›>❭⟩](?=\s|$)/
/** The mark a few CLIs draw instead, which is mostly a menu's cursor. */
const ARROW = /^\s*(?:[│┃]\s*)?→(?=\s|$)/
/** Nothing between two parts of the screen but space, or the frame of a box. */
const APART = /^[\s│┃]*$|^[\s│┃╭╰┌└├┏┗┣]*[─━═]{4}/
const FRAME = /[─━═]{4}/
/** A line of Claude's input box, over it or under it, in any of the characters such a line is drawn with. */
const RULE = /^\s?[─━═╌┄┈▔▁╭╰┌└╔╚][─━═╌┄┈▔▁]{2}/
/** The picked row of a menu that draws a dot for a cursor. A reply can start with one too. */
const PICKED = /^\s*(?:[│┃]\s*)?[●◉⦿]\s*(?=\S)/
/** The most a row says that a text put in could be, word for word. */
const ROW_WORDS = 30
/** What stands in an input box for a long text put there, cut at a narrow pane's edge or not. */
const PASTED = /^\[pasted(?:(?:text|content)(?:[^\]]*\]|#[^\]]*)|~?\d+lines?\])$/i
/** CLIs whose screen with a text of several lines pasted in is on record. Any
 *  other can draw it in words not known here: its Enter waits for a menu that
 *  can charge, not for the text. On record: add it here, and what it draws to PASTED. */
export const SHOWS_WHAT_IT_TOOK: ReadonlySet<string> = new Set(['claude'])
const collapse = (text: string): string => text.replace(/[│┃\s]+/g, ' ').trim()
const wordsOf = (line: string): string => collapse(line.replace(CURSOR, ''))

const apartAt = (lines: string[], at: number): boolean => APART.test(lines[at] ?? '')
function paid(rows: string[], question: string): boolean {
  return paidMenuRows(question, rows.map((row, at) => [row, rows[at + 1] ?? ''])).length > 0
}
/** The arrow a row starts with when more rows are out of view past it. */
const MORE = /^(\s*(?:[│┃]\s*)?)[↑↓](?=\s+\S)/
/** A row that charges is among those right above and below the one at `at`,
 *  each starting where its words do, or with a dot of its own. */
function chargesAt(lines: string[], at: number, mark: RegExp): boolean {
  const start = mark.exec(lines[at])?.[0].length
  const words = (line: string): string => line.replace(/[○◯]/, ' ').replace(MORE, '$1 ')
  const row = (near: number): boolean => !apartAt(lines, near) && words(lines[near]).search(/[^\s│┃]/) === start
  let [first, last] = [at, at]
  while (row(first - 1)) first--
  while (row(last + 1)) last++
  return last > first && paid(lines.slice(first, last + 1).map((line) => collapse(words(line).replace(mark, ''))), lines.slice(Math.max(0, first - 3), first).map(wordsOf).join('\n'))
}
/** Whether any of it is about paying, a short answer to such a question included. */
export function speaksOfMoney(lines: string[]): boolean {
  const all = lines.filter((line) => line.trim()).map((line) => collapse(line.replace(CURSOR, '').replace(PICKED, '')))
  return PAID.test(all.join(' ')) || paid(all, all.join('\n'))
}

/** Whether a screen ends on a menu and speaks of money. Wide on purpose for a
 *  menu, but an input box waiting for text is none, whatever is said above it.
 *  `typed`: what was just put in the box, which is not a menu either. */
export function endsOnPaidMenu(screen: string, typed = ''): boolean {
  const drawn = screen.split('\n')
  const [from, to] = heldRows(drawn, typed)
  const lines = drawn.map((line, at) => (at >= from && at <= to ? BOX.exec(line)?.[0] ?? '' : line))
  const apart = (at: number): boolean => apartAt(lines, at)
  // A box's row stands alone, a menu's has the next one on it.
  const box = lines.reduce((last, line, at) => (BOX.test(line) && apart(at - 1) && apart(at + 1) ? at : last), -1)
  const filled = lines.flatMap((line, at) => (at >= box && line.trim() ? [at] : [])).slice(-TAIL)
  // The keys are named in one part of the screen, folded or not.
  const parts = filled.reduce<string[]>((all, at) => (apart(at - 1) || !all.length ? [...all, lines[at]] : [...all.slice(0, -1), `${all.at(-1)} ${lines[at]}`]), [])
  if (lines.some((line, at) => at >= box && AGY_KEYS.test(line)) || parts.some((part) => KEYS.test(collapse(part))) || filled.some((at) => CURSOR.test(lines[at]) && NUMBERED.test(lines[at].replace(CURSOR, '')))) {
    return speaksOfMoney(lines)
  }
  // A dot is a cursor only with no input box under it: a reply has one.
  const under = lines.slice(lines.reduce((last, line, at) => (BOX.test(line) ? at : last), -1) + 1)
  if (under.some((line, at) => PICKED.test(line) && (chargesAt(under, at, PICKED) || answersCharge(under, at, collapse(line.replace(PICKED, '')))))) return true
  // With no number and no keys, a row above or below starts where this one's words do.
  return filled.some((at) => {
    const cursor = CURSOR.exec(lines[at])
    if (!cursor) return false
    // The row Enter would press, with nothing next to it to tell a menu by.
    if (isPaidOption(wordsOf(lines[at]), wordsOf(lines[at + 1] ?? ''))) return true
    return chargesAt(lines, at, CURSOR)
  })
}

/** The rows of the input box that hold `typed` and nothing else; none: [0, -1].
 *  Read without spaces: a row can end in a word, and the text can have an empty line. */
function heldRows(lines: string[], typed: string, summed = false, mark = BOX): [number, number] {
  const at = lines.reduce((last, line, row) => (mark.test(line) ? row : last), -1)
  const text = typed.replace(/[│┃\s]+/g, '')
  let held = ''
  for (let row = at; at >= 0 && row < lines.length; row++) {
    held += (row === at ? wordsOf(lines[row]) : lines[row]).replace(/[│┃\s]+/g, '')
    // A summary ends by itself: a status line can be right under it.
    if ((summed && PASTED.test(held)) || (APART.test(lines[row + 1] ?? '') && held !== '' && held === text)) return [at, row]
    if (!text.startsWith(held) && !held.startsWith('[')) break
  }
  return [0, -1]
}

/** Whether the input box on screen still holds `typed` and nothing else, whole
 *  or as a CLI sums up a long one. */
export function boxHolds(screen: string, typed: string): boolean {
  return [BOX, ARROW].some((mark) => heldRows(screen.split('\n'), typed, true, mark)[1] >= 0)
}

/** The rows above `at`, for what a row there answers. */
const askedAt = (lines: string[], at: number): string => lines.slice(0, at).filter((line) => line.trim()).slice(-3).map(wordsOf).join('\n')
/** The few `words` of the row at `at`, with nothing next to it, take what is
 *  offered above: they name a charge, or a question is asked there. */
function answersCharge(lines: string[], at: number, words: string): boolean {
  const asked = askedAt(lines, at)
  return words.split(' ').length <= 3 && (PAID.test(words) || /[?？]\s*$/m.test(asked)) && paidMenuRows(asked, [[words, '']]).length > 0
}
/** An input box draws a rule above it and one under it; a menu's row has one at most. */
const framed = (lines: string[], first: number, last: number): boolean => FRAME.test(lines[first - 1] ?? '') && FRAME.test(lines[last + 1] ?? '')

/** The row at `near` starts where the words of the one at `at` do, as in a menu. */
const nextTo = (lines: string[], at: number, near: number): boolean => !apartAt(lines, near) && lines[near].search(/[^\s│┃]/) === CURSOR.exec(lines[at])?.[0].length

/** The lowest row that `is` says yes to, if there are more of them than before
 *  and no box is marked below it; none: [0, -1]. */
function lastNew(lines: string[], before: string[], is: (line: string) => boolean): [number, number] {
  const at = lines.reduce((last, line, row) => (is(line) ? row : last), -1)
  return lines.filter(is).length > before.filter(is).length && !lines.slice(at + 1).some((line) => BOX.test(line)) ? [at, at] : [0, -1]
}

/** The rows that took `typed`, put in since `before` was on screen; none: [0, -1].
 *  A box with no mark, a scrolled one, or one with a line right under it shows
 *  at least the text's end, once more than before, with no other mark below. */
function landedRows(lines: string[], typed: string, before: string[]): [number, number] {
  const bare = (line: string): string => line.replace(/[│┃\s]+/g, '')
  const held = heldRows(lines, typed, true)
  // A row that had the text before it was put in is not where it went.
  if (held[1] >= 0) return heldRows(before, typed, true)[1] >= 0 ? [0, -1] : held
  const summed = lastNew(lines, before, (line) => PASTED.test(bare(wordsOf(line))))
  if (summed[1] >= 0) return summed
  const text = bare(typed)
  if (text.length > ROW_WORDS || typed.trim().includes('\n')) {
    const tail = text.slice(-ROW_WORDS)
    if (before.map(bare).join('').split(tail).length >= lines.map(bare).join('').split(tail).length) return [0, -1]
    const end = lines.map(bare).join('').lastIndexOf(tail) + tail.length
    const at = lines.findIndex((_, row) => lines.slice(0, row + 1).map(bare).join('').length >= end)
    return lines.some((line, row) => row > at && BOX.test(line)) ? [0, -1] : [at, at]
  }
  return lastNew(lines, before, (line) => bare(wordsOf(line)) === text)
}

/** Columns a text takes: a Chinese, Japanese or Korean character takes two. */
export const cells = (text: string): number => [...text].reduce((sum, char) => sum + (/[\u1100-\u115f\u2e80-\ua4cf\uac00-\ud7a3\uf900-\ufaff\ufe30-\ufe6f\uff00-\uff60\uffe0-\uffe6]/.test(char) ? 2 : 1), 0)
/** What a CLI puts before its reply or the output of a tool. */
const REPLY = /^\s*[●•⏺⎿✦]\s/

/** A row of a few words, with a picture or a key as in [y] before them or not. */
const ROW = /^\s*(?:[[(].[\])]\s|(?![☑✔✖])[○◯▸▹►◇◆★☆$€£¥\p{Extended_Pictographic}]\ufe0f?\s*)?\p{L}[^│┃]*$/u

/** Letters and digits alone: a reply's marks (bold, code, a list's) are not drawn. */
const spoken = (text: string): string => text.replace(/^\s*```.*$/gm, '').replace(/[^\p{L}\p{N}]/gu, '')

/** More than a menu says: with less, the end of a message could be a menu it quotes. */
const LONGER = 120

/** Whether the row `last` is in one of the messages `said`, each on screen word
 *  for word from the mark at `lead` to its end; of one whose mark is over the
 *  top of the screen (-1), all that is left. */
function isSaid(drawn: string[], lead: number, last: number, said: string[]): boolean {
  const shown = spoken(drawn.slice(Math.max(lead, 0)).join(''))
  const down = spoken(drawn.slice(Math.max(lead, 0), last + 1).join('')).length
  return said.map(spoken).some((words) => {
    const at = lead >= 0 ? 0 : words.indexOf(shown.slice(0, LONGER))
    return at >= 0 && words.length - at >= Math.max(down, lead >= 0 ? 0 : LONGER) && shown.startsWith(words.slice(at))
  })
}

/** Whether two rows over `top`, one of them news, are a menu's that marks none:
 *  they start in one column, each a few plain words, in a frame or not, with
 *  nothing between them but empty rows. The items of a reply's list have a
 *  dash, a dot or a number, and its tables have a line between two cells. A
 *  reply folded at `width` can look the same: its mark is over it, and it goes
 *  on to a row only when the one before is full. */
function plainRows(lines: string[], top: number, news: ReadonlySet<number>, width: number, said: string[]): boolean {
  const drawn = lines.slice(0, top).map((line) => line.replace(/^(\s*)[│┃]/, '$1 ').replace(/[│┃]?\s*$/, '').trimEnd())
  const from = (at: number): number => (apartAt(drawn, at) ? -1 : drawn[at].search(/\S/))
  const plain = (at: number): boolean => ROW.test(drawn[at] ?? '') && drawn[at].trim().length <= ROW_WORDS
  // No room was left for the first word of the next row, or the first character of one without spaces.
  const next = (at: number): string => /^(?:[\u2e80-\ua4cf\uff00-\uffef]|[^\s\u2e80-\ua4cf\uff00-\uffef]+)/.exec(drawn[at]?.trim() ?? '')?.[0] ?? ''
  const full = (at: number): boolean => width > 0 && from(at) >= 0 && from(at + 1) >= 0 && cells(drawn[at]) + cells(next(at + 1)) > width - 6
  // A capital (but for "I") with no sentence ended before it starts another option, not the rest of a sentence.
  const goesOn = (at: number): boolean => !/^(?!I(?:[\s'’]|$))\p{Lu}/u.test(drawn[at + 1].trim()) || /[。．.!！?？:：]["'”’»」』)\]）]*$/.test(drawn[at])
  // A folded one: each row but the last is full, and it ends as a sentence does.
  const folded = (at: number): boolean => {
    let [first, last] = [at, at]
    while (from(first - 1) === from(at)) first--
    while (from(last + 1) === from(at)) last++
    return first < last && drawn.slice(first, last).every((_row, row) => full(first + row) && goesOn(first + row)) && /[。．.!！?？:：]$/.test(drawn[last])
  }
  return drawn.some((_, at) => {
    if (!plain(at)) return false
    let below = at + 1
    while (below < top - 1 && from(below) < 0) below++
    if (!plain(below) || from(at) !== from(below) || !(news.has(at) || news.has(below))) return false
    // Up to the mark of the reply it is part of; a row that starts further left without one is a menu's title.
    let [lead, left] = [at, from(at)]
    while (lead >= 0 && !(from(lead) >= 0 && from(lead) < left && REPLY.test(drawn[lead]))) {
      if (FRAME.test(drawn[lead]) || from(lead) === 0) return true
      if (from(lead) >= 0) left = Math.min(left, from(lead))
      lead--
    }
    if (folded(at) && folded(below)) return false
    // Else it is a menu when it speaks of money, or anything does since the mark: its own row could be the title,
    // but for what a tool printed.
    const since = lead < 0 ? 0 : drawn[lead].includes('⎿') ? lead + 1 : lead
    return PAID.test(drawn.slice(since).join(' ')) && !isSaid(drawn, lead, below, said)
  })
}

/** Whether words of paying came up around the rows that took `typed`, over
 *  them or under, since `before`. A row that was there with other numbers is
 *  not news, and neither is the rest of a text only its end is seen of.
 *  `boxed`: the text is in a box drawn whole. Over it a reply can still be
 *  coming in, which may speak of paying: there, only the rows of a menu count. */
function moneySince(lines: string[], [first, last]: [number, number], typed: string, before: string[], boxed = false, said: string[] = []): boolean {
  const bare = (line: string): string => wordsOf(line).replace(/\s+/g, '')
  const text = bare(typed)
  let top = first
  while (top > 0 && text.includes(lines.slice(top - 1, last + 1).map(bare).join(''))) top--
  // With its cursor: a row that a menu came to mark is news.
  const row = (line: string): string => line.replace(/[│┃\s\d]+/g, '')
  const was = before.map(row)
  const news = (line: string): boolean => {
    const at = was.indexOf(row(line))
    if (at >= 0) was.splice(at, 1)
    return at < 0
  }
  const fresh = lines.flatMap((line, at) => ((at < top || at > last) && news(line) ? [at] : []))
  const [over, under] = [fresh.filter((at) => at < top), fresh.filter((at) => at > last)].map((rows) => rows.map((at) => lines[at]))
  if (!speaksOfMoney([...over, ...under])) return false
  if (!boxed || speaksOfMoney(under)) return true
  // How wide a reply is folded: as the frame, or else as the widest row, on a screen that can be told by it.
  const widest = Math.max(...lines.map(cells))
  const width = FRAME.test(lines[first - 1] ?? '') ? cells(lines[first - 1]) : widest >= 36 ? widest : 0
  const rows = over.filter((line) => line.trim()).map(wordsOf)
  return over.some((line) => CURSOR.test(line) || KEYS.test(collapse(line)) || PRESS.test(line))
    || plainRows(lines, top, new Set(fresh), width, said) || paid(rows, rows.join('\n')) || endsOnPaidMenu(lines.slice(0, top).join('\n'))
}

/** Whether Enter can follow `typed`, put in while `before` was on screen: the
 *  text is seen where the CLI took it, which a menu never shows, it is not a
 *  paid row's own words, and no such menu came up around it. With no `before`
 *  known, what is above it says nothing. */
export function enterIsSafe(screen: string, typed: string, before = '', settled = false, said: string[] = []): boolean {
  const lines = screen.split('\n')
  const [first, last] = landedRows(lines, typed, before.split('\n'))
  if (last < 0 || endsOnPaidMenu(lines.slice(last + 1).join('\n'))) return false
  const boxed = framed(lines, first, last)
  // A short text could be a menu's row: with no frame a quiet CLI changes nothing for it.
  const noRow = first < last || collapse(typed).length > ROW_WORDS
  if (before && moneySince(lines, [first, last], typed, before.split('\n'), boxed || (settled && noRow), said)) return false
  const words = collapse(typed.trim().split('\n').at(-1) ?? '')
  if (boxed) return true
  if (heldRows(lines, typed, true)[1] < 0 && endsOnPaidMenu(screen)) return false
  // No menu has a row that sums up a paste.
  if (PASTED.test(wordsOf(lines[last]).replace(/\s+/g, ''))) return true
  // Without a frame, a row of a menu can have the same words.
  if (speaksOfMoney(lines) && (nextTo(lines, first, first - 1) || nextTo(lines, first, last + 1))) return false
  if (first < last) return true
  return !isPaidOption(words) && (words.length > ROW_WORDS || !paidMenuRows(askedAt(lines, first), [[words, '']]).length)
}

/** The row of the input box at the end of the screen; -1 with none marked. */
const boxRow = (lines: string[]): number => lines.reduce((last, line, at) => (BOX.test(line) ? at : last), -1)

/** Whether words of paying came up since `before`, none of them the text's own.
 *  `settled` tells what is over the box from what is under it, so only in one drawn
 *  whole: any other marked row could be a menu's. */
function moneyCameUp(lines: string[], typed: string, before: string, settled: boolean, said: string[]): boolean {
  if (before === '' || speaksOfMoney(typed.split('\n'))) return false
  const was = before.split('\n')
  const at = boxRow(lines)
  return settled && framed(lines, at, at) ? moneySince(lines, [at, at], '', was, true, said) : moneySince(lines, [0, -1], '', was)
}

/** Enter is the user's to press: `typed`, put in while `before` was on screen, is
 *  not seen in the input box or a menu that can charge is up. The CLI `agentKey`
 *  decides whether the text has to be seen. `settled`: no reply is coming in any
 *  more, so of what came up over the text only the rows of a menu count.
 *  `said`: what the CLI's own log has it say and its tools print; those rows are none. */
export function enterCanSpend(screen: string, typed: string, before: string, agentKey: string, settled = false, said: string[] = []): boolean {
  if (enterIsSafe(screen, typed, before, settled, said)) return false
  const lines = screen.split('\n')
  return SHOWS_WHAT_IT_TOOK.has(agentKey) || landedRows(lines, typed, before.split('\n'))[1] >= 0
    || pasteCanSpend(screen, typed, true) || moneyCameUp(lines, typed, before, settled, said)
}

/** The words in the input box; null with none marked on screen. */
function boxWords(screen: string): string | null {
  const row = screen.split('\n').filter((line) => BOX.test(line)).at(-1)
  return row === undefined ? null : collapse(row.replace(BOX, ''))
}

/** Whether the input box shows what the CLI made of a text, in words not known
 *  here, as it did on `drawn`, the screen it was given up on. Only in a box drawn
 *  whole, and with a count in it as a summary has: a menu's row can stand alone. */
export function boxUnchanged(screen: string, before: string, drawn: string): boolean {
  const lines = screen.split('\n')
  const words = boxWords(screen) ?? ''
  return framed(lines, boxRow(lines), boxRow(lines)) && /\d/.test(words) && words === boxWords(drawn) && words !== boxWords(before)
}

/** A text put in and not submitted, and what was on screen before it, when it
 *  was given up on, and when the user pressed a key that empties the box ('': never). */
export interface LeftText { text: string; before: string; after: string; emptied: string }

/** Whether the input box can still hold it, in words of the CLI's own too:
 *  another text would go in behind it. What cannot be told from it counts as it. */
export function boxMayHold(screen: string, { text, before, after, emptied }: LeftText): boolean {
  const seen = (shown: string): boolean => landedRows(shown.split('\n'), text, before.split('\n'))[1] >= 0
  if (boxHolds(screen, text) || (!emptied && seen(screen))) return true
  const words = boxWords(screen)
  // No mark to find the box by: gone once it was seen and is not any more.
  if (words === null) return !emptied && !seen(after)
  if (words === '' || words === boxWords(before)) return false
  return !emptied || [after, emptied].some((shown) => words === boxWords(shown))
}

/** Whether the user's Enter empties the input box, not picks a row of a menu. */
export function boxTakesEnter(screen: string, text: string): boolean {
  if (boxHolds(screen, text)) return true
  const lines = screen.split('\n')
  const at = lines.reduce((last, line, row) => (BOX.test(line) ? row : last), -1)
  return !pasteCanSpend(screen, text, true) && (at < 0 || framed(lines, at, at)
    || !(NUMBERED.test(wordsOf(lines[at])) || nextTo(lines, at, at - 1) || nextTo(lines, at, at + 1)))
}

/** Whether the cursor is on a row that charges, of a menu right over the input box: it can
 *  still be the one that takes the keys. A user's prompt has the same mark, but
 *  a reply or what the CLI is doing comes between it and the box. `any`: whatever its rows say. */
export function cursorOverBox(screen: string, any = false): boolean {
  const lines = screen.split('\n')
  const box = lines.reduce((last, line, row) => (BOX.test(line) ? row : last), -1)
  let last = box - (FRAME.test(lines[box - 1] ?? '') ? 2 : 1)
  while (last >= 0 && (!lines[last].trim() || KEYS.test(collapse(lines[last])))) last--
  let at = last
  while (at >= 0 && lines[at].trim() && !CURSOR.test(lines[at]) && !REPLY.test(lines[at])) at--
  // A reply starts with a dot too, but has no row with an empty one next to it.
  const dot = PICKED.test(lines[at] ?? '')
  if (at < 0 || !(dot || CURSOR.test(lines[at]))) return false
  const row = (near: number): boolean => near >= 0 && (dot ? /^\s*(?:[│┃]\s*)?[○◯]\s*\S/.test(lines[near] ?? '') : nextTo(lines, at, near))
  let end = at + 1
  while (end <= last && !row(end)) end++
  if (end > last && !row(at - 1)) return false
  // A prompt that waits for its turn is folded at the screen's edge. So can a row be in a narrow pane.
  const width = Math.max(...lines.map(cells))
  const rows = lines.slice(at, last + 1)
  if ((width >= 50 || !any) && !dot && !rows.some((line) => NUMBERED.test(wordsOf(line))) && rows.some((line) => cells(line.trimEnd()) > width - 6)) return false
  if (any) return true
  const words = lines.slice(at, end).map((line) => wordsOf(line.replace(PICKED, ''))).join(' ').replace(NUMBERED, '')
  let top = at
  while (row(top - 1)) top--
  // By itself, or as the answer to what is asked over the rows.
  return isPaidOption(words, '') || paidMenuRows(askedAt(lines, top), [[words, '']]).length > 0
}

const lastRule = (lines: string[]): number => lines.reduce((last, line, at) => (RULE.test(line) ? at : last), -1)

/** The rows of Claude's input box: between the lowest rule and the one over it. Told by its rules,
 *  as a menu's cursor is the same mark; `cut`: the one over it says that rows are out of view. */
function claudeBox(lines: string[]): { top: number; under: number; words: string; cut: boolean } | null {
  const under = lastRule(lines)
  const top = lastRule(lines.slice(0, Math.max(under, 0)))
  if (top < 0) return null
  const inside = lines.slice(top + 1, under)
  const cut = /↑\s*\d/.test(lines[top])
  if (!inside.at(-1)?.trim() || (!cut && !BOX.test(inside[0]))) return null
  return { top, under, cut, words: [inside[0].replace(BOX, ''), ...inside.slice(1)].join('').replace(/[│┃\s]+/g, '') }
}

/** Whether the start of what is in Claude's input box is out of view, whatever its last row is.
 *  `taller`: more of what is over the screen. */
export function claudeBoxOverflows(screen: string, taller = screen): boolean {
  const shown = screen.trimEnd().split('\n')
  const rowsOf = (lines: string[]): string[] => {
    const under = lastRule(lines)
    return lines.slice(lastRule(lines.slice(0, Math.max(under, 0))), under + 1)
  }
  if (lastRule(shown.slice(0, Math.max(lastRule(shown), 0))) >= 0) return /↑\s*\d/.test(rowsOf(shown)[0])
  const all = taller.trimEnd().split('\n')
  // As in claudeTakesEnter: the rule under the box can be left out.
  if (RULE.test(shown.at(-1) ?? '') && !RULE.test(all.at(-1) ?? '')) all.push(shown.at(-1) ?? '')
  const [, first = '', ...rest] = rowsOf(all)
  return BOX.test(first) && [first.replace(BOX, ''), ...rest.slice(0, -1)].some((row) => row.replace(/[│┃\s]+/g, '') !== '')
}

/** Whether Claude's input box is there, in view as a whole, and empty. */
export function claudeBoxEmpty(screen: string): boolean {
  const box = claudeBox(screen.trimEnd().split('\n'))
  return !!box && !box.cut && box.words === ''
}

/** The rows over Claude's box, nearest last, but for the hint that changes with what is in it. */
const overClaudeBox = (lines: string[]): string[] => lines.slice(0, claudeBox(lines)?.top ?? 0)
  .map((line) => line.trimEnd()).filter((line) => !/^\s+(?:\S+ \S+ · \/effort|ctrl\+g )/.test(line))

/** `rows` without the list Claude offers while a command is typed, its cursor on that very command:
 *  Enter runs it. It is over the box full screen, under it otherwise. One that speaks of paying stays. */
function withoutOffer(rows: string[], typed: string): string[] {
  const command = /^\/[\w:-]+$/.exec(typed.trim())?.[0]
  const at = rows.reduce((last, line, row) => (command && CURSOR.test(line) && line.replace(CURSOR, '').split(/\s/)[0] === command ? row : last), -1)
  if (at < 0) return rows
  let end = at + 1
  while (end < rows.length && /^\s{4,}\S/.test(rows[end])) end++
  return speaksOfMoney(rows.slice(at, end)) ? rows : [...rows.slice(0, at), ...rows.slice(end)]
}

/** The rows of the logo in Claude's banner. A bar is drawn with some of the same marks. */
const LOGO = /^\s{0,2}(?:▐▛█+▛█|▝▜█+▀|▝▝ +▝▝)(?:\s|$)/

/** `rows` without what a reply says, or the rows of the logo, which name the plan; a question in a reply stays,
 *  and a few words by themselves, as they can be a menu's. */
function withoutReplies(rows: string[]): string[] {
  let inReply = false
  return rows.filter((line, at) => {
    if (REPLY.test(line)) inReply = true
    // A rule, a bar, and a row at the left edge under an indented one or none are not its own.
    else if (RULE.test(line) || /[\u2580-\u259f]/.test(line) || (/^\S/.test(line) && !/^\S/.test(rows[at - 1] ?? ''))) inReply = false
    const alone = !REPLY.test(line) && !rows[at - 1]?.trim() && !rows[at + 1]?.trim() && line.trim().length <= ROW_WORDS && !/[，。；]/.test(line)
    return /[?？]\s*$/.test(line) || (!LOGO.test(line) && (!inReply || alone))
  })
}

/** Whether Claude's input box holds `typed` and nothing else, so that Enter goes there and picks no
 *  row of a menu: the whole of it, its end when the rest is out of view, or the row that sums up a
 *  paste. What is said over the box is no sign of a menu; the rows of one that were not right over
 *  it `before` are. `taller`: more of what is over the screen, when there is some. */
export function claudeTakesEnter(screen: string, typed: string, before = '', taller = screen): boolean {
  // Not full screen, the start of a long box is over the top of a low pane.
  const shown = screen.trimEnd().split('\n')
  const all = taller.trimEnd().split('\n')
  // Read further up, the rule under the box is left out when nothing is under it.
  if (RULE.test(shown.at(-1) ?? '') && !RULE.test(all.at(-1) ?? '')) all.push(shown.at(-1) ?? '')
  const lines = [shown, all].find(claudeBox) ?? []
  const box = claudeBox(lines)
  const text = typed.replace(/[│┃\s]+/g, '')
  if (!box?.words) return false
  // With its first rows out of view, all that is left of it is our end; the words of one row never are.
  if (box.cut ? text.length <= ROW_WORDS || box.words.length < 8 || !text.endsWith(box.words) : box.words !== text && !PASTED.test(box.words)) return false
  if (NUMBERED.test(typed.trim()) && isPaidOption(typed.trim().replace(NUMBERED, ''), '')) return false
  const was = before.split('\n')
  if (claudeBox(all)?.words !== box.words) return false
  const over = withoutOffer(overClaudeBox(all), typed)
  const menu = (rows: string[]): string => [...rows, '─'.repeat(Math.max(9, ...lines.map(cells))), '❯ '].join('\n')
  if (cursorOverBox(menu(over))) return false
  const worded = (rows: string[]): string[] => rows.filter((line) => line.trim())
  const [now, then] = [worded(over).slice(-4), worded(overClaudeBox(was)).slice(-4)]
  // A low pane shows fewer of them.
  const near = now.length > then.length && then.length > 1 ? then.length : now.length
  const same = near > 0 && now.slice(-near).join('\n') === then.slice(-near).join('\n')
  // A few words between two rules can be the one row of a menu: what came up right over it says so.
  // What is further up can have been there all along, out of view.
  const own = withoutReplies(over)
  const asked = worded(over).slice(-8).filter((line) => own.includes(line))
  if (!same && text.length <= ROW_WORDS && moneySince(asked, [asked.length, asked.length - 1], '', was)) return false
  // One with no mark: short rows under a line that starts further left and is no reply's, or one of them charges.
  const plain = (line = ''): boolean => ROW.test(line) && !REPLY.test(line) && line.trim().length <= ROW_WORDS
  const indent = (line: string): number => line.search(/\S/)
  const listed = (rows: string[]): boolean => rows.some((line, at) => {
    if (!plain(line) || ![at - 1, at + 1].some((near) => plain(rows[near]) && indent(rows[near]) === indent(line))) return false
    const over = rows.slice(0, at).filter((row) => indent(row) < indent(line)).at(-1)
    // A reply's own words have a stop or a comma in them, an option has none.
    return ((own.includes(line) || !/[，。；]/.test(line)) && (isPaidOption(wordsOf(line), '') || (own.includes(line) && paidMenuRows(askedAt(rows, at), [[wordsOf(line), '']]).length > 0))) || (!!over && !REPLY.test(over) && !BOX.test(over))
  })
  if (!same && (listed(now) || cursorOverBox(menu(worded(over)), true) || now.slice(-3).some((line) => KEYS.test(collapse(line)) || PRESS.test(line) || /\[y\/n\]|\b(?:enter|return) to\b/i.test(line)))) return false
  // Folded in a narrow pane, the hint under a summed up paste is no list.
  const under = withoutOffer(lines.slice(box.under + 1), typed).filter((line) => !/^\s*(?:paste again(?: to)?(?: expand)?|(?:to )?expand)\s*$/.test(line))
  const old = new Set(was.map(collapse))
  const news = under.filter((line) => line.trim() && !old.has(collapse(line)))
  if (under.some((line, at) => plain(line) && isPaidOption(wordsOf(line), '') && [under[at - 1], under[at + 1]].some(plain)) || under.some((line) => CURSOR.test(line)) || news.some((line) => /\b(?:enter|return) to\b/i.test(line)) || endsOnPaidMenu(under.join('\n'))) return false
  // Rows to pick from, with no mark; one is enough when ours could be the first of them.
  const picks = news.map((line) => /^\s*[\p{L}\d○◯●◉⦿][^·?()+/]*$/u.test(line) && line.trim().length <= ROW_WORDS)
  if (picks.some((pick, at) => pick && (text.length <= ROW_WORDS || picks[at + 1]))) return false
  return !before || !moneySince(under, [0, -1], '', was.slice(lastRule(was) + 1))
}

/** Whether text put in now could pick a row that charges. `typed`: what the box
 *  still holds of ours. `pastes`: the CLI takes a paste whole; to one that does
 *  not, each character is a key. */
export function pasteCanSpend(screen: string, typed: string, pastes: boolean): boolean {
  if (endsOnPaidMenu(screen, typed)) return true
  const lines = screen.split('\n')
  const marked = lines.reduce((last, line, row) => (BOX.test(line) || PICKED.test(line) ? row : last), -1)
  // Rows that stand apart: one near the marked one charges.
  const near = lines.flatMap((line, row) => (row !== marked && line.trim() ? [row] : []))
  if (!pastes && [...near.filter((row) => row < marked).slice(-3), ...near.filter((row) => row > marked)].some((row) => isPaidOption(wordsOf(lines[row])))) return true
  const at = lines.reduce((last, line, row) => (BOX.test(line) ? row : last), -1)
  const words = at < 0 || heldRows(lines, typed)[1] >= 0 ? '' : collapse(lines[at].replace(BOX, ''))
  if (!words || framed(lines, at, at)) return false
  // A box with no frame can hold a hint, but not one that answers what is asked above it.
  if (answersCharge(lines, at, words)) return true
  // The next row starts where this one's words do: a menu, however far up.
  return nextTo(lines, at, at + 1) && speaksOfMoney(lines.slice(Math.max(0, at - 3), at + 4))
}
