#!/usr/bin/env python3
"""The auto-approval of agy permission cards in one Herdr space, after one approval of the owner.

Usage: auto_approve.py on --owner-word "<the words of the owner>" [--space ID] [--backend herdr1|core]
       auto_approve.py off [--space ID] [--backend herdr1|core]
       auto_approve.py status
       auto_approve.py answer --pane <pane-id>

on      turns the auto-approval on for the space of the calling pane, or for --space. --owner-word carries the words
        of the owner that asked for it: an agent never turns it on by itself (SKILL.md, the sources of an owner
        word). The state file keeps the words, the time, the backend and the space. The state stays on, also across
        coordinator handoffs, until `off`.
off     turns it off for the space. It needs no owner word.
status  prints one JSON line for each space with a state file: backend, space, state, owner word, time, and the count
        of presses in the log.
answer  one check of a blocked pane, the same that `watch.py --blocked` makes (the herdr-watch extension of Pi calls
        it after ask.py ends with exit 4). When the pane runs agy, its space has the auto-approval on, and its screen
        is an agy permission card (contract.json, auto_approve.cards), it presses the key of option 1, "allow this
        call", and checks that the card is gone. In every other case it presses nothing and exits with 4.

The watcher presses only the key of option 1, at most two times for one card, and never another key: never option 2
(this conversation) or option 3 (a permanent rule in the settings of agy). Each press writes one JSON line to the log.
--space defaults to the space of the calling pane: the label herdr.space on herdr-core, the workspace on Herdr 1.
--backend defaults to the backend of the calling pane (contract.json, `backend`).
State: <state folder of the skill>/auto-approve/spaces/<backend>+<space>.json. Log: <...>/auto-approve/log.jsonl.
Exit codes: 0 done (answer: the card is gone, or the pane waits no more, so the wait goes on) | 2 usage error, a
            missing owner word, or the backend refusal; nothing was changed | 4 (answer) the pane waits on a question
            or an approval that the watcher does not answer; read the screen
"""
import datetime
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import (CONTRACT, CORE_APP_HARNESS, STATE_DIR, agent_info, core_get, core_harness,  # noqa: E402
                     core_screen, detect_backend, error_code, exit_codes, handoff_refusal, hc, herdr, herdr_app_pane,
                     refuse_handoff, require_backend, require_handoff_ready, screen_tail)

RULES = CONTRACT["auto_approve"]
EXIT = exit_codes("auto_approve")
KEY = RULES["key"]
MAX_PRESSES = RULES["max_presses"]
LINE = RULES["line_prefix"]
CARDS = RULES["cards"]
HINT = RULES["hint_line_prefix"]
BACKENDS = CONTRACT["backend"]["names"]
CHECK_SECONDS = 10  # after a press: how long the card may take to go
CHECK_POLL = 0.5
READ_SECONDS = 20  # the longest status, screen or key call
# The final checks before each key (the caller, the claim, the status and the card) run within FRESH_SECONDS, so the
# key acts on an authority of at most that age. A slower run is discarded and repeated, at most FRESH_TRIES times.
FRESH_SECONDS = 1.0
FRESH_TRIES = 3
REQUEST_CHARS = 120
SCREEN_LINES = 60
SPACE_ID = re.compile(r"[^\s\x00-\x1f\x7f]{1,256}")
RULE_LINE = re.compile(r"─{20,}")
OPTION = re.compile(r"(>| ) (\d)\. (.*)")


def usage(msg):
    print(f"error: {msg}", file=sys.stderr)
    print(__doc__, file=sys.stderr)
    sys.exit(EXIT["usage"])


def now_text():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# The state of each space and the log.
# ---------------------------------------------------------------------------
def folder():
    return os.path.join(STATE_DIR, "auto-approve")


def state_path(backend, space):
    return os.path.join(folder(), "spaces", f"{backend}+{re.sub(r'[^A-Za-z0-9_.-]', '_', space)}.json")


def log_path():
    return os.path.join(folder(), "log.jsonl")


