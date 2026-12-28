// Split the Markdown text of a reply into colored parts, line by line, as Pi draws a reply.
// The functions are pure: no engine call, so a Node test can run them.
//
// The mod draws only lines of a small safe set. The engine can draw the text above the action rule on its own.
// A wrong fallback costs only the colors; a wrong drawing changes the text.
//
// The safe set: a paragraph line; a `##` to `######` heading with an empty line or the end below it; a tight list
// item with `-` or `<n>.` and one space, nested by the content column of its parent (an ordered item only at the
// left edge), a four-space context bullet under a top-level dash, and an indented continuation line of an item;
// a quote of `>` lines with text, ended by an empty line;
// a rule `---` with an empty line above it; a fence with no tag or the tag `text` that opens and closes with no
// indent; and inline `**bold**`, `*italic*` and one-line inline code. Only the fallback scans for a cut,
// and it tries the tail just once.

/** A run of text with its look. */
export type Span = {
  kind: 'text' | 'code'
  text: string
  bold?: boolean
  italic?: boolean
}

/** One part of a reply. `lines` holds the source lines; all parts together hold the whole text. */
export type Part =
  | { kind: 'blank'; lines: string[] }
  | { kind: 'heading'; lines: string[]; level: number; spans: Span[] }
  | { kind: 'item'; lines: string[]; indent: string; marker: string; gap: string; spans: Span[]; context?: 'action' | 'list' }
  | { kind: 'paragraph'; lines: string[]; indent: string; spans: Span[] }
  | { kind: 'rule'; lines: string[] }
  | { kind: 'quote'; lines: string[]; rows: Span[][] }
  | { kind: 'fence'; lines: string[]; mark: string; language: string; open: string; body: string[]; close: string | null }
  | { kind: 'markdown'; lines: string[]; text: string }

/** The result: `ok` false means that the caller draws the text in the engine's own way. */
export type Split = { ok: boolean; parts: Part[] }

/** Counts the characters that the parser visits; a test reads it to check that the work is bounded. */
export type Work = { steps: number }

// Longer replies go to the engine as they are: one drawing holds 100000 characters.
export const MAX_LENGTH = 60000
// The engine refuses a tree of more than 20000 nodes; the mod draws at most a quarter of that.
export const MAX_NODES = 5000

// Tab and newline are the only control characters that the engine draws; C1 controls (U+0080 to U+009F) also go back.
const CONTROL = /[\u0000-\u0008\u000b-\u001f\u007f-\u009f]/
const PUNCTUATION = /[\p{P}\p{S}]/u
const SPACE = /\s/u
const BLANK_OTHER = /^(?! *$)\s+$/mu
const ENTITY = /&(?:#[0-9]{1,7}|#[xX][0-9a-fA-F]{1,6}|[A-Za-z][A-Za-z0-9]{1,31});/y
// A bare URL as the engine links it, cut short at `(`, `)`, `<` and backticks; the engine prints it unchanged.
const URL = /(?<!\S)https?:\/\/[A-Za-z0-9-][^\s<()`]*/gu
// The engine leaves these characters out of a link at the end of a URL.
const URL_TAIL = /[?!.,:;*_'"~&]/
const WORD = /[\p{L}\p{N}]/u

// From extensions/next-prompt/report.ts: the standalone plugin cannot import files outside claude-code/.
const ACTION = /^- \*\*\[([a-z]+)\]\*\* (Agent|Owner decides|Owner)(?:, ((?:[^:]|(?<=[0-9]):(?=[0-9]))+))?: (\S(?:.*\S)?)$/
const OWNER_ACTION = /^- \*\*\[([A-Z]+)\]\*\* (?:\*((?:[^:*]|(?<=[0-9]):(?=[0-9]))+):\* )?(Decide|Do): (\S(?:.*\S)?)$/
const AGENT_ACTION = /^- \*\*\[([A-Z]+)\]\*\* (?:\*((?:[^:*]|(?<=[0-9]):(?=[0-9]))+):\* )?(?!\*|(?:Agent|Owner decides|Owner|Decide|Do)[:,])(\S(?:.*\S)?)$/

function actionLabel(row: string): string | undefined {
  return (ACTION.exec(row) ?? OWNER_ACTION.exec(row) ?? AGENT_ACTION.exec(row))?.[1]
}

/** Thrown when a line is outside the safe set; the engine then draws the reply. */
class Unsafe extends Error {}

function unsafe(reason: string): never {
  throw new Unsafe(reason)
}

function fail(text: string): Split {
  return { ok: false, parts: [{ kind: 'markdown', lines: text.split('\n'), text }] }
}

// The rule must not underline a heading or sit inside an example. Only cross unambiguous,
// flush-left fences. HTML can stay open across blank lines, and a link definition above
// the cut can turn an action label below it into a link. Leave both to the engine.
function actionRule(lines: string[]): number {
  let fence = ''
  let cut = -1
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i] ?? ''
    if (fence) {
      if (/^ +(?:`{3}|~{3})/.test(line)) break
      if (line.startsWith(fence) && /^(?:`+|~+) *$/.test(line)) fence = ''
      continue
    }
    const open = /^(`{3,}|~{3,})/.exec(line)?.[1]
    if (open) {
      if (open[0] === '`' && line.slice(open.length).includes('`')) break
      fence = open
      continue
    }
    // After an uncertain line, consider no later cut. The complete tail must still pass parse().
    if (fenceLike(line) || /<[A-Za-z/!?]|\]:/.test(line)) break
    if (line !== '---' || i === 0 || !/^ *$/.test(lines[i - 1] ?? '')) continue
    let next = i + 1
    while (next < lines.length && /^ *$/.test(lines[next] ?? '')) next++
    if (/^## (Owner|Agent|Next)$/.test(lines[next] ?? '')) cut = i
  }
  return cut
}

