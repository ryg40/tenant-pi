#!/usr/bin/env python3
"""Launch agents in empty role-tab terminals of a Herdr space and stage the handoff of a full coordinator.

Usage: herdr-role-set --set '<json>' [--dry-run]
       herdr-role-set --models
       herdr-role-set --active <family> <account>
       herdr-role-set --coordinator <space> <tab> [--dry-run]
       herdr-role-set --coordinator-tokens

Runs on the computer of the space with no HC_TERMINAL_ID, no HERDR_ENV and no init.py record.
Takes the space only from --set JSON. --models prints the Copilot models of the live Pi listing and the model table
of the owner (`table`: its rows, and the row that each fixed label follows), read-only: no pane, no file, no hc call.
`table.set_active` signals support for --active. Only the owner picks the active account in the Role models panel.
--active saves that choice and prints the updated table without a Copilot listing, an hc call or a pane.
A role label can be a table label `table/<harness>/<name>`; a fixed label whose exact model at its level is in one row
follows that row. Each launch of such a choice takes the active account of the row, and its texts name the row. A
text in which the readers of the new coordinator do not read that name back as the row is not given (SPAWN.md, "Role
set launch"). --coordinator-tokens prints the coordinator token count
(or null) of every local space with live terminals in one read-only JSON line. --coordinator makes
<tab> the coordinator tab of <space>:
its newest agent terminal gets the coordinator label and record, and each other coordinator of the space
loses them (see SPAWN.md, "Role set launch"). Prints single-line JSON on stdout; real-run skip
reasons go to stderr as one plain line per skipped target. The final line of a real --set run, `ok` true or
false, has `times`: whole milliseconds of each step that ran (`total`, `discover`, `plan`, `launch`, and for a
handoff `context`, `get`, `stage`), with the coordinator status read before the stage. That line and the dry run have
`handoff_command`: the command text for a live coordinator and a coordinator choice, whatever the token count, or null
(answer_handoff_command). The handoff command goes
into the chat input of the coordinator with no Enter (stage_text, with `hc type`): the owner adds text and submits
it. The handoff line has `action` "handoff_staged" and counts in `done`; a stage by the viewer method of a core
without `hc type` adds `method` "viewer" and a `detail`.

A real --set run that stages no handoff for a live coordinator sends it one line with the task-role choices (the role
models notice) when the coordinator is at its prompt, unless the record `notice-last.json` shows an equal send to the
same coordinator session and no newer role models line in its transcript gives another choice (choice_key: two rows
differ, and a fixed account and a name that follows the active account differ, also with the same launch today). The
notice line has `action` "role_models"; `times` has `notice`. A run that sends nothing because of an equal send prints
that line with `skipped` "already_sent" and `outcome`, the outcome of that send (notice_outcome). A dry run has
`role_models` and
`role_models_text`, `table_roles` (the launch now of each table choice) and `start_refusal` (the text of a choice that
Start cannot carry, or null). A real run with such a choice launches nothing (exit 1, `done` 0). In the full edition,
agy_skip controls agy task and coordinator launches separately per space. Each enabled launch gets the same
skip-permissions and session-only trustedWorkspaces arguments as spawn.py and sets agy_skip to true in both
dry-run and real-run launch JSON. A staged handoff uses the coordinator setting when spawn.py starts the successor.

Delivery is best effort by the owner's decision: pre-send checks lower the risk of acting on
an occupied or changed terminal, but are not proof, and herdr-core performs no shell-prompt or
session-identity check at delivery time. Only the stage gives herdr-core the status word, the app and the working
child records of its last read as conditions of `hc type` (stage_conditions).

Exit codes (see contract.json, entry role_set):
  0  dry run printed, empty or unknown space, or all actions finished
  1  an action, herdr-core call, or internal error failed, or a choice of the run that Start cannot carry (the model
     table refuses its launch, or no text reads back as it)
  2  bad input (unknown label, unknown version, missing/invalid space, a table label that cannot start,
     or a refused --active change)
"""
import contextlib
import io
import json
import os
import re
import select
import shlex
import stat
import struct
import subprocess
import sys
import tempfile
import time
import traceback
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import _common  # noqa: E402
from _common import (CLOCK_SLACK, CORE_APP_HARNESS, EDITION_HARNESSES, PI_AGENTS, ROLES, core_coordinator_record,  # noqa: E402
                     core_error_kind, core_info, core_local, core_project, core_record, core_role,
                     core_role_tab, exit_codes, hc, is_input_rule, is_retired, make_name, move_coordinator_links, panel_in,
                     panel_open, read_record, remove_record, skill_json, write_record)
import ask  # noqa: E402
import handoff  # noqa: E402
import model_table  # noqa: E402
import spawn  # noqa: E402
from init import name_role  # noqa: E402
from role_models_text import COPY_NOTICE_PREFIX, EXTRA_SLOTS, REVIEWER_SLOTS, START_NOTICE_PREFIX  # noqa: E402

VERSION = 1
EXIT = exit_codes("role_set")
HANDOFF_TOKEN_LIMIT = 200_000
# The harnesses of a live coordinator that take the handoff slash command (handoff_command).
HANDOFF_HARNESSES = tuple(h for h in ("claude", *PI_AGENTS, "agy") if h in PI_AGENTS or h in EDITION_HARNESSES)


def foreign_agent(agent):
    """True when `agent` (a harness of terminal_agent, or its app name) is claude or agy and this kit edition lacks it
    (_common.EDITION_HARNESSES). Such a pane is left alone: the core selects no such coordinator, reads no transcript
    of it, sends it no notice and changes none of its labels or records. The full edition has none."""
    agent = CORE_APP_HARNESS.get(agent, agent)
    return agent in ("claude", "agy") and agent not in EDITION_HARNESSES
PREVIEW_MAX = 120
RUN_LIMIT_SECONDS = 600
# The tab menu of the app waits 30 s for --coordinator (herdr-app mods-local/_lib/role-set-runner.js,
# COORDINATOR_TIMEOUT_MS). The link move ends by this many seconds after the start, so the JSON line comes in time.
COORDINATOR_REPLY_SECONDS = 25
COORDINATOR_TOKENS_LIMIT_SECONDS = 20
# The child record of the chat extension of the Herdr app that names the live Pi session (coordinator_display_tokens).
PI_LIVE_RECORD = "desktop-chat"
PI_SESSION_ID = re.compile(r"\A[A-Za-z0-9-]+\Z")
PI_HEADER_MAX = 64 * 1024
SEND_LIMIT_SECONDS = 90
# Claude Code reports `working` with "<count text> still running" (for example "1 shell still running")
# after a completed turn while it waits for background tasks; in a turn the message is the tool detail.
AWAITED_SUFFIX = " still running"
# An agy pane gets the first message of spawn.py (the role prompt file) after the other actions of the run. The
# startups can overlap, so one shared wait covers them all; the run does not wait for the turn.
AGY_READY_SECONDS = 90
AGY_POLL_SECONDS = 1
# The role models notice send runs in a background terminal of herdr-core (this script in a hidden mode) that writes
# its outcome to a result file.
SEND_HANDOFF_FLAG = "--send-handoff"
# The stage of the handoff command: `hc connect` (the API over stdin and stdout) in framed mode. A frame is
# [channel u32 LE][kind u8][length u32 LE][payload] (wire.rs of herdr-core); channel 0 carries JSON-RPC.
STAGE_LIMIT_SECONDS = 15
STAGE_HELLO = b'{"jsonrpc":"2.0","id":0,"method":"hello","params":{"framed":true}}\n'
STAGE_HELLO_MAX = 64 * 1024
# After the typing, the stage reads the screen until the command shows in the input, at most this long.
STAGE_ECHO_SECONDS = 5
STAGE_POLL_SECONDS = 0.1
# The input box of Claude Code, Pi and agy is the lines between the last two rules of `─`; a screen with fewer than two
# rules has no input box. A rule has at least INPUT_RULE_MIN `─` characters (_common.py). The Pi editor writes
# `↑ <n> more` or `↓ <n> more` into a rule when rows of the input are out of view (editor.ts, createScrollBorder).
STAGE_SCROLL_MARK = re.compile(r"[↑↓] \d+ more")
CLAUDE_HANDOFF_PREFIX = "/tenantext:handoff_coordinator"
PLAIN_HANDOFF_PREFIX = "/handoff_coordinator"
FRAME_HEADER = struct.Struct("<IBI")
FRAME_DATA = 0
FRAME_CLOSE = 2
FRAME_MAX = 16 << 20
# The stage types with `hc --json type` (feature type_draft of herdr-core): one line with no Enter,
# held by the core as a draft until a person presses Enter or `hc type --release` ends the hold. The refusals of
# `hc type` before the core queues a byte, by error.kind with their exit code (docs/commands.md of herdr-core); each
# types nothing and stages no hold. A reply with another exit code or kind is an uncertain outcome.
TYPE_REFUSALS = {"needs_update": 1, "usage": 2, "not_found": 3, "machine_unknown": 4, "invalid_params": 6,
                 "blocked": 9, "status_mismatch": 10, "finished": 11, "draft_present": 13, "cancelled": 130}
# The refusals of `hc send` before the core types a byte, in the same form. Each other failure is an uncertain delivery.
SEND_REFUSALS = {**TYPE_REFUSALS, "draft_held": 12}
TYPE_IF_STATES = ("idle", "working", "done")
RESULT_FOLDER = "role-set"
RESULT_KEEP_SECONDS = 7 * 86400
NOTICE_RECORD = "notice-last.json"
NOTICE_LOCK_SECONDS = 2  # a writer holds the lock of the record for milliseconds; a Start never waits longer
NOTICE_OLDER = 8  # write_notice_record
NOTICE_OUTCOMES = ("ok", "unknown")  # the outcomes of a send that keeps its entry (settle_notice_record)

# Fixed model labels per role button (researcher covers scout).
ROLE_MODELS = {
    "coordinator": ("claude/opus", "claude/fable", "codex/sol", "codex/astra", "google/neon", "google/helium",
                    "agy/neon", "agy/helium", "agy/opus"),
    "researcher": ("claude/sonnet", "claude/haiku", "codex/luna", "codex/terra", "agy/helium", "agy/sonnet"),
    "worker": ("claude/opus", "claude/fable", "codex/sol", "codex/astra", "google/neon", "google/helium",
               "agy/neon", "agy/helium", "agy/opus"),
    "reviewer": ("claude/sonnet", "claude/opus", "codex/sol", "codex/astra", "codex/terra", "codex/luna",
                 "google/neon", "google/helium", "agy/neon", "agy/helium", "agy/opus", "agy/sonnet"),
}
# The reviewer slots 2 to 4 (role_models_text.REVIEWER_SLOTS) take the labels of the reviewer. Start launches no pane
# for them: they go only into the role models notice and the `roles=` value of the handoff.
ROLE_MODELS.update({slot: ROLE_MODELS["reviewer"] for slot in EXTRA_SLOTS})
# The harness of a label provider other than pi. A kit edition without that harness (_common.EDITION_HARNESSES; the
# core edition starts pi only) offers none of its labels, so a payload that names one is bad input.
LABEL_HARNESS = {"claude": "claude", "agy": "agy"}
ROLE_MODELS = {role: tuple(label for label in labels if LABEL_HARNESS.get(label.split("/", 1)[0], "pi") in EDITION_HARNESSES)
               for role, labels in ROLE_MODELS.items()}
# The account slots of claude (spawn.py --account) that a reviewer slot can name with a claude label.
ACCOUNTS = spawn.ACCOUNTS

# Fixed thinking levels per provider prefix, and per-model overrides where the levels differ.
PROVIDER_THINKING = {
    "claude": ("low", "medium", "high", "xhigh", "max"),
    "codex": ("minimal", "low", "medium", "high", "xhigh", "max"),
    "copilot": ("minimal", "low", "medium", "high", "xhigh", "max"),
    "agy": ("low", "medium", "high", "xhigh", "max"),
    # The thinkingLevelMap of google-ai-ultra/gemini-4-neon in Pi maps only these levels (off, minimal, max are null).
    "google": ("low", "medium", "high", "xhigh"),
}

# agy Helium slugs end at xhigh. agy Claude slugs end at high.
# gpt-6.3-astra refuses the efforts none and minimal: the Pi 1.12.0 catalog maps off to null and minimal to low,
# so codex/astra offers no off and no minimal. The rail of the Herdr app (role-set-runner.js) keeps the same list for
# the fixed labels. A row of the model table (a table label) takes each level that the row lists; the window offers
# only its own display list of them (SPAWN.md, "Role set launch").
MODEL_THINKING = {
    "agy/helium": ("low", "medium", "high", "xhigh"),
    "agy/opus": ("low", "medium", "high"),
    "agy/sonnet": ("low", "medium", "high"),
    "codex/astra": ("low", "medium", "high", "xhigh", "max"),
    # Pi's thinkingLevelMap for gemini-helium also supports minimal, unlike gemini-4-neon.
    "google/helium": ("minimal", "low", "medium", "high", "xhigh"),
}

# agy/<name> labels -> (slug prefix, default effort when no thinking level is picked).
AGY_MODELS = {
    "agy/neon": ("gemini-4-neon", "high"),
    "agy/helium": ("gemini-helium", "high"),
    "agy/opus": ("claude-opus-5-5", "medium"),
    "agy/sonnet": ("claude-sonnet-5-5", "high"),
}

# Exact mapping from claude/<alias> labels to spawn.py model IDs.
CLAUDE_MODELS = {
    "claude/opus": "claude-opus-5-6",
    "claude/fable": "claude-fable-5-2",
    "claude/sonnet": "claude-sonnet-5-6",
    "claude/haiku": "claude-haiku-5-5",
}

CODEX_MODELS = {
    "codex/sol": "openai-codex/gpt-6.2-sol",
    "codex/astra": "openai-codex/gpt-6.3-astra",
    "codex/luna": "openai-codex/gpt-6-luna",
    "codex/terra": "openai-codex/gpt-6.1-terra",
}

# google/<name> labels run on Pi with the Google AI Ultra provider.
GOOGLE_MODELS = {
    "google/neon": "google-ai-ultra/gemini-4-neon",
    "google/helium": "google-ai-ultra/gemini-helium",
}

# copilot/<id> labels come from the live Pi listing, not from a fixed table.
COPILOT_PREFIX = "copilot/"
COPILOT_PROVIDER = "github-copilot"
# The full edition leaves the Claude models of Copilot out of the keys; an edition without Claude Code keeps them.
COPILOT_LEFT_OUT = "claude-"
# Older Astra versions that the kit hides; only gpt-6.3-astra stays (owner, 2026-12-11).
RETIRED_MODEL_IDS = frozenset({"gpt-6-astra", "gpt-6.2-astra"})
LIST_TIMEOUT_SECONDS = 20

TASK_ROLES = tuple(r for r in ROLES if r != "coordinator")

SHELL_NAMES = frozenset({"bash", "zsh", "sh", "dash", "fish", "ksh"})
# The foreground program names (`foreground.name` of `hc get`) under which each supported harness runs. A fallback
# coordinator (_fallback_agent) needs its live harness here and its foreground in the set of that harness.
# - claude: a live Claude Code terminal reports "claude". The kit launchers claude.sh and claude-slot.sh (claude1,
#   claude2, claude3) and `credsync-launch.sh` (the shared wrapper of the kit launchers) end with `claude` as the
#   foreground program.
# - pi, pi-bolt: a live Pi terminal reports "pi". pi-bolt is the agent name of the retired Pi-Bolt runtime, whose
#   release file was also named `pi`; old pane records still carry the name.
# - agy: spawn.py starts the program `agy` (the Antigravity CLI); _proc_is_agy reads the same process name.
FALLBACK_FOREGROUND = {
    "claude": frozenset({"claude"}),
    "pi": frozenset({"pi"}),
    "pi-bolt": frozenset({"pi"}),
    "agy": frozenset({"agy"}),
}
AGY_HOME = os.path.join("~", ".gemini", "antigravity-cli")
PROC_ROOT = "/proc"
AGY_CONV_ID = re.compile(r"[A-Za-z0-9._-]+")
PROC_MAX_DEPTH = 64
PROC_DEADLINE_CHECK_MASK = 255


class _DeadlineExceeded(Exception):
    """Raised when the single end-to-end 600-second deadline expires."""


class _ActionError(Exception):
    """Expected operational failure (herdr-core call or delivery failure)."""


class _ValidationError(_ActionError):
    """Explicitly validated configuration, catalog, or launch-builder error."""


class _Unwritable(_ValidationError):
    """A choice that a text cannot hold at all (a space, a comma or a colon in a field of `roles=`): the role models
    notice skips it, as before the model table; a planned handoff refuses it."""


def emit(obj):
    print(json.dumps(obj, separators=(",", ":")), flush=True)


def _sanitize_stderr_field(value):
    """Replace line breaks and control characters with spaces so one skip stays on one line."""
    text = str(value).replace("\r\n", " ")
    return "".join(" " if unicodedata.category(ch) in ("Cc", "Zl", "Zp", "Cs") else ch for ch in text)


def log_skip(terminal, reason):
    print(f"skip {_sanitize_stderr_field(terminal)}: {_sanitize_stderr_field(reason)}", file=sys.stderr, flush=True)


def bad_input(message):
    emit({"version": VERSION, "ok": False, "error": message})
    sys.exit(EXIT["invalid"])


# The agy panes whose launch line is not written yet. An entry leaves the list only after its line is written, so a
# failure line follows the lines of all panes. "result" holds (first_message, error) once the outcome is known: the
# cleanup reports that outcome and never sends again.
_agy_pending = []


def emit_agy_launch(entry, first_message, error=None):
    line = {"version": VERSION, "action": "launch", "terminal": entry["terminal"], "ok": True,
            "role_prompt": spawn.prompt_path(entry["name"]), "first_message": first_message}
    if entry.get("agy_skip"):
        line["agy_skip"] = True
    if error:
        line["first_message_error"] = error
    emit(line)


def flush_agy_entry(entry):
    """Write the launch line of a pending agy entry, then remove the entry."""
    first_message, error = entry.get("result") or ("not sent", "run stopped before the first message")
    emit_agy_launch(entry, first_message, error)
    _agy_pending.remove(entry)


# Step times of a real --set run (None in every other mode): closed steps in ms, open steps by start time.
_times = None
# The `handoff_command` of the answer: set after the plan, None before.
_answer_command = None
# The model table of this run, (table, fault): one snapshot (run_table) for the checks, the texts and each launch.
_table = None
_open_steps = {}
_run_start = 0.0


def start_step(step):
    if _times is not None:
        _open_steps[step] = time.monotonic()


def end_step(step):
    """Add the whole milliseconds since start_step(step) to `_times[step]`; a no-op for a step not started."""
    start = _open_steps.pop(step, None)
    if start is not None:
        _times[step] = _times.get(step, 0) + round((time.monotonic() - start) * 1000)


@contextlib.contextmanager
def timed(step):
    """Time the block as `step` in a real run; a no-op in other modes."""
    start_step(step)
    try:
        yield
    finally:
        end_step(step)


def with_times(obj):
    """Return obj with `handoff_command` and `times` (steps that ran, open steps up to now, and `total`) in a real run."""
    if _times is None:
        return obj
    now = time.monotonic()
    times = dict(_times)
    for step, start in _open_steps.items():
        times[step] = times.get(step, 0) + round((now - start) * 1000)
    times["total"] = round((now - _run_start) * 1000)
    return dict(obj, handoff_command=_answer_command, times=times)


def fail_run(message, done):
    while _agy_pending:
        flush_agy_entry(_agy_pending[0])
    emit(with_times({"version": VERSION, "ok": False, "done": done, "error": message}))
    sys.exit(EXIT["failed"])


def remaining_seconds(deadline, *, cap=None):
    rem = deadline - time.monotonic()
    if rem <= 0:
        raise _DeadlineExceeded()
    return min(rem, cap) if cap is not None else rem


def valid_space_id(space):
    """Space IDs are opaque non-empty UTF-8 strings with no whitespace and no control characters."""
    if not isinstance(space, str) or not space:
        return False
    if any(ch.isspace() or unicodedata.category(ch) == "Cc" for ch in space):
        return False
    try:
        space.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def parse_args(argv):
    raw_set = None
    dry_run = False
    if argv == ["--models"]:
        return None, False
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--models":
            bad_input("--models takes no other argument")
        if arg == "--dry-run":
            if dry_run:
                bad_input("--dry-run may only be given once")
            dry_run = True
            i += 1
        elif arg == "--set":
            if i + 1 >= len(argv):
                bad_input("--set needs a JSON argument")
            if raw_set is not None:
                bad_input("--set may only be given once")
            raw_set = argv[i + 1]
            i += 2
        else:
            bad_input(f"unknown argument: {arg}")
    if raw_set is None:
        bad_input("--set is required")
    return raw_set, dry_run


