export interface SessionRowView {
	data: { session: string; type: string; phase: string };
	current: boolean;
	phaseLabel: string;
	isNew: boolean;
	chip: string;
	workflow: string | null;
	round: string;
	title: string;
	origin: string;
	meta: string;
	label: string;
}

export interface WorkflowOption {
	value: string;
	label: string;
}

export interface TabOption {
	optionId: string;
	label: string;
	selected: boolean;
	picked: boolean;
}

export interface SectionLink {
	href: string;
	label: string;
	current: boolean;
}

export interface SectionGroup {
	label: string;
	links: SectionLink[];
}

export interface SectionsNav {
	label: string;
	groups: SectionGroup[];
	logout: { href: string; label: string } | null;
}

export interface SessionHeadState {
	typeVisible: boolean;
	typeText: string;
	typeKind: string;
	typeWorkflow: string | null;
	originItems: string[];
	title: string;
	stateText: string;
	stateStatus: '' | 'open' | 'submitted';
}

export interface AlertState {
	visible: boolean;
	text: string;
	hasPending: boolean;
	busy: boolean;
}

export interface TabsState {
	visible: boolean;
	items: TabOption[];
}

export interface ChromeState {
	loaded: boolean;
	mode: '' | 'compare' | 'feedback';
	listOpen: boolean;
	waitCount: number;
	newCount: number;
	canNewer: boolean;
	canOlder: boolean;
	filterValue: string;
	workflows: WorkflowOption[];
	renderer: 'current' | 'a2ui';
	rendererDisabled: boolean;
	viewMode: string;
	viewModeDisabled: boolean;
	viewModes: { value: string; label: string }[];
	showAllVisible: boolean;
	showAllControls: 'stage' | 'aStage';
	pickrVisible: boolean;
	pickrDisabled: boolean;
	pickrOn: boolean;
	rows: SessionRowView[];
	head: SessionHeadState;
	alert: AlertState;
	tabs: TabsState;
}

export interface ChromeActions {
	toggleList(): void;
	step(by: number): void;
	setFilter(value: string): void;
	setRenderer(value: string): void;
	setViewMode(value: string): void;
	showAll(): void;
	togglePickr(): void;
	select(sessionId: string): void;
	retryPending(): void;
	selectTab(index: number): void;
	onThemeChange(): void;
}

/** Initial chrome state before the first /api/history response settles, seeded with any server-drawn rows. */
export function initialChromeState(win: Window, drawnRows: SessionRowView[]): ChromeState {
	let savedList: string | null = null;
	try {
		savedList = win.localStorage.getItem('walkr-compare:list');
	} catch {}
	const hash = win.location.hash.slice(1).split(';')[0];
	const listOpen = savedList ? savedList === 'open' : !hash;
	return {
		loaded: false,
		mode: '',
		listOpen,
		waitCount: 0,
		newCount: 0,
		// The first read with no session selected enables both when the list has a row, as the drawn bar shows them.
		canNewer: drawnRows.length > 0,
		canOlder: drawnRows.length > 0,
		filterValue: '',
		workflows: [],
		renderer: 'current',
		rendererDisabled: false,
		viewMode: '',
		viewModeDisabled: true,
		viewModes: [],
		showAllVisible: false,
		showAllControls: 'stage',
		pickrVisible: false,
		pickrDisabled: true,
		pickrOn: false,
		rows: drawnRows,
		head: {
			typeVisible: false,
			typeText: '',
			typeKind: '',
			typeWorkflow: null,
			originItems: [],
			title: 'Walkr sessions',
			stateText: '',
			stateStatus: ''
		},
		alert: {
			visible: false,
			text: '',
			hasPending: false,
			busy: false
		},
		tabs: {
			visible: false,
			items: []
		}
	};
}
