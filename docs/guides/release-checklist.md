# Release checklist

This checklist is for the maintainer who publishes the kit. A portable release is a snapshot of the reviewed publish set on the branch `portable`.

1. Choose [the tracks](#release-tracks) and [the class](#release-classes) of the release. After a move of the Pi pin, follow [the release after a pin move](#release-after-a-pin-move) too.
2. Pass [the gates](#gates).
3. Do [the publish steps](#publish-steps). For the core edition, they include [the core test user on macOS](#core-test-user-on-macos).
4. Finish [the release notes](#release-notes) and create the release entry.

Record each gate as passed, failed, blocked or not run. Never write "passed" for a gate that did not run. A passed gate is a fact for this release only, not a claim about a later release.

## Release tracks

A release has five fixed tracks, each with its own public repository and its own tags. Record each track as released, stopped, or not changed since its last tag.

| Track | Repository | Tag | Steps |
| --- | --- | --- | --- |
| 1. The kit, full edition | `tenant-pi` | `portable/<yyyymmdd>-<source sha>` | [Publish steps](#publish-steps) |
| 2. The kit, core edition | `tenant-pi-core` | `core/<yyyymmdd>-<source sha>` | [Publish steps](#publish-steps) with `--edition core` |
| 3. The terminal server, full edition | `tenant-herdr` | `portable/<yyyymmdd>-<source sha>` | The guide in its repository |
| 4. The terminal server, core edition | `tenant-herdr-core` | `portable/<yyyymmdd>-<source sha>` | The guide in its repository |
| 5. Pi Roam, core edition | `tenant-pi-roam-core` | `core-vX.Y.Z` | [The Pi Roam core track](#the-pi-roam-core-track) |

## Release classes

The `--class` option of `scripts/publish_portable.py` selects `patch` or `full`. The class is in the notes header and in the annotated tag.

- A patch release records the check-set stamp and the snapshot-range pre-push lines.
- A patch release carries forward gates 6 and 7 from the last full tag.
- A full release records every gate, including `scripts/scan.sh all` and the clean Linux core trial.
- Use full at each pin move or on request. A new component also needs a full release.

Publish at most one patch release per day; it bundles every change merged since the last tag.
This is a maintainer policy, not a command-line limit.
A full-class tag records the checks; its class alone does not mean that every gate passed.
A legacy portable tag without a `class:` line counts as full.

## Combined offline check

`python3 scripts/check.py --help` states which tests a run selects.

- The everyday command is `python3 scripts/check.py --tier fast`. It runs the tests of the changed files and gives no release qualification.
- The full check set is `PYTHONDONTWRITEBYTECODE=1 python3 scripts/check.py --all`. CI runs the same command. The final line is `check: passed` only when every part succeeds.
- In a worktree, run `python3 -B scripts/worktree_check.py` for the full check set. It copies missing test dependencies from the main checkout and removes the copies after the run. Use the same lock for heavy jobs in tenant-pi and herdr-app: `$HOME/.cache/heavy-jobs/heavy.lock`.
  `$HOME/.cache/heavy-jobs/heavy.holder` records the last holder on one line: `repository=<name> command=<shell-quoted command> pid=<process ID> start=<UTC time>`. `commandr heavy` adds `folder=<path>` before the command, and more fields can follow the start, such as `limit=<seconds>`. No program may delete or replace `heavy.lock`.
  The check waits for a low load before it takes the lock, and gives the lock back when the load is high again. After 20 minutes of this wait it starts at any load; `--load-timeout <seconds>` changes the time. After 30 minutes in the lock it stops with exit code 124 and removes its copies; `--limit <seconds>` changes the time. That is not a failed check.
- A run of everything on a clean tree, with no skipped part, records a local stamp. Without Betterleaks on `PATH` the scan part is skipped, so the release host needs Betterleaks. `python3 scripts/check.py --stamp-status` checks the stamp. The publisher reuses a matching stamp; see [local stamps](../publishing.md#offline-checks-and-local-stamps).
- A package suite needs Node, the `node_modules` of the package and, for `packages/tenantext`, the Pi links. See [the package tests](../packages.md#tests).
- To run the root tests of a snapshot in a Linux container, for example Ubuntu, also give it the npm packages of the memory viewer: run `npm ci --ignore-scripts --prefix packages/memory` in the files of that snapshot, then copy them into the container. Without them, the memory cases of `tests.test_servr_contract` fail with `MEMORY_CLOSED`. That test needs no Node in the container.
- The publish rules of `scripts/publish_check.py` run when the publisher cuts a snapshot, not in this check.

### Recovery after SIGKILL

The child check keeps the lock until it exits, even if the wrapper process has stopped.
If SIGKILL stops `check.py` itself, its suites can outlive the lock because they do not inherit it.
A later check treats leftover copies as existing installations.

1. Take the exclusive lock on `$HOME/.cache/heavy-jobs/heavy.lock` and hold it through cleanup.
2. Identify the worktree copies under `packages/*/node_modules` and the two `/var/tmp/wt-*` directories from the killed run.
   Also inspect `.wt-stage-*` and `.wt-cleanup-*` in each package directory under `packages/*/` and in `/var/tmp/`.
   `git status` can miss these directories. A `.wt-cleanup-*` directory can contain a replacement from another process.
3. After all suites stop, remove only the directories you can attribute to that run. Keep replacements and anything you cannot identify.
4. Remove `heavy.holder` only if it still identifies that run.
5. Release the lock. Keep the lock file.

## Gates

| Gate | Command or evidence | Required |
| --- | --- | --- |
| 1. The check set (replaces gates 1 to 4) | `PYTHONDONTWRITEBYTECODE=1 python3 scripts/check.py --all` ends with `check: passed`; record the clean-tree stamp | Yes |
| 5. Scanner | Both classes: record the snapshot-range pre-push lines at level `fail`. Full only: also run `scripts/scan.sh all` and require exit 0. | Yes |
| 6. Clean Linux core trial | A core install on a clean Linux user: each step of INSTALL.md, with the first start recorded. Patch carries forward the last full record. | Full |
| 7. Optional live services | Each optional module, the gateway and each MCP server: passed, failed, blocked or not run. Patch carries forward the last full record. | Report only |
| Coordinator handoff | One real handoff, as [the live coordinator handoff](#the-live-coordinator-handoff) says | Yes | <!-- edition:full-line -->

Gate 1 replaces the former gates 1 to 4 with one check set and one stamp record.
Gates 5 to 7 keep their numbers.
The unit suite of gate 1 includes [the documentation check](troubleshooting.md#the-documentation-check-fails) and the text checks of the coordinator and knowledge skills against [the issue tracker document](../agents/issue-tracker.md).
Run the tests with `unittest`, not `pytest`: see [troubleshooting](troubleshooting.md#the-publish-check-fails-after-pytest).

### Gate 5: the scan record

For full, run `scripts/scan.sh all` and record its result and level. The publisher leaves this line as a placeholder.
For patch, record the pre-push lines only. Do not run `scripts/scan.sh all` for a patch release.
Without a previous full portable tag, make a full release first.
The pre-push hook prints one `pre-push: result` line for the commits of the push; see [the range of a push](../secret-handling.md#the-range-of-a-push).
The publisher copies this line from the push output into the notes.
A failed push keeps its failure line. A missing hook line is not a passed scan. An empty range is not a scan of a new commit.
Do not run a separate manual snapshot-range scan.
A build with `--no-push` has no pre-push record; mark the snapshot-range check as not run until the approved push.

### Gate 6: the clean Linux core trial

- Use a Linux user with no Pi profile of its own, no kit credentials and no optional services.
- Follow [INSTALL.md](../../INSTALL.md) with the core install and no optional module.
- Record the Pi version, the Node version and the Python version from `scripts/check_runtime.py`.
- Record that `~/.pi/agent` of that user is absent after the first start, or unchanged when it existed before.
- A model reply needs a credential. Report it separately as passed, failed, blocked or not run.

Not verified: this gate with the kit pin in `config/manifest.json`, key `runtime.piVersion`.

### Gate 7: optional live services are never implied

A release note names each optional module, route and service with its result. These are examples of honest lines:

- `wiki`: not run.
- Gateway route: blocked, no key on the test client.
- `mcp-codemode`, server `example`: not run.

Do not write "all modules work" when only the core trial ran. Do not describe a documentation review or an offline qualification as a live installation.

### Core test user on macOS

This step is fixed: do it before each release of the core edition. A separate standard user of a Mac gets the finished core snapshot and the finished core of the terminal server (`tenant-herdr-core`) before they are public. After the publication, the same user gets the update from GitHub by the public guide.

The test user:

- is a standard user, not an administrator, with its own home folder;
- is reached by SSH with a key only;
- holds only the core of the kit and the core of the terminal server, no other kit clone, Pi profile or credential of yours;
- has no real `claude` and no real `agy` program: the stubs of the list below stand in for them.

Create the user one time. As the administrator of the Mac, run these commands in Terminal. `sysadminctl` asks for the password of the new user:

```sh
sudo sysadminctl -addUser <user> -fullName '<full name>' -shell /bin/zsh -password -
[ -d /Users/<user> ] || sudo createhomedir -c -u <user>
```

When Remote Login allows only some users (System Settings, General, Sharing, Remote Login, "Allow access for"), add the new user to that list, or run `sudo dseditgroup -o edit -a <user> -t user com.apple.access_ssh`. Then put your public SSH key into `~/.ssh/authorized_keys` of the user: mode 600, in a folder `~/.ssh` with mode 700.

#### The list that must pass

Record each item as passed, failed, blocked or not run, with the command and the versions. Before item 1, put [the stub programs](#the-stub-programs) in place.

1. Clean installation: follow [INSTALL.md](../../INSTALL.md) from the prerequisites. Select at least `servr`, `walkr` and `agent-mail`. Record the output of `scripts/check_runtime.py`. Then run the installer a second time, as an upgrade with the same modules and with the stub programs on, for example `./install.sh --upgrade main --shell zsh --with servr,walkr,agent-mail --yes`. The stub log `~/harness-calls.log` stays absent. An earlier core called `claude` only in its second run.
2. Start of Pi: the profile starts with no extension error.
3. Answers of a model: log in with `/login`, then send the fixed prompt of step 2 in [the verify steps of the provider guide](providers.md#verify). The reply holds `43`. A Google AI Ultra plan is the stand-in for GitHub Copilot.
4. A coordinator with a worker and a reviewer: in a space of the terminal server, a Pi coordinator starts a worker and a reviewer with the herdr skill. The worker makes one small change, the reviewer reviews it, and the coordinator collects both results.
5. One handoff: the coordinator runs `/handoff_coordinator`. The new coordinator takes the work, and the old pane closes.
6. The Servr pages: `servr setup --key-store file` first, because over SSH the user has no unlocked login Keychain ([the macOS guide](macos.md#local-server-and-walkr)). Then `servr start`, sign in and open the root page and each section that it links: Artifactr, Walkr, Travelr and Configuratr. Configuratr shows one column, for Pi.
7. Walkr: a compare page with two options; the pick reaches the agent.
8. Artifactr: the agent stores one Markdown file with `artifactr`, and its view link opens.
9. Agent mail: with a test repository of your tracker and a token that reaches only that repository, send one mail and read it with `agent_mail.py check`.
10. No call of `claude` or `agy`. In run 1, the stub log of the next part is absent, and `~/.claude` and `~/.gemini` do not exist. In run 2, the check of step 4 of that run passes.

#### The stub programs

Put the stub programs into `~/.local/bin` before item 1 of the list. Each one records its call and fails:

```sh
mkdir -p ~/.local/bin
for name in claude claude1 claude2 claude3 agy; do
  printf '%s\n' '#!/bin/sh' 'echo "$0 $*" >> "$HOME/harness-calls.log"' 'exit 1' > ~/.local/bin/$name
  chmod 755 ~/.local/bin/$name
done
```

[The PATH rule](macos.md#the-path-rule) puts `~/.local/bin` first on `PATH` in each kind of zsh. So the stubs come before a `claude` or an `agy` of the administrator, for example in `/opt/homebrew/bin`. Check it in a login zsh and in a non-login zsh: `command -v claude agy` prints two paths in `~/.local/bin`.

For item 10 of run 1, run this check. It prints `no harness call` only when the three paths are absent:

```sh
test ! -e ~/harness-calls.log && test ! -e ~/.claude && test ! -e ~/.gemini && echo 'no harness call'
```

#### Run 1: the candidate, before the publication

1. Reset the user (see below).
2. Take the core snapshot of step 3 of [the publish steps](#publish-steps), built with `--edition core` and `--no-push`. Record its commit, the candidate, with `git rev-parse portable-core`. Make a Git bundle of the same branch, and one of the finished candidate of the terminal server in its own repository:

   ```sh
   bundles=$(mktemp -d)
   git bundle create "$bundles/tenant-pi-core.bundle" portable-core
   git bundle verify "$bundles/tenant-pi-core.bundle"
   ```

3. Copy the bundles to the home of the test user with `scp`.
4. As the test user, clone the kit from its bundle, and install the terminal server from its bundle by its own guide:

   ```sh
   git clone --branch portable-core ~/tenant-pi-core.bundle ~/tenant-pi-core
   ```

   `git -C ~/tenant-pi-core rev-parse HEAD` must print the recorded candidate. Another commit stops the run.
5. Pass the list from item 1. A failed item stops the release.

#### Run 2: the update from GitHub, after the publication

1. Reset the user.
2. As the test user, install the last release before this one of both programs from GitHub by the public guides, with the modules of run 1: the kit and the terminal server. For the kit, clone the public repository, move `main` to the tag of that release, then install:

   ```sh
   git clone https://github.com/<account>/tenant-pi-core.git ~/tenant-pi-core
   git -C ~/tenant-pi-core reset --hard <tag of the release before this one>
   ```

3. Pass items 2 and 3 of the list on that release.
4. Directly before the update, record the files and links below `~/.claude` and `~/.gemini` and the stub log. An older release can leave them; leave them in place:

   ```sh
   state() { ls -lRA ~/.claude ~/.gemini; find ~/.claude ~/.gemini -type f -exec shasum -a 256 {} + | sort; cat ~/harness-calls.log; } 2>/dev/null
   state > ~/before-update.txt
   ```

   After step 6, `state | diff ~/before-update.txt - && echo 'no new harness call'` must print `no new harness call`: no new call and no change after the update.
5. Update to the new release by [UPDATE.md](../../UPDATE.md): `git pull`, the refresh of the installed copies, and `/reload`, or a restart of each Pi session when the Pi pin changed. Update the terminal server by its own guide.
6. Pass the list from item 2. A failed item stops the release entry.

#### Reset the user between two runs

Warning: the commands below delete each file of the test user except its SSH keys. Run them only as the test user, never as your own user.

1. Stop the programs of the run: `servr off`, the terminal server by its guide, and each Pi session.
2. Unload each launch agent that the run wrote: `launchctl bootout gui/$(id -u) <file>` for each such file in `~/Library/LaunchAgents`.
3. Check with `ps -u "$USER"` that only your SSH session is left.
4. Remove each file of the home except `~/.ssh`:

   ```sh
   cd ~ && find . -mindepth 1 -maxdepth 1 ! -name .ssh -exec rm -rf {} +
   ```

5. Check with `ls -A ~` that only `.ssh` is left. Then put the stub programs in place again.

The reset also removes the model login and the Node and Pi that the user installed in its home. Log in again in each run. When a check of the reset fails, delete the user with `sysadminctl -deleteUser` as the administrator and create it again.

Not tested: a real GitHub Copilot login, the answers of its models and the reading of its quota meter. Say so in the release text of the core.

#### When the login or the tools stay

The maintainer can decide that a run keeps the model login, the developer tools (Node, Python, Pi and the build tools) and the terminal server of an earlier run. Then record a keep list: the path of each file or folder that stays. These rules replace the ones of the reset:

- Step 4 leaves out `.ssh` and each path of the keep list. When only a part of a folder stays, remove the rest of that folder by its path.
- Step 5 passes when only `.ssh` and the paths of the keep list are left. A kept path is no failed check, so it is no reason to create the user again.
- A kept login needs no new login: item 3 of the list then only sends the prompt.

What the runs then prove:

- Such a run still proves the installation and the upgrade of the kit, or its update from GitHub in run 2, and each item of the list that passed on this Mac with these parts in place.
- It does not prove a new login, the installation of the tools from the prerequisites, or a first build and a clean installation of the terminal server. Record each of them as not run, and name what stayed in the release text.

<!-- edition:full -->

### The live coordinator handoff

Each release needs one real handoff of a Claude Code coordinator in a terminal of the Herdr app. A change to the job scan of `handoff.py`, or to its close of the old pane, also needs it before the merge.

1. Before the handoff, give the old coordinator one open task wait that a shell script started, and one long background command that writes to a file.
2. After the handoff, check `handoffs.jsonl`: the cleanup row of the attempt is `removed`, at most 30 seconds after the work delivery.
3. Check that the new coordinator follows the same wait, with the same deadline.
4. Check that the background command still runs.

Record each check as passed, failed, blocked or not run.

### Downstream VM trial

Use the full edition on an Apple silicon Mac with Python 3.11+, devvm 0.2.0-rc.1, Lima and Colima.
This optional trial tests Linux releases, not macOS or the clean install of gate 6.
With Homebrew, run `brew tap devvmhq/tap` before you install `devvm-rc`.
Keep Colima `default` and other devvm VMs stopped.
Set `publisher` to the trusted GitHub account for `litellm-gateway`, `openviking` and `tenant-pi-core`.
Set `domain` to your home domain. Repeat `--home-host` for other names or addresses.

Warning: A fresh install uses the caller's `OPENROUTER_API_KEY` for paid model calls through LiteLLM.
The guest user can read the gateway file. Keep the VM private.

Warning: `reset` deletes the VM, its disk, the key copy and the test data.

```sh
python3 scripts/core_test_vm.py up --github-owner "$publisher"
python3 scripts/core_test_vm.py test --home-host "$domain"
python3 scripts/core_test_vm.py reset
```

`status` and each command's `--dry-run` print the plan without starting a VM.
Use `up --help` for the default tags and the `--litellm`, `--openviking` and `--core` options.
Reset before changing tags or retrying a partial install.
`test` repeats the checks after a restart. It reports cumulative LiteLLM cost and sampled memory use.
On failure, `test` saves filtered Pi sessions and recent OpenViking logs in `~/vms/core-test-logs/<UTC time>-<run>/` when safe.
`reset` keeps these private logs. The owner deletes them after review.
Type `core-test` to confirm deletion or use `reset --yes` for unattended cleanup.
<!-- /edition:full -->

## Platforms that are not qualified

These platforms are not qualified in this release. A guide may give an adaptation for them, but marks it unqualified.

| Platform | Status | Evidence that would change the status |
| --- | --- | --- |
| [macOS on Apple silicon](macos.md) | Not qualified | Gate 6 on a clean macOS user with Homebrew or nvm Node, plus the tests and the publish check on that host. |
| Windows, also WSL | Not qualified | Gate 6 under WSL or native Windows; the kit uses POSIX paths and modes, so a native Windows run also needs a code review. |
| Browser-hosted Pi | Not qualified | Gate 6 with Pi started from a browser terminal, with the environment checks of [the first start](../../INSTALL.md#first-start). |
| Pi inside Herdr | Not qualified | Gate 6 with Pi started in a Herdr pane, plus the `herdr` component loaded and used once. |
| The `questions` component | Not qualified | An interactive session of a profile of the kit that loads the extension and shows one question dialog, plus the plain-text fallback in a session without it. |
| A temporary Herdr session | Not qualified | A named test session that starts, shows its state, stops and is deleted, with no model request, on a host that the maintainer of the release approves. |
| Install on a remote Linux host over SSH | Not qualified | The install steps run over SSH on a disposable Linux host that the maintainer of the release approves, with the identity and ownership checks recorded. |

Each run needs a record with the exact commands, the versions, and each check as passed, failed, blocked or not run. The maintainer of the release accepts the record before the status changes.

## Publish steps

[Publishing](../publishing.md) explains the publisher. `python3 scripts/publish_portable.py --help` lists its options.

1. Commit every change on your source branch. The publish command refuses a dirty working tree.
2. Run the check set once on the clean tree. For full, also run `scripts/scan.sh all` and keep its result.
3. Build the snapshot without a push. Select the class; the example builds a patch of the full edition. For the core edition, add `--edition core --remote <remote of the core repository>`. That run builds the branch `portable-core`. The inspection, the bundle, the scan and the test user take that branch.

   ```sh
   python3 scripts/publish_portable.py --no-push --class patch
   ```

   The publisher prints the matching stamp without repeating the check set. It prints the path of the draft notes, `notes: <path>`. Keep the notes outside the checkout.

   The publisher first reads the published head of the remote. It stops before the long checks in these cases:

   - The local snapshot branch (`portable`, or `portable-core` for the core edition) is not that head.
   - A local tag of the edition (`portable/*`, or `core/*` for the core edition) points at an unpublished snapshot on that head, for example after a rejected snapshot.
   - It cannot read the remote.

   Run the command that the stop line names, then build again. See [the history rules](../publishing.md#history) for `--skip-chain-check`.

4. Inspect the snapshot: `git show portable --stat`, or `git show portable-core --stat` for the core edition. Check each new file against the [publish set rules](../publishing.md#adding-a-file-to-the-portable-set) and [the public reader rules](../publishing.md#public-reader-rules). Reviewers read each added file as readers without access to the private development repository: names, paths, tracker references, service choices, historical claims, licenses and provenance, not only scanner matches.

   When the review rejects the snapshot, reset it before the next build: move the local snapshot branch back to the published head, and delete the local tag of the snapshot (`portable/*`, or `core/*` for the core edition). The stop line of the publisher names the commands: `git branch -f <snapshot branch> <published head>` and `git tag -d <tag>`. Until you do, each build of a changed publish set stops before the long checks.

   Warning: do not do a push run of an unchanged tree before that reset. It passes with `no change` and pushes the rejected snapshot.
5. Scan the snapshot commit locally with CodeQL before any push. The script requires the pinned CodeQL CLI bundle `2.27.7` (`codeql-bundle-v2.27.7`, `CODEQL_VERSION` in `scripts/codeql_scan.py`) unpacked at `~/.cache/codeql/v2.27.7/codeql`, or at the path of `--bundle`. On macOS, unpack `codeql-bundle-osx64.tar.gz`, because macOS `tar` cannot read `.tar.zst`.

   For the full edition:

   ```sh
   python3 scripts/codeql_scan.py --ref portable --edition full --extended
   ```

   For the core edition, run `python3 scripts/codeql_scan.py --ref portable-core --edition core --extended` instead. Then do run 1 of [the core test user on macOS](#core-test-user-on-macos) with this snapshot.

   Require exit 0 and `0 result(s)` on the line `edition <name>:`, not on the line `extended <name>:`:

   - Exit 1: fix each result in the code. Reset the local snapshot branch and tag as in step 4. Build a new snapshot.
   - Exit 2 or 3: no complete scan. Stop and fix the cause.

   `--extended` also prints each place that the extended rule set finds. GitHub can run that set too, but these results do not change the exit code. Before the push, compare the places with the open and the dismissed alerts of the publication repository: use the `gh api` command of step 8 with `state=open`, then with `state=dismissed`. Review each place that is in neither list like a new alert of step 8.

   The script exports only the MIT-licensed publish set into a temporary folder and runs offline with `--no-download`.
6. Before each public push, run the macOS job of the snapshot commit on a Mac of yours, from the development checkout. Run one job at a time. The example is for the full edition. For the core edition, use `--job core` and the branch `portable-core`. Before a push of the Herdr app, use `--job app --repo <checkout of the app>` and its snapshot commit.

   ```sh
   python3 scripts/mac_check.py --job full --ref "$(git rev-parse portable)"
   ```

   Require exit 0 for the exact commit of the push. Another exit code stops the push: 1 is a red step, 2 a wrong commit, 3 a Mac that did not answer, 124 the time limit. Record the commit, the test counts and the printed differences to GitHub. See [the macOS guide](macos.md#the-github-macos-jobs-before-a-public-push).
   The macOS job on GitHub in step 8 stays the second proof.
7. Push the snapshot, only after the maintainer approves the release. First set up and try [the stop record](#the-stop-record) of this release. Then run the publisher once, at the root of the repository. Use the same class as in step 3. For the core edition, keep the `PATH=...` and add the same `--edition core --remote <remote of the core repository>`:

   ```sh
   PATH='<absolute path of the folder of the small git>':"$PATH" python3 scripts/publish_portable.py --class patch
   ```

   The `PATH=...` puts the small `git` of the stop record first. The run reads the same stamp and does not repeat the check set. It writes a new notes file with the push record. Use that file for the release entry.

   A changed tree or client needs a new full check set and snapshot review before approval.

   The publisher pushes only the snapshot branch (`portable`, or `portable-core` for the core edition) and the tag of this snapshot. When you also keep the snapshot on the development remote, push the same branch and tag there by name. Never use `git push --follow-tags`.

   Then check with `git ls-remote` that each remote resolves the tag to the snapshot commit. Check that the visibility of the publication repository matches the approved visibility; portable content does not imply a public repository.

8. Wait for the CI run of the snapshot on GitHub: the workflow "Offline checks" ([continuous integration](../publishing.md#continuous-integration)). Both matrix jobs, Linux and macOS, must pass before you create the release entry. A failed job stops the release entry.
   A macOS job that GitHub has no machine for is the one exception: see [a macOS job that no machine took](#a-macos-job-that-no-machine-took).

   Then wait for the CodeQL run of the push as the second check, and list the open code-scanning alerts of the publication repository. This command only reads:

   ```sh
   gh api --paginate 'repos/<owner>/<repo>/code-scanning/alerts?state=open'
   ```

   No new open alert may exist before the release entry. Fix a new alert in the code and build a new snapshot; a dismissal on GitHub is the last choice, because it does not travel with the code. Each dismissal requires the maintainer's approval and a reason for that alert.
   For the core edition, do run 2 of [the core test user on macOS](#core-test-user-on-macos) before the release entry.
9. Review [the release notes](#release-notes) from the publisher after the last gate. Fill the placeholders. Directly before you publish the entry on the tag, look again at the stop record of step 7 and at the list of open alerts of step 8: the checks before it take time. Keep the tested snapshot unchanged.
10. Update the documentation site of the kit, if you maintain one: set the new tag in its version file and update the pages that changed.

The public history only moves forward; see [publishing](../publishing.md#history).

### The stop record

Keep one stop record for the release, for example a file `STOP` in your release folder: each person or agent that finds a reason to stop writes it there. Look at it directly before `git push`. The publisher runs its own checks first, so a look before its start is too early. This small `git`, in a folder that is first on the `PATH` of the publisher only, makes the look at the right moment:

```sh
#!/bin/sh
# Each command goes to the real Git; a push goes only when the release folder is there and has no stop record.
folder='<absolute path of the release folder>'
if [ "${1:-}" = push ] && { [ ! -d "$folder" ] || [ -e "$folder/STOP" ]; }; then
  echo 'stop record, or no release folder: no push' >&2; exit 1
fi
exec '<absolute path of the real git>' "$@"
```

Try it one time for each release, before the push. Do steps 1 to 4 in a folder outside each repository, and step 5 at the root of the repository, where the publisher runs Git:

1. Run `mkdir '<absolute path of the release folder>/STOP'`. The trial record is an empty folder: `mkdir` fails when a real stop record is there, and a person who writes a reason into the trial record gets an error.
2. Run `python3 -c 'import subprocess, sys; sys.exit(subprocess.call(sys.argv[1:]))' '<absolute path of the small git>' push --dry-run`. It must print `stop record, or no release folder: no push` and exit 1. The command starts the file from Python, as the publisher does: a shell also runs a file whose first line is not exactly `#!/bin/sh`, but the publisher passes over that file and finds the real Git.
3. Run `rmdir '<absolute path of the release folder>/STOP'`. `rmdir` never removes a file, so a reason that a person put there stays.
4. Run the command of step 2 again. Now the real Git must refuse with `not a git repository`.
5. Run `PATH='<absolute path of the folder of the small git>':"$PATH" sh -c 'command -v git'`. It must print exactly the absolute path of step 2, because the publisher calls plain `git`. A relative folder fails here.

When `mkdir` or `rmdir` finds a real stop record, do not push. Another wrong result means a wrong path or a wrong script: correct it and do the trial again.

### A macOS job that no machine took

A macOS job can stay queued, or end as cancelled, because GitHub has no machine for it. It counts as "no machine" only when the API shows that no runner took it in any attempt of the run. A rerun hides the earlier attempts, so list them all:

```sh
gh api --paginate 'repos/<owner>/<repo>/actions/runs/<run id>/jobs?filter=all' --jq '.jobs[] | {name, id, run_attempt, head_sha, status, conclusion, runner_id, runner_name, steps: (.steps | length)}'
```

Require for each row of the macOS job: the snapshot commit as `head_sha`, a `runner_id` of `0` or `null`, an empty or `null` `runner_name` and `0` steps. Only two pairs count: `status` `queued` with `conclusion` `null`, and `status` `completed` with `conclusion` `cancelled`. A row for each attempt from 1 to the last must be there. Read it again directly before the release entry, because the job can start later. An answer that you cannot read is no proof. With the approval of the maintainer, the passed run of step 6 for the same commit then stands in for this job, and the release entry says so. Each other job that did not pass stops the release entry.

## The Pi Roam core track

`tenant-pi-roam-core` is the core edition of a fork of Pi and Pi Roam. It has its own scripts and version numbers, so the classes and the gate numbers above do not apply to it. Run the commands in a clean checkout of its source, outside the kit.

The repository is public: a push is public at once. Each of steps 1 to 6 must pass for the exact commit before the push. The first public step of any new repository also needs the sign-off of the maintainer.

1. Prepare the checkout and build the snapshot without a push:
   - Set the local branch `local-dev` to the approved source commit. The script builds from this branch, not from the commit that is checked out.
   - Put the deny list of Pi Roam into `.local/host-values.deny`. The script refuses a missing or empty list.
   - Fetch the published tags and set the local branch `portable-core` to the published head. Without this branch, the snapshot gets no parent:

     ```sh
     git fetch <core remote> 'refs/heads/portable-core:refs/remotes/<core remote>/portable-core' 'refs/tags/core-v*:refs/tags/core-v*'
     git branch --no-track -f portable-core <core remote>/portable-core
     ```

   - After a rejected snapshot that was never pushed, run the two commands above again and delete only its local tag: `git tag -d core-vX.Y.Z`. Do this before the next build. Otherwise the rejected snapshot becomes the parent of the new one, and the push publishes it. Never delete a published tag.
   - Build: `sh scripts/promote.sh --edition core --version X.Y.Z`. Then run `git rev-parse 'portable-core^@'`. It must print only the published head.

   Record the commit and the tag object. Write the notes in a folder outside the checkout. Make the package list `sbom.cdx.json` (a software bill of materials, SBOM) there too, because the script refuses a checkout with a new file. Run this command in a scratch clone of the tag, in a folder with the name `tenant-pi-roam-core`, because npm writes the folder name into the list:

   ```sh
   npm sbom --package-lock-only --sbom-format cyclonedx | jq --arg commit "$(git rev-parse HEAD)" '.metadata.component.properties += [{name: "release-commit", value: $commit}]' > '<release folder>/sbom.cdx.json'
   ```

   The notes and the package list must name the snapshot commit. A new commit starts steps 2 to 6 again.
2. Run `sh scripts/scan.sh --level fail tree` and `sh scripts/scan.sh --level fail history` on the snapshot three times, one time with each private deny list: the kit, the terminal server and Pi Roam. The script reads the list from `.local/host-values.deny`, so use one scratch clone for each list. Scan the notes and the package list in the same way, as tracked files of a scratch repository. Put a value of each list into a scratch copy one time: the scan must find it. Scan again when the tree, the history, the notes or the package list changes. Review each hit; only a reviewed public value, for example the account name, can stay.
3. Scan the full tree with the CodeQL bundle of step 5 of [the publish steps](#publish-steps). `scripts/codeql_scan.py` does not read this repository, so call the CodeQL program itself. Scan each language of the matrix in `.github/workflows/core-codeql.yml` (now `actions`, `javascript-typescript`, `python` and `rust`) with `--build-mode=none` and the code-scanning suite of that language, for example `codeql/rust-queries:codeql-suites/rust-code-scanning.qls`. The database and the analysis of each language must succeed before the push. The scan takes about 25 minutes: start it when the snapshot exists. Compare the results with the list of known alerts. A new alert stops the release until it is reviewed and, when it is real, fixed.
4. Run the tests:
   - Each step of the jobs `checks` and `security` in `.github/workflows/core-checks.yml`, on Linux, in a clean clone of the snapshot with its whole history. The workflow is the source of the commands.
   - The network test, in a closed network that records each request: start Pi, Pi Roam and `pi-env`, also with old Radius settings. Radius is the hosted service of upstream. Require 0 requests to it, and a control run that the record does show.
   - The script tests of the macOS job in `.github/workflows/core-checks.yml`, on a Mac of yours. GitHub does not always have a macOS machine. `scripts/mac_check.py` has no job for this repository.
   - When the installer changed: an update from the last real release, with a running daemon. The daemon must go on, and a second installation must change nothing.
5. Get the council, three independent reviews of the snapshot commit. Require `High: 0` in each one. A fix makes a new commit.
6. Do the push dry run, then compare the visibility of the repository, each remote ref, and the hashes of the local commit and tag with your record:

   ```sh
   sh scripts/promote.sh --edition core --tag core-vX.Y.Z --push <core remote> --dry-run
   gh repo view '<account>/tenant-pi-roam-core' --json visibility --jq .visibility
   git ls-remote 'https://github.com/<account>/tenant-pi-roam-core.git'
   git rev-parse portable-core core-vX.Y.Z
   ```

   Expected values:
   - The visibility is `PUBLIC`.
   - The remote refs are the same as after the last release, and the tag `core-vX.Y.Z` is not there yet.
   - The `URL:` line of the push plan names the repository that the next two commands check.
   - The local commit and the tag object are the recorded ones, and `git rev-parse 'portable-core^@'` prints only the published head.

   Another value stops the push. Never force a push, and never move a published tag: make a new version.
7. After the approval of the maintainer, repeat step 6, because the checks can be out of date. Look at the stop record of the release directly before the push command, which is the first command of step 6 without `--dry-run`. The small `git` of [the stop record](#the-stop-record) does not stop this push: `promote.sh` calls `git -c ... push`, so the first word is not `push`. A stop record that comes after the start of the script stops nothing. Then compare the remote refs again: only `portable-core` (with `HEAD`) and the new tag changed.
8. Wait for the workflows "Core checks" and "Core CodeQL" on the pushed commit. Each job must be green. The one exception is a macOS job that no runner took: [its rule](#a-macos-job-that-no-machine-took) applies, with the Mac run of step 4 as the proof. Then look at the stop record again, and compare the open code-scanning alerts with the known ones; the `gh api` command of step 8 of [the publish steps](#publish-steps) lists them. A green CodeQL job can still report a new alert. A new alert stops the release entry until it is reviewed.
9. Create the release entry from the scanned files, and add the package list:

   ```sh
   gh release create core-vX.Y.Z --repo '<account>/tenant-pi-roam-core' --verify-tag --title core-vX.Y.Z --notes-file '<release folder>/<notes file>' '<release folder>/sbom.cdx.json'
   ```

10. Check the release as a stranger, without a sign-in: the page opens, a clone of the tag gives the recorded commit, and the latest entry is the new tag with its package list. Then compare the open code-scanning alerts with the known ones a second time, and review each new alert.

## Release after a pin move

A pin move changes the runtime contract, so it needs the full class and `scripts/scan.sh all`. A fast track leaves gate 6 not run. It needs the approval of the maintainer, and it is not a fully qualified release.

1. Detect the candidate and read its notes with [the update checks](../pi-update.md). Record the effect of each entry on `install.sh`, the settings template, the extensions, the skills and the package APIs. Resolve each required migration first.
2. On a topic branch, move the pin with `pin`, then run `qualify` once. Qualification runs the full check set in the candidate copy, so do not repeat it in the worktree. Record each step with its exit code in the commit body. Compare an unexplained failure with the unchanged base, and name each accepted baseline failure.
3. Get an independent review of the pin diff and its evidence. Then merge it.
4. On the merged `main`, run `python3 scripts/check.py --stamp-status`, or the full check set once when the stamp is missing. When the check set fails, revert the merge and stop the release until a fix passes.
5. Run gate 5 with `scripts/scan.sh all`. A development result at level `warn` is not the snapshot result; the snapshot needs the pre-push record at level `fail`.
6. For a fast track, record gate 6 as not run and the qualification as `fast track: gate 6 not run, approved by the maintainer`. Record each part of gate 7.
7. Follow [the publish steps](#publish-steps) with `--class full`.

Pitfalls:

- A worktree can lack the Pi peer packages after `npm ci`. Qualification links its own copies to the candidate installation.
- A commit body must contain no machine path: the history scan reads commit messages, not only file content.
- After the release, reinstall each changed skill that a host uses with the installer in its folder under `packages/tenantext/skills/`, after approval of the local writes.

## Release notes

The publication service is the Git host of the published repository, for example GitHub.
The publisher writes a draft notes file outside the snapshot, with the template of the class. It fills the identity, the pin, the update block for clients, the stamp record, the snapshot-range line and the changes. The maintainer fills each other placeholder in angle brackets after the last gate: the qualification, `scan.sh all`, gates 6 and 7, the full URL of [the platforms that are not qualified](#platforms-that-are-not-qualified) at the tag, the known defects and the open gaps.
The snapshot holds no notes file, because a later file changes the tested tree.

- Never write "passed" for a gate that did not run. Do not write "all modules work" when only the core trial ran.
- The skipped-test count depends on the client. Record the count and the client from the check result, not from another client.
- Check the notes against [the public reader rules](../publishing.md#public-reader-rules) before you create the entry. The publish check does not read them, because they are not in the publish set.
- The release entry is Markdown: each list item is one line on the release page.
- The notes of the core edition name the stand-in provider of the core test user and say what was not tested: a GitHub Copilot login, the answers of its models and its quota meter.

Warning: a list of changes that you copy from commit messages can hold references to a private tracker. Check the list against the public reader rules.

Only the maintainer of the release creates the entry, after approval of the notes and after the CI run passed.

Warning: a release entry is public when the repository is public.

Warning: the help of `gh release create` says that a published release locks its tag when the repository has release immutability on.

With GitHub, from the saved notes file:

```sh
gh release create '<tag>' --repo '<owner>/<repo>' --verify-tag --title '<tag>' --notes-file '<notes file>'
gh release view '<tag>' --repo '<owner>/<repo>' --json tagName,isDraft,url
```

`--verify-tag` stops the command when the remote repository does not have the tag. The view must print the tag, `isDraft` as `false`, and the URL of the entry.

Not verified: the commands for a publication service other than GitHub.
