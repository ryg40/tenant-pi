import { describe, expect, it } from 'vitest';
import type {
	TravelrInitiative, TravelrIssue, TravelrProposal, TravelrSession, TravelrStage, TravelrStale, TravelrWorkstream
} from '../src/lib/client/travelr.ts';
import { hasIssueSnapshot, horizon, mergedOpen, sessionInitiative } from '../src/lib/travelr/derive.ts';

function issue(number: number, kind?: TravelrStale['kind']): TravelrIssue {
	return {
		number, repo: 'alpha', state: 'open', title: '', href: '', labels: [], comments: 0, updatedAt: '',
		stale: kind ? { kind, reason: '', days: null, detail: '', evidence: null } : null,
		proposedLink: false
	};
}

function workstream(stage: TravelrStage, ...issues: TravelrIssue[]): TravelrWorkstream {
	return {
		id: stage, title: stage, purpose: '', stage, stageNote: null, initiative: 'one', initiativeName: 'One',
		initiativeColor: 'teal', repos: ['alpha'], primaryRepo: 'alpha', milestone: null, milestoneDate: null,
		milestoneSource: null, nextStep: 'Check', updatedAt: '', issues
	};
}

function draft(issueNumber: number, repo = 'alpha'): TravelrProposal {
	return {
		id: `${repo}-${issueNumber}`, kind: 'progress comment', repo, issueNumber, issueHref: '', issueTitle: '',
		staleReason: '', evidence: null, draftLines: ''
	};
}

describe('Travelr chronicle, action pin and next steps', () => {
	it('focuses an initiative only when one session fits its milestone event', () => {
		const endedAt = '2026-11-28T20:38:00Z';
		const source = { kind: 'commit', label: 'change', href: '/change' };
		const first: TravelrSession = { sessionKey: 'one', repo: 'alpha', host: '', outcome: '', state: 'ok', endedAt, source };
		const second = { ...first, sessionKey: 'two' };
		const init: TravelrInitiative = {
			id: 'one', name: 'One', goal: '', color: 'teal', isUnsorted: false, stateWord: 'moving',
			stages: [], total: 1, activeTotal: 1, landed: 0, issueTotal: 0, staleTotal: 0, dimTotal: 0, repos: ['alpha'],
			latest: { ...workstream('in progress'), milestoneSource: source, milestoneDate: endedAt }
		};
		expect(sessionInitiative(first, [init], [first], false)?.id).toBe(init.id);
		expect(sessionInitiative(first, [init], [first], true)).toBeNull();
		for (const row of [first, second]) {
			expect(sessionInitiative(row, [init], [first, second], false)).toBeNull();
		}
		const otherSource = { ...second, source: { kind: 'commit', label: 'other', href: '/other' } };
		expect(sessionInitiative(first, [init], [first, otherSource], false)).toBeNull();
	});

	it('distinguishes a failed first issue read from an empty or retained snapshot', () => {
		expect(hasIssueSnapshot({ state: 'error', readAt: null })).toBe(false);
		expect(hasIssueSnapshot({ state: 'ok', readAt: null })).toBe(true);
		expect(hasIssueSnapshot({ state: 'error', readAt: '2026-11-28T20:38:00Z' })).toBe(true);
	});

	it('pins only open issues with a merged stale mark, keeping repository identity', () => {
		const merged = issue(1, 'merged');
		const other = { ...merged, repo: 'beta' };
		expect(mergedOpen([
			issue(2, 'drift'), merged, { ...issue(3, 'merged'), state: 'closed' },
			issue(4, 'inactive'), other, issue(5), merged
		])).toEqual([merged, other]);
	});

	it('assigns each issue once, with merged work and matching drafts ahead of stage and unsorted', () => {
		const workstreams = [
			workstream('merged', issue(7), issue(13)),
			workstream('in progress', issue(1, 'merged'), issue(2, 'drift'), { ...issue(3), proposedLink: true }, issue(13)),
			workstream('idea', issue(4)),
			workstream('planned', issue(5, 'inactive'), issue(6)),
			workstream('released', { ...issue(8), state: 'closed' }),
			workstream('parked', issue(9)),
			workstream('dropped', issue(10, 'inactive'))
		];
		const unsortedIssues = [issue(11), issue(12, 'merged'), issue(3)];
		const groups = horizon({ workstreams, unsortedIssues }, [
			draft(1), draft(2), draft(5, 'beta'), draft(8), draft(10), draft(11, 'beta')
		]);
		const numbers = (issues: TravelrIssue[]) => issues.map((item) => item.number);
		expect(numbers(groups.now)).toEqual([1, 2, 10, 12]);
		expect(groups.inFlight.map((step) => numbers(step.issues))).toEqual([[3, 13]]);
		expect(groups.upNext.map((step) => numbers(step.issues))).toEqual([[4], [5, 6]]);
		expect(numbers(groups.unsorted)).toEqual([11]);
		expect(numbers(groups.matrixOnly)).toEqual([7, 8, 9]);
	});
});
