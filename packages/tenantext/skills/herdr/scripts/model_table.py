#!/usr/bin/env python3
"""The model table of the owner: short names such as opus5.5xhigh or astra medium for spawn.py --model.

Usage: model_table.py active                     show the active account of each account family
       model_table.py active <family> <account>  make <account> the active account of <family>
       model_table.py active --check             print the active accounts as JSON
       model_table.py add <family> <account>     register a signed-in Claude or Codex slot
       model_table.py use [--check] <family> <account>  register and select a slot, or just check that change

The table is <XDG_CONFIG_HOME or ~/.config>/herdr-skill/model-table.json; model-table.example.json shows the shape.
`active` changes only `active`; `add` changes only matching `accounts`; `use` does both in one write.
All writes take the lock file .model-table.json.lock beside the table (it waits for the lock at most
LOCK_WAIT seconds). Its last comparison, just before the replace, refuses a file that changed since the read. The lock
keeps the writers apart; an editor does not take it, so an editor save after the last comparison can be
displaced. Directly before the replace, the file that the command displaces stays as model-table.json.prev beside it. No other program changes the file. SPAWN.md, "Model table", gives the rules.
Exit codes: 0 done | 2 bad input, a table that is not valid, or a lock, read or write error.

The functions below are pure, except load(), set_active() and add_account(), which read and write the table file, and
account_problem(), which reads the shared meter cache of the footer (never a credential or an auth file).
"""
import fcntl
import hashlib
import json
import math
import os
import re
import shutil
import sys
import tempfile
import time
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
HARNESSES = ("pi", "claude", "agy")
CLAUDE_ACCOUNTS = ("1", "2", "3")  # the account slots of spawn.py --account (role_models_text.ACCOUNTS)
LEVELS = ("off", "minimal", "low", "medium", "high", "xhigh", "max")
# The longest level word first, so that `xhigh` wins over `high` at the end of a name.
LEVELS_BY_LENGTH = sorted(LEVELS, key=len, reverse=True)
SEPARATORS = " -_\t"
LEVEL_SLOT = "<level>"  # a model of a row whose slug carries the level (agy), for example gemini-4-neon-<level>
# The shared meter cache of the footer (statusline-pi-footer.mjs, codex-cache.mjs) and the age after which a
# reading says nothing (CACHED_LIMITS_MS of codex-cache.mjs; the same day limit for a Claude slot reading).
METER_FOLDER = "claude-pi-footer"
METER_MAX_AGE = 24 * 3600
METER_FAMILIES = ("claude", "codex")
LOCK_WAIT = 10  # seconds: the longest wait of the command `active` for the lock of another command


class TableError(Exception):
    """The table file is not valid. The message names the file and the fault."""


class Refusal(Exception):
    """A request that the table refuses: a harness, an account or a level that contradicts the row."""


def table_path():
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "herdr-skill",
                        "model-table.json")


def _no_duplicates(pairs):
    """An object hook of json.loads that refuses a key that comes twice (the decoder would keep the last one only)."""
    keys = [k for k, _ in pairs]
    twice = sorted({k for k in keys if keys.count(k) > 1})
    if twice:
        raise ValueError(f"the key {', '.join(twice)} comes more than one time in one object")
    return dict(pairs)


def _no_constant(name):
    """A parse_constant of json.loads: NaN, Infinity and -Infinity are no JSON values."""
    raise ValueError(f"{name} is no JSON value")


def parse(text, path):
    """The checked table of the JSON text `text`. Raises TableError."""
    try:
        data = json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_no_constant)
    except ValueError as exc:
        raise TableError(f"{path}: {exc}") from None
    check(data, path)
    return dict(data, path=path)


def load(path=None):
    """The checked table, or None when there is no table file. Raises TableError for a file that is not valid."""
    path = path or table_path()
    try:
        with open(path, encoding="utf-8", newline="") as f:
            text = f.read()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError) as exc:
        raise TableError(f"{path}: {exc}") from None
    return parse(text, path)


def _norm(text):
    return " ".join(str(text).split()).lower()


def row_ids(row):
    """The exact model IDs of one row (lower case): each `model` of an account; for a slug with LEVEL_SLOT, the slug
    with each level that the row lists."""
    out = set()
    for entry in row["accounts"].values():
        model = entry["model"].lower()
        out.update(model.replace(LEVEL_SLOT, level) for level in row["thinking"]) if LEVEL_SLOT in model \
            else out.add(model)
    return out


def exact_ids(table):
    """The exact model IDs of the table (lower case): row_ids of each row."""
    return set().union(*(row_ids(row) for row in table["rows"]))


def is_exact(table, text, ids=None):
    """True when `text` is an exact model ID: it holds `/`, or it is a `model` of an account of the table. An exact ID
    is never looked up in the table."""
    name = _norm(text)
    return "/" in name or name in (exact_ids(table) if ids is None else ids)


