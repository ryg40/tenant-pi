"""The text rules of a handoff file: one place for its writer and its readers.

handoff.py writes the notes of the old coordinator first, then the generated sections (HEADINGS) at the end of the
file. spawn.py reads the section of the role models (section_roles), free_review.py the section of the free review
(section_on), and handoff.py cuts earlier generated copies (cut_section, generated_span: the lines of FORMS, each
whole) and closes a fence that the notes leave open (append_panes). spawn.py also skips fenced text in a message of
the owner (direct_lines). Each of them takes its fences from here (next_fence), so they agree on what is fenced text.
This file imports no script of the skill except role_models_text, so each script can load it.
"""

import re

from role_models_text import ROLES_SECTION

# The headings of the sections that handoff.py appends, each at column 0, in the order of the writer: the role models,
# the free review (free_review.py), the open panes, the long commands, and the open question. The open question holds
# a copy of the screen of the old pane in a fence, and each ``` of the screen becomes ''': the copy closes no fence.
FREE_REVIEW_SECTION = "## Free review"
PANES_SECTION = "## Open panes at the handoff"
JOBS_SECTION = "## Long commands at the handoff"
QUESTION_SECTION = "## Open question of the previous coordinator"
HEADINGS = (ROLES_SECTION, FREE_REVIEW_SECTION, PANES_SECTION, JOBS_SECTION, QUESTION_SECTION)
# The lines of the generated sections. The writers take them from here, and the writer of the next handoff
# (generated_span) and the recovery of an old file (tail_start) match them as whole lines. Each writer since the
# section came in wrote the same lines, except the jobs text (OLD_JOBS_TEXT before JOBS_TEXT). {me} is the address of
# the old coordinator, {limit} a number of seconds.
ROLES_INTRO = 'The owner chose these in the window "Role models" at this handoff.'
ROLES_OUTRO = ("Start each pane of these roles with these inputs. They come before the local models file and before "
               "your memory of earlier defaults. A later word of the owner for one task or one role comes before them. "
               "A role with no line here uses the request or the local models file.")
COORDINATOR_LINE = ("- next handoff: the coordinator line is the target of your next handoff. Start no pane for it, and "
                    "leave the target out of a handoff that you start yourself.")
SCOUT_LINE = "- scout: the researcher choice also applies to the scout."
SLOTS_LINE = ("- reviewer slots: the reviewer is slot 1, the main reviewer with the merge gate; reviewer2 to reviewer4 "
              "are the filled reviewer slots 2 to 4, the members of a council.")
STATE_LINE = ("State: on. The free review was on for the previous coordinator, and it stays on for you. While it is "
              "on, each review run except a council also starts the free reviewer (rule 16 of the coordinator role). "
              "`/free-review status` shows it; `/free-review off` turns it off.")
NO_PANES = "- none"
PANES_OUTRO = ("Collect their replies with `ask.py <pane-id> --wait-only` or `last-reply.py <pane-id>`; do not send "
               "them a second task.")
JOBS_TEXT = ("These commands of {me} go on without the old pane, each in a session of its own. Read their output "
             "files. Stop a PID that you do not want. Start each new long command in a worker pane.")
# The line of the writers before JOBS_TEXT. The recovery of an old file still takes it as generated text.
OLD_JOBS_TEXT = ("These commands ran in {me} at the last check. After confirmed retirement and a delivery result, the "
                 "watchdog requests closure at job end or after {limit} s. A command still running then can end with "
                 "the pane. Inspect the existing outputs before starting any work again. Start each new long command "
                 "in a worker pane.")
QUESTION_TEXT = "The question or approval in {me} belongs to the new coordinator."
STATE_ON = re.compile(r"State: on\.(?: |$)")  # the line that the readers take as on (state_on)


def role_line(role, harness, model, thinking=None, account=None):
    """A list line of the role models section."""
    inputs = (f"--harness {harness}" + (f" --account {account}" if account else "") + f" --model {model}"
              + (f" --thinking {thinking}" if thinking else ""))
    return f"- {role}: `{inputs}`"


def pane_line(address, name, role, status, cwd):
    """A list line of the open panes section."""
    return f"- `{address}` {name}, role {role}, status {status}, cwd `{cwd}`"