def parse_coordinator_args(argv):
    """--coordinator <space> <tab> [--dry-run]: return (space, tab, dry_run), or exit with bad input."""
    if argv.count("--coordinator") != 1:
        bad_input("--coordinator may only be given once")
    i = argv.index("--coordinator")
    ids = argv[i + 1:i + 3]
    if len(ids) < 2 or "--dry-run" in ids:
        bad_input("--coordinator needs a space ID and a tab ID")
    rest = argv[:i] + argv[i + 3:]
    for arg in rest:
        if arg != "--dry-run":
            bad_input(f"unknown argument with --coordinator: {arg}")
    if len(rest) > 1:
        bad_input("--dry-run may only be given once")
    space, tab = ids
    if not valid_space_id(space):
        bad_input("missing or invalid space")
    if not valid_space_id(tab):
        bad_input("missing or invalid tab")
    return space, tab, bool(rest)


def validate_payload(raw_set):
    try:
        data = json.loads(raw_set)
    except ValueError as exc:
        bad_input(f"invalid --set JSON: {exc}")
    if not isinstance(data, dict):
        bad_input("--set JSON must be an object")
    unknown_top = set(data) - {"version", "space", "roles"}
    if unknown_top:
        bad_input(f"unknown top-level keys: {', '.join(sorted(unknown_top))}")
    version = data.get("version")
    if type(version) is not int or version != VERSION:
        bad_input(f"unsupported version: {version!r}")
    space = data.get("space")
    if not valid_space_id(space):
        bad_input("missing or invalid space")
    roles = data.get("roles")
    if not isinstance(roles, dict):
        bad_input("roles must be an object")
    clean_roles = {}
    copilot_keys = []
    for role, spec in roles.items():
        if role not in ROLE_MODELS:
            bad_input(f"unknown role: {role}")
        if not isinstance(spec, dict):
            bad_input(f"roles.{role} must be an object")
        unknown_keys = set(spec) - {"model", "thinking"} - ({"account"} if role in REVIEWER_SLOTS else set())
        if unknown_keys:
            bad_input(f"roles.{role} has unknown keys: {', '.join(sorted(unknown_keys))}")
        model = spec.get("model")
        is_table = isinstance(model, str) and model.startswith(model_table.LABEL_PREFIX)
        if isinstance(model, str) and model.startswith(COPILOT_PREFIX) and len(model) > len(COPILOT_PREFIX):
            copilot_keys.append((role, model))
        elif not is_table and (not isinstance(model, str) or model not in ROLE_MODELS[role]):
            harness = LABEL_HARNESS.get(model.split("/", 1)[0]) if isinstance(model, str) else None
            if harness and harness not in EDITION_HARNESSES:
                bad_input(f"the model label {model} for {role} needs the harness {harness}, which is not part of this "
                          f"kit edition; it starts: {', '.join(EDITION_HARNESSES)}")
            bad_input(f"unknown model label for {role}: {model!r}")
        provider = model.split("/", 1)[0]
        entry = {"model": model}
        if "thinking" in spec:
            thinking = spec["thinking"]
            if not isinstance(thinking, str) or (not is_table and thinking not in thinking_levels_for(model)):
                bad_input(f"unknown thinking level for {model}: {thinking!r}")
            entry["thinking"] = thinking
        if "account" in spec:
            if is_table:
                bad_input(f"roles.{role}.account does not go with the table label {model}: the row gives the account "
                          "(the root `active` of the model table)")
            if spec["account"] not in ACCOUNTS or provider != "claude":
                bad_input(f"roles.{role}.account applies only to a claude/ label and must be one of: {', '.join(ACCOUNTS)}")
            entry["account"] = spec["account"]
        if is_table:
            entry["table"] = table_label_choice(role, entry)
        clean_roles[role] = entry
    for entry in clean_roles.values():
        # An old fixed label that follows a row of the model table (label_follow) launches as that row.
        if "table" not in entry and not entry["model"].startswith(COPILOT_PREFIX):
            choice = follow_choice(entry)
            if choice is not None:
                entry["table"] = choice
    if copilot_keys:
        # One listing for each run, only for a set with a copilot/ key. A failed listing raises
        # _ActionError: main() refuses the set with exit "failed" before anything starts.
        try:
            known = set(copilot_models())
        except _ActionError as exc:
            raise _ActionError(f"could not list the Copilot models: {exc}") from None
        for role, model in copilot_keys:
            if model not in known:
                bad_input(f"unknown model label for {role}: {model!r} (not a Copilot model of this machine)")
    return space, clean_roles


def copilot_models():
    """Return the copilot/<id> labels of the live Pi listing, in its order, without the retired Astra IDs, and without
    the claude- IDs (COPILOT_LEFT_OUT) in a kit edition with the harness claude.

    Uses the Pi launcher of spawn.py (launch.pi_executable) and the environment of this process,
    as spawn.resolve_pi_model does. Raises _ActionError when the listing fails.
    """
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err):
            executable = spawn.pi_executable()
    except SystemExit:
        raise _ActionError(f"could not find the Pi launcher: {err.getvalue().strip()[:200]}") from None
    try:
        proc = subprocess.run([executable, "--list-models"], stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=LIST_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise _ActionError(f"`{executable} --list-models` timed out after {LIST_TIMEOUT_SECONDS} s") from None
    except (OSError, UnicodeError) as exc:
        raise _ActionError(f"could not run `{executable} --list-models`: {type(exc).__name__}") from None
    if proc.returncode != 0:
        raise _ActionError(f"`{executable} --list-models` exited {proc.returncode}")
    models = []
    left_out = COPILOT_LEFT_OUT if "claude" in EDITION_HARNESSES else None
    for line in proc.stdout.splitlines():
        cols = line.split()
        if (len(cols) >= 2 and cols[0] == COPILOT_PROVIDER and not (left_out and cols[1].startswith(left_out))
                and cols[1] not in RETIRED_MODEL_IDS):
            label = COPILOT_PREFIX + cols[1]
            if label not in models:
                models.append(label)
    return models


def list_models():
    """--models: print one JSON line with the Copilot models and their thinking levels, and the model table (`table`,
    table_answer), also after a failed listing."""
    table = table_answer()
    try:
        models = copilot_models()
    except _ActionError as exc:
        emit({"version": VERSION, "ok": False, "error": str(exc), "table": table})
        sys.exit(EXIT["failed"])
    emit({"version": VERSION, "ok": True,
          "providers": {"copilot": {"models": models, "thinking": list(PROVIDER_THINKING["copilot"])}},
          "table": table})


def thinking_levels_for(model):
    """Allowed thinking levels for a validated UI model label."""
    if model in MODEL_THINKING:
        return MODEL_THINKING[model]
    return PROVIDER_THINKING[model.split("/", 1)[0]]


def map_label(model, thinking=None):
    """Map a UI model label and optional thinking level to spawn.py (harness, model, thinking)."""
    if model in CLAUDE_MODELS:
        return "claude", CLAUDE_MODELS[model], thinking
    if model in CODEX_MODELS:
        return "pi", CODEX_MODELS[model], thinking
    if model in GOOGLE_MODELS:
        return "pi", GOOGLE_MODELS[model], thinking
    if model.startswith(COPILOT_PREFIX):
        return "pi", f"{COPILOT_PROVIDER}/{model[len(COPILOT_PREFIX):]}", thinking
    if model in AGY_MODELS:
        if thinking is not None and thinking not in thinking_levels_for(model):
            raise _ValidationError(f"unknown thinking level for {model}: {thinking!r}")
        base, default_effort = AGY_MODELS[model]
        effort = thinking or default_effort
        return "agy", f"{base}-{effort}", thinking
    raise _ValidationError(f"unknown model label: {model!r}")


# ---------------------------------------------------------------------------
# The model table of the owner in the window "Role models" (SPAWN.md, "Role set launch"). A table label
# table/<harness>/<name> names a row. An old fixed label follows the row that has its exact model (label_follow). The
# texts of such a choice carry the table name, and each launch takes the active account of the row.
# ---------------------------------------------------------------------------
TABLE_VERSION = 1
TABLE_ERROR_MAX = 300
FIXED_LABELS = tuple(dict.fromkeys(label for labels in ROLE_MODELS.values() for label in labels))


def run_table():
    """(table, fault): the model table of this run, read one time and kept in spawn.TABLE, as spawn.load_table does,
    for the steps of spawn.py. No table file: (None, None). A table that is not valid: (None, the fault)."""
    global _table
    if _table is None:
        try:
            _table = (model_table.load(), None)
        except model_table.TableError as exc:
            _table = (None, str(exc))
        spawn.TABLE = _table[0]
    return _table


def label_follow(table, label):
    """{level: (row, cause)} of a fixed label (model_table.follow): the exact model ID of the label today with no level
    (an agy label: with its default effort) and with each level that it offers."""
    default = AGY_MODELS[label][1] if label in AGY_MODELS else None
    return model_table.follow(table, map_label(label)[0],
                              {level: map_label(label, level)[1] for level in (None, *thinking_levels_for(label))},
                              default)


def label_summary(table, per_level):
    """(row, levels, cause) of the `labels` entry of a fixed label from label_follow: one row and the levels (not None)
    at which the label follows it. The entry has room for one row: with two rows at other levels, the first row in
    table order, and its levels only. No row at any level: the causes of the levels, each one time."""
    rows = [row for row, cause in per_level.values() if row is not None and cause is None]
    row = next((r for r in table["rows"] if any(r is x for x in rows)), None)
    if row is None:
        return None, [], "; ".join(dict.fromkeys(cause for _, cause in per_level.values() if cause))
    return row, [lv for lv, (r, cause) in per_level.items() if lv is not None and r is row and cause is None], None


def choice_of(row, saved, thinking, refusal=None):
    """The table choice of a role: the row of the launch, the label in the payload and the level of the launch.
    `refusal`: the label means this row, and no text can name it (model_table.follow): a Start with it refuses."""
    return {"label": model_table.label_of(row), "saved": saved, "name": row["alias"], "harness": row["harness"],
            "thinking": thinking, "row": row, "refusal": refusal}


def follow_choice(entry):
    """The table choice of an old fixed label that follows a row at its level, else None: the label keeps its exact
    model. An entry with an account keeps its texts. With no table file or a table that is not valid, no label
    follows a row."""
    table, _ = run_table()
    if table is None or "account" in entry:
        return None
    thinking = entry.get("thinking")
    row, cause = label_follow(table, entry["model"])[thinking]
    if row is None:
        return None
    if thinking is None and entry["model"] in AGY_MODELS:
        thinking = AGY_MODELS[entry["model"]][1]  # the slug of the row carries the level: the default effort
    refusal = None if cause is None else (
        f"the label {entry['model']} follows the model table, and {cause} Start launches nothing with this choice.")
    return choice_of(row, entry["model"], thinking, refusal)


def edition_row(row):
    """True when this kit edition starts the harness of the table row `row` (_common.EDITION_HARNESSES). --models
    lists no other row, and a payload that names one is bad input."""
    return row["harness"] in EDITION_HARNESSES


def table_label_choice(role, entry):
    """The table choice of a table label; bad input (exit 2) when the label cannot start on this machine. A label of a
    harness that this kit edition does not start is bad input before the table is read: no text and no program check
    uses it, also for a choice that goes only into the role models notice or the handoff text."""
    label, thinking = entry["model"], entry.get("thinking")
    harness = label[len(model_table.LABEL_PREFIX):].partition("/")[0]
    if harness in model_table.HARNESSES and harness not in EDITION_HARNESSES:
        bad_input(f"the table label {label} for {role} names the harness {harness}, which is not part of this kit "
                  f"edition; it starts: {', '.join(EDITION_HARNESSES)}")
    table, fault = run_table()
    if fault:
        bad_input(f"the table label {label} for {role} needs a valid model table: {fault}")
    if table is None:
        bad_input(f"unknown model label for {role}: {label!r} (no model table on this machine)")
    row = model_table.label_row(table, label)
    if row is None:
        bad_input(f"unknown model label for {role}: {label!r} (the model table has no row of this name and harness)")
    if thinking is not None and thinking not in row["thinking"]:
        bad_input(f"unknown thinking level for {label}: {thinking!r}. The row lists: {', '.join(row['thinking'])}")
    if thinking is None and needs_level(table, row):
        bad_input(f"the table label {label} for {role} needs a thinking level. The row lists: "
                  f"{', '.join(row['thinking'])}")
    return choice_of(row, label, thinking)


def needs_level(table, row):
    """True when a launch of the row needs a level: the model of its account now holds LEVEL_SLOT (agy)."""
    return model_table.LEVEL_SLOT in model_table.row_launch(table, row)["pattern"]


def text_inputs(spec):
    """(harness, model, thinking) of a role choice for the texts: the table name of a table choice, else map_label."""
    choice = spec.get("table")
    if choice is not None:
        return choice["harness"], choice["name"], choice["thinking"]
    return map_label(spec["model"], spec.get("thinking"))


def table_launch(choice):
    """(launch, problem) of a table choice now: model_table.lookup with the table of the run, and the refusal text of
    its account (model_table.account_problem) or None."""
    table, _ = run_table()
    hit = model_table.lookup(table, choice["name"], harness=choice["harness"], thinking=choice["thinking"])
    return hit, model_table.account_problem(table, hit)


def table_roles(roles):
    """The `table_roles` field of a dry run: the launch now of each key with a table choice that has a label."""
    out = {}
    for key, spec in roles.items():
        choice = spec.get("table")
        if choice is not None and choice["label"] is not None:
            hit, problem = table_launch(choice)
            out[key] = {"label": choice["label"], "saved": choice["saved"], "name": choice["name"],
                        "harness": choice["harness"], "account": hit["account"], "model": hit["model"],
                        "thinking": choice["thinking"], "problem": problem}
    return out


def _spawn_refusal(step):
    """The text of a refusal of a step of spawn.py (its `fail`: a line on stderr and an exit), else None."""
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err):
            step()
    except SystemExit as exc:
        text = err.getvalue().strip()
        return (text[len("error: "):] if text.startswith("error: ") else text) or f"spawn.py exit {exc.code}"
    return None


def table_check(choice):
    """The refusal of the table steps of spawn.py for the launch of a table choice, or None: apply_table (the row and
    the level), check_account_program (the program claude<N> of a Claude account) and check_table_account (no login
    or no quota). The lookups of `pi --list-models` and `agy models` run only in the real run (resolve_launch)."""
    def steps():
        opts = spawn.apply_table({"harness": choice["harness"], "account": None, "model": choice["name"],
                                  "thinking": choice["thinking"]})
        spawn.check_account_program(opts.get("account"))
        spawn.check_table_account({"table": opts.get("table")}, False)
    return _spawn_refusal(steps)


def start_refusal(plan, roles, notice=None):
    """The `start_refusal` of a plan: the text of the first choice that Start would use and cannot carry, else None.
    Start uses the choice of each launch of the plan. With a planned handoff, it also uses the coordinator choice (the
    target of the handoff command) and each task role and reviewer slot (`roles=`). With the role models notice that
    the run plans (`notice`, plan_notice), it uses each role of the notice (notice_keys). A notice that the
    run skips, or that went out before, uses no choice. It refuses a choice that follows a row with no label shape
    (model_table.follow), a text
    that does not read back as the launch and the row (guarded_text), and a launch that the table refuses
    (table_check). A table that is not valid refuses each Start, also with old labels only."""
    table, fault = run_table()
    if fault:
        return f"the model table is not valid: {fault}. Start launches nothing until the owner fixes the table."
    if table is None:
        return None  # no table file: no choice follows a row, and the texts are those of before the table
    launches = [item["role"] for item in plan["launch"]] + (["coordinator"] if plan["do_handoff"] else [])
    texts = plan["do_handoff"] or bool(notice and "skip" not in notice and "already_sent" not in notice)
    keys = [*launches, *(notice_keys(roles) if texts else ())]
    for key in dict.fromkeys("researcher" if key == "scout" else key for key in keys):
        refusal = (roles[key].get("table") or {}).get("refusal")
        if refusal:
            return f"{key}: {refusal}"
    if notice and "refusal" in notice:
        return f"{notice['refusal']}. Start launches nothing with this choice."
    try:
        if plan["do_handoff"]:
            handoff_roles_value(roles)
            handoff_target(roles["coordinator"])
    except _ValidationError as exc:
        return f"{exc}. Start launches nothing with this choice."
    for key in dict.fromkeys("researcher" if key == "scout" else key for key in launches):
        refusal = table_check(roles[key]["table"]) if roles[key].get("table") else None
        if refusal:
            return refusal
    return None


def table_answer():
    """The `table` field of --models: the status of the model table, its rows and the row of each fixed label. Each
    fault of the table goes into `status` and `error`; it never fails --models. A row of a harness that this kit
    edition does not start (edition_row) is in neither `rows` nor `left_out`. `harnesses` names the harnesses of the
    edition for each status, so a reader knows them also with no table."""
    table, fault = run_table()
    out = {"version": TABLE_VERSION, "status": "ok", "error": None, "active": {}, "rows": [], "left_out": [],
           "labels": {}, "set_active": True, "harnesses": list(EDITION_HARNESSES)}
    if fault is not None:
        error = " ".join(_sanitize_stderr_field(fault).split())
        return dict(out, status="invalid", error=error[:TABLE_ERROR_MAX])
    if table is None:
        return dict(out, status="none")
    for row in filter(edition_row, table["rows"]):
        label = model_table.label_of(row)
        if label is None:
            out["left_out"].append({"name": row["alias"], "harness": row["harness"],
                                    "cause": "the name or the harness has no label shape: a role label takes "
                                             f"{model_table.LABEL_NAME.pattern} and {model_table.LABEL_HARNESS.pattern}"})
            continue
        # The problem of each row on its own: account_problem names the row and the other accounts of that row.
        hit = model_table.row_launch(table, row)
        out["rows"].append({"label": label, "name": row["alias"], "harness": row["harness"], "family": row["family"],
                            "levels": list(row["thinking"]), "needs_level": model_table.LEVEL_SLOT in hit["pattern"],
                            "account": hit["account"], "accounts": list(row["accounts"]), "model": hit["pattern"],
                            "problem": model_table.account_problem(table, hit)})
    for label in FIXED_LABELS:
        harness, exact, _ = map_label(label)
        row, levels, cause = label_summary(table, label_follow(table, label))
        out["labels"][label] = {
            "harness": harness,
            "exact": f"{AGY_MODELS[label][0]}-{model_table.LEVEL_SLOT}" if label in AGY_MODELS else exact,
            "row": model_table.label_of(row) if row else None,
            "levels": [level for level in levels if level is not None],
            "default_level": AGY_MODELS[label][1] if label in AGY_MODELS else None,
            "cause": cause}
    return dict(out, active=dict(table.get("active", {})))


def _pos_int(value):
    return value if type(value) is int and value > 0 else None


def _base_proc(name):
    if not isinstance(name, str) or not name.strip():
        return ""
    return os.path.basename(name.strip()).lstrip("-").lower()


def _foreground_identity(terminal):
    """Return (foreground_pid, normalized_foreground_name) or (None, '') when absent."""
    fg = terminal.get("foreground")
    if not isinstance(fg, dict):
        return None, ""
    fg_pid = _pos_int(fg.get("pid"))
    fg_name = ""
    for key in ("name", "comm", "process", "command", "program"):
        val = fg.get(key)
        if isinstance(val, str) and val.strip():
            fg_name = _base_proc(val)
            break
    return fg_pid, fg_name


def _coordinator_pid(terminal):
    """The process ID representing the coordinator agent inside `terminal`, or None."""
    fg_pid, _ = _foreground_identity(terminal)
    return fg_pid if fg_pid is not None else _pos_int(terminal.get("pid"))


_UNSET = object()


def _read_raw_record(address):
    """Read the raw pane record JSON from disk before the final `hc get`, or None."""
    if not core_local(address):
        return None
    try:
        return read_record(address)
    except (OSError, ValueError):
        return None


def _valid_core_record(terminal, raw_record):
    """Validate an already-read pane record against `terminal` in memory (no disk I/O)."""
    if not core_local(terminal.get("address")):
        return None
    if not isinstance(raw_record, dict) or raw_record.get("backend") != "herdr-core":
        return None
    created, started = raw_record.get("created_at_epoch"), terminal.get("created_ms")
    if not isinstance(created, (int, float)) or not isinstance(started, (int, float)):
        return None
    return raw_record if created >= started / 1000 - CLOCK_SLACK else None


def _core_role_in_memory(terminal, raw_record):
    """Role of `terminal` using a pre-read pane record (no disk I/O)."""
    if is_retired(terminal):
        return None
    rec = _valid_core_record(terminal, raw_record)
    role = (rec or {}).get("role") or (terminal.get("labels") or {}).get("skill.role")
    return role if role in ROLES else None


def _core_harness_in_memory(terminal, raw_record):
    """Harness of `terminal` using a pre-read pane record (no disk I/O)."""
    app = (terminal.get("status") or {}).get("app")
    if app:
        return CORE_APP_HARNESS.get(app, app)
    rec = _valid_core_record(terminal, raw_record)
    return (rec or {}).get("harness")


def terminal_agent(terminal, *, record=_UNSET):
    """Return the normalized agent/harness running in `terminal`, or None when none is reported."""
    status = terminal.get("status")
    if isinstance(status, dict):
        app = status.get("app")
        if isinstance(app, str) and app.strip():
            return CORE_APP_HARNESS.get(app.strip(), app.strip())
    top_agent = terminal.get("agent")
    if isinstance(top_agent, str) and top_agent.strip():
        return CORE_APP_HARNESS.get(top_agent.strip(), top_agent.strip())
    rec = core_record(terminal) if record is _UNSET else _valid_core_record(terminal, record)
    if rec and rec.get("harness"):
        return rec["harness"]
    return None


