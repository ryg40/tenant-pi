#!/usr/bin/env python3
"""Snapshot the reviewed publish set from HEAD onto the `portable` branch and push it.

You can keep private notes in your source copy and publish only reviewed files.
This command takes the publish set from committed HEAD (never the working tree),
chains it onto the previous snapshot, tags it, and pushes it to your chosen remote.
It writes draft release notes to a new system temporary file, or to the path given
by `--notes`. There is no option to replace or restart the public history.

The snapshot commit and the tag carry a neutral identity and no signature, so that the
Git identity and the signing key of the publishing host do not leave with a snapshot.
"""
import argparse
import datetime
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT / "scripts"))

import edition_blocks  # noqa: E402
import edition_check  # noqa: E402
from check import stamp_path  # noqa: E402
from publish_check import (  # noqa: E402
    EDITIONS, EDITION_ALLOW_REL, EDITION_LIST_REL, check, edition_excludes, excluded_files, public_report,
    publish_files, tracked_files,
)

DEFAULT_NAME = "tenant-pi portable"
DEFAULT_EMAIL = "portable@tenant-pi.invalid"
NAME_VARIABLE = "TENANT_PI_PUBLISH_NAME"
EMAIL_VARIABLE = "TENANT_PI_PUBLISH_EMAIL"
# A signature would carry the key identity of the host.
NO_SIGNATURE = ("-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", "-c", "tag.forceSignAnnotated=false")


def git(*args, root=ROOT, env=None, check_call=True, input=None):
    result = subprocess.run(["git", *args], cwd=root, env=env, text=True, capture_output=True, input=input)
    if check_call and result.returncode != 0:
        raise SystemExit(f"git {' '.join(args)}: {result.stderr.strip()}")
    return result.stdout.strip()


def resolve_identity(name=None, email=None, environ=None):
    """(name, e-mail) of the snapshot commit and the tag: option, then variable, then default."""
    environ = os.environ if environ is None else environ
    name = environ.get(NAME_VARIABLE, DEFAULT_NAME) if name is None else name
    email = environ.get(EMAIL_VARIABLE, DEFAULT_EMAIL) if email is None else email
    if not name.strip():
        raise SystemExit(f"empty identity name: set --identity-name or {NAME_VARIABLE}, or unset both")
    if not email.strip():
        raise SystemExit(f"empty identity e-mail: set --identity-email or {EMAIL_VARIABLE}, or unset both")
    return name.strip(), email.strip()


def identity_env(identity):
    """The host environment with `identity` as author and committer (the tagger is the committer).

    `TZ=UTC` keeps the time zone offset of the host out of the commit date and the tag date.
    """
    name, email = identity
    return dict(os.environ, GIT_AUTHOR_NAME=name, GIT_AUTHOR_EMAIL=email,
                GIT_COMMITTER_NAME=name, GIT_COMMITTER_EMAIL=email, TZ="UTC")


def tag_prefix(edition="full"):
    return "core" if edition == "core" else "portable"


def default_branch(edition="full"):
    return "portable-core" if edition == "core" else "portable"


DEFAULT_PORTS = {22, 80, 443, 9418}
NETWORK_SCHEMES = {"https", "http", "ssh", "git"}
SCP_URL_RE = re.compile(r"^(?:(?P<user>[^/:@]+)@)?(?P<host>\[[^\]]+\]|[^/:@]+):(?P<path>.+)$")
SSH_CONFIG_TIMEOUT = 5


def _strip_git_suffix(value):
    while True:
        trimmed = value.rstrip("/")
        if trimmed.endswith(".git"):
            trimmed = trimmed[:-4]
        if trimmed == value:
            return value
        value = trimmed