function replyParts(lines: string[], work: Work): Part[] {
  try {
    return parse(lines, work)
  } catch (error) {
    if (!(error instanceof Unsafe)) throw error
    const cut = actionRule(lines)
    if (cut < 0) throw error
    const tail = parse(lines.slice(cut), work)
    if (!tail.some(part => part.kind === 'item' && actionLabel(part.lines[0] ?? ''))) throw error
    const top = lines.slice(0, cut)
    return [{ kind: 'markdown', lines: top, text: top.join('\n') }, ...tail]
  }
}

/** Split a whole reply or just its actions. On failure give the engine the full text. */
export function splitReply(text: unknown, work: Work = { steps: 0 }): Split {
  if (typeof text !== 'string') return fail(String(text ?? ''))
  if (text.length > MAX_LENGTH || CONTROL.test(text)) return fail(text)
  // A line of only white space other than ASCII spaces, such as U+00A0: the engine keeps it as a row. A tab, also
  // in a fence: the engine expands it to other columns.
  if (BLANK_OTHER.test(text) || text.includes('\t')) return fail(text)
  try {
    const parts = replyParts(text.split('\n'), work)
    // The parts must give back the text exactly; else the parser lost a line.
    if (parts.flatMap(part => part.lines).join('\n') !== text) return fail(text)
    if (nodesOf(parts) > MAX_NODES) return fail(text)
    return { ok: true, parts }
  } catch (error) {
    if (error instanceof Unsafe) return fail(text)
    throw error
  }
}

// The number of nodes that reply-colors.tsx draws for the parts: each element and each string counts one.
export function nodesOf(parts: Part[]): number {
  const runs = (spans: Span[]) => (spans.length ? spans.length * 2 : 1)
  let nodes = 4
  for (const part of parts) {
    if (part.kind === 'blank' || part.kind === 'rule') nodes += 2
    else if (part.kind === 'heading') nodes += 1 + runs(part.spans)
    else if (part.kind === 'item') nodes += (part.context === 'action' ? 6 : 5) + runs(part.spans)
    else if (part.kind === 'paragraph') nodes += (part.indent ? 5 : 1) + runs(part.spans)
    else if (part.kind === 'quote') nodes += 1 + part.rows.reduce((sum, row) => sum + 5 + runs(row), 0)
    else if (part.kind === 'fence') nodes += 3 + part.body.length * 2 + (part.close === null ? 0 : 2)
    else nodes += 2
  }
  return nodes
}

