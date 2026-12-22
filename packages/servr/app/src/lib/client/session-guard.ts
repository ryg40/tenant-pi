const NEUTRAL_TITLE = 'Servr';
let pendingTitle: string | undefined;

// A route can render before the check ends. Keep private text out of the tab, even for that first title write.
export function privateTitle(title: string): string {
	if (!document.documentElement.hidden) return title;
	pendingTitle = title;
	return NEUTRAL_TITLE;
}

// The login of this page: it comes back to the page after the login.
function loginHref(): string {
	return '/login?next=' + encodeURIComponent(location.pathname + location.search);
}

// The time that a session check can take. A later answer counts as none.
export const CHECK_TIMEOUT_MS = 5000;

// Install once per document, not on a navigation inside the app.
export function installSessionGuard(): void {
	let check: AbortController | undefined;
	// The last focused control of a dialog of the page. A hidden control loses the focus, so the notice cannot give it back.
	let last: { dialog: HTMLDialogElement; control: HTMLElement } | undefined;
	// The notice of a failed check: a modal dialog, the only visible part of the hidden page (app.css: .session-check).
	// It holds no text of the page. A modal dialog that was open before Back or Forward makes the rest of the document
	// inert, also while the page is hidden. The notice opens above it, and after a good check that dialog is usable
	// again.
	let notice: { box: HTMLDialogElement; words: HTMLElement; button: HTMLButtonElement } | undefined;

	function showNotice(checking: boolean) {
		if (!notice) {
			const box = document.createElement('dialog');
			box.className = 'session-check';
			box.setAttribute('role', 'alertdialog');
			box.setAttribute('aria-label', 'Session check');
			// Only a good check closes the notice: Escape does not show the hidden page.
			box.addEventListener('cancel', (event) => event.preventDefault());
			box.addEventListener('close', () => {
				if (notice?.box === box) box.showModal();
			});
			const words = document.createElement('p');
			const button = document.createElement('button');
			button.type = 'button';
			button.textContent = 'Try again';
			button.addEventListener('click', () => void restore());
			box.append(words, button);
			document.body.append(box);
			notice = { box, words, button };
		}
		notice.words.textContent = checking ? 'Checking the session…'
			: 'Servr did not confirm the session, so this page stays hidden.';
		notice.button.disabled = checking;
		if (!notice.box.open) notice.box.showModal();
		if (!checking) notice.button.focus({ preventScroll: true });
	}

	// After a good check: the focus goes back into the dialog that is still open. When its last control is gone or
	// disabled, the first control that takes the focus gets it.
	function focusDialog() {
		if (!last?.dialog.open) return;
		const others = last.dialog.querySelectorAll<HTMLElement>('button, input, select, textarea, a[href], summary, [tabindex="0"]');
		for (const control of [last.control, ...others]) {
			control.focus({ preventScroll: true });
			if (document.activeElement === control) return;
		}
	}

	async function restore() {
		document.documentElement.hidden = true;
		if (notice) showNotice(true);
		const request = new AbortController();
		check = request;
		const timer = setTimeout(() => request.abort(), CHECK_TIMEOUT_MS);
		let status = 0;
		try {
			const reply = await fetch('/api/v1/session', {
				method: 'HEAD',
				cache: 'no-store',
				credentials: 'same-origin',
				redirect: 'error',
				signal: request.signal
			});
			status = reply.status;
		} catch {
			// A timeout or a network error does not confirm the session.
		} finally {
			clearTimeout(timer);
		}
		if (check !== request) return; // The browser left this page during the check.
		check = undefined;
		// Only a 401 says that this host has a login and the request has no session. The serve host of tailscale serve
		// can have no /login page, and a lost or slow answer says nothing of the session: keep the page hidden.
		if (status === 401) return location.replace(loginHref());
		if (status < 200 || status > 299) return showNotice(false);
		// A route with a public title may already have set it while hidden.
		if (document.title === NEUTRAL_TITLE && pendingTitle !== undefined) document.title = pendingTitle;
		pendingTitle = undefined;
		// Show the page before the notice closes: the close gives the focus back to the control of an earlier dialog,
		// and a hidden control cannot take it.
		document.documentElement.hidden = false;
		const shown = notice;
		notice = undefined;
		shown?.box.close();
		shown?.box.remove();
		focusDialog();
	}

	window.addEventListener('focusin', (event) => {
		const control = event.target as HTMLElement;
		const dialog = control.closest('dialog');
		if (dialog && dialog === notice?.box) return;
		last = dialog ? { dialog, control } : undefined;
	});

	// A close request (Escape) can close the dialog below the notice too: a browser closes the dialogs that opened with
	// no user action as one group. So Escape closes nothing while the notice is open, and no handler of the hidden page
	// (a clear of the Artifactr selection) gets it.
	window.addEventListener('keydown', (event) => {
		if (event.key !== 'Escape' || !notice?.box.open) return;
		event.preventDefault();
		event.stopImmediatePropagation();
	}, true);
	window.addEventListener('pagehide', () => {
		check?.abort();
		check = undefined;
		// Hide before the browser saves the page in the back/forward cache. Keep a title already on hold.
		if (document.documentElement.hidden) return;
		document.documentElement.hidden = true;
		document.title = privateTitle(document.title);
	});
	window.addEventListener('pageshow', (event) => {
		if (event.persisted) void restore();
	});

	// A history load from the HTTP cache starts with an empty shell. The layout can finish loading before HEAD.
	const navigation = performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming | undefined;
	if (navigation?.type === 'back_forward') void restore();
}
