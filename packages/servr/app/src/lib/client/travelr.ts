import { Schema } from 'effect';
import { getJson, type RequestOptions } from './http.ts';
import { decoder } from './schema.ts';

export const TravelrStage = Schema.Literals([
	'idea',
	'planned',
	'in progress',
	'merged',
	'released',
	'parked',
	'dropped'
]);
export type TravelrStage = typeof TravelrStage.Type;

export const TravelrColor = Schema.Literals(['teal', 'indigo', 'ochre', 'rose', 'sage', 'none']);
export type TravelrColor = typeof TravelrColor.Type;

export const TravelrInitiativeState = Schema.Literals(['moving', 'still', 'nearly done', 'just started']);
export type TravelrInitiativeState = typeof TravelrInitiativeState.Type;

export const TravelrIssuesState = Schema.Literals(['ok', 'error', 'no-token', 'no-tracker', 'not-read']);
export type TravelrIssuesState = typeof TravelrIssuesState.Type;

export const TravelrSource = Schema.Struct({
	kind: Schema.String,
	label: Schema.String,
	href: Schema.String
});
export type TravelrSource = typeof TravelrSource.Type;

export const TravelrStale = Schema.Struct({
	kind: Schema.Literals(['merged', 'inactive', 'drift']),
	reason: Schema.String,
	days: Schema.NullOr(Schema.Int),
	detail: Schema.String,
	evidence: Schema.NullOr(TravelrSource)
});
export type TravelrStale = typeof TravelrStale.Type;

export const TravelrIssue = Schema.Struct({
	number: Schema.Int,
	title: Schema.String,
	state: Schema.Literals(['open', 'closed']),
	labels: Schema.Array(Schema.String),
	updatedAt: Schema.String,
	comments: Schema.Int,
	href: Schema.String,
	repo: Schema.String,
	stale: Schema.NullOr(TravelrStale),
	proposedLink: Schema.Boolean
});
export type TravelrIssue = typeof TravelrIssue.Type;

export const TravelrSession = Schema.Struct({
	sessionKey: Schema.String,
	endedAt: Schema.String,
	repo: Schema.String,
	host: Schema.String,
	outcome: Schema.String,
	state: Schema.Literals(['ok', 'update failed']),
	source: Schema.NullOr(TravelrSource)
});
export type TravelrSession = typeof TravelrSession.Type;

export const TravelrStageCount = Schema.Struct({
	stage: TravelrStage,
	count: Schema.Int
});
export type TravelrStageCount = typeof TravelrStageCount.Type;

export const TravelrLatestWorkstream = Schema.Struct({
	id: Schema.String,
	title: Schema.String,
	primaryRepo: Schema.String,
	milestone: Schema.NullOr(Schema.String),
	milestoneDate: Schema.NullOr(Schema.String),
	milestoneSource: Schema.NullOr(TravelrSource),
	updatedAt: Schema.String
});
export type TravelrLatestWorkstream = typeof TravelrLatestWorkstream.Type;

export const TravelrInitiative = Schema.Struct({
	id: Schema.String,
	name: Schema.String,
	goal: Schema.String,
	color: TravelrColor,
	isUnsorted: Schema.Boolean,
	stateWord: Schema.NullOr(TravelrInitiativeState),
	stages: Schema.Array(TravelrStageCount),
	total: Schema.Int,
	activeTotal: Schema.Int,
	landed: Schema.Int,
	issueTotal: Schema.Int,
	staleTotal: Schema.Int,
	dimTotal: Schema.Int,
	repos: Schema.Array(Schema.String),
	latest: Schema.NullOr(TravelrLatestWorkstream)
});
export type TravelrInitiative = typeof TravelrInitiative.Type;

export const TravelrCounts = Schema.Struct({
	sessions: Schema.Int,
	failedSessions: Schema.Int,
	initiatives: Schema.Int,
	repos: Schema.Int,
	workstreams: Schema.Int,
	issues: Schema.Int,
	staleIssues: Schema.Int,
	proposals: Schema.Int
});
export type TravelrCounts = typeof TravelrCounts.Type;

export const TravelrRepoHead = Schema.Struct({
	name: Schema.String,
	hosts: Schema.Array(Schema.String),
	lastSessionAt: Schema.String,
	isFailed: Schema.Boolean,
	isQuiet: Schema.Boolean,
	workstreamCount: Schema.Int,
	issueCount: Schema.Int,
	staleCount: Schema.Int,
	unsortedIssueCount: Schema.Int,
	nextStep: Schema.String
});
export type TravelrRepoHead = typeof TravelrRepoHead.Type;

export const TravelrSummary = Schema.Struct({
	generatedAt: Schema.String,
	pageStale: Schema.Boolean,
	staleIssueDays: Schema.Int,
	counts: TravelrCounts,
	initiatives: Schema.Array(TravelrInitiative),
	repos: Schema.Array(TravelrRepoHead),
	sessions: Schema.Array(TravelrSession),
	sessionsNext: Schema.NullOr(Schema.String)
});
export type TravelrSummary = typeof TravelrSummary.Type;

