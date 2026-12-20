// The Markdown of an explanation of the Configuratr page, with the renderer of the Chatr pages: the server files
// /static/chat-markdown.js and /static/vendor/marked.umd.js, loaded on demand at the first explanation that opens.
// That renderer escapes raw HTML (a block or an inline tag is text) and keeps only http, https, mailto and in-page
// links; an image is a link. The app bundles no copy of marked.

import { staticUrl } from '../client/http.ts';

export type MarkdownRenderer = (marked: unknown, text: string) => string | null;
export type MarkdownParts = { render: MarkdownRenderer; marked: unknown };
export type MarkdownLoader = () => Promise<MarkdownParts>;

// The server files, by their URL: Vite leaves these imports as they are. marked.umd.js sets globalThis.marked when it
// runs as a module.
const CHAT_MARKDOWN = '/static/chat-markdown.js';
const MARKED = '/static/vendor/marked.umd.js';

export const loadServerMarkdown: MarkdownLoader = async () => {
	const [module] = await Promise.all([
		import(/* @vite-ignore */ staticUrl(CHAT_MARKDOWN)),
		import(/* @vite-ignore */ staticUrl(MARKED))
	]);
	return { render: (module as { markdownHtml: MarkdownRenderer }).markdownHtml, marked: (globalThis as { marked?: unknown }).marked };
};

// One load for the page; a failed load can run again at the next explanation.
export function markdownRenderer(load: MarkdownLoader = loadServerMarkdown) {
	let parts: Promise<MarkdownParts> | null = null;
	return async (text: string): Promise<string | null> => {
		parts ??= load();
		try {
			const { render, marked } = await parts;
			return render(marked, text);
		} catch (error) {
			parts = null;
			throw error;
		}
	};
}

// A link of the guide to one of its own headings (#name) goes to the explanation of that item when the page has one
// (#x-name) and no element with the id name (the rule of configuratr.js).
export function retarget(root: ParentNode, has: (id: string) => boolean): void {
	for (const link of root.querySelectorAll('a[href^="#"]')) {
		let id: string;
		try {
			id = decodeURIComponent((link.getAttribute('href') ?? '').slice(1));
		} catch {
			continue;
		}
		if (!has(id) && has(`x-${id}`)) link.setAttribute('href', `#x-${id}`);
	}
}
