<script lang="ts">
	// The Chatr inbox (/chat) when `appPages` names `chat`. With no answer of the read, the page keeps the header of
	// Chatr and one line: "offline" with no network (the worker gave the cached shell), or the error of the read. The
	// offline page holds no pane text and no answer of the API.
	import Inbox from '../../lib/chat/Inbox.svelte';
	import '../../lib/chat/inbox.css';

	let { data } = $props();
	const title = document.title;
	const loginHref = '/login?next=' + encodeURIComponent('/chat');
</script>

<main class="chat" id="main" tabindex="-1">
	{#if data.first.ok}
		<Inbox first={data.first.value} />
	{:else}
		<div id="chat" class="chat chat-inbox-view" data-queue="false">
			<header class="head app-head">
				<h2 class="host-title">{title}</h2>
				<span class="gap"></span>
			</header>
			<div class="screen-body">
				<div class="col inbox-pad">
					{#if data.first.error.kind === 'network'}
						<p id="chat-offline" class="inbox-notice" role="status">offline</p>
					{:else if data.first.error.kind === 'login'}
						<p class="inbox-notice" role="status"><a href={loginHref} data-sveltekit-reload>Log in</a> to see the panes.</p>
					{:else if data.first.error.kind === 'version'}
						<p class="inbox-notice" role="status">A new version of the page loads.</p>
					{:else}
						<p class="inbox-notice" role="status">Cannot read the pane list: {data.first.error.message}</p>
					{/if}
					{#if data.first.error.kind !== 'login'}
						<a class="bevel" href="/chat" data-sveltekit-reload>Retry</a>
					{/if}
				</div>
			</div>
		</div>
	{/if}
</main>