def _resolve_ssh_host(host, port=None):
    """Resolve an SSH host alias via `ssh -G` (config only, no network) and fold GitHub's port-443 host."""
    resolved_host = None
    resolved_port = None
    try:
        result = subprocess.run(["ssh", "-G", "--", host], text=True, capture_output=True,
                                timeout=SSH_CONFIG_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        result = None
    if result is not None and result.returncode == 0:
        for line in result.stdout.splitlines():
            parts = line.strip().split(None, 1)
            if len(parts) != 2:
                continue
            key, value = parts[0].lower(), parts[1].strip()
            if key == "hostname" and value and resolved_host is None:
                resolved_host = value.strip("[]").lower()
            elif key == "port" and value and resolved_port is None:
                try:
                    resolved_port = int(value)
                except ValueError:
                    pass
    host = resolved_host or host
    if port is None:
        port = resolved_port
    if host == "ssh.github.com" and port == 443:
        host, port = "github.com", None
    return host, port


def normalize_remote_url(url, root=None):
    """Canonicalize a Git remote URL for comparison across HTTPS, SSH, SCP and local forms."""
    raw = url.strip()
    if not raw:
        return ""
    if "://" in raw:
        parsed = urllib.parse.urlsplit(raw)
        scheme = parsed.scheme.lower()
        if scheme in NETWORK_SCHEMES and parsed.hostname:
            host = parsed.hostname.lower()
            try:
                port = parsed.port
            except ValueError:
                port = None
            if scheme == "ssh":
                host, port = _resolve_ssh_host(host, port)
            if port in DEFAULT_PORTS:
                port = None
            path = _strip_git_suffix(parsed.path.lstrip("/").lower())
            return (host, port, path)
        if scheme == "file" and parsed.hostname in (None, "", "localhost"):
            raw = parsed.path
    else:
        match = SCP_URL_RE.match(raw)
        if match:
            host = match.group("host").strip("[]").lower()
            host, port = _resolve_ssh_host(host)
            if port in DEFAULT_PORTS:
                port = None
            path = _strip_git_suffix(match.group("path").lstrip("/").lower())
            return (host, port, path)
    candidate = Path(raw)
    if root is not None and not candidate.is_absolute():
        candidate = Path(root) / candidate
    if candidate.exists():
        resolved = str(candidate.resolve())
    else:
        with_git = Path(raw.rstrip("/") + ".git")
        if root is not None and not with_git.is_absolute():
            with_git = Path(root) / with_git
        resolved = str(with_git.resolve()) if with_git.exists() else raw
    return _strip_git_suffix(resolved)


def _remote_push_urls(remote, root):
    return {normalize_remote_url(url, root=root)
            for url in git("remote", "get-url", "--push", "--all", "--", remote, root=root).splitlines()
            if url.strip()}


def check_edition_remote(edition, remote, root=None):
    """Resolve the remote for `edition` and block cross-edition push targets."""
    root = ROOT if root is None else root
    if edition != "core":
        target = "github" if remote is None else remote
        remotes = set(git("remote", root=root).splitlines())
        if "github-core" not in remotes:
            return target
        if target == "github-core":
            raise SystemExit("full edition refuses --remote github-core")
        core_urls = _remote_push_urls("github-core", root)
        if not core_urls:
            return target
        if target in remotes:
            target_urls = _remote_push_urls(target, root)
        else:
            normalized = normalize_remote_url(target, root=root)
            target_urls = {normalized} if normalized else set()
        if target_urls & core_urls:
            raise SystemExit(f"full edition refuses --remote {target}: push URL matches remote github-core")
        return target
    if remote is None or not remote.strip() or remote == "github":
        raise SystemExit("core edition requires an explicit --remote other than github")
    remotes = set(git("remote", root=root).splitlines())
    if "://" in remote or ":" in remote or remote.startswith(("/", "./", "../", "~")) or remote not in remotes:
        raise SystemExit(f"core edition requires a configured remote name, not {remote}")
    target_urls = _remote_push_urls(remote, root)
    if not target_urls:
        raise SystemExit(f"core edition refuses --remote {remote}: no push URL configured")
    if "github" not in remotes:
        raise SystemExit("core edition requires remote github to be configured to verify that --remote is not the full repository")
    github_urls = _remote_push_urls("github", root)
    if not github_urls:
        raise SystemExit("core edition requires remote github to have a push URL to verify that --remote is not the full repository")
    if target_urls & github_urls:
        raise SystemExit(f"core edition refuses --remote {remote}: push URL matches remote github")
    return remote


def check_snapshot_branch(root, branch, edition="full"):
    """Reserve snapshot updates for the edition's namespace, never a checked-out branch."""
    git("check-ref-format", f"refs/heads/{branch}", root=root)
    is_core = branch == "portable-core" or branch.startswith("portable-core/")
    if edition == "core":
        if not is_core:
            raise SystemExit("core snapshot branch must be named portable-core or portable-core/*")
    else:
        if is_core:
            raise SystemExit("full snapshot branch must not be named portable-core or portable-core/*")
        if not (branch == "portable" or branch.startswith(("portable-", "portable/"))):
            raise SystemExit("snapshot branch must be named portable, portable-* or portable/*")
    worktrees = git("worktree", "list", "--porcelain", "-z", root=root).split("\0")
    if f"branch refs/heads/{branch}" in worktrees:
        raise SystemExit("snapshot branch is checked out in a worktree")


def published_head(root, remote, remote_branch):
    """The commit of `remote_branch` on `remote`: a hash, "" when the branch does not exist, None when unreadable.

    The second value is the error text of an unreadable remote. The read uses the push URL of a
    named remote, the URL that the push uses; a `remote` that is not a name is read as given.
    """
    ref = f"refs/heads/{remote_branch}"
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    named = subprocess.run(["git", "remote", "get-url", "--push", "--", remote], cwd=root,
                           text=True, capture_output=True)
    url = named.stdout.strip() if named.returncode == 0 and named.stdout.strip() else remote
    try:
        result = subprocess.run(["git", "ls-remote", "--heads", "--", url, ref], cwd=root, env=env,
                                text=True, capture_output=True, timeout=60)
    except subprocess.TimeoutExpired:
        return None, "no answer in 60 s"
    if result.returncode != 0:
        lines = result.stderr.strip().splitlines()
        return None, lines[0] if lines else f"exit status {result.returncode}"
    heads = [line.split("\t", 1)[0] for line in result.stdout.splitlines() if line.endswith(f"\t{ref}")]
    return (heads[0] if heads else ""), None


def is_ancestor(root, older, newer):
    return subprocess.run(["git", "merge-base", "--is-ancestor", older, newer], cwd=root,
                          capture_output=True).returncode == 0


def commit_known(root, commit):
    return subprocess.run(["git", "cat-file", "-e", f"{commit}^{{commit}}"], cwd=root,
                          capture_output=True).returncode == 0


def unpublished_tags(root, published, keep="", edition="full"):
    """Local snapshot tags of `edition` for unpublished snapshots on the published chain, sorted.

    A tag is listed when its commit descends from the `published` head and is not that head:
    the tag of a snapshot that was built on the published head and never pushed. `keep` is the
    head of the local snapshot branch, a build that waits for its push; its tags are not listed.
    Tags of another chain or edition are not listed. With no published head ("") no tag is listed.
    """
    if not published:
        return []
    prefix = tag_prefix(edition)
    lines = git("for-each-ref", "--format=%(refname:short) %(*objectname) %(objectname)",
                f"refs/tags/{prefix}/", root=root).splitlines()
    stale = []
    for line in lines:
        name, commit = line.split()[:2]  # the peeled commit of an annotated tag, else the commit itself
        if commit not in (published, keep) and is_ancestor(root, published, commit):
            stale.append(name)
    return sorted(stale)


def chain_check(root, branch, tree, published, remote, edition="full"):
    """Stop with one line unless a snapshot of `tree` can build on the published head.

    The local `branch` must be the published head (or both are absent), or hold `tree` already on a
    commit that contains the published head: a `--no-push` build that waits for its push.
    No other local snapshot tag of this edition may point at an unpublished snapshot on the published
    head, so that the tag of a rejected snapshot never becomes the previous release.
    `remote` is the pair (remote, remote branch).
    """
    check_snapshot_branch(root, branch, edition=edition)
    parent = git("rev-parse", "--verify", "--quiet", f"refs/heads/{branch}^{{commit}}", root=root, check_call=False)
    known = bool(published) and commit_known(root, published)
    pending = bool(parent) and git("rev-parse", f"{parent}^{{tree}}", root=root) == tree and (
        not published or (known and is_ancestor(root, published, parent)))
    if parent != published and not pending:
        line = chain_error(root, branch, parent, published, remote)
        tags = unpublished_tags(root, published, edition=edition) if known else []
        if tags:
            line += f"; then delete the tags of unpublished snapshots: git tag -d {' '.join(tags)}"
        raise SystemExit(line)
    tags = unpublished_tags(root, published, keep=parent, edition=edition)
    if tags:
        raise SystemExit(f"local tag {', '.join(tags)} is an unpublished snapshot on the published head of "
                         f"{'/'.join(remote)}; "
                         f"no snapshot built; delete it: git tag -d {' '.join(tags)}")


def chain_error(root, branch, parent, published, remote):
    """One line for a local snapshot branch that is not the published head, with the command that moves it back.

    `remote` is the pair (remote, remote branch).
    """
    label = "/".join(remote)
    if not published:
        return (f"local {branch} has commit {parent} and {label} has no branch; no snapshot built; "
                f"check --remote and --remote-branch, then move it back: git branch -D {branch}")
    move = f"git branch -f {branch} {published}"
    known = commit_known(root, published)
    if not known:
        move = f"git fetch {remote[0]} {remote[1]} && {move}"
    if parent and known and is_ancestor(root, published, parent):
        state = f"has commit {parent} that {label} does not have"
    else:
        state = (f"is at {parent}" if parent else "does not exist") + \
            f", not at the published head {published} of {label}"
    return f"local {branch} {state}; no snapshot built; move it back: {move}"


def snapshot_tree(root, paths, source_ref, edition="full"):
    """The tree object of exactly `paths` as they are in `source_ref`, written with a temporary index.

    Each reader of a snapshot tree uses this function, so each check of the core reads the text of the core: the
    core tree leaves out the marked parts of the Markdown files, and the names of absent files in the list `files` of
    a package.json (scripts/edition_blocks.py).
    """
    with tempfile.TemporaryDirectory(prefix="tenant-pi-portable-") as temp:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(temp) / "index"))
        git("read-tree", "--empty", root=root, env=env)
        for path in sorted(paths):
            entry = git("ls-tree", source_ref, "--", path, root=root)
            if not entry:
                raise SystemExit(f"missing in {source_ref}: {path}")
            mode, kind, blob = entry.split("\t", 1)[0].split()
            if kind != "blob" or mode not in ("100644", "100755"):
                raise SystemExit(f"not a regular file in {source_ref}: {path}")
            blob = edition_blocks.edition_blob(root, path, blob, edition, paths)
            git("update-index", "--add", "--cacheinfo", f"{mode},{blob},{path}", root=root, env=env)
        return git("write-tree", root=root, env=env)


