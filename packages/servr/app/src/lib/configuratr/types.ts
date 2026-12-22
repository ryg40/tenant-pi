// The state of the Configuratr app page that its parts share.
import type { ConfiguratrExplanation } from '../client/configuratr.ts';
import type { CellRecords, DraftValue } from './drafts.ts';
import type { Cell } from './matrix.ts';

// One explanation: its read is running, failed, or done with the HTML of its guide (null: the Markdown renderer did
// not load, so the guide shows as text).
export type ExplanationState =
	| { kind: 'loading' }
	| { kind: 'error'; message: string }
	| { kind: 'ok'; value: ConfiguratrExplanation; html: string | null };

export type Tab = 'values' | 'raw' | 'guide';

// The edits of the page. Each cell has at most one record, which the matrix and the sheet both show.
export type Editing = {
	readonly records: CellRecords;
	// The cell with the open popover, and the last saved cell with the note of the server.
	readonly openId: string | null;
	readonly saved: { id: string; note: string } | null;
	// An inventory read is on the way, or the last one failed with this message.
	readonly reading: boolean;
	readonly readError: string | null;
	change: (cell: Cell, value: DraftValue) => void;
	cancel: (id: string) => void;
	save: (id: string) => void;
	// Read the page data again and check the drafts again: the way on after a refusal.
	recheck: () => void;
};
