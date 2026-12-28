#!/usr/bin/env python3
"""Collect the words of the user from the local agent sessions, and leave out the text of agents and programs.

Reads the session files of each harness of this kit edition through the readers of the kit: the file finders of
skill-doctor, the filter of typed prompts of catch-up, and the redaction of bash-to-skills. Writes one file,
words.jsonl in a new private folder: one JSON object for each text, oldest first. `kind` says how the user gave it:

  typed               a text typed at the prompt
  command             the words typed after a slash command
  dialog-own          own words in a question dialog: an answer or a note, without the labels of the agent
  dialog-choice       another choice; with "against": true the agent had recommended a different one
  dialog-recommended  the recommended choice; the weakest sign

Left out: forwarded <hc> messages, notices, hook and role text, summaries, subagent sessions, pasted blocks, a dialog
that timed out, and a whole dialog with a sign that an agent answered it. Beside a message, notice or block, only the
words before the first one and after the last one stay ("pasted": true for a block). What has no clear writer is left out
and counted apart.
No session marks a key press of another program, so an agent that types into a pane looks like the user.

Read-only on the session files. No network. Exit code: 0 done, 1 error, 2 usage or a kit reader is missing, 3 no word in
the window. Python 3.11+, stdlib only.
"""
import sys

# Before the imports: a read-only run leaves no __pycache__ beside the readers.
sys.dont_write_bytecode = True

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
from itertools import pairwise
import json
import os
from pathlib import Path
import re
import tempfile

SKILLS = Path(__file__).resolve().parents[2]
try:
    for reader in ("skill-doctor", "bash-to-skills", "catch-up"):
        sys.path.insert(0, str(SKILLS / reader / "scripts"))
    import analyze
    import collect_sessions
    import window
    from owner_words import NOTICE_TAGS  # window finds the folder of the herdr skill
except ImportError as error:
    print(f"error: a reader of the kit is missing ({error}). Install the skills skill-doctor, bash-to-skills, catch-up "
          "and herdr of the kit beside this skill.", file=sys.stderr)
    sys.exit(2)

HARNESSES = window.EDITION_HARNESSES
RECOMMENDED = "(Recommended)"
# The envelopes of text that the user did not type: the notices that the herdr skill lists, and these. The opener of a
# skill that Pi expands has a location, so a `<skill>` that the user types is text.
ENVELOPE = re.compile(rf"""<(/?)(hc|pasted_content|openviking-context|{NOTICE_TAGS}
                      |(?<=/)skill|skill(?=\ name="[^"]*"\ location="))(?:\s[^<>]*)?>""", re.X)
COMMAND = re.compile(r"<command-(?:message|name)>")
# Pi expands a skill or a prompt of the kit in place. The words of the user come after it.
SKILL = re.compile(r'\s*(?:<openviking-context>.*?</openviking-context>\s*)?<skill name="([^"]*)" location="[^<>]*>'
                   r'.*?</skill>', re.S)
REQUEST = re.compile(r".*^User request data \(Pi normalizes argument quoting\):$", re.S | re.M)
# An agent that watches a space for the user names itself at the start of a clause. The same words inside a clause are
# unclear, and "before an agent answers" is a condition of the user. A forwarded message means that an agent wrote.
SAID = (r"(?:not typed by the (?:owner|user)\b|the (?:owner|user) (?:did not type|has not answered)\b"
        r"|an agent\b.{0,40}\bdid not type\b|on behalf of the (?:owner|user)\b"
        r"|answered (?:\w+ )?by (?:an?|the|another|your) (?:[\w-]+ ){0,2}"
        r"(?:agent|coordinator|watcher|worker|assistant)\b"
        r"|(?:chosen|selected|picked|typed|written|sent|submitted) by an(?:other)? agent\b"
        r"|(?<!before )(?<!if )(?<!when )(?<!unless )(?<!until )"
        r"an(?:other)? agent (?:answers|answered|chose|chooses|selected|picked|typed)\b)")
AGENT_ANSWER = re.compile(rf"<hc[\s>]|(?:^|[.,;:(\n])[ \t]*{SAID}", re.I | re.S)
UNCLEAR_ANSWER = re.compile(rf"\b{SAID}", re.I | re.S)
AGY_ANSWER = re.compile(r"^A(\d+): ", re.M)
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
SESSION_ID = re.compile(rf"(?<=[/_]){UUID}(?=\.jsonl$)|(?<=/brain/){UUID}(?=/)")
LEFT_OUT = "texts of agents or programs left out"
UNCLEAR = "texts with an unclear writer left out, whole or in part"


