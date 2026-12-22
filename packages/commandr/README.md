# Commandr

Commandr lists Herdr app questions and shows who would answer them. This version only simulates decisions. It sends no answers and calls no model.

## Install and check

1. Install Node 24. The command needs `node` on `PATH` but no npm dependencies.
2. Select `commandr` during a kit install or upgrade. Keep the other modules that you use in the selection.
3. Run `commandr doctor`. Use `~/.local/bin/commandr` if your shell cannot find the command.

The [installer](../../INSTALL.md#optional-modules) links `~/.local/bin/commandr` to this clone. `--with all` leaves it out. The install starts no service, timer or mode. It reads no questions.

If `node` on `PATH` is not Node 24, Commandr looks for Node 24 in nvm, fnm, Volta, asdf and Homebrew. It uses the newest Node 24 it finds. Set `COMMANDR_NODE` to the path of a Node 24 executable to replace this search.

`doctor` checks Node, the core files, the local folders, the settings and the locks that a pass cannot recover. It makes no changes or remote calls. It reports a missing input folder as an empty input. A missing state folder is normal if the first pass can create it. A failed check gives a nonzero exit code.

## Read questions

Warning: A pass keeps question text, options and permission details after the original records disappear. Keep the state folder private and outside the checkout.

1. Run `commandr pass`. One pass reads the available records and updates the local store.
2. Run `commandr queue`. The queue groups open questions by machine and space.
3. Run `commandr status`. The JSON output includes the last pass, counts, read errors and store problems.

The kit refuses the commands `dryrun`, `dryrun-report`, `report` and `headstart` of the source repository. It does not include their modules.

A pass checks the store before it writes. In these cases it writes nothing and gives exit code 1:

- The store folder, `questions/`, `journal.jsonl`, `staged.json`, `pass.lock` or `pass.lock.takeover` is a symbolic link or has the wrong file type.
- `journal.jsonl` is a hard link at the start of the pass: the file has a second name.
- The store overlaps the input folder.

Warning: Do not make hard-link backups of the store during a pass. A link made after the journal check can share the next append and permission change.

A symbolic link at `machines.json` or at a question file does not stop a pass. When the pass writes that file, it replaces the link. The target of the link does not change. Commandr reads through a link at these files and at `settings.json`.

`queue` and `status` read the store without updating it. Neither command refreshes the questions. The dry run treats spaces as joined for classification only. With no judge votes, a question that needs a vote stays with you. A recommendation is not an answer.

## Input and settings

The local input folder is `~/.local/state/herdr-app/chat-requests/`. Commandr reads `req_<32 hex digits>.json` files with `v: 1` and `type: "request.open"`. It never changes these files. A dialog can contain several questions. A permission card gives one question.

The kit does not install the Herdr app or `hc`. A pass can use `hc get` to read space names. If the lookup fails, the space stays unknown. By default a pass reads only this machine. For each configured remote machine it runs the read-only Node reader through `hc exec`. A failed read leaves the last known questions in the store.

| Setting | Effect |
| --- | --- |
| `COMMANDR_NODE` | Selects the Node 24 executable when the starting Node version is not 24. |
| `COMMANDR_REQUESTS_ROOT` | Changes the local input folder. |
| `COMMANDR_STATE_ROOT` | Changes the store folder. It must be an absolute path apart from the input folder, and no link. Use a separate folder for each machine that runs the core. |
| `COMMANDR_MACHINE` | Names this machine. The default is the first part of its system name. |
| `COMMANDR_MACHINES` | Lists other machine names, separated by commas. Otherwise the core reads the optional `machines` list in `settings.json` in the store. |
| `COMMANDR_DRY_SPACES` | `joined` simulates a decision. `off` clears the simulated decision on each open question during the next pass. Neither setting enables answers. |
| `COMMANDR_CODE_LINE` | `veto` uses the standard rules. `local` also requires a local action verb in the recommended label. |

## Data contract

`pass` writes below `~/.local/state/commandr/` by default. It creates directories with mode `0700` and files with mode `0600`. It does not change permissions on existing directories. The core only reads `settings.json`.

| Path in the store | Contents | Version and time |
| --- | --- | --- |
| `questions/<id>.json` | One question, identified by machine, session, call, question index and record ID. Includes text, options, state, `unread` and `wouldAnswer`. | `v: 2`, `askedAt`, `firstSeen`, `lastSeen`. A decision has `wouldAnswer.at`. |
| `machines.json` | A map of machine names to read results, file counts and errors. | `lastTry` and, after a successful read, `lastSeen`. No version field. |
| `journal.jsonl` | One JSON object per line. Events include new questions, state and decision changes, errors and each pass. | `at` per event. No version field. |
| `staged.json` | The writes of a change that a pass has not finished. The next pass finishes them. | `v: 2` |
| `pass.lock`, `pass.lock.takeover` | Temporary locks for a pass and recovery of an old lock. | Process ID only. |
| `goals/` | The goal records of the module `goal` and of the `herdr` skill. No Commandr command reads or changes them. They are here when `XDG_STATE_HOME` is not set. | Not part of this contract. |

A question can be `open`, `closed` or `lost`. When a record disappears after a successful read, its open questions become `lost`. A damaged input record keeps the stored question open but prevents a simulated choice. The core can rename damaged store records with `.bad` or a numbered `.bad` suffix. Writes can use temporary files with `.tmp.<pid>` or `.new.<pid>` suffixes.

None of these records has `written_at`. This version does not write an `export/` folder. A later version can provide `health.json`, `spaces.json`, `queue.json`, `digest.jsonl` and `deliverables.jsonl` there. Those exports will use `v` and `written_at`. Consumers must only read them.

## Remove

1. Remove `~/.local/bin/commandr` only if it links into this clone. The store stays in place.
2. To delete the stored question text too, delete only these paths in the store: `questions/`, `journal.jsonl`, `machines.json*`, `staged.json*` and `pass.lock*`. Delete `settings.json` if you wrote one and no longer need it.

Warning: Do not delete the whole folder `~/.local/state/commandr/`. Its folder `goals/` holds the active `/goal` records of the module `goal`.

## Tests

Run `npm test` in this directory with Node 24. The tests use invented records and stand-ins. See [source and update notes](SOURCE.md).
