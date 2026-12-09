import { version } from '$app/env';
import { getSession } from '../lib/client/shell.ts';
import { installVersionRule } from '../lib/client/version.ts';

export const ssr = false;
export const prerender = false;

installVersionRule(version);

export async function load() {
	return { session: await getSession() };
}
