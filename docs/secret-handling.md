# Secret handling

`scripts/scan.sh` finds secrets and host values before they go to a remote. It needs no network. To use it in a clone, [install Betterleaks](#install-betterleaks), then [install the hooks](#hooks).

The files of the scan hold the details:

- The comment at the top of `scripts/scan.sh`: the modes, what each mode reads, the levels, the environment variables, the exit codes and the host needs. tenant-pi builds no image, so there is no image mode.
- The header of each list file: its format. The files are `scripts/host-values.deny`, `scripts/host-values.regex`, `scripts/host-values.allow`, `scripts/host-values.allow-lines` and `.gitleaks.toml`.

## What the scan finds

The scan has three classes of finding:

- A secret: a rule of `.gitleaks.toml`. It always fails.
- A host value: text that identifies a private host, such as its private network, its host names, its owner names and its state directories. It fails at level `fail` and prints a warning at level `warn`. The branch `portable` and a tag `portable/*` must not contain host values, so the default level there is `fail`. Elsewhere it is `warn`; [the push hook](#hooks) is stricter.
- A policy finding: a tracked file that can hide content from the scan. It always fails.

A finding names the file, the line and the rule. It never shows the secret value.

When to use each mode:

- `staged`: the hooks `pre-commit` and `pre-merge-commit` run it.
- `history <range>`: the commits of a branch before you merge or push it.
- `all`: before a full release, the only class that requires it; see [the release checklist](guides/release-checklist.md#gate-5-the-scan-record).
- `selftest`: after a change of a deny list. It proves that each rule still finds its sample.

### Deny lists

Do not copy a line of the local list into a tracked file, a report or a commit message: that puts the host value where the scan forbids it.

| List | Holds | Rule ids |
| --- | --- | --- |
| `scripts/host-values.deny`, tracked | Generic patterns only | `host-value-<n>` |
| `.local/host-values.deny`, untracked | The values of one host, on that host | `host-value-local-<n>` |

The local list is optional: a clone of a published snapshot has none. A linked worktree uses the local list of the main checkout.

For a rule of the local list, the output gives the rule id only, so a scan prints no value of that list on the screen, in a hook or in a log. To see the pattern of `host-value-local-<n>`, read pattern `<n>` of `.local/host-values.deny` on that host.

`scripts/publish_check.py` reads the same deny lists, the allow list and the accepted lines for the files of the publish set; see [the public reader rules](publishing.md#public-reader-rules).

### Exceptions

- `scripts/host-values.allow` holds exact URLs that can stay in tracked files.
- `scripts/host-values.allow-lines` holds single lines that the maintainer accepted, by path and hash of the exact text. The hash accepts the line for every deny-list rule, now and later. Review the list when the deny lists change.
- At level `warn`, the scan skips host-value findings in the paths of `scripts/dev-only-files.txt`. At level `fail`, there is no such exception. A portable snapshot excludes these paths.

No exception hides a secret finding, a policy finding or a finding of `scripts/host-values.regex`.

### Policy findings

| Policy | Why |
| --- | --- |
| A tracked file named `.gitleaksignore`, `.gitleaksbaseline`, `.betterleaksignore` or `.betterleaksbaseline` | Such a file can hide a finding. |
| A tracked file in `.local/` at the root | `.local/` holds values of one host, and the scan does not report the patterns of its deny list. |
| A tracked archive, database dump or Git bundle | The scan cannot read the content line by line. |

A "gitleaks:allow" or "betterleaks:allow" comment hides no finding, not even a host value.

### Blind spots

The scan does not find or read these:

- The content of an archive in `staged` and `history`, and an archive of a format that the policy check does not know.
- A secret that is split over lines, encrypted, or encoded in more levels than the scan decodes.
- The names and e-mail addresses of authors and committers, tag messages and notes.
- A commit or a push without the hooks. They run only where `scripts/install-hooks.sh` ran, they stop after the repository moves, and `--no-verify` skips them; see [Hooks](#hooks).

## Rules for changes

1. Allowlist secrets by content only: `regexes` or `stopwords` in `.gitleaks.toml`. Do not add `paths` for secret rules. A path allowlist hides each future secret in that path.
2. Keep each allowlist entry narrow. Write the reason in a comment above it.
3. An allowlist must not name a host-value rule in `targetRules`. The scan stops with exit 2 when it does.
4. Test each change of the scan:
   - After a change of `.gitleaks.toml`, `scripts/scan.sh` or a tracked `scripts/host-values.*` file, run `sh tests/test_scan.sh`. When one of these files is staged, except `scripts/host-values.allow-lines`, the pre-commit hook also runs `scripts/scan.sh selftest`.
   - After a change of `.local/host-values.deny`, run `scripts/scan.sh selftest`.
5. Do not add a value of a real host to `scripts/host-values.deny`; add it to `.local/host-values.deny`.
6. Add a line to `scripts/host-values.allow` or `scripts/host-values.allow-lines` only after a decision of the maintainer. Then follow [the accepted host values](#accepted-host-values-in-the-publish-set).
7. `scripts/host-values.regex` must not contain an address. Its header gives the format of a rule and its sample.
8. Do not write a token or a host value into a tracked file, also not into a test. Build it at run time from parts, as `tests/test_scan.sh` does.
9. Do not use `gitleaks:allow`, `betterleaks:allow`, `.gitleaksignore`, `.betterleaksignore` or a baseline to accept a finding. Correct the content, or add a narrow content allowlist (rules 1 and 2).

`.gitleaks.toml` keeps the rule set of gitleaks v8.30.1 under Betterleaks. Its header lists the differences from the default configuration. A change of the rule set is a separate decision: for it, take the default configuration of the new rule set, apply the differences of the header again, and run `sh tests/test_scan.sh`.

## Scanner

The scanner is the Betterleaks binary at the version that `BETTERLEAKS_VERSION` in `scripts/scan.sh` pins. A missing binary or another version stops the scan with exit code 2. `BETTERLEAKS_BIN` names another binary.

### Pinned checksums

The [Betterleaks v1.9.0 release](https://github.com/betterleaks/betterleaks/releases/tag/v1.9.0) has one archive for each platform. The lines below come from its `checksums.txt`.

| File | SHA-256 |
| --- | --- |
| `betterleaks_1.9.0_linux_x64.tar.gz` | `f8b185a39ffcece2a1ca82bf3a4e7435cd81963ffd16b7a9128daf75f35f6de7` |
| `betterleaks_1.9.0_linux_arm64.tar.gz` | `1d39116e0a58dc94574715e2aa12a2dbd5062f193eee3fec011fef6ba06bd13b` |
| `betterleaks_1.9.0_darwin_arm64.tar.gz` | `83dd7eaab13d44a1e8e347a17064cdef153a1478db473276d41b38d55613d3f2` |
| `betterleaks`, extracted from the linux x64 archive | `0ace40b41652344608f89967fe93c6caf4faae9a4df20423632c7efb02a4d4e1` |

The extracted binary has a pinned checksum for linux x64 only. On the other platforms, the checksum of the archive covers the binary.

### Install Betterleaks

The commands are for linux x64. On another platform, change them first:

- **linux arm64:** in steps 2, 3 and 5, use the file name `betterleaks_1.9.0_linux_arm64.tar.gz`, with its checksum in step 3. Leave out step 6.
- **macOS:** do the same with `betterleaks_1.9.0_darwin_arm64.tar.gz`. In step 3, use `shasum -a 256 -c` in place of `sha256sum -c`. [The macOS guide](guides/macos.md#scanner-the-betterleaks-binary) gives the other differences.

1. Make an empty directory and go into it.

   ```sh
   cd "$(mktemp -d)"
   ```

   `pwd` must print the new directory.

2. Download the archive.

   ```sh
   curl -fsSLO https://github.com/betterleaks/betterleaks/releases/download/v1.9.0/betterleaks_1.9.0_linux_x64.tar.gz
   ```

   It must end with exit code 0.

3. Check the archive against the pinned line.

   ```sh
   echo 'f8b185a39ffcece2a1ca82bf3a4e7435cd81963ffd16b7a9128daf75f35f6de7  betterleaks_1.9.0_linux_x64.tar.gz' | sha256sum -c
   ```

   The command must print `betterleaks_1.9.0_linux_x64.tar.gz: OK`. Stop at any other output.

4. Optional, with `cosign`: check the signature of `checksums.txt`. Download `checksums.txt` and `checksums.txt.sigstore.json` from the release into the same directory, then run:

   ```sh
   cosign verify-blob --bundle checksums.txt.sigstore.json \
     --certificate-identity https://github.com/betterleaks/betterleaks/.github/workflows/release.yml@refs/tags/v1.9.0 \
     --certificate-oidc-issuer https://token.actions.githubusercontent.com \
     checksums.txt
   ```

   The command must print `Verified OK`. Then compare the line of your archive in `checksums.txt` with the pinned line. Not verified: this signature check; the kit was not tested with `cosign`.

5. Extract only the binary.

   ```sh
   tar -xzf betterleaks_1.9.0_linux_x64.tar.gz betterleaks
   ```

6. Check the extracted binary (linux x64 only).

   ```sh
   echo '0ace40b41652344608f89967fe93c6caf4faae9a4df20423632c7efb02a4d4e1  betterleaks' | sha256sum -c
   ```

   The command must print `betterleaks: OK`. Stop at any other output.

7. Install the binary into an existing directory on `PATH`. `/usr/local/bin` needs root. Without root, use a directory of your own in its place, for example `~/.local/bin`.

   ```sh
   install -m 755 betterleaks /usr/local/bin/betterleaks
   ```

8. Check the version.

   ```sh
   betterleaks version
   ```

   The command must print `1.9.0`. At another version, `command -v betterleaks` shows which binary comes first on `PATH`.

9. Return to the root of your clone. The hooks and the tests run from there, not from the download directory.

### Update Betterleaks

1. Choose the new version. Change `BETTERLEAKS_VERSION` in `scripts/scan.sh`.
2. On this page, replace the version, the file names and the checksums, in [the pinned checksums](#pinned-checksums) and in the install steps. The archive lines come from the new `checksums.txt`. Replace the checksum of the extracted binary too.
3. Change the version and the archive checksums in the Betterleaks step of `.github/workflows/checks.yml`. A development repository that keeps its own copy of the step gets the same change.
4. Find the other places with the old version, for example in the macOS guide: `git grep -n -F '<old version>'`.
5. Install the new binary with [the changed steps](#install-betterleaks).
6. Requalify: run `sh tests/test_scan.sh` from the root of the clone. Each test must pass.

## Hooks

Warning: `core.hooksPath` is shared configuration. One run of `scripts/install-hooks.sh` changes the main checkout and each worktree.

Run these commands from the root of the clone:

```sh
scripts/install-hooks.sh           # install the dispatcher, set core.hooksPath
scripts/install-hooks.sh --check   # exit 0 if installed and current
```

When `core.hooksPath` already names another folder, the install stops with exit 1 and changes nothing.

Only to remove the hooks, run `scripts/install-hooks.sh --uninstall`.

| Hook | Scan |
| --- | --- |
| `pre-commit` | `scripts/scan.sh staged`. The level follows the current branch. |
| `pre-merge-commit` | The same as `pre-commit`. `git merge` runs this hook, not `pre-commit`, when it records a merge commit without a conflict. |
| `pre-push` | One `scripts/scan.sh history` for the commits that the push sends. The strictest local or remote ref sets the level for the whole push. The level is `fail` for `portable`, `portable/*` tags, and the core refs `portable-core`, `portable-core/*` and `core/*` tags. |

Each worktree runs the hooks and `scripts/scan.sh` of its own branch; the comment at the top of `scripts/install-hooks.sh` explains how. A hook fails closed: if the branch has the scan and the hook script, `scripts/scan.sh` or the right Betterleaks binary is missing, the commit or the push stops. On a branch that never had the scan, the hook runs no scan and says so.

Warning: `git commit --no-verify` and `git push --no-verify` skip the hooks.

### After the repository moves

Warning: after a move, `core.hooksPath` names the old path. Git then finds no hook, and commits and pushes go through with no scan and no message.

1. From the root of the moved clone, run `scripts/install-hooks.sh --check`. It prints the folder that `core.hooksPath` names now, and the expected one.
2. Only when it names the `scan-hooks` folder at the old path of this repository, remove the setting:

   ```sh
   git config --unset core.hooksPath
   ```

3. Run `scripts/install-hooks.sh`, then `scripts/install-hooks.sh --check`. The check must exit 0.

### The range of a push

The pre-push hook scans the commits that the remote does not have. It knows the remote only through the remote-tracking refs `refs/remotes/<remote>/*`. Its result line has the form `pre-push: result <pass|fail>; range <revisions>; level <level>`. The release notes use that line as the snapshot-range record. For every release, follow [gate 5](guides/release-checklist.md#gate-5-the-scan-record). Record the snapshot-range result at level `fail` for both classes.

Limits of the range:

- The range is only as current as the last `git fetch <remote>` or `git push` to that remote. An old remote-tracking ref makes the range larger, so the hook can refuse a commit that the remote already has. Then run `git fetch <remote>` and push again.
- After a forced push from another clone or a change of the remote URL, run `git fetch --prune <remote>` before the push.
- A first publication to a new remote has no remote-tracking ref, so the hook scans all of the history. An old finding refuses that push.
- The hook does not scan a commit that the remote has under another ref. To scan all of the history of a ref, run `scripts/scan.sh --level fail history <ref>`.
- The hook trusts each ref under `refs/remotes/<remote>/`. A ref that a person writes with `git update-ref` makes the range smaller, with the same effect as `--no-verify`.
- Do not use two remote names where one is the start of the other, such as `a` and `a/b`.
- The hook does not scan the message of an annotated tag.

## Test

Run the test from the root of the clone:

```sh
sh tests/test_scan.sh
```

The test needs the Betterleaks binary of the pin. It runs offline in temporary repositories under `/tmp`, installs the hooks only in a temporary clone and does not change the configuration of this repository.

## Accepted host values in the publish set

The lines of `scripts/host-values.allow-lines` stay in the portable publication. The maintainer accepted each one by path and hash. The list accepts the text, not a line number. With this list, a scan at level `fail` on the tree of `portable` passes.

No line holds a host value. Each line is sample data of a tracker feature, for example a synthetic fixture of the tracker tests: the rule `tracker-reference` of the public reader check finds the form "issue" or "ticket" with a number, and it cannot tell sample data from a reference.

To change the list:

- A new or changed line needs a decision of the maintainer. Then add its path and hash to the file.
- Record a new rule, value class or reason in this section. Do not write a host value here.
- Delete an entry that matches no file.

## Project session launchers

A launcher of the kit can add the secrets of one project to a session. This needs `credsync` and `fnox`, two optional command-line tools that this kit does not ship or install.

Warning: the session still holds every ambient secret, including the provider credentials of the wrapper. The wrapper provides no secret isolation.

### Declare the secrets of a project

A portable copy has no project declaration. Create `.credsync.json` in the directory where you start the session. Replace the example host before the owner reviews and approves the file:

```json
{
  "secrets": {
    "GITEA_TOKEN": {"store": "bw", "hosts": ["forgejo.example.test"]}
  }
}
```

### What a launcher does

All launchers use one script, `packages/tenantext/skills/herdr/scripts/credsync-launch.sh`:

1. It looks for `.credsync.json` only in the current directory. Without the file, the session starts as before.
2. It asks `credsync check`, which only reads, whether the file is approved. A missing dependency or an unapproved file gives one warning, and the session starts unchanged.
3. It runs `credsync run --fallback --keep-ambient --`. Before a store read, this fallback mode prints a progress line, and it limits the whole resolve to 30 seconds. A failure to resolve prints one warning, and the session starts unchanged. The exit of the session never triggers a second start.

With `--keep-ambient`, the session keeps the whole environment, so model, MCP and memory credentials stay available. The wrapper adds only the secrets that the approved file names; they replace variables with the same names. The launchers need no `CREDSYNC_PASS` list in this mode. A later release can drop `--keep-ambient` from this one script, for all launchers. The mode does not change approval checks and store reads. A plain `credsync run` keeps its own limits and filtered environment.

An installed login file remains accessible to a harness with the same user identity.

### Which commands use it

- **Pi:** `install.sh` writes the path of the script for each Pi runtime path that it records in a launcher.
- **Herdr:** the shell of each new pane uses the script.
- **Claude Code:** `node packages/tenantext/claude-code/install-launcher.mjs --claude` links the ordinary Claude launcher into `~/.local/bin` and selects no permission mode. It keeps existing files and links, so it stops when another `claude` is there. Put `~/.local/bin` before the native Claude directory on `PATH`. Without the flag, the installer installs `tenant-claude`, whose launch action uses the same script. <!-- edition:full-line -->

## Identities that leave with a portable snapshot

A commit and an annotated tag carry the Git identity of the host that writes them, and the scan does not read [commit metadata](#blind-spots). So `scripts/publish_portable.py` writes the snapshot commit and the tag with a neutral identity and no signature. `--help` names the default identity and the variables and options that change it. A signature is left out also when the Git configuration of the host asks for one, because a signature holds the key identity of the host.
