"""Shared helper for linking the Pi runtime @earendil-works packages into a kit package folder.

Both `scripts/pi_update.py` (for isolated candidate copies during qualification) and `install.sh`
(for `packages/tenantext` on install and upgrade) call this module.

With `replace=False` (the install path):
- A missing link is created.
- A symlink that already resolves to the target package stays as it is.
- A live symlink to the same package in another Pi runtime (its target ends in `node_modules/@earendil-works/<name>`
  under a `node_modules` folder that holds `@earendil-works/pi-coding-agent`, directly or nested inside that package)
  or a dangling symlink whose target path ends in `node_modules/@earendil-works/<name>` is replaced, so that the links
  follow a Pi runtime upgrade to a new folder.
- A real folder, a regular file, or any other symlink is not replaced; it is reported as skipped.
- At apply time, a real folder or a regular file is never removed; if a planned link is no longer a symlink, it is
  skipped.
- A missing Pi runtime package folder or missing package skips without failing.

With `replace=True` (`scripts/pi_update.py`):
- Existing symlinks, files, or copied package folders at the destination are replaced with symlinks to
  the candidate Pi runtime packages.
"""
import os
from pathlib import Path
import shutil

SCOPE = "@earendil-works"
CORE_PACKAGE = "pi-coding-agent"
# The three peer packages of packages/tenantext (package.json and claude-code/scripts/statusline-pi-footer.mjs).
TENANTEXT_PACKAGES = ("pi-coding-agent", "pi-ai", "pi-tui")
# The four packages linked by scripts/pi_update.py into isolated candidate copies.
UPDATE_PACKAGES = ("pi-coding-agent", "pi-ai", "pi-tui", "pi-agent-core")


def runtime_modules(runtime):
    """Return the `node_modules` directory holding `@earendil-works/pi-coding-agent` for `runtime`, or None."""
    if not runtime:
        return None
    path = Path(runtime)
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    for ancestor in resolved.parents:
        if (ancestor.name == CORE_PACKAGE
                and ancestor.parent.name == SCOPE
                and ancestor.parent.parent.name == "node_modules"
                and ancestor.is_dir()):
            return ancestor.parent.parent
    candidates = []
    for binary in dict.fromkeys((path, resolved)):
        parent = binary.parent
        if parent.name == ".bin":
            candidates.append(parent.parent)
        candidates.append(parent.parent / "lib" / "node_modules")
        candidates.append(parent.parent / "node_modules")
    for modules in candidates:
        if (modules / SCOPE / CORE_PACKAGE).is_dir():
            try:
                return modules.resolve(strict=True)
            except (OSError, RuntimeError):
                return modules
    return None


def package_source(modules, name):
    """Return the directory for `@earendil-works/<name>` under `modules`, preferring a nested copy."""
    if modules is None:
        return None
    base = Path(modules)
    nested = base / SCOPE / CORE_PACKAGE / "node_modules" / SCOPE / name
    if nested.is_dir():
        return nested
    top = base / SCOPE / name
    if top.is_dir():
        return top
    return None


def _same_target(link, source):
    """True when `link` is a symlink that resolves to the same existing directory as `source`."""
    try:
        return link.is_symlink() and link.resolve(strict=True) == source.resolve(strict=True)
    except (OSError, RuntimeError):
        return False


def _runtime_link(link, name):
    """True when `link` targets `@earendil-works/<name>` in a Pi runtime, or dangles with that path tail."""
    try:
        raw = os.readlink(link)
    except OSError:
        return False
    if Path(raw).parts[-3:] != ("node_modules", SCOPE, name):
        return False
    try:
        resolved = link.resolve(strict=True)
    except FileNotFoundError:
        return True
    except (OSError, RuntimeError):
        return False
    if not resolved.is_dir() or resolved.parts[-3:] != ("node_modules", SCOPE, name):
        return False
    modules = resolved.parents[1]
    if (modules / SCOPE / CORE_PACKAGE).is_dir():
        return True
    parent = modules.parent
    return parent.parts[-3:] == ("node_modules", SCOPE, CORE_PACKAGE) and parent.is_dir()


def _blocked_parent(package):
    """Return the first existing path between `package` and `@earendil-works` that is not a real directory, or None."""
    for current in (package / "node_modules", package / "node_modules" / SCOPE):
        if os.path.lexists(current) and (current.is_symlink() or not current.is_dir()):
            return current
    return None


