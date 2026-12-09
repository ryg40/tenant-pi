<script lang="ts">
	// The edit control of one key of a settings file (control_html of configuratr_page.py): a form whose Review sends
	// the change to the preview. The field starts at the value of the file.
	import { settingsBody, type ChangeBody, type ConfiguratrControl, type EditKind } from '../client/configuratr.ts';

	let {
		harness,
		control,
		value,
		levels,
		onReview
	}: {
		harness: string;
		control: ConfiguratrControl;
		value: unknown;
		levels: readonly string[];
		onReview: (body: ChangeBody) => void;
	} = $props();

	// The page draws a control again (a new component) after each save, so the first value is the one of the file.
	const kind = $derived(control.kind as EditKind);
	const ident = $derived(`cfg-${harness}-${control.key}`);

	function initial(): string {
		const kind = control.kind;
		if (kind === 'bool') return typeof value === 'boolean' ? JSON.stringify(value) : 'true';
		if (kind === 'choice') {
			const choices = control.choices ?? [];
			return typeof value === 'string' ? value : (choices[0] ?? '');
		}
		if (kind === 'int') return typeof value === 'number' && Number.isInteger(value) ? String(value) : '';
		if (kind === 'text') return typeof value === 'string' ? value : '';
		if (kind === 'list') {
			return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string').join('\n') : '';
		}
		return '';
	}

	let raw = $state(initial());
	let entry = $state('');

	// A choice key with a value outside its list keeps that value as an option.
	const choices = $derived.by(() => {
		const list = [...(control.choices ?? [])];
		if (typeof value === 'string' && !list.includes(value)) list.push(value);
		return list;
	});
	const names = $derived(
		value !== null && typeof value === 'object' && !Array.isArray(value) ? Object.keys(value).sort() : []
	);

	function submit(event: SubmitEvent) {
		event.preventDefault();
		onReview(settingsBody(harness, control.key, kind, raw, entry));
	}
</script>

<form class="cfg-edit" data-file={harness} data-key={control.key} data-kind={kind} onsubmit={submit}>
	{#if kind === 'list'}
		<label class="cfg-sr" for={ident}>New value of {control.key}, one item on each line</label>
		<textarea id={ident} name="value" rows="4" spellcheck="false" bind:value={raw}></textarea>
	{:else if kind === 'levels'}
		<label class="cfg-sr" for={ident}>Model name of the entry</label>
		<label class="cfg-sr" for="{ident}-level">Thinking level of the entry</label>
		<input
			id={ident}
			name="entry"
			type="text"
			maxlength="200"
			autocomplete="off"
			spellcheck="false"
			placeholder="model name"
			list="{ident}-names"
			bind:value={entry}
		/>
		<datalist id="{ident}-names">
			{#each names as name (name)}
				<option value={name}></option>
			{/each}
		</datalist>
		<select id="{ident}-level" name="value" bind:value={raw}>
			<option value="">remove the entry</option>
			{#each levels as level (level)}
				<option value={level}>{level}</option>
			{/each}
		</select>
	{:else}
		<label class="cfg-sr" for={ident}>New value of {control.key}</label>
		{#if kind === 'bool'}
			<select id={ident} name="value" bind:value={raw}>
				<option value="true">true</option>
				<option value="false">false</option>
			</select>
		{:else if kind === 'choice'}
			<select id={ident} name="value" bind:value={raw}>
				{#each choices as choice (choice)}
					<option value={choice}>{choice}</option>
				{/each}
			</select>
		{:else if kind === 'int'}
			<!-- The text of the field, not a number: the body sends a wrong value as typed, as configuratr.js does. -->
			<input
				id={ident}
				name="value"
				type="number"
				min={control.low}
				max={control.high}
				step="1"
				inputmode="numeric"
				value={raw}
				oninput={(event) => (raw = event.currentTarget.value)}
			/>
		{:else}
			<input
				id={ident}
				name="value"
				type="text"
				maxlength="200"
				autocomplete="off"
				spellcheck="false"
				bind:value={raw}
			/>
		{/if}
	{/if}
	<button type="submit">Review</button>
</form>