def snapshot(root, paths, source_ref, branch, *, message, identity=None, tag=None, published=None,
             remote=("the remote", "main"), edition="full"):
    """Write a commit on `branch` whose tree is exactly `paths` as they are in `source_ref`.

    Returns (commit, tree, changed). Uses a temporary index; the working tree is untouched.
    With `tag`, the branch and annotated tag refs update in one transaction, or neither updates.
    The commit carries `identity` (default: `resolve_identity()`) and no signature.
    The commit always has the previous snapshot as parent: the public history only moves forward.
    With `published` (the head of the publication remote, "" for no branch), a new commit is
    written only when `branch` is that head, so an unpublished snapshot never becomes a parent.
    An unchanged tree writes nothing and passes, so an earlier `--no-push` build can still be pushed.
    """
    identity = resolve_identity() if identity is None else identity
    check_snapshot_branch(root, branch, edition=edition)
    if tag is not None:
        git("check-ref-format", f"refs/tags/{tag}", root=root)
    tree = snapshot_tree(root, paths, source_ref, edition)
    parent = git("rev-parse", "--verify", "--quiet", f"refs/heads/{branch}^{{commit}}", root=root, check_call=False)
    if parent and git("rev-parse", f"{parent}^{{tree}}", root=root) == tree:
        return parent, tree, False
    if published is not None and parent != published:
        raise SystemExit(chain_error(root, branch, parent, published, remote))
    args = ["commit-tree", tree, "-m", message] + (["-p", parent] if parent else [])
    commit = git(*NO_SIGNATURE, *args, root=root, env=identity_env(identity))
    # Create objects first, then publish both refs atomically with an expected old branch value.
    tag_update = ""
    if tag is not None:
        tagger = git("var", "GIT_COMMITTER_IDENT", root=root, env=identity_env(identity))
        tag_object = git("mktag", root=root,
                         input=f"object {commit}\ntype commit\ntag {tag}\ntagger {tagger}\n\n{message}\n")
        tag_update = f"create refs/tags/{tag} {tag_object}\n"
    branch_update = (f"update refs/heads/{branch} {commit} {parent}\n" if parent
                     else f"create refs/heads/{branch} {commit}\n")
    check_snapshot_branch(root, branch, edition=edition)
    git("update-ref", "--stdin", root=root, input="start\n" + branch_update + tag_update + "prepare\ncommit\n")
    return commit, tree, True


