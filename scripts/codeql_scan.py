#!/usr/bin/env python3
"""Scan an exported publish set with the local CodeQL CLI bundle before a push.

Exports only the reviewed MIT-licensed publish set of a commit into a new temporary
folder and passes only that folder to CodeQL. Never scans a checkout, never runs in CI,
never downloads query packs, and never uploads results.
"""
import argparse
from collections import Counter
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.parse

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.dont_write_bytecode = True
_SCRIPTS = str(ROOT / "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

from publish_check import publish_files, tracked_files  # noqa: E402
from publish_portable import extract_snapshot_tar, snapshot_tree  # noqa: E402
from validate import Invalid  # noqa: E402

CODEQL_VERSION = "2.27.7"
BUNDLE_RELEASE_TAG = f"codeql-bundle-v{CODEQL_VERSION}"
BUNDLE_RELEASE_URL = f"https://github.com/github/codeql-action/releases/tag/{BUNDLE_RELEASE_TAG}"

EXIT_CLEAN = 0
EXIT_FINDINGS = 1
EXIT_BUNDLE = 2
EXIT_ERROR = 3

LANGUAGES = (
    ("javascript-typescript", "javascript"),
    ("python", "python"),
    ("actions", "actions"),
)
EDITION_CHOICES = ("full", "core", "both")


class BundleError(Exception):
    """Missing CodeQL bundle or version mismatch (exit 2)."""


class ScanError(Exception):
    """Any other input, export, or scanner error (exit 3)."""


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        raise SystemExit(EXIT_ERROR)


def default_bundle_dir():
    return Path.home() / ".cache" / "codeql" / f"v{CODEQL_VERSION}" / "codeql"


def bundle_help_message(reason, bundle_dir):
    return "\n".join((
        f"codeql_scan: {reason}",
        f"Pinned CodeQL bundle: {CODEQL_VERSION} (release {BUNDLE_RELEASE_TAG})",
        f"Expected bundle folder: {bundle_dir}",
        f"Download from: {BUNDLE_RELEASE_URL}",
        f"Linux: unpack codeql-bundle-linux64.tar.zst (or .tar.gz) into ~/.cache/codeql/v{CODEQL_VERSION}/",
        f"macOS: unpack codeql-bundle-osx64.tar.gz into ~/.cache/codeql/v{CODEQL_VERSION}/ "
        "(macOS tar cannot read .tar.zst)",
    ))


def codeql_env():
    """Child environment without GitHub registry tokens."""
    return {k: v for k, v in os.environ.items() if k not in ("GITHUB_TOKEN", "CODEQL_REGISTRIES_AUTH")}


def check_bundle(bundle_dir):
    """Return `(binary_path, version)` when the bundle exists and matches `CODEQL_VERSION`."""
    bundle_path = Path(bundle_dir).expanduser()
    binary = bundle_path / "codeql"
    if not bundle_path.is_dir() or not binary.is_file() or not os.access(binary, os.X_OK):
        raise BundleError(bundle_help_message(f"bundle binary missing or not executable: {binary}", bundle_path))
    try:
        result = subprocess.run(
            [str(binary), "version", "--format=terse"],
            env=codeql_env(),
            text=True,
            capture_output=True,
        )
    except OSError as exc:
        raise BundleError(bundle_help_message(f"cannot run {binary}: {exc}", bundle_path)) from exc
    if result.returncode != 0:
        raise BundleError(
            bundle_help_message(f"codeql version failed (exit {result.returncode})", bundle_path)
        )
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    actual = lines[0] if lines else ""
    if actual != CODEQL_VERSION:
        raise BundleError(
            bundle_help_message(
                f"bundle version is {actual or 'unknown'}, expected {CODEQL_VERSION}",
                bundle_path,
            )
        )
    return binary.resolve(), actual


def resolve_commit(root, ref):
    """Resolve `ref` to a full commit hash in `root`."""
    if not ref or ref.startswith("-"):
        raise ScanError(f"invalid commit reference: {ref}")
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
            cwd=root,
            text=True,
            capture_output=True,
        )
    except OSError as exc:
        raise ScanError(f"cannot run git: {exc}") from exc
    commit = result.stdout.strip()
    if result.returncode != 0 or not commit:
        raise ScanError(f"commit not found: {ref}")
    return commit


