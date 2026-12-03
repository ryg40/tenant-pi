// The drawing of the reply colors (reply-colors.tsx). Run: claude plugin test packages/tenantext/claude-code
import { expect, mock, test } from 'claude-code/testing'

const REPLY = { plugin: 'tenantext', surface: 'terminal', component: 'AssistantMessage' } as const
const theme = (value: string) => ({ value: [{ key: 'theme', value }] }) as never
type Found = { props?: { color?: string; bold?: boolean; dimColor?: boolean; italic?: boolean } } | undefined
const HEX = /^#/

for (const [name, green, violet] of [['dark', '#68b78d', '#a798d7'], ['light', '#337e58', '#7459b4']] as const) {
  test(`finding 6: a plain fence is green and a bullet mark violet on ${name}`, async ($, on) => {
    on('config.list', () => theme(name))
    const ui = await $.ui.mount({ ...REPLY, props: { text: '- item\n\n```text\nfail 1\n```', isFirstOfReply: true } as never })
    expect(((await ui.find({ type: 'Text', text: '  fail 1' } as never)) as Found)?.props?.color).toBe(green)
    const mark = (await ui.find({ type: 'Text', text: '- ' } as never)) as Found
    expect(mark?.props).toMatchObject({ color: violet, bold: true })
    await ui.unmount()
  })
}

test('an older theme read does not overwrite a newer one', async ($, on) => {
  let release: () => void = () => {}
  let calls = 0
  on('config.list', async () => {
    calls += 1
    if (calls === 1) {
      await new Promise<void>(resolve => { release = resolve })
      return theme('dark')
    }
    return theme('light')
  })
  on('config.set', (_, e) => ({ key: e.key, value: e.value }) as never)
  const props = { text: '## Head', isFirstOfReply: true } as never
  const first = $.ui.mount({ ...REPLY, props })
  // The test runner has timers; the types of the module have none.
  const later = (globalThis as unknown as { setTimeout: (run: () => void, ms: number) => unknown }).setTimeout
  for (let turn = 0; calls === 0 && turn < 1000; turn += 1) await new Promise<void>(resolve => { later(resolve, 1) })
  expect(calls).toBe(1)
  await $.config.set({ key: 'theme', value: 'light' } as never)
  const second = await $.ui.mount({ ...REPLY, props })
  expect(((await second.find({ type: 'Text', text: 'Head' } as never)) as Found)?.props?.color).toBe('#8f6802')
  release()
  await (await first).unmount()
  const third = await $.ui.mount({ ...REPLY, props })
  expect(((await third.find({ type: 'Text', text: 'Head' } as never)) as Found)?.props?.color).toBe('#8f6802')
  await second.unmount()
  await third.unmount()
})

test('round 7: a text fence prints its tag once, on the open line, and a quote is italic', async ($, on) => {
  on('config.list', () => theme('dark'))
  const ui = await $.ui.mount({ ...REPLY, props: { text: '```text\nplain\n```\n\n> Line one', isFirstOfReply: true } as never })
  const open = (await ui.find({ type: 'Text', text: '```text' } as never)) as Found
  expect(open?.props?.dimColor).toBe(true)
  expect(open?.props?.color).toBeUndefined()
  expect(((await ui.find({ type: 'Text', text: '  plain' } as never)) as Found)?.props?.color).toBe('#68b78d')
  expect(await ui.find({ type: 'Text', text: '  text' } as never)).toBeUndefined()
  const quote = (await ui.find({ type: 'Text', text: 'Line one' } as never)) as Found
  expect(quote?.props?.italic).toBe(true)
  expect(quote?.props?.color ?? '').not.toMatch(HEX)
  const bar = (await ui.find({ type: 'Text', text: '▎ ' } as never)) as Found
  expect(bar?.props?.dimColor).toBe(true)
  expect(bar?.props?.color).toBeUndefined()
  await ui.unmount()
})

for (const name of ['dark', 'light']) {
  test(`body text has no color on ${name}`, async ($, on) => {
    on('config.list', () => theme(name))
    const ui = await $.ui.mount({ ...REPLY, props: { text: 'Plain **bold** text.\n\n- item text', isFirstOfReply: true } as never })
    for (const text of ['Plain ', 'bold', ' text.', 'item text']) {
      expect(((await ui.find({ type: 'Text', text } as never)) as Found)?.props?.color).toBeUndefined()
    }
    await ui.unmount()
  })
}

test('TENANTEXT_REPLY_PALETTE=dark selects the dark accents on a light theme', async ($, on) => {
  on('config.list', () => theme('light'))
  mock.env(on, { TENANTEXT_REPLY_PALETTE: 'dark' })
  const ui = await $.ui.mount({ ...REPLY, props: { text: '## Head\n\n- item', isFirstOfReply: true } as never })
  expect(((await ui.find({ type: 'Text', text: 'Head' } as never)) as Found)?.props?.color).toBe('#cd9a22')
  expect(((await ui.find({ type: 'Text', text: '- ' } as never)) as Found)?.props?.color).toBe('#a798d7')
  await ui.unmount()
})

test('another value of TENANTEXT_REPLY_PALETTE keeps the choice by the theme', async ($, on) => {
  on('config.list', () => theme('light'))
  mock.env(on, { TENANTEXT_REPLY_PALETTE: 'blue' })
  const ui = await $.ui.mount({ ...REPLY, props: { text: '## Head', isFirstOfReply: true } as never })
  expect(((await ui.find({ type: 'Text', text: 'Head' } as never)) as Found)?.props?.color).toBe('#8f6802')
  await ui.unmount()
})
