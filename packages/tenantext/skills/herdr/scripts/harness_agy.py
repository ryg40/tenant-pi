"""The agy harness (Antigravity CLI) of the herdr skill.

The core edition of the kit leaves this file out (scripts/editions/core.txt): _common.EDITION_HARNESSES then has no
agy, so spawn.py, delegate.py and handoff.py refuse --harness agy and role_set.py offers no agy model label.
"""
import os
import re

# agy 1.6.1: a typed line, the note of a typed slash command, and the end marks of its /goal.
# The request ends at the last closing tag before the metadata: its text can hold a closing tag too.
AGY_REQUEST = re.compile(r"^<USER_REQUEST>\n?(.*)</USER_REQUEST>\s*((?:<ADDITIONAL_METADATA>|<USER_SETTINGS_CHANGE>).*|\Z)",
                         re.S)
AGY_GOAL = re.compile(r"^<USER_REQUEST>\s*/goal\s")
AGY_SLASH = "/goal is a [Slash Command]:"
AGY_ENDS = ("<!-- GOAL_COMPLETE -->", "<!-- GOAL_CANCELLED -->")
GOAL_ROWS = ('"USER_INPUT"', '"truncated_fields"') + AGY_ENDS  # the transcript rows that goal_carry.py gives to goal_of
# agy has no reload command (open_sessions.py).
RELOAD_STEP = "start a new session"
AGY_TRANSCRIPT = os.path.join(".system_generated", "logs", "transcript.jsonl")


def goal_of(rows, path=None):
    """The last /goal of the rows of an agy transcript: {"text", "set_at", "open"}, or None when the conversation set none.

    A typed `/goal <text>` is a USER_INPUT row with the slash command note; its created_at is the start. A model reply
    with GOAL_COMPLETE or GOAL_CANCELLED ends it; a new /goal replaces it.

    The transcript cuts the middle out of a long row, also a tag, the note or an end mark. Such a row is read only as the
    same row of the full log beside it (ask.agy_full_row). When that row cannot be verified, a `/goal` row gives an open
    goal with the text None, never an earlier goal, and a reply counts as cut."""
    from ask import agy_full_row
    goal = None
    for row in rows:
        content = row.get("content")
        if not isinstance(content, str):
            continue
        typed = row.get("type") == "USER_INPUT" and AGY_GOAL.match(content)
        if not typed and not (goal and row.get("type") == "PLANNER_RESPONSE"):
            continue
        if "content" in (row.get("truncated_fields") or ()):
            try:
                content = agy_full_row(row, path, row["line"])["content"]
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                if typed:
                    goal = {"text": None, "set_at": row.get("created_at"), "open": True}
                    continue
        if typed:
            found = AGY_REQUEST.match(content)
            line = found.group(1).strip() if found else ""
            if re.match(r"/goal\s+\S", line) and AGY_SLASH in found.group(2):
                goal = {"text": line[len("/goal"):].strip(), "set_at": row.get("created_at"), "open": True}
        elif any(end in content for end in AGY_ENDS):
            goal["open"] = False
    return goal


def goal_transcript(_agent_pid):
    """The transcript of the agy conversation that runs this command (ANTIGRAVITY_CONVERSATION_ID), else None."""
    cid = os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or ""
    if not re.fullmatch(r"[A-Za-z0-9-]+", cid):
        return None
    path = os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "brain", cid, AGY_TRANSCRIPT)
    return path if os.path.isfile(path) and not os.path.islink(path) else None
