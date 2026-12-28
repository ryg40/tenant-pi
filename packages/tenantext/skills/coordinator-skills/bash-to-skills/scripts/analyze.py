#!/usr/bin/env python3
"""Count the repeated shell work of local agent sessions and recommend what to package.

Reads the shell tool calls (Bash of Claude Code, bash of Pi) of the local session files, through the
session parsers of the skill-doctor skill. Groups them into four kinds of unit:

  script   a call of a script file, for example python3 ~/.local/share/tenant-pi/scripts/x.py;
           the unit is the path of the file
  inline   a program given inline (python3 -c, python3 - <<'PY', node -e, bash -c)
  chain    one command line with two or more work parts, for example git add && git commit
  command  one plain command, for example git status (counted, with no recommendation)

Writes <out>/report.md and <out>/report.json, and no other file. Each unit has its uses, sessions,
projects and harnesses, and one recommendation: keep as script, save as script, make a skill, or
add to codemode. The script recommends only. It creates no script, no skill and no tool.

Privacy: a unit is a shape. The report holds no argument value, no option value, no value of an
environment assignment, no inline code, no tool output and no message text. Each text that comes
from a command passes scrub(), which replaces a credential-shaped part with <redacted> and a line with
an option or a key of a secret with <line left out: may hold a secret>. scrub() can miss a secret, for example one
with no password word before it.

Read-only on the session files. No network. Exit code: 0 report written, 1 error, 2 usage or the
skill-doctor scripts are missing, 3 no session in the window. Python 3.9+, stdlib only.
"""
import sys

# Before the import of the collector: a read-only analysis leaves no __pycache__ beside it.
sys.dont_write_bytecode = True

import argparse
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

SHELL_TOOLS = {"claude": "tool:Bash", "pi": "tool:bash"}


def claude_edition(here=None):
    """True when this kit edition has Claude Code. The kit rule (packages/servr/server/edition.py) is the marker
    file harness_claude.py of the herdr skill: the core edition leaves it out, and there the script reads only Pi
    sessions. In the kit, the herdr skill is in skills/, two folders above this skill folder. In the copy of the
    Claude Code plugin (full edition only), it is the skill folder herdr beside this skill folder."""
    here = Path(__file__).resolve().parent if here is None else here
    return any((root / "herdr" / "scripts" / "harness_claude.py").is_file()
               for root in (here.parents[1], here.parents[2]))


CLAUDE_EDITION = claude_edition()
HARNESS_NAMES = {"claude": "Claude Code", "pi": "Pi"}
SKILL_USES, SKILL_SESSIONS = 24, 5
CODEMODE_PROJECTS, CODEMODE_PIPED = 2, 0.3
SCRIPT_SUFFIXES = (".py", ".sh", ".mjs", ".js", ".ts", ".rb", ".pl")
PYTHON = re.compile(r"python(?:\d(?:\.\d+)?)?")
SHELLS = {"bash", "sh", "zsh"}
INTERPRETERS = {"node", "ruby", "perl", "deno", "bun"} | SHELLS
# Options of an interpreter that take the next word as their value.
VALUE_OPTIONS = {"-W", "-X", "-r", "--require", "--import", "--loader"}
INLINE_OPTIONS = {"-c", "-e", "--eval", "-p", "--print"}
# How many subcommand words of a program belong to its shape. A program that is not here has none.
SUBCOMMAND_DEPTH = {
    "git": 1, "cargo": 1, "go": 1, "pip": 1, "pip3": 1, "dnf": 1, "apt": 1, "apt-get": 1, "brew": 1, "make": 1,
    "systemctl": 1, "pi": 1, "okknow": 1, "artifacts": 1, "bw": 1, "tmux": 1, "helm": 1, "terraform": 1,
    "npm": 2, "pnpm": 2, "yarn": 2, "npx": 1, "gh": 2, "tea": 2, "aws": 2, "herdr": 2, "sheprd": 2, "kubectl": 2,
    "docker": 2, "podman": 2, "uv": 2, "claude": 2,
}
# Options with no value. After each other option, the next word counts as its value and never as a subcommand.
FLAGS = {"--no-pager", "--json", "-q", "--quiet", "-v", "--verbose", "--user", "-y", "--yes", "-s", "--silent"}
SUBCOMMAND_WORD = re.compile(r"[a-z][a-z_:-]{0,23}\d{0,2}")
PROGRAM_WORD = re.compile(r"[A-Za-z0-9._+\[-]{1,32}")
# Parts that do no reusable work. They are left out of a chain, and alone they give no unit.
NOISE = {"cd", "pushd", "popd", "echo", "printf", "true", ":", "export", "set", "unset", "exit", "return",
         "done", "fi", "esac", "{", "}", "then", "else", "do", "local", "read", "sleep", "wait", "break", "continue",
         "shift"}
KEYWORD_PREFIX = {"do", "then", "else", "if", "elif", "while", "until", "!", "time", "sudo", "nohup", "exec",
                  "command", "env", "nice"}
