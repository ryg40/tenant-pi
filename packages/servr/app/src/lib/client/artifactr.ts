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
	size: Schema.Int,
	archived: Schema.Boolean
});
export type ArtifactrItem = typeof ArtifactrItem.Type;

export const ArtifactrCounts = Schema.Struct({ live: Schema.Int, archived: Schema.Int });
export type ArtifactrCounts = typeof ArtifactrCounts.Type;

export const ArtifactrPage = Schema.Struct({
	state: Schema.String,
	retention: Schema.String,
	counts: ArtifactrCounts,
	items: Schema.Array(ArtifactrItem),
	next: Schema.NullOr(Schema.String)
});
export type ArtifactrPage = typeof ArtifactrPage.Type;

export const ArtifactrChanges = Schema.Struct({
	state: Schema.String,
	reset: Schema.Boolean,
	retention: Schema.String,
	changed: Schema.Array(ArtifactrItem),
	removed: Schema.Array(Schema.String),
	counts: ArtifactrCounts
});
export type ArtifactrChanges = typeof ArtifactrChanges.Type;

// /api/state: the state value of the store (the classic pages use the same read).
export const ArtifactrState = Schema.Struct({ state: Schema.String, count: Schema.Int });
export type ArtifactrState = typeof ArtifactrState.Type;

export const ArtifactrWrite = Schema.Struct({ slug: Schema.String });

export type ArtifactrList = 'live' | 'archived';
export type ArtifactrAction = 'archive' | 'restore' | 'delete';

export const listArtifactrItems = (list: ArtifactrList, cursor: string | null = null, options?: RequestOptions) =>
	getJson(
		`/api/v1/artifactr/items?state=${list}` + (cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''),
		decoder(ArtifactrPage),
		options
	);

export const getArtifactrChanges = (since: string, options?: RequestOptions) =>
	getJson(`/api/v1/artifactr/changes?since=${encodeURIComponent(since)}`, decoder(ArtifactrChanges), options);

export const getArtifactrState = (options?: RequestOptions) =>
	getJson('/api/state', decoder(ArtifactrState), { delays: [], ...options });

// The writes of the classic pages, unchanged: POST /api/archive|restore|delete/<slug> with the body {}.
export const writeArtifact = (action: ArtifactrAction, slug: string, options?: RequestOptions) =>
	postJson(`/api/${action}/${encodeURIComponent(slug)}`, {}, decoder(ArtifactrWrite), options);
