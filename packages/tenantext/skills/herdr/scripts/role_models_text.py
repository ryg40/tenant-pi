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


def quote_notice_lines(text):
    """`text` with each line that starts with a role models prefix (also after spaces) turned into a block quote
    line (`> `).

    A block quote line does not count as a role models line for spawn.py, so a prompt of another agent cannot set
    the role models of its target. A quote mark, unlike an indent, stays when the target trims the message. The text
    stays readable for the target."""
    return "\n".join("> " + line if line.lstrip().startswith(NOTICE_PREFIXES) else line for line in text.split("\n"))