// The number of leading spaces.
function leading(line: string): number {
  let at = 0
  while (line.charCodeAt(at) === 32) at += 1
  return at
}

// A line of only `-`, `*` or `_`, three or more, with spaces between: a rule in Markdown.
function ruleLike(line: string): boolean {
  if (leading(line) > 3) return false
  const compact = line.replace(/[ \t]/g, '')
  return compact.length >= 3 && /^(?:-+|\*+|_+)$/.test(compact)
}

// A line of only `=` or `-`: under a text line, it makes a heading (setext) in Markdown.
function underline(line: string): boolean {
  return /^ {0,3}(?:=+|-+) *$/.test(line)
}

// A line that opens a fence, at any indent.
function fenceLike(line: string): boolean {
  return /^\s*(?:`{3}|~{3})/.test(line)
}

type Item = { indent: number; marker: string; gap: string; content: string; ordered: boolean; number: number }

// A list item of the safe set: `-` or `<n>.`, then one space, then text. Other list marks are unsafe.
function itemOf(line: string): Item | null {
  const indent = leading(line)
  const rest = line.slice(indent)
  const mark = /^(?:[-*+]|\d{1,9}[.)])/.exec(rest)?.[0]
  if (mark === undefined) return null
  const after = rest.slice(mark.length)
  if (after !== '' && after.charAt(0) !== ' ' && after.charAt(0) !== '\t') return null
  if (mark === '+' || mark === '*' || mark.endsWith(')')) unsafe('list mark')
  // A number with a leading zero: the engine draws the number without it.
  if (/^0\d/.test(mark)) unsafe('list number')
  const gap = leading(after)
  const content = after.slice(gap)
  // An empty item, or more than one space after the mark: the engine draws one space.
  if (content === '' || gap !== 1) unsafe('list item')
  const ordered = mark !== '-'
  return { indent, marker: mark, gap: after.slice(0, gap), content, ordered, number: ordered ? Number(mark.slice(0, -1)) : 0 }
}

// Text of a list item, of a quote row or of a continuation line must not open another block.
function plainBlock(text: string): void {
  if (text === '') return
  if (SPACE.test(text.charAt(0))) unsafe('indented text')
  if (text.startsWith('#') || text.startsWith('>') || fenceLike(text) || ruleLike(text) || underline(text)) unsafe('block')
  if (/^(?:[-*+]|\d{1,9}[.)])(?:[ \t]|$)/.test(text)) unsafe('nested list on one line')
  // A task list item: the engine draws a check box.
  if (/^\[[ xX]\](?:[ \t]|$)/.test(text)) unsafe('task item')
}

// A table: a line of only `|`, `-`, `:` and spaces, with both `|` and `-`.
function tableRule(line: string): boolean {
  return line.includes('|') && line.includes('-') && /^[ |:-]+$/.test(line)
}

type Open = { indent: number; column: number }

function parse(lines: string[], work: Work): Part[] {
  const parts: Part[] = []
  // The open list items, outermost first: the indent of the mark and the column of the text.
  let items: Open[] = []
  // The next number of an ordered list, by the indent of its marks: the engine numbers the items itself.
  let numbers = new Map<number, number>()
  // The kind of the last line: a line that follows text can join it in Markdown.
  let previous: 'none' | 'blank' | 'text' | 'item' | 'heading' | 'fence' | 'rule' | 'quote' = 'none'
  const endLists = () => {
    items = []
    numbers = new Map()
  }

  let index = 0
  while (index < lines.length) {
    const line = lines[index] ?? ''
    work.steps += line.length + 1

    // A fence opens with no indent and closes with a line of only the same marks, also with no indent.
    const open = /^(`{3,}|~{3,})(.*)$/.exec(line)
    if (open) {
      const mark = open[1] ?? ''
      const info = open[2] ?? ''
      if (mark.startsWith('`') && info.includes('`')) unsafe('backtick in fence info')
      // A tag other than `text`: the engine draws the code with its syntax colors.
      if (info !== '' && info !== 'text') unsafe('fence info')
      endLists()
      const char = mark.charAt(0)
      let end = -1
      for (let at = index + 1; at < lines.length; at += 1) {
        const row = lines[at] ?? ''
        work.steps += row.length + 1
        // An indented or tab-indented fence line, or one with spaces after it: the engine may close the fence there.
        if (/^\s+(?:`{3}|~{3})/.test(row) || /^(?:`{3,}|~{3,})\s+$/.test(row)) unsafe('fence line')
        if (row.length >= mark.length && row === char.repeat(row.length)) {
          end = at
          break
        }
      }
      const last = end === -1 ? lines.length - 1 : end
      parts.push({ kind: 'fence', lines: lines.slice(index, last + 1), mark, language: info.trim().split(/\s+/)[0] ?? '',
        open: line, body: lines.slice(index + 1, end === -1 ? lines.length : end), close: end === -1 ? null : lines[end] ?? '' })
      index = last + 1
      previous = 'fence'
      continue
    }

    if (line.trim() === '') {
      if (line.includes('\t')) unsafe('tab')
      parts.push({ kind: 'blank', lines: [line] })
      index += 1
      previous = 'blank'
      continue
    }
    if (line.includes('\t')) unsafe('tab')
    if (fenceLike(line)) unsafe('indented fence')
    if (tableRule(line)) unsafe('table')
    const indent = leading(line)

    // A line of `=` or `-` below text makes a heading in Markdown; a rule needs an empty line above it.
    if (underline(line) && previous !== 'none' && previous !== 'blank') unsafe('setext heading')
    if (ruleLike(line)) {
      if (!/^-{3,}$/.test(line)) unsafe('rule form')
      endLists()
      parts.push({ kind: 'rule', lines: [line] })
      index += 1
      previous = 'rule'
      continue
    }

    if (line.startsWith('#')) {
      const level = /^#{1,6}/.exec(line)?.[0].length ?? 0
      const after = line.charAt(level)
      if (level > 0 && (after === '' || after === ' ')) {
        // The engine draws a level 1 heading bold and italic, and a blank row below a heading with text below it.
        if (level === 1) unsafe('heading level 1')
        if ((lines[index + 1] ?? '').trim() !== '') unsafe('text below a heading')
        let content = line.slice(level).trim()
        // Closing marks: a run of `#` at the end after a space, or the whole content.
        const tail = /(?:^| )#+$/.exec(content)
        if (tail) content = content.slice(0, tail.index).trimEnd()
        endLists()
        parts.push({ kind: 'heading', lines: [line], level, spans: inline(content, work) })
        index += 1
        previous = 'heading'
        continue
      }
    }

    // A quote of `>` lines with text, ended by an empty line or the end. A line of text right after it joins it in
    // Markdown, and an empty `>` line makes an empty row: both go to the engine.
    if (line.startsWith('>')) {
      endLists()
      const start = index
      const rows: Span[][] = []
      while (index < lines.length) {
        const row = lines[index] ?? ''
        if (index > start) {
          work.steps += row.length + 1
          if (row.trim() === '') break
          if (!row.startsWith('>')) unsafe('line below a quote')
        }
        if (row.includes('\t')) unsafe('tab')
        const inner = row.replace(/^> ?/, '')
        if (inner.trim() === '') unsafe('empty quote line')
        plainBlock(inner)
        if (tableRule(inner)) unsafe('table')
        rows.push(inline(inner, work))
        index += 1
      }
      parts.push({ kind: 'quote', lines: lines.slice(start, index), rows })
      previous = 'quote'
      continue
    }
    if (/^ {1,3}>/.test(line)) unsafe('indented quote')

    const item = itemOf(line)
    if (item) {
      // An item after an empty line in a list makes a loose list; an ordered item in a list gets other labels.
      if (previous === 'blank' && items.length > 0) unsafe('loose list')
      if (item.ordered && item.indent > 0) unsafe('nested ordered list')
      // A paragraph line in Markdown goes on into an ordered item that does not start at 1.
      if (previous === 'text' && items.length === 0 && item.ordered && item.number !== 1) unsafe('list after text')
      // A context bullet is a leaf. Leave only its parent open, so a deeper item still fails the column check.
      const last = parts.at(-1)
      if (item.indent === 4 && /^ {4}- \S(?:.*\S)?$/.test(line) && last?.kind === 'item' &&
          last.marker === '-' && (last.indent === '' || last.context)) {
        plainBlock(item.content)
        // Only the first bullet reads the action label. Later bullets keep its display column and style.
        const label = last.context ? undefined : actionLabel(last.lines[0] ?? '')
        const context = last.context ?? (label ? 'action' : 'list')
        const indent = last.context ? last.indent : label ? ' '.repeat(`- [${label}] `.length) : '    '
        parts.push({ kind: 'item', lines: [line], indent, marker: item.marker, gap: item.gap,
          spans: inline(item.content, work), context })
        index += 1
        previous = 'item'
        continue
      }
      while (items.length > 0 && (items[items.length - 1]?.column ?? 0) > item.indent) items.pop()
      if (item.indent === 0) items = []
      else if (items[items.length - 1]?.column !== item.indent) unsafe('list nesting')
      for (const key of [...numbers.keys()]) if (key > item.indent) numbers.delete(key)
      if (item.ordered) {
        const expected = numbers.get(item.indent)
        if (expected !== undefined && expected !== item.number) unsafe('list numbers')
        numbers.set(item.indent, item.number + 1)
      } else {
        numbers.delete(item.indent)
      }
      plainBlock(item.content)
      items.push({ indent: item.indent, column: item.indent + item.marker.length + item.gap.length })
      parts.push({ kind: 'item', lines: [line], indent: ' '.repeat(item.indent), marker: item.marker, gap: item.gap,
        spans: inline(item.content, work) })
      index += 1
      previous = 'item'
      continue
    }

    if (indent > 0) {
      if (previous === 'blank') unsafe('loose list')
      // A continuation line of an item: at the text column of an open item, or deeper by at most three spaces.
      const owner = [...items].reverse().find(open => open.column <= indent)
      if (owner === undefined || indent >= owner.column + 4) unsafe('indented line')
      const content = line.slice(indent)
      plainBlock(content)
      parts.push({ kind: 'paragraph', lines: [line], indent: ' '.repeat(indent), spans: inline(content, work) })
      index += 1
      previous = 'text'
      continue
    }

    // A paragraph line. After an empty line it ends the lists; right below an item the engine indents it as part of the item.
    if (items.length > 0 && previous !== 'blank') unsafe('line below an item')
    endLists()
    parts.push({ kind: 'paragraph', lines: [line], indent: '', spans: inline(line, work) })
    index += 1
    previous = 'text'
  }
  return parts
}

