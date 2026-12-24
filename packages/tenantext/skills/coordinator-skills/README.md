# coordinator-skills

`coordinator-skills` is one skill component of the kit. It ships skills for an agent that plans and coordinates work with the user: each skill is one directory with a `SKILL.md`, an `agents/openai.yaml` and a `CREDITS.md`.
The skills work the same in Claude Code and in Pi. One shipped copy serves both harnesses. <!-- edition:full-line -->

Each folder of this directory is one skill. `resources.skills` of `coordinator-skills` in `config/manifest.json` names the shipped ones. The `description` of each `SKILL.md` says when to use the skill, and its `CREDITS.md` names the upstream source and the license.

The separate [knowledge-skills component](../knowledge-skills/README.md) ships OpenKnowledge discovery, skill authoring and OKF guidance.

## Install

The core install of the kit loads each skill of the component in the profile.
`install.sh` of the kit links each skill into `~/.claude/skills/`. <!-- edition:full-line -->

For every session of a user, run the install script:

```sh
packages/tenantext/skills/coordinator-skills/install.sh
```

- The script links each skill directory into `~/.pi/agent/skills/` when `~/.pi/agent` exists.
  It also links each skill directory into `~/.claude/skills/` when `~/.claude` exists. <!-- edition:full-line -->
- A link points at the shipped directory. Do not move the kit after the install, or run the script again.
- It is safe to run again.
- A target that exists and is not a link stays as it is. The script reports it on standard error as `skipped: <path> exists and is not a link`. Move that copy away, then run the script again.
- `COORDINATOR_SKILLS_HOME` names another home directory. Use it for a test.

Start a new session, or run `/reload` in Pi, to load the skills.

`grilling`, `to-spec`, `to-tickets` and `context-swarm` on Pi use the tool `ask_user_question` of the extension `@juicesharp/rpiv-ask-user-question`. Its guidance file is `~/.config/rpiv-ask-user-question/config.json`. The settings template of the kit declares the extension. The kit does not write that file. Without the tool, the skill asks in plain text.

`to-spec` and `to-tickets` publish through the tracker contract `docs/agents/issue-tracker.md` of the repository. They need the token that the contract names.

`wayfinder` reads the tracker document `docs/agents/issue-tracker.md` of the repository. Without that file it stops. `wayfinder`, `research`, `prototype` and `catch-up` start Herdr panes with the kit skill `herdr`. They name OpenKnowledge through the `okknow` skill of the optional `okknow` module, and knowledge sources and review tools that the kit does not install: OpenViking, the LLM-WIKI tools of Pi, the `walkr` skill, `pidesktop` and an artifact server.

`/catch-up` walks you through project changes since your last typed message in this session. Use `-12h`, `-48hrs` or `-7d` for three scouts, or a ticket or branch for one thread. Add `full` for open ticket scores.
In `/catch-up pi astra medium with sonnet5.6 medium context-swarm -48hrs. What changed?`, the worker before `with` runs the process without a setup dialog.
The runner can also name an account of Claude Code, as in `claude1 fable5.2 medium`. <!-- edition:full-line -->
The model and level after `with` set the scouts. Without a runner, the coordinator runs the process. A final question adds one source search and an answer on the page. The coordinator closes its finished task panes and makes only ticket changes you accept. `/catch-up` needs Python 3 and Herdr. Ticket changes need the project tracker document and access. Without Walkr Feedback it asks through the question tool or in chat. Pi loads `prompts/catch-up.md` through the package. For handoff use `/handoff_coordinator`. After updating, run the installer again. Remove any old `get-status` link left in a harness skill folder.
Check the skill folder of Claude Code first. <!-- edition:full-line -->

`context-swarm` gathers facts about one subject in read-only Herdr panes. A scout reads local sources and a researcher reads web sources. The session that runs the swarm checks the facts and writes `DIGEST.md` with the sources and gaps. Ask in free words or type `/context-swarm <words>`. For your own swarm, choose a plan if the model, thinking level or count is missing. For a swarm inside a task, the coordinator settles the limits with you before it starts the agent. It needs the kit skill `herdr`. Pi loads `prompts/context-swarm.md` through the package.
Claude Code and `agy` use the skill links of the installer (`--with agy` for `agy`). <!-- edition:full-line -->
For a review of maps and tickets, type `/context-swarm-review`.