def _text(value):
    """A nonempty string with no control character (a line break, a tab or NUL) and no lone surrogate (no process
    argument can hold it): a name, a family, an account or a model ID of the table goes into a command line and a
    message."""
    return (isinstance(value, str) and bool(value.strip())
            and not any(unicodedata.category(c) in ("Cc", "Cs") for c in value))


def check(data, path):
    """Raise TableError when `data` is not a valid table."""
    def bad(msg):
        raise TableError(f"{path}: {msg}")

    if not isinstance(data, dict) or not isinstance(data.get("rows"), list):
        bad("the root must be an object with a list `rows`")
    active = data.get("active", {})
    if not isinstance(active, dict) or not all(_text(k) and _text(v) for k, v in active.items()):
        bad("`active` must be an object of account family to account (texts without control characters or lone "
            "surrogates), for example {\"claude\": \"2\"}")
    seen = {}
    limited = {}
    ids = set()
    for n, row in enumerate(data["rows"]):
        if isinstance(row, dict) and isinstance(row.get("accounts"), dict) and isinstance(row.get("thinking"), list):
            for entry in row["accounts"].values():
                if isinstance(entry, dict) and isinstance(entry.get("model"), str):
                    model = entry["model"].lower()
                    ids.update(model.replace(LEVEL_SLOT, str(lv)) for lv in row["thinking"]) if LEVEL_SLOT in model \
                        else ids.add(model)
    for n, row in enumerate(data["rows"]):
        where = f"rows[{n}]"
        if not isinstance(row, dict):
            bad(f"{where} must be an object")
        if "active" in row:
            bad(f"{where} has its own `active`; the table keeps one active account per family in the root `active`")
        if not _text(row.get("alias")):
            bad(f"{where}.alias must be a nonempty string without control characters or lone surrogates")
        where = f"row {row['alias']}"
        also = row.get("also", [])
        if not isinstance(also, list) or not all(_text(a) for a in also):
            bad(f"{where}: `also` must be a list of names without control characters or lone surrogates")
        if row.get("harness") not in HARNESSES:
            bad(f"{where}: harness must be one of {', '.join(HARNESSES)}")
        if not _text(row.get("family")):
            bad(f"{where}: family must be a nonempty string without control characters or lone surrogates")
        accounts = row.get("accounts")
        if not isinstance(accounts, dict) or not accounts:
            bad(f"{where}: accounts must be a nonempty object")
        for key, entry in accounts.items():
            if not _text(key):
                bad(f"{where}: an account must be a nonempty name without control characters or lone surrogates")
            if not isinstance(entry, dict) or not _text(entry.get("model")) or any(c.isspace() for c in entry["model"]):
                bad(f"{where}: accounts.{key}.model must be a model ID without spaces, control characters and lone "
                    "surrogates")
            if "login" in entry and not isinstance(entry["login"], bool):
                bad(f"{where}: accounts.{key}.login must be true or false")
            if row["harness"] == "claude" and key not in CLAUDE_ACCOUNTS:
                bad(f"{where}: a claude account must be one of {', '.join(CLAUDE_ACCOUNTS)}")
        levels = row.get("thinking")
        if not isinstance(levels, list) or not levels or not all(level in LEVELS for level in levels):
            bad(f"{where}: thinking must be a nonempty list of: {', '.join(LEVELS)}")
        if len(accounts) > 1 and active.get(row["family"]) not in accounts:
            bad(f"{where}: the family {row['family']} has more than one account, so the root `active` must name one "
                f"of {', '.join(accounts)} for it")
        if "limits" in row:
            if row["harness"] != "pi" or not isinstance(row["limits"], dict):
                bad(f"{where}.limits must be an object on a Pi row")
            for role, limits in row["limits"].items():
                key = f"{where}.limits.{role}"
                if not _text(role) or not isinstance(limits, dict):
                    bad(f"{key} must map a role name to an object")
                for field, value in limits.items():
                    if field not in ("contextWindow", "compactAtTokens"):
                        bad(f"{key}.{field} is not a token limit")
                    if type(value) is not int or not 0 < value <= 2**53 - 1:
                        bad(f"{key}.{field} must be a positive safe integer")
                if "contextWindow" in limits and limits.get("compactAtTokens", 0) > limits["contextWindow"]:
                    bad(f"{key}.compactAtTokens exceeds {key}.contextWindow")
                for model in row_ids(row):
                    if limited.setdefault((role, model), limits) != limits:
                        bad(f"{key} conflicts with the limits for {model} on another row")
        for name in [row["alias"], *also]:
            collision = exact_collision(name, ids)
            if collision:
                bad(f"{where}: the name {name} {collision}. A name of the table must not be an exact model ID")
            key = (name.strip().lower(), row["harness"])
            if key in seen:
                bad(f"the name {name} is in the rows {seen[key]} and {row['alias']} of the harness {row['harness']}")
            seen[key] = row["alias"]


