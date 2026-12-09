<script lang="ts">
	import type { AlertState } from './chrome.ts';

	let { alert, onRetry }: { alert: AlertState; onRetry: () => void } = $props();
</script>

<div class="cmp-alert" id="alert" role="alert" hidden={!alert.visible}>
	<p id="alertText">{alert.text}</p>
	<button
		type="button"
		id="resolve"
		class="btn-primary"
		hidden={!alert.hasPending}
		disabled={alert.busy}
		onclick={onRetry}
	>Retry the same request</button>
</div>
