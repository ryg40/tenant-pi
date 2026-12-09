// The state of the Configuratr app page that its parts share.
import type { ConfiguratrExplanation } from '../client/configuratr.ts';

// One explanation: its read is running, failed, or done with the HTML of its guide (null: the Markdown renderer did
// not load, so the guide shows as text).
export type ExplanationState =
	| { kind: 'loading' }
	| { kind: 'error'; message: string }
	| { kind: 'ok'; value: ConfiguratrExplanation; html: string | null };

// The sections of the page in their order (SECTIONS of configuratr_page.py).
export const SECTIONS = [
	{ id: 'modules', label: 'Modules' },
	{ id: 'settings', label: 'Settings' },
	{ id: 'skills', label: 'Skills' },
	{ id: 'models', label: 'Models' },
	{ id: 'explanations', label: 'Explanations' }
] as const;
export type SectionId = (typeof SECTIONS)[number]['id'];

// The section that an anchor of the page opens: a section id, an explanation (x-<name>), a module group (group-<id>)
// or null.
export function sectionOf(id: string): SectionId | null {
	if (SECTIONS.some((section) => section.id === id)) return id as SectionId;
	if (id.startsWith('x-')) return 'explanations';
	if (id.startsWith('group-')) return 'modules';
	return null;
}