def own_text(text):
    """(the words before the first envelope and after the last one, whether one was a paste, whether words with no clear
    writer were left out).

    A message can quote each tag, so all between the first tag and the last one goes. A kind that begins with an end tag
    or ends with an opener has lost its other tag: then the words on that side go too."""
    if not (tags := list(ENVELOPE.finditer(text))):
        return text.strip(), False, False
    before, after = text[:tags[0].start()], text[tags[-1].end():]
    unclear = [text[tag.end():following.start()] for tag, following in pairwise(tags) if tag[1]]
    if "/" in {tag[2]: tag[1] for tag in reversed(tags)}.values():
        unclear.append(before)
        before = ""
    if "" in {tag[2]: tag[1] for tag in tags}.values():
        unclear.append(after)
        after = ""
    return (f"{before}\n{after}".strip(), any(tag[2] == "pasted_content" for tag in tags),
            any(part.strip() for part in unclear))


def from_program(row):
    """True for a row that its harness marks as a notice, a summary, a subagent or a prompt of a program."""
    return (any(row.get(key) for key in ("isMeta", "isSidechain", "isCompactSummary", "isVisibleInTranscriptOnly"))
            or (row.get("origin") or {}).get("kind") not in (None, "human")
            or row.get("promptSource") not in (None, "typed", "queued"))


def inside_tag(content, name):
    inner, end, rest = content.partition(f"<{name}>")[2].rpartition(f"</{name}>")
    return inner if end else rest


def prompt_words(harness, row):
    """The (kind, text, extra) of one prompt row, or None. A row with only text of others gives an empty text."""
    raw = window.owner_text(harness, row)
    # A command of Claude Code has no origin, so owner_text() does not give it.
    content = (row.get("message") or {}).get("content") if harness == "claude" and row.get("type") == "user" else None
    skill = SKILL.match(raw) if harness == "pi" else None
    command = skill[1] if skill else None
    whole = raw or (content if isinstance(content, str) else "")
    text, pasted, unclear = own_text(whole[skill.end():] if skill else whole)
    if harness == "claude" and COMMAND.match(text):
        command, text = inside_tag(text, "command-name").strip(), inside_tag(text, "command-args").strip()
    elif not raw.strip():  # Claude Code names no writer
        return ("typed", "", {"unclear": unclear}) if text or unclear else None
    elif request := REQUEST.match(text) if harness == "pi" and not skill else None:
        command, text = "", text[request.end():].strip()
    if command is not None and not text and not unclear:
        return None  # a command with no words of the user
    return ("typed" if command is None else "command", text if window.typed(text) else "",
            {"command": command, "pasted": pasted, "unclear": unclear})


def split_answer(answer, labels, multi):
    """(the labels in `answer`, the own words beside them). Only a question with several choices joins labels."""
    if isinstance(answer, list):
        answer = [str(part) for part in answer]
        return [part for part in answer if part in labels], ", ".join(part for part in answer if part not in labels)
    picked, rest = [], str(answer or "").strip()
    if rest in labels:
        return [rest], ""
    while multi and rest:
        for label in sorted(filter(None, labels), key=len, reverse=True):
            if rest == label or rest.startswith(f"{label}, ") or rest.endswith(f", {label}"):
                picked.append(label)
                rest = rest[len(label) + 2:] if rest.startswith(label) else rest[:-len(label) - 2]
                break
        else:
            break
    return picked, rest


def agent_dialog(*texts):
    """The one empty row of a dialog that an agent answered, or perhaps answered. An empty list for one of the user."""
    for sign, unclear in ((AGENT_ANSWER, False), (UNCLEAR_ANSWER, True)):
        if any(sign.search(str(text or "")) for text in texts):
            return [("dialog-own", "", {"unclear": unclear})]
    return []


def dialog_words(answers):
    """The (kind, text, extra) of each part of one dialog. An answer is (question, picked labels, own words, note, all
    labels). One sign of an agent in the own words counts for the whole dialog: one writer sends all its answers."""
    if found := agent_dialog(*(text for _, _, own, note, _ in answers for text in (own, note))):
        return found
    for question, picked, own, note, labels in answers:
        question = str(question or "")
        if picked:
            recommended = any(RECOMMENDED in label for label in picked)
            against = not recommended and any(RECOMMENDED in label for label in labels)
            found.append(("dialog-recommended" if recommended else "dialog-choice", ", ".join(picked),
                          {"question": question, "against": against}))
        for text in (own, note):
            if text := str(text or "").strip():
                text, pasted, unclear = own_text(text)
                found.append(("dialog-own", text, {"question": question, "pasted": pasted, "unclear": unclear}))
    return found


def option_labels(question):
    """The labels of a question as the agent asked it. An option is an object, in agy a text."""
    options = question.get("options") if isinstance(question, dict) else None
    return [str(option.get("label") if isinstance(option, dict) else option) for option in options or []]