# Filters and small file commands. A chain needs two different parts that are not minor.
MINOR = {"head", "tail", "grep", "egrep", "rg", "wc", "sort", "uniq", "cut", "sed", "awk", "tr", "tee", "xargs",
         "cat", "less", "column", "jq", "test", "ls", "pwd", "which", "mkdir", "rm", "cp", "mv", "touch", "chmod",
         "date", "ln", "basename", "dirname", "stat", "file", "du", "df", "mktemp", "realpath", "readlink", "type",
         "id", "whoami", "hostname", "uname", "<cmd>", "for", "case", "select", "function"}
WRAPPER_WITH_VALUE = {"timeout"}
# Options of a wrapper such as sudo, env or nice that take the next word as their value.
WRAPPER_VALUE_OPTIONS = {"-u", "-g", "-n", "-C", "-D", "-k", "-p", "-h", "-s"}

# Each rule tries a long run of name characters one time, at its start: a new try at each character takes minutes.
SECRET_NAME = (r"(?<![A-Za-z0-9_.-])(?=[A-Za-z0-9_.-]*?(?:token|secret|pass(?:w(?:or)?d|phrase)|pwd|api[_-]?key"
               r"|access[_-]?key|auth(?!or(?!iz))|credential|bearer|private[_-]?key|cookie))[A-Za-z0-9_.-]+")
# What can have a secret value: an option, but not --no-auth and not a folder such as /-home-me-token; a name before a
# separator, a quoted text or "is", also with a few words between; a password before any word; a name that is itself a
# value, as in `name: DB_PASSWORD` before `value:`; a name in capitals with an underscore before any word, as in
# `ENV API_KEY value`.
SECRET_KEY = re.compile(
    r"(?i)(?<!/)(?=-)(?!--no-)" + SECRET_NAME
    + r"|(?:" + SECRET_NAME + r"|\b(?:api|private) key)(?:[ \t]+\w+){0,4}?"
    + r"(?:[^\w\n]*?[:=|<>(]|[\"'`]\s*,|[\"'`]?\s+(?:is\b|(?=[\"'`])))"
    + r"|(?<!--no-)(?:passw(?:or)?d|passphrase|access[_-]?key)[\"'`*]*\s[^\w\n]*(?=\w)"
    + r"|(?<![A-Za-z0-9_.-])(?-i:(?=[A-Z0-9]*_[A-Z0-9_]*[ \t]+\S))" + SECRET_NAME
    + r"|\b(?:name|key|type|id)\\*[\"']?\s*[:=]\s*\\*[\"']?" + SECRET_NAME)
