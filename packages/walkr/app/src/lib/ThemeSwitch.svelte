<script lang="ts">
	// A copy of packages/servr/app/src/lib/ThemeSwitch.svelte with Walkr's label markup, storage sync and Pickr callback.
	// tests/copied.test.ts compares KEY and THEME_CHOICES with the Servr copy.
	import { onMount } from 'svelte';

	let { onchange }: { onchange?: (theme: string) => void } = $props();

	const KEY = 'human-review:theme';
	const THEME_CHOICES: readonly [string, string][] = [
		['torch-light', 'Torch Light'],
		['torch-dark', 'Torch Dark'],
		['lavender-light', 'Lavender Light'],
		['lavender-dark', 'Lavender Dark'],
		['plum', 'Fleet / Plum Dusk'],
		['night', 'Fleet / Soft Night'],
		['day', 'Fleet / Soft Day'],
		['statue-light', 'Statue Light'],
		['statue-dark', 'Statue Dark'],
		['light', 'Original Light'],
		['dark', 'Original Dark']
	];
	const THEME_VALUES = THEME_CHOICES.map(([value]) => value);

	function normalize(value: string | null | undefined): string {
		return value && THEME_VALUES.includes(value) ? value : 'torch-light';
	}

	function activeTheme(): string {
		try {
			const saved = localStorage.getItem(KEY);
			if (saved && THEME_VALUES.includes(saved)) return saved;
		} catch {
			// Storage unavailable; fall back to the document theme.
		}
		return normalize(document.documentElement.dataset.theme);
	}

	// Show the active theme set by the head script of app.html; write storage only when the user picks a theme.
	let theme = $state(activeTheme());

	function applyTheme(next: string) {
		const valid = normalize(next);
		theme = valid;
		if (document.documentElement.dataset.theme !== valid) {
			document.documentElement.dataset.theme = valid;
		}
	}

	function onChange(event: Event & { currentTarget: HTMLSelectElement }) {
		const next = event.currentTarget.value;
		if (!THEME_VALUES.includes(next)) return;
		theme = next;
		try {
			localStorage.setItem(KEY, next);
		} catch {
			// Storage unavailable; keep for this tab only.
		}
		if (document.documentElement.dataset.theme !== next) {
			document.documentElement.dataset.theme = next;
			// The listener below calls onchange for this event.
			document.dispatchEvent(new CustomEvent('servr-theme', { detail: next }));
		} else onchange?.(next);
	}

	onMount(() => {
		applyTheme(activeTheme());
		const onThemeEvent = (event: Event) => {
			const detail = (event as CustomEvent<string>).detail;
			theme = typeof detail === 'string' && THEME_VALUES.includes(detail) ? detail : activeTheme();
			onchange?.(theme);
		};
		const onStorage = (event: StorageEvent) => {
			if (event.key !== KEY && event.key !== null) return;
			applyTheme(event.newValue ?? 'torch-light');
			onchange?.(theme);
		};
		document.addEventListener('servr-theme', onThemeEvent);
		window.addEventListener('storage', onStorage);
		return () => {
			document.removeEventListener('servr-theme', onThemeEvent);
			window.removeEventListener('storage', onStorage);
		};
	});
</script>

<label>
	<span>Theme</span>
	<select id="theme" name="theme" data-theme-picker value={theme} onchange={onChange}>
		{#each THEME_CHOICES as choice}
			<option value={choice[0]}>{choice[1]}</option>
		{/each}
	</select>
</label>