def exact_collision(name, ids):
    """Why the table name `name` collides with an exact model ID of `ids`, or None: it holds `/`, it is an exact ID,
    it plus a level spells one (with or without a separator), or it is an exact ID plus a level."""
    name = _norm(name)
    if "/" in name:
        return "holds /"
    if name in ids:
        return "is a model of the table"
    for level in LEVELS:
        if any(name + sep + level in ids for sep in ("", "-", "_", " ")):
            return f"plus the level {level} spells a model of the table"
        if name.endswith(level) and name[:-len(level)].rstrip(SEPARATORS) in ids:
            return f"is a model of the table plus the level {level}"
    return None


def _rows_named(table, name):
    return [r for r in table["rows"] if name in [a.strip().lower() for a in [r["alias"], *r.get("also", [])]]]


def split_name(table, text):
    """(rows, level or None) for a table name, or ([], None) when `text` is no table name.

    A whole name that matches a row has no level. Else the longest level word at the end is the level, with or without
    a separator before it (opus5.5xhigh, opus5.5 xhigh and opus5.5-xhigh are equal). No regard to case."""
    name = _norm(text)
    if is_exact(table, name):
        return [], None
    rows = _rows_named(table, name)
    if rows:
        return rows, None
    for level in LEVELS_BY_LENGTH:
        if name.endswith(level):
            base = name[:-len(level)].rstrip(SEPARATORS)
            rows = _rows_named(table, base) if base else []
            if rows:
                return rows, level
    return [], None


def lookup(table, text, harness=None, account=None, thinking=None):
    """The launch of the table name `text`, or None when `text` is no table name or an exact model ID (is_exact).

    Returns {name, row, harness, family, account, claude_account, model, thinking, levels, accounts, pattern}. `model`
    keeps LEVEL_SLOT when the level is not known yet; `pattern` is the model of the account with LEVEL_SLOT. Raises Refusal for a harness, an account or a level that
    contradicts the row, and for a name that more than one harness has when no harness is given."""
    if table is None or not text:
        return None
    rows, level = split_name(table, text)
    if not rows:
        return None
    if harness is not None:
        mine = [r for r in rows if r["harness"] == harness]
        if not mine:
            raise Refusal(f"the table name {text} is a model of the harness {rows[0]['harness']}, not of --harness "
                          f"{harness}. Leave --harness out, or give the harness of the row.")
        rows = mine
    if len(rows) > 1:
        raise Refusal(f"the table name {text} is in more than one harness ({', '.join(r['harness'] for r in rows)}). "
                      "Give --harness.")
    row = rows[0]
    if thinking is not None and level is not None and thinking != level:
        raise Refusal(f"the table name {text} gives the level {level}, and --thinking gives {thinking}. Give one level.")
    return row_launch(table, row, text, account=account, thinking=level or thinking)


def row_launch(table, row, name=None, account=None, thinking=None):
    """The launch of the row `row` with the level `thinking` (or None), on `account` or else on the active account of
    its family (or its only account): the answer of lookup, whose `name` is `name` (default: the alias). Raises
    Refusal for a level that the row does not list and for an account that it does not have."""
    level = thinking
    if level is not None and level not in row["thinking"]:
        raise Refusal(f"the row {row['alias']} lists no level {level}. Give one of: {', '.join(row['thinking'])}.")
    accounts = row["accounts"]
    if account is not None:
        if account not in accounts:
            raise Refusal(f"the row {row['alias']} has no account {account}. Its accounts: {', '.join(accounts)}.")
        key = account
    else:
        key = next(iter(accounts)) if len(accounts) == 1 else table.get("active", {})[row["family"]]
    model = accounts[key]["model"]
    if level is not None:
        model = model.replace(LEVEL_SLOT, level)
    return {"name": row["alias"] if name is None else name, "row": row["alias"], "harness": row["harness"],
            "family": row["family"], "account": key,
            "claude_account": key if row["harness"] == "claude" else None, "model": model, "thinking": level,
            "levels": list(row["thinking"]), "accounts": list(accounts), "pattern": accounts[key]["model"]}


# ---------------------------------------------------------------------------
# The labels of the window "Role models" of the Herdr app (role_set.py; SPAWN.md, "Role set launch"): a table label
# names a row, and an old fixed label follows the row that has its exact model.
# ---------------------------------------------------------------------------
LABEL_PREFIX = "table/"
# Only a row whose name and harness have these shapes travels as a label: `roles=` and the role models line take no
# space, comma, colon or backtick in a name.
LABEL_NAME = re.compile(r"[A-Za-z0-9._-]{1,64}")
LABEL_HARNESS = re.compile(r"[a-z][a-z0-9-]{0,15}")


def label_of(row):
    """The table label `table/<harness>/<alias>` of a row, or None when its alias or harness has no label shape."""
    if LABEL_NAME.fullmatch(row["alias"]) and LABEL_HARNESS.fullmatch(row["harness"]):
        return f"{LABEL_PREFIX}{row['harness']}/{row['alias']}"
    return None


