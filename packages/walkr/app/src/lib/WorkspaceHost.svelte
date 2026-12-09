<script lang="ts">
	// Thin Svelte wrapper for the plain-JavaScript workspace parts (option stage, frames, Pickr overlay, A2UI preview
	// and decision panel, Feedback board, context folds and round links). Keeps every DOM ID that src/compare.js reads.
	import type { TabsState } from './chrome.ts';
	import OptionTabs from './OptionTabs.svelte';

	let { tabs, onSelectTab }: { tabs: TabsState; onSelectTab: (index: number) => void } = $props();
</script>

<p class="cmp-hint" id="hint">Select a session in the list.</p>
<div class="cmp-record" id="guide" hidden></div>
<div class="cmp-record" id="record" hidden></div>
<nav class="cmp-rounds" id="rounds" aria-label="Rounds of this comparison" hidden></nav>
<div id="aInfo" hidden></div>
<div id="aTabs" hidden></div>
<details class="cmp-context" id="context" hidden>
	<summary>Brief and answers</summary>
	<div class="cmp-context-body" id="contextBody"></div>
</details>
<details class="cmp-original" id="original" hidden>
	<summary id="originalLabel">Original text</summary>
	<pre class="cmp-text" id="originalText"></pre>
</details>
<OptionTabs {tabs} onSelect={onSelectTab} />
<div class="cmp-pickr-bar" id="pickrBar" hidden>
	<div class="cmp-pickr-hint" id="pickrHint"></div>
</div>
<div class="fb-work" id="feedbackWork" hidden></div>
<div class="cmp-work" id="work" hidden>
	<div id="aStage" hidden></div>
	<div class="cmp-stage" id="stage" hidden></div>
	<div class="cmp-decide" id="decide" hidden>
		<div class="cmp-pick" id="decision"></div>
	</div>
</div>
