# Publishing portable snapshots

You can keep a private copy of the kit with your own notes and publish a clean copy.
The publisher builds a separate snapshot history containing only reviewed files.
`python3 scripts/publish_portable.py --help` describes the command and lists its options, with the default destination.
The publisher requires Git 2.36 or later.

## The command

```sh
python3 scripts/publish_portable.py --no-push  # build and tag locally, inspect first
python3 scripts/publish_portable.py            # checks, snapshot, tag, push to the selected remote
```

- The snapshot comes from the committed `HEAD`, never from unsaved edits. The command refuses a dirty working tree.
- Before the build, the publisher reads a matching stamp or runs the full check set. Then it runs the public reader report and the publish check. A failure or a finding stops the command before the build.
- Each snapshot commit has the previous snapshot as its parent. The commit message and the annotated tag carry the update block of the release notes, so a client reads it with `git log -1`.
- The branch and the tag `portable/<yyyymmdd>-<source sha>` move together. A tag collision or a changed branch value moves neither ref.
- An unchanged tree creates no commit and no tag. The next push still includes the existing tag of that snapshot.
- The snapshot commit and the tag carry a neutral identity; see [secret handling](secret-handling.md#identities-that-leave-with-a-portable-snapshot).

`scripts/publish_check.py` accepts a private copy with reviewed exclusions and a portable copy without those files.
A reader of the published copy can run the same checks.

## Core edition

The core edition publishes the portable set minus the paths in `scripts/editions/core.txt` (the parts of the agent programs other than Pi, and the phone parts of `servr`), and without the marked full-only parts of the shared guides (see [one source for both editions](#one-source-for-both-editions)). The full edition publishes to the repository `tenant-pi` (the remote `github`), and the core edition publishes to the repository `tenant-pi-core` of the same account (the remote `github-core`). `scripts/editions/core.txt`, `scripts/editions/core-allow.txt` and `scripts/editions/core-words.txt` stay in the published tree.

```sh
python3 scripts/publish_portable.py --edition core --remote <core remote> --no-push
python3 scripts/publish_portable.py --edition core --remote <core remote>
```

- **Order**: publish the full edition first, then the core edition from the same committed `HEAD`. Both release notes record that source commit.
- **Branch rules**: `--edition core` defaults to `portable-core` and refuses any branch outside `portable-core` or `portable-core/*`. The full edition refuses `portable-core` and `portable-core/*`.
- **Remote rule**: `--edition core` refuses the default remote `github` (which receives the full edition) and refuses when no remote named `github` is configured, because it compares against `github` to prove that `--remote` is not the full repository. It requires `--remote` to be another configured Git remote name (not a URL or path) whose push URL differs from the push URL of `github` across HTTPS, SSH and SCP forms. When a remote named `github-core` is configured, the full edition refuses any `--remote` whose push URL matches a push URL of `github-core`. For SSH and SCP URLs, the comparison resolves host aliases with `ssh -G` and maps `ssh.github.com` (port 443) to `github.com`. Both refusals run before any check, build or ref write.
- **Tag chain and edition check**: core tags use the prefix `core/` (`core/<yyyymmdd>-<source sha>`), separate from the `portable/` chain. Before writing a commit or tag, the publisher runs `scripts/edition_check.py` in fail mode on the candidate snapshot tree with the file list of the source commit (`--source`). When `scripts/editions/core-words.txt` is present, the check also scans every kept text file for harness words (`names-harness`); these findings are report-only in this phase, so they are printed and counted without failing `--fail` or the publisher. Release notes record the edition, the SHA-256 of the edition list and allow list, the edition check line, the source commit and the snapshot commit.
- **One tree for each check**: `snapshot_tree` of `scripts/publish_portable.py` builds the tree of an edition from Git. The chain check, the edition check, the snapshot and the CodeQL export of `scripts/codeql_scan.py` all use it, so each check of the core reads the text of the core.
- **Dead-link check of the core text**: after the edition check, the publisher runs `scripts/doc_check.py` of the extracted snapshot on that tree. A link of a kept line to a file of the edition list or to a heading in a full-only part stops the build. The public reader check reads the source text of the core file set: each line that the core keeps is the same there, so it finds each finding of the core text too.
- **Manual release check on the core archive**: before pushing a core snapshot, export it and run the full check set on the reduced tree with the package dependencies installed as CI installs them. The archive holds the text of the core, so the documentation check reads the stripped guides:

```sh
tmp=$(mktemp -d)
git archive portable-core | tar -x -C "$tmp"
# Install npm packages for the kept packages in "$tmp" as .github/workflows/checks.yml does, then:
python3 "$tmp/scripts/check.py" --all
```

### One source for both editions

A guide that both editions ship is written one time. A part that only the full edition keeps stays in place, marked with an HTML comment:

```text
<!-- edition:full -->
One or more lines of the full edition only.
<!-- /edition:full -->

| A table row or a list item of the full edition only | <!-- edition:full-line -->
```

- A block marker is alone on its line. The line marker ends its line. Use the line marker for a table row: a marker line between two rows ends the table.
- The core snapshot leaves out each block with its two marker lines, and each marked line. When a removed block stood between two empty lines, one of them goes too. The full snapshot keeps the text and the markers; a Markdown viewer does not show them.
- JSON has no markers. In each `package.json`, the core snapshot leaves out the names in the list `files` that name no file of the core.
- An unbalanced, nested or unknown marker stops the publisher in both editions, before the long checks. A comment that starts with `edition` or `/edition` is a marker. A marker in a fenced code block or in inline code is text. A code fence without an end stops the publisher too, and so does a marker in a fence whose first line has an indent of four or more columns: that line can be an indented code line. A line that starts with three backticks and has another backtick after them is inline code, not a fence. A fence line more than three columns deeper than the opening fence is a code line, not a closing fence. A closing fence that would close only in a list item (deeper than three columns and deeper than the opening fence) stops the publisher: give it the indent of the opening fence.
- Only Markdown files are read for markers. `scripts/edition_blocks.py` holds the rules.
- A long part that is only about another agent program goes into its own file, and `scripts/editions/core.txt` lists that file. The shared guide keeps one link to it in a marked block.
- Write a sentence that names all agent programs so that it is true with Pi alone, and add the rest in a marked part. A link in the core text must not point into a marked part or to a file of the list.

## Offline checks and local stamps

[The combined offline check](guides/release-checklist.md#combined-offline-check) describes `scripts/check.py`.

- A run of everything (`--all`, tier `full`, no skipped part) on a clean tree writes a stamp for the hash of that tree into the Git metadata. All worktrees of one clone share the stamps. A stamp stays local and is never pushed.
- Other runs write no stamp, and they do not remove an existing stamp. A missing stamp does not fail the checks.
- `python3 scripts/check.py --stamp-status` exits 0 for a matching stamp on a clean tree, or 1 otherwise. A match also needs the same check-set version, Python version and client details.
- The stamp records offline evidence, not live-service qualification or approval to publish.

A [check on another machine](guides/remote-check.md) writes a remote stamp in the folder `check-stamps/remote`. `--stamp-status` names it, but it is no local stamp and the publisher does not accept it.

The publisher reads a matching stamp and prints its record. Otherwise, it runs the full check set and requires `check: passed`.
Run the full check set once per clean tree and client.
Build with `--no-push`, inspect the snapshot, then run the publisher once to push after approval.
Before the next build, publish that snapshot or delete its local `portable/*` tag after review.
The publisher stops on a local tag of an unpublished snapshot that descends from the published head. With `--skip-chain-check` it does not, and such a tag counts as the previous release: it changes the update lines and shortens the next changes list.

## History

The public history only moves forward. Each snapshot has the previous snapshot as its parent, so a downstream repository merges a new snapshot with `git fetch` and `git merge`. The publisher has no option to replace or restart that history.
Removing a value from a later snapshot does not remove it from history. Run the public reader review before each snapshot.
A normal push to a divergent remote chain is refused.

A new snapshot builds only on the published head. Before the long checks, the publisher reads the branch `--remote-branch` on the remote `--remote` (default `github/main`) with `git ls-remote`, at the push URL of the remote. It compares the result with the local `portable` and the local tags in one step, and again before it writes. These rules apply:

| State of the local `portable` | Result |
| --- | --- |
| It is the published head | The build goes on. |
| No local branch and no remote branch (first snapshot) | The build goes on. |
| It has a commit that the remote does not have, for example a snapshot that the review rejected | The publisher stops before the long checks and before it writes a commit, a branch move or a tag. One line names the commit and the command that moves the branch back, for example `git branch -f portable <published head>`, and `git tag -d` for each local tag of an unpublished snapshot on the published head. |
| It is behind or on another chain | The publisher stops in the same way. The command starts with `git fetch` when the published head is not in the local repository. |
| It is the published head, but a local `portable/*` tag points at a commit that descends from the published head, for example the tag of a rejected snapshot | The publisher stops before the long checks. One line names each such tag and the command `git tag -d <tag>`. |
| A local `portable/*` tag is on another chain, for example an old history that the published head does not contain | The build goes on. The tag does not stop it. |
| The remote cannot be read (no network, no remote, no access) | The publisher stops before the long checks. |

An unchanged tree writes nothing, so the push run after a `--no-push` build still works while the local branch is one snapshot ahead.
The tag of that waiting build does not stop the push run. The tag of a rejected snapshot stops the next build that writes a new tree until you delete it: `git tag -d portable/<yyyymmdd>-<source sha>`.

`--skip-chain-check` builds without reading the remote. Use it only for an offline build that you do not push, or when you checked by hand that the local `portable` is the published head. The publisher prints `chain check skipped` as a record.

## Adding a file to the portable set

`PUBLISH` (exact paths) and `PUBLISH_DIRS` (directory rules) in `scripts/publish_check.py` select the publish set.

- A new file under a directory rule enters automatically unless `scripts/dev-only-files.txt` excludes it. The rules cover `scripts/`, `tests/`, `docs/` and the in-tree packages. A package rule leaves out its technical folders, such as installed dependencies and build output.
- A file outside the directory rules needs an exact path in `PUBLISH` after review, before the next snapshot. Else the publish check fails with `unreviewed_file: repository inventory`.
- The publisher checks the set when it cuts a snapshot; the everyday check does not. Run `PYTHONDONTWRITEBYTECODE=1 python3 scripts/publish_check.py` to check it by hand.
- Review each new file before committing it. The pre-commit host-value scan and the [public reader rules](#public-reader-rules) still apply. The publish check also scans each selected file for private-key and token patterns.

For your private copy, use `scripts/dev-only-files.txt` as the optional deny list after reviewing each exclusion. Its header gives the format. Each entry must match a tracked file, and an entry cannot remove a required `PUBLISH` file. The list itself is never published. A portable copy needs no list because the excluded files are absent.

Warning: without a list, all tracked files selected by directory rules publish, including private files with no detectable content finding.

## Public reader rules

A portable snapshot is for a reader outside your private copy. `scripts/publish_check.py` fails when a file of the publish set holds content of a class that a pattern can find:

| Rule id | Finds |
| --- | --- |
| `tracker-reference` | A reference to an entry of a private tracker: the word for an issue or a ticket and then a number, a planning map with a number, or a decision with a letter code. |
| `machine-path` | A path of the home directory of the administrator, or of the stack directory of one host. |
| `host-record` | A record of work on one host: the phrase for one reference machine, a record word such as "observed" or "verified" with a date in the same line, or a date with a phrase for one host in the same line. |
| `host-value-<n>`, `host-value-local-<n>` | A literal pattern of a deny list of [the scan](secret-handling.md#deny-lists), in any case. |

Write the lasting fact in place of such content, for example "Observed with Pi 1.0.2: ..." or "Not verified: ...".

```sh
PYTHONDONTWRITEBYTECODE=1 python3 scripts/publish_check.py
PYTHONDONTWRITEBYTECODE=1 python3 scripts/publish_check.py --public
PYTHONDONTWRITEBYTECODE=1 python3 scripts/publish_check.py --public --hashes
```

- The first command is the publish check. It stops at the first finding.
- `--public` prints one line `<rule id>: <path>:<line>` for each finding of the whole publish set. A line never holds text of the file or a pattern of a deny list. The last line says whether a local deny list was used.
- `--public --hashes` prints `<path><TAB><sha256>` for each line with a finding. This is the form of an entry of `scripts/host-values.allow-lines`.
- The check finds the local deny list as `scripts/scan.sh` does. A clone of the published snapshot has no local list.
- The two exception lists of the scan apply. A line of `scripts/host-values.allow-lines` gives no finding of any rule. Add a line only after review.

Limits of the rules:

- A pattern finds a form, not a meaning. An account name, a domain or a host name is a finding only when a deny list holds it. Keep such a value in `.local/host-values.deny`. Do not write it into a tracked file.
- These classes have no rule: a path in the home directory of a real user, a name of a person or an agent, and a provider or model choice of one host. Review a new file before you list it.
- A letter code with a number, without the word "decision" before it, is not a finding.
- The check reads the files of the working tree. It does not read the Git history or a commit message. `scripts/scan.sh` reads those for the deny lists.

## In-tree components and the publish set

The components with the source kind `tree` in `config/manifest.json` point at directories under `packages/`. The directory rules publish these directories, so each `tree` path exists in a portable snapshot. A kit can leave out the folder of a `tree` component entirely; the validator fails for a folder that is only partly absent. If you add a `tree` component for a new package, add its directory rule in the same change. The manifest holds no repository URL for these components.

## Limits

- The snapshot copies selected files. Its history contains snapshots, not the source history.
- The pattern scan is not a secret audit. Review a new file before committing it.
- Pushing needs a credential for the destination in the environment that runs the command (for GitHub, `gh auth status` shows it). The script never reads or prints it.

## Continuous integration

Continuous integration (CI) runs checks after a change.
The GitHub workflow `.github/workflows/checks.yml` runs the full check set, `python3 scripts/check.py --all`, on each push and pull request. It has no branch filter.
It runs one job on Linux and one job on macOS (Apple silicon). One failed job does not cancel the other job.
Each job installs Node, the package dependencies and Pi at `runtime.piVersion` of `config/manifest.json`. It also installs the Betterleaks archive of the pin and stops when the SHA-256 checksum of the archive differs from [the pinned checksum](secret-handling.md#pinned-checksums). The `scan` part of `check.py --all` then runs `scripts/scan.sh tree`.
The workflow makes no model request, uploads no artifact and references no repository secret. It never publishes a snapshot or proposes a Pi update. The workflow file holds the action pins as full commit hashes.

The maintainer creates the release entry of a tag only after both jobs of the run on its snapshot pass. The one exception is a macOS job that no runner took: step 8 of [the publish steps](guides/release-checklist.md#publish-steps) gives its conditions.
The development repository runs Linux checks on pushes and pull requests. It runs macOS checks only on pushes to its own `main` branch. Both editions exclude the two development workflows.
The stamp of `check.py --all` is the check of development `main`. A CI run does not replace that stamp.

A rerun uses the workflow from the original commit. A development change does not change an existing snapshot tag.
Publish a new snapshot after approval to include a workflow fix; do not move an old tag.

`tests/test_ci_workflows.py` checks the workflow offline. Not verified offline: the hash-to-tag mapping of the action pins or execution on a GitHub runner.

### GitHub runs and cost

The workflow runs a Linux job and a macOS job on GitHub-hosted runners for each push and pull request.
In a private repository, the jobs use the account's Actions minutes. Included minutes and charges depend on the account plan and the runner type.
Check the account's Actions usage before enabling the workflow.

A branch update with an open pull request can start both a push run and a pull request run.
These two runs can use minutes twice.

### Turn the GitHub workflow off

1. Open Actions in the repository on GitHub.
2. Select the workflow "Offline checks".
3. Choose "Disable workflow" from its menu.

Alternatively, remove `.github/workflows/checks.yml` from each branch where you do not want a run.
