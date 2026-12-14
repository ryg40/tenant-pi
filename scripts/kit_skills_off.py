"""The off record of the kit skills: the skills that the owner turned off for Claude Code or agy on the Configuratr
page of Servr. install.sh and (in the full edition) the agy installer do not link them again; scripts/kit_inventory.py names them.

The record is <home>/.local/share/tenant-pi/skills-off.json, the folder of the other host record of the kit
(kit-aws-claude.json of scripts/kit_aws.py). It is outside the clone and outside each Pi profile:

    {"version": 1, "claude": ["<skill name>", ...], "agy": ["<skill name>", ...]}

A skill name is the link name of a kit skill, the name of its folder: ~/.claude/skills/<name> for Claude Code and
~/.gemini/config/skills/<name> for agy. The Save of the skills table (packages/servr/server/configuratr_skills.py)
writes the record: off adds the name for that harness, on takes it out. Pi has no part here: its `-` entries of the
profile `skills` list stay after an install.

A missing record means that no skill is turned off. A record that is a link, that has a link or a non-folder in its
folders below the home folder, that cannot be read, that is not valid JSON or that has another shape counts as no
skill turned off: the reader gives one line with the reason, and the install goes on.
"""
import json
import os
from pathlib import Path

RECORD = Path(".local", "share", "tenant-pi", "skills-off.json")
HARNESSES = ("claude", "agy")
VERSION = 1


def path(home):
    """The record of the home folder `home`."""
    return Path(home) / RECORD


def valid_name(name):
    """True for a link name: one path part that is not empty, not `.` or `..`, with no slash and no NUL."""
    return isinstance(name, str) and name not in ("", ".", "..") and "/" not in name and "\0" not in name


def parse(text):
    """{harness: frozenset of names} of the record text, or None when the text is not a record of VERSION."""
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != VERSION:
        return None
    names = {harness: data.get(harness, []) for harness in HARNESSES}
    if not all(isinstance(value, list) and all(valid_name(name) for name in value) for value in names.values()):
        return None
    return {harness: frozenset(value) for harness, value in names.items()}


def folder_reason(home):
    """Why a folder of the record path below `home` cannot hold the record (a link or no folder), or None. As
    safe_dir() of the agy installer of the full edition: a record behind a link to another place is not read."""
    current = Path(home)
    for part in RECORD.parts[:-1]:
        current = current / part
        if current.is_symlink():
            return "has a link in its path: " + str(current)
        if os.path.lexists(current) and not current.is_dir():
            return "has a part that is not a folder: " + str(current)
    return None


def read(home):
    """({harness: frozenset of names}, note). `note` is None when the record is absent or good; else it is the line
    that says why no skill counts as turned off."""
    file = path(home)
    nothing = {harness: frozenset() for harness in HARNESSES}
    try:
        reason = folder_reason(home) or ("is a link" if file.is_symlink() else None)
    except OSError as error:
        reason = "cannot be read (" + (error.strerror or type(error).__name__) + ")"
    if not reason:
        try:
            names = parse(file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return nothing, None
        except (OSError, UnicodeDecodeError) as error:
            reason = "cannot be read (" + (getattr(error, "strerror", None) or type(error).__name__) + ")"
        else:
            if names is not None:
                return names, None
            reason = "is not a record of version " + str(VERSION) + " with the lists claude and agy of skill names"
    return nothing, "skipped: " + str(file) + " " + reason + "; no skill counts as turned off"
