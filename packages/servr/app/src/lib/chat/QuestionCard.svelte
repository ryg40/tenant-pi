<script lang="ts">
	// The question card of a waiting row: the markup of createQuestionCard (chat-cards.js), drawn from a CardState.
	import { text, type CardState, type Question, type QuestionOption } from './cards.ts';

	let { card, openThread }: { card: CardState; openThread?: (event: MouseEvent) => void } = $props();

	let tick = $state(0);
	$effect(() => card.subscribe(() => (tick += 1)));
	const now = <T,>(read: () => T): T => (tick, read());

	const questions = card.list;
	const multi = (q: Question) => q.multi_select === true;
	const optionsOf = (q: Question): QuestionOption[] => (Array.isArray(q.options) ? (q.options as QuestionOption[]) : []);
	const isOption = (option: unknown): option is QuestionOption => Boolean(option) && typeof option === 'object';
	const showFoot = card.interactive || questions.some(multi) || Boolean(card.threadHref);
	const turn = $derived(now(() => card.turn == null ? undefined : String(card.turn)));
</script>

{#snippet title(q: Question, index: number)}
	<h4 class={index === 0 ? '' : 'q-next'}>
		{#if text(q.header)}<span class="tag">{text(q.header)}</span>{/if}{text(q.question)}
	</h4>
	{#if multi(q) && card.interactive}
		<p class={index === 0 ? 'q-sub-hint in-head' : 'q-sub-hint'}>Pick one or more options.</p>
	{/if}
{/snippet}

<!-- No white space between the parts: the markup equals the one of chat-cards.js. -->
{#snippet body(option: QuestionOption)}
	<span class="opt-body"
		><b class="opt-label">{text(option.label)}</b>{#if text(option.description)}<small class="opt-desc">{text(option.description)}</small
			>{/if}{#if text(option.preview)}<pre class="out shade">{text(option.preview)}</pre>{/if}</span
	>
{/snippet}

<section
	class="q q-inline"
	aria-label="Question card"
	data-q-readonly={card.interactive ? 'false' : 'true'}
	data-q-address={card.address || undefined}
	data-q-item={card.item || undefined}
	data-q-turn={turn}
	data-q-agent={card.agent || undefined}
	aria-busy={card.interactive ? String(now(() => card.phase === 'sending')) : undefined}
>
	<div class="q-head">
		<p class="q-eyebrow">
			<span class="q-lamp" aria-hidden="true"><svg class="i" aria-hidden="true"><use href="#q" /></svg></span><b>Asks you</b
			>{#if questions.length > 1}<span class="q-count">{questions.length} questions</span>{/if}
		</p>
		{#if questions.length > 0}{@render title(questions[0], 0)}{/if}
	</div>
	{#if !card.interactive}
		<p class={card.agent === 'pi' || card.agent === 'pi-bolt' ? 'q-ro-banner q-ro-pi' : 'q-ro-banner'}>
			<svg class="i" aria-hidden="true"><use href="#term" /></svg>{card.readOnlyNote}
		</p>
	{/if}
	{#each questions as q, qIndex (qIndex)}
		{#if qIndex > 0}{@render title(q, qIndex)}{/if}
		{#if card.interactive}
			<ol
				class={multi(q) ? 'opts multi' : 'opts'}
				role={multi(q) ? 'group' : 'radiogroup'}
				aria-label={text(q.header) || text(q.question) || `Question ${qIndex + 1}`}
			>
				{#each optionsOf(q) as option, place (place)}
					{#if isOption(option)}
						<li class="opt-item">
							<button
								type="button"
								class={now(() => card.isPicked(qIndex, place)) ? 'opt picked' : 'opt'}
								role={multi(q) ? 'checkbox' : 'radio'}
								aria-checked={String(now(() => card.isPicked(qIndex, place)))}
								data-q-index={qIndex}
								data-opt-index={place}
								disabled={now(() => card.optionDisabled())}
								onclick={() => card.pick(qIndex, place)}
							>
								<span class="pick" aria-hidden="true"></span>{@render body(option)}<kbd class="opt-key">{place + 1}</kbd>
							</button>
						</li>
					{/if}
				{/each}
			</ol>
			{#if card.offersText}
				<textarea
					class="q-other"
					class:q-other-off={now(() => typeof card.picks[qIndex] === 'number')}
					rows="2"
					placeholder={multi(q) ? 'Other (optional)' : 'Other'}
					aria-label={questions.length > 1 ? `Other answer to question ${qIndex + 1}` : 'Other answer'}
					readonly={now(() => card.optionDisabled())}
					value={now(() => card.typed[qIndex])}
					oninput={(event) => card.setText(qIndex, event.currentTarget.value)}
				></textarea>
			{/if}
		{:else}
			<ol class="opts opts-ro">
				{#each optionsOf(q) as option, place (place)}
					{#if isOption(option)}
						<li class="opt opt-ro"><span class="opt-marker" aria-hidden="true">{place + 1}.</span>{@render body(option)}</li>
					{/if}
				{/each}
			</ol>
		{/if}
	{/each}
	{#if showFoot}
		<div class="q-foot">
			{#if card.interactive}
				<div class="q-actions">
					<button type="button" class="q-send" disabled={now(() => card.sendDisabled())} onclick={() => card.send()}>
						{now(() => card.sendLabel)}
					</button>
				</div>
			{:else if questions.some(multi)}
				<div class="q-actions"><span class="q-multi-note">More than one option can be picked.</span></div>
			{/if}
			{#if card.threadHref}
				<a class="q-thread-link" href={card.threadHref} onclick={openThread}>Open thread<svg class="i" aria-hidden="true"><use href="#chev" /></svg></a>
			{/if}
			{#if card.interactive}
				<p class="q-status" role="status" hidden={!now(() => card.status)} data-tone={now(() => card.tone) || undefined}>
					{now(() => card.status)}
				</p>
			{/if}
		</div>
	{/if}
</section>