def empty_shell_reason(terminal, *, record=_UNSET):
    """Check idle-shell signals for `terminal`; return None if eligible, else a skip reason.

    These checks lower the risk of typing into an occupied terminal, but are no proof:
    a shell waiting in a builtin (such as `read`) still matches its own PID and name, and a
    foreground program can start after the read. herdr-core has no prompt-readiness check at
    delivery time, and delivery is best effort by the owner's decision.

    Requires:
    - terminal state is "live"
    - no reported app (status.app), no top-level agent, no valid agent record (core_record), and no status.state
    - known foreground process name in SHELL_NAMES
    - known positive terminal PID and foreground PID, with foreground.pid == terminal.pid
    """
    if is_retired(terminal):
        return "retired coordinator"
    if terminal.get("state") != "live":
        return "terminal is not live"
    status = terminal.get("status")
    if not isinstance(status, dict):
        status = {}
    app = status.get("app")
    if isinstance(app, str) and app.strip():
        return "agent running"
    top_agent = terminal.get("agent")
    if isinstance(top_agent, str) and top_agent.strip():
        return "agent running"
    rec = core_record(terminal) if record is _UNSET else _valid_core_record(terminal, record)
    if rec is not None:
        return "agent running"
    status_state = status.get("state")
    if isinstance(status_state, str) and status_state.strip():
        return f"terminal status is {status_state.strip()}"
    fg_pid, fg_name = _foreground_identity(terminal)
    if not fg_name:
        return "foreground process unknown"
    if fg_name not in SHELL_NAMES:
        return f"foreground is {fg_name}"
    term_pid = _pos_int(terminal.get("pid"))
    if term_pid is None or fg_pid is None:
        return "foreground process unknown"
    if fg_pid != term_pid:
        return "foreground process is not the terminal shell"
    return None


def terminal_tab_role(terminal, coordinator_tabs):
    """Role of a terminal from its herdr.tab ID (LAYOUT.md / panes.py), or None outside role tabs."""
    labels = terminal.get("labels") or {}
    tab = labels.get("herdr.tab") or ""
    if not tab:
        return None
    for role in ROLES:
        if role != "coordinator" and core_role_tab(labels, role) == tab:
            return role
    if tab in coordinator_tabs:
        return "coordinator"
    return None


def _where_is_first_tab(terminal):
    """True when `where` ends in ' / 1' or ' / coordinator' (the dummies-skill first-tab rule)."""
    where = (terminal.get("labels") or {}).get("where")
    return isinstance(where, str) and " / " in where and where.rsplit(" / ", 1)[1] in ("coordinator", "1")


def _in_task_role_tab(terminal):
    """True when `terminal` sits in one of the fixed task-role tabs of its space."""
    labels = terminal.get("labels") or {}
    tab = labels.get("herdr.tab") or ""
    if not tab or not labels.get("herdr.space"):
        return False
    return any(core_role_tab(labels, role) == tab for role in TASK_ROLES)


def _fallback_agent(terminal):
    """Live agent harness for a fallback coordinator, or None.

    Needs positive evidence: the harness from live `hc` agent metadata only (`terminal_agent(..., record=None)`,
    never a saved record) is a supported one (a key of FALLBACK_FOREGROUND), and the foreground program name is
    one that this harness runs under. An unknown harness, an empty foreground name, or a foreground that does not
    match the app (for example stale `claude-code` metadata over a shell or `vim`) gives None.
    """
    agent = terminal_agent(terminal, record=None)
    names = None if foreign_agent(agent) else FALLBACK_FOREGROUND.get(agent)
    if not names:
        return None
    _, fg_name = _foreground_identity(terminal)
    return agent if fg_name in names else None


# The agent kind of a program name, as chatAgentKind of the Herdr app (mods-local/_lib/chat-agent.js).
COMMAND_AGENT_KIND = {"claude": "claude", "claude-code": "claude", "pi": "pi", "pi-bolt": "pi", "pi-coding-agent": "pi"}
# The programs that run an agent as a script (`node .../pi`), as INTERPRETERS of the app (_lib/chat-target.js).
COMMAND_INTERPRETERS = frozenset({"node", "nodejs", "bun"})


def _command_word(word):
    """A command word as its program: the file name, without a login dash or ".exe", in lowercase (app programName)."""
    return re.sub(r"^-|\.exe$", "", re.split(r"[\\/]", word)[-1], flags=re.IGNORECASE).lower()


def _foreground_command_kind(terminal):
    """The agent kind ("claude" or "pi") that foreground.argv names, or None. For the display only.

    The narrow part of foregroundAgentKind of the Herdr app (_lib/chat-target.js): the program of argv[0] by name
    or path, or the first non-option word after node, nodejs or bun (without .js, .cjs or .mjs). A shell wrapper
    (`bash -lc ...`), another program, or no argv gives None: no evidence either way. Never the launch argv.
    """
    fg = terminal.get("foreground")
    argv = fg.get("argv") if isinstance(fg, dict) else None
    words = [a for a in argv if isinstance(a, str)] if isinstance(argv, list) else []
    if not words:
        return None
    program = _command_word(words[0])
    if program not in COMMAND_INTERPRETERS:
        return COMMAND_AGENT_KIND.get(program)
    script = next((a for a in words[1:] if not a.startswith("-")), None)
    return COMMAND_AGENT_KIND.get(re.sub(r"\.[cm]?js$", "", _command_word(script))) if script else None


def _is_fallback_coordinator(terminal, raw_record):
    """Dummies-skill fallback for a coordinator with no role label: a live agent with a supported harness in
    live `hc` agent metadata and a matching foreground program (_fallback_agent), no `skill.role` label, no
    valid record (even roleless) and no task role, outside task-role tabs, whose `where` ends in ' / 1' or
    ' / coordinator'."""
    if terminal.get("state") != "live" or is_retired(terminal):
        return False
    labels = terminal.get("labels") or {}
    skill_role = labels.get("skill.role")
    if isinstance(skill_role, str) and skill_role.strip():
        return False
    if _valid_core_record(terminal, raw_record) is not None:
        return False
    if _core_role_in_memory(terminal, raw_record) is not None or task_terminal(terminal, raw_record):
        return False
    if _in_task_role_tab(terminal):
        return False
    if not _where_is_first_tab(terminal):
        return False
    return bool(_fallback_agent(terminal))


def _explicit_coordinators(terminals, raw):
    """The live agent terminals with a valid coordinator record or `skill.role=coordinator`, of each harness."""
    return [t for t in terminals
            if _core_role_in_memory(t, raw.get(t["address"])) == "coordinator"
            and terminal_agent(t, record=raw.get(t["address"]))]


def find_coordinator(terminals, *, raw_records=None, fallback=False):
    """The active live coordinator agent terminal of the space, or None.

    An explicit coordinator (valid coordinator record or `skill.role=coordinator`) always wins.
    With `fallback=True`, when no explicit coordinator exists, falls back to `_is_fallback_coordinator`.
    The newest explicit coordinator owns the space also with a harness that this kit edition lacks (foreign_agent):
    then the space has no coordinator for the helper, and no older coordinator or fallback takes its place.
    """
    raw = ({t["address"]: _read_raw_record(t["address"]) for t in terminals}
           if raw_records is None else raw_records)
    candidates = _explicit_coordinators(terminals, raw)
    if not candidates and fallback:
        candidates = [t for t in terminals if _is_fallback_coordinator(t, raw.get(t["address"]))]
    if not candidates:
        return None
    newest = max(candidates,
                 key=lambda t: (t.get("created_ms") if isinstance(t.get("created_ms"), (int, float)) else -1))
    return None if foreign_agent(terminal_agent(newest, record=raw.get(newest["address"]))) else newest


def task_terminal(terminal, raw_record):
    """True when a skill.role label, a -<role>-<n> name or a valid record gives `terminal` a task role."""
    rec = _valid_core_record(terminal, raw_record) or {}
    roles = ((terminal.get("labels") or {}).get("skill.role"), name_role(terminal.get("name")), rec.get("role"))
    return any(r in TASK_ROLES for r in roles)


def _coordinator_marks(terminal, raw_record):
    """(label, record, space): the coordinator label, a valid coordinator record, and the space of that record."""
    rec = _valid_core_record(terminal, raw_record) or {}
    record = rec.get("role") == "coordinator"
    return ((terminal.get("labels") or {}).get("skill.role") == "coordinator", record,
            rec.get("workspace_id") if record else None)


def present_agent(terminal, raw_record):
    """The harness of the agent that runs in `terminal` now, or None.

    Present evidence: the status app or the top-level agent of `hc get`, or a foreground program that is
    no shell (_foreground_identity, SHELL_NAMES as in empty_shell_reason) with the harness of a valid record.
    A saved record alone is no evidence: the terminal can be back at its shell after the agent ended.
    """
    agent = terminal_agent(terminal, record=None)
    if agent:
        return agent
    _, fg_name = _foreground_identity(terminal)
    if fg_name and fg_name not in SHELL_NAMES:
        return terminal_agent(terminal, record=raw_record)
    return None


def plan_coordinator(terminals, space, tab):
    """Choose the coordinator pane of `tab` and the other coordinators of `space` that lose the role.

    Candidates: the live agent terminals of the tab with no task role. The newest (greatest created_ms)
    wins; in a stack it is the bottom pane. With no candidate nothing changes. Return (chosen, flag, clear):
    `flag` is True when the chosen terminal lacks the label or the record, `clear` lists (terminal, label,
    record) for each other terminal of the space with a coordinator label or record and no task role.
    A terminal that `hc ls` lists more than one time counts one time (its first entry).
    A chosen pane of a harness that this kit edition lacks (foreign_agent) is refused with _ValidationError, and a
    coordinator of such a harness is not cleared: the run changes no label or record of it.
    """
    unique = {}
    for t in terminals:
        unique.setdefault(t["address"], t)
    terminals = list(unique.values())
    raw = {t["address"]: _read_raw_record(t["address"]) for t in terminals}
    candidates = [t for t in terminals
                  if (t.get("labels") or {}).get("herdr.tab") == tab and t.get("state") == "live"
                  and not is_retired(t)
                  and not task_terminal(t, raw[t["address"]]) and present_agent(t, raw[t["address"]])]
    if not candidates:
        return None, False, []
    chosen = max(candidates, key=lambda t: (t.get("created_ms") if isinstance(t.get("created_ms"), (int, float)) else -1))
    harness = present_agent(chosen, raw[chosen["address"]])
    if foreign_agent(harness):
        raise _ValidationError(f"the pane {chosen['address']} runs {harness}, which is not part of this kit edition; "
                               f"nothing changed")
    flag = _coordinator_marks(chosen, raw[chosen["address"]]) != (True, True, space)
    clear = []
    for t in terminals:
        if t["address"] == chosen["address"] or is_retired(t) or task_terminal(t, raw[t["address"]]):
            continue
        if foreign_agent(terminal_agent(t, record=raw[t["address"]])):
            continue
        label, record, _ = _coordinator_marks(t, raw[t["address"]])
        if label or record:
            clear.append((t, label, record))
    return chosen, flag, clear


def set_coordinator(space, tab, dry_run, deadline):
    """--coordinator: flag the chosen pane first, then clear the others. Print one JSON line."""
    terminals = discover_terminals(space, deadline)
    try:
        chosen, flag, clear = plan_coordinator(terminals, space, tab)
    except _ValidationError as exc:
        # A refusal before any change: the chosen pane runs a harness that this kit edition lacks.
        emit({"version": VERSION, "ok": False, "space": space, "tab": tab, "coordinator": None, "error": str(exc)})
        sys.exit(EXIT["invalid"])
    line = {"version": VERSION, "ok": True, "space": space, "tab": tab,
            "coordinator": chosen["address"] if chosen else None}
    if dry_run:
        emit(dict(line, cleared=[t["address"] for t, _, _ in clear], changed=bool(flag or clear), dry_run=True))
        return
    cleared = []
    # flagged: the chosen terminal has the coordinator label now; changed: this run changed something.
    state = {"flagged": bool(chosen) and (chosen.get("labels") or {}).get("skill.role") == "coordinator",
             "changed": False, "moved": False}

    def move_links():
        # The task panes of the cleared coordinators now belong to the chosen one (LAYOUT.md), also when a later
        # clear failed: a second run does not clear these again. One move per run, before the JSON line, within
        # COORDINATOR_REPLY_SECONDS of the start. A failure prints one warning on stderr and changes nothing else.
        if cleared and not state["moved"]:
            state["moved"] = True
            move_coordinator_links(cleared, chosen["address"], min(deadline, _run_start + COORDINATOR_REPLY_SECONDS))

    def stop(message):
        move_links()
        emit(dict(line, ok=False, flagged=state["flagged"], cleared=cleared,
                  changed=bool(state["changed"] or cleared), dry_run=False, error=message))
        sys.exit(EXIT["failed"])

    try:
        if flag:
            address = chosen["address"]
            code, _, raw = hc("label", address, "skill.role=coordinator", timeout=remaining_seconds(deadline, cap=20))
            if code != 0:
                stop(f"hc label {address} skill.role=coordinator failed: {(raw or f'exit {code}')[:200]}")
            if not state["flagged"]:  # an identical label write changes nothing
                state["flagged"] = state["changed"] = True
            try:
                write_record(address, core_coordinator_record(chosen, space, present_agent(chosen, _read_raw_record(address))))
            except OSError as exc:
                stop(f"could not write the coordinator record of {address}: {exc.strerror}")
            state["changed"] = True
        for t, label, record in clear:
            address = t["address"]
            if label:
                code, _, raw = hc("label", address, "skill.role=", timeout=remaining_seconds(deadline, cap=20))
                if code != 0:
                    stop(f"hc label {address} skill.role= failed: {(raw or f'exit {code}')[:200]}")
                state["changed"] = True
            if record:
                remove_record(address)  # as handoff.py and close.py do: the old pane is no coordinator any more
            cleared.append(address)
        move_links()
        emit(dict(line, cleared=cleared, changed=bool(state["changed"] or cleared), dry_run=False))
    except _DeadlineExceeded:
        stop("run time limit exceeded")
    except (_ActionError, _ValidationError) as exc:
        stop(str(exc))
    except Exception as exc:  # keep flagged, cleared and changed in the failure line
        traceback.print_exc(file=sys.stderr)
        stop(f"internal error: {type(exc).__name__}")


def discover_all_terminals(deadline):
    """Return {space: [live local terminal records]} across all spaces, bounded by `deadline`.

    Raises _ActionError or _DeadlineExceeded.
    """
    timeout = remaining_seconds(deadline, cap=20)
    code, data, raw = hc("ls", "--json", timeout=timeout)
    if code == 124 and time.monotonic() >= deadline:
        raise _DeadlineExceeded()
    if code != 0 or not isinstance(data, dict) or core_error_kind(data):
        raise _ActionError("could not list herdr-core terminals")
    terminals = data.get("terminals")
    if not isinstance(terminals, list):
        raise _ActionError("invalid herdr-core terminal list")
    by_space = {}
    seen = set()
    for entry in terminals:
        if not isinstance(entry, dict) or not isinstance(entry.get("address"), str) or not entry["address"]:
            raise _ActionError("invalid herdr-core terminal list")
        address = entry["address"]
        if not core_local(address) or address in seen:
            continue
        seen.add(address)
        if isinstance(entry.get("state"), str) and entry["state"] != "live":
            continue
        timeout = remaining_seconds(deadline, cap=20)
        code, rec, raw = hc("get", address, "--json", timeout=timeout)
        if code == 124 and time.monotonic() >= deadline:
            raise _DeadlineExceeded()
        if code == 3 and core_error_kind(rec) == "not_found":
            continue
        if code != 0 or not isinstance(rec, dict) or core_error_kind(rec):
            raise _ActionError(f"could not read herdr-core terminal {address}")
        if rec.get("state") != "live":
            continue
        space = (rec.get("labels") or {}).get("herdr.space")
        if valid_space_id(space):
            by_space.setdefault(space, []).append(dict(rec, address=address))
    return by_space


def coordinator_tokens_all(deadline):
    """--coordinator-tokens: print one JSON line with each space's coordinator token count or null."""
    try:
        by_space = discover_all_terminals(deadline)
        spaces = {}
        for space in sorted(by_space):
            remaining_seconds(deadline)
            terminals = by_space[space]
            raw_records = {t["address"]: _read_raw_record(t["address"]) for t in terminals}
            coordinator = find_coordinator(terminals, raw_records=raw_records, fallback=True)
            spaces[space] = coordinator_display_tokens(coordinator, deadline)
        remaining_seconds(deadline)
        emit({"version": VERSION, "ok": True, "spaces": spaces})
    except _DeadlineExceeded:
        emit({"version": VERSION, "ok": False, "error": "run time limit exceeded"})
        sys.exit(EXIT["failed"])
    except (_ActionError, _ValidationError) as exc:
        emit({"version": VERSION, "ok": False, "error": str(exc)})
        sys.exit(EXIT["failed"])
    except Exception as exc:
        traceback.print_exc(file=sys.stderr)
        emit({"version": VERSION, "ok": False, "error": f"internal error: {type(exc).__name__}"})
        sys.exit(EXIT["failed"])


def discover_terminals(space, deadline):
    """Return live local terminals in `space`, bounded by `deadline`. Raises _ActionError or _DeadlineExceeded."""
    timeout = remaining_seconds(deadline, cap=20)
    code, data, raw = hc("ls", "--json", "--label", f"herdr.space={space}", timeout=timeout)
    if code == 124 and time.monotonic() >= deadline:
        raise _DeadlineExceeded()
    if code != 0 or not isinstance(data, dict) or core_error_kind(data):
        raise _ActionError("could not list herdr-core terminals")
    out = []
    for entry in data.get("terminals") or []:
        address = entry.get("address") if isinstance(entry, dict) else None
        if not core_local(address):
            continue
        timeout = remaining_seconds(deadline, cap=20)
        code, rec, raw = hc("get", address, "--json", timeout=timeout)
        if code == 124 and time.monotonic() >= deadline:
            raise _DeadlineExceeded()
        if code == 3 and core_error_kind(rec) == "not_found":
            continue
        if code != 0 or not isinstance(rec, dict) or core_error_kind(rec):
            raise _ActionError(f"could not read herdr-core terminal {address}")
        if rec.get("state") != "live":
            continue
        got = (rec.get("labels") or {}).get("herdr.space")
        if got == space:
            out.append(dict(rec, address=address))
    return out


def bounded_core_get(target, deadline):
    """Read one local terminal via `hc get`, bounded by `deadline`. Return (state, record_or_error)."""
    if not isinstance(target, str) or not target or target.startswith("-") or not core_local(target):
        return ("remote" if isinstance(target, str) and "/" in target else "error"), str(target)
    timeout = remaining_seconds(deadline, cap=20)
    code, data, raw = hc("get", target, "--json", timeout=timeout)
    if code == 124 and time.monotonic() >= deadline:
        raise _DeadlineExceeded()
    if code == 3 and core_error_kind(data) == "not_found":
        return "not_found", None
    if code != 0 or not isinstance(data, dict) or core_error_kind(data):
        return "error", raw or core_error_kind(data) or f"exit {code}"
    data = dict(data, address=data.get("address") or target)
    if not core_local(data["address"]):
        return "remote", data
    return "ok", data


def _input_usage(usage, keys):
    """Sum integer input-side usage fields (preserving measured 0), or None when unknown/invalid."""
    if not isinstance(usage, dict):
        return None
    seen = False
    total = 0
    for key in keys:
        if key not in usage or usage[key] is None:
            continue
        value = usage[key]
        if type(value) is not int or value < 0:
            return None
        seen = True
        total += value
    return total if seen else None


def _proc_is_agy(pid):
    """True when `PROC_ROOT/<pid>` is `agy`, False when not or gone, None when unreadable."""
    pdir = os.path.join(PROC_ROOT, str(pid))
    try:
        with open(os.path.join(pdir, "comm"), encoding="utf-8", errors="replace") as f:
            if _base_proc(f.read().strip()) == "agy":
                return True
    except (FileNotFoundError, ProcessLookupError):
        pass
    except OSError:
        return None
    try:
        with open(os.path.join(pdir, "cmdline"), "rb") as f:
            argv0 = f.read().split(b"\x00", 1)[0].decode("utf-8", errors="replace")
            if _base_proc(argv0) == "agy":
                return True
    except (FileNotFoundError, ProcessLookupError):
        pass
    except OSError:
        return None
    return False


def _parse_proc_stat(text, pid):
    """Parse (ppid, starttime) from Linux `/proc/<pid>/stat` text, or None if invalid."""
    if ")" not in text:
        return None
    head, tail = text.rsplit(")", 1)
    if "(" not in head or head.split("(", 1)[0].strip() != str(pid):
        return None
    fields = tail.split()
    if len(fields) < 2:
        return None
    try:
        ppid = int(fields[1])
    except ValueError:
        return None
    if ppid < 0:
        return None
    starttime = None
    if len(fields) > 19:
        try:
            starttime = int(fields[19])
        except ValueError:
            return None
    return ppid, starttime


