// @vitest-environment jsdom
// The app route: mounts the Svelte chrome and workspace wrapper, takes over a server-drawn first view with no
// duplicate IDs and no empty-list flash, starts the page code once and closes it when the route goes away.
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';

const page = vi.hoisted(() => ({ close: vi.fn(), seenApp: false, bootCompare: vi.fn() }));
vi.mock('../../src/compare.js', () => ({
	bootCompare: page.bootCompare.mockImplementation(() => {
		page.seenApp = document.getElementById('app') !== null;
		return { ready: Promise.resolve(), load: async () => {}, close: page.close };
	})
}));

import classic from '../../src/compare.html?raw';
import Page from '../src/routes/g/[cap=hex64]/+page.svelte';

afterEach(() => {
	page.bootCompare.mockClear();
	page.close.mockClear();
	page.seenApp = false;
	document.body.innerHTML = '';
});

describe('the app route', () => {
	it('mounts the chrome and workspace IDs, calls bootCompare once with onChrome and calls close on destroy', () => {
		document.body.innerHTML =
			'<template id="walkr-foot"><svg class="walkr-foot"></svg></template>' +
			'<template id="walkr-sections"><nav class="app-nav" aria-label="Sections"><span class="nav-group" role="group" aria-label="Live"><span class="nav-label" aria-hidden="true">Live</span><a href="/walkr" aria-current="page">Walkr</a></span><a class="logout" href="/logout">Log out</a></nav></template>' +
			'<template id="walkr-guides"><template data-guide="compare"><p>guide</p></template></template>' +
			'<div class="walkr-root"></div>';
		const target = document.querySelector('.walkr-root') as HTMLElement;

		const app = mount(Page, { target });
		flushSync();
		for (const [, id] of classic.matchAll(/\sid="([^"]+)"/g)) {
			expect(document.querySelectorAll(`[id="${id}"]`).length, id).toBe(1);
		}
		expect(target.querySelectorAll('template[data-guide="compare"]').length).toBe(1);
		expect(target.querySelector('script')).toBeNull();
		expect(page.bootCompare).toHaveBeenCalledTimes(1);
		expect(page.bootCompare.mock.calls[0][1].onChrome).toBeTypeOf('function');
		expect(page.seenApp).toBe(true);
		expect(page.close).not.toHaveBeenCalled();

		unmount(app);
		expect(page.close).toHaveBeenCalledTimes(1);
		expect(page.bootCompare).toHaveBeenCalledTimes(1);
	});

	it('takes over a server-drawn first view with no duplicate IDs and keeps its drawn session rows', async () => {
		const drawnRow =
			'<li><button type="button" data-session="20261208T100000Z-abcdef012345" data-type="compare" data-phase="waiting" aria-label="Waiting for you. Compare: Drawn session. Waiting for your pick.">' +
			'<span class="cmp-row-top"><span class="cmp-phase">Waiting for you</span><span class="cmp-type" data-type="compare" data-workflow="cfn-options">Compare · cfn-options</span></span>' +
			'<span class="cmp-row-title">Drawn session</span>' +
			'<span class="cmp-row-meta">2026-12-08 10:00 · Waiting for your pick</span>' +
			'</button></li>';
		document.body.innerHTML =
			'<template id="walkr-sections"></template>' +
			'<template id="walkr-guides"><template data-guide="compare"><p>guide</p></template></template>' +
			`<div class="walkr-root"><div class="cmp-app" id="app"><ol id="sessions">${drawnRow}</ol></div><template data-guide="compare"><p>guide</p></template><div class="cmp-pickr-pop" id="pickrPop" hidden></div></div>`;
		const target = document.querySelector('.walkr-root') as HTMLElement;

		const app = mount(Page, { target });
		flushSync();
		// Before the macrotask yield, the server-drawn view remains intact with no duplicate #app.
		expect(document.querySelectorAll('#app').length).toBe(1);
		expect(document.querySelector('#sessions button[data-session="20261208T100000Z-abcdef012345"]')).not.toBeNull();

		await new Promise((resolve) => setTimeout(resolve, 0));
		flushSync();

		for (const [, id] of classic.matchAll(/\sid="([^"]+)"/g)) {
			expect(document.querySelectorAll(`[id="${id}"]`).length, id).toBe(1);
		}
		const button = document.querySelector('#sessions button[data-session="20261208T100000Z-abcdef012345"]');
		expect(button).not.toBeNull();
		expect(document.getElementById('empty')?.hidden).toBe(true);
		expect(page.bootCompare).toHaveBeenCalledTimes(1);

		unmount(app);
	});
});
