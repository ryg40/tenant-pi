<script lang="ts">
	// The skills table (skills_html of configuratr_page.py). With the version token of the local address, each harness
	// cell is a box and each harness head has a box for all: Review sends each box that differs from the page to the
	// skills preview, with the version of the page. A locked box shows its note and Save cannot change it.
	import { untrack } from 'svelte';
	import type { ConfiguratrInventory, ConfiguratrSkill, SkillChange } from '../client/configuratr.ts';

	type Harness = 'claude' | 'pi' | 'agy';
	const HARNESSES: readonly Harness[] = ['claude', 'pi', 'agy'];

	let {
		skills,
		labels,
		version,
		skillsOff,
		onReview
	}: {
		skills: readonly ConfiguratrSkill[];
		labels: ConfiguratrInventory['harnessLabels'];
		version: string | null;
		skillsOff: string | null;
		onReview: (changes: SkillChange[], version: string) => void;
	} = $props();

	// Why Save cannot change a cell, or null. A harness that the lock notes do not name is locked (no state).
	const lockNote = (skill: ConfiguratrSkill, harness: Harness): string | null => {
		const locks = skill.locks ?? {};
		return harness in locks ? (locks[harness] ?? null) : 'No state of this cell.';
	};

	// The boxes: the state of each cell, keyed by the skill path. The page draws the table again after a save.
	const boxes: Record<string, Record<Harness, boolean>> = $state(
		untrack(() => Object.fromEntries(skills.map((skill) => [skill.path, { ...skill.links }])))
	);
	const open = (harness: Harness) => skills.filter((skill) => !lockNote(skill, harness));

	const allState = (harness: Harness) => {
		const cells = open(harness);
		const on = cells.filter((skill) => boxes[skill.path][harness]).length;
		return { disabled: cells.length === 0, checked: cells.length > 0 && on === cells.length, mixed: on > 0 && on < cells.length };
	};

	function setAll(harness: Harness, on: boolean) {
		for (const skill of open(harness)) boxes[skill.path][harness] = on;
	}

	// The DOM property `indeterminate` of a box for all.
	function mixed(node: HTMLInputElement, value: boolean) {
		node.indeterminate = value;
		return {
			update(next: boolean) {
				node.indeterminate = next;
			}
		};
	}

	function submit(event: SubmitEvent) {
		event.preventDefault();
		if (!version) return;
		const changes: SkillChange[] = [];
		for (const skill of skills) {
			for (const harness of HARNESSES) {
				if (lockNote(skill, harness)) continue;
				const on = boxes[skill.path][harness];
				if (on !== skill.links[harness]) changes.push({ skill: skill.path, harness, on });
			}
		}
		onReview(changes, version);
	}
</script>

{#snippet table(edit: boolean)}
	<div class="cfg-scroll">
		<table class="cfg-table cfg-skills-table">
			<thead>
				<tr>
					<th scope="col" class="cfg-skill">Skill</th>
					<th scope="col" class="cfg-desc">Description</th>
					{#each HARNESSES as harness (harness)}
						<th scope="col" class="cfg-mark">
							<span>{labels[harness]}</span>
							{#if edit}
								{@const all = allState(harness)}
								<input
									type="checkbox"
									class="cfg-all"
									data-harness={harness}
									aria-label="Select all for {labels[harness]}"
									disabled={all.disabled}
									checked={all.checked}
									use:mixed={all.mixed}
									onchange={(event) => setAll(harness, event.currentTarget.checked)}
								/>
							{/if}
						</th>
					{/each}
				</tr>
			</thead>
			<tbody>
				{#each skills as skill (skill.path)}
					<tr data-skill={skill.path}>
						<td class="cfg-skill"><a href="#{skill.explain}">{skill.name}</a><span class="cfg-sub">{skill.path}</span></td>
						<td class="cfg-desc">{skill.description}</td>
						{#each HARNESSES as harness (harness)}
							{#if !edit}
								{#if skill.links[harness]}
									<td class="cfg-mark cfg-yes">yes</td>
								{:else}
									<td class="cfg-mark cfg-no">no</td>
								{/if}
							{:else}
								{@const note = lockNote(skill, harness)}
								{@const label = `${skill.name} for ${labels[harness]}`}
								{#if note}
									<td class="cfg-mark cfg-locked" title={note}>
										<input
											type="checkbox"
											class="cfg-switch"
											data-harness={harness}
											aria-label="{label}, locked: {note}"
											disabled
											checked={skill.links[harness]}
										/><span class="cfg-lock" aria-hidden="true">locked</span>
									</td>
								{:else}
									{@const hint = skill.hints?.[harness] ?? null}
									<td class="cfg-mark" title={hint ?? undefined}>
										<input
											type="checkbox"
											class="cfg-switch"
											data-harness={harness}
											aria-label={hint ? `${label}: ${hint}` : label}
											bind:checked={boxes[skill.path][harness]}
										/>
									</td>
								{/if}
							{/if}
						{/each}
					</tr>
				{/each}
			</tbody>
		</table>
	</div>
{/snippet}

<p class="cfg-note">
	A mark says that a skill place of the harness holds this skill folder of the kit: a link to it, or the copy of a
	Walkr skill that the Walkr setup wrote. The places: <code>~/.claude/skills</code> for Claude Code;
	<code>~/.agents/skills</code>, the profile, its <code>skills</code> list and its local package entries for Pi;
	<code>~/.gemini/config/skills</code> for agy.
</p>
{#if version}
	<p class="cfg-note cfg-edit-note">
		Review lists each changed box with its link or settings entry; nothing changes before Save. For Claude Code and
		agy, Save removes or adds only a link into the kit, and keeps the off choice in the off record
		<code>~/.local/share/tenant-pi/skills-off.json</code>: <code>install.sh</code> and
		<code>scripts/kit_agy.py</code> link no skill that it names, and on takes the name out. For Pi, Save writes a
		<code>-</code> or <code>+</code> entry in the <code>skills</code> list of the profile settings, with a backup copy;
		an install keeps these entries. A locked box says why it cannot change here. A new session of the harness gets
		the change.
	</p>
	{#if skillsOff}
		<p class="cfg-note cfg-off-note">{skillsOff}</p>
	{/if}
	<form class="cfg-skills" data-version={version} onsubmit={submit}>
		{@render table(true)}
		<div class="cfg-skill-actions"><button type="submit">Review</button></div>
	</form>
{:else}
	{@render table(false)}
{/if}