def _proc_stat(pid):
    """Read (ppid, starttime) from `PROC_ROOT/<pid>/stat`, or None when unreadable or invalid."""
    try:
        with open(os.path.join(PROC_ROOT, str(pid), "stat"), encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return None
    return _parse_proc_stat(text, pid)


def _proc_owned_by(pid, tpid, *, deadline=None):
    """Verify `pid` is `tpid` or a descendant of `tpid` via `PROC_ROOT/<p>/stat`.

    Returns `(pid_stat, tpid_stat)` when ownership is established within `PROC_MAX_DEPTH`, else None.
    """
    if deadline is not None:
        remaining_seconds(deadline)
    if pid <= 0 or tpid <= 0:
        return None
    tpid_stat = _proc_stat(tpid)
    if tpid_stat is None:
        return None
    if pid == tpid:
        return tpid_stat, tpid_stat
    pid_stat = _proc_stat(pid)
    if pid_stat is None:
        return None
    cur_ppid = pid_stat[0]
    visited = {pid}
    for _ in range(PROC_MAX_DEPTH):
        if cur_ppid == tpid:
            return pid_stat, tpid_stat
        if cur_ppid <= 0 or cur_ppid in visited:
            return None
        visited.add(cur_ppid)
        st = _proc_stat(cur_ppid)
        if st is None:
            return None
        cur_ppid = st[0]
    return None


def _proc_children(pid, *, deadline=None):
    """Direct child PIDs of `pid` from PROC_ROOT (`task/*/children`, else `<p>/stat` ppid).

    Returns None when the child listing cannot be read completely.
    """
    if deadline is not None:
        remaining_seconds(deadline)
    children = []
    seen = set()
    task_dir = os.path.join(PROC_ROOT, str(pid), "task")
    tids = None
    try:
        tids = os.listdir(task_dir)
    except FileNotFoundError:
        tids = None
    except OSError:
        return None
    if tids:
        read_count = 0
        for idx, tid in enumerate(tids):
            if deadline is not None and (idx & PROC_DEADLINE_CHECK_MASK) == 0:
                remaining_seconds(deadline)
            try:
                with open(os.path.join(task_dir, tid, "children"), encoding="utf-8", errors="replace") as f:
                    text = f.read()
            except FileNotFoundError:
                continue
            except OSError:
                return None
            read_count += 1
            for tok in text.split():
                try:
                    cpid = int(tok)
                except ValueError:
                    return None
                if cpid <= 0:
                    return None
                if cpid not in seen:
                    seen.add(cpid)
                    children.append(cpid)
        if read_count == len(tids):
            return children
        if read_count > 0:
            return None
    try:
        entries = os.listdir(PROC_ROOT)
    except OSError:
        return None
    for idx, name in enumerate(entries):
        if deadline is not None and (idx & PROC_DEADLINE_CHECK_MASK) == 0:
            remaining_seconds(deadline)
        if not name.isdigit():
            continue
        cpid = int(name)
        if cpid <= 0:
            continue
        try:
            with open(os.path.join(PROC_ROOT, name, "stat"), encoding="utf-8", errors="replace") as f:
                text = f.read()
        except (FileNotFoundError, ProcessLookupError):
            continue
        except OSError:
            return None
        parsed = _parse_proc_stat(text, cpid)
        if parsed is None:
            return None
        if parsed[0] == pid and cpid not in seen:
            seen.add(cpid)
            children.append(cpid)
    return children


def _agy_process_pid(terminal, *, deadline=None):
    """Return `(pid, ident)` for the owned `agy` process in `terminal`, or `(None, None)`.

    Prefers `foreground.pid` when it is an `agy` process owned by `terminal.pid` (same PID or
    descendant via `PROC_ROOT/<pid>/stat`). Otherwise looks for a single owned `agy` child of
    `terminal.pid` (or `terminal.pid` itself if it is `agy` with no `agy` children).
    """
    if deadline is not None:
        remaining_seconds(deadline)
    if not PROC_ROOT or not os.path.isdir(PROC_ROOT):
        return None, None
    tpid = _pos_int(terminal.get("pid"))
    if tpid is None:
        return None, None
    fg_pid, _ = _foreground_identity(terminal)
    if fg_pid is not None:
        fg_agy = _proc_is_agy(fg_pid)
        if fg_agy is None:
            return None, None
        if fg_agy:
            ident = _proc_owned_by(fg_pid, tpid, deadline=deadline)
            if ident is not None:
                return fg_pid, ident
            return None, None
    children = _proc_children(tpid, deadline=deadline)
    if children is None:
        return None, None
    agy_children = []
    for idx, cpid in enumerate(children):
        if deadline is not None and (idx & PROC_DEADLINE_CHECK_MASK) == 0:
            remaining_seconds(deadline)
        child_agy = _proc_is_agy(cpid)
        if child_agy is None:
            return None, None
        if child_agy:
            ident = _proc_owned_by(cpid, tpid, deadline=deadline)
            if ident is None:
                return None, None
            agy_children.append((cpid, ident))
    if len(agy_children) == 1:
        return agy_children[0]
    if len(agy_children) > 1:
        return None, None
    if tpid != fg_pid and _proc_is_agy(tpid) is True:
        ident = _proc_owned_by(tpid, tpid, deadline=deadline)
        if ident is not None:
            return tpid, ident
    return None, None


def _agy_presence_id(pid, agy_home, *, deadline=None):
    """Conversation ID from the single open regular presence lock of `pid` in PROC_ROOT, or None."""
    if deadline is not None:
        remaining_seconds(deadline)
    fd_dir = os.path.join(PROC_ROOT, str(pid), "fd")
    try:
        fd_names = os.listdir(fd_dir)
    except OSError:
        return None
    presence_dir = os.path.abspath(os.path.join(agy_home, "presence"))
    try:
        presence_st = os.stat(presence_dir)
    except OSError:
        return None
    if not stat.S_ISDIR(presence_st.st_mode):
        return None
    presence_roots = {os.path.normpath(presence_dir), os.path.realpath(presence_dir)}
    locks = set()
    for idx, name in enumerate(fd_names):
        if deadline is not None and (idx & PROC_DEADLINE_CHECK_MASK) == 0:
            remaining_seconds(deadline)
        fd_path = os.path.join(fd_dir, name)
        try:
            target = os.readlink(fd_path)
        except FileNotFoundError:
            continue
        except OSError:
            return None
        if not os.path.isabs(target):
            continue
        parent, filename = os.path.split(os.path.normpath(target))
        if not filename.endswith(".lock"):
            continue
        if parent not in presence_roots and os.path.realpath(parent) not in presence_roots:
            continue
        try:
            fd_st = os.stat(fd_path)
        except FileNotFoundError:
            continue
        except OSError:
            return None
        if not stat.S_ISREG(fd_st.st_mode):
            continue
        entry_path = os.path.join(presence_dir, filename)
        try:
            entry_st = os.lstat(entry_path)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            return None
        if not stat.S_ISREG(entry_st.st_mode):
            continue
        if (fd_st.st_dev, fd_st.st_ino) != (entry_st.st_dev, entry_st.st_ino):
            continue
        locks.add(filename[:-5])
    if deadline is not None:
        remaining_seconds(deadline)
    if len(locks) != 1:
        return None
    conv_id = next(iter(locks))
    if not conv_id or conv_id in (".", "..") or not AGY_CONV_ID.fullmatch(conv_id):
        return None
    return conv_id


def agy_transcript(terminal, *, deadline=None, verified=False):
    """Resolve the transcript path of a live `agy` terminal via its single open presence lock, or None.
    `verified`: `terminal["pid"]` is the agy process itself, proven by with_agent_pid. It can have another name."""
    if deadline is not None:
        remaining_seconds(deadline)
    if not AGY_HOME or not PROC_ROOT or not os.path.isdir(PROC_ROOT):
        return None
    agy_home = os.path.expanduser(os.fspath(AGY_HOME))
    tpid = _pos_int(terminal.get("pid"))
    if tpid is None:
        return None
    if verified:
        pid, ident = tpid, _proc_owned_by(tpid, tpid, deadline=deadline)
    else:
        pid, ident = _agy_process_pid(terminal, deadline=deadline)
    if pid is None or ident is None:
        return None
    conv_id = _agy_presence_id(pid, agy_home, deadline=deadline)
    if not conv_id:
        return None
    after = _proc_owned_by(pid, tpid, deadline=deadline)
    if after != ident or not (verified or _proc_is_agy(pid) is True):
        return None
    brain_dir = os.path.join(agy_home, "brain")
    transcript = os.path.join(brain_dir, conv_id, _common.AGY_TRANSCRIPT)
    if os.path.islink(transcript) or not os.path.isfile(transcript):
        return None
    expected = os.path.join(os.path.realpath(brain_dir), conv_id, _common.AGY_TRANSCRIPT)
    if os.path.realpath(transcript) != expected:
        return None
    if deadline is not None:
        remaining_seconds(deadline)
    return transcript


def transcript_tokens(path, agent, *, deadline=None):
    """Input-side context token count of the last valid assistant message, or None.

    Claude Code: input_tokens + cache_read_input_tokens + cache_creation_input_tokens.
    Pi: input + cacheRead + cacheWrite.
    agy: input_tokens + cache_read_tokens of the last PLANNER_RESPONSE row with status DONE.
    Preserves a measured zero; returns None when input-side usage is absent or invalid.
    Sidechain and API-error records are ignored before compaction boundaries apply.
    Checks the deadline before, periodically during, and after the scan (local file reads
    are not supervised by a separate thread or process).
    """
    if deadline is not None:
        remaining_seconds(deadline)
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            last = _scan_tokens(f, agent, deadline)
    except OSError:
        last = None
    if deadline is not None:
        remaining_seconds(deadline)
    return last


def _scan_tokens(f, agent, deadline):
    """The count of transcript_tokens from the open text file `f`."""
    last = None
    if agent == "agy":
        keys = ("input_tokens", "cache_read_tokens")
    elif agent in PI_AGENTS:
        keys = ("input", "cacheRead", "cacheWrite")
    else:
        keys = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    for idx, line in enumerate(f):
        if deadline is not None and (idx & 1023) == 0:
            remaining_seconds(deadline)
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(entry, dict):
            continue
        if agent == "agy":
            if entry.get("type") != "PLANNER_RESPONSE" or entry.get("status") != "DONE":
                continue
            last = _input_usage(entry, keys)
            continue
        if entry.get("isSidechain") or entry.get("isApiErrorMessage"):
            continue
        if (entry.get("type") == "compaction"
                or (entry.get("type") == "system" and entry.get("subtype") == "compact_boundary")):
            last = None
            continue
        if entry.get("type") != ("message" if agent in PI_AGENTS else "assistant"):
            continue
        msg = entry.get("message")
        if not isinstance(msg, dict) or msg.get("role") != "assistant":
            continue
        if agent in PI_AGENTS and msg.get("stopReason") in ("aborted", "error"):
            continue
        last = _input_usage(msg.get("usage"), keys)
    return last


def coordinator_context(terminal, deadline):
    """Resolve coordinator transcript path and input-side token count: (path, tokens).

    Claude Code and Pi use ask.core_transcript; agy resolves its single open presence lock under PROC_ROOT.
    """
    if not terminal:
        return None, None
    remaining_seconds(deadline)
    try:
        # No metadata or transcript of a harness that this kit edition lacks is read. core_info reads the harness one
        # time (core_harness: the status app, else the pane record) and reads the sessions file of a Claude Code
        # process only in a kit edition with Claude Code; the check below uses that same harness.
        info = core_info(terminal)
        agent = info.get("agent") or terminal_agent(terminal)
        if foreign_agent(agent):
            return None, None
        if agent == "agy":
            path = agy_transcript(terminal, deadline=deadline)
            remaining_seconds(deadline)
        else:
            path, _, _ = ask.core_transcript(info, None, 0, None, 0, 0)
            remaining_seconds(deadline)
            if not path and agent == "claude":
                tpid = _pos_int(terminal.get("pid"))
                if tpid is not None and tpid != info.get("pid"):
                    path, _, _ = ask.core_transcript(dict(info, pid=tpid), None, 0, None, 0, 0)
                    remaining_seconds(deadline)
    except (OSError, UnicodeError):
        return None, None
    if not path:
        return None, None
    tokens = transcript_tokens(path, agent, deadline=deadline)
    return os.path.realpath(path), tokens


def coordinator_display_tokens(terminal, deadline, saved_tokens=_UNSET):
    """The coordinator count for the meter (--coordinator-tokens) and the dry run only. No real action calls it.

    A Pi coordinator with a `desktop-chat` child record (the chat extension of the Herdr app writes it at each
    session start: app "pi", title the session id, msg the session file) gets the count of that file, also null
    after a compaction. The record counts only with live Pi evidence (_fallback_agent: live `hc` agent metadata and
    a matching foreground program), never with the harness of a saved role record, and not when foreground.argv
    names another agent (_foreground_command_kind). A present record that fails a check of _live_pi_tokens, also a
    null one, gives null, not the saved count. Otherwise the count is the saved count: `saved_tokens`, or
    coordinator_context when it is not given (read only then).
    """
    records = (terminal or {}).get("records")
    agent = _fallback_agent(terminal) if isinstance(records, dict) and PI_LIVE_RECORD in records else None
    if agent in PI_AGENTS and _foreground_command_kind(terminal) in (None, "pi"):
        return _live_pi_tokens(records[PI_LIVE_RECORD], terminal, agent, deadline)
    if saved_tokens is _UNSET:
        _, saved_tokens = coordinator_context(terminal, deadline)
    return saved_tokens


def _live_pi_tokens(live, terminal, agent, deadline):
    """The count of the Pi session file that the live record names, or None when a check fails.

    The file is a regular file (not a link) under `sessions` of a Pi agent directory (_common.pi_agent_dirs), and
    its header has the id of the record and an absolute cwd whose real path is the real path of an absolute cwd of
    the pane (terminal or foreground), never one relative to the helper's own folder. A malformed path gives None
    for this terminal only. Reads that one open file only.
    """
    if not isinstance(live, dict) or live.get("app") != "pi":
        return None
    sid, path = live.get("title"), live.get("msg")
    if (not isinstance(sid, str) or not PI_SESSION_ID.fullmatch(sid) or not isinstance(path, str)
            or not os.path.isabs(path) or "\x00" in path or not path.endswith(".jsonl")
            or ".." in path.split(os.sep)):
        return None
    fg = terminal.get("foreground")
    remaining_seconds(deadline)
    try:
        cwds = {os.path.realpath(c) for c in (terminal.get("cwd"), fg.get("cwd") if isinstance(fg, dict) else None)
                if isinstance(c, str) and os.path.isabs(c)}
        real = os.path.realpath(path)
        try:
            agent_dirs = _common.pi_agent_dirs()
        except RuntimeError:  # Path.resolve before Python 3.13 raises on a profile symlink loop: no trusted roots
            return None
        roots = [os.path.realpath(os.path.join(str(d), "sessions")) for d in agent_dirs]
        if not any(os.path.isdir(r) and os.path.commonpath([real, r]) == r != real for r in roots):
            return None
        named = os.lstat(path)
        if not stat.S_ISREG(named.st_mode):
            return None
        fd = os.open(real, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        with open(fd, encoding="utf-8", errors="replace") as f:
            opened = os.fstat(fd)
            if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (named.st_dev, named.st_ino):
                return None
            line = f.readline(PI_HEADER_MAX + 1)
            if len(line) > PI_HEADER_MAX:
                return None
            header = json.loads(line)
            if (not isinstance(header, dict) or header.get("type") != "session" or header.get("id") != sid
                    or not isinstance(header.get("cwd"), str) or not os.path.isabs(header["cwd"])
                    or os.path.realpath(header["cwd"]) not in cwds):
                return None
            f.seek(0)
            tokens = _scan_tokens(f, agent, deadline)
            # The app accepts only nonnegative JavaScript safe integers.
            return tokens if tokens is not None and 0 <= tokens < 2**53 else None
    except (OSError, ValueError, RecursionError):
        return None
    finally:
        remaining_seconds(deadline)


def format_tokens(tokens):
    if tokens >= 1000:
        return f"{round(tokens / 1000)}K"
    return str(tokens)


def build_preview(launch, roles, tokens, do_handoff, *, empty_space=False, handoff_skip_reason=None, saved_count=False):
    """Build a short human preview line of at most PREVIEW_MAX (120) characters.

    `saved_count` marks the count as the saved one, when the meter shows another count (coordinator_display_tokens).
    """
    if empty_space:
        return "Start: empty space, nothing to do"
    n = len(launch)
    launch_part = f"launch {n} empty terminal{'s' if n != 1 else ''}" if n else ""
    coord_part = ""
    coord_spec = roles.get("coordinator")
    at = f"coordinator at {format_tokens(tokens)}{' saved' if saved_count else ''}" if tokens is not None else ""
    if do_handoff and coord_spec and tokens is not None:
        target = f"{coord_spec['model']} {coord_spec['thinking']}" if "thinking" in coord_spec else coord_spec["model"]
        coord_part = f"{at}, stage handoff to {target}"
    elif coord_spec and handoff_skip_reason:
        if tokens is not None:
            coord_part = f"{at}, no handoff ({handoff_skip_reason})"
        else:
            coord_part = f"no coordinator handoff ({handoff_skip_reason})"
    elif coord_spec:
        if tokens is None:
            coord_part = "coordinator tokens unknown, no handoff"
        else:
            coord_part = f"coordinator at {format_tokens(tokens)}, no handoff"

    if launch_part and coord_part:
        preview = f"Start: {launch_part}; {coord_part}"
    elif launch_part:
        preview = f"Start: {launch_part}"
    elif coord_part:
        preview = f"Start: {coord_part}" if do_handoff else f"Start: nothing to launch; {coord_part}"
    else:
        preview = "Start: nothing to do"

    if len(preview) > PREVIEW_MAX:
        preview = preview[:PREVIEW_MAX - 3] + "..."
    return preview


def plan_space(terminals, roles, deadline, *, space=None):
    """Compute launch plan, skip list, and coordinator handoff details."""
    raw_records = {t["address"]: _read_raw_record(t["address"]) for t in terminals}
    coordinator_tabs = {
        (t.get("labels") or {}).get("herdr.tab")
        for t in terminals
        if _core_role_in_memory(t, raw_records.get(t["address"])) == "coordinator"
        and (t.get("labels") or {}).get("herdr.tab")
    }
    launch = []
    launch_sources = {}
    skip = []
    for t in terminals:
        addr = t["address"]
        role = terminal_tab_role(t, coordinator_tabs)
        if role is None:
            skip.append({"terminal": addr, "role": None, "reason": "outside role tab"})
            continue
        reason = empty_shell_reason(t, record=raw_records.get(addr))
        if reason is not None:
            skip.append({"terminal": addr, "role": role, "reason": reason})
            continue
        config_role = "researcher" if role == "scout" else role
        spec = roles.get(config_role)
        if spec is None:
            skip.append({"terminal": addr, "role": role, "reason": "role on Any"})
            continue
        item = {"terminal": addr, "role": role, "model": spec["model"]}
        if "thinking" in spec:
            item["thinking"] = spec["thinking"]
        if "account" in spec:
            item["account"] = spec["account"]
        term_space = space if space is not None else (t.get("labels") or {}).get("herdr.space")
        if spawn.agy_skip_applies(text_inputs(spec)[0], role, "core", term_space):
            item["agy_skip"] = True
        launch.append(item)
        launch_sources[addr] = t

    coordinator = find_coordinator(terminals, raw_records=raw_records)
    fallback = coordinator is None
    if fallback:
        # A coordinator with no role record: the agent of the first tab (_is_fallback_coordinator), the newest one.
        coordinator = find_coordinator(terminals, raw_records=raw_records, fallback=True)
    token_coordinator = coordinator
    many = False
    if fallback and coordinator:
        # Two or more first-tab fallback candidates (of any harness): suppress both handoff and notice.
        # The newest still gives the token count (matching --coordinator-tokens).
        candidates = {t["address"] for t in terminals if _is_fallback_coordinator(t, raw_records.get(t["address"]))}
        if len(candidates) > 1:
            coordinator, many = None, True
    coord_identity = None
    if coordinator:
        coord_rec = raw_records.get(coordinator["address"])
        coord_identity = {
            "tab": (coordinator.get("labels") or {}).get("herdr.tab") or "",
            "role": None if fallback else _core_role_in_memory(coordinator, coord_rec),
            "fallback": fallback,
            # A fallback coordinator has no valid record: its harness comes from live `hc` agent metadata only.
            "harness": (_fallback_agent(coordinator) if fallback
                        else _core_harness_in_memory(coordinator, coord_rec)),
            # The normalized agent of the selection (terminal_agent), also the top-level `agent` of `hc`: the check
            # before the send compares it (validate_coordinator_reread).
            "agent": (_fallback_agent(coordinator) if fallback
                      else terminal_agent(coordinator, record=coord_rec)),
            "cpid": _coordinator_pid(coordinator),
            "tpid": _pos_int(coordinator.get("pid")),
        }
    coord_transcript, tokens = coordinator_context(token_coordinator, deadline)
    coord_spec = roles.get("coordinator")
    do_handoff = False
    handoff_skip_reason = None
    over_limit = bool(coord_spec) and tokens is not None and tokens > HANDOFF_TOKEN_LIMIT
    if coordinator and over_limit:
        live_harness = coord_identity["harness"]
        if live_harness not in HANDOFF_HARNESSES:
            handoff_skip_reason = f"{live_harness or 'unknown'} cannot hand off"
        else:
            do_handoff = True
    elif many and over_limit:
        handoff_skip_reason = "more than one possible coordinator"
    if handoff_skip_reason:
        coord_addr = (coordinator or token_coordinator)["address"]
        for entry in skip:
            if entry["terminal"] == coord_addr:
                entry["reason"] = f"{entry['reason']}; {handoff_skip_reason}"
                break
        else:
            skip.append({"terminal": coord_addr, "role": "coordinator", "reason": handoff_skip_reason})
    return {
        "launch": launch,
        "launch_sources": launch_sources,
        "skip": skip,
        "coordinator": coordinator,
        "coord_identity": coord_identity,
        "coord_transcript": coord_transcript,
        "tokens": tokens,
        # The terminal of `tokens`, also when two or more fallback candidates clear `coordinator`. Only the dry run
        # reads its display count (coordinator_display_tokens); a real action never does.
        "token_coordinator": token_coordinator,
        "do_handoff": do_handoff,
        "handoff_skip_reason": handoff_skip_reason,
    }


def _validate_roles_config(cfg):
    """Validate the required shape of roles.json before passing it to spawn.py."""
    if not isinstance(cfg, dict):
        raise _ValidationError("invalid roles.json: root must be an object")
    roles = cfg.get("roles")
    if not isinstance(roles, dict):
        raise _ValidationError("invalid roles.json: missing or invalid 'roles' object")
    missing = [role for role in ROLES if role not in roles]
    if missing:
        raise _ValidationError(f"invalid roles.json: missing role(s): {', '.join(missing)}")
    for role_name, entry in roles.items():
        if not isinstance(entry, dict):
            raise _ValidationError(f"invalid roles.json: roles.{role_name} must be an object")
        if entry.get("session") not in ("primary", "subagent"):
            raise _ValidationError(f"invalid roles.json: roles.{role_name}.session must be 'primary' or 'subagent'")
        if entry.get("access") not in ("read", "write"):
            raise _ValidationError(f"invalid roles.json: roles.{role_name}.access must be 'read' or 'write'")
        if not isinstance(entry.get("web"), bool):
            raise _ValidationError(f"invalid roles.json: roles.{role_name}.web must be a boolean")
        if not isinstance(entry.get("focus"), str):
            raise _ValidationError(f"invalid roles.json: roles.{role_name}.focus must be a string")
    if "launch" in cfg and cfg["launch"] is not None and not isinstance(cfg["launch"], dict):
        raise _ValidationError("invalid roles.json: 'launch' must be an object")
    return cfg


def load_roles_config():
    """Load and validate roles.json, converting I/O, UTF-8, JSON, or shape errors into _ValidationError."""
    try:
        cfg = skill_json("roles.json")
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise _ValidationError(f"could not read roles.json: {exc}") from None
    return _validate_roles_config(cfg)


def _validate_catalog():
    """Validate resources.json and optional machine catalog before spawn.build_command loads them."""
    try:
        data = skill_json("resources.json")
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise _ValidationError(f"could not read resources.json: {exc}") from None
    if not isinstance(data, dict):
        raise _ValidationError("invalid resources.json: root must be an object")
    resources = data.get("resources", {})
    if not isinstance(resources, dict) or any(not isinstance(v, dict) for v in resources.values()):
        raise _ValidationError("invalid resources.json: 'resources' must be an object of objects")
    machine_path = spawn._common.MACHINE_CATALOG
    if machine_path and os.path.exists(machine_path):
        try:
            with open(machine_path, encoding="utf-8") as f:
                extra = json.load(f)
        except (OSError, UnicodeError, json.JSONDecodeError):
            return
        if isinstance(extra, dict):
            extra_res = extra.get("resources")
            if extra_res is not None and (not isinstance(extra_res, dict)
                                          or any(not isinstance(v, dict) for v in extra_res.values())):
                raise _ValidationError(f"invalid {machine_path}: 'resources' must be an object of objects")
            extra_launch = extra.get("launch")
            if extra_launch is not None and not isinstance(extra_launch, dict):
                raise _ValidationError(f"invalid {machine_path}: 'launch' must be an object")


def resolve_launch(item, spec, cfg, deadline, target=None):
    """The resolved launch of a plan item with the steps of spawn.py main: apply_table (the table of the run,
    spawn.TABLE) for a table choice, resolve, check_table_account. An exact label is never looked up in the table, as
    before the table. `target`: the words `<harness> <model> [<thinking>]` of a handoff command for the new
    coordinator (item role "coordinator"), resolved as spawn.py gets them from handoff.py, with apply_table. A refusal
    raises _ValidationError; the run resolves each launch before the first launch."""
    if target is None:
        harness, model, thinking = text_inputs(spec)
        account, table_step = item.get("account"), spec.get("table") is not None
    else:
        words = target.split()
        account = handoff.ROLES_ACCOUNTS.get(words[0])
        harness, model, thinking = "claude" if account else words[0], words[1], (words[2:] or [None])[0]
        table_step = True
    opts = {"harness": harness, "role": item["role"], "account": account, "model": model,
            "thinking": thinking, "interactive": False, "strict": False}
    _validate_catalog()  # a bad catalog keeps its own error, before the lookups of the model
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err):
            if table_step:
                opts = spawn.apply_table(opts)
            # Compute model lookup budget right at the lookup call.
            lookup_timeout = remaining_seconds(deadline, cap=60)
            resolved = spawn.resolve(opts, cfg, lookup_timeout=lookup_timeout)
            spawn.check_table_account(resolved, account is not None)
            remaining_seconds(deadline)
    except SystemExit as exc:
        if time.monotonic() >= deadline:
            raise _DeadlineExceeded() from None
        msg = err.getvalue().strip() or (str(exc.code) if isinstance(exc.code, str) else f"spawn builder exit {exc.code}")
        raise _ValidationError(msg) from None
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise _ValidationError(f"could not build launch command: {exc}") from None
    return resolved


def _terminal_cwd(terminal):
    """The working directory reported for `terminal` (foreground first, then terminal), or None."""
    fg = terminal.get("foreground")
    return (fg.get("cwd") if isinstance(fg, dict) else None) or terminal.get("cwd") or None


def build_shell_launch(terminal, item, resolved, cfg, seen_terminals, deadline, *, space=None, extra=()):
    """Build the shell command line for launching the resolved agent `resolved` (resolve_launch) using spawn.py's
    shared builder.

    Sets item["harness"], item["name"], item["session"], item["program"] (the executable that the command starts),
    and item["agy_skip"] = True when the per-space agy_skip switch applied; for agy, build_command writes the role
    prompt file of `name`.
    """
    name = make_name(core_project(terminal), item["role"], seen_terminals)
    item["harness"], item["name"] = resolved["harness"], name
    seen_terminals.append({"name": name})
    launch_space = space if space is not None else (terminal.get("labels") or {}).get("herdr.space")
    term_cwd = _terminal_cwd(terminal)
    if term_cwd is not None:
        cwd = term_cwd
    elif spawn.agy_skip_applies(resolved["harness"], resolved["role"], "core", launch_space,
                                session=resolved.get("session")):
        cwd = None
    else:
        try:
            cwd = os.getcwd()
        except OSError as exc:
            raise _ValidationError(f"could not determine working directory: {exc}") from None
    _validate_catalog()
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err):
            remaining_seconds(deadline)
            executable, _, argv = spawn.build_command(
                resolved, cfg, name, cwd, extra=extra, write=True, backend="core", space=launch_space
            )
            item["session"] = resolved["session"]
            item["program"] = executable
            if resolved.get("agy_skip"):
                item["agy_skip"] = True
            else:
                item.pop("agy_skip", None)
    except SystemExit as exc:
        if time.monotonic() >= deadline:
            raise _DeadlineExceeded() from None
        msg = err.getvalue().strip() or (str(exc.code) if isinstance(exc.code, str) else f"spawn builder exit {exc.code}")
        raise _ValidationError(msg) from None
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise _ValidationError(f"could not build launch command: {exc}") from None
    return shlex.join(argv)


