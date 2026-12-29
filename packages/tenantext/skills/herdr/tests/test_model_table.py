"""The model table of the owner (model_table.py, SPAWN.md "Model table"): the name rules, the role models guard, the bad
account refusal and the command `active`. spawn.py runs with --dry-run; no Herdr server and no harness are needed.

Run: python3 -m unittest discover -s skills/herdr/tests
"""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import time
import unittest

from caught_stderr import catch_stderr  # noqa: E402
from harness_edition import full_edition
from unittest import mock

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SKILL, "scripts"))
os.environ.setdefault("HERDR_SKILL_STATE_DIR", tempfile.mkdtemp(prefix="herdr-skill-test-"))
os.environ.setdefault("HERDR_SKILL_RESOURCES", os.path.join(os.environ["HERDR_SKILL_STATE_DIR"], "no-machine-file.json"))
os.environ.pop("HC_TERMINAL_ID", None)

spec = importlib.util.spec_from_file_location("spawn_table", os.path.join(SKILL, "scripts", "spawn.py"))
spawn = importlib.util.module_from_spec(spec)
spec.loader.exec_module(spawn)
model_table = spawn.model_table

TABLE = {
    "note": "kept as written",
    "active": {"claude": "1", "codex": "2"},
    "rows": [
        {"alias": "deep", "also": ["deep-c"], "harness": "claude", "family": "claude",
         "accounts": {"1": {"model": "model-a"}, "2": {"model": "model-a"}}, "thinking": ["low", "medium", "high", "xhigh"]},
        {"alias": "quick", "also": ["model-q"], "harness": "pi", "family": "codex",
         "accounts": {"1": {"model": "prov-1/model-q"}, "2": {"model": "prov-2/model-q"}},
         "thinking": ["off", "minimal", "low", "medium", "high", "xhigh", "max"]},
        {"alias": "slug", "also": [], "harness": "agy", "family": "antigravity",
         "accounts": {"one": {"model": "slug-model-<level>"}}, "thinking": ["low", "medium", "high"]},
    ],
}
ME = {"workspace": "proj", "workspace_id": "w1", "tab_id": "t1", "pane_id": "p1"}


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(data if isinstance(data, str) else json.dumps(data, indent=2))


def run_spawn(home, *args, table=TABLE, entries=None, models=None, handoff=None, pi_models=None):
    """spawn.py --dry-run for a worker in `home`: (exit code, JSON line or None, stderr). `entries`: the transcript of
    the calling coordinator; `handoff`: the text of the handoff file in its record (both None: no coordinator).
    `pi_models`: the stand-in of `pi --list-models` (resolve_pi_model); None: an ID with `/` stays, a short name
    gets prov-1/."""
    config = os.path.join(home, "config", "herdr-skill")
    if table is not None:
        write(os.path.join(config, "model-table.json"), table)
    if models is not None:
        write(os.path.join(config, "models.json"), models)
    caller = None
    if entries is not None or handoff is not None:
        transcript = os.path.join(home, "session.jsonl")
        write(transcript, "".join(json.dumps(e) + "\n" for e in entries or []))
        record = {"pane_id": "p1", "role": "coordinator"}
        if handoff is not None:
            record["handoff_file"] = os.path.join(home, "handoff.md")
            write(record["handoff_file"], handoff)
        caller = (record, {"agent": "claude", "agent_session": {"kind": "path", "value": transcript}}, "p1", None)
    out, err, code = io.StringIO(), io.StringIO(), 0
    env = {"HOME": home, "XDG_CONFIG_HOME": os.path.join(home, "config"), "XDG_CACHE_HOME": os.path.join(home, "cache")}
    with mock.patch.dict(os.environ, env), \
            mock.patch.multiple(spawn, require_herdr_env=lambda: None, ensure_layout_readonly=lambda: ME, live_agents=lambda: [],
                                caller_coordinator=lambda app: caller, place=mock.DEFAULT, herdr=mock.DEFAULT,
                                resolve_pi_model=pi_models or (lambda m, timeout=60: m if "/" in m else "prov-1/" + m),
                                agy_executable=lambda: "agy") as mocks, \
            mock.patch.object(spawn.shutil, "which", lambda name: f"/bin/{name}"), \
            mock.patch.object(spawn.subprocess, "run", lambda *a, **k: mock.Mock(returncode=0, stderr="", stdout="".join(
                f"slug-model-{e}\tSlug {e}\n" for e in ("low", "medium", "high")))), \
            mock.patch.object(sys, "argv", ["spawn.py", "--role", "worker", "--cwd", home, "--dry-run", *args]), \
            contextlib.redirect_stdout(out), catch_stderr(err):
        try:
            spawn.main()
        except SystemExit as exc:
            code = exc.code
    mocks["place"].assert_not_called()
    return code, (json.loads(out.getvalue()) if out.getvalue().strip() else None), err.getvalue()


