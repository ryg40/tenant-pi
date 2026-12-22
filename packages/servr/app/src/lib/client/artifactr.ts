// The Artifactr reads and writes of the app page. The route chunks import this module; the shell does not.
import { Schema } from 'effect';
import { getJson, postJson, type RequestOptions } from './http.ts';
import { decoder } from './schema.ts';

export const ArtifactrType = Schema.Literals(['HTML', 'Markdown', 'Other']);
export type ArtifactrType = typeof ArtifactrType.Type;

export const ArtifactrItem = Schema.Struct({
	slug: Schema.String,
	title: Schema.String,
	file: Schema.String,
	repo: Schema.String,
	type: ArtifactrType,
	created: Schema.String,
	updated: Schema.NullOr(Schema.String),
	version: Schema.String,
	moveId: Schema.String,
	size: Schema.Int,
	archived: Schema.Boolean,
	archivedAt: Schema.optionalKey(Schema.String),
	revision: Schema.optionalKey(Schema.Int),
	titleFrom: Schema.optionalKey(Schema.String),
	expires: Schema.optionalKey(Schema.String),
	thumbnail: Schema.NullOr(Schema.String)
});
export type ArtifactrItem = typeof ArtifactrItem.Type;

export const ArtifactrCounts = Schema.Struct({ live: Schema.Int, archived: Schema.Int });
export type ArtifactrCounts = typeof ArtifactrCounts.Type;

export const ArtifactrPage = Schema.Struct({
	state: Schema.String,
	archiveState: Schema.optionalKey(Schema.String),
	retention: Schema.String,
	counts: ArtifactrCounts,
	page: Schema.Int,
	pages: Schema.Int,
	total: Schema.Int,
	repos: Schema.Array(Schema.Struct({ name: Schema.String, count: Schema.Int })),
	items: Schema.Array(ArtifactrItem),
	next: Schema.NullOr(Schema.String)
});
export type ArtifactrPage = typeof ArtifactrPage.Type;

// /api/state: the state value of the store (the classic pages use the same read).
export const ArtifactrState = Schema.Struct({
	state: Schema.String, count: Schema.Int, archiveState: Schema.optionalKey(Schema.String)
});
export type ArtifactrState = typeof ArtifactrState.Type;

export const ArtifactrWrite = Schema.Struct({ slug: Schema.String, moveId: Schema.optionalKey(Schema.String) });
export type ArtifactrWrite = typeof ArtifactrWrite.Type;

export type ArtifactrList = 'live' | 'archived';
export type ArtifactrAction = 'archive' | 'restore' | 'delete' | 'seen';

export const listArtifactrItems = (list: ArtifactrList, query = '', options?: RequestOptions) =>
	getJson(
		`/api/v1/artifactr/items?state=${list}` + (query ? `&${query}` : ''),
		decoder(ArtifactrPage),
		options
	);

export const getArtifactrState = (options?: RequestOptions) =>
	getJson('/api/state', decoder(ArtifactrState), { delays: [], ...options });

// All app writes pin the displayed content and move. Only the classic pages send {}.
export const writeArtifact = (action: ArtifactrAction, item: ArtifactrItem, options?: RequestOptions) =>
	postJson(`/api/${action}/${encodeURIComponent(item.slug)}`, { version: item.version, moveId: item.moveId },
		decoder(ArtifactrWrite), options);
