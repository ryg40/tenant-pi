import './no-outer-config.js';
import test from './posix-only-mode.js';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { fileURLToPath } from 'node:url';
import { setTimeout as pause } from 'node:timers/promises';
import { request, useScratchDir } from './server-fixtures.js';
import { tmpRoot } from './tmp-root.js';

const run = promisify(execFile);
const local = relative => fileURLToPath(new URL(relative, import.meta.url));
const waiter = local('../src/planning-wait.js');
const cli = local('../src/walkr-feedback.js');
const templates = local('../skills/walkr-grill-me/templates/');
const read = async file => JSON.parse(await fs.readFile(file, 'utf8'));
async function until(check) {
  const deadline = Date.now() + 10000;
  do { if (await check()) return; await pause(30); } while (Date.now() < deadline);
  assert.fail('Timed out waiting for ' + check);
}

async function setup(t, ids) {
  const dir = await fs.mkdtemp(path.join(tmpRoot, 'planning-wait-'));
  const stateDir = path.join(dir, 'state');
  await fs.mkdir(stateDir, { mode: 0o700 });
  const scratch = useScratchDir(t, dir, { stateDir });
  const env = { ...process.env, HUMAN_REVIEW_STATE_DIR: stateDir, HUMAN_REVIEW_COMPARE_ROOT: path.join(dir, 'compare'),
    HUMAN_REVIEW_FEEDBACK_ROOT: path.join(dir, 'feedback'), HUMAN_REVIEW_IDLE_MS: '0' };
  delete env.HUMAN_REVIEW_HOSTED;
  delete env.WALKR_SHEPRD_CONNECT;
  const file = name => path.join(dir, name);
  const save = async (name, obj) => { await fs.writeFile(file(name), JSON.stringify(obj)); return file(name); };
  const get = name => read(file(name));
  const feedback = async (...args) => JSON.parse((await run(process.execPath, [cli, '--here', ...args], { env, timeout: 10000 })).stdout);
  const opts = ['opt-1', 'opt-2'].map(optionId => ({ optionId, label: 'A & B', summary: 'Compare choices',
    facts: { what: 'Make a choice', why: 'Keeps choices separate', cost: 'Small', risk: 'Small', undo: 'Easy' },
    chips: { cost: 'low', risk: 'low', undo: 'easy' }, sketch: { pattern: 'stack', parts: ['A', '<B&>'], highlight: 2, caption: 'Order' } }));
  const input = { questions: ids.map(itemId => ({ itemId, options: opts })) };
  await save('input.json', input);
  const template = await read(path.join(templates, 'request.json'));
  const { kind, actions, recommended } = template.items[1];
  const items = ids.map(itemId => ({ itemId, title: itemId, kind, actions, recommended, prompt: 'Choose one',
    options: opts.map(({ optionId, label, summary }, i) => ({ optionId, label, summary, ...(i ? { expandable: true } :
      { explanation: 'First choice', overview: { format: 'text', content: 'First' } }) })) }));
  const session = await feedback('create', await save('request.json', { actionId: 'planning', workflow: template.workflow,
    title: 'Planning', brief: 'Choose options', layout: template.layout, items }));
  await save('session.json', session);
  const { port } = await scratch.captureServerPid();
  const page = await request(port, new URL(session.url).pathname);
  const token = page.text.match(/data-token="([a-f0-9]{64})"/)[1];
  const post = async (route, body) => {
    const result = await request(port, `/_walkr/feedback/api/sessions/${session.sessionId}/${route}`, { token, method: 'POST', body });
    assert.equal(result.status, 200, result.text);
  };
  const start = (source = 'input.json', ...extra) => {
    const job = run(process.execPath, [waiter, '--here', '--session-dir', dir, '--input', file(source), '--templates', templates,
      '--action-id', 'planning', '--poll-timeout', '1', ...extra], { env, timeout: 20000 });
    job.catch(() => {});
    scratch.addCleanup(async () => { job.child.kill(); await job.catch(() => {}); });
    return job;
  };
  const view = () => feedback('view', session.sessionId);
  const expand = async (itemId, number) => {
    await post('expand', { actionId: `expand-${number}`, itemId, optionIds: ['opt-2'] });
    await until(async () => (await view()).items.find(i => i.itemId === itemId).options[1].expanded);
    const patch = await get(`patch-${number}.json`);
    assert.equal(patch.actionId, `planning-p${number}`);
    return patch.options[0].overview.content;
  };
  const respond = (itemId, round, decision = 'submit', comment) => post('respond', {
    actionId: `reply-${itemId}-${round}`, responses: [{ itemId, round, decision, pick: 'opt-2', comment }],
  });
  return { start, post, file, get, save, view, expand, respond, feedback, session, items, input };
}

