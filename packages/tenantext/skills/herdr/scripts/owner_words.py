"""The notes of typed texts for the duty book: a hook of a harness runs `duty.py word`, which calls record().

A note is a row of the kind word with `auto`: "this text came in at the prompt". It is no proof of who wrote it, so it can
hold text of an agent. It drops no text of the owner: in doubt, the whole input is the note. A text with no row leaves a
missed note without the text (missed()).
"""
import json
import os
import re
import select
import stat
import time
import uuid

from _common import (DUTY_KINDS, DUTY_NAME, DutyRefused, HandoffRefused, LedgerError, core_get, core_record, descends_from,
                     duty_add, duty_damage, duty_rows, duty_writer, handoff_recheck, ledger_dir, ledger_read, ledger_update,
                     private_dir, read_record, write_private)

WORD_CHARS = 4000  # the text of a note
INPUT_BYTES = 4 * 1024 * 1024
INPUT_SECONDS = 5  # a harness can leave the input pipe open after its text
LOCK_SECONDS = 30
SCHEDULE_SECONDS = 5  # the wait for the transcript row of a scheduled prompt
TAIL_BYTES = 1024 * 1024
AGY_TAIL_BYTES = 8 * 1024 * 1024  # a typed text can be far back when the end of a background command gives it again
# The openers that a harness or the kit puts before a notice, beside the forwarded <hc> messages (spawn.FORWARDED_TAG).
NOTICE_TAGS = ("task-notification|system-reminder|cross-session-message|teammate-message|agent-message"
               "|local-command-(?:stdout|stderr|caveat)|herdr-task-notification|herdr-task-ledger")
NOTICE = re.compile(rf"<(?:{NOTICE_TAGS})(?:\s[^<>]*)?>")
# Claude Code marks a pasted text with these two lines. hc also pastes, so a forwarded message comes inside them.
PASTE = re.compile(r'<pasted_content id="([^"]*)">(.*)</pasted_content id="\1">', re.DOTALL)


def one_message(text):
    """True when the whole text is one forwarded message or one notice. A second closing tag of its name makes it unclear:
    the owner can have typed between two messages. A further opening tag is text of the message."""
    from spawn import FORWARDED_TAG
    paste = PASTE.fullmatch(text.strip())
    text = (paste[2] if paste else text).strip()
    opener = FORWARDED_TAG.match(text) or NOTICE.match(text)
    if not opener:
        return False
    name = re.match(r"</?([a-z-]+)", opener.group())[1]
    return text.endswith(f"</{name}>") and len(re.findall(rf"</{name}[\s>]", text)) == 1


def answer_words(rows):
    """One text for each answered question of a dialog."""
    words = []
    for row in rows:
        given = {"Selected": row.get("selected"), "Answer": row.get("answer"), "Note": row.get("notes")}
        lines = [f"{label}: {', '.join(map(str, value)) if isinstance(value, list) else value}" for label, value in given.items() if value]
        if lines:
            words.append("\n".join([f"Question: {row.get('question')}", *lines]))
    return words


def scheduled(path, prompt, prompt_id):
    """True when the transcript of Claude Code shows this input as a prompt of the system. A text that the owner types
    during a turn has the ID of that turn, so the row must also hold this input."""
    end = time.monotonic() + SCHEDULE_SECONDS
    while path and prompt_id:
        try:
            with open(path, "rb") as f:
                f.seek(max(0, f.seek(0, os.SEEK_END) - TAIL_BYTES))
                lines = f.read().split(b"\n")
        except OSError:  # the first input of a session has no transcript yet
            lines = []
        for line in lines:
            try:
                row = json.loads(line) if prompt_id.encode() in line else {}
                if row.get("type") == "user" and row.get("promptId") == prompt_id and row["message"]["content"] == prompt:
                    return row.get("promptSource") == "system"
            except (ValueError, AttributeError, KeyError, TypeError):
                continue
        if time.monotonic() >= end:
            break
        time.sleep(0.2)
    return False


def read_input():
    """The JSON on standard input. It counts as whole when it parses, also before the end of file; a cut input is an error."""
    data, end = b"", time.monotonic() + INPUT_SECONDS
    while (left := end - time.monotonic()) > 0 and select.select([0], [], [], left)[0]:
        if not (chunk := os.read(0, 1 << 16)):
            break
        data += chunk
        if len(data) > INPUT_BYTES:
            raise DutyRefused("the input is too large")
        if chunk.rstrip().endswith(b"}"):
            try:
                return json.loads(data)
            except ValueError:
                pass  # a part of the input
    try:
        return json.loads(data)
    except ValueError:
        raise DutyRefused("the input is cut or no JSON") from None


