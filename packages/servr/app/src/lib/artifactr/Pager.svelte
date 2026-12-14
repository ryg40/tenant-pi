<script lang="ts">
	let { page, pages, select }: { page: number; pages: number; select: (page: number) => void } = $props();
</script>

<nav class="pager" aria-label="Artifact pages">
	<button type="button" class="row-action" disabled={page <= 1} onclick={() => select(page - 1)}>Previous</button>
	<span aria-live="polite">Page {page} of {pages}</span>
	<button type="button" class="row-action" disabled={page >= pages} onclick={() => select(page + 1)}>Next</button>
</nav>