export const TravelrSessionPage = Schema.Struct({
	items: Schema.Array(TravelrSession),
	next: Schema.NullOr(Schema.String),
	total: Schema.Int
});
export type TravelrSessionPage = typeof TravelrSessionPage.Type;

export const TravelrWorkstream = Schema.Struct({
	id: Schema.String,
	title: Schema.String,
	purpose: Schema.String,
	stage: TravelrStage,
	stageNote: Schema.NullOr(Schema.String),
	initiative: Schema.String,
	initiativeName: Schema.String,
	initiativeColor: TravelrColor,
	repos: Schema.Array(Schema.String),
	primaryRepo: Schema.String,
	milestone: Schema.NullOr(Schema.String),
	milestoneDate: Schema.NullOr(Schema.String),
	milestoneSource: Schema.NullOr(TravelrSource),
	nextStep: Schema.String,
	updatedAt: Schema.String,
	issues: Schema.Array(TravelrIssue)
});
export type TravelrWorkstream = typeof TravelrWorkstream.Type;

export const TravelrIssuesRead = Schema.Struct({
	state: Schema.NullOr(TravelrIssuesState),
	readAt: Schema.NullOr(Schema.String),
	error: Schema.NullOr(Schema.String),
	errorAt: Schema.NullOr(Schema.String)
});
export type TravelrIssuesRead = typeof TravelrIssuesRead.Type;

export const TravelrRepoCard = Schema.Struct({
	repo: TravelrRepoHead,
	latestSession: Schema.NullOr(TravelrSession),
	workstreams: Schema.Array(TravelrWorkstream),
	unsortedIssues: Schema.Array(TravelrIssue),
	issuesRead: TravelrIssuesRead
});
export type TravelrRepoCard = typeof TravelrRepoCard.Type;

export const TravelrInitiativeTree = Schema.Struct({
	initiative: TravelrInitiative,
	workstreams: Schema.Array(TravelrWorkstream)
});
export type TravelrInitiativeTree = typeof TravelrInitiativeTree.Type;

export const TravelrStaleCounts = Schema.Struct({
	merged: Schema.Int,
	inactive: Schema.Int,
	drift: Schema.Int
});
export type TravelrStaleCounts = typeof TravelrStaleCounts.Type;

export const TravelrStaleIssues = Schema.Struct({
	staleIssueDays: Schema.Int,
	totalIssues: Schema.Int,
	counts: TravelrStaleCounts,
	items: Schema.Array(TravelrIssue)
});
export type TravelrStaleIssues = typeof TravelrStaleIssues.Type;

export const TravelrProposal = Schema.Struct({
	id: Schema.String,
	kind: Schema.String,
	repo: Schema.String,
	issueNumber: Schema.Int,
	issueHref: Schema.String,
	issueTitle: Schema.String,
	staleReason: Schema.String,
	evidence: Schema.NullOr(TravelrSource),
	draftLines: Schema.String
});
export type TravelrProposal = typeof TravelrProposal.Type;

export const TravelrProposals = Schema.Struct({
	staleIssueCount: Schema.Int,
	items: Schema.Array(TravelrProposal)
});
export type TravelrProposals = typeof TravelrProposals.Type;

export const decodeTravelrSummary = decoder(TravelrSummary);
export const decodeTravelrSessionPage = decoder(TravelrSessionPage);
export const decodeTravelrRepoCard = decoder(TravelrRepoCard);
export const decodeTravelrInitiativeTree = decoder(TravelrInitiativeTree);
export const decodeTravelrStaleIssues = decoder(TravelrStaleIssues);
export const decodeTravelrProposals = decoder(TravelrProposals);

export const getTravelrSummary = (options?: RequestOptions) =>
	getJson('/api/v1/travelr/summary', decodeTravelrSummary, options);

export const listTravelrSessions = (cursor?: string | null, options?: RequestOptions) => {
	const query = cursor ? `?cursor=${encodeURIComponent(cursor)}` : '';
	return getJson(`/api/v1/travelr/sessions${query}`, decodeTravelrSessionPage, options);
};

export const getTravelrRepo = (name: string, options?: RequestOptions) =>
	getJson(`/api/v1/travelr/repos/${encodeURIComponent(name)}`, decodeTravelrRepoCard, options);

export const getTravelrInitiative = (id: string, options?: RequestOptions) =>
	getJson(`/api/v1/travelr/initiatives/${encodeURIComponent(id)}`, decodeTravelrInitiativeTree, options);

export const listTravelrStaleIssues = (options?: RequestOptions) =>
	getJson('/api/v1/travelr/stale-issues', decodeTravelrStaleIssues, options);

export const listTravelrProposals = (options?: RequestOptions) =>
	getJson('/api/v1/travelr/proposals', decodeTravelrProposals, options);