def job_line(pid, started, command, log):
    """A list line of the long commands section."""
    return f"- PID {pid}, started {started}, `{command}`, log `{log}`"


def _fields(text):
    """The pattern of the whole line `text` with its fields {me} and {limit}."""
    return re.compile(re.escape(text).replace(re.escape("{me}"), r"\S+").replace(re.escape("{limit}"), "[0-9]+"))


ROLE_LINE = re.compile(r"- [a-z0-9]+: `--harness [a-z]+(?: --account [0-9]+)? --model [^`]+?(?: --thinking [a-z]+)?`")
PANE_LINE = re.compile(r"- `[^`]*` .+, role .+, status .+, cwd `.*`")
JOB_LINE = re.compile(r"- PID [0-9]+, started .+, `.*`, log `.*`")
SCREEN = object()  # the fenced copy of the screen: a line ```, the copy, and the line ``` that closes it
# The body of each section as the writer writes it, line by line: a text or a pattern for one whole line, a tuple for
# one or more lines that each match one of its items, SCREEN for the fenced copy of the screen.
FORMS = {
    ROLES_SECTION: ("", ROLES_INTRO, "", (ROLE_LINE, COORDINATOR_LINE, SCOUT_LINE, SLOTS_LINE), "", ROLES_OUTRO),
    FREE_REVIEW_SECTION: ("", STATE_LINE),
    PANES_SECTION: ("", (PANE_LINE, NO_PANES), "", PANES_OUTRO),
    JOBS_SECTION: ("", (_fields(JOBS_TEXT), _fields(OLD_JOBS_TEXT)), "", (JOB_LINE,)),
    QUESTION_SECTION: ("", _fields(QUESTION_TEXT), "", SCREEN),
}

LINE = re.compile(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+")  # a Markdown line: only LF, CR and CRLF end it
FENCE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)")  # a fence line: at most three spaces, a run, the rest of the line


def lines_of(text):
    """The lines of `text`, each with its line end (LINE). A handoff file is Markdown: only these end a line."""
    return LINE.findall(text)


def state_on(line):
    """True when `line` is a state line that the readers take as on (free_review.section_on): `State: on.`, then a space
    or the end. The writer and the recovery of an old file need the whole STATE_LINE."""
    return bool(STATE_ON.match(line.rstrip()))


def _is(item, line):
    """True when `line` is the line `item` of FORMS: the same text, or a full match of the pattern."""
    return item.fullmatch(line) is not None if isinstance(item, re.Pattern) else line == item


def generated_span(heading, body):
    """The number of lines at the start of `body` that handoff.py wrote for the section `heading` (one of HEADINGS),
    with the blank lines after them, else 0. `body` holds the lines after the heading line, without line ends, up to
    the end of the section.

    The span is the whole form of the writer (FORMS), each line whole. A body that only starts like it is text of the
    coordinator: 0. Text after the form, before the next heading, is not in the span. A copy of the screen ends at the
    line that closes its fence (next_fence), and that line must be ```."""
    lines = [line.rstrip() for line in body]
    i = 0
    for item in FORMS[heading]:
        if item is SCREEN:
            if i == len(lines) or lines[i] != "```":
                return 0
            fence, i = next_fence(None, lines[i])[0], i + 1
            while fence is not None and i < len(lines):
                fence, i = next_fence(fence, lines[i])[0], i + 1
            if fence is not None or lines[i - 1] != "```":
                return 0
        elif isinstance(item, tuple):
            first = i
            while i < len(lines) and any(_is(one, lines[i]) for one in item):
                i += 1
            if i == first:
                return 0
        elif i < len(lines) and _is(item, lines[i]):
            i += 1
        else:
            return 0
    while i < len(lines) and not lines[i]:
        i += 1
    return i


def generated(heading, body):
    """True when `body` (as in generated_span) starts with the text that handoff.py writes for the section `heading`."""
    return generated_span(heading, body) > 0