def label_row(table, label):
    """The row of the table label `label` (its harness and its alias, no regard to case), or None."""
    harness, _, name = label[len(LABEL_PREFIX):].partition("/") if label.startswith(LABEL_PREFIX) else ("", "", "")
    if not (LABEL_HARNESS.fullmatch(harness) and LABEL_NAME.fullmatch(name)) or table is None:
        return None
    return next((r for r in table["rows"] if r["harness"] == harness and r["alias"].strip().lower() == name.lower()
                 and label_of(r)), None)


def follow(table, harness, models, default_level=None):
    """The row that an old fixed label follows at each of its levels: {level: (row, cause)}.

    `models` maps each level that the label offers (None: the label with no level) to the exact model ID of the label
    with that level today. `default_level` is the level of the label with no level when its ID carries one (an agy
    label: its default effort). Each level on its own: the candidates are the rows of `harness` whose row_ids hold the
    ID of that level.
    - Exactly one row that lists the level (None: `default_level`, if any): (row, None). The label follows the row at
      this level; a launch takes the active account of the row (row_launch), not the account whose model matched.
    - That row has a name with no label shape (label_of): (row, cause). No text can name the row, and the exact ID
      would start another account: role_set.py refuses a Start with this choice (fail closed).
    - No row, more than one row, or one row that lists no such level: (None, cause). The label keeps its exact model."""
    out = {}
    for level, model in models.items():
        need = level if level is not None else default_level
        found = [r for r in table["rows"] if r["harness"] == harness and model.lower() in row_ids(r)] if table else []
        if table is None:
            out[level] = (None, "no valid model table")
        elif not found:
            out[level] = (None, f"no row of the harness {harness} has this model")
        elif len(found) > 1:
            out[level] = (None, f"more than one row of the harness {harness} has the model: "
                                f"{', '.join(r['alias'] for r in found)}")
        elif need is not None and need not in found[0]["thinking"]:
            out[level] = (None, f"the row {found[0]['alias']} has the model {model} and lists no level {need}")
        elif label_of(found[0]) is None:
            out[level] = (found[0], f"the row {found[0]['alias']} has the model {model}, and its name or harness has "
                                    f"no label shape ({LABEL_NAME.pattern}, {LABEL_HARNESS.pattern}): no text can "
                                    "name the row. Give the row such a name, or choose another model.")
        else:
            out[level] = (found[0], None)
    return out


def harness_of(table, text):
    """The harness of the table name `text` when one harness has it, else None."""
    rows, _ = split_name(table, text or "") if table else ([], None)
    harnesses = {r["harness"] for r in rows}
    return harnesses.pop() if len(harnesses) == 1 else None


def is_name(table, text):
    """True when `text` is a name of the table (with or without a level), not an exact model ID."""
    return bool(table and text and split_name(table, text)[0])


def normalize_inputs(table, inputs):
    """Role models `inputs` ({harness, account, model, thinking}) with a table name in `model`, resolved to the exact
    harness, account, model ID and level (plus `table`, the launch of the row). Inputs with an exact model ID come back
    unchanged. A table name that does not resolve comes back with `unusable` (the cause): the choice stays in force,
    and no launch matches it."""
    if inputs.get("unusable"):
        return inputs
    try:
        hit = lookup(table, inputs.get("model"), harness=inputs.get("harness"), account=inputs.get("account"),
                     thinking=inputs.get("thinking"))
    except Refusal as exc:
        return dict(inputs, unusable=str(exc))
    if hit is None:
        if not inputs.get("harness"):
            return dict(inputs, unusable="the inputs name no harness and no name of the model table")
        return inputs
    out = {k: v for k, v in inputs.items() if k not in ("account", "thinking")}
    out.update(harness=hit["harness"], model=hit["model"], table=hit)
    if hit["claude_account"]:
        out["account"] = hit["claude_account"]
    if hit["thinking"]:
        out["thinking"] = hit["thinking"]
    return out


# ---------------------------------------------------------------------------
# The state of an account: a login mark of the owner in the table, and the shared meter cache of the footer.
# Each reading gives ("bad", cause), ("quota", None) or ("unknown", None). A reading that is old, of another account,
# not verified, or of a wrong shape is unknown, and unknown is no refusal.
# ---------------------------------------------------------------------------
BAD, QUOTA, UNKNOWN = "bad", "quota", "unknown"
CODEX_PROVIDER = re.compile(r"^openai-codex(?:-[1-9]\d*)?$")


