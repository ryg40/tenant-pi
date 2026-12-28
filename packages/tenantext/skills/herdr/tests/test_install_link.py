"""install.sh makes the installed path a link to the skill folder. It runs with a temporary HOME only.

Run: python3 -m unittest discover -s skills/herdr/tests
"""
import glob
import os
import shutil
import subprocess
import tempfile
import unittest

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def install(home, skill=SKILL, stderr=False):
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": home,
           "HERDR_SKILL_HOME": os.path.join(home, ".agents/skills/herdr")}
    done = subprocess.run(["bash", os.path.join(skill, "install.sh")], env=env, capture_output=True, text=True, check=True)
    return (done.stdout, done.stderr) if stderr else done.stdout


MARKERS = ("harness_claude.py", "harness_agy.py")


def kit_copy(base, edition):
    """A copy of the skill in <base>/<edition>/packages/tenantext/skills/herdr with the marker files of the edition:
    full has both, core has none but keeps a leftover folder claude-code of the full edition."""
    skill = os.path.join(base, edition, "packages/tenantext/skills/herdr")
    shutil.copytree(SKILL, skill, ignore=shutil.ignore_patterns("tests", "__pycache__", *MARKERS))
    os.makedirs(os.path.join(skill, "..", "..", "claude-code"))
    if edition == "full":
        for marker in MARKERS:
            with open(os.path.join(skill, "scripts", marker), "w", encoding="utf-8") as handle:
                handle.write("# marker\n")
    return os.path.realpath(skill)