def push_command(remote, branch, remote_branch, tags=()):
    """Arguments of the push: the branch ref and each tag ref of this snapshot by name, no other ref.

    The portable push rule permits explicit refs only, so the command has no option that follows tags.
    `tags` holds the `portable/*` tags that point at the snapshot commit. After a build with
    `--no-push` the next run makes no new tag, and the tag of the earlier build is in this list.
    """
    command = ["push", remote, f"refs/heads/{branch}:refs/heads/{remote_branch}"]
    command.extend(f"refs/tags/{tag}:refs/tags/{tag}" for tag in tags)
    return command


SNAPSHOT_TAG = re.compile(r"portable/[0-9]{8}-[0-9a-f]{7}")
CORE_SNAPSHOT_TAG = re.compile(r"core/[0-9]{8}-[0-9a-f]{7}")


def tag_pattern(edition="full"):
    return CORE_SNAPSHOT_TAG if edition == "core" else SNAPSHOT_TAG


def snapshot_tags(root, commit, edition="full"):
    """Tags of the form `<prefix>/<yyyymmdd>-<source sha>` that point at `commit`, sorted.

    A tag with another name or edition prefix on the same commit is not listed, and the push does not send it.
    """
    prefix = tag_prefix(edition)
    pattern = tag_pattern(edition)
    names = git("tag", "--points-at", commit, "--list", f"{prefix}/*", root=root).split()
    return sorted(name for name in names if pattern.fullmatch(name))


def publish_tracked(root, ref):
    """Tracked paths of `ref`; stop when Git gives none, because a directory rule needs them."""
    tracked = tracked_files(root, ref)
    if tracked is None:
        raise SystemExit("publish_tracked: git metadata required")
    return tracked


def stamp_record(root):
    """Read the evidence lines without turning an unrun gate into a passed gate."""
    tree = git("rev-parse", "HEAD^{tree}", root=root)
    try:
        stamp = json.loads(stamp_path(root, tree).read_text(encoding="utf-8"))
        return [f"tree: {tree}", f"when: {stamp['when']}",
                f"client: {json.dumps(stamp['client'], sort_keys=True)}",
                f"skipped: {stamp['skipped']}", "resultLines:", *stamp["resultLines"]]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SystemExit("matching stamp could not be read") from error