`context-swarm-review` uses `context-swarm` for four scouts, or three without a tracker. The session reviews each map and ticket against what is built and judges scope creep. It makes only the tracker writes that the user approves. Its arguments set the scouts and the scope. It needs the kit skill `herdr`, and the tracker document with its token for the tracker part; Walkr Feedback of the optional `walkr` module is optional. It replaces `off-the-rails`; after an update, delete a link `off-the-rails` that an earlier install left in a skill folder of a harness. In Pi, the prompt `prompts/context-swarm-review.md` of this package names the `SKILL.md` to read, because Pi does not show the model a skill that only the user starts; `/skill:context-swarm-review` is the native form. Not verified: the prompt in a live Pi session.

`pr` names `pidesktop` for a screenshot. `show-me` names the `walkr` skill and `pidesktop` for the review of an HTML artifact. The kit does not install them. Without them, use the text forms and Mermaid.

`skill-doctor` grades the skills of the user from the local conversation history of the agent harnesses. It reads the session files read-only, runs `git`, needs Python 3, and writes its report to a new temporary directory. The report holds excerpts of transcripts: share it only on purpose. Its `CREDITS.md` names the upstream source.

`ponytail-audit` gives a one-time quality report of a folder, a package or the whole repository: bugs, security holes, load, missing tests, speed and code to delete. It changes no code. Each finding ends with `Proof: verified` or `Proof: inferred`. It comes from `DietrichGebert/ponytail`; its `CREDITS.md` names the changes. The kit does not ship the other `ponytail` skills or hooks.