def launch(line):
    return None if line is None else (line["harness"], line.get("account"), line["model"], line["thinking"])


def table_with(change):
    """A copy of TABLE after `change(copy)`."""
    data = json.loads(json.dumps(TABLE))
    change(data)
    return data


# Tables whose names collide with an exact model ID: the name holds `/`, is a model, plus a level spells a model, or is
# a model plus a level. Each one is not valid.
COLLISIONS = [table_with(lambda t, name=name: t["rows"][1]["also"].append(name))
              for name in ("prov-1/model-q", "model-a", "slug-model", "model-a-high")]


class PiLimits(unittest.TestCase):
    def test_only_the_worker_on_either_astra_account_gets_the_limits(self):
        table = {"active": {"codex": "2"}, "rows": [
            {"alias": "astra", "harness": "pi", "family": "codex", "thinking": ["high"],
             "accounts": {"1": {"model": "openai-codex/gpt-6.3-astra"},
                          "2": {"model": "openai-codex-2/gpt-6.3-astra"}},
             "limits": {"worker": {"contextWindow": 350000, "compactAtTokens": 325000}}}]}
        expected = {"TENANTEXT_CONTEXT_WINDOW": "350000", "TENANTEXT_PANE_COMPACT_AT_TOKENS": "325000"}
        cases = [("worker", "astrahigh", "openai-codex-2/gpt-6.3-astra"),
                 ("worker", "openai-codex/gpt-6.3-astra", "openai-codex/gpt-6.3-astra"),
                 ("coordinator", "astrahigh", None), ("worker", "openai-codex/other", None)]
        with tempfile.TemporaryDirectory(prefix="herdr-table-test-") as home:
            for role, model, want in cases:
                with self.subTest(role=role, model=model):
                    code, line, err = run_spawn(home, "--harness", "pi", "--role", role, "--model", model, table=table)
                    self.assertEqual(code, 0, err)
                    env = line["session_env"]
                    self.assertEqual(env.get("TENANTEXT_LIMITS_MODEL"), want)
                    self.assertEqual({k: env[k] for k in expected if k in env}, expected if want else {})

    def test_native_flags_cannot_switch_into_or_out_of_a_limited_model(self):
        table = table_with(lambda t: t["rows"][1].update(limits={"worker": {"contextWindow": 350000}}))
        listing = "provider model\nprov-1 other\nprov-1 model-q\nprov-2 model-q\nprov-2 sol\nprov-2 luna\n"
        resolve = spawn.resolve_pi_model

        def lookup(model):
            with mock.patch.object(spawn.subprocess, "run", return_value=mock.Mock(returncode=0, stdout=listing)):
                return resolve(model)

        with tempfile.TemporaryDirectory(prefix="herdr-table-test-") as home:
            for model, flag, value, expected in [("quickhigh", "--model", "other", spawn.EXIT["invalid"]),
                                                 ("prov-1/other", "--model", "model-q", spawn.EXIT["invalid"]),
                                                 ("prov-2/sol", "--model", "Model Q", spawn.EXIT["invalid"]),
                                                 ("prov-2/sol", "--model", "prov-2/ model-q", spawn.EXIT["invalid"]),
                                                 ("quickhigh", "--provider", "prov-1", spawn.EXIT["invalid"]),
                                                 ("prov-2/sol", "--model", "luna", 0)]:
                with self.subTest(model=model, flag=flag, value=value):
                    code, _, err = run_spawn(home, "--harness", "pi", "--model", model, "--", flag, value,
                                             table=table, pi_models=lookup)
                    self.assertEqual(code, expected, err)

    def test_standalone_compaction_limit_respects_the_listed_window(self):
        limits = {"compactAtTokens": 500000}
        table = table_with(lambda t: t["rows"][1].update(limits={"worker": limits}))
        with mock.patch.object(spawn, "TABLE", dict(table, path="model-table.json")), contextlib.redirect_stderr(io.StringIO()):
            spawn.check_listed_window("prov-2/model-q", "500K")
            limits["compactAtTokens"] += 1
            with self.assertRaises(SystemExit) as refusal:
                spawn.check_listed_window("prov-2/model-q", "500K")
            self.assertEqual(refusal.exception.code, spawn.EXIT["invalid"])

    def test_invalid_limits_refuse_the_launch(self):
        for limits in ({"worker": {"contextWindow": 0}}, {"worker": {"contextWindow": 100, "compactAtTokens": 101}},
                       {"workers": {"contextWindow": 350000}}):
            table = table_with(lambda t: t["rows"][1].update(limits=limits))
            with self.subTest(limits=limits), tempfile.TemporaryDirectory(prefix="herdr-table-test-") as home:
                code, line, err = run_spawn(home, "--model", "quickhigh", table=table)
                self.assertEqual((code, line), (spawn.EXIT["invalid"], None), err)


