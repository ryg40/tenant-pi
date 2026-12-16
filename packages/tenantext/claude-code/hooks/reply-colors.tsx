// The reply colors of the kit: each completed Claude reply in the terminal gets the colors of the Pi themes dark
// and light. See the README of packages/tenantext, section "Claude Code reply colors".
import type { EngineInterface, Register } from 'claude-code'

import { splitReply } from './reply-split'
import type { Part, Span, Split } from './reply-split'

// The accent colors of the Pi themes dark and light. Pi's own converter (pi-tui 1.6.0) gives these hex
// values for the okhsl values of mdHeading, mdCode and mdListBullet and mdCodeBlock (block). Each light value
// has a contrast of at least 4.5 to 1 on white. The kit supplies the context colors for both harnesses.
type Palette = { heading: string; code: string; mark: string; block: string; context: string }
const DARK: Palette = { heading: '#cd9a22', code: '#a798d7', mark: '#a798d7', block: '#68b78d', context: '#868c98' }
const LIGHT: Palette = { heading: '#8f6802', code: '#7459b4', mark: '#7459b4', block: '#337e58', context: '#677176' }

// The theme of the session decides the palette. `auto` and a custom theme give no palette: the mod
// cannot know the background, so the engine draws the reply. For a theme `dark*` or `light*`, the variable
// TENANTEXT_REPLY_PALETTE with the value `dark` or `light` selects the palette: the mod cannot read the
// background of the terminal, and the theme and the background can differ.
function paletteOf(theme: unknown, override: unknown): Palette | null {
  if (typeof theme !== 'string') return null
  if (!theme.startsWith('light') && !theme.startsWith('dark')) return null
  if (override === 'dark') return DARK
  if (override === 'light') return LIGHT
  return theme.startsWith('light') ? LIGHT : DARK
}

// Undefined: not read yet. The module reads the theme row of /config once per load and again after a change.
let palette: Palette | null | undefined
// The number of the newest read: when reads overlap, an older read does not overwrite a newer one.
let reads = 0

async function currentPalette($: EngineInterface): Promise<Palette | null> {
  if (palette !== undefined) return palette
  reads += 1
  const read = reads
  let value: Palette | null
  try {
    const row = (await $.config.list()).find(each => each.key === 'theme')
    let override: string | undefined
    try {
      override = (await $.env.get('TENANTEXT_REPLY_PALETTE'))?.trim().toLowerCase()
    } catch {
      override = undefined
    }
    value = paletteOf(row?.value, override)
  } catch {
    value = null
  }
  if (read === reads) palette = value
  return value
}

export const registerReplyColors: Register = on => {
  palette = undefined
  reads += 1
  // The last splits, by text: a redraw of the same text does not parse again.
  const splits = new Map<string, Split>()

  function split(text: string): Split {
    let result = splits.get(text)
    if (result === undefined) {
      result = splitReply(text)
      if (splits.size >= 64) splits.delete(splits.keys().next().value as string)
      splits.set(text, result)
    }
    return result
  }

  // After a change of the theme row, the next drawing reads the theme again.
  on('config.set', { key: 'theme' }, async ($, e, next) => {
    const result = await next(e)
    palette = undefined
    reads += 1
    $.ui.invalidate('ui.render')
    return result
  }).catch(($, e, next) => next(e))

  on('ui.render', { component: 'AssistantMessage' }, async ($, e, next) => {
    // A summary keeps the engine's own row and its mark; other surfaces draw their own Markdown.
    if (e.surface !== 'terminal' || e.props.isSummary) return next(e)
    const colors = await currentPalette($)
    if (colors === null) return next(e)
    const { ok, parts } = split(e.props.text)
    if (!ok) return next(e)
    const { Box, Markdown, Text } = $.ui.resolve(e)
    const width = Math.max(3, Math.min(80, (e.viewport?.columns ?? 84) - 4))

    // A run keeps bold and italic text; inline code is violet. A run with no base color uses the color of its
    // parent: the default foreground for body text, dim for a quote. The mod draws no link: a reply with link
    // syntax goes to the engine, and a bare URL stays plain text.
    const run = (span: Span, base?: string, italic = false) => {
      const look: { bold?: true; italic?: true; color?: string } = {}
      if (span.bold) look.bold = true
      if (span.italic || italic) look.italic = true
      const color = span.kind === 'code' ? colors.code : base
      if (color !== undefined) look.color = color
      return <Text {...look}>{span.text}</Text>
    }
    const runs = (spans: Span[], base?: string, italic = false) => (spans.length ? spans.map(span => run(span, base, italic)) : ' ')

    const draw = (part: Part) => {
      switch (part.kind) {
        case 'blank':
          return <Text> </Text>
        case 'heading':
          return <Text bold color={colors.heading}>{runs(part.spans, colors.heading)}</Text>
        case 'item': {
          // A long context line can squeeze out the gap after the mark. Reserve the whole prefix.
          const base = part.context === 'action' ? colors.context : undefined
          const dim = part.context === 'list'
          const mark = (
            <Text dimColor={dim} color={part.context ? base : colors.mark} bold={!part.context && part.marker === '-'}>
              {part.indent + part.marker + part.gap}
            </Text>
          )
          return (
            <Box flexDirection="row">
              {part.context === 'action' ? <Box flexShrink={0}>{mark}</Box> : mark}
              <Box flexShrink={1}><Text dimColor={dim}>{runs(part.spans, base)}</Text></Box>
            </Box>
          )
        }
        case 'paragraph':
          return part.indent ? (
            <Box flexDirection="row">
              <Text>{part.indent}</Text>
              <Box flexShrink={1}><Text>{runs(part.spans)}</Text></Box>
            </Box>
          ) : <Text>{runs(part.spans)}</Text>
        case 'rule':
          return <Text dimColor>{'─'.repeat(width)}</Text>
        case 'quote':
          // A quote: the bar of the engine, dim; the text dim and italic, as the engine and Pi do; inline code stays violet.
          return (
            <Box flexDirection="column">
              {part.rows.map(row => (
                <Box flexDirection="row">
                  <Text dimColor>{'▎ '}</Text>
                  <Box flexShrink={1}><Text dimColor italic>{runs(row, undefined, true)}</Text></Box>
                </Box>
              ))}
            </Box>
          )
        case 'fence':
          // Only a fence with no tag or the tag `text` reaches here: as Pi, the fence lines dim, the body indented
          // and green. The tag stays on the open line.
          return (
            <Box flexDirection="column">
              <Text dimColor>{part.open}</Text>
              {part.body.map(line => <Text color={colors.block}>{'  ' + line}</Text>)}
              {part.close === null ? null : <Text dimColor>{part.close}</Text>}
            </Box>
          )
        case 'markdown':
          // Markdown trims the empty row above the action rule.
          return <Box flexDirection="column" marginBottom={1}><Markdown text={part.text} /></Box>
      }
    }

    try {
      // The engine's row has a blank row above it, opens a reply with a bullet and indents each block by two
      // columns; the tree keeps that.
      return (
        <Box flexDirection="row" marginTop={1}>
          <Text color="text">{e.props.isFirstOfReply ? '● ' : '  '}</Text>
          <Box flexDirection="column" flexShrink={1}>{parts.map(draw)}</Box>
        </Box>
      )
    } catch {
      // A failure here draws the reply in the engine's own way, never an empty row.
      return next(e)
    }
  })
}