def agy_input_steps(path, steps):
    """The step count of agy at the turn that the last typed text started. agy gives that text again when the end of a
    background command starts a turn, with a higher count. `steps`, a new input, when the transcript does not show it."""
    if type(steps) is not int or not os.path.isfile(path):  # the open of a pipe would wait
        return steps
    try:
        with open(path, "rb") as f:
            start = f.seek(max(0, f.seek(0, os.SEEK_END) - AGY_TAIL_BYTES))
            lines = f.read(AGY_TAIL_BYTES).split(b"\n")[1 if start else 0:]  # the first one can be a piece of a row
    except OSError:
        return steps
    typed = {}  # step: True for a typed text, False for another kind of step. An unclear row counts as not there.
    for line in lines:
        try:
            row = json.loads(line)
            step, source, kind = row["step_index"], row["source"], row["type"]
            if type(step) is not int or not isinstance(kind, str) or not kind:
                continue
            if source == "USER_EXPLICIT" and kind == "USER_INPUT":
                typed[step] = True
            # A hook of agy can add a USER_INPUT too, with the source SYSTEM_SDK.
            elif source == "SYSTEM_SDK" or source in ("MODEL", "SYSTEM") and kind != "USER_INPUT":
                typed[step] = False
        except (ValueError, KeyError, TypeError, RecursionError):
            continue
    if steps - 1 not in typed:  # the row of a new input can be missing or damaged
        return steps
    # A later input can be in the transcript already: this script outlives its hook.
    return max((step + 1 for step, is_typed in typed.items() if is_typed and step < steps), default=steps)


def hook_words(harness, data):
    """(texts, transcript, key of the input or None) of the input of a hook."""
    if harness == "pi":
        texts = answer_words(data["answers"]) if "answers" in data else [data["text"]]
        return [text for text in texts if not one_message(text)], data.get("transcript"), None
    if harness == "agy":
        # agy runs the hook before each model call: only the first call of a turn has a new input.
        conversation, steps = data["conversationId"], data.get("initialNumSteps")
        if data.get("rootConversationId", conversation) != conversation or data["invocationNum"] != 0:
            return [], None, None
        path, text = str(data.get("transcriptPath") or ""), data.get("lastUserInput") or ""
        if not os.path.exists(path):  # agy 1.6.1 can name this folder and write to the other one
            path = path.replace("/.gemini/antigravity/", "/.gemini/antigravity-cli/")
        if one_message(text):
            return [], path, None
        return [text], path, None if steps is None else f"agy:{conversation}:{agy_input_steps(path, steps)}"
    path, given = data.get("transcript_path"), data.get("tool_response")
    if data.get("agent_id"):
        return [], None, None
    if data["hook_event_name"] == "PostToolUse":
        if given.get("afkTimeoutMs"):  # the dialog ended without the owner
            return [], None, None
        notes = given.get("annotations") or {}
        return answer_words([{"question": question, "answer": answer, "notes": (notes.get(question) or {}).get("notes")}
                             for question, answer in (given.get("answers") or {}).items()]), path, None
    prompt = data["prompt"]
    return [] if one_message(prompt) or scheduled(path, prompt, data.get("prompt_id")) else [prompt], path, None


def own_terminal(terminal, parent):
    """(the live record of the coordinator terminal of this process, None), or (None, why it is not proven). Both None: a
    pane that writes no words, or a process outside the terminal that only inherits its variables."""
    state, live = core_get(terminal)
    if state != "ok" or live.get("state") != "live":
        return None, "the terminal cannot be read, or it is not live"
    if not descends_from(live.get("pid")):
        return None, "the hook ended before the script could prove its terminal" if os.getppid() != parent else None
    return (live if (core_record(live) or {}).get("role") == "coordinator" else None), None


def _input_time(given):
    """The time of the input, which orders the notes: `given` by the hook, because the script of an earlier input can start
    later. The clock of this script when it is missing, no number or in the future."""
    now = time.time()
    try:
        at = float(given)
    except (TypeError, ValueError):
        return now
    return at if 0 <= at <= now else now


def record(args):
    """Write each text of the input as a note. The word "go" on standard output lets the hook leave. It comes after the
    read: Node drops the rest of a large input when the hook ends."""
    at = _input_time(args.at)
    terminal = os.environ.get("HC_TERMINAL_ID") or ""
    mine, transcript = read_record(terminal) or {}, None
    coordinator, space = mine.get("role") == "coordinator", mine.get("workspace_id")
    try:
        live, problem = None, None
        if coordinator:
            private_dir(ledger_dir(space))
            if not os.access(private_dir(_missed_dir(space)), os.W_OK):  # said now, while the hook still listens
                raise DutyRefused("the folder of the ledger cannot be written")
            live, problem = own_terminal(terminal, args.parent)
        data = read_input() if live or problem else None
        try:
            os.write(1, b"go\n")
        except OSError:
            pass  # the hook left at its limit
        if not (live or problem):
            return
        texts, transcript, key = hook_words(args.hook, data)
        # A JSON input can hold half a surrogate pair.
        texts = [text for text in (text.encode("utf-8", "replace").decode() for text in texts) if text.strip()]
        if texts and problem:
            raise DutyRefused(problem)
        if texts:
            _write(live, space, texts, transcript, key, at)
    except Exception as exc:  # each class: a text of the owner never goes without a trace
        why = (exc.args[0][1] if isinstance(exc, HandoffRefused) else str(exc) if isinstance(exc, (DutyRefused, OSError))
               else f"unexpected input ({type(exc).__name__})")
        _miss(space, terminal, why, transcript, at)
        raise DutyRefused(why) from None