`council` starts three Herdr reviewer panes, one model of each of three providers, on one fixed commit. It checks each result against the code and gives the findings to the user. In a fix council, it fixes the findings in scope and starts a fresh round until the council approves. It needs the kit skill `herdr` and a sign-in for each harness of the members. It comes from `t3dotgg/tstack`; its `CREDITS.md` names the changes. The command `/council` starts it in Pi through the prompt `prompts/council.md` of this package.
In Claude Code it starts through the skill link `~/.claude/skills/council`, and in `agy` through the skill link `~/.gemini/config/skills/council`, because each skill of `agy` is a slash command. <!-- edition:full-line -->
The name `/tenantext:council` exists only in a plugin whose skills `claude-code/build-skills.py` built ([the plugin build](../../README.md#claude-code-plugin)). The `agy` link exists only after `install.sh --with agy`, which needs one sign-in of `agy` first ([the agy module](../../../../docs/guides/modules.md#agy)). <!-- edition:full-line -->
Pi loads the prompt through the `tenantext` package entry (`package.json` `pi.prompts`), not as a manifest resource of `coordinator-skills`.

`bash-to-skills` finds the shell work that agents repeat across sessions and recommends what to package. Its script `scripts/analyze.py` reads the shell tool calls of the local Pi session files, read-only and offline, through the session parsers of `skill-doctor`, so it needs that skill beside it and Python 3.
It also reads the shell tool calls of the local Claude Code session files. <!-- edition:full-line -->
It counts four kinds of unit: a script file, an inline program, a chain of commands in one call, and a plain command. For each candidate it gives one recommendation by fixed counts: keep as script, save as script, make a skill, or add to a codemode MCP server. It writes `report.md` and `report.json` to a new temporary folder, or to `--out`, and no other file. The report holds shapes and counts with no argument value, and a credential-shaped part of a shape becomes `<redacted>`; it still names folders and session files, so keep it local. The skill creates no script, no skill and no tool: `TARGETS.md` gives the steps of each separate change, after the user names a candidate. The script folder that it reads is the one of the script rule of [bash-mode](../../README.md#bash-mode). The command `/bash-to-skills` starts it in Pi through the prompt `prompts/bash-to-skills.md` of this package.
In Claude Code it starts through the skill link `~/.claude/skills/bash-to-skills`. <!-- edition:full-line -->
Not verified: the command in a live session of each harness.

`fix-ci` repairs one failed CI check on a known commit, and `loop-on-ci` watches a branch and, when you ask for more than a watch, calls `fix-ci` until each required check is green. Both read GitHub and Forgejo through `fix-ci/scripts/ci.py`, so install the two together. The script needs Python 3.11 or later, `gh` with a sign-in for GitHub, and `GITEA_TOKEN` for a private Forgejo repository. It saves job logs in a new temporary folder; a log can hold private text. A call that asks for a repair allows commits and normal pushes to the named branch, and to no other.

`fix-merge-conflicts` resolves a stopped merge, rebase, cherry-pick or revert and checks that no change of either side got lost. It pushes nothing. `deslop` removes AI slop from the changes of the current branch and keeps the behavior.

These four skills come from `cursor/plugins`; each `CREDITS.md` names the changes. In Pi, start them in plain words or with `/skill:<name>`.

`tenant-design` picks the library for a UI component in React, Svelte or GPUI, and names inspiration sources for a style. Its step 0 reads one tier of the design preferences in the OpenViking folder `viking://user/<user>/memories/preferences/tenant-design/`, through the OpenViking tools of the session; without OpenViking it uses its own tables. For the options of a pick it names the `walkr-compare` skill of the Walkr module. The kit does not install OpenViking or fill that folder.

`dummies` keeps its log page through the `okknow` command of OpenKnowledge, and it reads the role of a pane from the `herdr` CLI. The core install has neither. Without the `okknow` command the report and the outcome block still work, and no log is written. The `okknow` command is the CLI of the optional kit module `okknow` (`install.sh --with okknow`; see [okknow](../../../../docs/guides/modules.md#okknow)): `dummies/scripts/page.py` needs three forms of it (`okknow --json read <page>`, `okknow write <page> - --summary <text>` with and without `--append`, and `okknow call edit -`), and without it the option `--file <path>` keeps the log in a local file that the user names. A fourth form, `okknow call exec`, only looks for the zone of another `DUMMIES` page: when it fails, the script asks for the zone. The two scripts of `dummies` need Python 3.11 or later and no package. [The `dummies` switch](#the-dummies-switch) says how to turn it on.

## The `dummies` readout

The report has two formats: `compact`, the default, and `detailed`. The command `state.py format compact|detailed` switches them for each harness; see [the switch](#the-dummies-switch).

Pi uses the compact report from `dummies/REPORT.md` and `dummies/LOG.md`: plain Markdown lines with no table and no code fence.
Claude Code and agy use the same compact report. <!-- edition:full-line -->
A `REPORT <n>` line, or an `OUTCOME` line at the end of the work, gives the result.
Normally about four item lines follow, without a count cap. Each item has a bold number in brackets, a state word and one short subject.
Item numbers restart at `1` in every report and outcome. They are not session-stable subject identifiers.
`Warning:` lines keep risks, failed checks and unverified limits visible.
`Next:` replaces the old `Open`. Its independent lowercase action labels restart at `a`, continuing after `z` as `aa`, `ab`, through `zz`, then `aaa`.
Its first action is the recommended next action, with its actor and any condition. An action label never identifies a numeric report subject.
`Next: None.` with a reason says that no safe next action exists.
One to three sentences of prose follow the block. URLs stay full and visible.
Compact report syntax 2, in section 6 of `dummies/REPORT.md`, defines the patterns, independent sequences and conservative next-prompt refusal rules.
Legacy uppercase syntax 1 and mixed reports give no suggestion. The reader never links actions to subjects by position.
The OpenKnowledge log keeps its Markdown labels and tables. Its label order remains `Important`, `Open`, `Next`, `Goal`. Existing entries and the switch behavior do not change.

The detailed report of `dummies/DETAILED.md` gives a human reader more text. Its first paragraph gives the result with the proof inside the sentence. A warning is a quote line. Numbered items follow in state sections (`## ✓ Done`, `## ✗ Failed`, `## » Running`, `## ! Blocked`, `## ? Not verified`), then a `---` line and the actions in `## Owner` (`Decide` and `Do` lines) and `## Agent`. The action labels are capital letters from `A` in one sequence over both sections. A complex decision needs a grilling round instead of a dialog. Detailed report syntax 2, in section 3 of `dummies/DETAILED.md`, defines the patterns for the next-prompt reader; the readers still read the `## Next` block of detailed report syntax 1 that older sessions write. In compact form, rule 8 of `DETAILED.md` also governs the dialog.

In both forms, each Owner row gets two context bullets directly below it, four spaces in. An Agent row gets them only for a short reference. They explain the names and what the answer starts or stops.
In Pi, the dialog shows only the row line without its condition.
The dialog of Claude Code does the same. <!-- edition:full-line -->
The reminder asks once for a rewrite when an Owner row has no bullets.
Pi fades the context text.
The Claude Code plugin fades it too. <!-- edition:full-line -->
Each bullet mark lines up with the first letter after the label.
In agy, the writer highlights the Owner action text with one inline code span. Any URL follows the span as plain text. agy sets its own indent and has no reminder. <!-- edition:full-line -->

The offline tests check that the example reports of `REPORT.md` and `LOG.md` follow compact report syntax 2, and that the examples of `DETAILED.md` follow detailed report syntax 2.
Not verified: model compliance and live terminal rendering in any harness.

## The `dummies` switch

`dummies` is off until the user turns it on, one time for each harness.
The three words are the same in both harnesses. <!-- edition:full-line -->

| Harness | On | Off | State |
| --- | --- | --- | --- |
| Claude Code | `/dummies on` | `/dummies off` | `/dummies status` | <!-- edition:full-line -->
| Pi | `/skill:dummies on` | `/skill:dummies off` | `/skill:dummies status` |

- The state is one small file for each user, outside each repository: `dummies-skill/state.json` in `XDG_CONFIG_HOME`, or in `~/.config`. It holds one value for each harness.
  So `dummies` can be on in one harness and off in the other. <!-- edition:full-line -->
  No file means off. The script `dummies/scripts/state.py` reads and writes it. A relative `XDG_CONFIG_HOME` is not used: the file is then in `~/.config`. A state file that is a link is refused with exit 3 and is not written. After `on --autostart` the file also holds two lists for each harness: `autostart`, the instruction files that got the block, and `created`, the files that `on` created.
- On: a coordinator session of that harness uses the report form and adds the log entry at the end of its work. Off: no report form and no log entry. The three words still work, and so does a direct request of the user for one log summary: a short answer from the log page about where things stand.
- `on` changes the state file only. A session then uses the report form after the user starts `dummies` by name. `on` prints the autostart block and the file that the block goes into.
- `on --autostart` is the option that starts the report form in each new coordinator session with no word of the user. It adds a marked block of three lines to the user instruction file of the harness.
  In Pi, this is the context file in the agent directory.
  In Claude Code, it is `CLAUDE.md` in the configuration directory of Claude Code. <!-- edition:full-line -->
  The block tells a coordinator session to read `dummies/REPORT.md`. The scripts change no other instruction file and no settings file.
- `off` removes the block. The two marker lines of the block are complete lines: a line of the user that quotes a marker is text of the user. After `on --autostart` and then `off`, the instruction file has the same bytes as before, with each line end and with the end of the file as they were. `off` removes a file only when `on` created it. `off` uses a path of the `autostart` list only when it is an absolute path with the file name that the harness loads; it names each other path and does not change it.
- `off` always sets the state to off. When it cannot change an instruction file, for example a file with one marker line only, it names the file that needs a repair by hand and ends with exit 4.
- `format compact` and `format detailed` set the format of the report for each harness: `/skill:dummies format detailed` in Pi, or `python3 dummies/scripts/state.py format detailed`.
  In Claude Code, the command is `/dummies format detailed`. <!-- edition:full-line -->
  The state file keeps it as the shared value `format`; an absent value means `compact`. `status` shows `format: compact` or `format: detailed`. `on`, `off` and `log` keep the value, and `format` changes no instruction file. In Pi, the row `Dummies report format` of `/tenantext settings` runs the same script to switch the value.
- `dummies` is a skill that only the user starts (`disable-model-invocation: true`). So no harness puts its description into the context of a session. Not verified for Pi: this comes from the program text of Pi 1.1.0, and no Pi session showed it.

Not verified: the six command forms in a live session.
Claude Code adds the words of the user after the skill text. <!-- edition:full-line -->
Pi 1.1.0 adds the words of the user after the skill block, as its skills document says.

Not verified: that Pi loads only the first context file of its list that exists. The rule comes from the document of Pi 1.1.0, and no Pi session showed it. `on --autostart` uses the rule to choose the file for Pi.

A session can know the state at its start, without a load of the skill text, in these ways:

| Harness | Way | In this kit |
| --- | --- | --- |
| Claude Code | The user instruction file `CLAUDE.md` is in the context of each session. | The autostart block. | <!-- edition:full-line -->
| Claude Code | A `SessionStart` hook of a settings file or of a plugin can add one line to the context. It can stay silent when the state is off, and in a task pane. | Not built. It needs a change of a settings file, or of the plugin of this package. | <!-- edition:full-line -->
| Pi | The context file of the agent directory is in the system prompt of each session: `AGENTS.md`, or the first file of the list of Pi that exists. | The autostart block. |
| Pi | An extension can add text at the `session_start` or the `before_agent_start` event. | Not built. It needs new extension code. |

## Token cost of `dummies`

This section restores the historical session model with current document and example counts. No new measured session is included. `dummies` never measures or prints a token count when it runs. Refresh the estimate after a change of the skill text or report form. Divide characters by 4, rounding half up. This character-based estimate is not a tokenizer measurement. The detailed format writes more output tokens for each report than the compact format, and a session in that format also reads `DETAILED.md`; no number in this section measures it.

| Text | Characters | Estimated tokens |
| --- | --- | --- |
| `SKILL.md` | 2,553 | 638 |
| `REPORT.md` | 16,028 | 4,007 |
| `LOG.md` | 11,660 | 2,915 |
| Fenced example report | 829 | 207 |
| Fenced example outcome | 935 | 234 |

| State | Cost |
| --- | --- |
| Off | 0 tokens in each harness: no description in the context, no block in an instruction file, no command. For Pi, the absent description is not verified: see the section above. |
| On, with no autostart block | 0 tokens until the user starts `dummies` in a session. Then `SKILL.md` (638 tokens) and `REPORT.md` (4,007 tokens) stay in that session. |
| On, with the autostart block | The block, about 114 tokens, in each session of that harness, also in a task session. A coordinator session then reads `REPORT.md` (4,007 tokens) and runs the state check (about 81 tokens). |

The historical baseline is one measured coordinator session with pasted rules, no grouping and no script. It had 84 model requests, 17,778 output tokens and 9.5 million input tokens with cache reads. Its reports and trees were about 3,000 output tokens. Their later reads were about 120,000 input tokens. Subtracting those estimates gives a modeled baseline of 14,778 output tokens and 9.38 million input tokens, not another measurement.

The tables model that session with `dummies` on and current text sizes. The autostart block is its text line, 365 characters, plus the `REPORT.md` path, 90 characters in this model: 455 characters, about 114 tokens. A longer path of the clone makes it longer. The tables retain the historical assumptions: 81 tokens for the state check, and the request counts below. The entry command (330), script output (60) and tool calls (40 each) also remain historical estimates. These values and the cache and price assumptions are not new measurements.

| Part of the modeled session with `dummies` on | Calculation | Tokens |
| --- | --- | --- |
| `REPORT.md`, read again in each later request | 4,007 x 83 | 332,581 input |
| The autostart block | 114 x 84 | 9,576 input |
| The state check with its output line | 81 x 83 | 6,723 input |
| 9 reports of 207 tokens, each read again in half of the requests | 9 x 207 x 42 | 78,246 input |
| The end of the work, read again in 3 requests: `LOG.md` (2,915), the outcome report (234), the entry command (330), the script output (60) | 3,539 x 3 | 10,617 input |
| 9 reports | 9 x 207 | 1,863 output |
| The outcome report | 1 x 234 | 234 output |
| The entry: the body and the `add` command. An entry written by hand was about 800. | 1 x 330 | 330 output |
| Three tool calls of the skill | 3 x 40 | 120 output |
| Sum | | 437,743 input and 2,547 output |

| Measure | Estimate | Calculation |
| --- | --- | --- |
| All tokens of a session | About 4.7 % more (range 4.4 % to 5.0 %) | 440,290 / 9,394,778 = 4.7 %. With 6 reports: 413,587 / 9,394,778 = 4.4 %. With 12 reports: 466,993 / 9,394,778 = 5.0 %. The share is higher in a session with a small context: `REPORT.md` is 4,007 tokens in each request. |
| Output tokens of a session | About 17.2 % more (range 13.0 % to 21.4 %) | 2,547 / 14,778 = 17.2 %. With 6 reports: (6 x 207 + 234 + 330 + 120) / 14,778 = 1,926 / 14,778 = 13.0 %. With 12 reports: (12 x 207 + 234 + 330 + 120) / 14,778 = 3,168 / 14,778 = 21.4 %. |
| Cost | About 5.6 % more (range 5.0 % to 6.1 %) | Assume an output token costs five input tokens, and a cached input token costs one tenth. (437,743 x 0.1 + 2,547 x 5) / (9,380,000 x 0.1 + 14,778 x 5) = 56,509.3 / 1,011,890 = 5.6 %. With 6 reports the sums are 411,661 input and 1,926 output: (411,661 x 0.1 + 1,926 x 5) / 1,011,890 = 50,796.1 / 1,011,890 = 5.0 %. With 12 reports the sums are 463,825 input and 3,168 output: (463,825 x 0.1 + 3,168 x 5) / 1,011,890 = 62,222.5 / 1,011,890 = 6.1 %. |

- A session with a high thinking level has more output tokens, so its percentage for output tokens is lower.
- The first setup of a new page is not in the estimate.
- The estimate has one end of the work. Each later task completion adds 684 output tokens (234 + 330 + 120), 4.6 % of 14,778.
- The example report has 142 words and an estimated 207 tokens, including both fence lines. The outcome report has an estimated 234 tokens. Fences serve only as a historical counting convention; chat reports have no fence.
- The outcome report replaces the report of the last turn. The estimate keeps 9 reports beside the outcome report, so it is one report too high.
- The old bordered tables gave about 5,828 output tokens in the historical session. That historical comparison is not a measurement of the current compact form.
- Actual input cost depends on later requests and cache use. More report items or actions increase output cost; neither has a count cap.

To make the estimate again:

1. Divide the characters of `dummies/SKILL.md`, `dummies/REPORT.md`, `dummies/LOG.md`, one report and one outcome report by 4; round half up. Include both fence lines and no final newline in the report and outcome report counts.
2. Take one coordinator session with `dummies` on. Count its model requests, output tokens, input tokens with cache reads, and reports. Each harness records the usage of each request in the session file.
3. Put the numbers into the tables above. Label the measured session and each modeling assumption separately.

## Rules for a cross-skill call

A skill that needs another skill says: "Load the <name> skill: the Skill tool in Claude Code, a read of its SKILL.md in Pi." The case of the first letter is free. The rest is exact, with single spaces. `<name>` is a skill of this component, or the kit skill `herdr`. A skill that only the user starts is never loaded from another skill: `grill-me`, `to-spec`, `to-tickets`, `wayfinder`, `retro`, `catch-up`, `dummies`, `context-swarm-review`.

The test `tests/test_skill_invariants.py` of the kit checks these rules in each `.md` file of a skill directory and in this file.

## Credits rule

An original skill says that it is original and names the kit parts that it uses.

Each skill directory has a `CREDITS.md`. For an adapted skill, it names the upstream source, the upstream path, the upstream version and commit, and the licence, and it lists the changes from that upstream commit in two to five bullets. The upstream licence text is in `licenses/mattpocock-skills-MIT.txt` of this package, and `THIRD_PARTY_NOTICES.md` names the source. The skill `show-me` and the visual menu of `pr` come from `humanlayer/skills`, with credit to Dex Horthy; that licence text is in `licenses/humanlayer-skills-MIT.txt`. The skill `skill-doctor` comes from `warpdotdev/common-skills`; that licence text is in `licenses/warp-common-skills-MIT.txt`. The skill `ponytail-audit` comes from `DietrichGebert/ponytail`; that licence text is in `licenses/ponytail-MIT.txt`. `council` and `catch-up` use `t3dotgg/tstack` (`licenses/tstack-MIT.txt`). `catch-up` also uses `ketchup` (`licenses/ketchup-MIT.txt`). `loop-on-ci`, `fix-ci`, `fix-merge-conflicts` and `deslop` come from `cursor/plugins` (`licenses/cursor-team-kit-MIT.txt`). A new skill directory without `CREDITS.md` fails the test `tests/test_skill_invariants.py` of the kit.
