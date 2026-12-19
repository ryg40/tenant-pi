import fs from 'node:fs';
import path from 'node:path';
import { randomUUID } from 'node:crypto';
import { execFile, execFileSync } from 'node:child_process';
import { parseArgs, promisify } from 'node:util';
import { fileURLToPath } from 'node:url';
import { setTimeout as pause } from 'node:timers/promises';

const { values: args } = parseArgs({ options: {
  ...Object.fromEntries(['session-dir', 'input', 'base-input', 'templates', 'action-id', 'answers',
    'poll-timeout', 'after-revision', 'pid-file', 'stop'].map(name => [name, { type: 'string' }])),
  here: { type: 'boolean' },
} });
const read = file => fs.readFileSync(file, 'utf8');
const json = file => JSON.parse(read(file));
const encode = value => JSON.stringify(value, null, 2) + '\n';
function atomic(file, content) {
  const tmp = `${file}.${randomUUID()}.tmp`;
  fs.writeFileSync(tmp, content, { flag: 'wx', mode: 0o600 });
  fs.renameSync(tmp, file);
}

// A unique process title is visible to ps on both Linux and macOS. A reused PID does not match.
function matches({ pid, marker }) {
  if (!Number.isSafeInteger(pid) || pid <= 1 || !/^planning-wait\.js:[\da-f-]{36}$/.test(marker)) return false;
  try {
    return execFileSync('ps', ['-ww', '-p', String(pid), '-o', 'args='], { encoding: 'utf8' }).trim() === marker;
  } catch (error) { if (error.status === 1) return false; throw error; }
}
async function stop(file) {
  if (!fs.existsSync(file)) return;
  const saved = read(file);
  const identity = JSON.parse(saved);
  if (matches(identity)) {
    try { process.kill(identity.pid, 'SIGTERM'); } catch (e) { if (e.code !== 'ESRCH') throw e; }
    for (let i = 0; i < 60 && matches(identity); i++) await pause(50);
    if (matches(identity)) throw new Error('The previous waiter did not stop.');
  }
  if (fs.existsSync(file) && read(file) === saved) fs.unlinkSync(file);
}

const cli = fileURLToPath(new URL('./walkr-feedback.js', import.meta.url));
const exec = promisify(execFile);
let child;
async function feedback(command, ...words) {
  for (;;) {
    const work = exec(process.execPath, [cli, ...(args.here ? ['--here'] : []), command, ...words], { maxBuffer: 8 << 20 });
    child = work.child;
    try { return JSON.parse((await work).stdout); }
    catch (error) {
      if (error.code === 3) { await pause(500); continue; }
      if (command === 'patch' && /\bFeedback INVALID_TRANSITION\./.test(error.stderr)) return;
      throw error;
    } finally { child = undefined; }
  }
}

const escaped = text => text.replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
// Removing a comment can join two fragments into another comment: repeat until no comment is left.
function withoutComments(text) {
  let previous;
  do { previous = text; text = text.replace(/<!--[\s\S]*?-->/g, ''); } while (text !== previous);
  return text;
}
function rich(option) {
  const { optionId, sketch } = option;
  let result;
  if (sketch) {
    if (!['flow', 'stack', 'split'].includes(sketch.pattern)) throw new Error('Unknown sketch pattern.');
    const fields = { ...option, option, parts: sketch.parts };
    const fill = (template, transform) => template.replace(/{{(?:(\w+)\.(\w+)}})?/g, (_, group, key) => {
      if (!group) throw new Error('Unfilled option placeholder.');
      const value = fields[group]?.[key];
      if (typeof value !== 'string') throw new Error(`Missing ${group}.${key}`);
      return transform(value);
    });
    let html = withoutComments(read(path.join(args.templates, 'overview.html')));
    html = html.replace(/(<div class="sketch (flow|stack|split)">)(?:<div class="part(?: hi)?">{{part}}<\/div>)+<\/div>/g,
      (_, start, pattern) => pattern !== sketch.pattern ? '' : start + sketch.parts.map((_, i) =>
        `<div class="part${i + 1 === sketch.highlight ? ' hi' : ''}">{{parts.${i}}}</div>`).join('') + '</div>');
    if (optionId !== 'opt-1') html = html.replace('<span class="tag">Recommended</span>', '');
    result = { optionId, explanation: fill(read(path.join(args.templates, 'explanation.txt')).trim(), s => s),
      overview: { format: 'html', content: fill(html, escaped) } };
  } else if (typeof option.details === 'string') {
    result = { optionId, explanation: option.details, overview: { format: 'text', content: option.details } };
  } else throw new Error(`Missing sketch for ${optionId}`);
  return result;
}

async function wait(dir) {
  const { sessionId, url } = json(path.join(dir, 'session.json'));
  const items = new Map();
  for (const file of [args['base-input'], args.input].filter(Boolean)) {
    const input = json(file);
    for (const item of input.questions ?? [input.choice]) items.set(item.itemId, item);
  }
  if (!args.input || !args.templates || !args['action-id']) throw new Error('Supply --input, --templates and --action-id.');
  const answers = args.answers ?? 'answers.json';
  if (!/^answers(?:-rev-\d+)?\.json$/.test(answers)) throw new Error('Invalid answers filename.');
  let k = fs.readdirSync(dir).reduce((max, name) => Math.max(max, Number(/^patch-(\d+)\.json$/.exec(name)?.[1] ?? 0)), 0);
  let cursor = args['after-revision'] ?? '0';
  for (;;) {
    const reply = await feedback('wait', sessionId, '--timeout', args['poll-timeout'] ?? '240', '--after-revision', String(cursor));
    if (reply.status === 'expand') {
      for (const { itemId, optionIds } of reply.expand) {
        const options = optionIds.map(id => rich(items.get(itemId).options.find(o => o.optionId === id)));
        const file = path.join(dir, `patch-${++k}.json`);
        atomic(file, encode({ actionId: `${args['action-id']}-p${k}`, itemId, options }));
        await feedback('patch', sessionId, file);
      }
    } else if (reply.status === 'ready' && reply.sessionStatus === 'partial') cursor = reply.lastResponseRevision ?? reply.revision;
    else if (reply.status === 'ready' && reply.sessionStatus === 'submitted') {
      atomic(path.join(dir, answers), encode({ ...reply, sessionId, url }));
      return;
    } else if (reply.status !== 'timeout') throw new Error(`Unexpected Feedback status: ${reply.status}/${reply.sessionStatus}`);
  }
}

if (args.stop) await stop(args.stop);
else {
  const dir = path.resolve(args['session-dir']);
  const file = args['pid-file'] ?? path.join(dir, 'wait.pid');
  const marker = `planning-wait.js:${randomUUID()}`;
  const record = encode({ pid: process.pid, marker });
  let owned = false;
  function cleanup() {
    if (owned && fs.existsSync(file) && read(file) === record) fs.unlinkSync(file);
  }
  try {
    await stop(file);
    process.title = marker;
    process.on('exit', cleanup);
    for (const signal of ['SIGTERM', 'SIGINT']) process.on(signal, () => { child?.kill(); process.exit(0); });
    fs.writeFileSync(file, record, { flag: 'wx', mode: 0o600 });
    owned = true;
    fs.rmSync(path.join(dir, 'error.txt'), { force: true });
    await wait(dir);
  } catch (error) {
    atomic(path.join(dir, 'error.txt'), error.message + '\n');
    process.exitCode = 1;
  } finally { cleanup(); owned = false; }
}
