// Shell HTTP client: plain fetch, typed Result union, typed errors and one retry rule in plain TypeScript.
// No Effect import: Effect Schema stays in route chunks so the shell meets the 45 KB br budget.

// The shell names the server files that the app can import later without preloading them.
export function staticUrl(path: string): string {
	return document.head.querySelector<HTMLMetaElement>(`meta[name="servr-static"][content^="${path}?v="]`)?.content ?? path;
}

export type ApiError = {
	kind: 'network' | 'status' | 'decode' | 'login' | 'version';
	status?: number;
	code?: string;
	message: string;
	// The JSON body of an error answer, when it has one: a write answer can name its result there (the Configuratr
	// snapshot answers 502 with the same JSON as a 200).
	body?: unknown;
};

export type Result<T> = { ok: true; value: T } | { ok: false; error: ApiError };
export type Decode<T> = (input: unknown) => T;

export type RequestOptions = {
	base?: string;
	delays?: readonly number[];
	fetchImpl?: typeof fetch;
};

// The version rule (X-Servr-App-Version, app_build.py): the answer of a read from a server whose active build is not
// the build of this shell is not read. The read gives the error kind 'version', and the handler of onVersionMismatch
// (version.ts) reloads the page into the new build. A write (postJson) ran on the server already, so its answer is
// read as before. +layout.ts sets the version of this build; with no version set (the tests), no answer is refused.
export const VERSION_HEADER = 'x-servr-app-version';
let appVersion = '';
let mismatchHandler: ((serverVersion: string) => void) | null = null;

export function setAppVersion(version: string): void {
	appVersion = version;
}

export function onVersionMismatch(handler: ((serverVersion: string) => void) | null): void {
	mismatchHandler = handler;
}

// The one retry rule: a network failure or a 502, 503 or 504 answer runs again two times, after 200 ms and 400 ms.
export const DEFAULT_RETRY_DELAYS: readonly number[] = [200, 400];

const transient = (error: ApiError): boolean =>
	error.kind === 'network' || (error.kind === 'status' && error.status !== undefined && error.status >= 502 && error.status <= 504);

function readApiErrorEnvelope(payload: unknown): { code?: string; message?: string } {
	if (typeof payload !== 'object' || payload === null) return {};
	const outer = payload as { error?: unknown };
	if (typeof outer.error !== 'object' || outer.error === null) return {};
	const detail = outer.error as { code?: unknown; message?: unknown };
	return {
		code: typeof detail.code === 'string' ? detail.code : undefined,
		message: typeof detail.message === 'string' ? detail.message : undefined
	};
}

const GET_INIT: RequestInit = { headers: { accept: 'application/json' }, credentials: 'same-origin' };

async function once<T>(path: string, decode: Decode<T>, options: RequestOptions, init: RequestInit = GET_INIT): Promise<Result<T>> {
	const doFetch = options.fetchImpl ?? fetch;
	const url = (options.base ?? '') + path;
	let response: Response;
	try {
		response = await doFetch(url, init);
	} catch (cause) {
		return { ok: false, error: { kind: 'network', message: cause instanceof Error ? cause.message : String(cause) } };
	}

	const serverVersion = init === GET_INIT ? response.headers.get(VERSION_HEADER) : null;
	if (appVersion && serverVersion && serverVersion !== appVersion) {
		mismatchHandler?.(serverVersion);
		return {
			ok: false,
			error: { kind: 'version', status: response.status, code: 'APP_VERSION_MISMATCH', message: 'A new version of the page is on the server.' }
		};
	}

	if (!response.ok) {
		const kind = response.status === 401 ? 'login' : 'status';
		let code: string | undefined;
		let message = `${response.status} ${response.statusText}`.trim();
		let body: unknown;
		try {
			body = await response.json();
			const detail = readApiErrorEnvelope(body);
			if (detail.code) code = detail.code;
			if (detail.message) message = detail.message;
		} catch {
			// Non-JSON error body keeps the status text.
		}
		return { ok: false, error: { kind, status: response.status, code, message, body } };
	}

	let parsed: unknown;
	try {
		parsed = await response.json();
	} catch (cause) {
		return {
			ok: false,
			error: { kind: 'decode', message: cause instanceof Error ? cause.message : String(cause) }
		};
	}

	try {
		return { ok: true, value: decode(parsed) };
	} catch (cause) {
		return {
			ok: false,
			error: { kind: 'decode', message: cause instanceof Error ? cause.message : String(cause) }
		};
	}
}

export async function getJson<T>(path: string, decode: Decode<T>, options: RequestOptions = {}): Promise<Result<T>> {
	// A browser that knows that it is offline gets no retry: the offline line of the Chatr shell shows at once.
	const offline = typeof navigator !== 'undefined' && navigator.onLine === false;
	const delays = options.delays ?? (offline ? [] : DEFAULT_RETRY_DELAYS);
	for (let attempt = 0; ; attempt++) {
		const result = await once(path, decode, options);
		if (result.ok || !transient(result.error) || attempt >= delays.length) return result;
		const delay = delays[attempt];
		if (delay > 0) {
			await new Promise((resolve) => setTimeout(resolve, delay));
		}
	}
}

// A write of this origin: POST with a small JSON object as the body. The server needs exactly one Origin equal to its
// own (the browser sends it for a same-origin POST), Content-Type application/json, and one whole Content-Length of
// 1024 bytes or less. A write runs once: no retry, so a write that reached the server never runs twice.
export function postJson<T>(
	path: string,
	body: Record<string, unknown>,
	decode: Decode<T>,
	options: RequestOptions = {}
): Promise<Result<T>> {
	return once(path, decode, options, {
		method: 'POST',
		mode: 'same-origin',
		credentials: 'same-origin',
		redirect: 'error',
		// The page has the no-referrer policy; the write sends the page origin all the same.
		referrerPolicy: 'same-origin',
		headers: { accept: 'application/json', 'content-type': 'application/json' },
		body: JSON.stringify(body)
	});
}
