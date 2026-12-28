# Tenant-pi guided configuration kit

Tenant-pi describes a portable Pi setup that an owner can adapt to a client.
This file is the project glossary that the `domain-modeling` skill reads.

## Language

**Guided configuration kit**:
Reviewed defaults, templates, checks and setup instructions for a fresh Pi setup.
The user, not the kit, owns the later changes of the configuration.
_Avoid_: Managed installer, configuration manager

**Profile directory**:
The folder of one Pi setup, which Pi finds through `PI_CODING_AGENT_DIR`.
The kit supplies its first files; after the install, the user owns them.
_Avoid_: Generated profile, candidate

**Hybrid recall**:
A search for relevant wiki pages by keyword and by embedding similarity together.
An embedding is a numeric representation of text meaning.

**AgentCore Memory**:
An AWS service that stores memory records and finds them by meaning.
It is separate from the local memory stores.

**Hands-on trial**:
A clean-client trial in which a person does the interactive checks that an agent cannot prove: a terminal workspace, a Pi session, a structured question, a model reply.
_Avoid_: Manual test, smoke test

**Trial account**:
A temporary Linux user for one trial, removed after it. Its only credential is the scoped key of that trial.
_Avoid_: Test user, service account

**Pi-Bolt**:
Retired: a compiled build of Pi that the kit no longer supports. Every profile runs plain Pi, and `pi-bolt` stays only as an old agent name.

**Refusal rules**:
The location checks of `install.sh` that protect the live profile `~/.pi/agent` and the clone.
See [what the script writes](INSTALL.md#what-the-script-writes).

**Computer-use module**:
An optional Pi module for desktop control, which needs your consent to read the screen and send input: `computer-use` on Linux or `computer-use-macos` on macOS.
See [computer use](docs/guides/modules.md#computer-use) and [computer use on macOS](docs/guides/modules.md#computer-use-on-macos).
_Avoid_: Desktop module

**Desktop tools**:
The screen, input and browser tools of the computer-use modules in Pi.
In the full edition, also the Linux desktop plugin in Claude Code. <!-- edition:full-line -->

**Duty**:
One open point of a coordinator: what is open, the next step, and the proof that closes it.
A task is the work of one pane; its duty stays open after the task is collected.
The duties of a Herdr space are its duty book.
_Avoid_: Todo, reminder

**Standing order**:
A text of the owner that all coordinators, or those of the named projects, follow until the owner replaces or ends it. It holds on one machine or on each named machine.
_Avoid_: Memory, rule

**servr**:
The local web server of the optional module `servr`: one web app on `127.0.0.1` with the pages Artifactr, Walkr, Memory and Travelr.
In the full edition, also Chatr. <!-- edition:full-line -->
See [servr](docs/guides/modules.md#servr).
_Avoid_: artifacts server

**artifactr**:
The page of servr that lists the stored HTML and Markdown files, with their store and their CLI. One stored file is an artifact.
_Avoid_: Claude artifact

**AWS rows**:
The six optional choices of the Agent Toolkit for AWS: `aws-core`, `aws-agents`, `aws-data-analytics`, `aws-agents-for-devsecops`, `aws-startup-advisor` and `aws-emulator`.
See [Agent Toolkit for AWS](docs/guides/aws-agent-toolkit.md).
_Avoid_: AWS module, aws-toolkit