def plan_links(modules, package, packages=TENANTEXT_PACKAGES, *, replace=False):
    """Plan the `@earendil-works` links inside `package`.

    Returns a list of dicts with keys: `name`, `destination`, `source`, `action`, `reason`.
    `action` is one of `create`, `replace`, `keep`, `skip`, `missing`.
    """
    package = Path(package)
    target = package / "node_modules" / SCOPE
    blocked = None
    if not replace and modules is not None and Path(modules).is_dir():
        if package.is_symlink() or not package.is_dir():
            blocked = str(package) + " does not exist"
        else:
            bad = _blocked_parent(package)
            if bad is not None:
                blocked = str(bad) + " exists and is not a real directory"
    entries = []
    for name in packages:
        destination = target / name
        source = package_source(modules, name)
        if blocked is not None:
            entries.append({"name": name, "destination": destination, "source": source,
                            "action": "skip", "reason": blocked, "group_reason": True})
            continue
        if source is None:
            entries.append({"name": name, "destination": destination, "source": None,
                            "action": "missing", "reason": "missing " + SCOPE + "/" + name})
            continue
        if not os.path.lexists(destination):
            entries.append({"name": name, "destination": destination, "source": source,
                            "action": "create", "reason": None})
        elif destination.is_symlink():
            if _same_target(destination, source) and (not replace or os.readlink(destination) == str(source)):
                entries.append({"name": name, "destination": destination, "source": source,
                                "action": "keep", "reason": None})
            elif replace or _runtime_link(destination, name):
                entry = {"name": name, "destination": destination, "source": source,
                         "action": "replace", "reason": None}
                if replace:
                    entry["replace_non_links"] = True
                entries.append(entry)
            else:
                try:
                    raw = os.readlink(destination)
                except OSError:
                    raw = "unreadable target"
                entries.append({"name": name, "destination": destination, "source": source,
                                "action": "skip", "reason": "links to another place: " + raw})
        elif replace:
            entries.append({"name": name, "destination": destination, "source": source,
                            "action": "replace", "reason": None, "replace_non_links": True})
        else:
            entries.append({"name": name, "destination": destination, "source": source,
                            "action": "skip", "reason": "exists and is not a link"})
    return entries


def apply_plan(entries):
    """Apply `create` and `replace` entries from `plan_links`."""
    for entry in entries:
        action = entry["action"]
        if action not in ("create", "replace"):
            continue
        destination = entry["destination"]
        source = entry["source"]
        if action == "replace":
            if entry.get("replace_non_links"):
                destination.parent.mkdir(parents=True, exist_ok=True)
                if destination.is_symlink() or not destination.is_dir():
                    if os.path.lexists(destination):
                        destination.unlink()
                else:
                    shutil.rmtree(destination)
            else:
                if not destination.is_symlink():
                    entry["action"] = "skip"
                    entry["reason"] = ("exists and is not a link" if os.path.lexists(destination)
                                       else "no longer a link")
                    continue
                destination.unlink()
        else:
            if not entry.get("replace_non_links") and os.path.lexists(destination):
                entry["action"] = "skip"
                entry["reason"] = ("exists and is not a link" if not destination.is_symlink()
                                   else "appeared before apply")
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
        destination.symlink_to(source, target_is_directory=True)
    return entries


def format_lines(entries, *, modules=None, runtime=None, applied=False):
    """Format plan or result lines for `install.sh`."""
    if not entries:
        return []
    if modules is None:
        detail = ("no Pi runtime package folder found for " + str(runtime)
                  if runtime else "no Pi runtime package folder found")
        return ["tenantext Pi links: skipped (" + detail + ")"]
    if not Path(modules).is_dir():
        return ["tenantext Pi links: skipped (Pi runtime package folder does not exist: " + str(modules) + ")"]
    if all(entry.get("group_reason") for entry in entries):
        return ["tenantext Pi links: skipped (" + entries[0]["reason"] + ")"]
    lines = []
    for entry in entries:
        dest = str(entry["destination"])
        source = str(entry["source"]) if entry["source"] is not None else ""
        action = entry["action"]
        if action == "create":
            prefix = "tenantext Pi link: " if applied else "tenantext Pi link: create "
            lines.append(prefix + dest + " -> " + source)
        elif action == "replace":
            prefix = "tenantext Pi link: replaced " if applied else "tenantext Pi link: replace "
            lines.append(prefix + dest + " -> " + source)
        elif action == "keep":
            word = "kept" if applied else "keep"
            lines.append("tenantext Pi link: " + word + " " + dest + " -> " + source)
        elif action == "missing":
            lines.append("tenantext Pi link: skipped " + dest + " (" + entry["reason"] + " in " + str(modules) + ")")
        else:
            lines.append("tenantext Pi link: skipped " + dest + " (" + entry["reason"] + ")")
    return lines
