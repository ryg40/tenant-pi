import type { DrawnList, RowAction, SectionsNav, SessionRowView } from './chrome.ts';

/**
 * The Feedback code of the page, as the Walkr server sends it for the classic page: bootCompare imports it after the
 * first view, so it is not in the bundle of the app.
 */
export const FEEDBACK_MODULE = '/_walkr/compare/feedback.js';

/**
 * The A2UI session-preview renderer, as the Walkr server sends it for the classic page: Current is the default
 * renderer, so the app loads compare-a2ui.js on demand only when the user switches to A2UI.
 */
export const PREVIEW_MODULE = '/_walkr/compare/compare-a2ui.js';

/** True when the Walkr server drew the first view of the page into the fallback page (`<!--walkr-page-->`). */
export function drawnPage(doc: Document): boolean {
	return doc.getElementById('app') !== null;
}

/**
 * Extract the session rows that the Walkr server drew into `#sessions` (`sessionRowsHtml` in src/compare.js), so the
 * Svelte SessionList renders the exact same rows immediately on mount with no empty-list flash.
 */
export function readDrawnRows(doc: Document): SessionRowView[] {
	const list = doc.getElementById('sessions');
	if (!list) return [];
	const rows: SessionRowView[] = [];
	for (const button of list.querySelectorAll('li > button')) {
		const el = button as HTMLButtonElement;
		const session = el.dataset.session;
		if (!session) continue;
		const chipEl = el.querySelector('.cmp-type') as HTMLElement | null;
		rows.push({
			data: {
				session,
				type: el.dataset.type ?? '',
				phase: el.dataset.phase ?? 'closed'
			},
			current: el.getAttribute('aria-current') === 'true',
			phaseLabel: el.querySelector('.cmp-phase')?.textContent ?? '',
			isNew: el.querySelector('.cmp-badge') !== null,
			chip: chipEl?.textContent ?? '',
			workflow: chipEl?.dataset.workflow ?? null,
			round: el.querySelector('.cmp-round')?.textContent ?? '',
			title: el.querySelector('.cmp-row-title')?.textContent ?? '',
			origin: el.querySelector('.cmp-row-origin')?.textContent ?? '',
			meta: el.querySelector('.cmp-row-meta')?.textContent ?? '',
			label: el.getAttribute('aria-label') ?? '',
			question: '',
			actions: [...(el.parentElement?.querySelectorAll<HTMLElement>('button[data-act]') ?? [])].map((one) => ({
				act: one.dataset.act as RowAction['act'],
				label: one.textContent ?? '',
				name: one.getAttribute('aria-label') ?? ''
			}))
		});
	}
	return rows;
}

/** The list before the server or the page code gave any row. */
export const EMPTY_LIST: DrawnList = { rows: [], rowCount: '', canMore: false };

/** The drawn rows with the line below them and the Load more button. */
function readDrawnList(doc: Document): DrawnList {
	const more = doc.getElementById('more');
	return {
		rows: readDrawnRows(doc),
		rowCount: doc.getElementById('rowCount')?.textContent ?? '',
		canMore: more !== null && !more.hidden
	};
}

/**
 * Read the optional Servr section navigation that the server placed in `<template id="walkr-sections">`.
 * Returns null on Walkr's own port where no section links are present.
 */
export function readSections(doc: Document): SectionsNav | null {
	const slot = doc.getElementById('walkr-sections');
	if (!slot || slot.tagName !== 'TEMPLATE') return null;
	const nav = (slot as HTMLTemplateElement).content.querySelector('nav.app-nav');
	if (!nav) return null;
	const groups = [...nav.querySelectorAll('.nav-group')].map((group) => ({
		label: group.getAttribute('aria-label') ?? group.querySelector('.nav-label')?.textContent ?? '',
		links: [...group.querySelectorAll('a')].map((a) => ({
			href: a.getAttribute('href') ?? '',
			label: a.textContent ?? '',
			current: a.getAttribute('aria-current') === 'page'
		}))
	}));
	const logoutNode = nav.querySelector('a.logout');
	const logout = logoutNode
		? { href: logoutNode.getAttribute('href') ?? '/logout', label: logoutNode.textContent ?? 'Log out' }
		: null;
	return { label: nav.getAttribute('aria-label') ?? 'Sections', groups, logout };
}

/**
 * Take over the server-drawn first view synchronously during mount: read the drawn rows and sections, then remove the
 * server-drawn DOM nodes so Svelte inserts its own components in the same turn with no duplicate IDs and no flash.
 */
export function takeOverDrawnPage(doc: Document): { drawn: boolean; list: DrawnList; sections: SectionsNav | null } {
	const sections = readSections(doc);
	const drawn = drawnPage(doc);
	if (!drawn) return { drawn: false, list: EMPTY_LIST, sections };
	const list = readDrawnList(doc);
	doc.getElementById('app')?.remove();
	doc.getElementById('pickrPop')?.remove();
	for (const guide of doc.querySelectorAll('.walkr-root > template[data-guide]')) guide.remove();
	return { drawn: true, list, sections };
}

/** Clone the content of a server-filled `<template id={slotId}>` into `host`. */
export function mountSlot(doc: Document, slotId: string, host: HTMLElement): { destroy(): void } {
	const slot = doc.getElementById(slotId);
	if (slot?.tagName === 'TEMPLATE') {
		host.replaceChildren((slot as HTMLTemplateElement).content.cloneNode(true));
	}
	return {
		destroy() {
			host.replaceChildren();
		}
	};
}