HANDOFF_TASK_ROLES = ("researcher", "worker", *REVIEWER_SLOTS)


# ---------------------------------------------------------------------------
# The texts of the role choices: the role models line, the value of the notice record, the `roles=` value and the
# target of the handoff command. Each choice has one form in a text: a table choice the name of its row, an exact choice
# its exact launch. With a valid model table, the helper reads each text back with the reader of the new coordinator
# (spawn.py, handoff.py) before it uses the text, and compares each choice (choice_key: the launch, the row and the
# kind of account) and its row with those that it resolved from the saved choice itself.
# ---------------------------------------------------------------------------
def launch_row(table, launch):
    """The name of the one row of `table` that gives the final launch `launch` (spawn.effective) on one of its accounts,
    at one of its levels or with no level; None when no row or more than one row gives it. An exact ID that more than
    one row gives names no row: the helper does not pick one of them."""
    rows = set()
    for row in (table or {}).get("rows", []):
        if row["harness"] != launch[0]:
            continue
        for account in row["accounts"]:
            hits = (model_table.row_launch(table, row, account=account, thinking=level)
                    for level in (None, *row["thinking"]))
            if any(spawn.effective(dict(hit, account=hit["claude_account"])) == launch for hit in hits):
                rows.add(row["alias"])
    return rows.pop() if len(rows) == 1 else None


def choice_key(table, inputs, fixed):
    """The key of a role choice: what the owner chose, not only the launch of today. The one compare of choices of the
    helper: the equal-skip of the Start notice and the check that a recorded notice is still the newest source
    (notice_still_newest), and the read-back of each text (guarded_text: the roles= value of a planned handoff, the
    notice record, the role models line, the handoff target).

    `inputs`: resolved role inputs (spawn.effective takes them; `table`: the launch of a row of the model `table`).
    `fixed`: the choice names its account (an --account, or claude1 to claude3).
    - ("follows", row, final launch): a name of a row with more than one account, with no account. Each launch takes
      the active account of the row, so this choice never equals a fixed account with the same launch today.
    - ("fixed", row, final launch): each other choice: an exact model ID, a name with its account, a name of a row with
      one account. The row of a name is its row; the row of an exact ID is the one row that gives its launch
      (launch_row), else None. So two rows with the same launch differ, and a name and its exact inputs stay equal
      where one row gives the launch: `--account 2 --model opus5.6medium` and its exact inputs, `slughigh` and
      `slug-model-high`. An exact ID that more than one row gives equals none of their names."""
    hit = inputs.get("table")
    launch = spawn.effective(inputs)
    if hit is not None and not fixed and len(hit["accounts"]) > 1:
        return "follows", hit["row"], launch
    return "fixed", (hit["row"] if hit is not None else launch_row(table, launch)), launch


def inputs_key(table, inputs):
    """choice_key of role inputs as a reader of spawn.py gave them, resolved with `table` as the role models check of
    spawn.py resolves them (model_table.normalize_inputs); ("unusable", text, cause) for inputs that do not resolve."""
    resolved = model_table.normalize_inputs(table, inputs)
    if resolved.get("unusable"):
        return "unusable", resolved.get("model"), resolved["unusable"]
    return choice_key(table, resolved, fixed=bool(inputs.get("account")))


def _key_and_row(inputs, fixed):
    """(choice_key, row) of resolved role inputs with the model table of the run: the row is (row name, account) of the
    table row of the inputs (`table`), else None. A text keeps the name of a table choice also where choice_key gives
    its exact ID the same key (one row gives the launch): only a name gets the checks of the row in spawn.py
    (check_table_account: the login, the quota)."""
    hit = inputs.get("table")
    return choice_key(run_table()[0], inputs, fixed), ((hit["row"], hit["account"]) if hit else None)


def launch_key(spec):
    """(choice_key, row) of a role choice of the payload, from the saved choice itself: a table choice gives its row
    on the active account (model_table.row_launch) with no account of its own, an exact choice gives map_label with
    the account of the entry and no row."""
    choice = spec.get("table")
    if choice is not None:
        hit = model_table.row_launch(run_table()[0], choice["row"], thinking=choice["thinking"])
        return _key_and_row({"harness": hit["harness"], "account": hit["claude_account"], "model": hit["model"],
                             "thinking": hit["thinking"], "table": hit}, fixed=False)
    harness, model, thinking = map_label(spec["model"], spec.get("thinking"))
    return _key_and_row({"harness": harness, "account": spec.get("account"), "model": model, "thinking": thinking},
                        fixed=True)


def text_form(spec):
    """The form of a role choice in a text, (harness, account, model, thinking, named): the table name of a table
    choice (None when its row has no label shape), else the exact model of map_label with the account of the entry.
    A table choice never gets the exact launch of its row: that text would drop the checks of the row."""
    choice = spec.get("table")
    if choice is None:
        harness, model, thinking = map_label(spec["model"], spec.get("thinking"))
        return harness, spec.get("account"), model, thinking, False
    return (choice["harness"], None, choice["name"], choice["thinking"], True) if choice["label"] else None


def read_launch(inputs):
    """(choice_key, row) of role inputs that a reader of spawn.py gave, normalized as the role models check of
    spawn.py does (model_table.normalize_inputs); None for no inputs or inputs that do not resolve."""
    if not inputs:
        return None
    resolved = model_table.normalize_inputs(run_table()[0], inputs)
    return None if resolved.get("unusable") else _key_and_row(resolved, fixed=bool(inputs.get("account")))


def _quiet(step):
    """The value of `step()`, or None when it exits (the `fail` of spawn.py or handoff.py), with its output kept out."""
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            return step()
    except SystemExit:
        return None


def guarded_text(roles, keys, part, join, read, what):
    """The text that `join` makes of `part(key, text_form)` for each key of `keys`, checked with `read` (the reader of
    the new coordinator: text -> {key: (choice_key, row) or None}).

    `part` raises _Unwritable for a form that the text cannot hold; that comes first. Then each choice must read back
    as the same choice and its row (launch_key: choice_key, so a fixed account stays fixed and a name that follows
    the active account stays a name that follows); else, and for a table choice whose row has no label shape, this
    raises _ValidationError, and there is no text. The guard changes no form: a choice that does not read back changes
    no other choice. With no valid model table, each choice gives its exact model, as before the table, with no
    read-back."""
    table, _ = run_table()
    forms = {key: text_form(roles[key]) for key in keys}
    if table is None:
        return join([part(key, forms[key]) for key in keys])
    parts = {key: part(key, form) for key, form in forms.items() if form is not None}
    for key in keys:
        if forms[key] is None:
            raise _ValidationError(f"the {key} choice {roles[key]['model']} cannot go into {what}: its row has a name "
                                   "with no label shape")
    text = join([parts[key] for key in keys])
    back = read(text) or {}
    for key in keys:
        want = launch_key(roles[key])
        if back.get(key) != want:
            launch = spawn.shown_inputs(dict(zip(("harness", "account", "model", "thinking"), want[0][-1])))
            cause = (f"the name of its row {want[1][0]} back as that row ({launch}), and its exact launch would drop "
                     "the checks of the row" if want[1] else f"its exact launch back as that launch ({launch})")
            raise _ValidationError(f"the {key} choice {roles[key]['model']} cannot go into {what}: the readers of the "
                                   f"new coordinator do not read {cause}")
    return text


def read_record_value(value):
    """{key: (choice_key, row)} of the value of the notice record as spawn.py reads it (spawn.value_roles, the reader
    of notice_record_source)."""
    return {key: read_launch(inputs) for key, inputs in (spawn.value_roles(value) or {}).items()}


def _section_launches(parsed):
    """{key: (choice_key, row)} of the section of the handoff file that handoff.py writes for `parsed`."""
    return {key: read_launch(inputs) for key, inputs in (spawn.section_roles(handoff.roles_section(parsed)) or {}).items()}


def read_handoff_value(value):
    """{key: (choice_key, row) or None} of a `roles=` value as the new coordinator reads it after the handoff:
    handoff.parse_roles, the section of the handoff file (handoff.roles_section), spawn.section_roles.

    Where parse_roles refuses the whole value, each part is read on its own: a part that it refuses reads as None, and
    each other part keeps its reading. Where each part reads on its own and the whole value does not, each key reads
    as None: the value as a whole must read."""
    parsed = _quiet(lambda: handoff.parse_roles(value))
    if parsed is not None:
        return _section_launches(parsed)
    out = {}
    for one in value.split(","):
        parsed = _quiet(lambda one=one: handoff.parse_roles(one))
        out.update(_section_launches(parsed) if parsed is not None else {one.split(":")[0]: None})
    return out if None in out.values() else dict.fromkeys(out)


def notice_keys(roles):
    """The keys of a role models notice: the task roles of the payload, after the coordinator when it is set; [] with
    no task role. The coordinator goes first: a reader of before that part skips it there, and refuses the line when
    the part follows a task role."""
    keys = [role for role in HANDOFF_TASK_ROLES if role in (roles or {})]
    return ["coordinator", *keys] if keys and "coordinator" in roles else keys


def roles_value(roles, keys, read, what):
    """`<role>:<harness>:<model>[:<thinking>],...` for the roles `keys` of the payload (guarded_text with `read`), or
    None with no key.

    A reviewer slot is its key (reviewer2 to reviewer4); a claude choice with an account has the harness field claude1,
    claude2 or claude3, as handoff.py --roles and spawn.value_roles read it. A table choice gives the harness and the
    name of its row, for example reviewer:pi:astra:medium."""
    if not keys:
        return None

    def part(role, form):
        harness, account, model, thinking, _ = form
        fields = [role, harness + (account or ""), *(f for f in (model, thinking) if f)]
        for field in fields:
            if not field or any(ch in field for ch in " ,:\t\n"):
                raise _Unwritable(f"cannot pass the {role} choice to the handoff: bad value {field!r}")
        return ":".join(fields)

    return guarded_text(roles, keys, part, ",".join, read, what)


def handoff_roles_value(roles):
    """The `roles=` value of the handoff command (roles_value), read back as the new coordinator reads it after the
    handoff (read_handoff_value), or None."""
    keys = [role for role in HANDOFF_TASK_ROLES if role in (roles or {})]
    return roles_value(roles, keys, read_handoff_value, "the roles= value")


def notice_value(roles):
    """The value of the notice record of a role models notice (roles_value), read back as spawn.py reads the record
    (read_record_value), or None."""
    return roles_value(roles, notice_keys(roles), read_record_value, "the notice record")


def read_target(text):
    """{"coordinator": (choice_key, row)} of the target `<harness> <model> [<thinking>]` of a handoff command as
    spawn.py reads it from handoff.py: claude1 to claude3 give --account, then apply_table (the step of spawn.py main
    for --model)."""
    words = text.split()
    if len(words) not in (2, 3):
        return {}
    account = handoff.ROLES_ACCOUNTS.get(words[0])
    opts = _quiet(lambda: spawn.apply_table({"harness": "claude" if account else words[0], "account": account,
                                             "model": words[1], "thinking": words[2] if len(words) == 3 else None}))
    return {"coordinator": _key_and_row(opts, fixed=bool(account))} if opts is not None else {}


def handoff_target(coord_spec):
    """The target `<harness> <model> [<thinking>]` of the handoff command for the coordinator choice (guarded_text).

    The agy slug of an exact model carries the effort (gemini-4-neon-<effort>), so the target gives no second level. A
    table name gives its level as its own argument, also for agy (`agy neon high`): spawn.py builds the slug of the row
    from the level."""
    def part(_, form):
        harness, account, model, thinking, named = form
        words = [harness + (account or ""), model, *([thinking] if thinking and (harness != "agy" or named) else [])]
        if (account and harness != "claude") or any(not w or any(ch.isspace() for ch in w) for w in words):
            raise _Unwritable(f"cannot pass the coordinator choice to the handoff: bad value {' '.join(words)!r}")
        return " ".join(words)

    return guarded_text({"coordinator": coord_spec}, ["coordinator"], part, lambda parts: " ".join(parts),
                        read_target, "the target of the handoff command")


def handoff_command(coord_harness, coord_spec, roles=None):
    """Build the slash command matching handoff_coordinator.md: <prefix> <harness> <model> [<thinking>] [roles=...].

    `roles` is the validated payload roles; the task-role choices go into one `roles=` argument (handoff_roles_value),
    after the target (handoff_target)."""
    # The harness check of the automatic handoff (handoff_plan): a harness that this edition lacks cannot hand off.
    if coord_harness not in HANDOFF_HARNESSES:
        raise _ValidationError(f"unsupported coordinator harness for handoff: {coord_harness or 'unknown'}")
    if coord_harness == "claude":
        prefix = CLAUDE_HANDOFF_PREFIX
    elif coord_harness in (*PI_AGENTS, "agy"):
        prefix = PLAIN_HANDOFF_PREFIX
    else:
        raise _ValidationError(f"unsupported coordinator harness for handoff: {coord_harness or 'unknown'}")
    parts = [prefix, handoff_target(coord_spec)]
    value = handoff_roles_value(roles)
    if value:
        parts.append(f"roles={value}")
    return " ".join(parts)


