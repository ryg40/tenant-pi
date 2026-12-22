import type {
	TravelrInitiative,
	TravelrIssue,
	TravelrIssuesRead,
	TravelrProposal,
	TravelrRepoCard,
	TravelrSession,
	TravelrWorkstream
} from '../client/travelr.ts';
import { formatDateShort, parseMoment } from './format.ts';

function matchesMilestone(session: TravelrSession, { isUnsorted, latest, repos }: TravelrInitiative) {
	const ref = latest?.milestoneSource;
	if (session.state !== 'ok' || isUnsorted || !ref || !repos.includes(session.repo)) return false;
	if (ref.kind === 'session') return !!session.sessionKey && ref.label === session.sessionKey;
	if (!ref.href || ref.href !== session.source?.href || ref.kind !== session.source.kind
		|| ref.label !== session.source.label) return false;
	const day = formatDateShort(session.endedAt);
	if (!day || session.endedAt === day) return false;
	// A date-only milestone still needs the exact update time, not just a shared day.
	return latest.milestoneDate === session.endedAt ||
		(latest.milestoneDate === day && latest.updatedAt === session.endedAt);
}

export function sessionInitiative(
	session: TravelrSession,
	initiatives: readonly TravelrInitiative[],
	loaded: readonly TravelrSession[],
	hasMore: boolean
) {
	const matches = initiatives.filter((init) => matchesMilestone(session, init));
	if (matches.length !== 1) return null;
	const [initiative] = matches;
	if (initiative.latest?.milestoneSource?.kind === 'session') return initiative;
	// Sessions arrive newest first. A tie at the end can continue on the next page.
	const end = parseMoment(session.endedAt);
	if (hasMore && end === parseMoment(loaded.at(-1)?.endedAt)) return null;
	// A session can supply several milestones but show only one source.
	const candidates = loaded.filter((row) =>
		row.state === 'ok' && initiative.repos.includes(row.repo) && parseMoment(row.endedAt) === end);
	return candidates.length === 1 && candidates[0].sessionKey === session.sessionKey ? initiative : null;
}

// A failed refresh can keep a previous successful read, including an empty one.
export function hasIssueSnapshot(read: Pick<TravelrIssuesRead, 'state' | 'readAt'>) {
	return read.state === 'ok' || !!read.readAt;
}

function issueKey(issue: TravelrIssue) {
	return `${issue.repo}#${issue.number}`;
}

function isMergedOpen(issue: TravelrIssue) {
	return issue.state === 'open' && issue.stale?.kind === 'merged';
}

export function mergedOpen(issues: readonly TravelrIssue[]) {
	const merged = issues.filter(isMergedOpen);
	return [...new Map(merged.map((issue) => [issueKey(issue), issue])).values()];
}

export function horizon(
	card: Pick<TravelrRepoCard, 'workstreams' | 'unsortedIssues'>,
	proposals: readonly TravelrProposal[]
) {
	const drafts = new Map<string, TravelrProposal[]>();
	for (const proposal of proposals) {
		const key = `${proposal.repo}#${proposal.issueNumber}`;
		const list = drafts.get(key);
		if (list) list.push(proposal);
		else drafts.set(key, [proposal]);
	}
	const draftsFor = (issue: TravelrIssue) =>
		issue.state === 'open' ? drafts.get(issueKey(issue)) ?? [] : [];

	const seen = new Set<string>();
	function take(issue: TravelrIssue) {
		const key = issueKey(issue);
		if (seen.has(key)) return false;
		seen.add(key);
		return true;
	}
	const takeOpen = (issue: TravelrIssue) => issue.state === 'open' && take(issue);
	const step = (workstream: TravelrWorkstream) => ({ workstream, issues: workstream.issues.filter(takeOpen) });

	// Scan all links in priority order, keeping server order within each group.
	// A proposed workstream link is not a draft tracker update.
	const linked = card.workstreams.flatMap((ws) => ws.issues);
	const now = [...linked, ...card.unsortedIssues].filter((issue) =>
		(isMergedOpen(issue) || draftsFor(issue).length > 0) && take(issue));
	const inFlight = card.workstreams.filter((ws) => ws.stage === 'in progress').map(step);
	const upNext = card.workstreams.filter((ws) => ws.stage === 'planned' || ws.stage === 'idea').map(step);
	const matrixOnly = linked.filter(take);
	const unsorted: TravelrIssue[] = [];
	for (const issue of card.unsortedIssues) {
		if (!take(issue)) continue;
		if (issue.state === 'open') unsorted.push(issue);
		else matrixOnly.push(issue);
	}
	return { now, inFlight, upNext, unsorted, matrixOnly, draftsFor };
}
