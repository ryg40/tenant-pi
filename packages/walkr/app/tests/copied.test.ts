// The app keeps its own copy of the parts that it takes from the Servr app (packages/servr/app). This test compares
// each copy with its source, so a change of one side cannot pass unseen.
import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';

const read = (file: string) => readFileSync(new URL(file, import.meta.url), 'utf8');
const walkr = {
	pkg: read('../package.json'),
	vite: read('../vite.config.ts'),
	css: read('../src/app.css'),
	appHtml: read('../src/app.html'),
	themeSwitch: read('../src/lib/ThemeSwitch.svelte')
};
const servr = {
	pkg: read('../../../servr/app/package.json'),
	vite: read('../../../servr/app/vite.config.ts'),
	css: read('../../../servr/app/src/lib/app.css'),
	themeSwitch: read('../../../servr/app/src/lib/ThemeSwitch.svelte')
};

const plugin = (text: string) =>
	/const announcerStyle = \(\): Plugin => \(\{[\s\S]*?\n\}\);\n/.exec(text)?.[0].replace(/\b(?:servr|walkr)-announcer-style\b/g, 'announcer-style');
const announcerRule = (text: string) => /#svelte-announcer \{[^}]*\}/.exec(text)?.[0];
const themeKey = (text: string) => /const KEY = '([^']+)';/.exec(text)?.[1];
const themeChoices = (text: string) => /const THEME_CHOICES: readonly \[string, string\]\[\] = \[[\s\S]*?\n\t\];/.exec(text)?.[0];

describe('the parts copied from the Servr app', () => {
	it('pins each package at the version of the Servr app', () => {
		const ours = JSON.parse(walkr.pkg).devDependencies as Record<string, string>;
		const theirs = { ...JSON.parse(servr.pkg).devDependencies, ...JSON.parse(servr.pkg).dependencies } as Record<string, string>;
		expect(Object.keys(ours).length).toBeGreaterThan(0);
		for (const [name, version] of Object.entries(ours)) expect(version, name).toBe(theirs[name]);
	});

	it('keeps the announcer plugin and its style rule', () => {
		expect(plugin(walkr.vite)).toBeTruthy();
		expect(plugin(walkr.vite)).toBe(plugin(servr.vite));
		expect(announcerRule(walkr.css)).toBeTruthy();
		expect(announcerRule(walkr.css)).toBe(announcerRule(servr.css));
	});

	it('keeps the ThemeSwitch storage key and theme list in sync with the Servr copy and app.html', () => {
		expect(themeKey(walkr.themeSwitch)).toBe('human-review:theme');
		expect(themeKey(walkr.themeSwitch)).toBe(themeKey(servr.themeSwitch));
		expect(themeChoices(walkr.themeSwitch)).toBeTruthy();
		expect(themeChoices(walkr.themeSwitch)).toBe(themeChoices(servr.themeSwitch));
		const regexSource = /\/\^(\(\?:[^/]+)\$\//.exec(walkr.appHtml)?.[1];
		expect(regexSource).toBeTruthy();
		const pattern = new RegExp(`^${regexSource}$`);
		const values = [...(themeChoices(walkr.themeSwitch) ?? '').matchAll(/\['([^']+)',/g)].map((m) => m[1]);
		expect(values.length).toBeGreaterThan(0);
		for (const value of values) expect(pattern.test(value), value).toBe(true);
	});
});