def next_fence(fence, line):
    """(the fence that is open after `line`, True when `line` is fenced text), for `fence`, the fence that is open
    before it: (character, length), or None. Fenced text is a fence line or a line inside a fence.

    The CommonMark rule. A fence opens at three or more backticks or tildes after at most three spaces; the rest of a
    backtick line holds no backtick, so a line that starts with an inline code span opens nothing. A fence closes at a
    run of its character, at least as long, after at most three spaces, with only spaces or tabs after it, so a line
    with an info string closes nothing. A fence with no closing line runs to the end."""
    m = FENCE.match(line.rstrip("\r\n"))
    if fence is None:
        if m and not (m[1][0] == "`" and "`" in m[2]):
            return (m[1][0], len(m[1])), True
        return None, False
    if m and m[1][0] == fence[0] and len(m[1]) >= fence[1] and not m[2].strip(" \t"):
        return None, True
    return fence, True


def fenced_flags(lines, start=0):
    """(flags, fence): for each line of lines[start:], True when it is fenced text (next_fence), and the fence that is
    still open after the last line (None: each fence closes)."""
    flags, fence = [], None
    for line in lines[start:]:
        fence, fenced = next_fence(fence, line)
        flags.append(fenced)
    return flags, fence


def unfenced(lines):
    """The lines of `lines` outside a fenced code block (next_fence). The caller splits the text: a handoff file with
    lines_of, a message of a transcript with str.splitlines (spawn.direct_lines)."""
    for line, fenced in zip(lines, fenced_flags(lines)[0]):
        if not fenced:
            yield line


def closing_line(text):
    """The line that closes the fence that `text` leaves open at its end (its character, as often), else None."""
    fence = fenced_flags(lines_of(text))[1]
    return fence[0] * fence[1] if fence else None


def tail_start(lines, panes):
    """The first line of the generated tail of a handoff.py of before the closing fence line, whose open panes heading
    is lines[panes]. Those writers appended, after the notes and one blank line each: the role models section (when
    given), the free review section (when on), the open panes section, and later sections. So the tail starts at the
    role models or free review section that directly precedes the open panes heading in that form (generated_span: the
    whole lines of the writer, then one blank line), else at the open panes heading."""
    start = panes
    for heading in (FREE_REVIEW_SECTION, ROLES_SECTION):
        k = next((k for k in range(start - 1, -1, -1) if lines[k].rstrip() == heading), None)
        if (k is not None and start - k > 2 and not lines[start - 1].strip() and lines[start - 2].strip()
                and generated_span(heading, lines[k + 1:start]) == start - k - 1):
            start = k
    return start


def read_start(lines):
    """The index of the first line of `lines` (a handoff file, without line ends) that the readers read.

    0 when each fence of the file closes: handoff.py closes a fence of the notes before it appends its sections. A
    fence that is still open at the end comes from a handoff.py of before that closing line, which appended its sections
    after such notes. Then the readers read its generated tail only (tail_start): it starts at the last open panes
    heading at column 0 from which each later fence closes, or at the role models and free review sections that directly
    precede it in the form of that writer. A line inside the copy of the screen gives no such heading: the closing fence
    line of the copy then opens a fence that runs to the end. An example in the notes gives no start unless it is
    directly before the open panes heading in that form. Without such a heading: 0, and the open fence hides the
    sections."""
    if fenced_flags(lines)[1] is None:
        return 0
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].rstrip() == PANES_SECTION and fenced_flags(lines, i)[1] is None:
            return tail_start(lines, i)
    return 0


def section_lines(text, heading):
    """The lines of the section `heading` of a handoff file, without line ends, or None when the file has none.

    The section starts at the last line `heading` outside a fence, from read_start on, and runs up to the next line
    outside a fence that starts with `#`. Its lines are the lines outside a fence. Each reader matches a line at column
    0, where the writer puts it: an indented copy of a heading or of a section line is text."""
    lines = [line.rstrip("\r\n") for line in lines_of(text)]
    start = read_start(lines)
    found, inside = None, False
    for line, fenced in zip(lines[start:], fenced_flags(lines, start)[0]):
        if fenced:
            continue
        if line.rstrip() == heading:
            found, inside = [], True  # the last copy of the section counts
        elif inside and line.startswith("#"):
            inside = False
        elif inside:
            found.append(line)
    return found