class NameRules(unittest.TestCase):
    @full_edition
    def test_the_name_rules_of_the_table(self):
        # (arguments, launch or None for exit 2); without a table file, the exact inputs work as before.
        cases = [
            (("--model", "deepxhigh"), ("claude", "1", "model-a", "xhigh")),
            (("--model", "deep xhigh"), ("claude", "1", "model-a", "xhigh")),
            (("--model", "Deep-XHigh"), ("claude", "1", "model-a", "xhigh")),
            (("--model", "deep", "--thinking", "xhigh"), ("claude", "1", "model-a", "xhigh")),
            (("--model", "deep-chigh"), ("claude", "1", "model-a", "high")),
            (("--model", "deephigh", "--account", "2"), ("claude", "2", "model-a", "high")),
            (("--model", "quickmedium"), ("pi", None, "prov-2/model-q", "medium")),
            (("--harness", "pi", "--model", "model-q"), ("pi", None, "prov-2/model-q", None)),  # the table wins over a short name
            (("--harness", "pi", "--model", "prov-1/model-q"), ("pi", None, "prov-1/model-q", None)),  # an exact ID stays
            (("--model", "slughigh"), ("agy", None, "slug-model-high", "high")),
            (("--harness", "pi", "--model", "deep"), None),  # another harness
            (("--model", "deepxhigh", "--thinking", "low"), None),  # another level
            (("--model", "deepmax"), None),  # a level that the row does not list
            (("--model", "deep", "--account", "3"), None),  # an account that the row does not have
            (("--model", "slug"), None),  # agy needs the level for its slug
            (("--harness", "claude", "--model", "model-a"), ("claude", None, "model-a", None)),  # an exact ID stays exact
            (("--harness", "pi", "--model", "Prov-2/Model-Q"), ("pi", None, "Prov-2/Model-Q", None)),
        ]
        with tempfile.TemporaryDirectory(prefix="herdr-table-test-") as home:
            for args, want in cases:
                with self.subTest(args=args):
                    code, line, err = run_spawn(home, *args)
                    self.assertEqual(code, 0 if want else spawn.EXIT["invalid"], err)
                    self.assertEqual(launch(line), want)
        with tempfile.TemporaryDirectory(prefix="herdr-table-test-") as home:
            code, line, err = run_spawn(home, "--harness", "pi", "--model", "model-q", table=None)
            self.assertEqual((code, launch(line)), (0, ("pi", None, "prov-1/model-q", None)), err)
            self.assertNotIn("table", line)
            code, line, err = run_spawn(home, "--model", "deep", table=None)
            self.assertEqual(code, spawn.EXIT["invalid"])
        # A table that is not valid stops each launch: broken JSON, a duplicate key, the constant NaN, a name that is
        # an exact ID, a model ID with a control character. One broken table stops the other launch paths too.
        broken = ["{not json", '{"active": {}, "active": {}, "rows": []}', '{"rows": [], "x": NaN}', *COLLISIONS,
                  table_with(lambda t: t["rows"][1]["accounts"]["2"].update(model="prov-2/bad\u0000id"))]
        runs = [(table, ("--harness", "pi", "--model", "model-q")) for table in broken]
        runs += [("{not json", args) for args in (("--harness", "agy"), ("--model", "deephigh"))]
        for table, args in runs:
            with self.subTest(table=table, args=args), tempfile.TemporaryDirectory(prefix="herdr-table-test-") as home:
                code, line, err = run_spawn(home, *args, table=table)
                self.assertEqual((code, line), (spawn.EXIT["invalid"], None))
                self.assertIn("model-table.json", err)
        # models.json can hold a table name: its level, and --account of the row with another harness than claude.
        models = {"roles": {"worker": {"pi": {"model": "quickhigh"}, "claude": {"model": "deep", "thinking": "low"}}}}
        cases = [
            (("--harness", "pi"), ("pi", None, "prov-2/model-q", "high")),
            (("--harness", "pi", "--account", "1"), ("pi", None, "prov-1/model-q", "high")),
            (("--harness", "claude"), ("claude", "1", "model-a", "low")),
            (("--harness", "claude", "--account", "2"), ("claude", "2", "model-a", "low")),
            (("--model", "quick"), ("pi", None, "prov-2/model-q", "high")),  # the level of the models.json name of the row
        ]
        for args, want in cases:
            with self.subTest(models=args), tempfile.TemporaryDirectory(prefix="herdr-table-test-") as home:
                code, line, err = run_spawn(home, *args, models=models)
                self.assertEqual((code, launch(line)), (0, want), err)
        with tempfile.TemporaryDirectory(prefix="herdr-table-test-") as home:
            models = {"roles": {"worker": {"pi": {"model": "quickhigh", "thinking": "low"}}}}
            self.assertEqual(run_spawn(home, "--harness", "pi", models=models)[0], spawn.EXIT["invalid"])

    @full_edition
    def test_an_agy_handoff_target_passes_its_level_and_spawn_builds_the_slug_from_it(self):
        # The Start of the Herdr app stages `/handoff_coordinator agy slug high`: the command takes harness, model and
        # thinking level from its arguments, handoff.py gives them to spawn.py, and spawn.py builds the slug of the row.
        import handoff
        done = mock.Mock(returncode=0, stdout=json.dumps({"pane_id": "p9"}), stderr="")
        with mock.patch.object(handoff, "launch", return_value=done) as run:
            handoff.spawn({"account": None, "model": "slug", "thinking": "high"}, "agy", "/", "/handoff.md")
        cmd = run.call_args.args[0]
        asked = [x for flag in ("--harness", "--model", "--thinking") for x in (flag, cmd[cmd.index(flag) + 1])]
        with tempfile.TemporaryDirectory(prefix="herdr-table-test-") as home:
            code, line, err = run_spawn(home, *asked)
        self.assertEqual((code, launch(line)), (0, ("agy", None, "slug-model-high", "high")), err)


