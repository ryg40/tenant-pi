<script lang="ts">
	import { text } from './cards.ts';
	import type { Thread } from './thread.ts';
	import type { Line } from './transcript.ts';

	let { thread, snapshot, writable, busy, draft, status, working, reason }: {
		thread: Thread; snapshot: Line; writable: boolean; busy: boolean; draft: string;
		status: string; working: boolean; reason: string;
	} = $props();
	const cwd = $derived(text(snapshot.cwd));
	const reasons: Record<string, string> = {
		other_machine: 'The terminal is on another machine.',
		guessed: 'The bridge could not confirm the session.',
		no_record: 'The terminal has no session record.',
		no_session_file: 'Send the first prompt in the terminal.',
		unsupported_agent: 'The bridge does not support this agent.'
	};
	function keydown(event: KeyboardEvent) {
		if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229) return;
		event.preventDefault();
		if (!event.repeat && thread.shown?.snapshot === snapshot && writable && !busy) thread.prompt();
	}
</script>

<div class="dock">
	<div class="composer">
		<div class="chips">
			{#if text(snapshot.model)}<span><b>{text(snapshot.model)}</b></span>{/if}
			{#if text(snapshot.thinking)}<span>thinking: <b>{text(snapshot.thinking)}</b></span>{/if}
			{#if cwd}<span title={cwd}>folder: <b>{cwd.split(/[\\/]/).filter(Boolean).pop() || cwd}</b></span>{/if}
			<span>pane <b>{thread.address}</b></span>
		</div>
		{#if writable || draft}
			<textarea aria-label="Message" placeholder="Message…" rows="2" value={draft} readonly={!writable || busy}
				oninput={(event) => { if (thread.shown?.snapshot === snapshot) thread.edit(event.currentTarget.value); }} onkeydown={keydown}></textarea>
		{/if}
		<div class="send-bar">
			{#if writable}
				<span class="send-hint">Enter sends. Shift+Enter adds a line.</span>
				{#if working}<button class="bevel danger" disabled={busy} onclick={() => { if (thread.shown?.snapshot === snapshot) thread.stop(); }}>Stop</button>{/if}
				<button class="bevel primary send" aria-label="Send" title="Send" disabled={busy || !draft.trim()} onclick={() => { if (thread.shown?.snapshot === snapshot) thread.prompt(); }}>
					<svg class="i" aria-hidden="true"><use href="#up" /></svg>
				</button>
			{:else}
				<span>Read only. {Object.hasOwn(reasons, reason) ? reasons[reason] : reason || 'The bridge does not permit messages.'}</span>
			{/if}
		</div>
		{#if status}<div role="status">{status}</div>{/if}
	</div>
</div>