test('Expand renders the selected sketch; partial receipt does not end the waiter', async t => {
  const f = await setup(t, ['q-first', 'q-next']);
  const job = f.start();
  const html = await f.expand('q-first', 1);
  assert.match(html, /<div class="sketch stack"><div class="part">A<\/div><div class="part hi">&lt;B&amp;&gt;<\/div>/);
  assert.doesNotMatch(html, /<!--|{{|class="sketch (?:flow|split)"|class="tag"/);
  await f.respond('q-first', 1);
  await until(async () => { const v = await f.view(); return v.status === 'partial' && v.receivedRevision >= v.lastResponseRevision; });
  assert.equal(job.child.exitCode, null);
  await assert.rejects(fs.access(f.file('answers.json')), { code: 'ENOENT' });
  await f.respond('q-next', 1);
  await job;
  const answers = await f.get('answers.json');
  assert.equal(answers.url, f.session.url);
  assert.equal(answers.sessionId, f.session.sessionId);
  assert.deepEqual(answers.responses.map(r => [r.itemId, r.pick]), [['q-first', 'opt-2'], ['q-next', 'opt-2']]);
  await assert.rejects(fs.access(f.file('wait.pid')), { code: 'ENOENT' });
});

test('Expand removes the comment that a nested comment of the template leaves after one pass', async t => {
  const f = await setup(t, ['q-first']);
  const custom = f.file('templates');
  await fs.cp(templates, custom, { recursive: true });
  const overview = path.join(custom, 'overview.html');
  await fs.writeFile(overview, (await fs.readFile(overview, 'utf8')).replace('</body>', '<!<!-- a -->-- b --></body>'));
  f.start('input.json', '--templates', custom);
  assert.doesNotMatch(await f.expand('q-first', 1), /<!--/);
});

test('another-round preserves the comment, expands revised content with patch-2, submits and saves the outcome', async t => {
  const f = await setup(t, ['q-change']);
  const first = f.start();
  await f.expand('q-change', 1);
  await f.respond('q-change', 1, 'another-round', 'Show the reverse order');
  await first;
  const prior = await f.get('answers.json');
  assert.equal(prior.responses[0].decision, 'another-round');
  assert.equal(prior.responses[0].comment, 'Show the reverse order');
  const { itemId, recommended, options } = f.items[0];
  const round = await f.save('round.json', { actionId: 'planning-v1', items: [{ itemId, recommended, options, prompt: 'Reverse the order?' }] });
  const reopened = await f.feedback('round', f.session.sessionId, round);
  assert.ok(reopened.revision > prior.lastResponseRevision);
  f.input.questions[0].options[1].sketch.caption = 'Revised {{REPOSITORY}}';
  f.input.questions[0].options[1].sketch.parts = ['{{option.label}}'];
  await f.save('revision.json', f.input);
  const second = f.start('revision.json', '--base-input', f.file('input.json'), '--after-revision', String(prior.lastResponseRevision),
    '--answers', 'answers-rev-1.json');
  const html = await f.expand(itemId, 2);
  assert.match(html, />Revised {{REPOSITORY}}</);
  assert.match(html, />{{option\.label}}</);
  await f.respond(itemId, 2);
  await second;
  const [answer] = (await f.get('answers-rev-1.json')).responses;
  assert.deepEqual([answer.round, answer.pick, answer.decision], [2, 'opt-2', 'submit']);
  await f.feedback('outcome', f.session.sessionId, await f.save('outcome.json', { actionId: 'planning-out', summary: 'Revised order accepted' }));
});

test('a waiter keeps on for an archived session, and ends with a clear error when the owner deletes it', async t => {
  const f = await setup(t, ['q-gone']);
  const job = f.start();
  await f.expand('q-gone', 1);
  await f.post('archive', {});
  assert.equal(job.child.exitCode, null);
  await f.post('delete', {});
  await assert.rejects(job, { code: 1 });
  assert.match(await fs.readFile(f.file('error.txt'), 'utf8'), /\bNOT_FOUND\b/);
  await assert.rejects(fs.access(f.file('answers.json')), { code: 'ENOENT' });
  await assert.rejects(fs.access(f.file('wait.pid')), { code: 'ENOENT' });
  assert.deepEqual([await fs.readdir(f.file('feedback/sessions')), await fs.readdir(f.file('feedback/archive'))], [[], []]);
});

test('stop ends the background waiter; a missing input writes an error', async t => {
  const f = await setup(t, ['q-stop']);
  const job = f.start();
  await until(async () => (await f.get('wait.pid').catch(() => null))?.pid === job.child.pid);
  const previous = await f.get('wait.pid');
  const replacement = f.start();
  await job;
  await until(async () => (await f.get('wait.pid').catch(() => null))?.pid === replacement.child.pid);
  const current = await f.get('wait.pid');
  await f.save('wait.pid', { pid: current.pid, marker: previous.marker });
  await run(process.execPath, [waiter, '--stop', f.file('wait.pid')]);
  await assert.rejects(fs.access(f.file('wait.pid')), { code: 'ENOENT' });
  process.kill(current.pid, 0); // The live process does not own the mismatched record.
  await f.save('wait.pid', current);
  await run(process.execPath, [waiter, '--stop', f.file('wait.pid')]);
  await replacement;
  await assert.rejects(fs.access(f.file('wait.pid')), { code: 'ENOENT' });
  await assert.rejects(f.start('missing.json'));
  assert.match(await fs.readFile(f.file('error.txt'), 'utf8'), /missing\.json/);
  await assert.rejects(fs.access(f.file('wait.pid')), { code: 'ENOENT' });
});
