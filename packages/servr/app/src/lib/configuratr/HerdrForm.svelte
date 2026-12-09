<script lang="ts">
	// One edit form of the Herdr role table (herdr_html of configuratr_page.py): a cell of a role and a harness, or a
	// reviewer slot. The model and the thinking level start at the entry that the form names, as in configuratr.js.
	import { untrack } from 'svelte';
	import {
		herdrBody,
		herdrCurrent,
		type ChangeBody,
		type ConfiguratrChoices,
		type ConfiguratrHerdrEntry,
		type ConfiguratrInventory
	} from '../client/configuratr.ts';

	let {
		kind,
		choices,
		labels,
		current,
		onReview
	}: {
		kind: 'cell' | 'slot';
		choices: ConfiguratrChoices;
		labels: ConfiguratrInventory['harnessLabels'];
		current: readonly ConfiguratrHerdrEntry[];
		onReview: (body: ChangeBody) => void;
	} = $props();

	const ident = $derived(`cfg-herdr-${kind}`);
	const label = (harness: string) => (labels as Record<string, string>)[harness] ?? harness;

	// The page draws the form again after each save; the first choice of each list is the start value.
	let role = $state(untrack(() => choices.herdrRoles[0] ?? ''));
	let slot = $state(untrack(() => choices.herdrSlots[0] ?? ''));
	let harness = $state(untrack(() => choices.herdrHarnesses[0] ?? ''));
	let model = $state('');
	let thinking = $state('');
	let action = $state('set');

	// The fill: the model and the thinking level of the chosen cell or slot; a slot also takes its harness.
	function fill() {
		const found = herdrCurrent(current, kind, { role, harness, slot });
		model = found?.model ?? '';
		thinking = found?.thinking ?? '';
		if (kind === 'slot' && found?.harness) harness = found.harness;
	}
	fill();

	// A change of the role, the slot or (cell form) the harness takes the new value first, then fills the fields.
	const refill = (set: (value: string) => void) => (event: Event & { currentTarget: HTMLSelectElement }) => {
		set(event.currentTarget.value);
		fill();
	};

	function submit(event: SubmitEvent) {
		event.preventDefault();
		onReview(herdrBody(kind, { role, slot, harness, model, thinking, action }));
	}
</script>

<form class="cfg-edit cfg-herdr" data-file="herdr" data-key="roles" data-kind={kind} onsubmit={submit}>
	<h3>{kind === 'cell' ? 'Change a role cell' : 'Change a reviewer slot'}</h3>
	<div class="cfg-fields">
		{#if kind === 'cell'}
			<label
				>Role <select name="role" id="cfg-herdr-cell-role" bind:value={role} onchange={refill((value) => (role = value))}>
					{#each choices.herdrRoles as value (value)}<option {value}>{value}</option>{/each}
				</select></label
			>
		{:else}
			<label
				>Slot <select name="slot" id="cfg-herdr-slot-number" bind:value={slot} onchange={refill((value) => (slot = value))}>
					{#each choices.herdrSlots as value (value)}<option {value}>{value}</option>{/each}
				</select></label
			>
		{/if}
		<label
			>Harness <select
				name="harness"
				id="{ident}-harness"
				bind:value={harness}
				onchange={kind === 'cell' ? refill((value) => (harness = value)) : undefined}
			>
				{#each choices.herdrHarnesses as value (value)}<option {value}>{label(value)}</option>{/each}
			</select></label
		>
		<label
			>Model <input
				name="model"
				id="{ident}-model"
				type="text"
				maxlength="200"
				autocomplete="off"
				spellcheck="false"
				bind:value={model}
			/></label
		>
		<label
			>Thinking <select name="thinking" id="{ident}-thinking" bind:value={thinking}>
				<option value="">not set</option>
				{#each choices.levels as value (value)}<option {value}>{value}</option>{/each}
			</select></label
		>
		<label
			>Action <select name="action" id="{ident}-action" bind:value={action}>
				<option value="set">Set</option>
				<option value="remove">Remove</option>
			</select></label
		>
	</div>
	<button type="submit">Review</button>
</form>