class RoleModelsGuard(unittest.TestCase):
    """A table name never starts a pane that the exact inputs would not start (exit 5), on either side of the check."""

    def owner(self, roles):
        """The transcript entries of one role models notice, or of one notice per role list of a list (oldest first)."""
        out = []
        for n, part in enumerate([roles] if isinstance(roles, str) else roles):
            part = part if "worker: " in part or "reviewer: " in part else f"worker: {part}"
            line = f"[Herdr app Start] The owner chose these role models: {part}. Start each pane with these inputs."
            out.append({"type": "user", "promptSource": "typed", "timestamp": f"2026-12-05T10:0{n}:00Z",
                        "message": {"role": "user", "content": line}})
        return out

    @full_edition
    def test_names_are_compared_after_resolution(self):
        invalid, refused = spawn.EXIT["invalid"], spawn.EXIT["role_models"]
        pi_exact = ("--harness", "pi", "--model", "prov-1/model-q")
        cases = [
            # (role models line, request, exit code, or the launch for exit 0)
            ("--harness claude --account 2 --model model-a --thinking high", ("--model", "deephigh"), refused),
            ("--harness claude --account 1 --model model-a --thinking high", ("--model", "deephigh"),
             ("claude", "1", "model-a", "high")),
            ("--harness claude --model deep --thinking high", ("--harness", "claude", "--model", "model-a", "--thinking", "high"),
             refused),
            ("--harness claude --model deep --thinking high",
             ("--harness", "claude", "--account", "1", "--model", "model-a", "--thinking", "high"), ("claude", "1", "model-a", "high")),
            ("--harness pi --model quick --thinking low", ("--harness", "pi", "--model", "prov-1/model-q", "--thinking", "low"),
             refused),
            # The forms of a table name in a role line: a level with a space, a dash, or --thinking; no --harness.
            ("--harness pi --model quick high", ("--harness", "pi", "--model", "prov-2/model-q", "--thinking", "high"),
             ("pi", None, "prov-2/model-q", "high")),
            ("--harness pi --model quick-high", ("--model", "quickhigh"), ("pi", None, "prov-2/model-q", "high")),
            ("--model quickhigh", ("--model", "quick", "--thinking", "high"), ("pi", None, "prov-2/model-q", "high")),
            ("--harness pi --model quick high", pi_exact, refused),
            ('--harness pi --model "quick high"', pi_exact, refused),
            ("--model quickhigh", pi_exact, refused),
            # A table name that does not resolve is in force and not usable: it never becomes a native model name.
            ("--harness claude --model deepmax", ("--harness", "claude"), refused),
            ("--harness pi --model deep --thinking high", ("--harness", "pi"), refused),
            ("--harness claude --model deepxhigh --thinking low", ("--harness", "claude", "--model", "deeplow"), refused),
            ("--model quick hgh", ("--harness", "pi", "--model", "prov-2/model-q", "--thinking", "high"), refused),
            # One bad role part keeps the parts of the other roles in force, with and without a table name.
            ("reviewer: --model quick --bogus x; worker: --harness pi --model quick --thinking high",
             ("--harness", "pi", "--model", "prov-1/model-q", "--thinking", "high"), refused),
            ("worker: --harness claude --model model-a; reviewer: --model other", pi_exact, refused),
            # A table role gives its account to a request with no model, and --account of its row for pi.
            ("--harness claude --model deep --thinking high", ("--harness", "claude"), ("claude", "1", "model-a", "high")),
            ("--harness pi --model quick --thinking high", ("--harness", "pi", "--account", "2"),
             ("pi", None, "prov-2/model-q", "high")),
            ("--harness pi --model quick --thinking high", ("--harness", "pi", "--account", "1"), refused),
            # agy: the final slugs are compared after the level resolves.
            ("--model slughigh", ("--model", "slug"), ("agy", None, "slug-model-high", "high")),
            # A quoted table name reads as the name, never as a model ID with quotes.
            ('--harness claude --model "deep" --thinking high', ("--harness", "claude"), ("claude", "1", "model-a", "high")),
        ]
        later = "worker: --harness claude --model model-a"
        backwards = "worker: --harness claude --model model-a; reviewer: --model prov-1/model-q --harness pi"
        reviewer_claude = ("--role", "reviewer", "--harness", "claude", "--model", "model-a")
        slots = ("reviewer: --harness claude --account 2 --model model-a --thinking high; "
                 "reviewer2: --harness claude --model model-b --thinking medium")
        claude2 = {"table": table_with(lambda t: t["active"].update(claude="2")),
                   "models": {"roles": {"reviewer": {"claude": {"model": "deep", "thinking": "high"}}}}}
        models = {"models": {"roles": {"worker": {"claude": {"model": "model-b", "thinking": "low"}}}}}
        quick_low = {"models": {"roles": {"worker": {"pi": {"model": "quick", "thinking": "low"}}}}}
        # (role models line, request, want, other inputs of run_spawn)
        cases += [
            # With no table file the line reads as before: the reviewer part with no --harness is no part.
            ("worker: --harness claude --model model-a; reviewer: --model other", pi_exact, refused, {"table": None}),
            # A spaced choice that does not read in the section of the handoff file is in force too.
            (None, pi_exact, refused, {"handoff": f"{spawn.ROLES_SECTION}\n- worker: `--model quick hgh`\n"}),
            # A level of models.json that a table name adds is no match for an exact role choice with no level; a
            # table role with no level takes it, so the exact slug with that level is the same launch.
            ("--harness pi --model prov-2/model-q", ("--model", "quick"), refused,
             {"models": {"roles": {"worker": {"pi": {"thinking": "max"}}}}}),
            ("--model slug", ("--harness", "agy", "--model", "slug-model-high"), ("agy", None, "slug-model-high", "high"),
             {"models": {"roles": {"worker": {"agy": {"thinking": "high"}}}}}),
            # A part with no table name reads as before the table, with a table: a later notice whose only part starts
            # with --model is no source, and such a part is no reviewer choice (in a notice and in a handoff section).
            ([later, "reviewer: --model prov-1/model-q --harness pi"], pi_exact, refused),
            (backwards, reviewer_claude, ("claude", None, "model-a", None)),
            (None, reviewer_claude, ("claude", None, "model-a", None), {"handoff": f"{spawn.ROLES_SECTION}\n- worker: "
                                                                        "`--harness claude --model model-a`\n- reviewer: "
                                                                        "`--model prov-1/model-q --harness pi`\n"}),
            # An exact slot with another account takes no model or account from models.json to match: the plain slot
            # starts, as with no table file.
            (slots, ("--role", "reviewer", "--harness", "claude"), ("claude", None, "model-b", "medium"), claude2),
            (slots, ("--role", "reviewer", "--harness", "claude"), ("claude", None, "model-b", "medium"),
             dict(claude2, table=None)),
            # --owner-word resolves as the ordinary path: the table role gives its row and account; only what the
            # request names changes (the level; an account and a level; the level in an agy slug).
            ("--model deephigh", ("--harness", "claude", "--thinking", "medium", "--owner-word", "w"),
             ("claude", "1", "model-a", "medium"), models),
            ("--model deephigh", ("--harness", "claude", "--owner-word", "w"), ("claude", "1", "model-a", "high"), models),
            ("--model quickhigh", ("--harness", "pi", "--account", "1", "--thinking", "low", "--owner-word", "w"),
             ("pi", None, "prov-1/model-q", "low")),
            ("--model slughigh", ("--harness", "agy", "--thinking", "medium", "--owner-word", "w"),
             ("agy", None, "slug-model-medium", "medium")),
            # --owner-word and only an --account: an account of the row keeps the row and its level; an account that
            # the row lacks is refused, and models.json gives no other model.
            ("--model quickhigh", ("--harness", "pi", "--account", "1", "--owner-word", "w"),
             ("pi", None, "prov-1/model-q", "high"), quick_low),
            ("--model deephigh", ("--harness", "claude", "--account", "3", "--owner-word", "w"), invalid, models),
        ]
        for roles, args, want, *more in cases:
            kw = dict(more[0]) if more else {}
            with self.subTest(roles=roles, args=args, **{k: str(v) for k, v in kw.items()}), \
                    tempfile.TemporaryDirectory(prefix="herdr-table-test-") as home:
                entries = self.owner(roles) if roles else None
                code, line, err = run_spawn(home, *args, entries=entries, **kw)
                self.assertEqual((code, launch(line)), (0, want) if isinstance(want, tuple) else (want, None), err)


