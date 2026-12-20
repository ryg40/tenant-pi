<script lang="ts">
	import { setContext } from 'svelte';
	import { page } from '$app/state';
	import ThemeSwitch from '../lib/ThemeSwitch.svelte';
	import {
		BAND_COUNTS_CONTEXT,
		createBandReader,
		isChatPath,
		sectionBadge,
		sectionGroups,
		sectionLinks,
		type BandContext,
		type BandCounts
	} from '../lib/client/shell.ts';
	import '../lib/app.css';

	let { data, children } = $props();

	// The list of sections comes from shell.ts; the session answer names the sections of the app (`appPages`).
	const links = $derived(sectionLinks(data.session.ok ? data.session.value.appPages : null, page.url.pathname));
	const groups = $derived(sectionGroups(links));
	const current = $derived(links.find((link) => link.current && link.soft));
	// A Chatr page keeps the band of the classic Chatr page: no theme list (Chatr has its own theme controller), hidden
	// on a phone and in the installed app (chat-desktop-band), and none on the serve host (the server writes the meta
	// servr-band in the head of that host).
	const chat = $derived(isChatPath(page.url.pathname));
	const noBand = document.querySelector('meta[name="servr-band"][content="none"]') !== null;

	// The count badges of the links (sectionBadge): read on load, every BAND_COUNTS_MS while the page is visible, at once
	// when it is shown again and when the Artifactr list asks (createBandReader). A failed read shows no badge.
	let counts = $state<BandCounts | null>(null);
	let reader: ReturnType<typeof createBandReader> | null = null;
	// The main Artifactr list marks its rows "New" from the same counts. Both Artifactr lists ask a read when their rows
	// change, and the main list when it opens (live.ts). Before the effect below starts the reader, no read is asked:
	// the start of the reader reads.
	setContext<BandContext>(BAND_COUNTS_CONTEXT, {
		counts: () => counts,
		refresh: () => void reader?.refresh(),
		sync: () => void reader?.sync()
	});
	$effect(() => {
		if (!data.session.ok || (chat && noBand)) {
			counts = null;
			return;
		}
		const band = createBandReader((next) => (counts = next));
		reader = band;
		const stop = band.start();
		return () => {
			stop();
			if (reader === band) reader = null;
		};
	});
</script>

<!-- Keep the fragment of a filtered Artifactr list or a Configuratr section. -->
<a class="skip-link" href="#main" onclick={(event) => {
	event.preventDefault();
	document.getElementById('main')?.focus();
}}>Skip to main content</a>
{#if !(chat && noBand)}
	<header class={chat ? 'band chat-desktop-band' : 'band'}>
		<a class="mark" href="/" data-sveltekit-reload>serv<span class="mark-r">r</span></a>
		<nav class="app-nav" aria-label="Sections">
			{#each groups as group (group.name)}
				<span class="nav-group" role="group" aria-label={group.name}>
					<span class="nav-label" aria-hidden="true">{group.name}</span>
					{#each group.links as item (item.id)}
						{@const badge = sectionBadge(item.id, counts)}
						{#if item.soft}
							<a href={item.href} aria-current={item.current ? 'page' : undefined}
								>{item.label}{#if badge}<span class="nav-count" role="img" aria-label={badge.label}>{badge.count}</span
									>{/if}</a
							>
						{:else}
							<a href={item.href} data-sveltekit-reload
								>{item.label}{#if badge}<span class="nav-count" role="img" aria-label={badge.label}>{badge.count}</span
									>{/if}</a
							>
						{/if}
					{/each}
				</span>
			{/each}
		</nav>
		{#if current}
			<span class="page-name">{current.label}</span>
		{/if}
		<span class="band-end">
			<span class="login-state">
				{#if data.session.ok}
					Signed in as {data.session.value.user}
				{:else if data.session.error.kind === 'login'}
					<a href="/login" data-sveltekit-reload>Log in</a>
				{:else}
					<span class="fail">Session unavailable</span>
				{/if}
			</span>
			{#if !chat}
				<ThemeSwitch />
			{/if}
			{#if data.session.ok}
				<a class="logout" href="/logout" data-sveltekit-reload>Log out</a>
			{/if}
		</span>
	</header>
{/if}

{#if chat && !page.error}
	{@render children()}
{:else}
	<div class="shell-main" id="main" tabindex="-1">
		{@render children()}
	</div>
{/if}
