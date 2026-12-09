import { onVersionMismatch, setAppVersion } from './http.ts';

// The reload of the version rule (http.ts): the server has another build than this shell. A page under the Chatr
// service worker first asks the worker for an update and waits for the new worker (controllerchange), so the next
// page does not run against the old worker; then it reloads. One reload for each server version in this tab: a second
// mismatch with the same version shows the error of the read and does not reload again (no loop).
export const RELOAD_KEY = 'servr:version-reload';
const WORKER_WAIT_MS = 4000;

type Deps = {
	storage?: Pick<Storage, 'getItem' | 'setItem'> | null;
	worker?: ServiceWorkerContainer | null;
	reload?: () => void;
};

export async function reloadForVersion(serverVersion: string, deps: Deps = {}): Promise<boolean> {
	const storage = deps.storage === undefined ? globalThis.sessionStorage : deps.storage;
	const worker = deps.worker === undefined ? globalThis.navigator?.serviceWorker : deps.worker;
	const reload = deps.reload ?? (() => location.reload());
	try {
		if (storage?.getItem(RELOAD_KEY) === serverVersion) return false;
		storage?.setItem(RELOAD_KEY, serverVersion);
	} catch {
		// A closed storage: reload once all the same.
	}
	try {
		const registration = worker?.controller ? await worker.getRegistration() : undefined;
		if (registration && worker) {
			const changed = new Promise<void>((resolve) => {
				worker.addEventListener('controllerchange', () => resolve(), { once: true });
				setTimeout(resolve, WORKER_WAIT_MS);
			});
			await registration.update();
			if (registration.installing || registration.waiting) await changed;
		}
	} catch {
		// A failed update check does not stop the reload.
	}
	reload();
	return true;
}

// Called once by +layout.ts with the version of this build.
export function installVersionRule(version: string): void {
	setAppVersion(version);
	onVersionMismatch((serverVersion) => void reloadForVersion(serverVersion));
}