def answer_handoff_command(plan, roles):
    """The handoff command for the `handoff_command` field of the answer, whatever the token count, or None."""
    if not plan["coordinator"] or "coordinator" not in roles:
        return None
    # The selection also takes the top-level `agent` of `hc` (terminal_agent); the harness of the identity does not.
    harness = plan["coord_identity"]["harness"] or terminal_agent(plan["coordinator"], record=None)
    try:
        return handoff_command(harness, roles["coordinator"], roles)
    except _ValidationError:
        return None


NOTICE_RULES = ("Start each pane of these roles with these inputs. They come before the local models file and before your "
                "memory of earlier defaults. A later word of the owner for one task or one role comes before them. A role "
                "that this line does not name uses the request or the local models file. No reply is needed; continue "
                "your work.")
# The words after a role in the line (spawn.NOTICE_PART reads them).
NOTICE_NOTES = {"coordinator": " (next handoff)", "researcher": " (also scout)"}
# The sentence of a notice that names a reviewer slot 2 to 4.
SLOT_RULE = ("The reviewer is slot 1, the main reviewer with the merge gate; reviewer2 to reviewer4 are the filled "
             "reviewer slots 2 to 4, the members of a council.")


def read_notice(line):
    """{key: (choice_key, row)} of a role models line as spawn.py reads it (spawn.notice_roles)."""
    return {key: read_launch(inputs) for key, inputs in (spawn.notice_roles(line) or {}).items()}


def role_models_notice(roles, *, prefix=START_NOTICE_PREFIX):
    """The one-line role models notice for the roles of the payload (notice_keys), or None with no task role. A table
    choice gives the name of its row; a line in which it does not read back raises _ValidationError (guarded_text)."""
    keys = notice_keys(roles)
    if not keys:
        return None
    slots = any(slot in roles for slot in EXTRA_SLOTS)

    def part(role, form):
        harness, account, model, thinking, _ = form
        inputs = (f"--harness {harness}" + (f" --account {account}" if account else "") + f" --model {model}"
                  + (f" --thinking {thinking}" if thinking else ""))
        return f"{role}{NOTICE_NOTES.get(role, '')}: {inputs}"

    def join(parts):
        return (f'{prefix} The owner chose these role models in the window "Role models": '
                + "; ".join(parts) + ". " + NOTICE_RULES + (" " + SLOT_RULE if slots else ""))

    return guarded_text(roles, keys, part, join, read_notice, "the role models line")


def copy_text(roles):
    """The `role_models_text` of a dry run (the Copy text), or None with no task role or a choice that cannot go into
    the line. The Copy text and `start_refusal` are independent: start_refusal names such a choice only when the run
    sends a text with it (plan_notice, a planned handoff)."""
    try:
        return role_models_notice(roles, prefix=COPY_NOTICE_PREFIX)
    except _ValidationError:
        return None


def _notice_record_path():
    return os.path.join(_result_folder(), NOTICE_RECORD)


