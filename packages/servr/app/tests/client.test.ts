import { describe, expect, it } from 'vitest';
import { getJson } from '../src/lib/client/http.ts';
import { getSession } from '../src/lib/client/shell.ts';
import {
	getTravelrInitiative,
	getTravelrRepo,
	getTravelrSummary,
	listTravelrProposals,
	listTravelrSessions,
	listTravelrStaleIssues
} from '../src/lib/client/travelr.ts';

function jsonResponse(body: unknown, status = 200, statusText = 'OK'): Response {
	return new Response(JSON.stringify(body), {
		status,
		statusText,
		headers: { 'content-type': 'application/json' }
	});
}

describe('client layer: malformed answers and typed errors', () => {
	it('returns a decode error for malformed JSON without throwing', async () => {
		const fetchImpl: typeof fetch = async () =>
			new Response('not-json{', { status: 200, headers: { 'content-type': 'application/json' } });

		const result = await getSession({ fetchImpl, delays: [] });
		expect(result.ok).toBe(false);
		if (!result.ok) {
			expect(result.error.kind).toBe('decode');
		}
	});

	it('returns a decode error for malformed answers on every endpoint', async () => {
		const badFetch: typeof fetch = async () => jsonResponse({ counts: { sessions: 'wrong-type' } });
		const opts = { fetchImpl: badFetch, delays: [] };

		const results = await Promise.all([
			getSession(opts),
			getTravelrSummary(opts),
			listTravelrSessions(null, opts),
			getTravelrRepo('tenant-pi', opts),
			getTravelrInitiative('local-server', opts),
			listTravelrStaleIssues(opts),
			listTravelrProposals(opts)
		]);

		for (const result of results) {
			expect(result.ok).toBe(false);
			if (!result.ok) {
				expect(result.error.kind).toBe('decode');
			}
		}
	});

	it('decodes valid Travelr summary, stale-issues and proposals answers', async () => {
		const summaryPayload = {
			generatedAt: '2026-12-07T18:00:00Z',
			pageStale: false,
			staleIssueDays: 14,
			counts: {
				sessions: 1,
				failedSessions: 0,
				initiatives: 1,
				repos: 1,
				workstreams: 1,
				issues: 1,
				staleIssues: 1,
				proposals: 1
			},
			initiatives: [
				{
					id: 'local-server',
					name: 'Local server',
					goal: 'Run locally',
					color: 'teal',
					isUnsorted: false,
					stateWord: 'moving',
					stages: [{ stage: 'in progress', count: 1 }],
					total: 1,
					activeTotal: 1,
					landed: 0,
					issueTotal: 1,
					staleTotal: 1,
					dimTotal: 0,
					repos: ['tenant-pi'],
					latest: null
				}
			],
			repos: [
				{
					name: 'tenant-pi',
					hosts: ['workstation'],
					lastSessionAt: '2026-12-07T18:00:00Z',
					isFailed: false,
					isQuiet: false,
					workstreamCount: 1,
					issueCount: 1,
					staleCount: 1,
					unsortedIssueCount: 0,
					nextStep: 'Ship pilot'
				}
			],
			sessions: [
				{
					sessionKey: 's-1',
					endedAt: '2026-12-07T18:00:00Z',
					repo: 'tenant-pi',
					host: 'workstation',
					outcome: 'Built pilot',
					state: 'ok',
					source: null
				}
			],
			sessionsNext: null
		};
		const stalePayload = {
			staleIssueDays: 14,
			totalIssues: 1,
			counts: { merged: 0, inactive: 1, drift: 0 },
			items: [
				{
					number: 12,
					title: 'Old item',
					state: 'open',
					labels: ['travelr'],
					updatedAt: '2026-11-01T00:00:00Z',
					comments: 0,
					href: '/travelr',
					repo: 'tenant-pi',
					stale: {
						kind: 'inactive',
						reason: 'no activity for 36 days',
						days: 36,
						detail: 'Last change on 2026-11-01.',
						evidence: null
					},
					proposedLink: false
				}
			]
		};
		const proposalsPayload = {
			staleIssueCount: 1,
			items: [
				{
					id: 'p-1',
					kind: 'progress comment',
					repo: 'tenant-pi',
					issueNumber: 12,
					issueHref: '/travelr',
					issueTitle: 'Old item',
					staleReason: 'no activity for 36 days',
					evidence: null,
					draftLines: 'Still active?'
				}
			]
		};

		const sumRes = await getTravelrSummary({ fetchImpl: async () => jsonResponse(summaryPayload), delays: [] });
		expect(sumRes.ok).toBe(true);
		const staleRes = await listTravelrStaleIssues({ fetchImpl: async () => jsonResponse(stalePayload), delays: [] });
		expect(staleRes.ok).toBe(true);
		const propRes = await listTravelrProposals({ fetchImpl: async () => jsonResponse(proposalsPayload), delays: [] });
		expect(propRes.ok).toBe(true);
	});

	it('maps 401 to login error and 404 envelope to status error without retrying', async () => {
		let calls = 0;
		const authFetch: typeof fetch = async () => {
			calls++;
			return jsonResponse({ error: { code: 'UNAUTHORIZED', message: 'Log in first.' } }, 401, 'Unauthorized');
		};
		const authRes = await getSession({ fetchImpl: authFetch, delays: [0, 0] });
		expect(calls).toBe(1);
		expect(authRes.ok).toBe(false);
		if (!authRes.ok) {
			expect(authRes.error.kind).toBe('login');
			expect(authRes.error.status).toBe(401);
			expect(authRes.error.code).toBe('UNAUTHORIZED');
		}

		calls = 0;
		const notFoundFetch: typeof fetch = async () => {
			calls++;
			return jsonResponse({ error: { code: 'NO_DATA', message: 'No session is processed yet.' } }, 404, 'Not Found');
		};
		const notFoundRes = await getTravelrSummary({ fetchImpl: notFoundFetch, delays: [0, 0] });
		expect(calls).toBe(1);
		expect(notFoundRes.ok).toBe(false);
		if (!notFoundRes.ok) {
			expect(notFoundRes.error.kind).toBe('status');
			expect(notFoundRes.error.status).toBe(404);
			expect(notFoundRes.error.code).toBe('NO_DATA');
		}
	});
});

