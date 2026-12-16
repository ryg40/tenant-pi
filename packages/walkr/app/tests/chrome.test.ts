// @vitest-environment jsdom
// Behavioral component tests for the Svelte chrome of the Walkr app page: theme storage and sync, workflow filter,
// session switch and stepping, list collapse persistence, option tabs, and pending-request alert retry.
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import ThemeSwitch from '../src/lib/ThemeSwitch.svelte';
import Page from '../src/routes/g/[cap=hex64]/+page.svelte';

const S1 = '20261208T100000Z-111111111111';
const S2 = '20261208T110000Z-222222222222';

const makeSession = (sessionId: string, workflow: string, title: string) => ({
	sessionId,
	workflow,
	title,
	status: 'open',
	isNew: true,
	revision: 1,
	updatedAt: '2026-12-08T11:00:00.000Z',
	createdAt: '2026-12-08T11:00:00.000Z',
	brief: `Brief for ${title}`,
	clarifications: [],
	repo: { name: 'demo-repo', revision: 'abc1234' },
	herdr: { workspace: 'demo-ws' },
	source: null,
	options: [
		{ optionId: 'a', label: 'Option A', format: 'text', content: 'Alpha' },
		{ optionId: 'b', label: 'Option B', format: 'text', content: 'Beta' }
	]
});

afterEach(() => {
	vi.restoreAllMocks();
	document.body.innerHTML = '';
	document.documentElement.dataset.theme = 'torch-light';
	delete document.documentElement.dataset.token;
	delete document.body.dataset.token;
	try {
		localStorage.clear();
	} catch {}
	window.history.replaceState(null, '', '/');
});

describe('ThemeSwitch', () => {
	it('reads the active theme without writing storage, persists changes under human-review:theme and syncs storage events', () => {
		document.documentElement.dataset.theme = 'torch-light';
		const setItemSpy = vi.spyOn(Storage.prototype, 'setItem');
		const changed = vi.fn();
		const target = document.createElement('div');
		document.body.append(target);

		const comp = mount(ThemeSwitch, { target, props: { onchange: changed } });
		flushSync();
		const select = target.querySelector('select') as HTMLSelectElement;
		expect(select.value).toBe('torch-light');
		expect(setItemSpy).not.toHaveBeenCalled();

		select.value = 'lavender-dark';
		select.dispatchEvent(new Event('change', { bubbles: true }));
		flushSync();
		expect(localStorage.getItem('human-review:theme')).toBe('lavender-dark');
		expect(document.documentElement.dataset.theme).toBe('lavender-dark');
		expect(changed).toHaveBeenCalledWith('lavender-dark');

		window.dispatchEvent(new StorageEvent('storage', { key: 'human-review:theme', newValue: 'night' }));
		flushSync();
		expect(select.value).toBe('night');
		expect(document.documentElement.dataset.theme).toBe('night');

		window.dispatchEvent(new StorageEvent('storage', { key: 'other-key', newValue: 'light' }));
		flushSync();
		expect(select.value).toBe('night');

		unmount(comp);
	});
});

async function flushAsync() {
	await new Promise((resolve) => setTimeout(resolve, 0));
	flushSync();
}