def meter_folder():
    return os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), METER_FOLDER)


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError, UnicodeError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def _number(value):
    """A finite number of a reading as a float, else None: a boolean, a text, NaN, an infinity and a number too large
    for a float say nothing."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        value = float(value)
    except OverflowError:
        return None
    return value if math.isfinite(value) else None


def _epoch(value):
    """Seconds since the epoch of an ISO time text (with a zone) or a number in seconds, else None."""
    if isinstance(value, str):
        from datetime import datetime
        try:
            when = datetime.fromisoformat(value.replace("Z", "+00:00"))
            value = when.timestamp() if when.tzinfo else None
        except (ValueError, OverflowError, OSError):
            return None
    return _number(value)


def _fresh(at_ms, now):
    """True when `at_ms` (ms since the epoch) is a valid time, not in the future and younger than METER_MAX_AGE."""
    at = _number(at_ms)
    return at is not None and 0 <= now - at / 1000 < METER_MAX_AGE


def _window(percent_left, reset, now):
    """The state of one meter window: bad at 0% left before its reset, quota with more left. A missing or bad value,
    a missing reset or a reset that has passed: unknown."""
    left, at = _number(percent_left), _epoch(reset)
    if left is None or not 0 <= left <= 100 or at is None or at <= now:
        return UNKNOWN
    return BAD if left <= 0 else QUOTA


def _combine(states):
    """One state of a list of (state, cause): bad wins, then quota, else unknown."""
    states = list(states)
    return (next((s for s in states if s[0] == BAD), None) or next((s for s in states if s[0] == QUOTA), None)
            or (UNKNOWN, None))


def codex_cache_name(home, profile=None):
    """The file name of the shared Codex reading (codex-cache.mjs codexCache): codex-usage for the default profile,
    else codex-usage-<key>. The key is in the file as profileKey."""
    profiles = os.path.join(home, ".pi", "profiles")
    preferred = next((os.path.join(profiles, n) for n in ("tenant-pi", "tenant-pi-full")
                      if os.path.isdir(os.path.join(profiles, n))), None)
    if profile is None:  # the profile of the footer (statusline-pi-footer.mjs PROFILE)
        profile = os.environ.get("PI_FOOTER_PROFILE") or os.path.join(
            profiles, "tenant-pi" if os.path.isdir(os.path.join(profiles, "tenant-pi")) else "tenant-pi-full")
    if not os.path.exists(profile):
        return None, None
    real = os.path.realpath(profile)
    key = hashlib.sha256(real.encode()).hexdigest()[:8]
    default = preferred is not None and real == os.path.realpath(preferred)
    return ("codex-usage" if default else f"codex-usage-{key}"), key


def codex_meter(account, folder, now, home=None):
    """The state of Codex account `account` in the shared reading (codex-cache.mjs: publicRow, valid,
    visibleCodexReading). Each refusal needs a fresh snapshot (`checkedAt`), also `login: false`; a cached row
    (`state: unknown`) needs its own fresh `goodAt` time too. A reading that is old or has no valid time is unknown."""
    name, key = codex_cache_name(home or os.path.expanduser("~"))
    data = _read(os.path.join(folder, f"{name}.json")) if name else None
    snapshot = data.get("snapshot") if data else None
    if not isinstance(snapshot, dict) or data.get("profileKey") != key or not isinstance(snapshot.get("accounts"), list):
        return UNKNOWN, None
    if not _fresh(snapshot.get("checkedAt"), now):
        return UNKNOWN, None
    provider = "openai-codex" if account == "1" else f"openai-codex-{account}"
    rows = [r for r in snapshot["accounts"] if isinstance(r, dict) and r.get("provider") == provider]
    if len(rows) != 1 or not CODEX_PROVIDER.match(provider):
        return UNKNOWN, None
    row = rows[0]
    if row.get("login") is False:
        return BAD, "no login on this host (the meter cache of the footer)"
    windows = row.get("windows")
    if not isinstance(windows, list) or not all(isinstance(w, dict) for w in windows):
        return UNKNOWN, None
    if row.get("state") == "unknown":
        good = data.get("goodAt")
        if not _fresh(good.get(provider) if isinstance(good, dict) else None, now):
            return UNKNOWN, None
        if any(_epoch(w.get("resetsAt")) is not None and _epoch(w["resetsAt"]) <= now for w in windows):
            return UNKNOWN, None  # codex-cache.mjs valid(): each window of a cached row must still be open
    elif row.get("state") != "ok":
        return UNKNOWN, None
    open_windows = [w for w in windows if w.get("unavailable") is not True]
    return _combine(((state, f"the meter shows 0% left ({w.get('label')}, reset {w.get('resetsAt')})")
                     for w in open_windows for state in [_window(w.get("remainingPercent"), w.get("resetsAt"), now)]))


# The window of a Claude reading. statusline-pi-footer.mjs pairs the rate-limits key five_hour with the usage kind
# session, and seven_day with weekly_all. A weekly_scoped limit (one model) has no pair.
CLAUDE_WINDOWS = {"session": "five_hour", "weekly_all": "seven_day", "five_hour": "five_hour", "seven_day": "seven_day"}


def claude_meter(account, model, folder, now):
    """The state of Claude account slot `account` for `model` in the shared readings of the footer.

    A 0% reading refuses only from usage-<N>.json with an account key (`account`, statusline-pi-footer.mjs ownReading)
    that no newer reading of another slot holds: then the account has not moved to another slot. rate-limits-<N>.json
    carries no account key, so it is not verified: it never refuses and never counts as quota. A 0% stays bad until a
    reading of the same window with quota is strictly newer (each time valid and not in the future); a reading of
    another window does not lift it. The login files of a slot are not read."""
    readings = []  # (time in ms, window, state, cause, verified)
    usage = _read(os.path.join(folder, f"usage-{account}.json"))
    at = _number(usage.get("at")) if usage else None
    if usage and _fresh(at, now) and isinstance(usage.get("limits"), list):
        key = usage.get("account")
        verified = isinstance(key, str) and bool(key.strip())
        for other in CLAUDE_ACCOUNTS:
            theirs = _read(os.path.join(folder, f"usage-{other}.json")) if other != account and verified else None
            their_at = _number(theirs.get("at")) if theirs else None
            if theirs and theirs.get("account") == key and _fresh(their_at, now) and their_at > at:
                verified = False  # the account is in slot `other` now
        for limit in usage["limits"]:
            if not isinstance(limit, dict):
                continue
            scope = limit.get("scope")
            name = ((scope.get("model") if isinstance(scope, dict) else None) or {})
            name = name.get("display_name") if isinstance(name, dict) else None
            kind = limit.get("kind")
            window = (CLAUDE_WINDOWS.get(kind) if kind in ("session", "weekly_all") else
                      f"weekly_scoped {name.strip().lower()}" if kind == "weekly_scoped" and isinstance(name, str)
                      and _scoped(name, model) else None)
            used = _number(limit.get("percent"))
            if window and used is not None:
                readings.append((at, window, _window(100 - used, limit.get("resets_at"), now),
                                 f"the meter shows 0% left ({kind}, reset {limit.get('resets_at')})", verified))
    rates = _read(os.path.join(folder, f"rate-limits-{account}.json"))
    limits = rates.get("limits") if rates else None
    at = _number(rates.get("at")) if rates else None
    if rates and _fresh(at, now) and isinstance(limits, dict):
        for window in ("five_hour", "seven_day"):
            value = limits.get(window)
            used = _number(value.get("used_percentage")) if isinstance(value, dict) else None
            if used is not None:
                readings.append((at, window, _window(100 - used, value.get("resets_at"), now),
                                 f"the meter shows 0% left ({window})", False))
    for at, window, state, cause, verified in readings:
        if state == BAD and verified and not any(
                w == window and s == QUOTA and a > at for a, w, s, _, _ in readings):
            return BAD, cause
    return (QUOTA, None) if any(s == QUOTA and v for _, _, s, _, v in readings) else (UNKNOWN, None)


def _scoped(display_name, model):
    """True when the model scope `display_name` of a Claude limit (for example "Opus 5.5") names `model`
    (claude-opus-5-5): the words of the name, joined with `-`, are in the model ID."""
    words = [w for w in re.split(r"[^a-z0-9]+", display_name.lower()) if w]
    return bool(words) and "-".join(words) in "-".join(w for w in re.split(r"[^a-z0-9]+", model.lower()) if w)


def account_state(table, family, account, model, folder=None, now=None):
    """(state, cause) of `account` of `family` for `model`: BAD with the cause, QUOTA, or UNKNOWN."""
    folder = folder or meter_folder()
    now = time.time() if now is None else now
    for row in table["rows"]:
        entry = row["accounts"].get(account) if row["family"] == family else None
        if entry and entry.get("login") is False:
            return BAD, "no login on this host (the mark `login: false` of the table)"
    try:
        if family == "claude":
            return claude_meter(account, model, folder, now)
        if family == "codex":
            return codex_meter(account, folder, now)
    except (ValueError, OverflowError, TypeError):
        pass  # a reading that does not convert says nothing
    return UNKNOWN, None


def account_cause(table, family, account, model, folder=None, now=None):
    """The cause why `account` of `family` cannot start `model`, or None (also when nothing is known)."""
    state, cause = account_state(table, family, account, model, folder, now)
    return cause if state == BAD else None


def account_problem(table, hit, explicit=False, folder=None, now=None):
    """The refusal text when the account of the launch `hit` has no login or no quota, else None. The other accounts
    are those of the matched row (one family)."""
    cause = account_cause(table, hit["family"], hit["account"], hit["model"], folder, now)
    if cause is None:
        return None
    row = next(r for r in table["rows"] if r["alias"] == hit["row"] and r["harness"] == hit["harness"])
    quota, unknown = [], []
    for key, entry in row["accounts"].items():
        if key != hit["account"]:
            state, _ = account_state(table, row["family"], key, entry["model"], folder, now)
            (quota if state == QUOTA else unknown if state == UNKNOWN else []).append(key)
    how = "the account" if explicit else "the active account"
    return (f"{how} {hit['account']} of the family {hit['family']} cannot start {hit['row']} ({hit['model']}): {cause}. "
            f"Other accounts of the row: with quota {', '.join(quota) or 'none'}; with no reading "
            f"{', '.join(unknown) or 'none'}. Change the active account with: python3 "
            f"{os.path.join(HERE, 'model_table.py')} active {hit['family']} <account> (the owner decides), or give "
            f"--account N for one launch.")


# ---------------------------------------------------------------------------
# The command `active`: show or set the active account of one family. It changes only that value of the file.
# ---------------------------------------------------------------------------
def families(table):
    """{family: [accounts]} of the families with a row of more than one account."""
    out = {}
    for row in table["rows"]:
        if len(row["accounts"]) > 1:
            known = out.setdefault(row["family"], [])
            known.extend(k for k in row["accounts"] if k not in known)
    return out


def _value_span(text, key, *nested, start=0):
    """The exact value span of a path of keys in a checked JSON object, or None for a missing key."""
    decoder = json.JSONDecoder()

    def skip(j):
        while j < len(text) and text[j] in " \t\r\n":
            j += 1
        return j

    i = skip(skip(start) + 1)  # past the opening brace
    while text[i] != "}":
        name, i = decoder.raw_decode(text, i)
        start = skip(skip(i) + 1)  # past the colon
        _, end = decoder.raw_decode(text, start)
        if name == key:
            return _value_span(text, *nested, start=start) if nested else (start, end)
        i = skip(end)
        if text[i] == ",":
            i = skip(i + 1)
    return None


def _read_text(path):
    with open(path, encoding="utf-8", newline="") as f:  # newline="": the line endings stay as they are
        return f.read()


def _change(path, rewrite, family, account):
    """A lock file beside the table (.model-table.json.lock) serializes both commands: the read, the change and
    the replace run under it. The command waits for the lock at most LOCK_WAIT seconds. The last comparison, just before
    the replace, refuses a file that changed since the read; a change after it is not seen. Directly before the replace, the displaced file stays as
    model-table.json.prev (keep_previous). The line endings of the file stay. Each lock, read, decode or write error
    raises TableError."""
    path = os.path.realpath(path)  # a link to the table keeps pointing to the changed file
    lock_path = os.path.join(os.path.dirname(path), f".{os.path.basename(path)}.lock")
    try:
        lock = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as exc:
        raise TableError(f"{path}: cannot open the lock file {lock_path}: {exc}") from None
    try:
        deadline = time.monotonic() + LOCK_WAIT
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TableError(f"{path}: another command held the lock file {lock_path} for more than "
                                     f"{LOCK_WAIT} seconds; nothing was written. Run the command again later.") from None
                time.sleep(0.1)
            except OSError as exc:
                raise TableError(f"{path}: cannot lock the lock file {lock_path}: {exc}") from None
        return _rewrite(path, rewrite, family, account)
    finally:
        os.close(lock)


def _rewrite(path, rewrite, family, account, *, check_only=False):
    """The preflight checks the same edit as the locked writer, without creating a lock file."""
    try:
        text = _read_text(path)
        before = os.stat(path)
    except FileNotFoundError:
        if check_only:
            return False
        raise TableError(f"{path}: no table file") from None
    except (OSError, ValueError) as exc:  # ValueError: UnicodeDecodeError
        raise TableError(f"{path}: {exc}") from None
    table = parse(text, path)
    new, result = rewrite(table, text, family, account)
    if new is not None:
        parse(new, path)
        if check_only:
            return True
        if new == text:
            return result
        try:
            _replace(path, text, new, before)
        except (OSError, ValueError) as exc:
            raise TableError(f"{path}: cannot write the table: {exc}") from None
    return result


def check_active(table, family, account):
    path = table["path"]
    known = families(table)
    if family not in known:
        raise TableError(f"{path}: no family {family} with more than one account. Families: {', '.join(known) or 'none'}")
    for row in table["rows"]:
        if row["family"] == family and len(row["accounts"]) > 1 and account not in row["accounts"]:
            raise TableError(f"{path}: the row {row['alias']} of the family {family} has no account {account}")


def _active_text(table, text, family, account):
    check_active(table, family, account)
    start, end = _value_span(text, "active", family)  # required for every multi-account family
    return text[:start] + json.dumps(account) + text[end:], {**table["active"], family: account}


def set_active(path, family, account):
    """Make `account` active. Only the value `active` changes."""
    return _change(path, _active_text, family, account)


def _slot_entry(row, account):
    for entry in row["accounts"].values():
        if row["family"] == "claude" and row["harness"] == "claude":
            return dict(entry, launcher=f"claude{account}")
        if row["family"] == "codex" and row["harness"] == "pi":
            source, _, model = entry["model"].partition("/")
            if model and CODEX_PROVIDER.fullmatch(source):
                provider = "openai-codex" if account == "1" else f"openai-codex-{account}"
                return dict(entry, provider=provider, model=f"{provider}/{model}")


def _accounts_text(table, text, family, account):
    """Decode the rows in order to find their exact offsets, including when two accounts objects are identical."""
    if family not in METER_FAMILIES or account not in CLAUDE_ACCOUNTS:
        raise TableError("Use claude or codex and slot 1, 2 or 3.")
    decoder = json.JSONDecoder()
    pos = _value_span(text, "rows")[0] + 1
    pieces, skipped = [], []
    last = 0
    for row in table["rows"]:
        start = text.index("{", pos)  # check() requires an array of objects
        _, pos = decoder.raw_decode(text, start)
        if row["family"] != family:
            continue
        if account in row["accounts"]:
            if row["accounts"][account].get("login") is False:
                left, right = _value_span(text, "accounts", account, "login", start=start)
                pieces.extend([text[last:left], "true"])
                last = right
            continue
        entry = _slot_entry(row, account)
        # A second account requires an existing active choice. Login cannot choose one for the owner.
        if not entry or table.get("active", {}).get(family) not in (*row["accounts"], account):
            skipped.append(row["alias"])
            continue
        if entry.get("login") is False:
            del entry["login"]  # no missing-login mark for a newly signed-in account
        _, end = _value_span(text, "accounts", start=start)
        close = start + len(text[start:end - 1].rstrip())
        pieces.extend([text[last:close], f', "{account}": {json.dumps(entry)}'])
        last = close
    return ("".join(pieces) + text[last:] if pieces else None), skipped


def _use_text(table, text, family, account):
    new, skipped = _accounts_text(table, text, family, account)
    if new is not None:
        text, table = new, parse(new, table["path"])
    return _active_text(table, text, family, account)[0], skipped


def add_account(path, family, account, *, activate=False):
    """Register a slot and optionally select it in the same write. Return rows that need an edit by the owner."""
    return _change(path, _use_text if activate else _accounts_text, family, account)


def _replace(path, text, new, before):
    """Write `new` to a temporary file beside `path`, then replace `path` when it still holds `text`. Directly before
    the replace, the file at `path` stays as `path`.prev (keep_previous)."""
    mode = os.stat(path).st_mode & 0o777
    fd, tmp = tempfile.mkstemp(prefix=".model-table-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(new)
        os.chmod(tmp, mode)
        now = os.stat(path)
        if ((now.st_ino, now.st_size, now.st_mtime_ns) != (before.st_ino, before.st_size, before.st_mtime_ns)
                or _read_text(path) != text):
            raise TableError(f"{path}: the file changed while this command ran; nothing was written. Run it again.")
        keep_previous(path)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def keep_previous(path):
    """Keep the file at `path` as `path`.prev beside it (a hard link, else a copy), in place of an older .prev.

    The lock keeps `active` commands apart, and an editor does not take it: an editor save in the same moment can be
    displaced, and .prev holds the file from before the command. A failure raises TableError and changes nothing."""
    prev = path + ".prev"
    tmp = os.path.join(os.path.dirname(path), f".{os.path.basename(prev)}-{os.getpid()}-{time.monotonic_ns()}")
    try:
        try:
            os.link(path, tmp)
        except OSError:
            shutil.copy2(path, tmp)  # a file system with no hard links
        os.replace(tmp, prev)
        if os.path.lexists(tmp):
            os.unlink(tmp)  # tmp and .prev were one file (a retry after a failed replace): rename did nothing
    except OSError as exc:
        if os.path.lexists(tmp):
            os.unlink(tmp)
        raise TableError(f"{prev}: cannot keep the file before the change: {exc}; nothing was written") from None


def main(argv):
    path = table_path()
    try:
        if argv == ["active", "--check"]:
            table = load(path)
            print(json.dumps(table.get("active", {}) if table is not None else None))
            return 0
        if argv[:2] == ["use", "--check"] and len(argv) == 4:
            print(json.dumps(_rewrite(path, _use_text, argv[2], argv[3], check_only=True)))
            return 0
        if len(argv) == 3 and argv[0] in ("add", "use"):
            for name in add_account(path, argv[1], argv[2], activate=argv[0] == "use"):
                print(f"No suitable entry or active choice. Check row: {name}")
            return 0
        if not argv or argv[0] != "active" or len(argv) not in (1, 3):
            print(__doc__, file=sys.stderr)
            return 2
        if len(argv) == 3:
            active = set_active(path, argv[1], argv[2])
            print(f"{argv[1]}: account {argv[2]} is active now ({path}). "
                  f"Backup from the last change, if any: {os.path.realpath(path)}.prev.")
            return 0
        table = load(path)
        if table is None:
            print(f"no model table at {path}. spawn.py takes exact model IDs only. model-table.example.json shows the "
                  "shape.")
            return 0
        active = table.get("active", {})
        for family, accounts in families(table).items():
            print(f"{family}: active account {active.get(family)} (accounts: {', '.join(accounts)})")
        return 0
    except TableError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
