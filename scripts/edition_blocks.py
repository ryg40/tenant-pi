#!/usr/bin/env python3
"""Marked text of the shared guides that only the full edition keeps, and the npm file lists of the core.

One Markdown source serves both editions. A part that only the full edition keeps stays in place, marked:

    <!-- edition:full -->
    one or more lines of the full edition only
    <!-- /edition:full -->

    | a table row or a list item of the full edition only | <!-- edition:full-line -->

A block marker is alone on its line. The line marker ends its line. The core snapshot leaves out each block with
its two marker lines, and each marked line. When a removed block stood between two empty lines, one of them goes
too. The full snapshot keeps the text and the markers: a Markdown viewer shows no HTML comment.

An unbalanced, nested or unknown marker stops the publisher in both editions. An HTML comment that starts with
`edition` or `/edition` is a marker; each other comment is text. Text in a fenced code block or in inline code is
not read for markers, so a guide can show a marker in code. Only Markdown files (`*.md`) are read.

A doubtful code fence stops the publisher too, so a full part never stays in the core silently: a fence without an
end, and a marker in a fence whose first line has an indent of four or more columns (that line can be an indented
code line, not a fence). A line that starts with three backticks and has another backtick after them is inline code,
not a fence (CommonMark).

A closing fence closes only with a legal indent. The parser does not know the indent of a list item, so it uses the
indent of the opening fence: a closer at most `max(3, opening indent)` columns deep closes the fence; a closer more
than three columns deeper than the opening fence is a code line (CommonMark); a closer between the two closes the
fence only in a list item, and it stops the publisher.

JSON has no markers. The core leaves out each name in the list `files` of a package.json that names no file of the
core (package_files).
"""
import json
import re
from pathlib import PurePosixPath
import subprocess

EDITIONS = ("full", "core")
BEGIN, END, LINE = "<!-- edition:full -->", "<!-- /edition:full -->", "<!-- edition:full-line -->"
# Each HTML comment of the marker family; `-->` can be missing, which is an error.
FAMILY = re.compile(r"<!--\s*/?edition\b")
FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})")
SPAN = re.compile(r"(`+)(.+?)\1")


class MarkerError(ValueError):
    """A marker that the publisher cannot apply: `line` is 1-based."""

    def __init__(self, line, reason):
        super().__init__(f"line {line}: {reason}")
        self.line, self.reason = line, reason


def is_marked_file(name):
    """True for a file whose text can hold markers."""
    return name.endswith(".md")


def _fence(line):
    """The match of a line that opens a code fence, or None. The info string of a backtick fence holds no backtick."""
    match = FENCE.match(line)
    if match is None or match.group(1)[0] == "`" and "`" in line[match.end():]:
        return None
    return match


def _indent(line, match):
    """The columns before the fence characters of a FENCE match (a tab counts to the next column of four)."""
    return len(line[:match.start(1)].expandtabs(4))


def _marker(line, number):
    """BEGIN, END, LINE or None for one line outside a code fence. Raises MarkerError."""
    # Inline code is not read for markers, but it is text: a placeholder keeps it for the check of LINE.
    prose = SPAN.sub("code", line)
    found = list(FAMILY.finditer(prose))
    if not found:
        return None
    if len(found) > 1:
        raise MarkerError(number, "more than one marker in one line")
    start = found[0].start()
    close = prose.find("-->", start)
    if close < 0:
        raise MarkerError(number, "marker without -->")
    text = prose[start:close + 3]
    if text not in (BEGIN, END, LINE):
        raise MarkerError(number, f"unknown marker {text}")
    if text == LINE:
        if prose[close + 3:].strip():
            raise MarkerError(number, f"{LINE} must end its line")
        if not prose[:start].strip():
            raise MarkerError(number, f"{LINE} marks no text")
        return LINE
    if prose.strip() != text:
        raise MarkerError(number, f"{text} must be alone on its line")
    return text