type Look = { bold?: boolean; italic?: boolean }
type Run = { at: number; length: number; open: boolean }

/**
 * Split one line into runs of text and inline code, bold and italic. Throws `Unsafe` for any other inline
 * Markdown: escapes, links, HTML, entities, `~` marks, `_` marks outside a word or a bare URL, and `*` or backticks that do
 * not pair in the line.
 */
export function inline(source: string, work: Work = { steps: 0 }): Span[] {
  const length = source.length
  work.steps += length
  // Pass 1: the backtick runs. Each run closes at the next run of the same length; a run without one is unsafe.
  const runs: { at: number; length: number }[] = []
  for (let at = 0; at < length;) {
    if (source.charAt(at) !== '`') {
      at += 1
      continue
    }
    const start = at
    while (source.charAt(at) === '`') at += 1
    runs.push({ at: start, length: at - start })
  }
  work.steps += runs.length
  // `code[at]` is the end of the code that starts at `at`, after the closing run.
  const code = new Map<number, { text: string; end: number }>()
  for (let index = 0; index < runs.length; index += 1) {
    const open = runs[index]
    const close = runs[index + 1]
    if (open === undefined || close === undefined || close.length !== open.length) unsafe('backticks')
    let text = source.slice(open.at + open.length, close.at)
    // As in Markdown: one ASCII space comes off each side when the code holds a character other than an ASCII space.
    if (text.startsWith(' ') && text.endsWith(' ') && /[^ ]/.test(text)) text = text.slice(1, -1)
    code.set(open.at, { text, end: close.at + close.length })
    index += 1
  }

  // Pass 2: outside code, refuse unsafe marks and find the `*` runs with their sides.
  const stars: Run[] = []
  const charAt = (at: number) => (at < 0 || at >= length ? ' ' : source.charAt(at))
  // A `_` inside a bare URL, before the tail that the engine leaves out of the link, is plain text.
  const linked = new Set<number>()
  if (source.includes('_')) {
    for (const match of source.matchAll(URL)) {
      let end = match.index + match[0].length
      while (URL_TAIL.test(source.charAt(end - 1))) end -= 1
      for (let at = match.index; at < end; at += 1) if (source.charAt(at) === '_') linked.add(at)
    }
  }
  for (let at = 0; at < length;) {
    const span = code.get(at)
    if (span) {
      at = span.end
      continue
    }
    const char = source.charAt(at)
    const after = charAt(at + 1)
    if (char === '\\') unsafe('escape')
    if (char === '<' && /[A-Za-z/!?]/.test(after)) unsafe('html')
    if (char === ']' && (after === '(' || after === ':')) unsafe('link')
    if (char === '&') {
      ENTITY.lastIndex = at
      if (ENTITY.test(source)) unsafe('entity')
    }
    // A `_` between two letters or digits opens and closes nothing; the engine prints it unchanged.
    const word = char === '_' && ((WORD.test(charAt(at - 1)) && WORD.test(after)) || linked.has(at))
    if ((char === '_' || char === '~') && !word && !(SPACE.test(charAt(at - 1)) && SPACE.test(after))) unsafe('mark')
    if (char === '*') {
      const start = at
      while (source.charAt(at) === '*') at += 1
      if (at - start > 2) unsafe('triple star')
      const before = charAt(start - 1)
      const next = charAt(at)
      const left = !SPACE.test(next) && (!PUNCTUATION.test(next) || SPACE.test(before) || PUNCTUATION.test(before))
      const right = !SPACE.test(before) && (!PUNCTUATION.test(before) || SPACE.test(next) || PUNCTUATION.test(next))
      if (left && right) unsafe('star inside a word')
      if (left || right) stars.push({ at: start, length: at - start, open: left })
      continue
    }
    at += 1
  }

  // Pass 3: the stars pair as a stack, each close with an open of the same length.
  const pairs = new Map<number, number>()
  const stack: Run[] = []
  for (const run of stars) {
    if (run.open) {
      stack.push(run)
      continue
    }
    const top = stack.pop()
    if (top === undefined || top.length !== run.length) unsafe('stars')
    pairs.set(top.at, run.at)
    pairs.set(run.at, -1)
  }
  if (stack.length > 0) unsafe('stars')

  // Pass 4: the spans.
  const spans: Span[] = []
  const looks: Look[] = [{}]
  let plain = ''
  const look = () => looks[looks.length - 1] ?? {}
  const flush = () => {
    if (plain) spans.push({ kind: 'text', text: plain, ...look() })
    plain = ''
  }
  const closes = new Map<number, number>()
  for (const [at, end] of pairs) if (end !== -1) closes.set(end, source.charAt(at + 1) === '*' ? 2 : 1)
  for (let at = 0; at < length;) {
    const span = code.get(at)
    if (span) {
      flush()
      spans.push({ kind: 'code', text: span.text, ...look() })
      at = span.end
      continue
    }
    const close = closes.get(at)
    if (close !== undefined) {
      flush()
      looks.pop()
      at += close
      continue
    }
    if (pairs.has(at)) {
      const double = source.charAt(at + 1) === '*'
      flush()
      looks.push(double ? { ...look(), bold: true } : { ...look(), italic: true })
      at += double ? 2 : 1
      continue
    }
    plain += source.charAt(at)
    at += 1
  }
  flush()
  return spans
}
