<script lang="ts">
	// The Walkr app page: Svelte components own the page chrome (band, bar, filters, theme picker, session list,
	// session head and state line, alert, tabs) and wrap the plain-JavaScript stage, Pickr, A2UI decision panel and
	// Feedback board behind their fixed DOM IDs.
	// When the Walkr server drew the first view into <!--walkr-page-->, takeover waits one macrotask after bundle
	// evaluation (keeping each task under 50 ms on slow CPUs), then reads the drawn rows, removes the static copy and
	// mounts the Svelte tree synchronously with flushSync so takeover happens in one frame with no flash.
	import { flushSync, onMount } from 'svelte';
	import '../../../../../src/a2ui.css';
	import '../../../../../src/compare.css';
	import '../../../app.css';
	import { bootCompare } from '../../../../../src/compare.js';
	import AlertBanner from '../../../lib/AlertBanner.svelte';
	import CompareBar from '../../../lib/CompareBar.svelte';
	import SessionHead from '../../../lib/SessionHead.svelte';
	import SessionList from '../../../lib/SessionList.svelte';
	import WorkspaceHost from '../../../lib/WorkspaceHost.svelte';
	import { initialChromeState, type ChromeActions, type ChromeState, type SectionsNav, type SessionRowView } from '../../../lib/chrome.ts';
	import { copyToken, firstReadFetch } from '../../../lib/first-read.ts';
	import { FEEDBACK_MODULE, PREVIEW_MODULE, drawnPage, mountSlot, takeOverDrawnPage } from '../../../lib/page.ts';

	const hasDrawn = drawnPage(document);
	const initial = hasDrawn ? { drawn: true, rows: [] as SessionRowView[], sections: null as SectionsNav | null } : takeOverDrawnPage(document);
	let ready = $state(!hasDrawn);
	let sections = $state<SectionsNav | null>(initial.sections);
	let chrome = $state<ChromeState>(initialChromeState(window, initial.rows));
	let actions = $state<ChromeActions | null>(null);
	let queuedSelect: string | null = null;
	const guides = (node: HTMLElement) => mountSlot(document, 'walkr-guides', node);

	onMount(() => {
		copyToken(document);
		let page: { ready: Promise<void>; load: () => Promise<void>; actions?: ChromeActions; close: () => void } | null = null;
		let timer: number | undefined;
		let drawnRows = initial.rows;
		const onEarlyClick = (event: Event) => {
			const id = (event.target as Element | null)?.closest?.<HTMLElement>('#sessions button[data-session]')?.dataset.session;
			if (id) queuedSelect = id;
		};
		const start = () => {
			if (hasDrawn) {
				document.removeEventListener('click', onEarlyClick, true);
				const taken = takeOverDrawnPage(document);
				drawnRows = taken.rows;
				sections = taken.sections;
				chrome = initialChromeState(window, drawnRows);
				ready = true;
				flushSync();
			}
			page = bootCompare(window, {
				fetch: firstReadFetch(window, hasDrawn),
				feedbackModule: FEEDBACK_MODULE,
				previewModule: PREVIEW_MODULE,
				onChrome(next: ChromeState) {
					chrome = !next.loaded && drawnRows.length > 0 ? { ...next, rows: drawnRows } : next;
				}
			}) as { ready: Promise<void>; load: () => Promise<void>; actions?: ChromeActions; close: () => void };
			actions = page.actions ?? null;
			if (queuedSelect) {
				const pendingId = queuedSelect;
				queuedSelect = null;
				actions?.select(pendingId);
			}
		};
		if (hasDrawn) {
			document.addEventListener('click', onEarlyClick, true);
			timer = window.setTimeout(start, 0);
		} else {
			start();
		}
		return () => {
			document.removeEventListener('click', onEarlyClick, true);
			if (timer !== undefined) window.clearTimeout(timer);
			page?.close();
		};
	});
</script>

{#if ready}
	<div class="cmp-app" id="app" class:is-list-closed={!chrome.listOpen} data-mode={chrome.mode}>
		<CompareBar {chrome} {sections} {actions} />
		<SessionList rows={chrome.rows} onSelect={(id) => (actions ? actions.select(id) : (queuedSelect = id))} />
		<main class="cmp-main">
			<SessionHead head={chrome.head} />
			<AlertBanner alert={chrome.alert} onRetry={() => actions?.retryPending()} />
			<WorkspaceHost tabs={chrome.tabs} onSelectTab={(at) => actions?.selectTab(at)} />
		</main>
	</div>
	<div class="walkr-root" use:guides></div>
	<div class="cmp-pickr-pop" id="pickrPop" role="dialog" aria-label="Pickr mark" hidden>
		<div class="cmp-pickr-pop-path" id="pickrPopPath"></div>
		<textarea id="pickrPopText" rows="3" maxlength="8000" placeholder="Comment on this part" aria-label="Comment on this part"></textarea>
		<div class="cmp-pickr-pop-row">
			<button type="button" class="btn-ghost" id="pickrPopDel">Remove</button>
			<span class="cmp-pickr-spacer"></span>
			<button type="button" class="btn-ghost" id="pickrPopCancel">Cancel</button>
			<button type="button" class="btn-primary" id="pickrPopSave">Save mark</button>
		</div>
		<div class="cmp-pickr-keys">Ctrl+Enter saves. Esc cancels.</div>
	</div>
{/if}