def release_tags(root, edition="full"):
    """Newest annotated snapshot tags of `edition` first; old tags without a class are full releases."""
    prefix = tag_prefix(edition)
    names = git("for-each-ref", "--sort=-refname", "--sort=-taggerdate",
                "--format=%(refname:short)", f"refs/tags/{prefix}/", root=root).splitlines()
    records = []
    for name in names:
        message = git("for-each-ref", "--format=%(contents)", f"refs/tags/{name}", root=root)
        source = re.search(r"^Portable snapshot of ([0-9a-f]{7,40})\b", message, re.MULTILINE)
        if not source:
            continue
        classes = re.findall(r"^class:[ \t]*(.*?)[ \t]*$", message, re.MULTILINE)
        if classes and classes not in (["patch"], ["full"]):
            raise SystemExit(f"invalid release class in tag {name}")
        records.append((name, classes[0] if classes else "full", source.group(1)))
    return records


def blob_sha256(root, ref, rel):
    """Exact SHA-256 hex digest of the blob `rel` at `ref`."""
    result = subprocess.run(["git", "cat-file", "blob", f"{ref}:{rel}"], cwd=root, capture_output=True)
    if result.returncode != 0:
        raise SystemExit(f"cannot read {rel} at {ref}")
    return hashlib.sha256(result.stdout).hexdigest()


def extract_snapshot_tar(bundle, destination):
    """Extract `bundle` into `destination`, using tarfile's data filter when available.

    Without the data filter, the fallback accepts only regular files and folders.
    """
    if hasattr(tarfile, "data_filter"):
        bundle.extractall(destination, filter="data")
        return
    members = bundle.getmembers()
    for member in members:
        name = member.name
        path = Path(name)
        if path.is_absolute() or name.startswith(("/", "\\")) or ".." in path.parts:
            raise SystemExit(f"unsafe archive member path: {name}")
        if not (member.isfile() or member.isdir()):
            raise SystemExit(f"unsupported archive member type: {name}")
    bundle.extractall(destination, members=members)


def check_snapshot_edition(root, tree, source_ref, edition):
    """Run edition_check in fail mode on the extracted snapshot tree with the source commit's file list, then the
    dead-link check of the same tree (check_snapshot_links)."""
    list_rel = EDITION_LIST_REL[edition]
    allow_rel = EDITION_ALLOW_REL[edition]
    archive = subprocess.run(["git", "archive", "--format=tar", tree], cwd=root, capture_output=True)
    if archive.returncode != 0:
        detail = archive.stderr.decode("utf-8", "replace").strip()
        raise SystemExit(f"git archive {tree}: {detail}")
    with tempfile.TemporaryDirectory(prefix="tenant-pi-edition-check-") as temp_name:
        temp = Path(temp_name)
        with tarfile.open(fileobj=io.BytesIO(archive.stdout), mode="r:") as bundle:
            extract_snapshot_tar(bundle, temp)
        try:
            entries = edition_check.read_list(temp / list_rel)
            allow_entries = edition_check.read_allow(temp / allow_rel)
            words_path = edition_check.default_words_path(temp / list_rel)
            words = edition_check.read_words(words_path) if words_path is not None else ()
            skip_words = {list_rel, allow_rel}
            if words_path is not None:
                skip_words.add(words_path.relative_to(temp).as_posix())
            source_files = edition_check.source_tree_files(root, source_ref)
            findings = edition_check.check(temp, entries, allow_listed=False, source_files=source_files,
                                           words=words, skip_words=skip_words)
        except edition_check.ListError as error:
            raise SystemExit(f"edition check: {error}") from None
        active, allowed = edition_check.apply_allow(findings, allow_entries)
        blocking = edition_check.blocking_findings(active)
        line = edition_check.summary_line(active, len(allowed), len(entries), fail=True, source=source_ref)
        stream = sys.stderr if blocking else sys.stdout
        for kind, name, lineno, detail in active:
            print("%s %s%s %s" % (kind, name, "" if lineno is None else ":%d" % lineno, detail), file=stream)
        print(line, file=stream, flush=True)
        if blocking:
            raise SystemExit("edition check failed; no snapshot built")
        check_snapshot_links(temp)
        return line