def prepare_out_dir(out_arg):
    """Create and write-probe `--out` before starting any scan."""
    if out_arg is None:
        return None
    out_dir = Path(out_arg).expanduser()
    try:
        if out_dir.exists() and not out_dir.is_dir():
            raise ScanError(f"--out is not a directory: {out_dir}")
        out_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=out_dir, prefix=".codeql-scan-probe-", delete=True) as probe:
            probe.write(b"0")
            probe.flush()
    except OSError as exc:
        raise ScanError(f"cannot write to --out directory {out_dir}: {exc}") from exc
    return out_dir.resolve()


def export_publish_set(root, commit, edition, destination):
    """Build the publish set of `commit` for `edition` and extract only that tree into `destination`."""
    tracked = tracked_files(root, commit)
    if tracked is None:
        raise ScanError(f"cannot read tracked files at {commit[:8]}")
    try:
        paths = publish_files(tracked, root=root, ref=commit, edition=edition)
        tree = snapshot_tree(root, paths, commit, edition)
    except (Invalid, SystemExit, subprocess.CalledProcessError, OSError) as exc:
        raise ScanError(f"cannot build {edition} publish set at {commit[:8]}: {exc}") from exc
    try:
        archive = subprocess.run(["git", "archive", "--format=tar", tree], cwd=root, capture_output=True)
    except OSError as exc:
        raise ScanError(f"git archive failed for {edition}: {exc}") from exc
    if archive.returncode != 0:
        detail = archive.stderr.decode("utf-8", "replace").strip()
        raise ScanError(f"git archive failed for {edition} ({tree[:8]}): {detail}")
    try:
        destination.mkdir(parents=True, exist_ok=True)
        with tarfile.open(fileobj=io.BytesIO(archive.stdout), mode="r:") as bundle:
            extract_snapshot_tar(bundle, destination)
    except (SystemExit, tarfile.TarError, OSError) as exc:
        raise ScanError(f"cannot extract {edition} publish set: {exc}") from exc
    return len(paths)


def run_codeql(cmd, cwd, label):
    """Run one CodeQL CLI command and raise `ScanError` on non-zero exit."""
    try:
        result = subprocess.run(cmd, cwd=cwd, env=codeql_env(), text=True, capture_output=True)
    except OSError as exc:
        raise ScanError(f"{label}: {exc}") from exc
    if result.returncode != 0:
        lines = [line.strip() for line in (result.stderr or result.stdout).splitlines() if line.strip()]
        tail = lines[-1] if lines else "no output"
        raise ScanError(f"{label} failed (exit {result.returncode}): {tail}")


