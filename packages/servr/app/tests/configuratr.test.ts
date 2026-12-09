// The Configuratr app page: the review and save flow with a fake fetch, and the Markdown of an explanation with the
// renderer files of the server.
import { createRequire } from 'node:module';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { describe, expect, it } from 'vitest';
import { confirmSave, reviewChange, type ChangeBody } from '../src/lib/client/configuratr.ts';
import { markdownRenderer, type MarkdownRenderer } from '../src/lib/configuratr/markdown.ts';

type Sent = { url: string; body: unknown };

// A fake fetch: each call takes the next answer and records the URL and the JSON body of the request.
function fakeFetch(answers: Array<{ status: number; body: unknown } | Error>) {
	const sent: Sent[] = [];
	const fetchImpl: typeof fetch = async (input, init) => {
		sent.push({ url: String(input), body: init?.body ? JSON.parse(String(init.body)) : undefined });
		const next = answers.shift();
		if (!next) throw new Error('no answer left');
		if (next instanceof Error) throw next;
		return new Response(JSON.stringify(next.body), {
			status: next.status,
			headers: { 'content-type': 'application/json' }
		});
	};
	return { sent, options: { fetchImpl, delays: [] } };
}

const BODY: ChangeBody = { file: 'claude', key: 'theme', value: 'light' };
const PREVIEW = {
	file: 'claude',
	path: '~/.claude/settings.json',
	changed: true,
	diff: [
		['-', 'theme: "dark"'],
		['+', 'theme: "light"']
	],
	version: 'v'.repeat(64)
};

describe('Configuratr review and save', () => {
	it('sends the version token of the preview unchanged with the body of the form to the save', async () => {
		const { sent, options } = fakeFetch([
			{ status: 200, body: PREVIEW },
			{ status: 200, body: { ...PREVIEW, version: undefined, backup: '~/.claude/settings.json.bak-1' } }
		]);
		const view = await reviewChange(BODY, options);
		expect(view.pending).toEqual({ action: 'save', body: { ...BODY, version: PREVIEW.version } });
		const saved = await confirmSave(view.pending!, options);
		expect(sent.map((one) => one.url)).toEqual(['/api/configuratr/preview', '/api/configuratr/save']);
		expect(sent[0].body).toEqual(BODY);
		expect(sent[1].body).toEqual({ ...BODY, version: PREVIEW.version });
		expect(saved.ok).toBe(true);
		if (saved.ok) expect(saved.view.pending).toBeNull();
	});

	it('shows the message of a refusal because the file changed, keeps the form value and shows no Saved', async () => {
		const message = 'The file changed after the preview. Nothing changed; load the page again.';
		const { sent, options } = fakeFetch([
			{ status: 200, body: PREVIEW },
			{ status: 409, body: { error: { code: 'CONFLICT', message } } }
		]);
		const view = await reviewChange(BODY, options);
		const pending = structuredClone(view.pending!);
		const saved = await confirmSave(view.pending!, options);
		expect(saved).toEqual({ ok: false, note: message });
		// The save that Save sends again is the same: the field keeps the value of the form.
		expect(view.pending).toEqual(pending);
		expect(sent).toHaveLength(2);
	});

	it('shows no Saved after a save that failed on the way', async () => {
		const { sent, options } = fakeFetch([{ status: 200, body: PREVIEW }, new TypeError('network down')]);
		const view = await reviewChange(BODY, options);
		const saved = await confirmSave(view.pending!, options);
		expect(saved.ok).toBe(false);
		if (!saved.ok) expect(saved.note).not.toMatch(/^Saved/);
		// One request for the save: a write runs once, with no retry.
		expect(sent).toHaveLength(2);
	});

	it('offers no save when the value is already in the file', async () => {
		const { options } = fakeFetch([{ status: 200, body: { ...PREVIEW, changed: false, diff: [] } }]);
		const view = await reviewChange(BODY, options);
		expect(view.pending).toBeNull();
	});
});

describe('Configuratr explanation Markdown', () => {
	// The renderer files of the server, as the page loads them from /static/.
	const web = fileURLToPath(new URL('../../server/web/', import.meta.url));
	const load = async () => ({
		render: ((await import(pathToFileURL(`${web}chat-markdown.js`).href)) as { markdownHtml: MarkdownRenderer }).markdownHtml,
		marked: createRequire(web)('./vendor/marked.umd.js') as unknown
	});

	it('escapes a raw script element and an image with an onerror handler', async () => {
		const render = markdownRenderer(load);
		const html = await render(
			'Text\n\n<script>globalThis.hit = 1</script>\n\nInline <img src="x" onerror="globalThis.hit = 2"> end\n\n' +
				'[bad](javascript:globalThis.hit=3) and ![pic](x)'
		);
		expect(html).not.toBeNull();
		expect(html).not.toMatch(/<script|<img|href="javascript/i);
		expect(html).toContain('&lt;script&gt;');
		expect(html).toContain('&lt;img');
	});

	it('loads the renderer once and again after a failed load', async () => {
		let calls = 0;
		const render = markdownRenderer(async () => {
			calls += 1;
			if (calls === 1) throw new Error('not loaded');
			return load();
		});
		await expect(render('a')).rejects.toThrow('not loaded');
		await render('b');
		await render('c');
		expect(calls).toBe(2);
	});
});
