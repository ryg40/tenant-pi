import { afterEach, describe, expect, it, vi } from 'vitest';
import { CHECK_TIMEOUT_MS, installSessionGuard, privateTitle } from '../src/lib/client/session-guard.ts';

afterEach(() => {
	vi.useRealTimers();
	vi.unstubAllGlobals();
});

// The few element methods of the notice. A dialog opens only as a modal: above a dialog of the page.
type Node = {
	tag: string;
	role: string | undefined;
	children: Node[];
	disabled: boolean;
	open: boolean;
	removed: boolean;
	append: (...items: Node[]) => void;
	click: () => void;
};

const IMPLICIT_ROLES: Record<string, string> = { button: 'button', dialog: 'dialog' };

function element(tag: string): Node {
	const clicks: (() => void)[] = [];
	return {
		tag, role: IMPLICIT_ROLES[tag], children: [], disabled: false, open: false, removed: false,
		append(...items: Node[]) { this.children.push(...items); },
		click() { if (!this.disabled) for (const listener of clicks) listener(); },
		addEventListener(type: string, listener: () => void) { if (type === 'click') clicks.push(listener); },
		setAttribute(name: string, value: string) { if (name === 'role') this.role = value; },
		focus() {},
		showModal() { if (tag === 'dialog') this.open = true; },
		close() { this.open = false; },
		remove() { this.removed = true; }
	} as Node;
}

function byRole(node: Node | undefined, role: string): Node | undefined {
	if (!node || node.role === role) return node;
	for (const child of node.children) {
		const found = byRole(child, role);
		if (found) return found;
	}
}

function restore(fetchImpl: typeof fetch, fromHttpCache = false) {
	const root = { hidden: false };
	const body = element('body');
	const window = new EventTarget();
	const replace = vi.fn();
	vi.stubGlobal('window', window);
	vi.stubGlobal('document', { documentElement: root, body, title: 'Servr', createElement: element });
	vi.stubGlobal('location', { replace, pathname: '/chat', search: '' });
	vi.stubGlobal('fetch', fetchImpl);
	vi.stubGlobal('performance', { getEntriesByType: () => [{ type: fromHttpCache ? 'back_forward' : 'navigate' }] });

	installSessionGuard();
	if (!fromHttpCache) {
		document.title = 'Project notes';
		window.dispatchEvent(new Event('pagehide'));
		expect(root.hidden).toBe(true);
		expect(document.title).not.toContain('Project');
		window.dispatchEvent(Object.assign(new Event('pageshow'), { persisted: true }));
	}
	expect(root.hidden).toBe(true);
	// The notice of a failed check: an open dialog with its words and the Try again button.
	const notice = () => body.children.find((box) => box.open && !box.removed);
	return { root, replace, notice, retry: () => byRole(notice(), 'button')?.click() };
}

const answer = (status: number) => async () => new Response(null, { status });

describe('session on a history restore', () => {
	it('keeps a signed-out page hidden and goes to the login of the page', async () => {
		const { root, replace, notice } = restore(answer(401));
		await vi.waitFor(() => expect(replace).toHaveBeenCalledWith('/login?next=%2Fchat'));
		expect(root.hidden).toBe(true);
		expect(notice()).toBeUndefined();
		expect(document.title).not.toContain('Project');
	});

	it('keeps a new history document hidden on timeout and offers a new check, not the login', async () => {
		vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
		const { root, replace, notice } = restore((_url, init) => new Promise((_resolve, reject) => {
			init?.signal?.addEventListener('abort', () => reject(init.signal?.reason));
		}), true);
		await vi.advanceTimersByTimeAsync(CHECK_TIMEOUT_MS - 1);
		expect(notice()).toBeUndefined();
		await vi.advanceTimersByTimeAsync(1);
		expect(notice()).toBeDefined();
		expect(replace).not.toHaveBeenCalled();
		expect(root.hidden).toBe(true);
	});

	// The serve host of tailscale serve answers a refused check with 403 or 404, and it can have no login page.
	for (const [name, reply] of [
		['a network error', async () => { throw new TypeError('offline'); }],
		['a refusal of the serve host', answer(403)]
	] as const) {
		it(`keeps the page hidden after ${name}, and Try again shows it after a good check`, async () => {
			let next: () => Promise<Response> = reply;
			const { root, replace, notice, retry } = restore(() => next());
			await vi.waitFor(() => expect(notice()).toBeDefined());
			expect(root.hidden).toBe(true);
			expect(document.title).not.toContain('Project');
			expect(replace).not.toHaveBeenCalled();

			next = answer(200);
			retry();
			await vi.waitFor(() => expect(root.hidden).toBe(false));
			expect(notice()).toBeUndefined();
			expect(document.title).toBe('Project notes');
			expect(replace).not.toHaveBeenCalled();
		});
	}

	it('goes to the login when Try again gets a 401', async () => {
		let next = answer(503);
		const { root, replace, notice, retry } = restore(() => next());
		await vi.waitFor(() => expect(notice()).toBeDefined());
		next = answer(401);
		retry();
		await vi.waitFor(() => expect(replace).toHaveBeenCalledWith('/login?next=%2Fchat'));
		expect(root.hidden).toBe(true);
	});

	it('shows the restored page after a good check', async () => {
		const { root, replace, notice } = restore(answer(200));
		expect(document.title).not.toContain('Project');
		await vi.waitFor(() => expect(root.hidden).toBe(false));
		expect(document.title).toBe('Project notes');
		expect(notice()).toBeUndefined();
		expect(replace).not.toHaveBeenCalled();
	});

	it('holds a private title set by a new history document until the check passes', async () => {
		const { root } = restore(answer(200), true);
		document.title = privateTitle('Project plan');
		expect(document.title).not.toContain('Project');
		await vi.waitFor(() => expect(root.hidden).toBe(false));
		expect(document.title).toBe('Project plan');
	});
});