def check_snapshot_links(tree_dir):
    """Run the dead-link check `scripts/doc_check.py` of the extracted snapshot in `tree_dir` on its own text.

    The text of an edition can lose a link target that the source text has: a file of the edition list, or a heading
    in a full-only part. The check of the source text cannot see that, so this check reads the snapshot.
    """
    script = Path(tree_dir) / "scripts" / "doc_check.py"
    if not script.is_file():
        raise SystemExit("dead-link check: the snapshot holds no scripts/doc_check.py; no snapshot built")
    result = subprocess.run([sys.executable, "-B", str(script)], cwd=tree_dir, text=True, capture_output=True,
                            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    stream = sys.stderr if result.returncode else sys.stdout
    print(result.stdout + result.stderr, end="", file=stream, flush=True)
    if result.returncode:
        raise SystemExit("dead-link check of the snapshot failed; no snapshot built")


PACKAGE_LOCKS = (":(glob)packages/*/package-lock.json", ":(glob)packages/*/*/package-lock.json")
SERVR_APP_PATH = "packages/servr/app/"
RANGES = (("piAcceptedRange", "Accepted range"), ("nodeRange", "Node range"), ("pythonRange", "Python range"))
# The templates of install.sh. A profile keeps the copy that it got at its install, so a change
# of a template does not reach it.
TEMPLATES = ("config/settings.example.json", "config/models.example.json")
UPDATE_COMMAND = "git pull"


def update_block(root, previous, source, edition="full"):
    """Lines for a client that moves from the `previous` release record (or None) to `source`.

    The first line is the heading without a Markdown mark. The other lines hold facts of the two
    source commits and fixed sentences only, never a merge subject.
    """
    if previous is None:
        return ["Update", "- First release: no update data."]
    old_source = previous[2]
    edition_entries = edition_excludes(edition, root=root, ref=source) if edition != "full" else ()

    def changed(*paths, only=None):
        """Changed paths; `only` is a `--diff-filter` value, for example `d` for all but the deleted files."""
        choice = [f"--diff-filter={only}"] if only else []
        found = git("diff", "--no-color", "--name-only", *choice, old_source, source, "--", *paths,
                    root=root).splitlines()
        if edition_entries:
            dropped = excluded_files(found, edition_entries)
            found = [path for path in found if path not in dropped]
        return found

    old, new = (json.loads(git("show", f"{ref}:config/manifest.json", root=root))["runtime"]
                for ref in (old_source, source))
    templates = changed(*TEMPLATES)
    pin_moved = old["piVersion"] != new["piVersion"]
    lines = [f"Update from {previous[0]}",
             f"- Pi pin: {old['piVersion']} -> {new['piVersion']}; install the new Pi before you refresh installed copies "
             "(`INSTALL.md`, Install Pi)." if pin_moved
             else f"- Pi pin: unchanged ({new['piVersion']})"]
    lines += [f"- {label} (runtime.{key}): {old.get(key, 'none')} -> {new.get(key, 'none')}"
              for key, label in RANGES if old.get(key) != new.get(key)]
    # A deleted lock file, also one of a removed package, needs no `npm ci`.
    packages = [path.rpartition("/")[0] for path in changed(*PACKAGE_LOCKS, only="d")]
    package_lines = [f"- npm ci --ignore-scripts needed in: {', '.join(packages)}"] if packages else []
    lines += package_lines or ["- No package line needed."]
    if changed(SERVR_APP_PATH, only="d"):
        lines.append("- Run `servr build` when you use the servr app pages.")
    # `/reload` loads the extensions again, but the session keeps the Pi version that it started with.
    load = ("then quit each open Pi session and start it again (`/reload` keeps the old Pi version)." if pin_moved
            else "then `/reload` in Pi.")
    return lines + [f"- Install templates changed: {', '.join(templates)}; a profile keeps its own copy."
                    if templates else "- Install templates: unchanged.",
                    f"- Run: `{UPDATE_COMMAND}`, refresh installed copies as in `UPDATE.md`, {load}",
                    "- A clean clone at this tag needs no test run."]


def release_notes(root, tag, source, commit, release_class, tags, record, scan, *, edition="full", edition_info=None):
    """Render the known evidence and leave all other checks for the maintainer."""
    runtime = json.loads(git("show", f"{source}:config/manifest.json", root=root))["runtime"]
    previous = tags[0] if tags else None
    last_full = next((name for name, kind, _ in tags if kind == "full"), "<no full tag recorded>")
    revisions = f"{previous[2]}..{source}" if previous else source
    changes = git("log", revisions, "--merges", "--format=%s", root=root).splitlines()
    title = f"# Portable release ({edition}): {release_class}" if edition != "full" else f"# Portable release: {release_class}"
    lines = [title, "", f"- Tag: {tag}"]
    if edition != "full":
        lines.append(f"- Edition: {edition}")
    lines += [f"- Source commit: {source}", f"- Snapshot commit: {commit}"]
    if edition_info is not None:
        lines += [f"- Edition list ({edition_info['list_rel']}) SHA-256: {edition_info['list_sha256']}",
                  f"- Edition allow list ({edition_info['allow_rel']}) SHA-256: {edition_info['allow_sha256']}",
                  f"- Edition check: {edition_info['check_line']}"]
    lines += [f"- Kind of release: {release_class} release",
              f"- Pi pin (runtime.piVersion): {runtime['piVersion']}"]
    if release_class == "full":
        lines += [f"- Accepted range (runtime.piAcceptedRange): {runtime['piAcceptedRange']}",
                  "- Qualification: <full qualification, or fast track: gate 6 not run, approved by the maintainer>"]
    # A client reads the first lines; the update block comes before the gates of the maintainer.
    heading, *facts = update_block(root, previous, source, edition=edition)
    lines += ["", f"## {heading}", "", *facts]
    lines += ["", "## Gates", "", "1. The check set (stamp record)",
              *[f"   - {line}" for line in record], "5. Scanner",
              *[f"   - Snapshot range: {line}" for line in scan]]
    if release_class == "patch":
        lines += [f"Gates 6-7: unchanged from {last_full}"]
    else:
        lines += ["   - scan.sh all: <passed, failed, blocked or not run> - <result line with the level>",
                  "6. Clean Linux core trial: <passed, failed, blocked or not run> - <result line>",
                  "7. Optional live services (one line for each, no total result)",
                  "   - <module, route or service>: <passed, failed, blocked or not run> - <result line>"]
    lines += ["", f"## Changes since {previous[0] if previous else '<first snapshot>'}", "",
              *[f"- {change}" for change in changes]]
    if release_class == "full":
        lines += ["", "Platforms that are not qualified: "
                  "<full URL of docs/guides/release-checklist.md at the tag>#platforms-that-are-not-qualified"]
    lines += ["", "## Known defects", "", "<none recorded>"]
    if release_class == "full":
        lines += ["", "## Open gaps", "", "- <gap, or none known>"]
    return "\n".join(lines) + "\n"


def push_snapshot(root, command):
    """Keep the hook's evidence, including stderr and a refused push."""
    result = subprocess.run(["git", *command], cwd=root, text=True, capture_output=True)
    lines = [line for line in (result.stdout + "\n" + result.stderr).splitlines()
             if re.fullmatch(r"pre-push: result (?:pass|fail); range .+; level .+", line)]
    for line in lines:
        print(line, flush=True)
    if not lines:
        lines = ["not recorded (no pre-push result line)"]
    return result, lines


def check_set(root):
    """Reuse a matching stamp of a run of everything, or require a successful `check.py --all`."""
    command = [sys.executable, "scripts/check.py"]
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    status = subprocess.run([*command, "--stamp-status"], cwd=root, env=env,
                            text=True, capture_output=True)
    if status.returncode == 0:
        lines = stamp_record(root)
        print("stamp: matches", flush=True)
        print("\n".join(lines), flush=True)
        return lines
    print("stamp: missing or stale; running the full check set", flush=True)
    result = subprocess.run([*command, "--all"], cwd=root, env=env, text=True, capture_output=True)
    print(result.stdout, end="", flush=True)
    if result.stderr:
        print(result.stderr, end="", file=sys.stderr)
    if result.returncode != 0 or result.stdout.splitlines()[-1:] != ["check: passed"]:
        raise SystemExit("check set failed; no snapshot built")
    return stamp_record(root)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edition", choices=EDITIONS, default="full",
                        help="edition to publish: full or core (default: full)")
    parser.add_argument("--remote", default=None,
                        help="git remote that receives the snapshot branch (default: github for full; required configured remote name with a push URL other than github for core)")
    parser.add_argument("--remote-branch", default="main", help="branch name on the remote")
    parser.add_argument("--branch", default=None,
                        help="local snapshot branch (default: portable for full, portable-core for core)")
    parser.add_argument("--no-push", action="store_true", help="build and tag only")
    parser.add_argument("--skip-chain-check", action="store_true",
                        help="build without reading the published head of the remote (the maintainer checks the chain)")
    parser.add_argument("--class", dest="release_class", choices=("patch", "full"), default="patch",
                        help="release class (default: patch)")
    parser.add_argument("--notes", type=Path, help="notes output path (default: a new system temporary file)")
    parser.add_argument("--identity-name", default=None,
                        help=f"name on the snapshot commit and the tag (default: {NAME_VARIABLE} or '{DEFAULT_NAME}')")
    parser.add_argument("--identity-email", default=None,
                        help=f"e-mail on the snapshot commit and the tag (default: {EMAIL_VARIABLE} or '{DEFAULT_EMAIL}')")
    args = parser.parse_args(argv)
    identity = resolve_identity(args.identity_name, args.identity_email)

    if args.notes is not None:
        notes_path = args.notes.absolute()
        if any(path.is_relative_to(ROOT.resolve()) for path in (notes_path, notes_path.resolve())):
            raise SystemExit("--notes must be outside the checkout")

    remote = check_edition_remote(args.edition, args.remote, root=ROOT)
    branch = default_branch(args.edition) if args.branch is None else args.branch
    check_snapshot_branch(ROOT, branch, edition=args.edition)

    if git("status", "--porcelain", "--untracked-files=all"):
        raise SystemExit("working tree not clean: commit or stash first; the snapshot comes from HEAD only")
    head = git("rev-parse", "HEAD")
    short = head[:7]
    # Read the published head before the long checks: an unpublished snapshot must not become a parent.
    label = f"{remote}/{args.remote_branch}"
    if args.skip_chain_check:
        published = None
        print(f"chain check skipped: {label} not read", flush=True)
    else:
        published, error = published_head(ROOT, remote, args.remote_branch)
        if published is None:
            raise SystemExit(f"cannot read {label}: {error}; no snapshot built "
                             "(--skip-chain-check builds without the check)")
    # Compare before the long checks; snapshot() compares again before it writes.
    if args.edition == "full":
        paths = publish_files(publish_tracked(ROOT, head), root=ROOT, ref=head)
    else:
        paths = publish_files(publish_tracked(ROOT, head), root=ROOT, ref=head, edition=args.edition)
    # The tree of the snapshot; its build also stops on a broken edition marker before the long checks.
    candidate_tree = snapshot_tree(ROOT, paths, head, args.edition)
    if published is not None:
        chain_check(ROOT, branch, candidate_tree, published,
                    (remote, args.remote_branch), edition=args.edition)
    record = check_set(ROOT)
    tags_before = release_tags(ROOT, edition=args.edition)
    # The publish rules run here, not in the everyday check: first each public reader finding, then the publish set.
    if (public_report() if args.edition == "full" else public_report(edition=args.edition)):
        raise SystemExit("public reader check failed; no snapshot built")
    names = check() if args.edition == "full" else check(edition=args.edition)
    print(f"check ok: publish set ({len(names)} files)")
    edition_info = None
    if args.edition != "full":
        check_line = check_snapshot_edition(ROOT, candidate_tree, head, args.edition)
        list_rel = EDITION_LIST_REL[args.edition]
        allow_rel = EDITION_ALLOW_REL[args.edition]
        edition_info = {
            "list_rel": list_rel,
            "list_sha256": blob_sha256(ROOT, head, list_rel),
            "allow_rel": allow_rel,
            "allow_sha256": blob_sha256(ROOT, head, allow_rel),
            "check_line": check_line,
        }
    date = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    # The commit and the tag carry the update block: a client reads it with `git log -1` or through `update`.
    block = "\n".join(update_block(ROOT, tags_before[0] if tags_before else None, head, edition=args.edition))
    if args.edition == "full":
        message = (f"Portable snapshot of {short} ({date})\n\nclass: {args.release_class}\n\n{block}\n\n"
                   f"Exactly the reviewed publish set from scripts/publish_check.py at\n"
                   f"source commit {head}. Only reviewed files are included.\n")
    else:
        message = (f"Portable snapshot of {short} ({date})\n\nclass: {args.release_class}\nedition: {args.edition}\n\n"
                   f"{block}\n\n"
                   f"Exactly the reviewed publish set from scripts/publish_check.py --edition {args.edition} at\n"
                   f"source commit {head}. Only reviewed files are included.\n")
    tag = f"{tag_prefix(args.edition)}/{date.replace('-', '')}-{short}"
    commit, tree, changed = snapshot(ROOT, paths, head, branch, message=message, identity=identity, tag=tag,
                                     published=published, remote=(remote, args.remote_branch), edition=args.edition)
    if changed:
        print(f"portable commit {commit[:7]} (tree {tree[:7]}), tag {tag}")
    else:
        print(f"no change: portable branch already holds tree {tree[:7]} (commit {commit[:7]})")
    tags = snapshot_tags(ROOT, commit, edition=args.edition)
    if not changed:
        existing = next((entry for entry in tags_before if entry[0] in tags), None)
        if existing is None:
            raise SystemExit("unchanged snapshot has no release tag; no notes or push")
        tag, release_class, source = existing
        differences = []
        if release_class != args.release_class:
            differences.append("class")
        if git("rev-parse", source, root=ROOT) != head:
            differences.append("source")
        if differences:
            raise SystemExit(f"unchanged snapshot has a different {' and '.join(differences)}; no notes or push")
        tags_before = [entry for entry in tags_before if entry[0] != tag]
    # Render before the push so missing source metadata cannot cause a publication without notes.
    notes = release_notes(ROOT, tag, head, commit, args.release_class, tags_before, record,
                          ["not run (no push)"], edition=args.edition, edition_info=edition_info)
    if args.notes is None:
        descriptor, path = tempfile.mkstemp(prefix="tenant-pi-release-", suffix=".md")
        os.close(descriptor)
        args.notes = Path(path)
    args.notes.write_text(notes, encoding="utf-8")
    if not args.no_push:
        push = push_command(remote, branch, args.remote_branch, tags)
        result, scan = push_snapshot(ROOT, push)
        args.notes.write_text(release_notes(ROOT, tag, head, commit, args.release_class, tags_before, record, scan,
                                            edition=args.edition, edition_info=edition_info),
                              encoding="utf-8")
        print(f"notes: {args.notes}", flush=True)
        if result.returncode:
            detail = "\n".join(part.strip() for part in (result.stdout, result.stderr) if part.strip())
            raise SystemExit(f"push failed: {detail}")
        print(f"pushed {branch} to {remote}/{args.remote_branch}" + "".join(f", tag {tag}" for tag in tags))
    else:
        print(f"notes: {args.notes}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