def _write(live, space, texts, transcript, key, at):
    found = {"backend": "core", "terminal": live["address"], "record": live}
    by = {"address": live["address"], "created_ms": live.get("created_ms")}

    def change(data):
        if refusal := handoff_recheck(found, space):
            raise HandoffRefused(refusal)
        for text in texts:
            short = text[:WORD_CHARS]
            if key and any(row.get("source") == key and row["text"] == short for row in duty_rows(data).values()):
                continue
            name = duty_add(data, None, "word", short, by, at, typed=True)
            row = data["duties"][name]
            row.update(auto=True, source=key)
            if len(text) > WORD_CHARS:
                row["cut"] = {"characters": len(text), "transcript": transcript}
    ledger_update(space, change, wait=LOCK_SECONDS)


# ---- Texts with no row ----

def _miss(space, terminal, why, transcript, at):
    """Leave a missed note. When that fails too, record() still ends with its line on standard error."""
    name = f"missed-{uuid.uuid4().hex[:10]}"
    try:
        write_private(os.path.join(private_dir(_missed_dir(space)), f"{name}.json"),
                      {"id": name, "at": at, "pane": terminal, "why": why[:500], "transcript": transcript})
    except (OSError, TypeError):
        pass


def _missed_dir(space):
    return os.path.join(ledger_dir(space), "missed-words")


def missed(space, names=None, opener=None):
    """The missed notes, oldest first. `names`: only these files of the folder."""
    notes = []
    try:
        names = os.listdir(_missed_dir(space)) if names is None else names
    except OSError:  # also LedgerError: no space
        names = []
    for name in names:
        try:
            with open(os.path.join(_missed_dir(space), name), encoding="utf-8", opener=opener) as f:
                note = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(note, dict) and f"{note.get('id')}.json" == name and type(note.get("at")) in (int, float):
            notes.append(note)
    return sorted(notes, key=lambda note: note["at"])


def drop_missed(space, name):
    """Remove the missed note `name`, one of missed(). The caller holds the ledger lock. Another call can be first."""
    try:
        os.unlink(os.path.join(_missed_dir(space), f"{name}.json"))
    except FileNotFoundError:
        pass
    except OSError as exc:
        raise LedgerError(f"cannot remove the missed note {name}: {exc}") from exc


# ---- When the newest text came in ----

def _whole_row(name, row):
    """True when a sound row is also as its writers make it: duty_add, _write and sort_word of duty.py. A note whose kind
    or `auto` is damaged must not pass for a row of another kind."""
    kind, auto = row.get("kind"), row.get("auto")
    return bool(DUTY_NAME.fullmatch(name) and kind in DUTY_KINDS and row.get("at") and isinstance(row.get("text"), str)
                and (auto is None or auto is True)
                and ("source" not in row or kind == "word" and auto)  # only _write sets it
                and (kind == "word" or not auto or isinstance(row.get("word"), str)))  # sort_word names the word


def _own_file(path, flags):
    """An opener for newest_typed: only a regular file of this user, no link, and no wait for the writer of a pipe. The
    check is on the file that is open, so nothing can take its place before the read."""
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK)
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
        os.close(fd)
        raise OSError(f"{path} is not a regular file of this user")
    return fd


def newest_typed(space, pane, created_ms):
    """When the newest text came in at the prompt of `space`, whose coordinator is `pane`: {"newest": seconds since 1970,
    "texts", "open", "missed": counts}. It never gives a text and writes nothing. In each doubt it raises: a book that is
    missing or damaged, or a pane for which record() writes nothing, does not say that no text came in."""
    if duty_writer({"address": pane, "created_ms": created_ms, "labels": {"herdr.space": space}}, space, _own_file):
        raise DutyRefused("the pane has no record as the coordinator of this space, so its typed texts are not noted")
    for folder in (ledger_dir(space), _missed_dir(space)):
        st = os.lstat(folder)
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or not os.access(folder, os.R_OK | os.W_OK | os.X_OK):
            raise DutyRefused(f"{folder} is no folder that this user can write, so a typed text can be missing")
    data = ledger_read(space, opener=_own_file)
    rows = duty_rows(data)
    if duty_damage(data) or not all(_whole_row(name, row) for name, row in rows.items()):
        raise DutyRefused("the duty book has a damaged row")
    words = [row for row in rows.values() if row["kind"] == "word"]
    names = {name for name in os.listdir(_missed_dir(space)) if name.endswith(".json")}  # each other file is no note
    notes = missed(space, names, _own_file)
    if names != {f"{note['id']}.json" for note in notes}:
        raise DutyRefused("a missed note cannot be read, or the notes changed during the reading")
    times = [row["at"] for row in (*words, *notes)]
    if not words or not all(0 < at < 1e11 for at in times):
        raise DutyRefused("a typed text has no time" if words else "the duty book holds no typed text at all")
    # A missed note that was removed leaves no other trace than the time of its folder.
    return {"newest": max(*times, os.stat(_missed_dir(space)).st_mtime), "texts": len(words),
            "open": sum(not row.get("closed") for row in words), "missed": len(notes)}