def removed_lines(text):
    """The sorted 0-based numbers of the lines that the core edition leaves out. Raises MarkerError."""
    lines = text.splitlines()
    drop, fence, opened = set(), None, None
    for index, line in enumerate(lines):
        number = index + 1
        if fence is not None:
            match = FENCE.match(line)
            if match and match.group(1)[0] == fence[0] and len(match.group(1)) >= len(fence) \
                    and not line[match.end():].strip():
                indent = _indent(line, match)
                if indent <= max(3, opener):
                    fence = None
                elif indent <= opener + 3:
                    raise MarkerError(number, f"closing fence with an indent of {indent} columns for the fence of line "
                                              f"{fence_line} (indent {opener}): it closes the fence only in a list "
                                              "item; use the indent of the opening fence")
                # Deeper than the opening fence can close: a code line (CommonMark).
            if deep and FAMILY.search(line):
                raise MarkerError(number, f"marker in the code fence of line {fence_line}, whose indent of four or more "
                                          "columns can make it an indented code line; indent the fence less")
            if opened is not None:
                drop.add(index)
            continue
        match = _fence(line)
        if match:
            fence, fence_line, opener = match.group(1), number, _indent(line, match)
            deep = opener >= 4
            if opened is not None:
                drop.add(index)
            continue
        kind = _marker(line, number)
        if kind == BEGIN:
            if opened is not None:
                raise MarkerError(number, f"nested marker: the block of line {opened + 1} is still open")
            opened = index
        elif kind == END:
            if opened is None:
                raise MarkerError(number, f"{END} without {BEGIN}")
            drop.update(range(opened, index + 1))
            opened = None
        elif kind == LINE:
            if opened is not None:
                raise MarkerError(number, f"nested marker: the block of line {opened + 1} is still open")
            drop.add(index)
        elif opened is not None:
            drop.add(index)
    if fence is not None:
        raise MarkerError(fence_line, "code fence without end")
    if opened is not None:
        raise MarkerError(opened + 1, f"{BEGIN} without {END}")
    return sorted(drop)


def strip(text, edition):
    """The text of `edition`: the same text for full, without the marked parts for core. Raises MarkerError.

    The line ends of the kept lines stay as they are.
    """
    if edition not in EDITIONS:
        raise ValueError(f"unknown edition: {edition}")
    drop = set(removed_lines(text))
    if edition == "full" or not drop:
        return text
    lines = text.splitlines(keepends=True)
    kept = []
    index = 0
    while index < len(lines):
        if index not in drop:
            kept.append(lines[index])
            index += 1
            continue
        while index in drop:
            index += 1
        # A removed part between two empty lines leaves one of them, and none at the end of the file.
        before_blank = not kept or not kept[-1].strip()
        if before_blank and index < len(lines) and not lines[index].strip():
            index += 1
        elif kept and not kept[-1].strip() and index == len(lines):
            kept.pop()
    return "".join(kept)


def package_files(text, name, paths):
    """The text of the package.json `name` for an edition with the files `paths`: its list `files` keeps each pattern
    and each name of a file or folder of `paths`. A text that does not parse stays as it is."""
    try:
        data = json.loads(text)
    except ValueError:
        return text
    files = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files, list):
        return text
    folder = name.removesuffix("package.json")
    known = {str(parent) for path in paths for parent in (PurePosixPath(path), *PurePosixPath(path).parents)}
    kept = [one for one in files if re.search(r"[*?!\[{]", one) or str(PurePosixPath(folder + one)) in known]
    if kept == files:
        return text
    return json.dumps({**data, "files": kept}, indent=2, ensure_ascii=False) + "\n"


def edition_blob(root, name, blob, edition, paths=()):
    """The blob of the file `name` in `edition` with the files `paths`: the same blob, or a new blob of the new text.

    Each Markdown file is read and its markers are checked in both editions. The new blob of the core edition is
    written to the object database of `root`, as the tree of the snapshot is. A marker error stops the caller.
    """
    package = edition == "core" and PurePosixPath(name).name == "package.json"
    if not (package or is_marked_file(name)):
        return blob
    data = subprocess.run(["git", "cat-file", "blob", blob], cwd=root, capture_output=True, check=True).stdout
    text = data.decode("utf-8", "surrogateescape")
    try:
        result = package_files(text, name, paths) if package else strip(text, edition)
    except MarkerError as error:
        raise SystemExit(f"edition marker: {name}:{error.line}: {error.reason}; no snapshot built") from None
    if result == text:
        return blob
    return subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=root, input=result.encode(
        "utf-8", "surrogateescape"), capture_output=True, check=True).stdout.decode().strip()