class BadAccount(unittest.TestCase):
    def codex_reading(self, home, remaining, state="ok", reset="2999-01-01T00:00:00Z", age=0):
        """The shared Codex reading of the default profile (codex-cache.mjs), `age` ms old. `state` unknown: a cached
        row with a recent goodAt time. A remaining value None: the row `login: false`."""
        now = int(time.time() * 1000)
        profile = os.path.join(home, ".pi", "profiles", "tenant-pi")
        os.makedirs(profile, exist_ok=True)
        key = hashlib.sha256(os.path.realpath(profile).encode()).hexdigest()[:8]
        provider = lambda n: f"openai-codex-{n}" if n != "1" else "openai-codex"
        row = lambda n, left: ({"provider": provider(n), "state": "unknown", "login": False, "windows": []} if left is None
                               else {"provider": provider(n), "state": state,
                                     "windows": [{"label": "7d", "remainingPercent": left, "resetsAt": reset}]})
        write(os.path.join(home, "cache", "claude-pi-footer", "codex-usage.json"), {
            "profileKey": key, "goodAt": {provider(n): now for n in remaining},
            "snapshot": {"checkedAt": now - age, "accounts": [row(n, left) for n, left in remaining.items()]}})

    def claude_reading(self, home, slot, used, account, at=None):
        write(os.path.join(home, "cache", "claude-pi-footer", f"usage-{slot}.json"), used if account is None else {
            "at": at or int(time.time() * 1000), "account": account,
            "limits": [{"kind": "weekly_all", "percent": used, "resets_at": "2999-01-01T00:00:00Z"}]})

    @full_edition
    def test_a_bad_active_account_starts_no_pane_and_an_explicit_account_passes(self):
        login = json.loads(json.dumps(TABLE))
        login["rows"][0]["accounts"]["1"]["login"] = False
        with tempfile.TemporaryDirectory(prefix="herdr-table-test-") as home:
            self.codex_reading(home, {"1": 50, "2": 0})
            code, line, _ = run_spawn(home, "--model", "quickhigh")
            self.assertEqual((code, line), (spawn.EXIT["invalid"], None))
            code, line, _ = run_spawn(home, "--model", "quickhigh", "--account", "2")
            self.assertEqual((code, launch(line)), (0, ("pi", None, "prov-2/model-q", "high")))
            code, line, _ = run_spawn(home, "--model", "deephigh", table=login)
            self.assertEqual((code, line), (spawn.EXIT["invalid"], None))
        # (reading, request, exit code or the launch for exit 0)
        invalid, day = spawn.EXIT["invalid"], 24 * 3600 * 1000
        quick, deep = ("pi", None, "prov-2/model-q", "high"), ("claude", "1", "model-a", "high")
        now = int(time.time() * 1000)
        rates = lambda h, at, five, seven: write(os.path.join(h, "cache", "claude-pi-footer", "rate-limits-1.json"), {
            "at": at, "limits": {"five_hour": {"used_percentage": five, "resets_at": int(time.time()) + 600},
                                 "seven_day": {"used_percentage": seven, "resets_at": int(time.time()) + 600}}})
        cases = [
            (lambda h: self.codex_reading(h, {"2": 0}, state="unknown"), "quickhigh", invalid),  # a fresh cached 0%
            (lambda h: self.codex_reading(h, {"2": False}), "quickhigh", quick),  # a wrong shape
            (lambda h: self.codex_reading(h, {"2": 0}, reset=None), "quickhigh", quick),  # no reset
            (lambda h: self.codex_reading(h, {"2": None}), "quickhigh", invalid),  # a fresh `login: false`
            (lambda h: self.codex_reading(h, {"2": None}, age=day + 60000), "quickhigh", quick),  # an old one
            (lambda h: self.claude_reading(h, "1", 100, "acct-a"), "deephigh", invalid),
            (lambda h: self.claude_reading(h, "1", [1], None), "deephigh", deep),  # a wrong shape
            (lambda h: write(os.path.join(h, "cache", "claude-pi-footer", "usage-1.json"), {  # no account key
                "at": now, "limits": [{"kind": "weekly_all", "percent": 100, "resets_at": "2999-01-01T00:00:00Z"}]}),
             "deephigh", deep),
            (lambda h: (self.claude_reading(h, "1", 100, "acct-a", at=now - 60000),
                        self.claude_reading(h, "2", 10, "acct-a")), "deephigh", deep),  # account acct-a is in slot 2 now
            (lambda h: self.claude_reading(h, "1", 100, "acct-a", at=10 ** 400), "deephigh", deep),  # a time too large
            # A newer reading of another window does not lift a weekly 0%; a newer one of the same window does.
            (lambda h: (self.claude_reading(h, "1", 100, "acct-a", at=now - 60000), rates(h, now, 10, 100)),
             "deephigh", invalid),
            (lambda h: (self.claude_reading(h, "1", 100, "acct-a", at=now - 60000), rates(h, now, 10, 10)), "deephigh", deep),
        ]
        for n, (reading, name, want) in enumerate(cases):
            with self.subTest(case=n), tempfile.TemporaryDirectory(prefix="herdr-table-test-") as home:
                reading(home)
                code, line, err = run_spawn(home, "--model", name)
                self.assertEqual((code, launch(line)), (0, want) if isinstance(want, tuple) else (want, None), err)
        # The account check of a table role applies to each launch that equals the role launch: an exact request, a
        # request with no model, --owner-word, and another row with the same launch. Only --account on the command
        # line skips it. A launch that differs (--owner-word) gets the check of its own row only.
        login = table_with(lambda t: (t["rows"][1]["accounts"]["2"].update(login=False), t["rows"].append(
            {"alias": "alternate", "harness": "pi", "family": "other", "accounts": {"2": {"model": "prov-2/model-q"}},
             "thinking": ["high"]})))
        owner = RoleModelsGuard.owner(None, "--harness pi --model quick --thinking high")
        cases = [
            (("--harness", "pi", "--model", "prov-2/model-q", "--thinking", "high"), invalid),
            (("--harness", "pi"), invalid),
            (("--harness", "pi", "--model", "prov-2/model-q", "--owner-word", "a later word"), invalid),
            (("--model", "alternatehigh"), invalid),
            (("--harness", "pi", "--model", "prov-1/model-q", "--owner-word", "a later word"),
             ("pi", None, "prov-1/model-q", "high")),
            (("--harness", "pi", "--account", "2"), quick),
        ]
        for args, want in cases:
            with self.subTest(args=args), tempfile.TemporaryDirectory(prefix="herdr-table-test-") as home:
                code, line, err = run_spawn(home, *args, table=login, entries=owner)
                self.assertEqual((code, launch(line)), (0, want) if isinstance(want, tuple) else (want, None), err)
                if "--account" in args:
                    self.assertIn("warning", line)
        # An empty --account selects no account, so it never skips the refusal: it is refused before the resolution.
        with tempfile.TemporaryDirectory(prefix="herdr-table-test-") as home:
            code, line, err = run_spawn(home, "--harness", "pi", "--account", "", table=login, entries=owner)
            self.assertEqual((code, line), (invalid, None), err)
        # A matching exact slot and a matching table slot (a fresh 0%): the account check of the row applies in each slot
        # order. A quoted table name is its row too (`login: false`).
        exact, name = "--harness pi --model prov-2/model-q --thinking high", "--model quickhigh"
        request = ("--role", "reviewer", "--harness", "pi", "--model", "prov-2/model-q", "--thinking", "high")
        runs = [(f"reviewer: {exact}; reviewer2: {name}", request, TABLE, {"2": 0}),
                (f"reviewer: {name}; reviewer2: {exact}", request, TABLE, {"2": 0}),
                ('--harness pi --model "quick" --thinking high', ("--harness", "pi"), login, {})]
        for roles, args, table, reading in runs:
            with self.subTest(roles=roles), tempfile.TemporaryDirectory(prefix="herdr-table-test-") as home:
                self.codex_reading(home, reading)
                code, line, err = run_spawn(home, *args, table=table, entries=RoleModelsGuard.owner(None, roles))
                self.assertEqual((code, line), (invalid, None), err)

        # A model list that answers and then fails from a given lookup on (`outage`; None: never). With a working list
        # the exhausted row is refused and the same request with quota starts. A failed lookup at any point of that
        # run never starts the exhausted row: a later failed call never removes a match that is proved.
        def listing(outage):
            calls = []

            def resolve(model, timeout=60):
                calls.append(model)
                if outage is not None and len(calls) >= outage:
                    spawn.fail(f"pi lists no model '{model}'.")
                return model
            return resolve, calls
        request = ("--harness", "pi", "--model", "prov-2/model-q", "--thinking", "high")
        lookups = 0
        for reading, want in (({"2": 0}, invalid), ({"2": 50}, quick)):
            with self.subTest(reading=reading), tempfile.TemporaryDirectory(prefix="herdr-table-test-") as home:
                self.codex_reading(home, reading)
                resolve, calls = listing(None)
                code, line, err = run_spawn(home, *request, entries=owner, pi_models=resolve)
                self.assertEqual((code, launch(line)), (0, want) if isinstance(want, tuple) else (want, None), err)
                lookups = max(lookups, len(calls))
        for outage in range(1, lookups + 1):
            with self.subTest(outage=outage), tempfile.TemporaryDirectory(prefix="herdr-table-test-") as home:
                self.codex_reading(home, {"2": 0})
                code, line, err = run_spawn(home, *request, entries=owner, pi_models=listing(outage)[0])
                self.assertIsNone(line, err)


