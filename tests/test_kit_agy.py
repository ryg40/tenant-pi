"""The installer script of the component agy in a scratch home; never the real ~/.gemini.

The tests check the files that a run keeps and the files that it must not create. They pin no message text.
"""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "kit_agy.py"
SKILL = ROOT / "packages" / "servr" / "skills" / "artifactr"
HERDR = ROOT / "packages" / "tenantext" / "skills" / "herdr"
DUMMIES = ROOT / "packages" / "tenantext" / "skills" / "coordinator-skills" / "dummies"
OKKNOW = ROOT / "packages" / "okknow" / "skills" / "okknow"
HELIUMPUBLIC = ROOT / "packages" / "heliumpublic" / "skills" / "heliumpublic"
SANDBOX_SKILLS = ("--skill", str(HERDR), "--skill", str(DUMMIES), "--skill", str(OKKNOW), "--skill", str(HELIUMPUBLIC))


def load_kit():
    spec = importlib.util.spec_from_file_location("kit_agy_under_test", SCRIPT)
    kit = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(kit)
    return kit


def tree(folder):
    """Each path below folder, with links listed and not followed."""
    return sorted(str(path.relative_to(folder)) for path in Path(folder).rglob("*"))


class KitAgy(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.home = Path(scratch.name) / "home"
        self.gemini = self.home / ".gemini"
        self.bin = Path(scratch.name) / "bin"
        self.bin.mkdir(parents=True)
        self.home.mkdir()

    def run_kit(self, *args, gemini=None, env=None):
        env = {"HOME": str(self.home), "PATH": str(self.bin), "LANG": "C.UTF-8", **(env or {})}
        return subprocess.run([sys.executable, "-I", str(SCRIPT), *args, "--gemini", str(gemini or self.gemini)],
                              env=env, capture_output=True, text=True, timeout=60, check=False)

    def write_json(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2) + "\n")

    def read_json(self, path):
        return json.loads(path.read_text())

    def test_apply_then_remove_keeps_foreign_data(self):
        config = self.gemini / "config"
        cli = self.gemini / "antigravity-cli"
        self.fake_plugin(version="1.2.0", layout="lib")
        fake_herdr = self.bin / "herdr"
        fake_herdr.write_text("#!/bin/sh\necho installed\n")
        fake_herdr.chmod(0o755)

        hooks = {"herdr": {"PreInvocation": [{"type": "command", "command": "sh herdr-agent-state.sh", "timeout": 5}]}}
        mcp = {"mcpServers": {"other": {"command": "other-server", "args": []}}}
        settings = {"trustedWorkspaces": ["/work/one"],
                    "permissions": {"allow": ["mcp(other/tool)", "command(git status)"]}}
        self.write_json(config / "hooks.json", hooks)
        self.write_json(config / "mcp_config.json", mcp)
        self.write_json(cli / "settings.json", settings)
        (cli / "settings.json").chmod(0o600)
        (cli / "user-data.bin").write_bytes(b"\x00user data\n")
        (config / "rules").mkdir()
        (config / "rules/mine.md").write_text("my rule\n")
        (config / "skills/mine").mkdir(parents=True)
        (config / "skills/mine/SKILL.md").write_text("my skill\n")
        outside = self.home / "elsewhere-skill"
        outside.mkdir()
        (outside / "SKILL.md").write_text("an outside skill\n")
        (config / "skills/elsewhere").symlink_to(outside)
        (self.gemini / "GEMINI.md").write_text("my instructions\n")
        user_files = {path: path.read_bytes() for path in (
            config / "rules/mine.md", config / "skills/mine/SKILL.md", cli / "user-data.bin", self.gemini / "GEMINI.md")}

        runtime = self.home / "run"
        done = self.run_kit("apply", "--skill", str(SKILL), *SANDBOX_SKILLS, "--artifactr",
                            env={"XDG_RUNTIME_DIR": str(runtime)})
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        for name in ("style.md", "tenant-kit.md", "tenant-kit-artifactr.md"):
            self.assertTrue((config / "rules" / name).is_symlink(), name)
        self.assertEqual((config / "skills/artifactr").resolve(), SKILL)
        self.assertLessEqual({"herdr", "tenant-kit", "openviking"}, set(self.read_json(config / "hooks.json")))
        self.assertIn("openviking", self.read_json(config / "mcp_config.json")["mcpServers"])
        allow = self.read_json(cli / "settings.json")["permissions"]["allow"]
        # The documented groups (packages/agy/README.md): the OpenViking rules and the sandbox rules of the skills.
        kit = load_kit()
        scripts = lambda folder, names: {"command(python3 " + str(folder / name) + ")" for name in names}
        expected = ({"mcp(openviking/find)", "mcp(openviking/search)", "mcp(openviking/read)",
                     "read_file(" + str(self.home / ".config/herdr-skill") + ")",
                     "write_file(" + str(self.home / ".local/state/herdr-skill") + ")",
                     "write_file(" + str(runtime / "herdr-core") + ")",
                     "read_file(" + str(self.home / ".config/dummies-skill") + ")",
                     "command(okknow read)", "command(okknow ls)", "command(okknow search)",
                     *kit.HELIUMPUBLIC_RULES}
                    | scripts(config / "skills/herdr/scripts", kit.HERDR_SCRIPTS)
                    | scripts(HERDR / "scripts", kit.HERDR_SCRIPTS)
                    | scripts(config / "skills/dummies/scripts", kit.DUMMIES_COMMANDS)
                    | scripts(DUMMIES / "scripts", kit.DUMMIES_COMMANDS))
        before = settings["permissions"]["allow"]
        self.assertEqual(allow[:len(before)], before)
        added = allow[len(before):]
        self.assertEqual(set(added), expected)
        self.assertEqual(len(added), len(set(added)))

        done = self.run_kit("remove", env={"XDG_RUNTIME_DIR": str(runtime)})
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.read_json(config / "hooks.json"), hooks)
        self.assertEqual(self.read_json(config / "mcp_config.json"), mcp)
        self.assertEqual(self.read_json(cli / "settings.json"), settings)
        self.assertEqual((cli / "settings.json").stat().st_mode & 0o777, 0o600)
        for path, content in user_files.items():
            self.assertEqual(path.read_bytes(), content, path)
        self.assertEqual(os.readlink(config / "skills/elsewhere"), str(outside))
        for link in ("rules/style.md", "rules/tenant-kit.md", "rules/tenant-kit-artifactr.md", "skills/artifactr",
                     "skills/handoff_coordinator", "skills/spawn_agent", "skills/free-review"):
            self.assertFalse((config / link).is_symlink(), link)
        # The record is the kit's: remove leaves it with no rule.
        self.assertEqual(self.read_json(config / "tenant-kit-allow-rules.json")["rules"], [])

    def test_apply_without_agy_config_creates_nothing(self):
        self.gemini.mkdir()
        before = tree(self.home)
        done = self.run_kit("apply", "--skill", str(SKILL), "--artifactr")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(tree(self.home), before)

    def test_apply_without_plugin_writes_no_openviking_part(self):
        config = self.gemini / "config"
        config.mkdir(parents=True)
        done = self.run_kit("apply", "--skill", str(SKILL))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(set(self.read_json(config / "hooks.json")), {"tenant-kit"})
        self.assertFalse((config / "mcp_config.json").exists())
        # settings.json gets the status line of the kit and no allow rule.
        self.assertNotIn("permissions", self.read_json(self.gemini / "antigravity-cli/settings.json"))

    def test_the_off_file_of_plain_survives_an_update_and_keeps_agy_selected(self):
        """scripts/kit_inventory.py reads the state; the installer clears the selection of an item that is not active."""
        rules = self.gemini / "config/rules"
        rules.mkdir(parents=True)
        profile = self.home / ".pi/profiles/demo"
        self.write_json(profile / "settings.json", {})
        off = (ROOT / "packages/agy/skills/plain/style-off.md").read_bytes()

        def apply():
            done = self.run_kit("apply")
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

        def state():
            done = subprocess.run([sys.executable, str(ROOT / "scripts/kit_inventory.py"), "--kit", str(ROOT), "--profile",
                                   str(profile), "--json"], capture_output=True, text=True, timeout=60, check=False,
                                  env={"HOME": str(self.home), "PATH": str(self.bin), "PYTHONDONTWRITEBYTECODE": "1"})
            self.assertEqual(done.returncode, 0, done.stderr)
            return next((item["installed"], item["active"]) for item in json.loads(done.stdout)["items"]
                        if item["name"] == "agy")
        apply()
        self.assertEqual(state(), (True, True))
        (rules / "style.md").unlink()
        (rules / "style.md").write_bytes(off)
        apply()
        self.assertEqual((rules / "style.md").read_bytes(), off)
        self.assertEqual(state(), (True, True))
        # Another file of the user in that place is still a missing link, and so is the off file in another place.
        (rules / "style.md").write_bytes(off + b"mine\n")
        self.assertEqual(state(), ("partial", False))
        (rules / "style.md").write_bytes(off)
        (rules / "tenant-kit.md").unlink()
        (rules / "tenant-kit.md").write_bytes(off)
        self.assertEqual(state(), ("partial", False))

    def test_foreign_entries_with_kit_names_survive(self):
        config = self.gemini / "config"
        self.fake_plugin(version="1.0.0", layout="lib")
        (config / "rules").mkdir(parents=True)
        (config / "rules/style.md").write_text("my own style\n")
        second = self.home / "mylink"
        second.symlink_to(ROOT / "packages/agy/rules/tenant-kit.md")
        (config / "rules/tenant-kit.md").symlink_to(second)
        (config / "mcp_config.json").write_text('{"mcpServers":["keep-me"],"other":1}')
        files = (config / "rules/style.md", config / "mcp_config.json")
        before = {path: path.read_bytes() for path in files}

        done = self.run_kit("apply")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        for path, content in before.items():
            self.assertEqual(path.read_bytes(), content, path)
        self.assertEqual(os.readlink(config / "rules/tenant-kit.md"), str(second))

        foreign = ('{"tenant-kit":{"PreToolUse":[{"matcher":"run_command",'
                   '"hooks":[{"type":"command","command":"my-own-hook"}]}]}}')
        (config / "hooks.json").write_text(foreign)
        done = self.run_kit("remove")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual((config / "hooks.json").read_text(), foreign)
        for path, content in before.items():
            self.assertEqual(path.read_bytes(), content, path)
        self.assertEqual(os.readlink(config / "rules/tenant-kit.md"), str(second))

    def test_apply_writes_nothing_into_a_linked_or_invalid_hooks_file(self):
        target = self.home / "real-hooks.json"
        target.write_text('{"mine": 1}')
        linked = self.home / "linked"
        (linked / "config").mkdir(parents=True)
        (linked / "config/hooks.json").symlink_to(target)
        invalid = self.home / "invalid"
        (invalid / "config").mkdir(parents=True)
        (invalid / "config/hooks.json").write_text('{"mine": ')

        for gemini in (linked, invalid):
            done = self.run_kit("apply", gemini=gemini)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(os.readlink(linked / "config/hooks.json"), str(target))
        self.assertEqual(target.read_text(), '{"mine": 1}')
        self.assertEqual((invalid / "config/hooks.json").read_text(), '{"mine": ')

    def test_apply_without_herdr_removes_the_herdr_rules_of_an_earlier_run(self):
        (self.gemini / "config").mkdir(parents=True)
        settings = self.gemini / "antigravity-cli/settings.json"
        mine = "command(python3 /opt/mine/scripts/panes.py)"
        self.write_json(settings, {"permissions": {"allow": [mine]}})
        done = self.run_kit("apply", *SANDBOX_SKILLS)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("command(python3 " + str(HERDR / "scripts/init.py") + ")",
                      self.read_json(settings)["permissions"]["allow"])

        done = self.run_kit("apply", "--skill", str(OKKNOW))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        allow = self.read_json(settings)["permissions"]["allow"]
        self.assertEqual(allow[0], mine)
        self.assertIn("command(okknow read)", allow)
        herdr_paths = (str(HERDR), str(self.gemini / "config/skills/herdr"), "herdr-skill", "dummies")
        self.assertFalse([rule for rule in allow[1:] if any(part in rule for part in herdr_paths)], allow)

    def test_a_path_with_a_space_or_a_bracket_gives_no_rule(self):
        (self.gemini / "config").mkdir(parents=True)
        spaced = self.home / "my config"
        bracket = self.home / "state(x)"
        refused = (spaced / "herdr-skill", spaced / "dummies-skill", bracket / "herdr-skill")
        env = {"XDG_CONFIG_HOME": str(spaced), "XDG_STATE_HOME": str(bracket)}
        done = self.run_kit("apply", *SANDBOX_SKILLS, env=env)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        allow = self.read_json(self.gemini / "antigravity-cli/settings.json")["permissions"]["allow"]
        self.assertFalse([rule for rule in allow if str(spaced) in rule or str(bracket) in rule], allow)
        self.assertIn("command(okknow search)", allow)
        # No XDG_RUNTIME_DIR: no mount rule for a runtime folder.
        self.assertFalse([rule for rule in allow if rule.startswith("write_file(")], allow)
        skipped = [line for line in done.stdout.splitlines() if line.startswith("skipped:")]
        for path in refused:
            self.assertTrue([line for line in skipped if str(path) in line], (path, done.stdout))

        quoted = self.home / "it's"
        done = self.run_kit("apply", *SANDBOX_SKILLS, env={"XDG_CONFIG_HOME": str(quoted)})
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        allow = self.read_json(self.gemini / "antigravity-cli/settings.json")["permissions"]["allow"]
        self.assertFalse([rule for rule in allow if str(quoted) in rule], allow)
        self.assertTrue([line for line in done.stdout.splitlines()
                         if line.startswith("skipped:") and str(quoted / "herdr-skill") in line], done.stdout)

    def test_a_skill_folder_of_the_user_gets_no_link_path_rule(self):
        config = self.gemini / "config"
        mine = config / "skills/herdr"
        (mine / "scripts").mkdir(parents=True)
        (mine / "scripts/panes.py").write_text("print('my own script')\n")
        before = {path: path.read_bytes() for path in mine.rglob("*") if path.is_file()}
        done = self.run_kit("apply", *SANDBOX_SKILLS)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertFalse(mine.is_symlink())
        self.assertEqual({path: path.read_bytes() for path in mine.rglob("*") if path.is_file()}, before)
        allow = self.read_json(self.gemini / "antigravity-cli/settings.json")["permissions"]["allow"]
        self.assertFalse([rule for rule in allow if rule.startswith("command(python3 " + str(mine) + "/")], allow)
        self.assertIn("command(python3 " + str(HERDR / "scripts/panes.py") + ")", allow)
        self.assertIn("command(python3 " + str(config / "skills/dummies/scripts/page.py") + ")", allow)

    def test_the_dummies_state_check_has_a_rule_and_a_change_of_the_state_has_none(self):
        (self.gemini / "config").mkdir(parents=True)
        done = self.run_kit("apply", "--skill", str(DUMMIES))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        allow = self.read_json(self.gemini / "antigravity-cli/settings.json")["permissions"]["allow"]
        # The command rules that name state.py are exactly the two status rules: any other rule with state.py, for
        # example state.py --harness, is a word prefix of a command that changes the state file.
        words = [shlex.split(rule[len("command("):-1]) for rule in allow if rule.startswith("command(")]
        state = sorted(command for command in words if len(command) > 1 and Path(command[1]).name == "state.py")
        expected = sorted(["python3", str(folder / "state.py"), "status"]
                          for folder in (self.gemini / "config/skills/dummies/scripts", DUMMIES / "scripts"))
        self.assertEqual(state, expected)

    def rendered_walkr_copies(self, names):
        """The copies that the Walkr setup renders into ~/.agents/skills/<name> of the scratch home."""
        for name in names:
            copy = self.home / ".agents/skills" / name
            copy.mkdir(parents=True)
            (copy / "SKILL.md").write_text("a rendered skill\n")

    def test_the_walkr_links_go_to_the_rendered_copies(self):
        kit = load_kit()
        skills = self.gemini / "config/skills"
        (self.gemini / "config").mkdir(parents=True)
        # The third copy is absent: it gets no link, and the run does not fail.
        self.rendered_walkr_copies(kit.WALKR_SKILLS[:2])
        done = self.run_kit("apply", "--walkr")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        for name in kit.WALKR_SKILLS[:2]:
            self.assertEqual(os.readlink(skills / name), str(self.home / ".agents/skills" / name))
        self.assertFalse(os.path.lexists(skills / kit.WALKR_SKILLS[2]))
        done = self.run_kit("remove")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(tree(skills), [])
        self.assertEqual(tree(self.home / ".agents/skills"),
                         sorted(path for name in kit.WALKR_SKILLS[:2] for path in (name, name + "/SKILL.md")))

    def test_planning_links_keep_their_owner(self):
        names = ("walkr-wayfinder", "walkr-grill-me")
        self.rendered_walkr_copies(names)
        skills = self.gemini / "config/skills"
        skills.mkdir(parents=True)
        for name in names:
            (skills / name).symlink_to(self.home / ".agents/skills" / name)
        original = [(skills / name).lstat().st_ino for name in names]
        for args in (("apply", "--walkr"), ("apply",), ("remove",)):
            done = self.run_kit(*args)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual([(skills / name).lstat().st_ino for name in names], original)
        for name in names:
            (skills / name).unlink()
        done = self.run_kit("apply", "--walkr")
        self.assertEqual(done.returncode, 0, done.stderr)
        for name in names:
            copy = self.home / ".agents/skills" / name
            self.assertEqual(os.readlink(skills / name), str(copy))
            (copy / "SKILL.md").unlink()
            copy.rmdir()
        done = self.run_kit("remove")
        self.assertEqual(done.returncode, 0, done.stderr)
        for name in names:
            self.assertFalse(os.path.lexists(skills / name))
            self.assertFalse(os.path.lexists(load_kit().planning_link_record(skills / name)))

    def test_orphaned_planning_records_do_not_block_reinstall(self):
        names = ("walkr-wayfinder", "walkr-grill-me")
        self.rendered_walkr_copies(names)
        skills = self.gemini / "config/skills"
        skills.mkdir(parents=True)
        missing, replaced = (skills / name for name in names)
        def run(*args):
            done = self.run_kit(*args)
            self.assertEqual(done.returncode, 0, done.stderr)
            return done.stdout

        run("apply", "--walkr")
        for name in names:
            (skills / name).unlink()
        replaced.symlink_to(self.home / ".agents/skills" / replaced.name)
        original = replaced.lstat()
        records = [load_kit().planning_link_record(skills / name) for name in names]
        plan = run("plan", "--walkr")
        for record in records:
            self.assertIn("unlink: " + str(record), plan)
            self.assertTrue(record.is_symlink())
        self.assertFalse(os.path.lexists(missing))
        run("remove")
        for record in records:
            self.assertFalse(os.path.lexists(record))
        run("apply", "--walkr")
        self.assertTrue(os.path.samestat(missing.lstat(), records[0].lstat()))
        self.assertTrue(os.path.samestat(original, replaced.lstat()))
        self.assertFalse(os.path.lexists(records[1]))

    def test_a_walkr_place_of_another_owner_stays_on_apply_and_remove(self):
        kit = load_kit()
        walkr, compare, feedback = "walkr", "walkr-compare", "walkr-feedback"
        skills = self.gemini / "config/skills"
        self.rendered_walkr_copies(kit.WALKR_SKILLS)
        (skills / walkr).mkdir(parents=True)
        (skills / walkr / "SKILL.md").write_text("my own skill\n")
        other = self.home / "my-compare"
        other.mkdir()
        (other / "SKILL.md").write_text("another owner\n")
        (skills / compare).symlink_to(other)
        # A link to the rendered copy of another Walkr name is not the kit's link either.
        (skills / feedback).symlink_to(self.home / ".agents/skills" / walkr)
        for args in (("apply", "--walkr"), ("apply",), ("remove",)):
            done = self.run_kit(*args)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertFalse((skills / walkr).is_symlink(), args)
            self.assertEqual((skills / walkr / "SKILL.md").read_text(), "my own skill\n", args)
            self.assertEqual(os.readlink(skills / compare), str(other), args)
            self.assertEqual(os.readlink(skills / feedback), str(self.home / ".agents/skills" / walkr), args)

    def test_an_allow_entry_that_is_not_a_string_stays_in_place(self):
        (self.gemini / "config").mkdir(parents=True)
        settings = self.gemini / "antigravity-cli/settings.json"
        allow = ["command(git status)", {"rule": "mine"}, ["a", "list"], "mcp(other/tool)"]
        self.write_json(settings, {"permissions": {"allow": allow}})
        done = self.run_kit("apply", "--skill", str(OKKNOW))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.read_json(settings)["permissions"]["allow"][:len(allow)], allow)
        done = self.run_kit("remove")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.read_json(settings)["permissions"]["allow"], allow)

    def write_plugin_dir(self, root, layout="lib", omit=(), proxy=True):
        if proxy:
            (root / "servers").mkdir(parents=True, exist_ok=True)
            (root / "servers/mcp-proxy.mjs").write_text("// fake proxy\n")
        if layout:
            folder = root / layout
            folder.mkdir(parents=True, exist_ok=True)
            for name in load_kit().REQUIRED_PLUGIN_MODULES:
                if name not in omit:
                    (folder / name).write_text("export {};\n")
        return root

    def fake_plugin(self, version="1.0.0", layout="lib", omit=(), proxy=True):
        plugin = self.home / ".claude/plugins/cache/openviking/openviking-memory" / version
        return self.write_plugin_dir(plugin, layout=layout, omit=omit, proxy=proxy)

    def write_marketplace(self, market_dir, plugin_rel, source_type="directory"):
        source = ({"source": "directory", "path": str(market_dir)}
                  if source_type == "directory"
                  else {"source": source_type, "repo": "example/openviking"})
        self.write_json(self.home / ".claude/plugins/known_marketplaces.json", {
            "openviking": {"source": source, "installLocation": str(market_dir)},
        })
        self.write_json(market_dir / ".claude-plugin/marketplace.json", {
            "name": "openviking",
            "plugins": [{"name": "openviking-memory", "source": plugin_rel}],
        })

    def test_openviking_rejects_incomplete_cache_and_warns(self):
        config = self.gemini / "config"
        config.mkdir(parents=True)
        # Incomplete 0.4.5 cache: has servers/mcp-proxy.mjs, lacks agent-hook-runtime.mjs and input-filters.mjs.
        self.fake_plugin(version="0.4.5", layout="scripts/shared",
                         omit=("agent-hook-runtime.mjs", "input-filters.mjs"))
        done = self.run_kit("apply", env={"AGY_OV_PLUGIN_ROOT": ""})
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(set(self.read_json(config / "hooks.json")), {"tenant-kit"})
        self.assertFalse((config / "mcp_config.json").exists())
        self.assertNotIn("permissions", self.read_json(self.gemini / "antigravity-cli/settings.json"))
        warnings = [line for line in done.stdout.splitlines() if line.startswith("warning: openviking:")]
        self.assertEqual(len(warnings), 1, done.stdout)
        self.assertIn("0.4.5", warnings[0])
        self.assertIn("agent-hook-runtime.mjs", warnings[0])
        self.assertIn("input-filters.mjs", warnings[0])

    def test_openviking_discovers_marketplace_lib_and_legacy_shared_in_priority_order(self):
        config = self.gemini / "config"
        config.mkdir(parents=True)
        # Broken 0.4.5 cache + valid legacy 0.9.0 cache (scripts/shared/) + broken newer 1.0.10 cache (lib/).
        self.fake_plugin(version="0.4.5", layout="scripts/shared",
                         omit=("agent-hook-runtime.mjs", "input-filters.mjs"))
        cache090 = self.fake_plugin(version="0.9.0", layout="scripts/shared")
        self.fake_plugin(version="1.0.10", layout="lib", omit=("input-filters.mjs",))
        market_dir = self.home / "ov-examples"
        market_plugin = self.write_plugin_dir(market_dir / "agent-hook-plugin", layout="lib")
        self.write_marketplace(market_dir, "./agent-hook-plugin")
        override = self.write_plugin_dir(self.home / "ov-override", layout="lib")

        # 1. AGY_OV_PLUGIN_ROOT wins when valid.
        done = self.run_kit("apply", env={"AGY_OV_PLUGIN_ROOT": str(override)})
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.read_json(config / "mcp_config.json")["mcpServers"]["openviking"]["args"],
                         [str(override / "servers/mcp-proxy.mjs")])

        # 2. Without override, directory marketplace wins over cache (and skips broken 0.4.5 / 1.0.10).
        done = self.run_kit("apply", env={"AGY_OV_PLUGIN_ROOT": ""})
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.read_json(config / "mcp_config.json")["mcpServers"]["openviking"]["args"],
                         [str(market_plugin / "servers/mcp-proxy.mjs")])
        self.assertIn("openviking", self.read_json(config / "hooks.json"))

        # 3. Incomplete marketplace falls back to newest complete cache (0.9.0 scripts/shared/).
        (market_plugin / "lib/agent-hook-runtime.mjs").unlink()
        done = self.run_kit("apply", env={"AGY_OV_PLUGIN_ROOT": ""})
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.read_json(config / "mcp_config.json")["mcpServers"]["openviking"]["args"],
                         [str(cache090 / "servers/mcp-proxy.mjs")])

        # 4. A newer cache without the MCP proxy is skipped; one without the optional pending queue is complete.
        self.fake_plugin(version="1.1.0", layout="lib", proxy=False)
        no_queue = self.fake_plugin(version="1.0.0", layout="lib")
        self.assertFalse((no_queue / "lib/pending-queue.mjs").exists())
        done = self.run_kit("apply", env={"AGY_OV_PLUGIN_ROOT": ""})
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.read_json(config / "mcp_config.json")["mcpServers"]["openviking"]["args"],
                         [str(no_queue / "servers/mcp-proxy.mjs")])

        # 5. Incomplete AGY_OV_PLUGIN_ROOT does not fall back to cache and removes kit-owned OpenViking parts.
        bad_override = self.write_plugin_dir(self.home / "ov-bad", layout="lib", omit=("input-filters.mjs",))
        done = self.run_kit("apply", env={"AGY_OV_PLUGIN_ROOT": str(bad_override)})
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn("openviking", self.read_json(config / "hooks.json"))
        self.assertNotIn("openviking", self.read_json(config / "mcp_config.json")["mcpServers"])
        self.assertTrue([line for line in done.stdout.splitlines()
                         if line.startswith("warning: openviking:") and "input-filters.mjs" in line], done.stdout)

    def test_a_rule_of_the_user_equal_to_a_kit_rule_stays(self):
        (self.gemini / "config").mkdir(parents=True)
        self.fake_plugin()
        settings = self.gemini / "antigravity-cli/settings.json"
        mine = ["command(git status)", "command(okknow ls)", "mcp(openviking/read)"]
        self.write_json(settings, {"permissions": {"allow": mine}})
        for args in (("apply", "--skill", str(OKKNOW)), ("apply",), ("remove",)):
            done = self.run_kit(*args, env={"AGY_OV_PLUGIN_ROOT": ""})
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertEqual(self.read_json(settings)["permissions"]["allow"][:len(mine)], mine, args)
        self.assertEqual(self.read_json(settings)["permissions"]["allow"], mine)

    def test_remove_without_a_record_deletes_no_rule(self):
        # An install of an older kit: kit rules in permissions.allow and no record file.
        (self.gemini / "config").mkdir(parents=True)
        settings = self.gemini / "antigravity-cli/settings.json"
        older = ["mcp(openviking/find)", "mcp(openviking/search)", "mcp(openviking/read)", "command(okknow read)",
                 "command(python3 " + str(HERDR / "scripts/panes.py") + ")"]
        self.write_json(settings, {"permissions": {"allow": older}})
        done = self.run_kit("remove")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.read_json(settings)["permissions"]["allow"], older)

    def test_an_invalid_record_adds_no_rule(self):
        config = self.gemini / "config"
        config.mkdir(parents=True)
        self.fake_plugin()
        settings = self.gemini / "antigravity-cli/settings.json"
        record = config / "tenant-kit-allow-rules.json"
        self.write_json(settings, {"permissions": {"allow": ["command(git status)"]}})
        for text in ('{"version": 1, "rules": [', '{"version": true, "rules": []}'):
            record.write_text(text)
            before = record.read_bytes()
            done = self.run_kit("apply", *SANDBOX_SKILLS, env={"AGY_OV_PLUGIN_ROOT": ""})
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertEqual(record.read_bytes(), before)
            self.assertEqual(self.read_json(settings)["permissions"], {"allow": ["command(git status)"]})

    def statusline_of(self, settings):
        return self.read_json(settings).get("statusLine")

    def statusline_record(self):
        return self.read_json(self.gemini / "config/tenant-kit-statusline.json")

    def test_apply_sets_the_kit_statusline_and_remove_deletes_it(self):
        (self.gemini / "config").mkdir(parents=True)
        settings = self.gemini / "antigravity-cli/settings.json"
        self.write_json(settings, {"permissions": {"allow": ["command(git status)"]}, "other": 1})
        done = self.run_kit("apply", "--skill", str(OKKNOW))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        value = self.statusline_of(settings)
        # The documented value (packages/agy/README.md), field by field.
        script = ROOT / "packages/agy/scripts/statusline-ops-footer.mjs"
        self.assertEqual(set(value), {"type", "command", "enabled", "padding", "stack_with_default"})
        self.assertEqual(value["type"], "command")
        self.assertEqual(shlex.split(value["command"]), ["node", "--no-warnings", str(script)])
        self.assertIs(value["enabled"], True)
        self.assertEqual(value["padding"], 0)
        self.assertIs(value["stack_with_default"], False)
        self.assertIn("command(okknow read)", self.read_json(settings)["permissions"]["allow"])
        # The allow rules and the status line are one write: one backup.
        self.assertEqual(len(list(settings.parent.glob("settings.json.bak-*"))), 1)
        record = self.gemini / "config/tenant-kit-statusline.json"
        self.assertEqual(self.statusline_record(), {"version": 1, "statusLine": value})
        self.assertEqual(record.stat().st_mode & 0o777, 0o600)
        self.assertFalse(list(record.parent.glob("tenant-kit-statusline.json.bak-*")))

        # The installed command runs: one plain or full footer, exit 0, in a scratch environment.
        scratch_env = {"HOME": str(self.home), "PATH": os.environ.get("PATH", ""), "PI_FOOTER_NO_REFRESH": "1",
                       "NO_COLOR": "1", "XDG_CACHE_HOME": str(self.home / "cache"), "PI_FOOTER_WIDTH": "100"}
        ran = subprocess.run(shlex.split(value["command"]), input=json.dumps({"cwd": str(self.home)}), env=scratch_env,
                             capture_output=True, text=True, timeout=60, check=False)
        self.assertEqual(ran.returncode, 0, ran.stdout + ran.stderr)
        self.assertTrue(ran.stdout.strip(), ran.stderr)

        done = self.run_kit("remove")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.read_json(settings), {"permissions": {"allow": ["command(git status)"]}, "other": 1})
        self.assertEqual(self.statusline_record(), {"version": 1, "statusLine": None})

    def test_apply_updates_a_recorded_statusline_of_a_moved_clone(self):
        (self.gemini / "config").mkdir(parents=True)
        settings = self.gemini / "antigravity-cli/settings.json"
        old = {"type": "command", "command": "node --no-warnings '/old/place/packages/agy/scripts/statusline-ops-footer.mjs'",
               "enabled": True, "padding": 0, "stack_with_default": False}
        self.write_json(settings, {"statusLine": old})
        self.write_json(self.gemini / "config/tenant-kit-statusline.json", {"version": 1, "statusLine": old})
        done = self.run_kit("apply")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        value = self.statusline_of(settings)
        self.assertEqual(shlex.split(value["command"])[2], str(ROOT / "packages/agy/scripts/statusline-ops-footer.mjs"))
        self.assertEqual(self.statusline_record()["statusLine"], value)

    def test_a_statusline_of_the_user_stays_on_apply_and_remove(self):
        (self.gemini / "config").mkdir(parents=True)
        settings = self.gemini / "antigravity-cli/settings.json"
        record = self.gemini / "config/tenant-kit-statusline.json"
        command = "node --no-warnings '" + str(ROOT / "packages/agy/scripts/statusline-ops-footer.mjs") + "'"
        kit_value = {"type": "command", "command": command, "enabled": True, "padding": 0, "stack_with_default": False}
        mine = [
            # No record: the same command is the user's.
            ({"type": "command", "command": "node /opt/mine/statusline.mjs"}, None),
            ({"type": "command", "command": "node '/second/clone/packages/agy/scripts/statusline-ops-footer.mjs'"},
             None),
            (dict(kit_value), None),
            # A record: the user turned the kit value off, or added a key.
            ({**kit_value, "enabled": False}, kit_value),
            ({**kit_value, "mine": 1}, kit_value),
            # false is not 0 in JSON, although False == 0 in Python.
            ({**kit_value, "padding": False}, kit_value),
            ("a string", kit_value),
        ]
        for value, recorded in mine:
            self.write_json(settings, {"statusLine": value, "permissions": {"allow": []}})
            if recorded is None:
                record.unlink(missing_ok=True)
            else:
                self.write_json(record, {"version": 1, "statusLine": recorded})
            done = self.run_kit("apply", "--skill", str(OKKNOW))
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertEqual(self.statusline_of(settings), value)
            self.assertTrue([line for line in done.stdout.splitlines()
                             if line.startswith("skipped:") and "statusLine" in line], done.stdout)
            # A statusLine of the user does not block the allow rules.
            self.assertIn("command(okknow ls)", self.read_json(settings)["permissions"]["allow"])
            done = self.run_kit("remove")
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertEqual(self.read_json(settings), {"statusLine": value, "permissions": {"allow": []}})

    def test_an_invalid_statusline_record_touches_no_statusline(self):
        (self.gemini / "config").mkdir(parents=True)
        settings = self.gemini / "antigravity-cli/settings.json"
        record = self.gemini / "config/tenant-kit-statusline.json"
        target = self.home / "elsewhere.json"
        target.write_text('{"version": 1, "statusLine": null}')
        command = "node --no-warnings '" + str(ROOT / "packages/agy/scripts/statusline-ops-footer.mjs") + "'"
        kit_value = {"type": "command", "command": command, "enabled": True, "padding": 0, "stack_with_default": False}
        version_true = json.dumps({"version": True, "statusLine": kit_value})
        for make in (lambda: record.write_text('{"version": 1, '), lambda: record.symlink_to(target),
                     lambda: record.write_text(version_true)):
            record.unlink(missing_ok=True)
            make()
            self.write_json(settings, {"permissions": {"allow": []}})
            done = self.run_kit("apply", "--skill", str(OKKNOW))
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertNotIn("statusLine", self.read_json(settings))
            self.assertIn("command(okknow ls)", self.read_json(settings)["permissions"]["allow"])
        self.assertEqual(record.read_text(), version_true)
        self.assertEqual(target.read_text(), '{"version": 1, "statusLine": null}')

    def test_malformed_permissions_skip_the_whole_settings_file(self):
        config = self.gemini / "config"
        config.mkdir(parents=True)
        settings = self.gemini / "antigravity-cli/settings.json"
        allow_record = config / "tenant-kit-allow-rules.json"
        cases = [({"permissions": ["a list"]}, None), ({"permissions": {"allow": "a string"}}, None),
                 ({"permissions": {"allow": {}}}, '{"version": 1, "rules": [')]
        for data, record_text in cases:
            self.write_json(settings, data)
            if record_text is None:
                allow_record.unlink(missing_ok=True)
            else:
                allow_record.write_text(record_text)
            before = settings.read_bytes()
            # No wanted rule (no skill, no plugin), and then apply with rules and remove.
            for args in (("apply",), ("apply", "--skill", str(OKKNOW)), ("remove",)):
                done = self.run_kit(*args, env={"AGY_OV_PLUGIN_ROOT": ""})
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertEqual(settings.read_bytes(), before, (data, args))
                self.assertTrue([line for line in done.stdout.splitlines()
                                 if line.startswith("skipped:") and "permissions" in line], done.stdout)
            self.assertFalse((config / "tenant-kit-statusline.json").exists())
            self.assertFalse(list(settings.parent.glob("settings.json.bak-*")))

    def test_each_pane_script_of_the_herdr_skill_has_a_rule(self):
        # A command-line script: a name without a leading _ and a line `if __name__ == "__main__"`.
        kit = load_kit()
        scripts = {path.name for path in (HERDR / "scripts").glob("*.py") if not path.name.startswith("_")
                   and re.search(r'^if __name__ == "__main__"', path.read_text(), re.M)}
        self.assertEqual(scripts - set(kit.HERDR_SCRIPTS) - set(kit.HERDR_NOT_PANE), set())

    def test_two_backups_in_the_same_second_both_stay(self):
        kit = load_kit()
        hooks = self.gemini / "config/hooks.json"
        hooks.parent.mkdir(parents=True)
        original = b'{"mine":{"x":1}}'
        hooks.write_bytes(original)
        env = {"HOME": str(self.home), "PATH": str(self.bin), "AGY_OV_PLUGIN_ROOT": ""}
        with mock.patch.dict(os.environ, env), mock.patch.object(kit, "utc_stamp", return_value="20260101T000000Z"), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(kit.main(["apply", "--gemini", str(self.gemini)]), 0)
            self.assertEqual(kit.main(["remove", "--gemini", str(self.gemini)]), 0)
        backups = sorted(hooks.parent.glob("hooks.json.bak-*"))
        self.assertIn(original, [backup.read_bytes() for backup in backups])

    # The module mcp-codemode: the agy rules of the server codemode.
    OPEN_RULES = ("mcp(codemode/codemode)", "mcp(codemode/*)", "mcp(*/codemode)", "mcp(*/*)", "mcp(*)")

    def codemode_profile(self):
        profile = self.home / ".pi/profiles/main"
        self.write_json(profile / "mcp.json", {"mcpServers": {}})
        (self.gemini / "config").mkdir(parents=True, exist_ok=True)
        return profile

    def test_codemode_gets_the_rule_of_codemode_read_and_no_rule_of_codemode(self):
        cli = self.gemini / "antigravity-cli"
        self.write_json(cli / "settings.json", {"permissions": {"allow": ["command(git status)"]}})
        done = self.run_kit("apply", "--mcp-codemode", str(self.codemode_profile()))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("codemode", self.read_json(self.gemini / "config/mcp_config.json")["mcpServers"])
        allow = self.read_json(cli / "settings.json")["permissions"]["allow"]
        self.assertIn("mcp(codemode/codemode_read)", allow)
        others = [rule for rule in allow if rule.startswith("mcp(codemode/") and rule != "mcp(codemode/codemode_read)"]
        self.assertFalse(others, allow)

    def test_the_check_reports_a_rule_that_lets_codemode_run_with_no_question(self):
        profile = self.codemode_profile()
        settings = self.gemini / "antigravity-cli/settings.json"
        for rule in self.OPEN_RULES:
            with self.subTest(rule=rule):
                self.write_json(settings, {"permissions": {"allow": ["command(git status)", rule]}})
                for action in ("plan", "apply"):
                    done = self.run_kit(action, "--mcp-codemode", str(profile))
                    self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                    self.assertTrue([line for line in done.stdout.splitlines()
                                     if line.startswith("warning:") and rule in line], (action, done.stdout))
                self.assertIn(rule, self.read_json(settings)["permissions"]["allow"])
        # A rule of another tool is no finding.
        self.write_json(settings, {"permissions": {"allow": ["mcp(codemode/codemode_read)", "mcp(other/*)"]}})
        done = self.run_kit("plan", "--mcp-codemode", str(profile))
        self.assertFalse([line for line in done.stdout.splitlines() if line.startswith("warning:")], done.stdout)

    def test_a_codemode_entry_of_the_owner_stays_on_apply_and_remove(self):
        config = self.gemini / "config"
        profile = self.codemode_profile()
        # The shape of the kit entry, from another folder; no record names it.
        own = {"command": "node", "args": ["/owner/other/packages/agy-codemode/server.mjs",
                                           "--list", "/owner/list.json", "--mcp", "/owner/mcp.json"]}
        self.write_json(config / "mcp_config.json", {"mcpServers": {"codemode": own}})
        before = (config / "mcp_config.json").read_bytes()
        done = self.run_kit("apply", "--mcp-codemode", str(profile))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual((config / "mcp_config.json").read_bytes(), before)
        settings = self.gemini / "antigravity-cli/settings.json"
        allow = self.read_json(settings).get("permissions", {}).get("allow", []) if settings.exists() else []
        self.assertNotIn("mcp(codemode/codemode_read)", allow)
        done = self.run_kit("remove")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual((config / "mcp_config.json").read_bytes(), before)

    def test_remove_keeps_the_list_file_of_the_owner(self):
        profile = self.codemode_profile()
        listed = self.gemini / "config/tenant-kit-codemode.json"
        own = b'{"version": 1, "servers": ["ha"], "readOnly": {"ha": ["GetLiveContext"]}}\n'
        listed.write_bytes(own)
        done = self.run_kit("apply", "--mcp-codemode", str(profile))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(listed.read_bytes(), own)
        done = self.run_kit("remove")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(listed.read_bytes(), own)
        self.assertNotIn("mcp(codemode/codemode_read)", self.read_json(self.gemini / "antigravity-cli/settings.json")
                         .get("permissions", {}).get("allow", []))

    def test_codemode_writes_nothing_through_a_link_out_of_the_gemini_folder(self):
        profile = self.codemode_profile()
        outside = self.home / "outside"
        self.write_json(outside / "config/mcp_config.json", {"mcpServers": {}})
        # The config folder is a link out of the --gemini folder; in the other folder, the list file is one.
        linked_config = self.home / "linked-config"
        linked_config.mkdir()
        (linked_config / "config").symlink_to(outside / "config")
        linked_list = self.home / "linked-list"
        (linked_list / "config").mkdir(parents=True)
        (linked_list / "config/tenant-kit-codemode.json").symlink_to(outside / "list.json")
        before = {path: path.read_bytes() for path in outside.rglob("*") if path.is_file()}
        for gemini in (linked_config, linked_list):
            for args in (("apply", "--mcp-codemode", str(profile)), ("remove",)):
                done = self.run_kit(*args, gemini=gemini)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(tree(outside), ["config", "config/mcp_config.json"])
        self.assertEqual({path: path.read_bytes() for path in outside.rglob("*") if path.is_file()}, before)

    def test_herdr_skill_links_the_two_command_skills_and_keeps_a_user_folder(self):
        kit = load_kit()
        skills = self.gemini / "config/skills"
        (self.gemini / "config").mkdir(parents=True)
        done = self.run_kit("apply", "--skill", str(HERDR))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        for name in kit.HERDR_COMMAND_SKILLS:
            self.assertEqual(os.readlink(skills / name), str(ROOT / "packages/agy/skills" / name))

        # Without herdr, the two command links leave.
        done = self.run_kit("apply", "--skill", str(OKKNOW))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        for name in kit.HERDR_COMMAND_SKILLS:
            self.assertFalse(os.path.lexists(skills / name), name)

        # A real folder of the user with the name handoff_coordinator stays on apply and remove.
        mine = skills / "handoff_coordinator"
        mine.mkdir(parents=True)
        (mine / "SKILL.md").write_text("my own handoff\n")
        for args in (("apply", "--skill", str(HERDR)), ("apply",), ("remove",)):
            done = self.run_kit(*args)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertFalse(mine.is_symlink(), args)
            self.assertEqual((mine / "SKILL.md").read_text(), "my own handoff\n", args)
            if "--skill" in args:
                self.assertEqual(os.readlink(skills / "spawn_agent"), str(ROOT / "packages/agy/skills/spawn_agent"))
            else:
                self.assertFalse(os.path.lexists(skills / "spawn_agent"), args)

    def test_core_command_skills_come_with_no_skill_and_a_user_folder_stays(self):
        kit = load_kit()
        skills = self.gemini / "config/skills"
        (self.gemini / "config").mkdir(parents=True)
        done = self.run_kit("apply")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        for name in kit.CORE_COMMAND_SKILLS:
            self.assertEqual(os.readlink(skills / name), str(ROOT / "packages/agy/skills" / name))
        done = self.run_kit("remove")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        for name in kit.CORE_COMMAND_SKILLS:
            self.assertFalse(os.path.lexists(skills / name), name)

        # A real folder of the user with the name plain stays on apply and remove; ops-footer still gets its link.
        mine = skills / "plain"
        mine.mkdir(parents=True)
        (mine / "SKILL.md").write_text("my own plain\n")
        for action in ("apply", "remove"):
            done = self.run_kit(action)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertFalse(mine.is_symlink(), action)
            self.assertEqual((mine / "SKILL.md").read_text(), "my own plain\n", action)
            self.assertEqual(os.path.lexists(skills / "ops-footer"), action == "apply", action)

    def test_apply_and_remove_delete_the_old_ste_link(self):
        skills = self.gemini / "config/skills"
        for action in ("apply", "remove"):
            skills.mkdir(parents=True, exist_ok=True)
            (skills / "ste").symlink_to(ROOT / "packages/agy/skills/ste")  # The target left the kit: a dead link.
            done = self.run_kit(action)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertFalse(os.path.lexists(skills / "ste"), action)

    def test_apply_sets_the_bash_mode_hook_beside_the_command_rules(self):
        kit = load_kit()
        (self.gemini / "config").mkdir(parents=True)
        done = self.run_kit("apply")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        entries = self.read_json(self.gemini / "config/hooks.json")["tenant-kit"]["PreToolUse"]
        commands = {entry["matcher"]: shlex.split(entry["hooks"][0]["command"]) for entry in entries}
        self.assertEqual(commands[kit.BASH_MODE_MATCHER], ["node", str(ROOT / "packages/agy/hooks/bash-mode.mjs")])
        start = self.read_json(self.gemini / "config/hooks.json")["tenant-kit"]["SessionStart"]
        self.assertIn(["node", str(ROOT / "packages/agy/hooks/coordinator-start.mjs")],
                      [shlex.split(entry["command"]) for entry in start])
        self.assertIn("run_command", commands)
        self.assertEqual(os.readlink(self.gemini / "config/skills/bash-mode"), str(ROOT / "packages/agy/skills/bash-mode"))

    def test_herdr_command_skills_have_matching_frontmatter_names(self):
        kit = load_kit()
        for name in kit.HERDR_COMMAND_SKILLS + kit.CORE_COMMAND_SKILLS:
            with self.subTest(skill=name):
                lines = (ROOT / "packages/agy/skills" / name / "SKILL.md").read_text(encoding="utf-8").splitlines()
                self.assertEqual(lines[0].strip(), "---")
                end = lines.index("---", 1)
                fields = dict(line.split(":", 1) for line in lines[1:end] if ":" in line)
                self.assertEqual(fields.get("name", "").strip(), name)
                self.assertTrue(fields.get("description", "").strip())

    def test_herdr_core_runtime_mount_uses_state_home_on_macos_without_xdg_runtime_dir(self):
        kit = load_kit()
        (self.gemini / "config").mkdir(parents=True)
        mac_rule = "write_file(" + str(self.home / ".local/state/herdr-core") + ")"
        base_env = {"HOME": str(self.home), "PATH": str(self.bin), "LANG": "C.UTF-8", "AGY_OV_PLUGIN_ROOT": ""}

        def write_rules(platform, extra_env=None):
            buf = io.StringIO()
            env = {**base_env, **(extra_env or {})}
            with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(kit.sys, "platform", platform), \
                    contextlib.redirect_stdout(buf):
                self.assertEqual(kit.main(["plan", "--skill", str(HERDR), "--gemini", str(self.gemini)]), 0)
            return re.findall(r"write_file\([^)]+\)", buf.getvalue())

        self.assertIn(mac_rule, write_rules("darwin"))
        linux_rules = write_rules("linux")
        self.assertEqual([], [rule for rule in linux_rules if "herdr-core" in rule])
        runtime = self.home / "run"
        xdg_rule = "write_file(" + str(runtime / "herdr-core") + ")"
        self.assertIn(xdg_rule, write_rules("linux", {"XDG_RUNTIME_DIR": str(runtime)}))
        self.assertIn(xdg_rule, write_rules("darwin", {"XDG_RUNTIME_DIR": str(runtime)}))


if __name__ == "__main__":
    unittest.main()
