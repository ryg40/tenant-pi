import { browser, version } from '$app/env';
import { installSessionGuard } from '../lib/client/session-guard.ts';
import { getSession } from '../lib/client/shell.ts';
import { installVersionRule } from '../lib/client/version.ts';

export const ssr = false;
export const prerender = false;

installVersionRule(version);
if (browser) installSessionGuard();

export async function load() {
	return { session: await getSession() };
}
