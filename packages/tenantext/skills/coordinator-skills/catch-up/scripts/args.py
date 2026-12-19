#!/usr/bin/env python3
"""Read the /catch-up argument text, not a shell command. Leave model resolution to Herdr."""

import json
from pathlib import Path
import re
import sys


# The Claude plugin puts all skills side by side. The kit nests catch-up one level deeper.
skills = Path(__file__).resolve().parents[2]
if skills.name == "coordinator-skills":
    skills = skills.parent
sys.path.insert(0, str(skills / "herdr" / "scripts"))
import spawn  # noqa: E402


TIME = re.compile(r"-([0-9]{1,5})(h|hr|hrs|hour|hours|d|day|days)")
MAX_WINDOW_HOURS = 90 * 24
MODEL = re.compile(r"\w[\w.+/@-]*")
TICKET = re.compile(r"#?[1-9][0-9]*")
BRANCH = re.compile(r"\w[\w.#+/@-]*")


def plan(words, result):
    """Consume only a leading [runner] with MODEL LEVEL context-swarm clause."""
    if not words or words[0] == "full" or words[0].startswith("-") or TICKET.fullmatch(words[0]):
        return 0
    harness = words[0] in spawn.HARNESSES or re.fullmatch(r"claude[0-9]+", words[0])
    # A question may also contain "with". Only read a runner at the start of a plan.
    start = words.index("with") if "with" in words[:4] else None
    if not harness and start != 0:
        if start is None or words[start + 3:start + 4] != ["context-swarm"]:
            return 0

    if start != 0:
        if start == 3 and words[0].isalnum() and MODEL.fullmatch(words[1]) and words[2] in spawn.THINKING:
            # value_roles uses parse_inputs and handles the numbered Claude accounts.
            roles = spawn.value_roles("worker:" + ":".join(words[:3]))
            if roles:
                result["runner"] = {"account": None, **roles["worker"]}
        elif start == 2 and not harness and MODEL.fullmatch(words[0]) and words[1] in spawn.THINKING:
            # A table name can supply its own harness.
            result["runner"] = dict(harness=None, account=None, model=words[0], thinking=words[1])
        if not result["runner"]:
            result["unclear"].append(dict(part="runner", reading="run in the coordinator without a worker"))
            return None

    clause = words[start:start + 4]
    if (len(clause) != 4 or clause[3] != "context-swarm"
            or not MODEL.fullmatch(clause[1]) or clause[2] not in spawn.THINKING):
        result["unclear"].append(dict(part="scouts", reading="use the scout role model and level"))
        return None
    result["scouts"] = dict(model=clause[1], thinking=clause[2])
    return start + 4


def parse(text):
    result = dict(runner=None, scouts=None, windowHours=None, full=False, thread=None, question=None, unclear=[])
    text = text.strip()
    # A period after an argument ends the prefix. Slice the original text, not a list of
    # rejoined words: punctuation, quotes and whitespace in a question are data.
    head = re.split(r"\.(?=\s|$)", text, maxsplit=1)[0]
    tokens = list(re.finditer(r"\S+", head))
    words = [m[0] for m in tokens]
    start = plan(words, result)
    if start is None:
        return result

    scope = None
    for i in range(start, len(words)):
        word = words[i]
        rest = words[i + 1:]
        if word == "full" and not rest:
            result["full"] = True
            continue
        # After a scope, even "CI/CD full" is question text. Without a scope,
        # ask before treating a slash word as a branch unless a period separates it.
        slash_word = "/" in word and BRANCH.fullmatch(word)
        ends_with_full = scope is None and rest == ["full"] and head != text
        if word == "full" or (rest and slash_word and not ends_with_full):
            if slash_word and scope is None:
                result["unclear"].append(dict(part=word, reading="keep this word in the question"))
            result["question"] = text[tokens[i].start():]
            return result
        time = TIME.fullmatch(word)
        hours = int(time[1]) * (24 if time[2].startswith("d") else 1) if time else 0
        # The arguments end here, except for full or a conflicting time.
        last = rest in ([], ["full"]) or (len(rest) == 1 and TIME.fullmatch(rest[0]))
        if 0 < hours <= MAX_WINDOW_HOURS:
            key, value = "windowHours", hours
        elif word == "context-swarm" or (word.startswith(("-", "#")) and not TICKET.fullmatch(word)):
            result["unclear"].append(dict(part=word, reading="omit this argument"))
            continue
        # Only a marked ticket can precede free text without a period.
        elif (TICKET.fullmatch(word) or BRANCH.fullmatch(word)) and (last or word.startswith("#")):
            key, value = "thread", word
        else:
            result["question"] = text[tokens[i].start():]
            return result
        if scope is not None:
            result["unclear"].append(dict(part=word, reading=f"keep only {scope} as the scope"))
        else:
            scope = word
            result[key] = value
    result["question"] = text[len(head) + 1:].lstrip() or None
    thread = result["thread"]
    if thread and result["question"] and not thread.startswith("#") and "/" not in thread:
        # "e.g. this" and "main. What changed?" look the same: ask before a bare thread.
        result["unclear"].append(dict(part=thread, reading=f"thread {thread}, not the start of the question"))
    return result


if __name__ == "__main__":
    # Without an argument, read the owner's text from stdin.
    if len(sys.argv) > 1:
        text = " ".join(sys.argv[1:])
    else:
        text = "" if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()
    print(json.dumps(parse(text)))
