// The panel of the kit above the prompt of Claude Code: the row of a carried goal of a coordinator, the watch row while
// a wait of the herdr skill runs, then the effort switch. See the README of packages/tenantext, section "Claude Code panel".
import type { EngineInterface, Register } from 'claude-code'

import { carriedRow } from './goal-row'
import { registerReplyColors } from './reply-colors'
import { watchFolder, watchRow } from './watch-row'

const LEVELS = ['low', 'medium', 'high', 'xhigh', 'max'] as const
type Level = (typeof LEVELS)[number]

// The key of the effort switch: the kit binds meta+e and ctrl+x e to this engine action in keybindings.json.
// The action has no engine handler at the prompt, so the Button below takes its chord.
const EFFORT_ACTION = 'app:toggleDiffPreSession'

// The watch row is read again at this period while the session runs in a Herdr pane.
const WATCH_POLL_MS = 10_000

const isLevel = (value: unknown): value is Level =>
  typeof value === 'string' && (LEVELS as readonly string[]).includes(value)

// The saved level of the session model, from `modelSettings` of the settings, else `effortLevel`.
async function readSaved($: EngineInterface): Promise<Level | null> {
  const model = await $.session.model()
  const all = await $.settings.read({ key: 'modelSettings' })
  if (typeof all === 'object' && all !== null) {
    for (const [name, value] of Object.entries(all as Record<string, { effortLevel?: unknown }>)) {
      if ((model.includes(name) || name.includes(model)) && isLevel(value?.effortLevel)) return value.effortLevel
    }
  }
  const top = await $.settings.read({ key: 'effortLevel' })

  return isLevel(top) ? top : null
}

// The record folder of this pane, from the environment of Claude Code (the one its status line gets too).
async function readFolder($: EngineInterface): Promise<string | undefined> {
  return watchFolder({
    HC_TERMINAL_ID: await $.env.get('HC_TERMINAL_ID'),
    HERDR_PANE_ID: await $.env.get('HERDR_PANE_ID'),
    HERDR_SKILL_STATE_DIR: await $.env.get('HERDR_SKILL_STATE_DIR'),
    XDG_STATE_HOME: await $.env.get('XDG_STATE_HOME'),
    HOME: await $.env.get('HOME'),
  })
}

// Whether a process runs. Linux: /proc/<pid> exists (also for a process of another user, as kill -0 with EPERM).
// Elsewhere `kill -0`; "not permitted" counts as alive. A check that fails counts as alive: the record stays.
async function isAlive($: EngineInterface, pid: number, hasProc: boolean): Promise<boolean> {
  try {
    if (hasProc) return await $.fs.exists(`/proc/${pid}`)
    const { exitCode, stderr } = await $.process.run(['kill', '-0', String(pid)], { timeoutMs: 5000 })

    return exitCode === 0 || /not permitted/i.test(stderr)
  } catch {
    return true
  }
}

// The row text for the folder now, through the file system of Claude Code.
async function readWatch($: EngineInterface, folder: string, hasProc: boolean): Promise<string | undefined> {
  return watchRow(folder, await $.clock.now(), {
    list: async path => (await $.fs.list(path)).map(entry => ({ name: entry.name, isFile: entry.kind === 'file' && !entry.isLink })),
    read: path => $.fs.read(path),
    alive: pid => isAlive($, pid, hasProc),
    remove: path => $.fs.remove(path),
  })
}

// The row of the carried goal: the goal of the space that a coordinator handoff gave to the terminal of this session.
async function readGoal($: EngineInterface): Promise<string | undefined> {
  return carriedRow({
    HC_TERMINAL_ID: await $.env.get('HC_TERMINAL_ID'),
    XDG_STATE_HOME: await $.env.get('XDG_STATE_HOME'),
    HOME: await $.env.get('HOME'),
  }, await $.clock.now(), {
    list: async path => (await $.fs.list(path)).map(entry => ({ name: entry.name, isFile: entry.kind === 'file' && !entry.isLink, size: entry.size })),
    read: path => $.fs.read(path),
  })
}

// A plugin names one hooks module, so the panel module also adds the hooks of the reply colors.
export const register: Register = (on, options) => {
  // A failure of the reply colors must not stop the setup of the panel.
  try {
    registerReplyColors(on, options)
  } catch {
    // The engine draws the replies in its own way.
  }
  let level: Level | null = null
  let watch: string | undefined
  let goal: string | undefined
  let polling: { cancel: () => void } | undefined

  on('session.start', async ($, e, next) => {
    const result = await next(e)
    level = await readSaved($)
    polling?.cancel()
    polling = undefined
    const folder = await readFolder($)
    if (folder !== undefined) {
      const hasProc = await $.fs.exists('/proc/self').catch(() => false)
      let busy = false
      const refresh = async () => {
        if (busy) return
        busy = true
        try {
          let text: string | undefined
          try {
            text = await readWatch($, folder, hasProc)
          } catch {
            text = undefined // A failed refresh clears the row.
          }
          let row: string | undefined
          try {
            row = await readGoal($)
          } catch {
            row = undefined // A failed read clears the goal row.
          }
          // Redraw on each change, and at each period while a wait runs, so the age stays fresh.
          if (text !== watch || text !== undefined || row !== goal) {
            watch = text
            goal = row
            $.ui.invalidate('ui.render')
          }
        } catch {
          // No redraw now; the next period tries again.
        } finally {
          busy = false
        }
      }
      await refresh()
      polling = $.clock.every(WATCH_POLL_MS, refresh)
    }
    $.ui.invalidate('ui.render')

    return result
  })

  // Follow a level that the person sets with /effort.
  on('command.run', { command: 'effort' }, async ($, e, next) => {
    const result = await next(e)
    const typed = e.args.trim().toLowerCase()
    if (isLevel(typed)) {
      level = typed
      $.ui.invalidate('ui.render')
    }

    return result
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    if (e.props.hasSurvey) return next(e)

    const { Box, Button, Text } = $.ui.resolve(e)
    const cycle = async () => {
      if (level === null) level = await readSaved($)
      const at = level === null ? LEVELS.indexOf('medium') : LEVELS.indexOf(level)
      const target = LEVELS[(at + 1) % LEVELS.length] ?? 'medium'
      level = target
      $.ui.invalidate('ui.render')
      await $.command.run({ command: 'effort', args: target })
    }

    return (
      <Box flexDirection="column">
        {goal === undefined ? null : <Text color="suggestion" wrap="truncate">{goal}</Text>}
        {watch === undefined ? null : <Text color="suggestion" wrap="truncate">{watch}</Text>}
        <Button key="effort" plain action={EFFORT_ACTION} label={`effort: ${level ?? '?'} (alt+e)`} onPress={cycle} />
      </Box>
    )
  })
}
