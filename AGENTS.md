# Agent instructions

## Agent skills

### Issue tracker

Issues live in the development repository on the issue tracker. The tracker document names the product and the API base. A snapshot clone from GitHub has no issue tracker. See [the issue tracker document](docs/agents/issue-tracker.md).

### Triage labels

`ready-for-agent` means that an agent can take the issue. `needs-approval` means that the owner approves before a worker starts. See [the label table](docs/agents/issue-tracker.md#labels).

### Domain docs

One glossary for the repository. See [the glossary](GLOSSARY.md).

### Test literals

GitHub code scanning flags these test patterns on the public mirror. A test uses no host- or URL-shaped literal in a substring check (`in`, `includes`, `startsWith`, `endsWith`, `indexOf`); use a plain marker or compare the whole value. A test server copies no request data into a response header, and a test writes no credential-shaped literal in clear text.

### Texts for agents

Write a skill, a tool description or a rule of the kit so that lower-tier models can follow it too, not only the strongest one. When you change such a text to steer a model, test it with at least one lower-tier model.

### Tests with a model

For a live test of an installed profile, name the test model of the owner with `--provider` and `--model`. With no named test model, ask for a low-cost one. Do not use the default model of the profile: when its quota is used up, the test fails for a reason that is not the kit. A benchmark for which the owner names other models keeps those models.

<!-- edition:full -->
### Agent programs

A command, skill, hook or status line for users works in Pi, Claude Code and `agy`. When one of them cannot have it, name that program and the reason in the document of the function.
<!-- /edition:full -->

### Optional decision model

A function of the kit that can use a decision model also works without one. The model is an option that improves the result. Test the function also with the model absent.

## Local session files

The directory `.local/` of the main checkout (the clone that holds `.git`, not a worktree) holds the files of agent sessions. `.gitignore` lists it. An agent never commits it. An agent moves or deletes nothing in it, except on the owner's word `archive` and in the `.agentwork/` conversion (rule 15 of the coordinator role). On the word `archive`, a worker moves only the folders that the owner names to `.local/archive/`. Everything else stays, also older session files. With no named folder, nothing moves: ask.

- A worker (an agent session started for one task) writes to the absolute path that its task file names.
- A coordinator (the agent session that talks to the owner) reads rules 13 to 15 of [the coordinator role](packages/tenantext/skills/herdr/roles/coordinator.md) before it makes a session folder, a branch or a worktree. They hold the two modes, the folders, `NOTES.md`, the handoff, the conversion and the integration branch.
- Promotion is never automatic. Only on the owner's word `promote <file>`, a worker copies the file to a tracked path on the topic branch and rewrites the copy for public readers. The review checks the copy.