describe('client layer: retry rule stops', () => {
	it('retries transient 503 once and succeeds when the next answer is 200', async () => {
		let calls = 0;
		const fetchImpl: typeof fetch = async () => {
			calls++;
			if (calls === 1) return new Response('unavailable', { status: 503, statusText: 'Service Unavailable' });
			return jsonResponse({ value: 'ok' });
		};
		const res = await getJson('/api/v1/check', (x) => x as { value: string }, { fetchImpl, delays: [0, 0] });
		expect(calls).toBe(2);
		expect(res).toEqual({ ok: true, value: { value: 'ok' } });
	});

	it('stops after the configured retries on persistent 503', async () => {
		let calls = 0;
		const fetchImpl: typeof fetch = async () => {
			calls++;
			return new Response('unavailable', { status: 503, statusText: 'Service Unavailable' });
		};
		const res = await getJson('/api/v1/check', (x) => x, { fetchImpl, delays: [0, 0] });
		expect(calls).toBe(3);
		expect(res.ok).toBe(false);
		if (!res.ok) {
			expect(res.error.kind).toBe('status');
			expect(res.error.status).toBe(503);
		}
	});

	it('stops after the configured retries on persistent network errors', async () => {
		let calls = 0;
		const fetchImpl: typeof fetch = async () => {
			calls++;
			throw new TypeError('connection refused');
		};
		const res = await getJson('/api/v1/check', (x) => x, { fetchImpl, delays: [0, 0] });
		expect(calls).toBe(3);
		expect(res.ok).toBe(false);
		if (!res.ok) {
			expect(res.error.kind).toBe('network');
		}
	});
});