describe('Walkr app chrome behaviors', () => {
	it('filters sessions by workflow, switches sessions, steps with Previous and Next, toggles the list and switches option tabs', async () => {
		const s1 = makeSession(S1, 'cfn-options', 'Older CFN session');
		const s2 = makeSession(S2, 'text-revision', 'Newer text session');
		const rows = [
			{ ref: S2, sessionId: S2, type: 'compare', workflow: s2.workflow, title: s2.title, time: s2.createdAt, status: 'open', isNew: true, updatedAt: s2.updatedAt },
			{ ref: S1, sessionId: S1, type: 'compare', workflow: s1.workflow, title: s1.title, time: s1.createdAt, status: 'open', isNew: true, updatedAt: s1.updatedAt }
		];
		const views: Record<string, ReturnType<typeof makeSession>> = { [S1]: s1, [S2]: s2 };

		window.fetch = vi.fn(async (input: RequestInfo | URL) => {
			const url = String(input);
			if (url.endsWith('/history')) return { ok: true, status: 200, json: async () => ({ rows }) } as Response;
			const id = url.match(/\/sessions\/([^/]+)$/)?.[1];
			if (id && views[id]) return { ok: true, status: 200, json: async () => ({ view: views[id] }) } as Response;
			if (url.endsWith('/seen')) return { ok: true, status: 200, json: async () => ({ result: { seenAt: '2026-12-08T11:01:00.000Z' } }) } as Response;
			return { ok: false, status: 404, json: async () => ({ error: { code: 'NOT_FOUND', message: 'missing' } }) } as Response;
		}) as typeof fetch;

		document.documentElement.dataset.token = 'a'.repeat(64);
		document.body.innerHTML =
			'<template id="walkr-sections"></template><template id="walkr-guides"></template><div class="walkr-root"></div>';
		const target = document.querySelector('.walkr-root') as HTMLElement;

		const app = mount(Page, { target });
		await flushAsync();

		// Both sessions wait for an answer. The newest comes first.
		const sessionButtons = () => [...document.querySelectorAll('#sessions li > button')] as HTMLButtonElement[];
		expect(sessionButtons().map((b) => b.dataset.session)).toEqual([S2, S1]);

		// Selecting the newest session updates aria-current, URL hash, and session head.
		sessionButtons()[0].click();
		await flushAsync();
		expect(window.location.hash).toBe(`#${S2}`);
		expect(document.querySelector('#sessions button[aria-current="true"]')?.getAttribute('data-session')).toBe(S2);
		expect(document.getElementById('title')?.textContent).toBe('Newer text session');
		expect((document.getElementById('newer') as HTMLButtonElement).disabled).toBe(true);
		expect((document.getElementById('older') as HTMLButtonElement).disabled).toBe(false);

		// Next steps to S1. Previous steps back to S2.
		(document.getElementById('older') as HTMLButtonElement).click();
		await flushAsync();
		expect(window.location.hash).toBe(`#${S1}`);
		expect(document.getElementById('title')?.textContent).toBe('Older CFN session');
		expect((document.getElementById('older') as HTMLButtonElement).disabled).toBe(true);

		(document.getElementById('newer') as HTMLButtonElement).click();
		await flushAsync();
		expect(window.location.hash).toBe(`#${S2}`);

		// Workflow filter narrows the list and restores on reset.
		const filter = document.getElementById('typeFilter') as HTMLSelectElement;
		filter.value = 'compare:cfn-options';
		filter.dispatchEvent(new Event('change', { bubbles: true }));
		flushSync();
		expect(sessionButtons().map((b) => b.dataset.session)).toEqual([S1]);

		filter.value = '';
		filter.dispatchEvent(new Event('change', { bubbles: true }));
		flushSync();
		expect(sessionButtons().map((b) => b.dataset.session)).toEqual([S2, S1]);

		// Sessions toggle collapses and expands the list and saves preference.
		const toggle = document.getElementById('toggleList') as HTMLButtonElement;
		toggle.click();
		flushSync();
		expect(toggle.getAttribute('aria-expanded')).toBe('false');
		expect(localStorage.getItem('walkr-compare:list')).toBe('closed');
		toggle.click();
		flushSync();
		expect(toggle.getAttribute('aria-expanded')).toBe('true');
		expect(localStorage.getItem('walkr-compare:list')).toBe('open');

		// Switching View to One option shows tabs and clicking a tab activates that option.
		const viewMode = document.getElementById('viewMode') as HTMLSelectElement;
		viewMode.value = 'single';
		viewMode.dispatchEvent(new Event('change', { bubbles: true }));
		flushSync();
		const tabs = [...document.querySelectorAll('#tabs [role="tab"]')] as HTMLButtonElement[];
		expect(tabs.map((t) => t.dataset.tab)).toEqual(['a', 'b']);
		expect(tabs[0].getAttribute('aria-selected')).toBe('true');
		tabs[1].click();
		flushSync();
		expect(tabs[1].getAttribute('aria-selected')).toBe('true');
		expect(document.querySelector('#stage > [data-option="b"]')).not.toBeNull();

		unmount(app);
	});

	it('connects Load more, search and the Archive question to the session list', async () => {
		const id = (n: number) => `20261208T1000${String(n).padStart(2, '0')}Z-${String(n).padStart(12, '0')}`;
		const row = (n: number) => ({ ref: id(n), sessionId: id(n), type: 'compare', workflow: 'cfn-options', title: `Session ${n}.`, time: '2026-12-08T11:00:00.000Z', status: 'open', isNew: false, updatedAt: 'x' });
		const listed = Array.from({ length: 21 }, (_, at) => row(at + 1));
		const posts: string[] = [];
		window.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
			if (init?.method === 'POST') posts.push(String(input));
			return { ok: true, status: 200, json: async () => ({ rows: listed }) } as Response;
		}) as typeof fetch;
		document.body.innerHTML =
			'<template id="walkr-sections"></template><template id="walkr-guides"></template><div class="walkr-root"></div>';
		const app = mount(Page, { target: document.querySelector('.walkr-root') as HTMLElement });
		const rows = () => document.querySelectorAll('#sessions [data-session]');
		const act = (name: string) => document.querySelector(`#sessions [data-act="${name}"]`) as HTMLButtonElement;
		await vi.waitFor(() => expect(rows()).toHaveLength(20));
		(document.getElementById('more') as HTMLButtonElement).click();
		flushSync();
		expect(rows()).toHaveLength(21);

		const search = document.getElementById('search') as HTMLInputElement;
		search.value = 'Session 21.';
		search.dispatchEvent(new Event('input', { bubbles: true }));
		flushSync();
		expect(rows()).toHaveLength(1);
		act('archive').click();
		flushSync();
		expect(document.querySelector('.cmp-row-question')?.textContent).toMatch(/\bagent\b/i);
		expect(posts).toEqual([]);
		act('confirm').click();
		await vi.waitFor(() => expect(posts).toEqual([`/_walkr/compare/api/sessions/${id(21)}/archive`]));
		unmount(app);
	});

	it('shows the alert for a pending request and retries the exact body on click', async () => {
		const s1 = makeSession(S1, 'text-revision', 'Pending session');
		const row = { ref: S1, sessionId: S1, type: 'compare', workflow: s1.workflow, title: s1.title, time: s1.createdAt, status: 'open', isNew: false, updatedAt: s1.updatedAt };
		const pending = { op: 'submit', sessionId: S1, body: { actionId: 'retry-1', pick: 'a', comments: {} } };
		localStorage.setItem('walkr-compare:pending', JSON.stringify(pending));
		window.history.replaceState(null, '', `/#${S1}`);

		const sent: unknown[] = [];
		let currentView: Record<string, unknown> = s1;
		window.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
			const url = String(input);
			if (url.endsWith('/history')) return { ok: true, status: 200, json: async () => ({ rows: [row] }) } as Response;
			if (url.endsWith(`/sessions/${S1}`)) return { ok: true, status: 200, json: async () => ({ view: currentView }) } as Response;
			if (url.endsWith(`/sessions/${S1}/submit`)) {
				sent.push(JSON.parse(String(init?.body)));
				const submitted = { ...s1, status: 'submitted', revision: 2, result: { pick: 'a', comments: {} } };
				currentView = submitted;
				return { ok: true, status: 200, json: async () => ({ view: submitted, result: { outcome: 'submitted' } }) } as Response;
			}
			return { ok: false, status: 404, json: async () => ({ error: { code: 'NOT_FOUND', message: 'missing' } }) } as Response;
		}) as typeof fetch;

		document.documentElement.dataset.token = 'a'.repeat(64);
		document.body.innerHTML =
			'<template id="walkr-sections"></template><template id="walkr-guides"></template><div class="walkr-root"></div>';
		const target = document.querySelector('.walkr-root') as HTMLElement;

		const app = mount(Page, { target });
		await flushAsync();

		const alert = document.getElementById('alert') as HTMLElement;
		const resolve = document.getElementById('resolve') as HTMLButtonElement;
		expect(alert.hidden).toBe(false);
		expect(resolve.hidden).toBe(false);

		resolve.click();
		await flushAsync();
		expect(sent).toEqual([pending.body]);
		expect(alert.hidden).toBe(true);
		expect(localStorage.getItem('walkr-compare:pending')).toBeNull();

		unmount(app);
	});
});
