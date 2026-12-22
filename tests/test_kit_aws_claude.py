"""The Claude Code part of the AWS rows (scripts/kit_aws_claude.py), through install.sh with a fake claude command.

The core edition leaves this file and scripts/kit_aws_claude.py out (scripts/editions/core.txt).
"""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from scripts import kit_aws, kit_aws_claude
from tests.test_kit_aws import AwsRowCase, COMMIT, PLUGIN_COMMAND, ROWS


class ClaudeAwsRowTests(AwsRowCase):
    def test_the_claude_code_plugins_need_their_own_yes(self):
        self.success(self.install("aws-core"))
        # --yes and no terminal: no claude command of the AWS rows changes Claude Code.
        self.assertEqual([], self.changes())
        self.success(self.install("aws-core", "--claude-aws", mode="upgrade"))
        self.assertEqual({"aws-core@agent-toolkit-for-aws"}, set(self.plugins()))
        # Claude Code gets the kit launcher as in Pi, and the server of the plugin stays off.
        kit_server = self.claude_file(".claude.json")["mcpServers"]["aws-mcp"]
        self.assertEqual(self.read("mcp.json")["mcpServers"]["aws-mcp"]["args"], kit_server["args"])
        self.assertEqual([{"serverCommand": PLUGIN_COMMAND}],
                         self.claude_file(".claude/settings.json")["deniedMcpServers"])
        # The installer starts no MCP server.
        self.assertFalse((self.home / "uvx-calls").exists())

    def test_a_user_plugin_in_the_kit_marketplace_stays(self):
        self.success(self.install("aws-core"))
        folder = self.home / ".claude/plugins"
        # The list calls of the tenantext row create the folder.
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "known_marketplaces.json").write_text(json.dumps(
            {"agent-toolkit-for-aws": {"source": {"source": "directory", "path": str(self.clone)}}}))
        user_plugin = [{"scope": "user", "gitCommitSha": "1" * 40}]
        (folder / "installed_plugins.json").write_text(json.dumps(
            {"version": 2, "plugins": {"aws-agents@agent-toolkit-for-aws": user_plugin}}))
        self.success(self.install("aws-core", "--claude-aws", mode="upgrade"))
        self.success(self.install("aws-core,aws-agents", "--claude-aws", mode="upgrade"))
        # The plugin of the user stays at its own commit: no uninstall and no update of it.
        self.assertEqual(user_plugin, self.plugins()["aws-agents@agent-toolkit-for-aws"])
        self.assertEqual([], [call for call in self.changes() if "aws-agents@agent-toolkit-for-aws" in call])
        self.assertEqual(COMMIT, self.plugins()["aws-core@agent-toolkit-for-aws"][0]["gitCommitSha"])
        # A plugin that stays off the pin after the update fails the run.
        records = folder / "installed_plugins.json"
        data = json.loads(records.read_text())
        data["plugins"]["aws-core@agent-toolkit-for-aws"][0]["gitCommitSha"] = "2" * 40
        records.write_text(json.dumps(data))
        result = self.install("aws-core", "--claude-aws", mode="upgrade", env={"FAKE_CLAUDE_SHA": "2" * 40})
        self.assertEqual(1, result.returncode, result.stdout + result.stderr)

    def test_a_failed_uninstall_keeps_the_deny_entry(self):
        self.success(self.install("aws-core", "--claude-aws"))
        self.install("none", "--claude-aws", mode="upgrade", env={"FAKE_CLAUDE_FAIL": "uninstall"})
        # The plugin stays, so its own server stays off until the kit confirms the removal.
        self.assertIn({"serverCommand": PLUGIN_COMMAND},
                      self.claude_file(".claude/settings.json").get("deniedMcpServers", []))


class ClaudeEnvTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="aws-claude-env-test-")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / "home"
        self.clone = kit_aws.clone_dir(self.home, "https://git.example.invalid/demo/toolkit.git")

    def test_claude_env_omits_claude_config_dir(self):
        slot_dir = str(self.home / ".local/state/claude-accounts/2")
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": slot_dir}):
            env = kit_aws_claude.claude_env()
        self.assertNotIn("CLAUDE_CONFIG_DIR", env)

    def test_claude_json_and_call_pass_env_without_claude_config_dir(self):
        slot_dir = str(self.home / ".local/state/claude-accounts/2")
        seen = {"claude_json": [], "claude_apply": []}

        def recorder(name):
            def record_run(cmd, **kwargs):
                seen[name].append((cmd, kwargs.get("env")))
                if "--json" in cmd:
                    return subprocess.CompletedProcess(cmd, 0, "[]", "")
                return subprocess.CompletedProcess(cmd, 1, "", "")
            return record_run

        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": slot_dir}):
            kit_aws_claude.claude_json(recorder("claude_json"), "plugin", "list")
            kit_aws_claude.claude_apply(self.home, self.clone, ROWS, ["aws-core"], COMMIT, False,
                                        run=recorder("claude_apply"))

        for name, calls in seen.items():
            self.assertTrue(calls, f"{name} called run")
            for cmd, env in calls:
                self.assertIsNotNone(env, f"explicit env passed for {cmd}")
                self.assertNotIn("CLAUDE_CONFIG_DIR", env, f"CLAUDE_CONFIG_DIR omitted for {cmd}")


if __name__ == "__main__":
    unittest.main()
