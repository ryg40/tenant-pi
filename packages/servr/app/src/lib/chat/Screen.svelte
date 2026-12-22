<script lang="ts">
	import { onMount } from 'svelte';
	import { record } from './transcript.ts';
	import { text } from './cards.ts';

	let { address, close }: { address: string; close: () => void } = $props();
	let modal: HTMLDialogElement;
	let screen = $state('');
	let status = $state('');
	let loading = $state(false);
	let login = $state(false);
	const controller = new AbortController();
	async function read() {
		loading = true;
		screen = '';
		login = false;
		status = 'Reading the screen…';
		try {
			const reply = await fetch('/chat/screen/' + address, { cache: 'no-store', signal: controller.signal });
			login = reply.status === 401;
			const body = record(await reply.json());
			if (!reply.ok || typeof body?.text !== 'string' || (body.address && body.address !== address)) {
				status = text(record(body?.error)?.message) || 'Cannot read the screen.';
				return;
			}
			screen = body.text;
			status = body.cut ? 'Read-only snapshot (cut short)' : 'Read-only snapshot';
		} catch {
			status = 'Cannot read the screen.';
		} finally {
			loading = false;
		}
	}
	onMount(() => {
		modal.showModal();
		void read();
		return () => controller.abort();
	});
</script>

<dialog class="snapshot" aria-label="Screen" bind:this={modal} onclose={close}>
	<header>
		<b>Screen · {address}</b>
		<button class="bevel" disabled={loading} onclick={read}>Refresh</button>
		<button class="bevel" onclick={() => modal.close()}>Close</button>
	</header>
	<p role="status">{status} {#if login}<a href="/login?next=%2Fchat" data-sveltekit-reload>Log in</a>{/if}</p>
	<pre>{screen}</pre>
</dialog>