def parse_sarif(sarif_path):
    """Return `(rule_id, relative_path, start_line)` tuples from one SARIF file."""
    try:
        data = json.loads(Path(sarif_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ScanError(f"cannot read SARIF file {sarif_path}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("runs"), list) or not data["runs"]:
        raise ScanError(f"missing or invalid SARIF runs in {sarif_path}")
    found = []
    for run in data["runs"]:
        if not isinstance(run, dict) or not isinstance(run.get("results"), list):
            raise ScanError(f"missing or invalid SARIF results in {sarif_path}")
        for item in run["results"]:
            if not isinstance(item, dict):
                raise ScanError(f"invalid SARIF result in {sarif_path}")
            rule = item.get("ruleId") or (item.get("rule") or {}).get("id") or "unknown"
            locations = item.get("locations") or []
            uri = "<unknown>"
            line = 0
            if locations and isinstance(locations[0], dict):
                physical = locations[0].get("physicalLocation") or {}
                artifact = physical.get("artifactLocation") or {}
                if artifact.get("uri"):
                    uri = urllib.parse.unquote(str(artifact["uri"]))
                region = physical.get("region") or {}
                if isinstance(region.get("startLine"), int):
                    line = region["startLine"]
            found.append((str(rule), uri, line))
    return found


def scan_edition(codeql_bin, root, commit, edition, *, work_dir, sarif_dir, extended, threads):
    """Export one edition of `commit` into `work_dir` and analyze it with CodeQL."""
    export_dir = (work_dir / f"export-{edition}").resolve()
    if export_dir == Path(root).resolve():
        raise ScanError("export directory must not be the checkout root")
    default_results = []
    extended_results = []
    try:
        export_publish_set(root, commit, edition, export_dir)
        for lang, pack in LANGUAGES:
            db_dir = work_dir / f"db-{edition}-{lang}"
            try:
                create_cmd = [
                    str(codeql_bin), "database", "create", str(db_dir),
                    f"--language={lang}",
                    f"--source-root={export_dir}",
                    f"--threads={threads}",
                    "--overwrite",
                ]
                run_codeql(create_cmd, cwd=work_dir, label=f"database create ({edition}, {lang})")

                default_sarif = sarif_dir / f"{edition}-{lang}-code-scanning.sarif"
                analyze_cmd = [
                    str(codeql_bin), "database", "analyze", str(db_dir),
                    f"codeql/{pack}-queries:codeql-suites/{pack}-code-scanning.qls",
                    "--format=sarif-latest",
                    f"--output={default_sarif}",
                    f"--sarif-category=/language:{lang}",
                    "--no-download",
                    f"--threads={threads}",
                ]
                run_codeql(analyze_cmd, cwd=work_dir, label=f"database analyze default ({edition}, {lang})")
                default_results.extend(parse_sarif(default_sarif))

                if extended:
                    ext_sarif = sarif_dir / f"{edition}-{lang}-security-extended.sarif"
                    ext_cmd = [
                        str(codeql_bin), "database", "analyze", str(db_dir),
                        f"codeql/{pack}-queries:codeql-suites/{pack}-security-extended.qls",
                        "--format=sarif-latest",
                        f"--output={ext_sarif}",
                        f"--sarif-category=/language:{lang}",
                        "--no-download",
                        f"--threads={threads}",
                    ]
                    run_codeql(ext_cmd, cwd=work_dir, label=f"database analyze security-extended ({edition}, {lang})")
                    extended_results.extend(parse_sarif(ext_sarif))
            finally:
                shutil.rmtree(db_dir, ignore_errors=True)
    finally:
        shutil.rmtree(export_dir, ignore_errors=True)
    return sorted(default_results), sorted(extended_results)


def build_parser():
    parser = _ArgumentParser(prog="codeql_scan.py", description=__doc__)
    parser.add_argument("--ref", default="HEAD", help="Git commit or ref to scan (default: HEAD)")
    parser.add_argument("--edition", choices=EDITION_CHOICES, default="both",
                        help="edition to scan: full, core, or both (default: both)")
    parser.add_argument("--out", default=None, help="directory for SARIF output files (optional)")
    parser.add_argument("--bundle", default=None,
                        help=f"unpacked CodeQL bundle directory (default: ~/.cache/codeql/v{CODEQL_VERSION}/codeql)")
    parser.add_argument("--extended", action="store_true",
                        help="also run security-extended and print its results by rule (never changes exit code)")
    return parser


def main(argv=None, root=ROOT):
    parser = build_parser()
    args = parser.parse_args(argv)
    bundle_dir = Path(args.bundle).expanduser() if args.bundle is not None else default_bundle_dir()
    try:
        codeql_bin, version = check_bundle(bundle_dir)
        commit = resolve_commit(Path(root), args.ref)
        out_dir = prepare_out_dir(args.out)
        editions = ("full", "core") if args.edition == "both" else (args.edition,)
        threads = min(4, max(1, os.cpu_count() or 1))
        print(f"codeql: bundle {version}, commit {commit[:8]}", flush=True)
        total = 0
        with tempfile.TemporaryDirectory(prefix="tenant-pi-codeql-") as temp_name:
            work_dir = Path(temp_name).resolve()
            sarif_dir = out_dir if out_dir is not None else (work_dir / "sarif")
            sarif_dir.mkdir(parents=True, exist_ok=True)
            for edition in editions:
                results, ext_results = scan_edition(
                    codeql_bin, Path(root), commit, edition,
                    work_dir=work_dir, sarif_dir=sarif_dir,
                    extended=args.extended, threads=threads,
                )
                for rule, path, line in results:
                    print(f"{rule} {path}:{line}", flush=True)
                print(f"edition {edition}: {len(results)} result(s)", flush=True)
                if args.extended:
                    print(f"extended {edition}: {len(ext_results)} result(s)", flush=True)
                    counts = Counter(rule for rule, _, _ in ext_results)
                    for name, count in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
                        print(f"  {name}: {count}", flush=True)
                        for rule, path, line in ext_results:
                            if rule == name:
                                print(f"    {rule} {path}:{line}", flush=True)
                total += len(results)
        return EXIT_FINDINGS if total > 0 else EXIT_CLEAN
    except BundleError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_BUNDLE
    except ScanError as exc:
        print(f"codeql_scan: error: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