class InstallLink(unittest.TestCase):
    def test_the_installed_path_is_a_link_and_a_real_directory_moves_to_a_backup(self):
        with tempfile.TemporaryDirectory(prefix="herdr-install-test-") as home:
            dest = os.path.join(home, ".agents/skills/herdr")
            os.makedirs(dest)
            os.makedirs(os.path.join(home, ".pi/agent"))
            with open(os.path.join(dest, "note.txt"), "w", encoding="utf-8") as f:
                f.write("a user file")
            out = install(home)
            self.assertTrue(os.path.islink(dest))
            self.assertEqual(os.path.realpath(dest), os.path.realpath(SKILL))
            backups = glob.glob(dest + ".backup-*")
            self.assertEqual(len(backups), 1)
            self.assertIn(f"backup:  {backups[0]}", out)
            with open(os.path.join(backups[0], "note.txt"), encoding="utf-8") as f:
                self.assertEqual(f.read(), "a user file")
            self.assertEqual(os.path.realpath(os.path.join(home, ".pi/agent/skills/herdr")), os.path.realpath(SKILL))
            prompt = os.path.join(home, ".pi/agent/prompts/handoff_coordinator.md")
            self.assertTrue(os.path.islink(prompt))
            self.assertEqual(os.path.realpath(prompt), os.path.join(os.path.realpath(SKILL), "commands/handoff_coordinator.md"))
            # A second run replaces the links and makes no new backup.
            self.assertNotIn("backup:", install(home))
            self.assertTrue(os.path.islink(dest))
            self.assertEqual(len(glob.glob(dest + ".backup-*")), 1)

    def test_claude_links_follow_the_edition(self):
        # The full edition has the marker harness_claude.py. The core edition writes nothing below ~/.claude.
        full = os.path.isfile(os.path.join(SKILL, "scripts", "harness_claude.py"))
        with tempfile.TemporaryDirectory(prefix="herdr-install-test-") as home:
            claude = os.path.join(home, ".claude")
            os.makedirs(claude)
            install(home)
            if full:
                self.assertEqual(os.path.realpath(os.path.join(claude, "skills/herdr")), os.path.realpath(SKILL))
                self.assertTrue(os.path.islink(os.path.join(claude, "commands/spawn_agent.md")))
            else:
                self.assertEqual(os.listdir(claude), [])

    def test_a_core_install_after_a_full_install_keeps_the_claude_targets(self):
        with tempfile.TemporaryDirectory(prefix="herdr-install-test-") as base:
            full, core = kit_copy(base, "full"), kit_copy(base, "core")
            home = os.path.join(base, "home")
            os.makedirs(os.path.join(home, ".claude"))
            os.makedirs(os.path.join(home, ".pi/agent"))
            install(home, full)
            claude = [os.path.join(home, ".claude/skills/herdr")] + [
                os.path.join(home, ".claude/commands", name + ".md")
                for name in ("spawn_agent", "handoff_coordinator", "free-review")]
            before = {path: (os.readlink(path), os.path.realpath(path)) for path in claude}
            self.assertTrue(all(target.startswith(full + os.sep) or target == full for _, target in before.values()))
            install(home, core)
            dest = os.path.join(home, ".agents/skills/herdr")
            self.assertEqual(os.path.realpath(dest), full)
            self.assertEqual(before, {path: (os.readlink(path), os.path.realpath(path)) for path in claude})
            # Defect: Pi got the full copy through the kept link. The skill, the prompts and herdr-role-set of Pi give
            # the files of the core copy.
            self.assertEqual(os.path.realpath(os.path.join(home, ".pi/agent/skills/herdr")), core)
            for name in ("spawn_agent", "handoff_coordinator", "free-review"):
                self.assertEqual(os.path.realpath(os.path.join(home, ".pi/agent/prompts", name + ".md")),
                                 os.path.join(core, "commands", name + ".md"))
            self.assertEqual(os.path.realpath(os.path.join(home, ".local/bin/herdr-role-set")),
                             os.path.join(core, "scripts/role_set.py"))
            self.assertEqual(os.path.realpath(os.path.join(home, ".local/bin/herdr-place")),
                             os.path.join(core, "scripts/place.py"))
            # A home with no Claude Code link through the shared link gets the core copy.
            os.makedirs(os.path.join(base, "home2/.pi/agent"))
            install(os.path.join(base, "home2"), full)
            install(os.path.join(base, "home2"), core)
            self.assertEqual(os.path.realpath(os.path.join(base, "home2/.pi/agent/skills/herdr")), core)

    def test_a_core_install_repoints_the_pi_links_that_another_kit_wrote_to_its_files(self):
        # Defect: the core kept herdr-role-set and the Pi prompts that another kit wrote straight to its files (as
        # install.sh of the kit root does), so Pi ran the role_set.py and the prompts of that copy. A full install keeps
        # them, and a link of the user stays in both.
        names = ("spawn_agent", "handoff_coordinator", "free-review")
        with tempfile.TemporaryDirectory(prefix="herdr-install-test-") as base:
            full, core = kit_copy(base, "full"), kit_copy(base, "core")
            for edition, other, own in (("core", full, core), ("full", core, full)):
                home = os.path.join(base, "home-" + edition)
                os.makedirs(os.path.join(home, ".pi/agent/prompts"))
                os.makedirs(os.path.join(home, ".local/bin"))
                role_set = os.path.join(home, ".local/bin/herdr-role-set")
                os.symlink(os.path.join(other, "scripts/role_set.py"), role_set)
                prompts = [os.path.join(home, ".pi/agent/prompts", name + ".md") for name in names]
                for name, path in zip(names, prompts):
                    os.symlink(os.path.join(other, "commands", name + ".md"), path)
                mine = os.path.join(home, "my-command.md")
                with open(mine, "w", encoding="utf-8") as f:
                    f.write("my command")
                os.unlink(prompts[0])
                os.symlink(mine, prompts[0])
                install(home, own)
                expected = own if edition == "core" else other
                self.assertEqual(os.path.realpath(role_set), os.path.join(expected, "scripts/role_set.py"), edition)
                for name, path in zip(names[1:], prompts[1:]):
                    self.assertEqual(os.path.realpath(path), os.path.join(expected, "commands", name + ".md"), edition)
                self.assertEqual(os.readlink(prompts[0]), mine, edition)

    def test_a_core_install_keeps_a_user_link_at_a_lookalike_path(self):
        # Defect: the core took a link into a dotfiles tree with lookalike paths (skills/herdr/...) for a link of
        # another kit and replaced it. A folder without the files of a Herdr skill proves no kit.
        with tempfile.TemporaryDirectory(prefix="herdr-install-test-") as base:
            core = kit_copy(base, "core")
            home = os.path.join(base, "home")
            mine = os.path.join(home, "dotfiles/skills/herdr")
            links = {os.path.join(home, ".local/bin/herdr-role-set"): os.path.join(mine, "scripts/role_set.py"),
                     os.path.join(home, ".pi/agent/prompts/handoff_coordinator.md"):
                         os.path.join(mine, "commands/handoff_coordinator.md")}
            for link, target in links.items():
                for folder in (os.path.dirname(link), os.path.dirname(target)):
                    os.makedirs(folder, exist_ok=True)
                with open(target, "w", encoding="utf-8") as f:
                    f.write("my custom command")
                os.symlink(target, link)
            install(home, core)
            self.assertEqual(links, {link: os.readlink(link) for link in links})
            for target in links.values():
                with open(target, encoding="utf-8") as f:
                    self.assertEqual(f.read(), "my custom command")

    def test_a_link_to_a_file_of_the_user_at_a_command_path_stays(self):
        with tempfile.TemporaryDirectory(prefix="herdr-install-test-") as home:
            commands = os.path.join(home, ".claude/commands")
            os.makedirs(commands)
            mine = os.path.join(home, "my-command.md")
            with open(mine, "w", encoding="utf-8") as f:
                f.write("my command")
            command = os.path.join(commands, "handoff_coordinator.md")
            os.symlink(mine, command)
            install(home)
            self.assertEqual(os.readlink(command), mine)
            with open(mine, encoding="utf-8") as f:
                self.assertEqual(f.read(), "my command")
            self.assertEqual(glob.glob(command + ".backup-*"), [])


if __name__ == "__main__":
    unittest.main()