def read_notice_record():
    """The notice record as a map of entries newer than RESULT_KEEP_SECONDS; {} when it cannot be read."""
    try:
        with open(_notice_record_path(), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    cutoff = time.time() - RESULT_KEEP_SECONDS
    return {k: v for k, v in data.items()
            if isinstance(v, dict) and isinstance(v.get("time"), (int, float)) and v["time"] >= cutoff}


def notice_already_sent(address, value, cpid, tpid, data=None):
    """The newest entry of this address when it holds this value and both PIDs, whatever the outcome of that send, else
    None. `data` is a record that the caller has read; without it, this reads the record."""
    entry = (read_notice_record() if data is None else data).get(address)
    return entry if (isinstance(entry, dict) and spawn.record_value(entry) == value and cpid is not None
                     and tpid is not None and entry.get("pid") == cpid and entry.get("tpid") == tpid) else None


def notice_key(entry):
    """The identity of an entry of the notice record; () for no entry."""
    return (entry.get("id"), entry.get("time")) if isinstance(entry, dict) else ()


@contextlib.contextmanager
def _locked_notice_record():
    """Yield the notice record for one change and write it back, all under one lock: a Start or a send of another space
    or terminal never loses its entry. An OSError (LedgerError: no lock in NOTICE_LOCK_SECONDS) changes nothing."""
    with _common.locked_file(_result_folder(), "notice-last.lock", "lock of the notice record", NOTICE_LOCK_SECONDS):
        data = read_notice_record()
        yield data
        _write_private(_notice_record_path(), data)


def write_notice_record(address, value, cpid, tpid, seen=None):
    """Add the entry of a notice that this run sends; return the id of the send, for settle_notice_record.

    `seen` is the notice_key of the newest entry at the plan. When the newest entry is another one by now and holds the
    same value and PIDs, another Start has the send: this adds nothing and returns that entry (a dict). The check and
    the new entry are under one lock, so of two Starts at once only one sends.

    The key `older` holds the earlier entries of the same process and terminal, the newest first: a send among them
    can still fail, and for a harness with no transcript (agy) they are the only source of the last coordinator choice
    (spawn.notice_record_source). It keeps NOTICE_OLDER entries with a coordinator choice and as many without one, so
    notices with only task roles never push the choice out.

    With no lock or on another OSError the record stays as it was and the notice goes out all the same: a later Start
    with the same choices sends it again, and the older coordinator choice stays in force for an agy handoff."""
    own, tasks = value.split(",", 1) if value.startswith("coordinator:") else (None, value)
    entry = {"id": os.urandom(8).hex(), "value": tasks, **({"coordinator": own} if own else {}),
             "pid": cpid, "tpid": tpid, "time": time.time()}
    other = None
    with contextlib.suppress(OSError), _locked_notice_record() as data:
        if seen is not None and notice_key(data.get(address)) != seen:
            other = notice_already_sent(address, value, cpid, tpid, data)
        if other is None:
            same = [e for e in spawn.record_entries(data.get(address)) if (e.get("pid"), e.get("tpid")) == (cpid, tpid)]
            groups = [[e for e in same if ("coordinator" in e) == named][:NOTICE_OLDER] for named in (True, False)]
            data[address] = dict(entry, older=[e for e in same if e in groups[0] or e in groups[1]])
    return other or entry["id"]


def remove_notice_record(address, send_id):
    """Remove the entry of the send `send_id`, wherever it stands; the newest entry that is left takes the first place.

    For a notice that was known not to be sent (a refused recheck, an open panel, a refusal of `hc send`, a background terminal
    that did not start), so that the next Start with the same choices plans the notice again. With no lock or on
    another OSError the entry stays, as after an unknown outcome."""
    with contextlib.suppress(OSError), _locked_notice_record() as data:
        left = [e for e in spawn.record_entries(data.pop(address, None)) if e.get("id") != send_id]
        if left:
            data[address] = dict(left[0], older=left[1:])


def save_notice_outcome(address, send_id, outcome):
    """Write the outcome of the send `send_id` (NOTICE_OUTCOMES) into its entry, wherever it stands, for the next Start
    with the same choices (notice_outcome). With no lock or on another OSError the entry stays with no outcome."""
    with contextlib.suppress(OSError), _locked_notice_record() as data:
        entry = data.get(address)
        older = entry.get("older") if isinstance(entry, dict) else None
        for e in (entry, *(older if isinstance(older, list) else ())):
            if isinstance(e, dict) and e.get("id") == send_id:
                e["outcome"] = outcome


def settle_notice_record(address, send_id, outcome):
    """Bring the outcome of the send `send_id` into the record: "ok" and "unknown" (the line can have arrived) stay in
    its entry; with "not_delivered" and "error" certainly nothing was typed, so the entry goes."""
    if outcome in NOTICE_OUTCOMES:
        save_notice_outcome(address, send_id, outcome)
    else:
        remove_notice_record(address, send_id)


def notice_outcome(entry):
    """The outcome of the send of a record entry, "ok" or "unknown". "unknown" for an entry with no other word: an entry
    of an earlier version, a send that still runs, or one whose program ended before it could write."""
    outcome = entry.get("outcome")
    return outcome if outcome in NOTICE_OUTCOMES else "unknown"


def emit_already_sent(address, outcome):
    """The stdout line of a Start that sends nothing, because an equal send has the entry of the record."""
    emit({"version": VERSION, "action": "role_models", "terminal": address, "ok": True, "skipped": "already_sent",
          "outcome": outcome})


def notice_still_newest(plan, value, entry):
    """True when the notice `value` of the coordinator, recorded in `entry`, is still the role models source in force
    for spawn.py: no newer role models line in the transcript of the coordinator gives another choice (choices_key). A
    pasted name that follows the active account is another choice than a fixed account with the same launch today,
    and the reverse.

    spawn.py reads no agy transcript, so for agy the record stays the newest source. A Claude Code or Pi coordinator
    whose transcript cannot be read gives False: a newer paste cannot be ruled out."""
    if (plan.get("coord_identity") or {}).get("harness") == "agy":
        return True
    path = plan.get("coord_transcript")
    # One snapshot of the model table for the parse and the comparison. A table that is not valid compares the
    # inputs as written (spawn.py refuses each launch with it anyway).
    try:
        table = model_table.load()
    except model_table.TableError:
        table = None
    saved, spawn.TABLE = spawn.TABLE, table
    try:
        lines = spawn.transcript_sources(path) if path else None
        if lines is None:
            return False
        recorded = spawn.value_roles(value)
        newest = spawn.newest_source([*lines, {"time": entry.get("time"), "roles": recorded}])
    finally:
        spawn.TABLE = saved
    return choices_key(table, newest["roles"]) == choices_key(table, recorded)


def choices_key(table, roles):
    """{role: inputs_key} of the role inputs of a source, each name of the model table resolved with `table`."""
    return {role: inputs_key(table, inputs) for role, inputs in (roles or {}).items()}


def plan_notice(plan, roles):
    """The role models notice of a plan: None, {"skip": reason}, {"refusal": reason}, {"already_sent": outcome} or
    {"value": ..., "text": ..., "seen": notice_key of the newest entry, for write_notice_record}.

    A notice needs a live coordinator, no handoff and one or more task roles. A choice that the value of the notice
    record cannot hold (_Unwritable) skips the notice, as before the model table. A value or a line that does not read
    back gives the refusal (start_refusal): the run sends no notice that drops a row or reads as another launch. An
    equal entry in the record gives "already_sent" (notice_outcome) only while that notice is still the role models
    source in force (notice_still_newest): after a paste of another choice, also one with the same launch today and the
    other kind of account (fixed, or a name that follows the active account), the same Start sends its notice again."""
    coordinator = plan["coordinator"]
    if not coordinator or plan["do_handoff"]:
        return None
    try:
        value = notice_value(roles)
    except _Unwritable as exc:
        return {"skip": f"role models notice not sent: {exc}"}
    except _ValidationError as exc:
        return {"refusal": str(exc)}
    if not value:
        return None
    ident = plan["coord_identity"]
    data = read_notice_record()  # one read for the value, the PIDs, the time and the outcome
    entry = notice_already_sent(coordinator["address"], value, ident["cpid"], ident["tpid"], data)
    if entry and notice_still_newest(plan, value, entry):
        return {"already_sent": notice_outcome(entry)}
    try:
        return {"value": value, "text": role_models_notice(roles), "seen": notice_key(data.get(coordinator["address"]))}
    except _ValidationError as exc:
        return {"refusal": str(exc)}


def validate_launch_reread(state, fresh, space, orig_tab, orig_fg, role, raw_record, *, orig_cwd=None):
    """In-memory pre-send check on `fresh` for a launch target; return None if eligible, else a skip reason.

    Runs immediately after the final `hc get` using only in-memory data (`raw_record` was read
    from disk before `hc get`). Lowers the risk of typing into a moved or occupied terminal, but
    is no proof: herdr-core has no shell-prompt check at delivery time, and delivery is best
    effort by the owner's decision.
    """
    if state != "ok" or not isinstance(fresh, dict):
        return "terminal is no longer available"
    labels = fresh.get("labels") or {}
    if labels.get("herdr.space") != space:
        return "terminal moved to another space"
    fresh_tab = labels.get("herdr.tab") or ""
    if not fresh_tab or fresh_tab != orig_tab:
        return "terminal moved to another tab"
    if role != "coordinator" and core_role_tab(labels, role) != fresh_tab:
        return "terminal moved to another role tab"
    shell_err = empty_shell_reason(fresh, record=raw_record)
    if shell_err is not None:
        return shell_err
    if _foreground_identity(fresh) != orig_fg:
        return "terminal foreground changed before launch"
    if orig_cwd is not None and _terminal_cwd(fresh) != orig_cwd:
        return "terminal working directory changed before launch"
    return None


def validate_coordinator_transcript(orig_transcript, fresh_transcript, fresh_tokens):
    """Return None if the coordinator transcript is unchanged and still above 200000 tokens, else a skip reason."""
    if not fresh_transcript or fresh_transcript != orig_transcript:
        return "coordinator transcript changed before handoff"
    if fresh_tokens is None or fresh_tokens <= HANDOFF_TOKEN_LIMIT:
        return "coordinator token count is no longer above 200000"
    return None


def validate_coordinator_reread(state, fresh, space, orig_identity, raw_record):
    """In-memory pre-send metadata check on `fresh` for a handoff target; return None if eligible, else a skip reason.

    Runs immediately after the final `hc get` and reads no state file (pane record, job file, transcript)
    afterward: `raw_record` was read from disk before `hc get` and `orig_identity` was cached at plan time.
    Lowers race risk only: herdr-core has no session-identity check at delivery time (the stage gives
    it only the conditions of stage_conditions), and delivery is best effort by the owner's decision.
    """
    if state != "ok" or not isinstance(fresh, dict) or fresh.get("state") != "live":
        return "coordinator terminal is no longer live"
    labels = fresh.get("labels") or {}
    if labels.get("herdr.space") != space:
        return "coordinator terminal moved to another space"
    orig_tab = orig_identity["tab"]
    fresh_tab = labels.get("herdr.tab") or ""
    agent = terminal_agent(fresh, record=raw_record)
    if orig_identity.get("fallback"):
        # A fallback coordinator: still the first-tab agent with a supported live harness and a matching
        # foreground program, no role label, no valid record (even roleless) and no task role, with the same harness.
        if not fresh_tab or fresh_tab != orig_tab:
            return "coordinator terminal moved to another role tab"
        harness = _fallback_agent(fresh)
        if not harness or harness != orig_identity["harness"]:
            return "coordinator agent changed before handoff"
        if not _is_fallback_coordinator(fresh, raw_record):
            return "coordinator terminal got a role or left the first tab before handoff"
    elif (not fresh_tab or fresh_tab != orig_tab
            or orig_identity["role"] != "coordinator"
            or _core_role_in_memory(fresh, raw_record) != "coordinator"):
        return "coordinator terminal moved to another role tab"
    elif (not agent or agent != orig_identity["agent"]
            or _core_harness_in_memory(fresh, raw_record) != orig_identity["harness"]):
        # The normalized agent of the plan and of this read, also a top-level `agent` of `hc` with no status app and no
        # record. The plan selects no agent of a harness that this kit edition lacks (find_coordinator), so such an
        # agent now is another agent and gets nothing too.
        return "coordinator agent changed before handoff"
    orig_cpid = orig_identity["cpid"]
    orig_tpid = orig_identity["tpid"]
    if (orig_cpid is None or _coordinator_pid(fresh) != orig_cpid
            or orig_tpid is None or _pos_int(fresh.get("pid")) != orig_tpid):
        return "coordinator session PID changed before handoff"
    return None


def coordinator_prompt_state(terminal):
    """Return (True, state) when the coordinator sits at its prompt, else (False, refusal reason).

    At the prompt: status `idle` or `done`, or `working` with a message that ends in " still running"
    and at least one working child record (a completed turn that waits only for background work).
    """
    status = terminal.get("status") or {}
    state = status.get("state")
    if state in ("idle", "done"):
        return True, state
    shown = state.strip() if isinstance(state, str) and state.strip() else "missing"
    if state == "working":
        msg = status.get("msg")
        records = terminal.get("records")
        # `hc get` gives a child record as an object ({"state": "working", ...}) or as its bare state string.
        background = isinstance(records, dict) and any(
            (r.get("state") if isinstance(r, dict) else r) == "working" for r in records.values())
        if isinstance(msg, str) and msg.endswith(AWAITED_SUFFIX) and len(msg) > len(AWAITED_SUFFIX) and background:
            return True, state
        return False, "runs a turn (status working); wait for the end of the turn and press Start again"
    if state == "blocked":
        return False, "status is blocked; answer the question in the terminal and press Start again"
    return False, f"status is {shown}; look at the terminal and press Start again"


def _check_fallback_sole_in_space(address, space, deadline):
    """Confirm `space` still has no explicit coordinator and `address` is its sole fallback candidate.

    Return None if eligible, else a skip reason. Raises _ActionError or _DeadlineExceeded on core failure.
    """
    terminals = discover_terminals(space, deadline)
    raw_records = {t["address"]: _read_raw_record(t["address"]) for t in terminals}
    # Of each harness: an explicit coordinator of a harness that this kit edition lacks owns the space too.
    if _explicit_coordinators(terminals, raw_records):
        return "an explicit coordinator appeared in the space before handoff"
    candidates = {t["address"] for t in terminals if _is_fallback_coordinator(t, raw_records.get(t["address"]))}
    if len(candidates) > 1:
        return "more than one possible coordinator"
    if candidates != {address}:
        return "coordinator terminal is no longer the sole fallback coordinator"
    return None


def _check_explicit_owner_in_space(address, space, deadline):
    """Confirm that `address` is still the owner of `space`: the newest explicit coordinator of each harness.

    A newer explicit coordinator (also one of a harness that this kit edition lacks) or the loss of the role takes
    the space from the planned terminal. Return None if it still owns the space, else a skip reason. Raises
    _ActionError or _DeadlineExceeded on core failure.
    """
    terminals = discover_terminals(space, deadline)
    raw_records = {t["address"]: _read_raw_record(t["address"]) for t in terminals}
    owner = find_coordinator(terminals, raw_records=raw_records)
    if owner is None or owner["address"] != address:
        return "coordinator terminal no longer owns the space"
    return None


def coordinator_verdict(state, fresh, space, ident, raw_record):
    """The in-memory checks on a fresh read of the coordinator terminal: `(ok, kind_or_status, reason)`.

    `(True, status_state, None)` when allowed, `(False, "skip", reason)` when the terminal changed since the plan
    (validate_coordinator_reread), `(False, "prompt", reason)` when it is not at its prompt (coordinator_prompt_state).
    """
    skip_reason = validate_coordinator_reread(state, fresh, space, ident, raw_record)
    if skip_reason is not None:
        return False, "skip", skip_reason
    at_prompt, status_state = coordinator_prompt_state(fresh)
    if not at_prompt:
        return False, "prompt", status_state
    return True, status_state, None


def _recheck_coordinator_before_send(address, space, ident, deadline, *, time_get=False):
    """Recheck coordinator eligibility, live metadata, and prompt state right before `hc send` or the stage.

    First reads the space again. For a fallback coordinator (`ident["fallback"]`), it confirms that no explicit
    coordinator exists and `address` is still the sole `_is_fallback_coordinator` in `space`; for an explicit
    one, that `address` is still the newest explicit coordinator of each harness (_check_explicit_owner_in_space).
    Then reads the pane record from disk BEFORE the final `hc get`, and runs coordinator_verdict
    (`validate_coordinator_reread` and `coordinator_prompt_state`) on in-memory data afterward: no state
    file (pane record, job file, transcript) is read between the final `hc get` and `hc send`. The send
    wrapper still looks up the `hc` executable in PATH (`_common.hc_command`). The stage of the handoff reads
    the terminal one more time on its own connection (stage_text).

    Returns `(ok, kind_or_status, reason)`:
    - `(True, status_state, None)` when allowed (`if_idle` is `status_state == "idle"`).
    - `(False, "skip", reason)` when space eligibility or target metadata changed.
    - `(False, "prompt", reason)` when the target is not at its prompt.
    - `(False, "error", reason)` when `discover_terminals` or `hc get` failed.
    Raises `_DeadlineExceeded` if `deadline` expires.
    """
    check_space = _check_fallback_sole_in_space if ident.get("fallback") else _check_explicit_owner_in_space
    try:
        space_reason = check_space(address, space, deadline)
    except _ActionError as exc:
        return False, "error", str(exc)
    if space_reason is not None:
        return False, "skip", space_reason
    raw_record = _read_raw_record(address)
    if time_get:
        with timed("get"):
            state, fresh = bounded_core_get(address, deadline)
    else:
        state, fresh = bounded_core_get(address, deadline)
    if state == "error":
        return False, "error", f"could not read coordinator terminal {address}: {str(fresh)[:200]}"
    verdict = coordinator_verdict(state, fresh, space, ident, raw_record)
    if verdict[1] != "skip" and time_get and _times is not None:
        coord_state = (fresh.get("status") or {}).get("state") if isinstance(fresh, dict) else None
        if isinstance(coord_state, str):
            _times["coordinator_status"] = coord_state
    return verdict


def _stage_read(fd, size, end):
    """Read exactly `size` bytes from the pipe `fd` before the monotonic time `end`; EOFError or TimeoutError else."""
    data = b""
    while len(data) < size:
        left = end - time.monotonic()
        if left <= 0:
            raise TimeoutError
        ready, _, _ = select.select([fd], [], [], left)
        if ready:
            chunk = os.read(fd, size - len(data))
            if not chunk:
                raise EOFError
            data += chunk
    return data


def _stage_call(proc, call_id, method, params, end):
    """One JSON-RPC call on channel 0 of the framed connection: the `result` object, or _ActionError."""
    body = json.dumps({"jsonrpc": "2.0", "id": call_id, "method": method, "params": params}).encode()
    proc.stdin.write(FRAME_HEADER.pack(0, FRAME_DATA, len(body)) + body)
    proc.stdin.flush()
    fd = proc.stdout.fileno()
    while True:
        channel, kind, size = FRAME_HEADER.unpack(_stage_read(fd, FRAME_HEADER.size, end))
        if size > FRAME_MAX:
            raise _ActionError(f"hc connect gave a frame of {size} bytes")
        payload = _stage_read(fd, size, end)
        if channel != 0 or kind != FRAME_DATA:
            continue  # the screen of the attached terminal, or the end of another stream
        reply = json.loads(payload)
        if not isinstance(reply, dict) or reply.get("id") != call_id:
            continue
        error = reply.get("error")
        if isinstance(error, dict):
            data = error.get("data")
            name = (data.get("kind") if isinstance(data, dict) else None) or error.get("message") or "error"
            raise _ActionError(f"{method} failed: {name}")
        if not isinstance(reply.get("result"), dict):
            raise _ActionError(f"{method} gave no result")
        return reply["result"]


def _squash(text):
    """`text` with no whitespace and no box-drawing characters, so that a wrapped line compares as one line."""
    return "".join(ch for ch in text if not ch.isspace() and not "\u2500" <= ch <= "\u257f")


def input_area(screen):
    """(input, hidden) of `screen` (the text of `terminal.read`): the chat input squashed (_squash), or None when the
    screen shows no input box; `hidden` is True when a rule of the box has a scroll marker (STAGE_SCROLL_MARK).

    The input box is the lines between the last two rules: Claude Code, Pi and agy draw it there, and the history and the
    transcript are above it. Text outside the box never counts as the input. The core joins soft-wrapped rows; a
    harness wraps its input over more rows of the box, and the squash joins those rows again, so a wrapped command
    matches as one text.
    """
    lines = screen.rstrip("\n").split("\n")
    rules = [i for i, line in enumerate(lines) if is_input_rule(line)]
    if len(rules) < 2:
        return None, False
    top, bottom = rules[-2], rules[-1]
    hidden = any(STAGE_SCROLL_MARK.search(lines[i]) for i in (top, bottom))
    return _squash("\n".join(lines[top + 1:bottom])), hidden


def _stage_input(proc, call_id, address, end, claude):
    """(input, problem) of `address` through `terminal.read` on the framed connection.

    `input` is the squashed text of the input box (input_area), or None when the read is not complete, the screen is
    empty, it shows no input box, or a panel is open while Claude Code is in front (`claude`). `problem` is None when
    the box shows all of the input, else the reason why the input cannot be read in full (then the input may hold a
    handoff command out of view).
    """
    result = _stage_call(proc, call_id, "terminal.read", {"terminal": address, "lines": 0}, end)
    text = result.get("text")
    if not isinstance(text, str):
        raise _ActionError("terminal.read gave no text")
    if result.get("complete") is not True:
        return None, "the screen read is not complete"
    if not text.strip():
        return None, "the screen is empty"
    if claude and panel_in(text):
        return None, "a panel of Claude Code is open"
    area, hidden = input_area(text)
    if area is None:
        return None, "the screen shows no input box"
    return area, ("the input has rows out of view" if hidden else None)


def stage_conditions(fresh):
    """The conditions of `hc type` from `fresh`, the read on which the check of the stage passed.

    `--if` with the status word (idle, working or done), `--if-app` with the app of the status, and for a `working`
    status `--if-record` with each child record in state `working` that has a title. herdr-core checks them as it
    types, so a change since that read types nothing (exit 10). The other checks of the helper (space, tab, role,
    harness, process IDs) have no condition of `hc type`; they stay checks of the helper only.
    """
    status = fresh.get("status") if isinstance(fresh.get("status"), dict) else {}
    state, app, records = status.get("state"), status.get("app"), fresh.get("records")
    args = [f"--if={state}"] if state in TYPE_IF_STATES else []
    if isinstance(app, str) and app.strip():
        args.append(f"--if-app={app}")
    if state == "working" and isinstance(records, dict):
        for rid, rec in records.items():
            title = rec.get("title") if isinstance(rec, dict) and rec.get("state") == "working" else None
            if isinstance(rid, str) and rid and "=" not in rid and isinstance(title, str) and title:
                args.append(f"--if-record={rid}={title}")
    return args


def _cli_types(end):
    """Whether this `hc` has the subcommand `type`, by one read-only call: `hc type --help`, before `end`.

    True on exit 0 (the help of `hc type`); False on exit 2 with error.kind usage (an `hc` with no subcommand `type`
    refuses the word before it contacts the core); None on each other reply, a timeout, or no time left.
    """
    left = end - time.monotonic()
    if left <= 0:
        return None
    code, data, _raw = hc("type", "--help", timeout=left)
    if code == 0:
        return True
    return False if code == 2 and core_error_kind(data) == "usage" else None


def _type_outcome(code, data, address, cli_types):
    """The meaning of the reply of `hc --json type`: ("typed", ""), ("fallback", why), or (outcome, detail).

    By the exit code and error.kind only (TYPE_REFUSALS), never by the message. Success is exit 0 with a JSON object
    that has no `error`; a refusal is the exit code of TYPE_REFUSALS for a string error.kind. The viewer method is
    the fallback only for a core without the feature type_draft (exit 1 needs_update) and for an `hc` with no
    subcommand `type`: after exit 2 usage, `cli_types()` (_cli_types) decides by the CLI alone, and when the CLI has
    `type` or the check is unclear, the outcome is "error". A refusal types nothing: blocked is "prompt",
    status_mismatch and draft_present are "skip", each other refusal is "error". Each other reply (unavailable, a
    timeout, an unknown kind, a malformed reply) is "unknown": the text can be in the input.
    """
    kind = core_error_kind(data)
    refusal = kind if isinstance(kind, str) and TYPE_REFUSALS.get(kind) == code else None
    look_at = f"look at the coordinator terminal {address}"
    if code == 0 and isinstance(data, dict) and "error" not in data:
        return "typed", ""
    if refusal == "needs_update":
        return "fallback", "the core has no hc type (needs_update)"
    if refusal == "usage":
        has_type = cli_types()
        if has_type is False:
            return "fallback", "this hc has no subcommand type (usage)"
        if has_type is None:
            return "error", ("hc type refused (usage, exit 2), and hc type --help gave no clear answer; nothing was "
                             "typed")
    if refusal == "blocked":
        return "prompt", "status is blocked; answer the question in the terminal and press Start again"
    if refusal == "status_mismatch":
        return "skip", ("the coordinator terminal changed before the typing (hc type checked the status: "
                        "status_mismatch); nothing was typed; press Start again")
    if refusal == "draft_present":
        return "skip", (f"a held draft of hc type is on the coordinator terminal {address} (draft_present); it does "
                        "not prove that the handoff command is in the input; nothing was typed; look at the input: "
                        f"send it with Enter, or clear it and run hc type --release {address}, then press Start again")
    if refusal is not None:
        return "error", f"hc type refused ({refusal}, exit {code}); nothing was typed"
    if code == 127:
        return "error", "could not run hc type; nothing was typed"
    why = "timed out" if code == 124 else f"gave {kind if isinstance(kind, str) else 'no clear reply'} (exit {code})"
    return "unknown", (f"hc type {why}; the handoff command can be in the input as a held draft; outcome unknown; "
                       f"{look_at}")


def _viewer_type(proc, address, fresh, text_bytes, end):
    """Type `text_bytes` into `address` as a typing viewer: `terminal.attach` (call 3) at the size of the terminal and
    with no display facts, one data frame and a close frame. None when the frames are written, else the error (then
    nothing was typed). Raises what _stage_call raises before the write."""
    cols, rows = _pos_int(fresh.get("cols")), _pos_int(fresh.get("rows"))
    if cols is None or rows is None:
        return f"terminal {address} has no known size"
    attached = _stage_call(proc, 3, "terminal.attach",
                           {"terminal": address, "observe": False, "history": 0, "cols": cols, "rows": rows}, end)
    channel = _pos_int(attached.get("channel"))
    if channel is None:
        return "terminal.attach gave no channel"
    if time.monotonic() >= end:
        return "the stage reached its time limit before the typing; nothing was typed"
    proc.stdin.write(FRAME_HEADER.pack(channel, FRAME_DATA, len(text_bytes)) + text_bytes
                     + FRAME_HEADER.pack(channel, FRAME_CLOSE, 0))
    return None


def _via(via, detail):
    """`detail` of the stage, after the fallback fact `via` of the viewer method when there is one."""
    return f"{via}: {detail}" if via else detail


def stage_text(address, text, check, deadline):
    """Type the handoff command `text` into the terminal `address` with no Enter; the core holds it as a draft.

    Return (outcome, detail). The stage runs `hc connect` in framed mode: `hello` with framed, `terminal.get` (the
    last read; `check(fresh)` gives None or (outcome, reason), and then nothing is typed), `terminal.read` (a skip,
    and nothing is typed, when the input box holds a handoff command prefix, or when the read cannot prove that the
    input holds none: an incomplete read, an empty screen, no input box, or rows of the input out of view). Then it
    types with `hc --json type` and the conditions of stage_conditions, so the core checks them as it types; the
    reply maps by _type_outcome, and no refusal or uncertain reply types again. Only on a core or an `hc` without
    `hc type` does it type as a viewer (_viewer_type, the method of `hc attach`); then the core holds the text only
    `draft_wait` seconds, and each detail of the stage starts with that fact. Then `terminal.read` again until `text`
    shows in the input box; each read and its reply end before the read-back limit (STAGE_ECHO_SECONDS). The
    program puts the text at its cursor, after a draft in the input.
    outcome: "staged" when the input box of a complete read-back shows `text` (detail "" for `hc type`, the fallback
    fact for the viewer method); "skip"; "prompt"; the outcome of `check`; "error" when nothing was typed;
    "unknown" when the text can be in the input but no read-back in the limit showed it.
    """
    text_bytes = text.encode("utf-8")
    if not text_bytes or any(unicodedata.category(ch) == "Cc" for ch in text):
        return "error", "the handoff command is empty or holds a control character"
    cmd = _common.hc_command()
    if not cmd:
        return "error", "herdr-core not found in PATH"
    end = time.monotonic() + remaining_seconds(deadline, cap=STAGE_LIMIT_SECONDS)
    try:
        proc = subprocess.Popen([cmd, "connect"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL)
    except OSError as exc:
        return "error", f"could not run hc connect: {type(exc).__name__}"
    written, via = False, ""
    look_at = f"look at the coordinator terminal {address}"
    try:
        fd = proc.stdout.fileno()
        proc.stdin.write(STAGE_HELLO)
        proc.stdin.flush()
        line = b""
        while not line.endswith(b"\n"):
            if len(line) >= STAGE_HELLO_MAX:
                return "error", f"hc connect gave a hello line of more than {STAGE_HELLO_MAX} bytes"
            line += _stage_read(fd, 1, end)
        hello = json.loads(line)
        if not isinstance(hello, dict) or not isinstance(hello.get("result"), dict):
            return "error", "hc connect gave no hello reply"
        fresh = _stage_call(proc, 1, "terminal.get", {"terminal": address}, end)
        fresh = dict(fresh, address=fresh.get("address") or address)
        verdict = check(fresh)
        if verdict is not None:
            return verdict
        # Type only when the read proves that the input holds no handoff command.
        claude = (fresh.get("status") or {}).get("app") == "claude-code"
        before, problem = _stage_input(proc, 2, address, end, claude)
        if before is not None and any(_squash(p) in before for p in (CLAUDE_HANDOFF_PREFIX, PLAIN_HANDOFF_PREFIX)):
            return "skip", ("a handoff command is already in the input; send it or clear it, then press Start "
                            "again")
        if problem is not None:
            return "skip", (f"{problem}, so the input can hold a handoff command; nothing was typed; look at the "
                            f"input of the coordinator terminal {address}, or type this command yourself: "
                            f"{text.strip()}")
        left = end - time.monotonic()
        if left <= 0:
            return "error", "the stage reached its time limit before the typing; nothing was typed"
        # From here an exception leaves the outcome open: `hc type` can have typed. hc() gives 127 when hc cannot
        # run and 124 when the call passed `left` seconds.
        written = True
        code, data, _raw = hc("--json", "type", *stage_conditions(fresh), "--", address, text, timeout=left)
        kind, detail = _type_outcome(code, data, address, lambda: _cli_types(end))
        if kind == "fallback":
            written = False  # a refusal of `hc type`: nothing was typed
            via = (f"the viewer method (terminal.attach), because {detail}; the core holds its text only draft_wait "
                   "seconds, then an agent message or a core note can submit it")
            problem = _viewer_type(proc, address, fresh, text_bytes, end)
            if problem is not None:
                return "error", f"{via}: {problem}"
            written = True
            proc.stdin.flush()
        elif kind != "typed":
            return kind, detail
        # The program draws the text after the core gives it the keys; the core can hold the keys while an agent
        # types into the terminal. Only the input box on the screen shows that the text is in the input; each read
        # and its reply must end before echo_end.
        want, echo_end, call_id = _squash(text), min(end, time.monotonic() + STAGE_ECHO_SECONDS), 4
        while True:
            after, problem = _stage_input(proc, call_id, address, echo_end, claude)
            if time.monotonic() > echo_end:
                raise TimeoutError
            if after is not None and want in after:
                return "staged", via
            if time.monotonic() + STAGE_POLL_SECONDS >= echo_end:
                why = f" (the last read: {problem})" if after is None else ""
                return "unknown", _via(via, f"the handoff command did not show in the input box in "
                                            f"{STAGE_ECHO_SECONDS} seconds{why}; outcome unknown; {look_at}")
            time.sleep(STAGE_POLL_SECONDS)
            call_id += 1
    except EOFError:
        if written:
            return "unknown", _via(via, f"hc connect ended before the read-back; outcome unknown; {look_at}")
        return "error", _via(via, "hc connect ended before the stage")
    except TimeoutError:
        if written:
            return "unknown", _via(via, f"the read-back gave no reply before its time limit; outcome unknown; "
                                        f"{look_at}")
        return "error", _via(via, f"hc connect gave no reply in {STAGE_LIMIT_SECONDS} seconds")
    except _ActionError as exc:
        if written:
            return "unknown", _via(via, f"the read-back failed ({exc}); outcome unknown; {look_at}")
        return "error", _via(via, str(exc))
    except (OSError, ValueError, struct.error) as exc:
        if written:
            return "unknown", _via(via, f"the stage broke off ({type(exc).__name__}); outcome unknown; {look_at}")
        return "error", _via(via, f"hc connect failed: {type(exc).__name__}")
    finally:
        with contextlib.suppress(OSError):
            proc.stdin.close()
        if proc.poll() is None:
            proc.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=5)


PANEL_REFUSAL = ("a panel of Claude Code is open in terminal {}; nothing was typed; answer or close it, then press "
                 "Start again")


def run_hc_send(address, text, *, if_idle=False, deadline=None, reply=None, notice_to=None, began=None):
    """Best-effort send via hc send (never --force, no --wait, no retry). Return (outcome, message).

    A dict `reply` gets the keys of the JSON object that `hc send --json` printed; the outcome does not change.
    A list `began` gets one item directly before `hc send` runs: after that, an exception leaves the delivery open.

    Waits for the smaller of SEND_LIMIT_SECONDS (90 s) and the remaining deadline.
    outcome is "ok", "not_delivered" (the refusals status_mismatch and blocked), "error" for each other failure that
    certainly typed nothing (another refusal, or `hc` did not start), or "unknown": the text can have arrived. A refusal
    is the exact pair of kind and exit code in SEND_REFUSALS. "unknown" is for a timeout, a lost connection, an `hc`
    that broke off, each other pair and a reply that does not read.
    `notice_to` is the harness of a coordinator that gets the role models notice. An open panel of Claude Code
    (panel_open) then gives "not_delivered": before the send nothing is typed, and after a send with `started` false
    the panel took the text. With no such panel, `started` false gives "unknown": the turn can start late. No boolean
    `started` always gives "unknown", also with a panel on the screen: `hc` prints null for a program that never
    reported a status, and a coordinator at its prompt has reported one (coordinator_prompt_state), so it is no normal delivery.
    """
    read_seconds = remaining_seconds(deadline, cap=10) if deadline is not None else 10
    if notice_to == "claude" and panel_open(address, timeout=read_seconds):
        return "not_delivered", PANEL_REFUSAL.format(address)
    timeout = remaining_seconds(deadline, cap=SEND_LIMIT_SECONDS) if deadline is not None else SEND_LIMIT_SECONDS
    args = ["send", "--json"]
    if if_idle:
        args += ["--if", "idle"]
    if began is not None:
        began.append(True)
    try:
        code, data, raw = hc(*args, "--", address, text, timeout=timeout, not_started=None)
    except Exception as exc:  # for example output of hc that is no UTF-8
        return "unknown", f"hc send {address} broke off ({type(exc).__name__}); delivery outcome is unknown"
    if reply is not None and isinstance(data, dict):
        reply.update(data)
    kind = core_error_kind(data)
    if code == 124 or kind == "timeout":
        if deadline is not None and time.monotonic() >= deadline:
            return "unknown", f"hc send {address} timed out at run time limit; delivery outcome is unknown"
        return "unknown", f"hc send {address} timed out; delivery outcome is unknown"
    refusal = kind if isinstance(kind, str) and SEND_REFUSALS.get(kind) == code else None
    if refusal == "status_mismatch":
        return "not_delivered", f"terminal {address} status changed before send"
    if refusal == "blocked":
        return "not_delivered", f"terminal {address} is blocked"
    if code != 0 or not isinstance(data, dict) or kind:
        detail = raw or f"exit {code}"
        if code is None or refusal:
            return "error", f"hc send {address} failed: {detail[:200]}"
        return "unknown", f"hc send {address} gave no clear reply; delivery outcome is unknown: {detail[:200]}"
    started = data.get("started")
    if notice_to and started is not True:
        panel = notice_to == "claude" and panel_open(address)
        if panel and started is False:
            return "not_delivered", (f"a panel of Claude Code opened in terminal {address} during the send and can have "
                                     "taken the line; look at the terminal")
        seen = ("no turn was seen" if started is False else "hc send did not say whether a turn started"
                + (" and a panel of Claude Code is open" if panel else ""))
        return "unknown", (f"the line was typed, but {seen} in terminal {address}; it can start late, so the "
                           "next Start does not send the line again; look at the terminal")
    return "ok", ""


def _result_folder():
    return os.path.abspath(os.path.join(_common.STATE_DIR, RESULT_FOLDER))


def _write_private(path, data):
    """Write `data` as JSON to `path`, mode 600, atomic: a temp file in the same folder, then os.replace."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, separators=(",", ":"))
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def start_notice_send(address, text, *, if_idle, check, notice):
    """Start the `hc send` of the role models notice in a background terminal of herdr-core; return its result
    file (`notice-send-*.json`), or None.

    `check` (required) carries `{"space": space, "identity": coord_identity}` so the detached child rechecks
    target eligibility, live metadata, and prompt state right before `hc send`; a job without a valid check
    sends nothing. `notice` is the id of the send (write_notice_record): the entry of the notice
    record that the child settles (settle_notice_record). The cleanup also deletes the old
    `handoff-send-*.json` files of earlier versions, which sent the handoff command in the background.

    `hc exec` ends each process that this script starts when the script ends, so the send runs in a terminal of
    herdr-core: `hc run --json --bg --no-parent --rm --no-notify -- <python> role_set.py SEND_HANDOFF_FLAG <job>`,
    with no herdr.space or herdr.tab label, so no space of the app shows it. The job file (mode 600) is deleted by
    the child: the one that deletes it, child or parent, owns the send. Result files older than RESULT_KEEP_SECONDS
    are deleted first. When the terminal does not start
    (an OSError on the job file, non-zero exit, no JSON with an address, a missing CLI, a timeout), the job file
    is deleted and None returned. When it cannot be deleted, a child has it already (`hc run` started the terminal and
    its reply got lost): then the result file is returned, because a send here would be a second one. The same when
    the job file goes but the result file is there: a child that could not delete the job has written `not_delivered`
    (send_handoff_child), and this removes the entry of the record.
    """
    folder = _result_folder()
    run_id = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + f"-{os.getpid()}"
    result = os.path.join(folder, f"notice-send-{run_id}.json")
    job = os.path.join(folder, f"notice-job-{run_id}.json")
    try:
        os.makedirs(folder, mode=0o700, exist_ok=True)
        cutoff = time.time() - RESULT_KEEP_SECONDS
        for name in os.listdir(folder):
            if name.startswith(("handoff-send-", "notice-send-")) and name.endswith(".json"):
                with contextlib.suppress(OSError):
                    path = os.path.join(folder, name)
                    if os.path.getmtime(path) < cutoff:
                        os.unlink(path)
        _write_private(job, {"terminal": address, "text": text, "if_idle": bool(if_idle), "result": result,
                             "check": check, "notice": notice})
    except OSError:
        return None
    # hc() returns 127 for a missing CLI or an OSError and 124 for a timeout of the call; --bg comes back at once.
    code, data, _raw = hc("run", "--json", "--bg", "--no-parent", "--rm", "--no-notify", "--",
                          sys.executable, os.path.abspath(__file__), SEND_HANDOFF_FLAG, job, timeout=15)
    if code == 0 and isinstance(data, dict) and isinstance(data.get("address"), str) and data["address"]:
        return result
    try:
        os.unlink(job)
    except OSError:
        return result
    if os.path.lexists(result):
        remove_notice_record(address, notice)
        return result
    return None


# The keys of the saved coordinator identity that validate_coordinator_reread reads; `fallback` is optional.
CHECK_IDENTITY_KEYS = ("tab", "role", "harness", "agent", "cpid", "tpid")


def _valid_send_check(check):
    """True when the `check` of a send job has a string `space` and a complete coordinator `identity`."""
    if not isinstance(check, dict) or not isinstance(check.get("space"), str):
        return False
    ident = check.get("identity")
    if not isinstance(ident, dict) or any(key not in ident for key in CHECK_IDENTITY_KEYS):
        return False
    return "fallback" not in ident or isinstance(ident["fallback"], bool)


def send_handoff_child(job):
    """Hidden mode of the background terminal: recheck the target, run `hc send` (the notice), then write the result.

    A job without a valid `check` sends nothing (`not_delivered`). The notice entry of the job is settled
    (settle_notice_record) before the result file is written.

    The child sends only after it deleted the job file itself. A job file that is gone was taken back by the parent
    (start_notice_send): then the child sends and writes nothing. After another error of the delete, the child sends
    nothing, writes the result file (`not_delivered`), and only then looks for the job file again. The parent deletes
    the job file and only then looks for the result file, so one of the two always sees the other: with the job file
    still there, the parent sends nothing any more, and the entry goes; with the job file gone, the parent can have the
    send, and the entry is left to it.

    main() has removed HC_TERMINAL_ID before this runs, so `hc send` does not wrap the text as a message between
    agents although the child runs inside a terminal of herdr-core.
    """
    if os.path.dirname(os.path.abspath(job)) != _result_folder():
        sys.exit(EXIT["failed"])
    with open(job, encoding="utf-8") as f:
        spec = json.load(f)
    start = time.monotonic()
    reply = {}
    notice = spec.get("notice")

    def write_result(outcome, detail):
        data = {"version": VERSION, "terminal": spec["terminal"], "ok": outcome == "ok", "outcome": outcome}
        if outcome != "ok":
            data["error"] = detail
        data.update(send_ms=round((time.monotonic() - start) * 1000), send_result=reply,
                    finished=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        _write_private(spec["result"], data)

    try:
        os.unlink(job)
    except FileNotFoundError:
        sys.exit(EXIT["failed"])
    except OSError as exc:
        write_result("not_delivered", f"could not delete the job file ({type(exc).__name__}); nothing was typed")
        if isinstance(notice, str) and os.path.lexists(job):
            remove_notice_record(spec["terminal"], notice)
        sys.exit(EXIT["failed"])
    outcome, detail = "ok", ""
    if_idle = bool(spec.get("if_idle"))
    began = []
    try:
        check = spec.get("check")
        if not _valid_send_check(check):
            outcome, detail = "not_delivered", "invalid pre-send check specification"
        else:
            ok, kind, reason = _recheck_coordinator_before_send(
                spec["terminal"], check["space"], check["identity"], start + SEND_LIMIT_SECONDS)
            if not ok:
                outcome = "not_delivered"
                detail = f"coordinator terminal {spec['terminal']} {reason}" if kind == "prompt" else reason
            else:
                if_idle = kind == "idle"
        if outcome == "ok":
            outcome, detail = run_hc_send(spec["terminal"], spec["text"], if_idle=if_idle, reply=reply,
                                          notice_to=check["identity"]["harness"], began=began)
    except _DeadlineExceeded:
        outcome, detail = (("unknown", "send timed out; delivery outcome is unknown") if began
                           else ("not_delivered", "pre-send recheck timed out before send"))
    except Exception as exc:
        outcome, detail = "error", f"internal error: {type(exc).__name__}"
        if began:
            outcome, detail = "unknown", f"{detail}; delivery outcome is unknown"
    if isinstance(notice, str):
        settle_notice_record(spec["terminal"], notice, outcome)
    write_result(outcome, detail)
    sys.exit(EXIT["ok"] if outcome == "ok" else EXIT["failed"])


def send_agy_role_prompts(deadline):
    """Send the first message of spawn.py (agy_first_message) to each pending agy pane, without waiting for its turn.

    Waits at most AGY_READY_SECONDS in total for the ready status of the panes; each read is bounded by that shared
    cutoff, and a pane that is not ready at the cutoff gets "not sent" (the run goes on). A send that starts keeps the
    run deadline, so its outcome is known. Sends with `--if idle` for an idle pane. Emits one launch line for each
    pane: first_message "sent" (delivered, the turn is not confirmed), or "not sent" or "unknown" (the message can have
    arrived) with first_message_error.
    """
    start = time.monotonic()
    ready_end = min(start + AGY_READY_SECONDS, deadline)
    seen = {}
    while _agy_pending:
        for entry in list(_agy_pending):
            if time.monotonic() >= ready_end:
                break
            try:
                status, reason = spawn.agy_ready_state(*bounded_core_get(entry["terminal"], ready_end), entry["program"])
            except _DeadlineExceeded:
                break
            if status == "wait":
                seen[entry["terminal"]] = reason
                continue
            if status == "ready":
                first_message = spawn.agy_first_message(entry["name"], entry["role"], entry["session"])
                outcome, detail = run_hc_send(entry["terminal"], first_message,
                                              if_idle=(reason == "idle"), deadline=deadline)
                entry["result"] = (("sent", None) if outcome == "ok" else
                                   ("unknown" if outcome == "unknown" else "not sent", detail))
            else:
                entry["result"] = ("not sent", reason)
            flush_agy_entry(entry)
        if not _agy_pending:
            break
        if time.monotonic() + AGY_POLL_SECONDS >= ready_end:
            waited = round(time.monotonic() - start)
            for entry in list(_agy_pending):
                last = seen.get(entry["terminal"]) or "the terminal was not read"
                entry["result"] = ("not sent", f"agy gave no ready status in {waited} seconds; {last}")
                flush_agy_entry(entry)
            break
        time.sleep(AGY_POLL_SECONDS)


def send_role_models_notice(coord_addr, notice, space, coord_identity, deadline, done):
    """Send the role models notice to the coordinator at its prompt; a skip goes to stderr and writes no record.

    Uses `_recheck_coordinator_before_send` (space-wide sole-fallback check for fallback targets, owner check for explicit ones,
    pane record read before the final `hc get`, then in-memory `validate_coordinator_reread` and
    `coordinator_prompt_state`; no transcript or token check). Rechecks again inside the detached
    child and before the synchronous fallback send. An `hc ls` or `hc get` error fails the run, and so does an open panel
    of Claude Code: then no record is written and nothing is sent."""
    remaining_seconds(deadline)
    ok, kind, reason = _recheck_coordinator_before_send(coord_addr, space, coord_identity, deadline)
    if not ok:
        if kind == "error":
            fail_run(reason, done)
        log_skip(coord_addr, f"role models notice not sent: {reason}")
        return
    # The app shows the failure of this run, not the result of the background send, so an open panel ends the run here.
    if coord_identity["harness"] == "claude" and panel_open(coord_addr, timeout=remaining_seconds(deadline, cap=10)):
        send_agy_role_prompts(deadline)  # The failure ends the run: the new agy panes get their first message before it.
        fail_run(f"role models notice not sent: {PANEL_REFUSAL.format(coord_addr)}", done)
    pids = (coord_identity["cpid"], coord_identity["tpid"])
    check = {"space": space, "identity": coord_identity}
    # The entry goes in before the background terminal starts, so a child that refuses at once can remove it.
    send_id = write_notice_record(coord_addr, notice["value"], *pids, seen=notice["seen"])
    if isinstance(send_id, dict):  # another Start planned the same notice and has the send
        emit_already_sent(coord_addr, notice_outcome(send_id))
        return
    result = start_notice_send(coord_addr, notice["text"], if_idle=(kind == "idle"), check=check, notice=send_id)
    if result is not None:
        emit({"version": VERSION, "action": "role_models", "terminal": coord_addr, "ok": True,
              "pending": True, "result": result})
        return
    # The entry keeps its place in the order of the Starts during the send here. An exception or Ctrl-C after the send
    # began leaves the outcome open; before that, nothing was typed.
    outcome, began = None, []
    try:
        outcome = _send_notice_here(coord_addr, notice["text"], space, coord_identity, deadline, done, began)
    finally:
        settle_notice_record(coord_addr, send_id, outcome or ("unknown" if began else "error"))
    if outcome == "ok":
        emit({"version": VERSION, "action": "role_models", "terminal": coord_addr, "ok": True})


def _send_notice_here(coord_addr, text, space, coord_identity, deadline, done, began):
    """The synchronous send of the notice after its own recheck: the outcome of run_hc_send, with its list `began`."""
    ok, kind, reason = _recheck_coordinator_before_send(coord_addr, space, coord_identity, deadline)
    if not ok:
        if kind == "error":
            fail_run(reason, done)
        log_skip(coord_addr, f"role models notice not sent: {reason}")
        return "not_delivered"
    outcome, detail = run_hc_send(coord_addr, text, if_idle=(kind == "idle"), deadline=deadline,
                                  notice_to=coord_identity["harness"], began=began)
    if outcome != "ok":
        log_skip(coord_addr, f"role models notice {'unknown' if outcome == 'unknown' else 'not sent'}: {detail}")
    return outcome


def main(argv=None):
    global _table
    saved_table = spawn.TABLE
    try:
        _run(argv)
    finally:
        # An in-process caller (a test) gets spawn.TABLE back, and the next run reads the table again.
        _table, spawn.TABLE = None, saved_table


def _run(argv=None):
    global _times, _run_start, _answer_command, _table
    _table = None
    _run_start = time.monotonic()
    deadline = _run_start + RUN_LIMIT_SECONDS
    _agy_pending.clear()
    _times = None
    _answer_command = None
    _open_steps.clear()
    argv = sys.argv[1:] if argv is None else argv
    # The app normally has no pane. Check pane callers before dropping the sender identity for hc send.
    if "--dry-run" not in argv and argv not in (["--models"], ["--coordinator-tokens"]):
        _common.require_handoff_ready(_common.require_backend("role_set", core=True), "role_set")
    os.environ.pop("HC_TERMINAL_ID", None)
    done = 0
    try:
        if argv and argv[0] == "--active":
            if len(argv) != 3 or any(arg.startswith("--") for arg in argv[1:]):
                bad_input("--active needs a family and an account and takes no other argument")
            try:
                model_table.set_active(model_table.table_path(), argv[1], argv[2])
            except model_table.TableError as exc:
                bad_input(_sanitize_stderr_field(exc))
            emit({"version": VERSION, "ok": True, "table": table_answer()})
            return
        if len(argv) == 2 and argv[0] == SEND_HANDOFF_FLAG:
            send_handoff_child(argv[1])
        if "--coordinator-tokens" in argv:
            if argv != ["--coordinator-tokens"]:
                bad_input("--coordinator-tokens takes no other argument")
            coordinator_tokens_all(_run_start + COORDINATOR_TOKENS_LIMIT_SECONDS)
            return
        if "--coordinator" in argv:
            space, tab, dry_run = parse_coordinator_args(argv)
            set_coordinator(space, tab, dry_run, deadline)
            return
        raw_set, dry_run = parse_args(argv)
        if raw_set is None:
            list_models()
            return
        space, roles = validate_payload(raw_set)
        if not dry_run:
            _times = {}

        with timed("discover"):
            terminals = discover_terminals(space, deadline)
        if not terminals:
            remaining_seconds(deadline)
            if dry_run:
                emit({
                    "version": VERSION,
                    "ok": True,
                    "space": space,
                    "preview": build_preview([], roles, None, False, empty_space=True),
                    "coordinator_tokens": None,
                    "handoff": False,
                    "handoff_command": None,
                    "role_models": False,
                    "role_models_text": copy_text(roles),
                    "launch": [],
                    "skip": [],
                    "table_roles": table_roles(roles),
                    "start_refusal": start_refusal({"launch": [], "do_handoff": False, "coordinator": None}, roles),
                })
            else:
                refusal = start_refusal({"launch": [], "do_handoff": False, "coordinator": None}, roles)
                if refusal:
                    fail_run(refusal, done)
                emit(with_times({"version": VERSION, "ok": True, "done": 0}))
            return

        with timed("plan"):
            plan = plan_space(terminals, roles, deadline, space=space)
        launch = plan["launch"]
        launch_sources = plan["launch_sources"]
        skip = plan["skip"]
        coordinator = plan["coordinator"]
        coord_identity = plan["coord_identity"]
        coord_transcript = plan["coord_transcript"]
        tokens = plan["tokens"]
        do_handoff = plan["do_handoff"]
        handoff_skip_reason = plan["handoff_skip_reason"]
        notice = plan_notice(plan, roles)
        _answer_command = answer_handoff_command(plan, roles)

        if dry_run:
            display_tokens = coordinator_display_tokens(plan["token_coordinator"], deadline, tokens)
            # A handoff line and its skip reason name the saved count that decided them.
            decided = bool(do_handoff or handoff_skip_reason)
            remaining_seconds(deadline)
            emit({
                "version": VERSION,
                "ok": True,
                "space": space,
                "preview": build_preview(launch, roles, tokens if decided else display_tokens, do_handoff,
                                         handoff_skip_reason=handoff_skip_reason,
                                         saved_count=decided and display_tokens != tokens),
                "coordinator_tokens": display_tokens,
                "handoff": do_handoff,
                "handoff_command": _answer_command,
                "role_models": bool(notice and "text" in notice),
                "role_models_text": copy_text(roles),
                "launch": launch,
                "skip": skip,
                "table_roles": table_roles(roles),
                "start_refusal": start_refusal(plan, roles, notice),
            })
            return

        cfg = load_roles_config()
        seen_terminals = list(terminals)
        # A choice that Start cannot carry refuses the whole run before the first launch, with no fallback to another
        # account: the start refusal of the dry run (table_check, the read-back of the texts), then below each launch
        # with the steps of spawn.py.
        refusal = start_refusal(plan, roles, notice)
        if refusal:
            fail_run(refusal, done)
        # Build the handoff command before any launch: a choice that cannot go into it refuses the run first.
        handoff_cmd = handoff_command(coord_identity["harness"], roles["coordinator"], roles) if do_handoff else None

        # Report plan-time skips on stderr (one line per skipped terminal, excluding a coordinator
        # scheduled for handoff; a handoff skip reason is already combined into the plan entry).
        handoff_terminal = coordinator["address"] if do_handoff and coordinator else None
        for entry in skip:
            if entry["terminal"] == handoff_terminal:
                continue
            log_skip(entry["terminal"], entry["reason"])

        if launch:
            start_step("launch")
        resolved = {}
        for item in launch:
            spec = roles["researcher" if item["role"] == "scout" else item["role"]]
            try:
                resolved[item["terminal"]] = resolve_launch(item, spec, cfg, deadline)
            except (_ValidationError, OSError) as exc:
                fail_run(f"could not build launch for {item['terminal']}: {exc}", done)
        # The new coordinator of a planned handoff: with a model table, resolve the target of the handoff command as
        # spawn.py gets it from handoff.py, with the same steps, so a target that spawn.py would refuse refuses the run
        # before the first send. With no table file, the handoff is staged as before the table.
        if do_handoff and run_table()[0] is not None:
            try:
                resolve_launch({"role": "coordinator"}, roles["coordinator"], cfg, deadline,
                               target=handoff_target(roles["coordinator"]))
            except (_ValidationError, OSError) as exc:
                fail_run(f"could not build the launch of the new coordinator: {exc}", done)
        for item in launch:
            remaining_seconds(deadline)
            addr = item["terminal"]
            orig_terminal = launch_sources[addr]
            orig_tab = (orig_terminal.get("labels") or {}).get("herdr.tab") or ""
            orig_fg = _foreground_identity(orig_terminal)
            # Build command/prompt and read the pane record from disk before the final cheap `hc get`.
            # After `hc get`, validation reads no state file (pane record, job file, transcript), and `hc send`
            # follows directly.
            try:
                cmd_line = build_shell_launch(orig_terminal, item, resolved[addr], cfg, seen_terminals, deadline,
                                              space=space)
            except (_ValidationError, OSError) as exc:
                fail_run(f"could not build launch for {addr}: {exc}", done)
            orig_cwd = _terminal_cwd(orig_terminal) if item.get("agy_skip") else None
            raw_record = _read_raw_record(addr)
            state, fresh = bounded_core_get(addr, deadline)
            if state == "error":
                fail_run(f"could not read terminal {addr}: {str(fresh)[:200]}", done)
            skip_reason = validate_launch_reread(state, fresh, space, orig_tab, orig_fg, item["role"], raw_record,
                                                 orig_cwd=orig_cwd)
            if skip_reason is not None:
                log_skip(addr, skip_reason)
                continue
            outcome, detail = run_hc_send(addr, cmd_line, if_idle=False, deadline=deadline)
            if outcome != "ok":
                fail_run(detail, done)
            done += 1
            if item.get("harness") == "agy":
                entry = {"terminal": addr, "name": item["name"], "program": item["program"],
                         "role": item["role"], "session": item["session"]}
                if item.get("agy_skip"):
                    entry["agy_skip"] = True
                _agy_pending.append(entry)
            else:
                emit({"version": VERSION, "action": "launch", "terminal": addr, "ok": True})
        end_step("launch")

        if do_handoff:
            remaining_seconds(deadline)
            coord_addr = coordinator["address"]
            # Finish command build, transcript lookup, token count, space-wide sole-fallback check (if fallback),
            # and pane record read before the final cheap `hc get`. Validation after `hc get` reads no state file.
            with timed("context"):
                fresh_transcript, fresh_tokens = coordinator_context(coordinator, deadline)
            skip_reason = validate_coordinator_transcript(coord_transcript, fresh_transcript, fresh_tokens)
            if skip_reason is not None:
                log_skip(coord_addr, skip_reason)
            else:
                ok, kind, reason = _recheck_coordinator_before_send(
                    coord_addr, space, coord_identity, deadline, time_get=True)
                if ok:
                    # The command goes into the chat input with no Enter: the owner adds text and submits it. The
                    # stage reads the terminal one more time on its own connection and runs the same in-memory
                    # checks directly before it types; the pane record of these checks is read before that read.
                    stage_record = _read_raw_record(coord_addr)

                    def stage_check(fresh):
                        verdict = coordinator_verdict("ok", fresh, space, coord_identity, stage_record)
                        return None if verdict[0] else verdict[1:]

                    with timed("stage"):
                        kind, reason = stage_text(coord_addr, handoff_cmd + " ", stage_check, deadline)
                    if kind == "error":
                        reason = f"handoff not staged: {reason}"
                if kind == "staged":
                    done += 1
                    # A stage of the viewer method (no `hc type`) says so: its detail is the fallback fact.
                    emit({"version": VERSION, "action": "handoff_staged", "terminal": coord_addr, "ok": True,
                          **({"method": "viewer", "detail": reason} if reason else {})})
                elif kind == "skip":
                    log_skip(coord_addr, reason)
                elif kind == "prompt":
                    fail_run(f"handoff not staged: coordinator terminal {coord_addr} {reason}", done)
                elif kind == "unknown":
                    fail_run(f"{reason} before you press Start again", done)
                else:
                    fail_run(reason, done)

        if notice and "skip" in notice:
            log_skip(coordinator["address"], notice["skip"])
        elif notice and "already_sent" in notice:
            emit_already_sent(coordinator["address"], notice["already_sent"])
        elif notice and "text" in notice:
            with timed("notice"):
                send_role_models_notice(coordinator["address"], notice, space, coord_identity, deadline, done)

        send_agy_role_prompts(deadline)
        remaining_seconds(deadline)
        emit(with_times({"version": VERSION, "ok": True, "done": done}))
    except _DeadlineExceeded:
        fail_run("run time limit exceeded", done)
    except (_ActionError, _ValidationError, model_table.Refusal) as exc:
        # A refusal of the model table is a refusal line of the helper, never a traceback.
        fail_run(str(exc), done)
    except Exception as exc:
        traceback.print_exc(file=sys.stderr)
        fail_run(f"internal error: {type(exc).__name__}", done)


if __name__ == "__main__":
    main()