def dialog_rows(harness, row, asked):
    """The words of one tool result. `asked` holds the open questions, for a result that does not repeat the options."""
    if harness == "claude":
        result = row.get("toolUseResult")
        if (not isinstance(result, dict) or not isinstance(result.get("answers"), dict)
                or not isinstance(result.get("questions"), list) or result.get("afkTimeoutMs")):
            return []
        notes, answers = result.get("annotations") or {}, []
        for q in result["questions"]:
            name, labels = q.get("question"), option_labels(q)
            answers.append((name, *split_answer(result["answers"].get(name), labels, q.get("multiSelect")),
                            (notes.get(name) or {}).get("notes"), labels))
        return dialog_words(answers)
    if harness == "pi":
        message = row.get("message") or {}
        content = message.get("content")
        for call in content if message.get("role") == "assistant" and isinstance(content, list) else []:
            if isinstance(call, dict) and call.get("name") == "ask_user_question":
                questions = (call.get("arguments") or {}).get("questions")
                asked[call.get("id")] = questions if isinstance(questions, list) else []
        details = message.get("details")
        if (message.get("role") != "toolResult" or message.get("toolName") != "ask_user_question"
                or not isinstance(details, dict) or details.get("cancelled")):
            return []
        labels = {str(q.get("question")): option_labels(q) for q in asked.pop(message.get("toolCallId"), [])
                  if isinstance(q, dict)}
        answers = [("(the whole dialog)", [], "", details.get("globalNote"), [])]
        for item in details.get("answers") or []:
            picked, answer = [str(label) for label in item.get("selected") or []], item.get("answer")
            if item.get("kind") == "option":
                picked, answer = [str(answer)], ""
            answers.append((item.get("question"), picked, "" if answer in picked else answer, item.get("notes"),
                            labels.get(str(item.get("question")), [])))
        return dialog_words(answers)
    for call in row.get("tool_calls") or []:
        if isinstance(call, dict) and call.get("name") == "ask_question":
            questions = (call.get("args") or {}).get("questions")
            asked["open"] = questions if isinstance(questions, list) else []
    content = row.get("content")
    if (not asked.get("open") or row.get("type") != "GENERIC" or not isinstance(content, str)
            or row.get("status") == "RUNNING"):
        return []
    questions = asked.pop("open")
    if found := agent_dialog(content):
        return found
    pieces, answers = AGY_ANSWER.split(content)[1:], []
    for number, answer in zip(pieces[::2], pieces[1::2]):
        for q in questions[int(number) - 1:int(number)] if int(number) > 0 else []:
            labels = option_labels(q)
            answers.append((q.get("question"), *split_answer(answer, labels, q.get("is_multi_select")), "", labels))
    return dialog_words(answers)


def shown_path(path, cwd, scrub):
    """The path of a session file without a credential-shaped part. The ID that the harness gave the session stays."""
    folder, name = str(path.parent), path.name
    # Claude Code and Pi name the folder after the working folder, with other signs: no rule knows a secret there.
    if path.parent.name.startswith("-") and scrub(cwd) != cwd:
        folder = str(path.parent.parent / "<redacted>")
    found = SESSION_ID.search(whole := f"{folder}/{name}")
    if not found:
        return scrub(whole)
    return scrub(whole[:found.start()]) + found[0] + scrub(whole[found.end():])


def session_words(harness, path, since, until, count, scrub):
    """The words of one session in the window, each with the clean title of the session. None: no row in the window."""
    words, title, cwd, inside, asked = [], "", "", False, {}
    with path.open(encoding="utf-8", errors="replace") as stream:
        for number, line in enumerate(stream, 1):
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    continue
                name = row.get("aiTitle") or (row.get("name") if row.get("type") == "session_info" else "")
                title = name if name and isinstance(name, str) else title
                cwd = cwd or (row["cwd"] if isinstance(row.get("cwd"), str) else "")
                stamp = row.get("created_at" if harness == "agy" else "timestamp")
                if not isinstance(stamp, str):
                    continue
                when = datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone()
                dialogs = dialog_rows(harness, row, asked)  # a question can be older than the window of its answer
                if not since <= when < until:
                    continue
                inside = True
                if from_program(row):
                    continue
                found = [prompt_words(harness, row), *dialogs]
            except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
                count["rows not read"] += 1
                continue
            for kind, text, extra in filter(None, found):
                unclear = extra.pop("unclear", False)
                count[UNCLEAR] += unclear
                if not text:
                    count[LEFT_OUT] += not unclear
                    continue
                words.append({"at": when.isoformat(timespec="seconds"), "harness": harness, "kind": kind, "text": text,
                              **{key: value for key, value in extra.items() if value}, "line": number})
    # Clean before the cut: a part of a secret has no shape that the redaction knows.
    title = scrub(title or next((word["text"] for word in words if word["kind"] in ("typed", "command")), "no title"))
    project, file = Path(scrub(cwd)).name, shown_path(path, cwd, scrub)
    count["sessions with a redacted path"] += bool(words) and file != str(path)
    for word in words:
        word.update(session=title.strip().split("\n")[0][:100], project=project, file=file)
    return words if inside else None