class ActiveCommand(unittest.TestCase):
    def test_add_keeps_other_text_and_supports_the_next_switch(self):
        def around_accounts(source):
            head, *rows = source.split('"accounts": ')
            return [head, *(row[json.JSONDecoder().raw_decode(row)[1]:] for row in rows)]

        with tempfile.TemporaryDirectory(prefix="herdr-table-test-") as home:
            path = os.path.join(home, "model-table.json")
            data = table_with(lambda t: t["rows"][1].update(accounts={
                "2": {"provider": "openai-codex-2", "model": "openai-codex-2/sample", "keep": 1, "login": False}}))
            data["rows"].append(dict(data["rows"][1], alias="other", also=[]))
            text = json.dumps(data, indent=3).replace("\n", "\r\n")
            write(path, text)
            self.assertEqual(model_table.add_account(path, "codex", "1"), [])
            self.assertEqual(model_table._read_text(path + ".prev"), text)
            model_table.add_account(path, "codex", "2")
            new = model_table._read_text(path)
            self.assertEqual(around_accounts(new), around_accounts(text))
            entry = {"provider": "openai-codex", "model": "openai-codex/sample", "keep": 1}
            for row in json.loads(new)["rows"]:
                if row["family"] == "codex":
                    self.assertEqual(row["accounts"]["1"], entry)
                    self.assertTrue(row["accounts"]["2"].pop("login", True))
                    self.assertEqual(row["accounts"]["2"], {"provider": "openai-codex-2",
                                                            "model": "openai-codex-2/sample", "keep": 1})
            model_table.set_active(path, "codex", "1")
            before = model_table._read_text(path)
            self.assertEqual(model_table.add_account(path, "claude", "3", activate=True), [])
            self.assertEqual(model_table._read_text(path + ".prev"), before)
            updated = model_table.load(path)
            self.assertEqual(updated["active"], {"claude": "3", "codex": "1"})
            self.assertEqual(updated["rows"][0]["accounts"]["3"], {"model": "model-a", "launcher": "claude3"})
            after = model_table._read_text(path)
            model_table.add_account(path, "claude", "3", activate=True)
            self.assertEqual(model_table._read_text(path), after)
            self.assertEqual(model_table._read_text(path + ".prev"), before)

    def test_active_changes_only_its_value_and_keeps_the_file(self):
        with tempfile.TemporaryDirectory(prefix="herdr-table-test-") as home:
            path = os.path.join(home, "herdr-skill", "model-table.json")
            text = json.dumps(TABLE, indent=2)
            write(path, text)
            model_table.set_active(path, "codex", "1")
            with open(path, encoding="utf-8") as f:
                new = f.read()
            with open(path + ".prev", encoding="utf-8") as f:  # the file that the command displaced
                self.assertEqual(f.read(), text)
            data = json.loads(new)
            self.assertEqual(data["active"], dict(TABLE["active"], codex="1"))
            self.assertEqual({k: v for k, v in data.items() if k != "active"}, {k: v for k, v in TABLE.items() if k != "active"})
            start = text.index('"active"')
            self.assertEqual(new[:start], text[:start])
            self.assertEqual(new[new.index('"rows"'):], text[text.index('"rows"'):])
            for family, account in (("codex", "9"), ("antigravity", "one")):
                with self.assertRaises(model_table.TableError):
                    model_table.set_active(path, family, account)
            with open(path, encoding="utf-8") as f:
                self.assertEqual(f.read(), new)
            # A duplicate root key `active` is refused, and the file does not change. CRLF line endings stay.
            twice = text.replace('"active"', '"active": {"codex": "2"},\n  "active"', 1)
            write(path, twice)
            with self.assertRaises(model_table.TableError):
                model_table.set_active(path, "codex", "1")
            with open(path, encoding="utf-8", newline="") as f:
                self.assertEqual(f.read(), twice)
            write(path, text.replace("\n", "\r\n"))
            model_table.set_active(path, "codex", "1")
            with open(path, encoding="utf-8", newline="") as f:
                self.assertEqual(f.read(), new.replace("\n", "\r\n"))


if __name__ == "__main__":
    unittest.main()
