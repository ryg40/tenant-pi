"""The claude harness (Claude Code) of the herdr skill.

The core edition of the kit leaves this file out (scripts/editions/core.txt): _common.EDITION_HARNESSES then has no
claude, so spawn.py refuses --harness claude and role_set.py offers no claude model label.
"""
import glob
import json
import os
import re

# The command that installs the account launchers claude1, claude2 and claude3 of spawn.py --account.
SLOT_INSTALL = "node packages/tenantext/claude-code/install-launcher.mjs --slots"
# Claude Code 2.1.353: the typed command row of /goal, and its arguments. ask.local_row checks the whole row.
CLAUDE_COMMAND = "<command-name>/goal</command-name>"
CLAUDE_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.S)
# The system row of a /goal clear.
CLAUDE_CLEARED = re.compile(r"\s*(?:<local-command-stdout>\s*)?Goal cleared\b")
GOAL_ROWS = ('"goal_status"', CLAUDE_COMMAND, "Goal cleared")  # the transcript rows that goal_carry.py gives to goal_of


def goal_of(rows, _path=None):
    """The last /goal of the rows of a Claude Code transcript: {"text", "set_at", "open"}, or None when the session set none.

    A typed `/goal <text>` writes a `goal_status` row with the text (the condition) at the time of the command. A later
    row of the same text while the goal is open (an evaluation, or the copy after a compaction) is no new start.
    `met: true`, a typed `/goal clear` or its system row "Goal cleared" ends it. Only a row that Claude Code wrote
    itself counts: a message that quotes such a row does not."""
    from ask import local_row
    goal = None
    for row in rows:
        if row.get("type") == "user":
            message = row.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            if (goal and isinstance(content, str) and content.startswith(CLAUDE_COMMAND) and local_row(row)
                    and CLAUDE_ARGS.search(content).group(1).strip() == "clear"):
                goal["open"] = False
            continue
        if (row.get("type") == "system" and row.get("subtype") == "local_command"
                and isinstance(row.get("content"), str) and CLAUDE_CLEARED.match(row["content"])):
            if goal:
                goal["open"] = False
            continue
        status = row.get("attachment") if row.get("type") == "attachment" else None
        if not isinstance(status, dict) or status.get("type") != "goal_status":
            continue
        text, met = status.get("condition"), status.get("met") is True
        if not isinstance(text, str) or not text.strip():
            if goal and met:
                goal["open"] = False
            continue
        if goal and goal["open"] and goal["text"] == text:
            goal["open"] = not met
        else:
            goal = {"text": text, "set_at": row.get("timestamp"), "open": not met}
    return goal


def goal_transcript(agent_pid):
    """The transcript of the Claude Code session of the agent process (its sessions/<pid>.json), else of
    CLAUDE_CODE_SESSION_ID. None when no single file matches."""
    state = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    roots = [os.environ.get("CLAUDE_CONFIG_DIR"), os.path.expanduser("~/.claude")]
    roots += sorted(glob.glob(os.path.join(glob.escape(state), "claude-accounts", "*")))
    roots = [root for root in roots if root and os.path.isdir(root)]
    sids = []
    for root in roots:
        try:
            with open(os.path.join(root, "sessions", f"{int(agent_pid)}.json"), encoding="utf-8") as f:
                sids.append(json.load(f).get("sessionId"))
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    sids.append(os.environ.get("CLAUDE_CODE_SESSION_ID"))
    for sid in sids:
        if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9-]+", sid):
            continue
        hits = {os.path.realpath(p) for root in roots for p in glob.glob(os.path.join(glob.escape(root), "projects", "*", sid + ".jsonl"))}
        if len(hits) == 1:
            return hits.pop()
    return None
