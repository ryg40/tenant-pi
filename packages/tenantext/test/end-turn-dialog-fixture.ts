import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { TestContext } from "node:test";

export const detailed = `The notes are ready.

---

## Owner

- **[A]** Decide: Publish now or wait.
- **[B]** Do: Open the account.
- **[C]** Decide: Pick a design. This needs a grilling round (\`/grill-me\`).

## Agent

- **[D]** Check the notes.
- **[E]** *After approval:* Publish the notes.`;

/** A report with one Owner row and its two context bullets. `condition` is empty or `*<condition>:* `. */
export const decide = (condition: string) => `Work waits.\n\n---\n\n## Owner\n\n- **[A]** ${condition}Decide: Publish the notes now.
    - The notes are the release notes of the kit.
    - A yes publishes them.`;

/** A report whose only row is a `Do` row that waits, so no question reminder is due. `second` is its second bullet. */
export const waitingDo = (second: string, step = "Start the runner.") => `Work waits.\n\n---\n\n## Owner\n\n- **[A]** *After the review:* Do: ${step}
    - The runner checks the editor.
    - ${second}`;

/** `detailed` with an empty line inside its action block: no program can read the last row. */
export const broken = detailed.replace("\n- **[E]**", "\n\n- **[E]**");

/** An ordinary answer: its heading `Next` makes it no report, also below a rule line. */
export const ordinary = "All tests passed.\n\n---\n\n## Next\n\nRead the docs.";

export function coordinator(t: TestContext) {
  const home = mkdtempSync(join(tmpdir(), "end-turn-dialog-"));
  t.after(() => rmSync(home, { recursive: true, force: true }));
  mkdirSync(join(home, "dummies-skill"));
  writeFileSync(join(home, "dummies-skill/state.json"), JSON.stringify({ pi: "on", claude: "on" }));
  writeFileSync(join(home, "hc"), `#!/bin/sh\necho '{"state":"live","labels":{"skill.role":"coordinator"}}'\n`, { mode: 0o700 });
  return { HOME: home, PATH: `${home}:${process.env.PATH}`, XDG_CONFIG_HOME: home, HC_TERMINAL_ID: "fixture" };
}
