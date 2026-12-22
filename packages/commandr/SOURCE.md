# Commandr source

<!-- source:start -->
The dry-run core comes from commit `209acaf90dc6a9263d1f1ab285c38c5c754c698c`.
The source repository has this commit on its `main`.
<!-- source:end -->

The kit keeps `commandr.mjs`, `refresh_core.py`, the package metadata and the user instructions outside `commandr-core/`.

## Replace the copy

Run this command from the root of the kit. It replaces the core, its two test files and the commit above as a whole:

```sh
python3 -B packages/commandr/refresh_core.py <source clone> [<commit>]
```

The default commit is `main` of the source clone. The command only reads that clone. It writes nothing in these cases:

- A source file is missing, or a kit edit does not match.
- A file names a relative path that is not a file of the copy. The path counts from the folder of that file. Only `cli.mjs` may name `dryrun.mjs`, `report.mjs` and `headstart.mjs`, each in a lazy import.
- `commandr-core/` holds an entry that is not a file of the copy. Move or delete it first: the command deletes no file.
- A target is a symbolic link or not a regular file.

The command replaces a target that is a hard link. The other name keeps the old file with its bytes and mode.

The check does not prove that `cli.mjs` loads these modules only for a refused command. Then run `npm test` in `packages/commandr`.

## Runtime copy

`commandr-core/` holds `classify.mjs`, `cli.mjs`, `core.mjs`, `jsonl.mjs`, `judge.mjs`, `policy.md`, `reader.mjs` and `rules.mjs`. Each file is an exact copy. Do not edit the copy: a fault of the core goes to the source repository.

These source files stay out:

- The evaluation runners, their data and the head start module.
- `report.mjs`, because it imports an evaluation runner and a module outside the core.
- `dryrun.mjs` and the GLiDE judge, because only the refused command `dryrun` loads them.
- The project notes `README.md` and `CLASSIFY.md`.

`cli.mjs` still names `dryrun`, `dryrun-report` and `headstart`. The kit command refuses these commands and `report` with exit code 2, and it loads no core file for them.

## Test copy

`refresh_core.py` makes these edits in the tests (`EDITS`):

- `test/commandr-core.test.ts`: the scratch folder is below `tmpdir()`, not beside the test in the checkout.
- `test/commandr-core-classify.test.ts`: no import of the evaluation runner, and no test of it.
- `test/commandr-core-classify.test.ts`: `the team` in place of a personal name.

`test/command.test.ts` belongs to the kit.
