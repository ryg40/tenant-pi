# Tenant-pi guided configuration kit

Tenant-pi describes a portable Pi setup that an owner can adapt to a client.
This file is the project glossary that the `domain-modeling` skill reads.

## Language

**Guided configuration kit**:
Reviewed defaults, templates, checks, and setup instructions for preparing a fresh Pi setup.
It does not own an installed environment's ongoing configuration changes.
_Avoid_: Managed installer, configuration manager

**Profile directory**:
The Pi agent directory of `PI_CODING_AGENT_DIR` that `install.sh` writes the templates into, only when each file is absent.
After the install, the user owns its files.
_Avoid_: Generated profile, candidate

**Hybrid recall**:
Keyword search combined with embedding similarity to find relevant wiki pages.
An embedding is a numeric representation of text meaning.

**AgentCore Memory**:
An AWS service that stores memory records and finds relevant records through semantic search.
It is separate from the local memory stores.

**Hands-on trial**:
A clean-client trial in which a person performs the interactive checks that an agent cannot prove: a terminal workspace, a Pi session, a structured question, a model reply.
_Avoid_: Manual test, smoke test

**Trial account**:
A temporary Linux user created for one trial and removed after it; it holds no credential beyond the scoped key of that trial.
_Avoid_: Test user, service account

**Pi-Bolt**:
Retired: a compiled build of Pi that the kit no longer supports; every profile runs plain Pi, and `pi-bolt` stays only as an old agent name.

**Refusal rules**:
The location checks of `install.sh` that protect the live profile `~/.pi/agent` and the clone.
The comment at the top of `install.sh` states them. See [install.sh](INSTALL.md#run-installsh).


**Computer-use module**:
An optional Pi module for desktop control: `computer-use` on Linux or `computer-use-macos` on macOS.
Each needs your consent to read the screen and send input.
See [computer use](docs/guides/modules.md#computer-use) and [computer use on macOS](docs/guides/modules.md#computer-use-on-macos).
_Avoid_: Desktop module

**Desktop tools**:
The screen, input and browser tools of the computer-use modules in Pi.
In the full edition, also the Linux desktop plugin in Claude Code. <!-- edition:full-line -->
The Herdr read roles start without them.

**Duty**:
One open point of a coordinator: what is open, the next step, and the proof that closes it.
The duties of a Herdr space are its duty book, a part of the task ledger file of that space.
A task is the work of one pane; its duty stays open after the task is collected.
_Avoid_: Todo, reminder

**servr**:
The local web server of the optional module `servr`: one web app on `127.0.0.1` with the pages Artifactr, Walkr, Memory and Travelr.
In the full edition, also Chatr. <!-- edition:full-line -->
See [servr](docs/guides/modules.md#servr).
_Avoid_: artifacts server

**artifactr**:
The page of servr that lists the stored HTML and Markdown files, with their store and their CLI. One stored file is an artifact.
_Avoid_: Claude artifact

**AWS rows**:
The six optional rows of the Agent Toolkit for AWS: `aws-core`, `aws-agents`, `aws-data-analytics`, `aws-agents-for-devsecops`, `aws-startup-advisor` and `aws-emulator`.
They come from one clone of the upstream repository at the commit of their `git` source, in a folder of the kit.
On an upgrade, they follow the selection.
A row that is off loses only the parts of the kit: the skills entries that name the kit clone, and the parts that a kit record names.
See [Agent Toolkit for AWS](docs/guides/aws-agent-toolkit.md).
_Avoid_: AWS module, aws-toolkit
