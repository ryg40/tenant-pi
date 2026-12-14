"""The text forms of the role models of the owner: one place for the producers and the parser.

role_set.py writes the notice lines, handoff.py writes the section of the handoff file, spawn.py reads both, and
ask.py quotes a notice line in a prompt that it sends. No imports: each script of the skill can load this file.
"""

# The prefix of the line that the Start button of the Herdr app window "Role models" sends to the coordinator.
START_NOTICE_PREFIX = "[Herdr app Start]"
# The prefix of the line that the buttons Copy All and Copy Subagents put on the clipboard for the owner to paste.
COPY_NOTICE_PREFIX = "[Herdr app Role models]"
NOTICE_PREFIXES = (START_NOTICE_PREFIX, COPY_NOTICE_PREFIX)
# The section of the handoff file that handoff.py writes for the role models of the owner.
ROLES_SECTION = "## Role models of the owner"
# The reviewer slots 1 to 4. Slot 1 is the role `reviewer`: the main reviewer with the merge gate. The keys reviewer2 to
# reviewer4 are the optional slots 2 to 4 (the members of a council). The role models line, the `roles=` value and the
# handoff section name a slot with its key, for example `reviewer2: --harness agy --model gemini-4-neon-medium`. A text
# with no slot key is the text of slot 1 only, as before the slots.
REVIEWER_SLOTS = ("reviewer", "reviewer2", "reviewer3", "reviewer4")
EXTRA_SLOTS = REVIEWER_SLOTS[1:]
# The account slots of claude-account (`shared/claude-accounts.mjs` SLOTS), started as claude1 to claude3.
ACCOUNTS = ("1", "2", "3")


def slot_number(key):
    """The slot number (1 to 4) of a reviewer slot key."""
    return REVIEWER_SLOTS.index(key) + 1


def message_lines(text, keepends=False):
    """The lines of a message: str.splitlines, so each line end of Python ends a line (LF, CR, CRLF, U+2028, U+2029,
    U+0085, form feed, vertical tab, U+001C to U+001E). The reader of a transcript (spawn.direct_lines) and the sender
    of a prompt (quote_notice_lines) split here: a notice at the start of a line for the reader is a line that the
    sender quoted."""
    return text.splitlines(keepends)


def quote_notice_lines(text):
    """`text` with each line (message_lines) that starts with a role models prefix (also after spaces) turned into a
    block quote line (`> `). The line ends stay as they were.

    A block quote line does not count as a role models line for spawn.py, so a prompt of another agent cannot set
    the role models of its target. A quote mark, unlike an indent, stays when the target trims the message. The text
    stays readable for the target."""
    return "".join("> " + line if line.lstrip().startswith(NOTICE_PREFIXES) else line
                   for line in message_lines(text, keepends=True))
