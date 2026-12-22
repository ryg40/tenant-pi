<script lang="ts">
	// The control of one cell by the kind of its value: a switch, a dropdown, a number, a text, the tool set, a list of
	// chips or a cell of the Herdr role table. It shows `value` (the draft) and reports each change; it saves nothing.
	import type { ConfiguratrHarness } from '../client/configuratr.ts';
	import { emptyRole, type DraftValue } from './drafts.ts';
	import type { Control, RoleValue } from './matrix.ts';

	let {
		control,
		value,
		label,
		harnesses = [],
		removable = false,
		disabled = false,
		onchange
	}: {
		control: Control;
		value: DraftValue;
		label: string;
		// The harnesses of the edition with the thinking levels of a role cell (the inventory answer).
		harnesses?: readonly ConfiguratrHarness[];
		// The file holds an entry that a role control can remove.
		removable?: boolean;
		disabled?: boolean;
		onchange: (value: DraftValue) => void;
	} = $props();

	let adding = $state('');
	const items = $derived(Array.isArray(value) ? (value as readonly string[]) : []);
	const role = $derived((value as RoleValue | null) ?? emptyRole(control));
	// The levels that Herdr runs as given for the harness of the cell. A lower level runs as `lowest`, or Herdr refuses it.
	const harness = $derived(control.kind === 'role' && typeof control.harness === 'string' ? control.harness : role.harness);
	const facts = $derived(harnesses.find(({ id }) => id === harness));
	const levels = $derived(control.kind === 'role' ? control.levels.filter((level) => facts?.levels.includes(level) ?? true) : []);
	const lowered = (level: string) => {
		const at = control.kind === 'role' ? control.levels.indexOf(level) : -1;
		return !!facts?.lowest && at >= 0 && control.kind === 'role' && at < control.levels.indexOf(facts.lowest);
	};

	function add(event: SubmitEvent) {
		event.preventDefault();
		const item = adding.trim();
		if (item && !items.includes(item)) onchange([...items, item]);
		adding = '';
	}
</script>

{#snippet text(current: string, name: string, change: (next: string) => void)}
	<input
		type="text"
		maxlength="200"
		autocomplete="off"
		spellcheck="false"
		aria-label={name}
		{disabled}
		value={current}
		oninput={(event) => change(event.currentTarget.value)}
	/>
{/snippet}

{#if control.kind === 'switch'}
	<button
		type="button"
		role="switch"
		class="cfm-switch"
		aria-checked={value === true}
		aria-label={label}
		{disabled}
		onclick={() => onchange(value !== true)}
	>
		<span class="cfm-track"></span>{value === true ? 'ON' : value === false ? 'OFF' : 'unset'}
	</button>
{:else if control.kind === 'choice'}
	<select
		aria-label={label}
		{disabled}
		value={typeof value === 'string' ? value : ''}
		onchange={(event) => onchange(event.currentTarget.value)}
	>
		{#if typeof value !== 'string'}
			<option value="" disabled>not set</option>
		{:else if !control.options.includes(value)}
			<option {value} disabled>{value}</option>
		{/if}
		{#each control.options as option (option)}<option value={option}>{option}</option>{/each}
	</select>
{:else if control.kind === 'number'}
	<input
		type="number"
		class="cfm-number"
		min={control.low}
		max={control.high}
		placeholder={control.placeholder}
		step="1"
		inputmode="numeric"
		aria-label={label}
		{disabled}
		value={String(value ?? '')}
		oninput={(event) => onchange(event.currentTarget.value)}
	/>
	{#if control.low !== undefined && control.high !== undefined}
		<span class="cfm-small">{control.low} to {control.high}</span>
	{/if}
{:else if control.kind === 'text'}
	{@render text(String(value ?? ''), label, onchange)}
{:else if control.kind === 'tools'}
	{@const locked = control.locked.filter((option) => !items.includes(option))}
	<fieldset class="cfm-tools" {disabled}>
		<legend class="cfm-sr">{label}</legend>
		{#each control.options as option (option)}
			<label>
				<input
					type="checkbox"
					disabled={locked.includes(option)}
					checked={items.includes(option)}
					onchange={(event) => {
						const on = event.currentTarget.checked;
						onchange(control.options.filter((one) => (one === option ? on : items.includes(one))));
					}}
				/>
				{option}
			</label>
		{/each}
	</fieldset>
	{#if locked.length}
		<p class="cfm-small">Servr cannot enable these extension tools. The file has only their minus entries: {locked.map((name) => '-' + name).join(', ')}.</p>
	{/if}
{:else if control.kind === 'list'}
	<ul class="cfm-chips" aria-label={label}>
		{#each items as item, index (index)}
			<li>
				<span>{item}</span><button
					type="button"
					class="cfm-remove"
					aria-label="Remove {item}"
					{disabled}
					onclick={() => onchange(items.filter((_, at) => at !== index))}>✕</button
				>
			</li>
		{:else}
			<li class="cfm-small">No item</li>
		{/each}
	</ul>
	<form class="cfm-add" onsubmit={add}>
		<input type="text" maxlength="200" autocomplete="off" spellcheck="false" aria-label="New item of {label}" placeholder="new item" {disabled} bind:value={adding} />
		<button type="submit" class="cfm-btn" disabled={disabled || !adding.trim()}>Add</button>
	</form>
{:else if control.kind === 'role'}
	<div class="cfm-fields">
		{#if typeof control.harness !== 'string'}
			<label
				>Harness <select {disabled} value={role.harness} onchange={(event) => onchange({ ...role, harness: event.currentTarget.value })}>
					{#each control.harness as option (option)}<option value={option}>{option}</option>{/each}
				</select></label
			>
		{/if}
		<label class="cfm-wide">Model {@render text(role.model, `Model of ${label}`, (model) => onchange({ ...role, model }))}</label>
		<label
			>Thinking <select {disabled} value={role.thinking} onchange={(event) => onchange({ ...role, thinking: event.currentTarget.value })}>
				<option value="">not set</option>
				{#if role.thinking && !levels.includes(role.thinking)}
					<option value={role.thinking} disabled>{role.thinking} ({lowered(role.thinking) ? `runs as ${facts?.lowest}` : 'not supported'})</option>
				{/if}
				{#each levels as option (option)}<option value={option}>{option}</option>{/each}
			</select></label
		>
		{#if removable}
			<button type="button" class="cfm-btn" disabled={disabled || value === null} onclick={() => onchange(null)}>Remove entry</button>
		{/if}
	</div>
{/if}