LEFT_OUT = "<line left out: may hold a secret>"
LINE_END = re.compile(r"(\r\n|\r|\n)")
JSON_LINE_END = re.compile(r"((?<!\\)(?:\\\\)*\\n)")
INDENT = re.compile(r"(?:\s|\\t)*(?:- +)*")
HEREDOC = re.compile(r"<<-?\s*\\?[\"']?(\w+)")
CONTRACTION = re.compile(r"(?<=\w)'(?=(?:s|t|re|ve|ll|d|m)\b)")
QUOTE_OR_BRACKET = re.compile(r"\"\"\"|\'\'\'|[\"'`()\[\]{}]")
SCRUB_RULES = (
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"), "<redacted>"),
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 <redacted>"),
    (re.compile(r"(://)[^/\s:@]*:[^/\s@]+@"), r"\1<redacted>@"),
    (re.compile(r"\b(?:sk|pk|rk)[-_][A-Za-z0-9_-]{16,}|\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_\w{20,}"
                r"|\bglpat-[\w-]{16,}|\bxox[abeprs]-[\w-]{10,}|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), "<redacted>"),
    (re.compile(r"(?<![\w-])(?=[\w-]+\.[\w-]{8})([\w-]*?\b)eyJ[\w-]{8,}\.[\w-]{8,}(?:\.[\w-]+)?"), r"\1<redacted>"),
    (re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"), "<redacted>"),
)
RANDOM_RUN = re.compile(r"[A-Za-z0-9]{16,}")


def looks_random(run):
    """True for a run of letters and digits that has the shape of a key and not of a name."""
    return sum(character.isdigit() for character in run) >= 2 and sum(character.isalpha() for character in run) >= 2


def text_lines(text):
    """(line, its end, whether it is a part of a JSON line) of each line. In JSON on one line, \\n ends a line too."""
    for line, end in zip(*[iter(LINE_END.split(text) + [""])] * 2):
        try:
            inside = "\\n" in line and json.loads(line) is not None
        except (ValueError, RecursionError):
            inside = False
        parts = JSON_LINE_END.split(line) if inside else [line]
        yield from ((part, mark, inside) for part, mark in zip(parts[::2], parts[1::2] + [end]))


def read_on(states, line):
    """The states after `line`: (whether a backslash hides a quote, the open quote) and the number of open brackets."""
    after = {}
    for (escapes, quote), depth in states.items():
        for sign in QUOTE_OR_BRACKET.findall(re.sub(r"\\.", "", line) if escapes else line):
            if quote:
                quote = "" if sign.startswith(quote) else quote
            elif sign in "([{":
                depth += 1
            elif sign in ")]}":
                depth = max(0, depth - 1)
            else:
                quote = sign
        after[escapes, quote] = max(depth, after.get((escapes, quote), 0))
    return after


class Scrubber:
    """The one gate for a text that comes from a command. It counts each replacement and each line left out."""

    def __init__(self):
        self.count = self.lines = 0

    def leave_out(self, text):
        """The text with a marker for each line that can hold a secret value, and for the lines where it can go on.

        It does not look for the end of the value in its line. The value goes on after an open quote or bracket, a
        line that ends too early, in a heredoc and in lines with a deeper indent."""
        kept, states, indent, tag, more = [], {}, sys.maxsize, "", False
        for line, end, inside in text_lines(text):
            keys, blank, width = list(SECRET_KEY.finditer(line)), not line.strip(), INDENT.match(line).end()
            goes_on = tag or more or any(quote or depth for (_, quote), depth in states.items())
            if not (keys or goes_on or width > indent and not blank):
                kept.append(line + end)
                if not blank:
                    states, indent = {}, sys.maxsize
                continue
            self.lines += 1
            if kept and kept[-1].startswith(LEFT_OUT):
                kept.pop()
            kept.append(LEFT_OUT + end)
            states = read_on(states, line)
            tag = "" if line.strip() == tag else tag
            more = blank and more or line.rstrip().endswith(("\\", "+", "^"))
            if keys:
                key, before = keys[0], line[:keys[0].start()]
                if inside and not re.search(r"(?<!\\)\"", line[key.start():]):  # one JSON string: begin after its quote
                    before = re.split(r"(?<!\\)\"", before)[-1]
                fresh, values = {(True, ""): 0, (False, ""): 0}, {}
                ends = [found.end() for found in keys] + [len(line)]
                for start, stop in zip(ends, ends[1:]):  # the value of each key can go on in the next lines
                    values = read_on({**fresh, **values}, line[start:stop])
                for found in (read_on(fresh, CONTRACTION.sub("", before) + line[key.start():]), values):
                    for state, depth in found.items():
                        states[state] = max(depth, states.get(state, 0))
                indent = min(indent, width)
                tag = tag or (found[1] if (found := HEREDOC.search(line)) else "")
                more = more or not re.search(r"\w", line[ends[-2]:]) and not line.rstrip().endswith(".")
        return "".join(kept)

    def __call__(self, text):
        for pattern, replacement in SCRUB_RULES:
            text, found = pattern.subn(replacement, text)
            self.count += found
        text = self.leave_out(text)  # after the rules above: they know a whole key block

        def random_run(match):
            if not looks_random(match.group(0)):
                return match.group(0)
            self.count += 1
            return "<redacted>"

        return RANDOM_RUN.sub(random_run, text)


def split_command(text):
    """Split the text of one shell call into its parts.

    A part is (words, operator after it, heredoc body). A word is (text, quoted); quoted means that
    the word starts with a quote. Quotes, command substitution, comments, redirections and heredoc
    bodies do not split a part. The scanner never raises: a text that is not valid shell gives the
    parts that it can read.
    """
    parts, words, word = [], [], []
    quoted = skip_word = False
    pending, bodies = [], {}
    position, end = 0, len(text)

    def end_word():
        nonlocal word, quoted, skip_word
        if word or quoted:
            if skip_word:
                skip_word = False
            else:
                words.append(("".join(word), quoted))
        word, quoted = [], False

    def end_part(operator):
        nonlocal words, skip_word
        end_word()
        skip_word = False
        if words:
            parts.append((words, operator, "\n".join(bodies.get(len(parts), []))))
        elif parts and operator != ";":
            parts[-1] = (parts[-1][0], operator, parts[-1][2])
        words = []

    while position < end:
        character = text[position]
        if character == "\\" and position + 1 < end:
            if text[position + 1] != "\n":
                word.append(text[position + 1])
            position += 2
        elif character == "'":
            close = text.find("'", position + 1)
            close = end if close < 0 else close
            quoted = quoted or not word
            word.append(text[position + 1:close])
            position = close + 1
        elif character == '"':
            close = position + 1
            while close < end and text[close] != '"':
                close += 2 if text[close] == "\\" else 1
            quoted = quoted or not word
            word.append(text[position + 1:close])
            position = close + 1
        elif character == "`" or text.startswith("$(", position):
            # A command substitution is one opaque piece of its word.
            if character == "`":
                close = text.find("`", position + 1)
                close = end if close < 0 else close + 1
            else:
                depth, close = 0, position + 1
                while close < end:
                    depth += {"(": 1, ")": -1}.get(text[close], 0)
                    close += 1
                    if depth == 0:
                        break
            word.append("$()")
            position = close
        elif character == "#" and not word and not quoted:
            newline = text.find("\n", position)
            position = end if newline < 0 else newline
        elif text.startswith("<<", position) and not text.startswith("<<<", position):
            tag = re.match(r"<<(-?)\s*\\?(['\"]?)([^\s'\"<>|&;()]+)\2", text[position:])
            if tag:
                end_word()
                pending.append((tag.group(3), bool(tag.group(1)), len(parts)))
                position += tag.end()
            else:
                position += 2
        elif character in "<>":
            # A redirection: drop a file descriptor before it and the target after it.
            if word and not quoted and "".join(word).isdigit():
                word = []
            end_word()
            while position < end and text[position] in "<>&|":
                position += 1
            skip_word = True
        elif character == "\n":
            end_word()
            position += 1
            for tag, strip_tabs, owner in pending:
                body = bodies.setdefault(owner, [])
                while position < end:
                    newline = text.find("\n", position)
                    newline = end if newline < 0 else newline
                    line = text[position:newline]
                    position = min(newline + 1, end)
                    if (line.lstrip("\t") if strip_tabs else line) == tag:
                        break
                    body.append(line)
                if owner < len(parts):
                    parts[owner] = (parts[owner][0], parts[owner][1], "\n".join(body))
            pending = []
            end_part(";")
        elif character in " \t":
            end_word()
            position += 1
        elif character in "|&;":
            if character == "&" and text[position + 1:position + 2] == ">":
                end_word()
                position += 2
                skip_word = True
                continue
            operator = text[position:position + 2] if text[position:position + 2] in ("||", "&&", "|&") else character
            end_part("|" if operator == "|&" else operator)
            position += len(operator)
        elif character in "()":
            end_word()
            position += 1
        else:
            word.append(character)
            position += 1
    end_part("")
    return parts


def code_key(code):
    """A key for an inline program: the same code with other strings and numbers gives the same key."""
    code = re.sub(r"(\"\"\"|''')[\s\S]*?\1", "S", code)
    code = re.sub(r"\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'", "S", code)
    code = re.sub(r"#.*", "", code)
    code = re.sub(r"\b\d+(?:\.\d+)?\b", "N", code)
    return hashlib.sha256(re.sub(r"\s+", " ", code).strip().encode()).hexdigest()[:8]


def inline_shape(language, code):
    lines = len([line for line in code.splitlines() if line.strip()]) or 1
    shape = f"{language} inline {code_key(code)} ({lines} {'line' if lines == 1 else 'lines'}"
    if language == "python3":
        modules = sorted({name.split(".")[0] for line in re.findall(r"^\s*(?:import|from)\s+(.+)", code, re.M)
                          for name in re.findall(r"[A-Za-z_][\w.]*", re.split(r"\s+import\s+|\s+as\s+", line)[0])})
        if modules:
            shape += "; imports " + ", ".join(modules[:6])
    return shape + ")"


class Shapes:
    """Turns the parts of a command into units. Holds the paths that shorten a script path."""

    def __init__(self, scrub, home, scripts_dir):
        self.scrub = scrub
        self.home = str(home)
        self.scripts_dir = str(scripts_dir)
        self.temporary = tuple(dict.fromkeys(
            path.rstrip("/") + "/" for path in ("/tmp", "/var/tmp", tempfile.gettempdir())))

    def script_path(self, path, cwd, variables):
        """The key of a script file: no session folder, home as ~, a temporary folder as <tmp>.

        A leading variable gets the value that the same command gave it, for example S=<folder>; $S/x.py.
        """
        name = re.match(r"\$(\{)?([A-Za-z_][A-Za-z0-9_]*)(?(1)\})(?=/)", path)
        if name and name.group(2) in variables:
            path = variables[name.group(2)] + path[name.end():]
        for name in ("${HOME}", "$HOME"):
            if path.startswith(name):
                path = self.home + path[len(name):]
        if path.startswith("~/"):
            path = self.home + path[1:]
        path = os.path.normpath(path) if not path.startswith("$") else path
        saved = path.startswith(self.scripts_dir.rstrip("/") + "/")
        if saved:
            pass
        elif path.startswith(self.temporary):
            path = "<tmp>/" + os.path.basename(path)
        elif cwd and path.startswith(cwd.rstrip("/") + "/"):
            path = path[len(cwd.rstrip("/")) + 1:]
        if path.startswith(self.home + "/"):
            path = "~" + path[len(self.home):]
        return self.scrub(path), saved

    def unit(self, words, body, cwd, variables):
        """(kind, shape, extra) of one part, or None for a part that does no reusable work.

        `variables` holds the assignments of the command so far; a part adds its own.
        """
        words = list(words)
        wrapped = False
        while words:
            text, quoted = words[0]
            if not quoted and text in ("export", "local", "declare", "readonly") and len(words) > 1:
                words.pop(0)
            elif not quoted and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", text, re.S):
                name, value = text.split("=", 1)
                variables[name] = value
                words.pop(0)
            elif not quoted and text in WRAPPER_WITH_VALUE:
                del words[:2]
            elif not quoted and wrapped and text.startswith("-"):
                del words[:2 if text in WRAPPER_VALUE_OPTIONS else 1]
            elif not quoted and text in KEYWORD_PREFIX:
                wrapped = True
                words.pop(0)
            else:
                break
        if not words:
            return None
        first, first_quoted = words[0]
        rest = words[1:]
        if not first_quoted and first.endswith(SCRIPT_SUFFIXES) and not first.startswith("-"):
            return self.script(first, cwd, variables)
        program = os.path.basename(first.rstrip("/")) or first
        if first_quoted or "$" in program or not PROGRAM_WORD.fullmatch(program):
            return ("command", "<cmd>", {})
        if program in NOISE:
            return None
        if PYTHON.fullmatch(program):
            program = "python3"
        if program == "python3" or program in INTERPRETERS:
            return self.interpreter(program, rest, body, cwd, variables)
        if program in ("[", "[["):
            program = "test"
        shape = [program]
        depth = SUBCOMMAND_DEPTH.get(program, 0)
        index = 0
        while index < len(rest) and len(shape) <= depth:
            text, quoted = rest[index]
            if not quoted and text.startswith("-"):
                # An option before another option has no value: the word after --password is no subcommand.
                following = rest[index + 1][0] if index + 1 < len(rest) else ""
                index += 1 if text in FLAGS or "=" in text or following.startswith("-") else 2
            elif not quoted and SUBCOMMAND_WORD.fullmatch(text):
                shape.append(text)
                index += 1
            else:
                break
        return ("command", self.scrub(" ".join(shape)), {})

    def script(self, path, cwd, variables):
        """A script unit. Its shape is the path alone, so python3 x.py and ./x.py are one unit."""
        key, saved = self.script_path(path, cwd, variables)
        skill = re.search(r"(?:^|/)skills/([^/]+)/", key)
        return ("script", key, {"saved": saved, "skill": self.scrub(skill.group(1)) if skill else None})

    def interpreter(self, program, rest, body, cwd, variables):
        index = 0
        while index < len(rest):
            text, quoted = rest[index]
            if quoted or not text.startswith("-") or text == "-":
                break
            if text in INLINE_OPTIONS or (program in SHELLS and re.fullmatch(r"-[a-z]*c", text)):
                code = rest[index + 1][0] if index + 1 < len(rest) else ""
                return ("inline", self.scrub(inline_shape(program, code)), {})
            if program == "python3" and text == "-m":
                module = rest[index + 1][0] if index + 1 < len(rest) else ""
                name = module if re.fullmatch(r"[A-Za-z_][\w.]{0,40}", module) else "<module>"
                return ("command", self.scrub(f"python3 -m {name}"), {})
            index += 2 if text in VALUE_OPTIONS else 1
        target = rest[index][0] if index < len(rest) else "-"
        if target.endswith(SCRIPT_SUFFIXES) or ("/" in target and not target.startswith("-")):
            return self.script(target, cwd, variables)
        if body.strip():
            return ("inline", self.scrub(inline_shape(program, body)), {})
        return ("command", program, {})


def chain_shape(units):
    """(shape, parts) of a chain: the shapes of its parts and their operators, with a repeat as one part with +."""
    pieces = []
    for shape, operator in units:
        if pieces and pieces[-1][0].rstrip("+") == shape:
            pieces[-1] = (shape + "+", operator)
        else:
            pieces.append((shape, operator))
    shown = pieces[:8]
    text = " ".join(f"{shape} {operator or ';'}" for shape, operator in shown[:-1])
    text = f"{text} {shown[-1][0]}".strip()
    return text + (" ..." if len(pieces) > 8 else ""), len(pieces)


class Units:
    """The counts of each unit over the sessions."""

    def __init__(self):
        self.units = {}

    def add(self, kind, shape, session, chars, piped=False, parts=1, **extra):
        unit = self.units.setdefault((kind, shape), {
            "kind": kind, "shape": shape, "uses": 0, "chars": 0, "piped": 0, "parts": parts,
            "sessions": {}, "projects": set(), "harnesses": set(), "first": session["day"], "last": session["day"],
            **extra})
        unit["uses"] += 1
        unit["chars"] += chars
        unit["piped"] += bool(piped)
        unit["sessions"].setdefault(session["id"], session)
        unit["projects"].add(session["project"])
        unit["harnesses"].add(session["harness"])
        unit["first"] = min(unit["first"], session["day"])
        unit["last"] = max(unit["last"], session["day"])


def recommend(unit):
    """(recommendation, reason) by the fixed rules that the report prints."""
    uses, sessions, projects = unit["uses"], len(unit["sessions"]), len(unit["projects"])
    often = uses >= SKILL_USES and sessions >= SKILL_SESSIONS
    count = f"uses {uses}, sessions {sessions}, projects {projects}"
    if unit["kind"] == "script":
        if unit.get("skill"):
            return "none", f"it is a script of the skill {unit['skill']}"
        if unit["shape"].startswith("<tmp>/"):
            return "save as script", f"{count}; the file is in a temporary folder"
        piped = unit["piped"] / uses
        if often and projects >= CODEMODE_PROJECTS and piped >= CODEMODE_PIPED:
            return "add to codemode", f"{count}; {piped:.0%} of the uses feed a pipe"
        if often:
            return "make a skill", count
        return "keep as script", f"{count}; below {SKILL_USES} uses in {SKILL_SESSIONS} sessions"
    if unit["kind"] == "command":
        return "none", "a plain command: run it directly"
    if unit["kind"] == "chain":
        if unit.get("skill"):
            return "none", "each part is a script of an installed skill"
        if unit.get("plain") and unit["parts"] < 3:
            return "none", "two plain commands or skill scripts: run them directly"
        if often and unit["parts"] >= 3:
            return "make a skill", f"{count}; a chain of {unit['parts']} work parts"
    return "save as script", f"{count}; it is not a script yet"


def load_collector():
    """The session parsers of the skill-doctor skill, with the caps of its scoring report lifted."""
    scripts = Path(__file__).resolve().parents[2] / "skill-doctor" / "scripts"
    if not (scripts / "collect_sessions.py").is_file():
        print(f"error: the session parsers are missing: {scripts / 'collect_sessions.py'}. "
              "Install the skill-doctor skill of the kit beside this skill.", file=sys.stderr)
        sys.exit(2)
    sys.path.insert(0, str(scripts))
    import collect_sessions
    # The collector cuts a tool argument and a long transcript for its scoring report. The analysis
    # needs each whole command, in this process only.
    collect_sessions.MAX_TOOL_CHARS = collect_sessions.MAX_TRANSCRIPT_ENTRIES = sys.maxsize
    return collect_sessions


def data_home(environ, home):
    """<XDG_DATA_HOME>, or ~/.local/share. A relative value is not used (bash-mode-rules.mjs: scriptsDir)."""
    value = environ.get("XDG_DATA_HOME") or ""
    return Path(value) if os.path.isabs(value) else home / ".local" / "share"


def pi_homes(environ, home):
    """The Pi agent folders of the user: PI_CODING_AGENT_DIR, ~/.pi/agent and each profile."""
    homes = [Path(environ["PI_CODING_AGENT_DIR"])] if environ.get("PI_CODING_AGENT_DIR") else []
    homes.append(home / ".pi" / "agent")
    homes.extend(sorted((home / ".pi" / "profiles").glob("*")))
    return [path for path in homes if (path / "sessions").is_dir()]


def positive(text):
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("the value must be 1 or more")
    return value


def parse_args(roles):
    parser = argparse.ArgumentParser(
        description="Count the repeated shell commands, chains, inline programs and scripts of the local Claude "
                    "Code and Pi sessions, and recommend what to keep as a script, make a skill or add to a "
                    "codemode MCP server. Read-only and offline. Writes report.md and report.json to --out only.",
        epilog="Exit code: 0 report written, 1 error, 2 usage, 3 no session in the window.")
    parser.add_argument("--out", type=Path, help="folder of the report (default: a new temporary folder)")
    parser.add_argument("--days", type=positive, default=90, help="read the sessions of the last N days (default 90)")
    parser.add_argument("--max-sessions", type=positive, default=200,
                        help="read at most N sessions, the newest first (default 200)")
    parser.add_argument("--harness", choices=("all", "claude", "pi") if CLAUDE_EDITION else ("all", "pi"),
                        default="all")
    if CLAUDE_EDITION:
        parser.add_argument("--claude-home", type=Path, action="append",
                            help="Claude Code folder with projects/ "
                                 "(repeatable; default CLAUDE_CONFIG_DIR or ~/.claude)")
    parser.add_argument("--pi-home", type=Path, action="append",
                        help="Pi agent folder with sessions/ (repeatable; default PI_CODING_AGENT_DIR, ~/.pi/agent "
                             "and each folder of ~/.pi/profiles)")
    parser.add_argument("--role", choices=roles, action="append",
                        help="keep only the sessions of this Herdr role (repeatable)")
    parser.add_argument("--scripts-dir", type=Path,
                        help="folder of the saved scripts (default <XDG_DATA_HOME>/tenant-pi/scripts)")
    parser.add_argument("--min-sessions", type=positive, default=2, help="a candidate needs N sessions (default 2)")
    parser.add_argument("--min-uses", type=positive, default=3, help="a candidate needs N uses (default 3)")
    parser.add_argument("--top", type=positive, default=25, help="rows of the candidate table (default 25)")
    return parser.parse_args()


def read_sessions(args, collector, shapes, home):
    """Parse the newest sessions and count their units. Returns (units, totals)."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=args.days)
    files = []
    if CLAUDE_EDITION and args.harness in ("all", "claude"):
        default = Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude")
        for folder in args.claude_home or [default]:
            files += [(mtime, path, "claude")
                      for mtime, path in collector.find_claude_session_files(folder.expanduser(), cutoff, False)]
    if args.harness in ("all", "pi"):
        for folder in args.pi_home or pi_homes(os.environ, home):
            files += [(mtime, path, "pi") for mtime, path in collector.find_pi_session_files(folder.expanduser(), cutoff)]
    # One file can be in two folders through a link, for example ~/.pi/agent/sessions to a profile.
    files = list({path.resolve(): (mtime, path, harness) for mtime, path, harness in files}.values())
    files.sort(key=lambda item: (item[0], str(item[1])), reverse=True)
    parsers = {"claude": collector.parse_claude_session, "pi": collector.parse_pi_session}
    units = Units()
    totals = {"sessions": {"claude": 0, "pi": 0}, "calls": 0, "unparsed": 0, "in_window": len(files)}
    for mtime, path, harness in files:
        if sum(totals["sessions"].values()) >= args.max_sessions:
            break
        parsed = parsers[harness](path, (), False)
        if not parsed:
            continue
        meta, _, entries, _ = parsed
        if args.role and collector.session_role(meta) not in args.role:
            continue
        totals["sessions"][harness] += 1
        cwd = meta.get("cwd") or ""
        project = cwd or "unknown"
        if project.startswith(str(home) + "/"):
            project = "~" + project[len(str(home)):]
        session = {"id": str(meta.get("id") or path.stem), "harness": harness, "file": str(path),
                   "project": project, "day": mtime.strftime("%Y-%m-%d")}
        for kind, text in entries:
            if kind != SHELL_TOOLS[harness]:
                continue
            totals["calls"] += 1
            try:
                command = json.loads(text).get("command")
            except (ValueError, AttributeError):
                command = None
            if not isinstance(command, str):
                totals["unparsed"] += 1
                continue
            count_command(command, cwd, session, shapes, units)
    return units, totals


def count_command(command, cwd, session, shapes, units):
    """Count each part of one shell call as a unit, and its work parts together as a chain."""
    work, kinds, variables = [], set(), {}
    for words, operator, body in split_command(command):
        unit = shapes.unit(words, body, cwd, variables)
        if unit:
            kind, shape, extra = unit
            units.add(kind, shape, session, sum(len(text) + 1 for text, _ in words), piped=operator == "|", **extra)
        if unit and (kind != "command" or shape.split(" ")[0] not in MINOR):
            work.append((shape, operator))
            kinds.add("skill" if extra.get("skill") else kind)
        elif work:
            # A part that is left out gives its operator to the work part before it: a | head && b is a && b.
            work[-1] = (work[-1][0], operator)
    if len(work) >= 2:
        shape, parts = chain_shape(work)
        if parts >= 2:
            units.add("chain", shape, session, len(command), parts=parts,
                      skill=kinds == {"skill"}, plain=kinds <= {"command", "skill"})


def build_report(args, units, totals, scrub, scripts_dir, home):
    rows = []
    for unit in units.units.values():
        recommendation, reason = recommend(unit)
        sessions = list(unit["sessions"].values())
        rows.append({
            "kind": unit["kind"], "shape": unit["shape"], "recommendation": recommendation, "reason": reason,
            "uses": unit["uses"], "sessions": len(sessions), "projects": len(unit["projects"]),
            "project_names": sorted(unit["projects"])[:3], "harnesses": sorted(unit["harnesses"]),
            "first": unit["first"], "last": unit["last"],
            "average_chars": round(unit["chars"] / unit["uses"]), "piped_share": round(unit["piped"] / unit["uses"], 2),
            "saved": bool(unit.get("saved")), "skill": unit.get("skill") if unit["kind"] == "script" else None,
            "examples": [{"harness": s["harness"], "session": s["id"], "file": s["file"]} for s in sessions[:3]],
        })
    rows.sort(key=lambda row: (-row["sessions"], -row["uses"], row["shape"]))
    candidates = [row for row in rows if row["recommendation"] != "none"
                  and row["sessions"] >= args.min_sessions and row["uses"] >= args.min_uses]
    used = {row["shape"] for row in rows if row["saved"]}
    saved = sorted(path for path in scripts_dir.glob("*.py")) if scripts_dir.is_dir() else []
    shown = str(scripts_dir)
    if shown.startswith(str(home) + "/"):
        shown = "~" + shown[len(str(home)):]
    unused = [scrub(f"{shown}/{path.name}") for path in saved if f"{shown}/{path.name}" not in used]
    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "window_days": args.days,
        "sessions": totals["sessions"], "sessions_in_window": totals["in_window"],
        "shell_calls": totals["calls"], "shell_calls_not_parsed": totals["unparsed"],
        "scripts_dir": shown, "scripts_saved": len(saved),
        "rules": {"skill_uses": SKILL_USES, "skill_sessions": SKILL_SESSIONS, "codemode_projects": CODEMODE_PROJECTS,
                  "codemode_piped_share": CODEMODE_PIPED,
                  "min_sessions": args.min_sessions, "min_uses": args.min_uses},
        "candidates": candidates[:args.top], "candidates_total": len(candidates),
        "skill_scripts": [row for row in rows if row["skill"]][:10],
        "plain_commands": sorted((row for row in rows if row["kind"] == "command" and row["recommendation"] == "none"
                                  and row["shape"] != "<cmd>"), key=lambda row: -row["uses"])[:15],
        "saved_scripts_unused": unused,
        "redactions": scrub.count, "lines_left_out": scrub.lines,
    }


def cell(text):
    return "`" + str(text).replace("|", "\\|").replace("`", "'") + "`"


def render(report):
    sessions = report["sessions"]
    lines = [
        "# bash-to-skills report", "",
        "| Item | Value |", "| --- | --- |",
        f"| Made | {report['generated_at']} |",
        f"| Sessions read | {sum(sessions.values())} of {report['sessions_in_window']} in the last "
        f"{report['window_days']} days ({', '.join(f'{HARNESS_NAMES[key]} {value}' for key, value in sessions.items())}) |",
        f"| Shell calls | {report['shell_calls']} (not parsed: {report['shell_calls_not_parsed']}) |",
        f"| Script folder | {cell(report['scripts_dir'])} ({report['scripts_saved']} scripts) |",
        f"| Redactions | {report['redactions']} |",
        f"| Lines left out | {report['lines_left_out']} |", "",
        "## Candidates", "",
    ]
    if report["candidates"]:
        lines += [f"{len(report['candidates'])} of {report['candidates_total']} candidates, most sessions first.", "",
                  "| # | Recommendation | Kind | Shape | Uses | Sessions | Projects | Harnesses | Last use |",
                  "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
        for number, row in enumerate(report["candidates"], 1):
            lines.append(f"| {number} | {row['recommendation']} | {row['kind']} | {cell(row['shape'])} | {row['uses']} "
                         f"| {row['sessions']} | {row['projects']} | {', '.join(row['harnesses'])} | {row['last']} |")
        lines += ["", "### Reason and sessions to read", ""]
        for number, row in enumerate(report["candidates"], 1):
            lines.append(f"{number}. {row['reason'][0].upper()}{row['reason'][1:]}. "
                         f"Projects: {', '.join(cell(name) for name in row['project_names'])}.")
            lines += [f"   - {example['harness']}: {cell(example['file'])}" for example in row["examples"]]
    else:
        lines.append("No unit has the sessions and uses of a candidate. Raise `--days` or `--max-sessions`.")
    for title, key, empty in (("Scripts of installed skills", "skill_scripts", "No call of a skill script."),
                              ("Plain commands", "plain_commands", "No plain command.")):
        lines += ["", f"## {title}", ""]
        if key == "plain_commands":
            lines += ["Run these directly. They get no recommendation. A high average length can hide a procedure "
                      "in the arguments, for example a remote command.", ""]
        if report[key]:
            lines += ["| Shape | Uses | Sessions | Projects | Average length |", "| --- | --- | --- | --- | --- |"]
            lines += [f"| {cell(row['shape'])} | {row['uses']} | {row['sessions']} | {row['projects']} "
                      f"| {row['average_chars']} |" for row in report[key]]
        else:
            lines.append(empty)
    lines += ["", "## Saved scripts with no use in the window", ""]
    lines += [f"- {cell(path)}" for path in report["saved_scripts_unused"]] or ["None."]
    rules = report["rules"]
    lines += [
        "", "## Rules of the recommendation", "",
        f"- `add to codemode`: a script with {rules['skill_uses']} uses or more in {rules['skill_sessions']} sessions "
        f"or more, in {rules['codemode_projects']} projects or more, with {rules['codemode_piped_share']:.0%} or more "
        "of its uses before a pipe.",
        f"- `make a skill`: a script, or a chain of 3 work parts or more, with {rules['skill_uses']} uses or more in "
        f"{rules['skill_sessions']} sessions or more.",
        "- `save as script`: an inline program, a chain, or a script in a temporary folder.",
        "- `keep as script`: a script below these counts.",
        "- No recommendation: a plain command, two plain commands in a chain, and a script of an installed skill.",
        f"- A candidate has {rules['min_sessions']} sessions or more and {rules['min_uses']} uses or more.",
        "", "## Limits", "",
        "- A shape hides the arguments. Two different calls of one program are one shape. Read the named sessions.",
        "- A project is a session folder. Two worktrees of one repository count as two projects.",
        "- A relative script path is one unit over all projects.",
        "- The report names folders and session files of this user. Keep it local.", "",
    ]
    return "\n".join(lines)


def main():
    collector = load_collector()
    args = parse_args(collector.ROLES)
    home = Path.home()
    scripts_dir = (args.scripts_dir or data_home(os.environ, home) / "tenant-pi" / "scripts").expanduser()
    scrub = Scrubber()
    units, totals = read_sessions(args, collector, Shapes(scrub, home, scripts_dir), home)
    if not sum(totals["sessions"].values()):
        print(f"error: no session in the last {args.days} days. Raise --days, or name "
              f"{'--claude-home or ' if CLAUDE_EDITION else ''}--pi-home.",
              file=sys.stderr)
        return 3
    report = build_report(args, units, totals, scrub, scripts_dir, home)
    try:
        if args.out:
            args.out.mkdir(parents=True, exist_ok=True)
        out = args.out or Path(tempfile.mkdtemp(prefix="bash-to-skills-"))
        (out / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        (out / "report.md").write_text(render(report), encoding="utf-8")
    except OSError as error:
        print(f"error: the report was not written: {error}", file=sys.stderr)
        return 1
    print(f"report: {out / 'report.md'}")
    print(f"sessions read: {sum(totals['sessions'].values())}; shell calls: {totals['calls']}; "
          f"candidates: {report['candidates_total']}; redactions: {scrub.count}; "
          f"lines left out: {scrub.lines}")
    for row in report["candidates"][:5]:
        print(f"- {row['recommendation']}: {row['kind']} {row['shape']} ({row['uses']} uses, {row['sessions']} sessions)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
