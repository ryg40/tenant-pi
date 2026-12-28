#!/usr/bin/env python3
"""Find the last typed owner message in one local transcript. Never print its text."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys


# The Claude plugin puts all skills side by side. The kit nests catch-up one level deeper (as scripts/args.py).
skills = Path(__file__).resolve().parents[2]
if skills.name == "coordinator-skills":
    skills = skills.parent
sys.path.insert(0, str(skills / "herdr" / "scripts"))
# The harnesses of this kit edition. The core edition reads no transcript of claude or agy.
from _common import EDITION_HARNESSES  # noqa: E402


# Claude Code marks a pasted text with these two lines. hc also pastes, so a message of an agent comes inside them.
PASTE = re.compile(r'<pasted_content id="([^"]*)">(.*?)</pasted_content id="\1">', re.S)
ASK = "What timeframe should I cover? For example: /catch-up -12h"


def text_parts(content):
    if isinstance(content, str):
        return content
    if not isinstance(content, list) or not all(
        isinstance(part, dict) and part.get("type") in ("text", "image") for part in content
    ):
        return ""
    return "\n".join(part["text"] for part in content if part["type"] == "text")


def owner_text(harness, row):
    # Match the Herdr owner filters, but exclude the role notices too. Claude
    # delivers a prompt typed during a turn as an attachment, not a user row.
    if any(row.get(key) for key in ("isMeta", "isSidechain", "isCompactSummary", "isVisibleInTranscriptOnly")):
        return ""
    kind = row.get("type")
    if harness == "agy":
        if kind != "USER_INPUT" or row.get("source") != "USER_EXPLICIT":
            return ""
        request = re.search(r"<USER_REQUEST>(.*)</USER_REQUEST>", row["content"], re.S)
        return request[1] if request else ""
    if harness == "claude":
        if kind == "attachment":
            item = row["attachment"]
            if (item.get("type") == "queued_command" and item.get("commandMode") == "prompt"
                    and (item.get("origin") or {}).get("kind") == "human" and item.get("humanTurn")):
                return text_parts(item["prompt"])
            return ""
        if (kind != "user" or "toolUseResult" in row or (row.get("origin") or {}).get("kind") != "human"
                or row.get("promptSource") not in (None, "typed", "queued")):
            return ""
    elif kind != "message":
        return ""
    message = row.get("message", {})
    return text_parts(message.get("content")) if message.get("role") == "user" else ""


def pasted_by_agents(text):
    """True when the text is only pasted blocks, and each block holds only messages of agents (`<hc ...>`)."""
    blocks = [block[2] for block in PASTE.finditer(text)]
    if not blocks or PASTE.sub("", text).strip():
        return False
    from owner_words import one_message  # one message can quote an opening tag
    from spawn import without_forwarded  # the rule of the kit for the start and the end of such a message
    return all(one_message(block) or block.strip() and not without_forwarded(block).strip() for block in blocks)


def typed(text):
    head = text.strip()
    # XML envelopes include <hc from=...>, task notices, skill expansions
    # and context injections. An owner's paste is the exception, but not a
    # paste of hc with only messages of agents.
    if head.startswith("<openviking-context>"):
        head = head.partition("</openviking-context>")[2].lstrip()
    if not head or (head.startswith("<") and not head.startswith("<pasted_content")) or pasted_by_agents(head):
        return False
    if head.startswith(("The user typed the catch-up command.", "[Herdr app Start]", "[Herdr app Role models]",
                        "## Relevant Wiki Knowledge", "\U0001f9e0 **LLM Wiki active.", "[Request interrupted by user",
                        "This session is being continued from a previous conversation")):
        return False
    if re.match(r"/(?:skill:|tenantext:)?catch-up(?:\s|$)|Request [0-9a-f]{32}\. ", head):
        return False
    return not re.match(r"(?:First )?read the file .+? It gives your role", head, re.I)


def window(harness, path):
    latest = None
    with path.open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not typed(owner_text(harness, row)):
                continue
            stamp = row["created_at" if harness == "agy" else "timestamp"]
            when = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            if when.tzinfo is None:
                raise ValueError("missing time zone")
            if latest is None or when >= latest[0]:
                latest = when.astimezone(timezone.utc), number
    return latest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("harness", choices=tuple(h for h in ("claude", "pi", "agy") if h in EDITION_HARNESSES))
    parser.add_argument("transcript", type=Path)
    args = parser.parse_args()
    try:
        result = window(args.harness, args.transcript)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
        # A broken record may hide a newer prompt. Do not use a partial window.
        result = None
    if result is None:
        print(ASK)
        return 1
    when, line = result
    print(when.isoformat().replace("+00:00", "Z"), args.harness, f"line {line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