def read_state(backend, space):
    """The state record of the space, or None. A record of another backend or space (a name clash) does not count."""
    try:
        with open(state_path(backend, space), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("backend") != backend or data.get("space") != space:
        return None
    return data


def is_on(backend, space):
    state = read_state(backend, space) if backend and space else None
    return bool(state and state.get("on") is True)


def write_state(backend, space, data):
    path = state_path(backend, space)
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def log_lines():
    try:
        with open(log_path(), encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        print(f"warning: cannot read the log {log_path()}: {exc}", file=sys.stderr)
        return []


# ---------------------------------------------------------------------------
# The card: the bottom block of the screen of agy, with the question, the numbered answers and the hint line.
# ---------------------------------------------------------------------------
def parse_card(text):
    """{"kind", "request", "screen", "card_lines"} when the screen ends with an agy permission card of a known kind,
    else None.

    "screen" is the screen from its top down to the hint line of the card: the card and the history of agy above it,
    without the footer below the hint, whose token counts, meters and reset times change while the card waits.
    "card_lines" is the count of lines of the card itself, from its header down to the hint line. same_card compares
    two reads.
    "request" requires at least one non-empty body line that does not start with "Reason:" and is not
    "Requesting permission for:". When the body contains "Requesting permission for:" with at least one row after it,
    "request" is all body rows after the last such marker joined with one space (truncated to REQUEST_CHARS); else it
    is the first such non-reason line.

    The match is strict. The last hint line of the screen starts with HINT and only the footer of agy follows it (no
    input box, no rule line). Above it: one blank line, the numbered answers, the question of the kind, the body, a
    rule line and the header of the kind. Answer 1 has the cursor and is the text option_1 of the kind; answers 2 and 3
    are the "always allow" answers (3 persists); answer 4 is the first "No". Each other answer has no cursor. A line
    between two answers that starts no answer continues the answer above it: agy wraps a long answer on a narrow pane.
    At least one line of the read is above the header, else same_card cannot tell the card from the next one.
    """
    if not isinstance(text, str):
        return None
    lines = [line.rstrip() for line in text.split("\n")]
    hints = [i for i, line in enumerate(lines) if line.strip().startswith(HINT)]
    if not hints:
        return None
    h = hints[-1]
    if any(RULE_LINE.fullmatch(line.strip()) or line.strip() == ">" or line.startswith("> ") for line in lines[h + 1:]):
        return None
    if h < 1 or lines[h - 1].strip():
        return None
    questions = {card["question"]: kind for kind, card in CARDS.items()}
    q = next((i for i in range(h - 2, -1, -1) if lines[i] in questions), None)
    if q is None:
        return None
    kind = questions[lines[q]]
    card = CARDS[kind]
    items = []
    for line in lines[q + 1:h - 1]:
        m = OPTION.fullmatch(line)
        if m:
            items.append([m.group(1), int(m.group(2)), m.group(3)])
        elif items and line.strip():
            items[-1][2] += " " + line.strip()  # a long answer that agy wrapped, from the left edge on a narrow pane
        else:
            return None
    if [n for _, n, _ in items] != list(range(1, card["options"] + 1)):
        return None
    if [mark for mark, _, _ in items] != [">"] + [" "] * (card["options"] - 1):
        return None
    texts = [t for _, _, t in items]
    if (texts[0] != card["option_1"] or not texts[1].startswith("Yes, and always allow")
            or "in this conversation" not in texts[1] or not texts[2].startswith("Yes, and always allow")
            or "(Persist to " not in texts[2] or not texts[3].startswith("No, ")):
        return None
    r = next((i for i in range(q - 1, -1, -1) if RULE_LINE.fullmatch(lines[i].strip())), None)
    if r is None or r < 2 or lines[r - 1].strip() != card["header"]:
        return None
    body = [line.strip() for line in lines[r + 1:q] if line.strip()]
    request = next(
        (line for line in body if not line.startswith("Reason:") and line != "Requesting permission for:"),
        None,
    )
    if request is None:
        return None
    marker = next(
        (i for i in range(len(body) - 2, -1, -1) if body[i] == "Requesting permission for:"),
        None,
    )
    if marker is not None:
        request = " ".join(body[marker + 1:])
    return {"kind": kind, "request": request[:REQUEST_CHARS], "screen": "\n".join(lines[:h + 1]),
            "card_lines": h - r + 2}


def same_card(card, other):
    """True when two parsed cards are one card. The kind and the request cannot tell two cards apart (each codemode
    card asks for codemode/codemode), so the history above the card must be equal too: a new call changes it.

    Each read is the last lines of the pane, so its top line moves when the footer below the hint grows or shrinks.
    The comparison is anchored at the hint: it takes only the lines that both reads hold, counted up from the hint.
    These lines must hold the whole card and at least one line above it, and be equal."""
    if not (card and other):
        return False
    mine, theirs = card["screen"].split("\n"), other["screen"].split("\n")
    common = min(len(mine), len(theirs))
    return common > max(card["card_lines"], other["card_lines"]) and mine[-common:] == theirs[-common:]


# ---------------------------------------------------------------------------
# The pane on each backend. The tests replace these three functions.
# ---------------------------------------------------------------------------
def pane_facts(backend, pane):
    """{"status", "kind", "harness", "space"} of a live pane, or None."""
    if backend == "core":
        state, terminal = core_get(pane)
        if state != "ok" or terminal.get("state") != "live":
            return None
        status = terminal.get("status") or {}
        return {"status": status.get("state"), "kind": status.get("kind"), "harness": core_harness(terminal),
                "space": (terminal.get("labels") or {}).get("herdr.space")}
    info = agent_info(pane, timeout=READ_SECONDS)
    if not info:
        return None
    agent = info.get("agent")
    return {"status": info.get("agent_status"), "kind": None, "harness": CORE_APP_HARNESS.get(agent, agent),
            "space": info.get("workspace_id")}


def pane_screen(backend, pane):
    if backend == "core":
        return core_screen(pane, SCREEN_LINES)
    return screen_tail(pane, SCREEN_LINES, timeout=READ_SECONDS)


def press_key(backend, pane):
    """Press the key of option 1 one time. Return (pressed, why). On herdr-core the press needs the blocked kind
    `permission` and the app of agy at the time of the key. Herdr 1 has no such guard. On both backends answer() reads
    the status and the card again directly before it calls this."""
    if backend == "core":
        code, data, raw = hc("keys", pane, KEY, "--if-blocked", "permission", "--if-app", "antigravity", "--json",
                             timeout=READ_SECONDS)
    else:
        code, data, raw = herdr("agent", "send-keys", pane, KEY, timeout=READ_SECONDS)
        if code == 0 and error_code(data):
            code = 1
    return code == 0, f"exit {code}: {raw[:200]}"


def card_stays(backend, pane, card, space=None):
    """True when the pane is blocked and its screen shows the same card as `card`. With `space`: also only in that
    space, with agy, and on herdr-core with the blocked kind permission, as at the approval."""
    facts = pane_facts(backend, pane)
    if facts is None or facts.get("status") != "blocked":
        return False
    if space is not None and (facts.get("space") != space or facts.get("harness") != "agy"
                              or (backend == "core" and facts.get("kind") != "permission")):
        return False
    return same_card(card, parse_card(pane_screen(backend, pane)))


def card_gone(backend, pane, card, sleep=time.sleep, clock=time.monotonic):
    """True when, within CHECK_SECONDS, the pane is gone, waits no more, or shows no card or another card. agy often
    shows the card of the next call at once: that card counts as a new one, and the next check answers it."""
    end = clock() + CHECK_SECONDS
    while True:
        if not card_stays(backend, pane, card):
            return True
        if clock() >= end:
            return False
        sleep(CHECK_POLL)


def write_log(log, entry):
    """Write one log line. Return "" or a note that the line could not be written (the key was pressed already)."""
    try:
        log.write(json.dumps(entry) + "\n")
        log.flush()
    except OSError as exc:
        return f" The log line of this press could not be written to {log_path()} ({exc})."
    return ""


def select_caller(ledger):
    """The backend selection of the caller, one time before the final checks: it walks the parents of the terminal
    (on macOS one ps call for each), so it has no short time limit. None for a ledger wait (`ledger`) that is not on
    herdr-core; another caller exits with the refusal, as before."""
    found = detect_backend() if ledger else require_backend("auto_approve", core=True)
    if ledger and found["backend"] != "core":
        return None
    return found


def caller_may_press(ledger, found):
    """The caller check of this helper before each key, the retry too, whatever a callback of the caller checks: a
    watcher that started before an update of this folder imports this file at its first card, and its old callback
    checks only its claim. `found` is the result of select_caller(). The calling terminal is read again, because the
    selection walks the parents of the terminal after it reads it, and the handoff check uses that fresh read. A
    ledger wait (`ledger`) gets False on a refusal, so its wait ends with exit 4; another caller exits with the
    refusal, as before."""
    live = None
    if found["backend"] == "core":
        state, live = core_get(found.get("terminal"), timeout=READ_SECONDS)
        if (state != "ok" or live.get("state") != "live"
                or live.get("created_ms") != (found.get("record") or {}).get("created_ms")):
            if not ledger:
                refuse_handoff(("err", "Cannot verify the handoff: the calling terminal cannot be read again or changed."
                                       " No key was sent."), "auto_approve")
            return False
        found = dict(found, record=live)
    refusal = handoff_refusal(found, remember=not ledger, live=live)
    if refusal and not ledger:
        refuse_handoff(refusal, "auto_approve")
    return refusal is None


def final_checks(may_act, backend, pane, card, space, clock=time.monotonic):
    """The checks directly before a key: "stays" (press now), "changed" (the status or the card changed), "refused" (the
    switch, the caller or the claim: may_act) or "slow". Each read can take up to READ_SECONDS, and the owner can
    turn the switch off, or the caller or its task can end, during a read. So a run that takes longer than FRESH_SECONDS is discarded and the checks run again, at most FRESH_TRIES
    times; then "slow", and no key goes out."""
    for _ in range(FRESH_TRIES):
        start = clock()
        if not may_act():
            return "refused"
        stays = card_stays(backend, pane, card, space)
        if clock() - start <= FRESH_SECONDS:
            return "stays" if stays else "changed"
    return "slow"


def answer(pane, backend, sleep=time.sleep, clock=time.monotonic, *, may_press=None):
    """One check of a blocked pane. Return (outcome, line).

    outcome "answered" (the card is gone) or "moved" (the pane waits no more): the wait goes on. "blocked": exit 4.
    line is one line to print, or None. With the auto-approval off, the line is None and no key is sent. A failed
    read of the pane facts gives "blocked" with no line, as the wait did before the auto-approval.
    """
    facts = pane_facts(backend, pane)
    if facts is None:
        return "blocked", None
    if facts.get("status") != "blocked":
        return "moved", None
    space = facts.get("space")
    if not is_on(backend, space):
        return "blocked", None
    if facts.get("harness") != "agy":
        return "blocked", f"{LINE} not answered: the pane runs {facts.get('harness') or 'no known harness'}, not agy."
    if backend == "core" and facts.get("kind") != "permission":
        return "blocked", f"{LINE} not answered: the pane waits on {facts.get('kind') or 'a question'}, not on a permission."
    card = parse_card(pane_screen(backend, pane))
    if card is None:
        return "blocked", f"{LINE} not answered: the screen is not an agy permission card."
    # watch.py can also call answer directly. Before each key this helper checks the caller, and a ledger wait
    # (may_press) also its claim: a refusal there gives "blocked" (exit 4 of the wait), never the exit 2 of a refused
    # command.
    ledger = may_press is not None
    found = select_caller(ledger)
    if found is None:
        return "blocked", None

    def may_act():
        # Every authority of the key, again in each timed run of final_checks: the switch of the space (off or
        # unreadable: no key), the caller (role, generation, handoff) and the claim of a ledger wait. card_stays then
        # checks the status, the space, the harness, the kind and the card.
        return is_on(backend, space) and caller_may_press(ledger, found) and (not ledger or may_press(space))

    if not may_act():  # a refused caller writes no log
        return "blocked", None
    try:
        os.makedirs(folder(), mode=0o700, exist_ok=True)
        log = open(log_path(), "a", encoding="utf-8")
    except OSError as exc:
        return "blocked", f"{LINE} not answered: cannot write the log {log_path()} ({exc}); no key was sent."
    note, sent = "", 0
    try:
        for _ in range(MAX_PRESSES):
            # After the first key the retry can fail: the line then says that the first key went out.
            nokey = "no key was sent" if not sent else "the first key went out, and no second key was sent"
            # Each key, the first too: the switch, the caller and the claim, then the card, then the key at once
            # (final_checks).
            # The log and the backend selection have no short time limit, so they come before these checks. The
            # herdr-core key checks only the kind of the card, not which card it is.
            final = final_checks(may_act, backend, pane, card, space, clock)
            if final == "refused":
                return "blocked", (f"{LINE} {nokey}: the switch, the caller or the claim refused the retry.{note}"
                                   if sent else None)
            if final == "slow":
                return "blocked", (f"{LINE} not answered: the checks before the key took longer than {FRESH_SECONDS} s "
                                   f"{FRESH_TRIES} times; {nokey}.{note}")
            if final == "changed":
                pressed, why = False, "the status or the card changed before the key"
            else:
                pressed, why = press_key(backend, pane)
            if not pressed:
                if not card_stays(backend, pane, card):
                    return "moved", f"{LINE} {nokey}: the pane left the card before the press ({why}).{note}"
                return "blocked", f"{LINE} not answered: the press of option 1 was refused ({why}); {nokey}.{note}"
            sent += 1
            note = write_log(log, {"time": now_text(), "backend": backend, "space": space, "pane": pane,
                                   "harness": "agy", "kind": card["kind"], "request": card["request"]}) or note
            if card_gone(backend, pane, card, sleep, clock):
                return "answered", (f"{LINE} answered the agy {card['kind']} card of the pane {pane} with option 1 "
                                    f"(allow this call): {card['request']}{note}")
        return "blocked", (f"{LINE} the card is still there after the second press of option 1; no other key was "
                           f"sent.{note}")
    finally:
        try:
            log.close()
        except OSError:
            pass  # a line that could not be written is named in the note


# ---------------------------------------------------------------------------
# The commands.
# ---------------------------------------------------------------------------
def parse(argv, valued):
    opts, i = {}, 0
    while i < len(argv):
        key = argv[i][2:].replace("-", "_") if argv[i].startswith("--") else None
        if key not in valued or i + 1 >= len(argv):
            usage(f"unknown or incomplete argument {argv[i]!r}")
        opts[key] = argv[i + 1]
        i += 2
    return opts


def caller_space():
    """(backend, space) of the calling pane, or (backend, None)."""
    found = require_backend("auto_approve", core=True)
    if found["backend"] == "core":
        app = herdr_app_pane(found)
        return "core", ((app or {}).get("labels") or {}).get("herdr.space")
    pane = os.environ.get("HERDR_PANE_ID")
    if os.environ.get("HERDR_ENV") != "1" or not pane:
        return "herdr1", None
    code, data, raw = herdr("pane", "get", pane, timeout=READ_SECONDS)
    if code != 0 or not isinstance(data, dict) or error_code(data):
        return "herdr1", None
    return "herdr1", ((data.get("result") or {}).get("pane") or {}).get("workspace_id")


def target(opts):
    backend, space = opts.get("backend"), opts.get("space")
    if backend is not None and backend not in BACKENDS:
        usage(f"--backend must be one of {', '.join(BACKENDS)}")
    if space is not None and not SPACE_ID.fullmatch(space):
        usage("--space must be a space ID: 1 to 256 characters, no whitespace and no control character")
    if space is None or backend is None:
        found, mine = caller_space()
        backend = backend or found
        space = space or mine
        if space is None:
            usage("this process is in no Herdr pane with a space; give --space (and --backend)")
    return backend, space


def do_on(opts):
    word = (opts.get("owner_word") or "").strip()
    if not word:
        usage("on needs --owner-word with the words of the owner that asked for the auto-approval")
    backend, space = target(opts)
    write_state(backend, space, {"on": True, "backend": backend, "space": space, "owner_word": word,
                                 "time": now_text()})
    print(f"{LINE} on for the space {space} ({backend}). The watcher answers each agy permission card of its panes "
          f"with option 1 (allow this call) until `auto_approve.py off`. State: {state_path(backend, space)}")


def do_off(opts):
    backend, space = target(opts)
    old = read_state(backend, space) or {}
    write_state(backend, space, {"on": False, "backend": backend, "space": space,
                                 "owner_word": old.get("owner_word"), "time": now_text()})
    print(f"{LINE} off for the space {space} ({backend}).")


def do_status(_opts):
    counts = {}
    for entry in log_lines():
        key = (entry.get("backend"), entry.get("space"))
        counts[key] = counts.get(key, 0) + 1
    seen = set()
    try:
        names = sorted(os.listdir(os.path.join(folder(), "spaces")))
    except OSError:
        names = []
    for name in names:
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(folder(), "spaces", name), encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        key = (data.get("backend"), data.get("space"))
        seen.add(key)
        print(json.dumps({"backend": key[0], "space": key[1], "state": "on" if data.get("on") is True else "off",
                          "owner_word": data.get("owner_word"), "time": data.get("time"),
                          "presses": counts.get(key, 0)}))
    for key, count in sorted(counts.items(), key=lambda kv: str(kv[0])):
        if key not in seen:
            print(json.dumps({"backend": key[0], "space": key[1], "state": "off", "owner_word": None, "time": None,
                              "presses": count}))
    print(json.dumps({"log": log_path(), "presses": sum(counts.values())}))


def do_answer(opts):
    pane = opts.get("pane")
    if not pane or pane.startswith("-"):
        usage("answer needs --pane <pane-id>")
    found = require_backend("auto_approve", core=True)
    require_handoff_ready(found, "auto_approve")
    outcome, line = answer(pane, found["backend"])
    if line:
        print(line)
    sys.exit(EXIT["blocked"] if outcome == "blocked" else EXIT["done"])


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        usage("give on, off, status or answer")
    command, rest = argv[0], argv[1:]
    commands = {"on": (do_on, ("owner_word", "space", "backend")), "off": (do_off, ("space", "backend")),
                "status": (do_status, ()), "answer": (do_answer, ("pane",))}
    if command not in commands:
        usage(f"unknown command {command!r}")
    run, valued = commands[command]
    if command in ("on", "off"):
        require_handoff_ready(require_backend("auto_approve", core=True), "auto_approve")
    run(parse(rest, valued))


if __name__ == "__main__":
    main()
