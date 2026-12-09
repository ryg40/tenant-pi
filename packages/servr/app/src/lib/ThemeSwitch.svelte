<script lang="ts">
	import { onMount } from 'svelte';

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

	function activeTheme(): string {
		const current = document.documentElement.dataset.theme;
		return current && THEME_VALUES.includes(current) ? current : 'torch-light';
	}

	// Show the active theme set by /static/theme.js; write storage only when the user picks a theme.
	let theme = $state(activeTheme());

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
			document.dispatchEvent(new CustomEvent('servr-theme', { detail: next }));
		}
	}

	onMount(() => {
		theme = activeTheme();
		const onThemeEvent = (event: Event) => {
			const detail = (event as CustomEvent<string>).detail;
			theme = typeof detail === 'string' && THEME_VALUES.includes(detail) ? detail : activeTheme();
		};
		document.addEventListener('servr-theme', onThemeEvent);
		return () => {
			document.removeEventListener('servr-theme', onThemeEvent);
		};
	});
</script>

<label class="theme-control" for="servr-theme-picker">
	Theme
	<select id="servr-theme-picker" name="theme" value={theme} onchange={onChange}>
		{#each THEME_CHOICES as [value, label] (value)}
			<option {value}>{label}</option>
		{/each}
	</select>
</label>