def session_files(harnesses, since, home):
    """Each session file that changed in the window, one time also when folders are links to each other."""
    files = []
    if "claude" in harnesses:
        state = os.environ.get("XDG_STATE_HOME") or home / ".local/state"
        # claude-accounts.mjs joins the path in Node, which takes out ".." before the file system sees it.
        accounts = Path(os.path.normpath(os.path.join(state, "claude-accounts")))
        homes = [Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude"), home / ".claude",
                 *sorted(accounts.glob("*"))]
        files += [("claude", path) for folder in homes
                  for _, path in collect_sessions.find_claude_session_files(folder, since, False)]
    if "pi" in harnesses:
        files += [("pi", path) for folder in analyze.pi_homes(os.environ, home)
                  for _, path in collect_sessions.find_pi_session_files(folder, since)]
    if "agy" in harnesses:
        files += [("agy", path) for _, path in
                  collect_sessions.find_agy_session_files(home / ".gemini" / "antigravity-cli", since)]
    return sorted({path.resolve(): harness for harness, path in files}.items())


def day(text):
    return datetime.strptime(text, "%Y-%m-%d")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0], epilog="Days start at midnight, local time.")
    parser.add_argument("--days", type=analyze.positive, default=7, help="the last N days (default 7)")
    parser.add_argument("--since", type=day, metavar="YYYY-MM-DD", help="first day, in place of --days")
    parser.add_argument("--until", type=day, metavar="YYYY-MM-DD", help="last day, included (default: now)")
    parser.add_argument("--harness", choices=HARNESSES, action="append", help="only this harness (repeatable)")
    args = parser.parse_args()
    scrub = analyze.Scrubber()
    try:
        # A day of a time change has 23 or 25 hours: count the days first, then find each midnight.
        until = args.until + timedelta(days=1) if args.until else datetime.now(timezone.utc)
        since = (args.since or until - timedelta(days=args.days)).astimezone()
        until = until.astimezone()
    except (OverflowError, ValueError, OSError):
        parser.error("the window is outside the dates that Python can hold")
    if since >= until:
        parser.error("the window is empty: --since is after --until")
    harnesses = list(dict.fromkeys(args.harness or HARNESSES))
    count, read, given, words, seen = Counter(), Counter(), Counter(), [], set()
    try:
        for path, harness in session_files(harnesses, since, Path.home()):
            found = session_words(harness, path, since, until, count, scrub)
            if found is None:
                continue
            read[harness] += 1
            # A resumed or copied session holds the rows of the first one again.
            fresh = [word for word in found
                     if (key := (word["at"], word["kind"], word.get("question"), word["text"])) not in seen
                     and not seen.add(key)]
            given[harness] += bool(fresh)
            for word in fresh:
                for name in ("text", "question", "command"):
                    if name in word:
                        word[name] = scrub(word[name])
            words += fresh
        if not words:
            print(f"error: no word of the user in {sum(read.values())} sessions of the window. Texts left out: "
                  f"{count[LEFT_OUT]}, with an unclear writer: {count[UNCLEAR]}", file=sys.stderr)
            return 3
        words.sort(key=lambda word: datetime.fromisoformat(word["at"]))
        out = Path(tempfile.mkdtemp(prefix="workflow-from-chats-")) / "words.jsonl"
        descriptor = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        # A JSON string can hold half a character pair, which UTF-8 cannot.
        with open(descriptor, "w", encoding="utf-8", errors="replace") as stream:
            stream.writelines(json.dumps(word, ensure_ascii=False) + "\n" for word in words)
    except OSError as error:  # its text names a file
        print(f"error: {scrub(str(error))}", file=sys.stderr)
        return 1
    print(f"words: {out}")
    for harness in harnesses:
        print(f"{harness}: {read[harness]} sessions in the window, {given[harness]} with words of the user")
    for kind, number in Counter(word["kind"] for word in words).most_common():
        print(f"{kind}: {number}")
    for name, number in sorted((+count).items()):
        print(f"{name}: {number}")
    print(f"redactions: {scrub.count}")
    print(f"lines left out, also of titles and paths: {scrub.lines}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
