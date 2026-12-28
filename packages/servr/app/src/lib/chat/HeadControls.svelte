<script lang="ts">
	// The theme menu, the text size and the Notifications switch of the Chatr header: the markup of _theme_controls
	// (chat_front.py). The Chatr theme controller /static/chat-theme.js (in the head) keeps the themes and the text
	// sizes as on the classic pages (keys chatr:theme and chatr:text-size): a tap writes the key and sends the window a
	// storage event with the value, and chat-theme.js applies that value and marks the buttons (aria-pressed, disabled).
	// The push switch is the one of /static/chat-push.js (Inbox.svelte mounts it).
	import { onMount } from 'svelte';

	let { includePush }: { includePush: boolean } = $props();

	const THEME_KEY = 'chatr:theme';
	const SIZE_KEY = 'chatr:text-size';
	const MIN_SIZE = -1;
	const MAX_SIZE = 4;
	const THEMES: [string, string][] = [
		['torch-light', 'Torch Light'],
		['statue-light', 'Statue Light'],
		['statue-dark', 'Statue Dark'],
		['day', 'Fleet / Soft Day']
	];
	const menuLabel = includePush ? 'Theme and notifications' : 'Theme';

	let native = $state('popover' in HTMLElement.prototype);
	let open = $state(false);
	let menu: HTMLDivElement;
	let toggle: HTMLButtonElement;

	const send = (key: string, newValue: string | undefined) =>
		window.dispatchEvent(new StorageEvent('storage', { key, newValue }));
	const write = (key: string, value: string) => {
		try {
			localStorage.setItem(key, value);
		} catch {
			// Storage unavailable: the choice holds for this page load only.
		}
		send(key, value);
	};
	const pickTheme = (choice: string) => {
		write(THEME_KEY, choice);
		if (native) menu.hidePopover();
		else open = false;
	};
	const step = (delta: number) => {
		const current = Number.parseInt(document.documentElement.dataset.textSize ?? '1', 10);
		const next = Math.max(MIN_SIZE, Math.min(MAX_SIZE, (Number.isFinite(current) ? current : 1) + delta));
		write(SIZE_KEY, String(next));
	};

	onMount(() => {
		// chat-theme.js marks the new buttons at a storage event. The values are those of the page, not of the storage:
		// a choice that the browser did not save also holds when this header mounts again.
		send(THEME_KEY, document.documentElement.dataset.themeChoice);
		send(SIZE_KEY, document.documentElement.dataset.textSize);
		if (native && menu.hasAttribute('popover') && toggle.hasAttribute('popovertarget')) return;
		native = false;
		const onClick = (event: MouseEvent) => {
			const target = event.target as Node;
			if (open && !menu.contains(target) && !toggle.contains(target)) open = false;
		};
		const onKey = (event: KeyboardEvent) => {
			if (event.key === 'Escape' && open) {
				open = false;
				toggle.focus();
			}
		};
		document.addEventListener('click', onClick);
		document.addEventListener('keydown', onKey);
		return () => {
			document.removeEventListener('click', onClick);
			document.removeEventListener('keydown', onKey);
		};
	});
</script>

<div class="theme-pop-wrap">
	<button
		bind:this={toggle}
		type="button"
		class="icon-btn"
		data-theme-toggle
		popovertarget={native ? 'chat-theme-menu' : undefined}
		aria-expanded={native ? undefined : String(open)}
		aria-controls="chat-theme-menu"
		aria-label={menuLabel}
		title={menuLabel}
		onclick={native ? undefined : (event) => {
			event.stopPropagation();
			open = !open;
		}}><svg class="i" aria-hidden="true"><use href="#palette" /></svg></button
	>
	<div bind:this={menu} id="chat-theme-menu" class="theme-pop" role="region" aria-label={menuLabel}
		popover={native ? 'auto' : undefined} hidden={!native && !open}>
		<button type="button" class="theme-choice" data-theme-choice="auto" aria-pressed="false" onclick={() => pickTheme('auto')}>
			<span class="theme-swatch swatch-auto" aria-hidden="true"></span><span class="theme-choice-text"
				><b>Auto (Phone)</b><small>Torch Light / Statue Dark</small></span
			>
		</button>
		{#each THEMES as [value, label] (value)}
			<button type="button" class="theme-choice" data-theme-choice={value} aria-pressed="false" onclick={() => pickTheme(value)}>
				<span class="theme-swatch swatch-{value}" aria-hidden="true"></span><span class="theme-choice-text"><b>{label}</b></span>
			</button>
		{/each}
		{#if includePush}
			<div class="menu-sep" aria-hidden="true"></div>
			<div id="push-control" class="push-control" data-push-control>
				<button id="push-toggle" type="button" class="push-switch-row" role="switch" aria-checked="false" disabled>
					<span class="push-switch-text"><b>Notifications</b><small id="push-status">Checking...</small></span>
					<span class="switch-track" aria-hidden="true"><span class="switch-thumb"></span></span>
				</button>
			</div>
		{/if}
	</div>
</div>
<div class="size-ctrl" role="group" aria-label="Text size">
	<button class="size-btn" type="button" data-size-dec aria-label="Smaller text" onclick={() => step(-1)}>A&minus;</button>
	<span class="size-sep" aria-hidden="true"></span>
	<button class="size-btn plus" type="button" data-size-inc aria-label="Larger text" onclick={() => step(1)}>A+</button>
</div>
