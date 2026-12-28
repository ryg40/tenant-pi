"""permissions.py: a missing or broken permissions file permits nothing, and no address leads out of a permitted place.

Run: python3 -m unittest discover -s skills/herdr/tests
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SKILL, "scripts"))
import permissions  # noqa: E402


class PermissionsTest(unittest.TestCase):
    def load(self, text):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "permissions.json")
            if text is not None:
                with open(path, "wb") as f:
                    f.write(text)
            return permissions.load(path)[0]

    def test_a_missing_or_broken_file_permits_nothing(self):
        good = {"merge": True, "push_to": ["ssh://git.example.org/team/"], "install_on": ["workstation"]}
        self.assertEqual(self.load(json.dumps(good).encode()), good)
        broken = [None, b"", b"{", b"[]", b"\xff", b'{"merge": false, "merge": true}']
        # One bad part takes the good parts away too.
        broken += [json.dumps(dict(good, **bad)).encode() for bad in (
            {"deploy": True}, {"merge": "yes"}, {"merge": 1}, {"push_to": "ssh://git.example.org/team/"},
            {"push_to": [""]}, {"push_to": ["ssh://git.example.org"]}, {"push_to": ["origin"]}, {"push_to": ["ssh:"]},
            {"install_on": ["*"]}, {"install_on": [""]})]
        broken += [json.dumps(dict(good, push_to=[*good["push_to"], start])).encode() for start in (
            "https://:443/", "ssh://git.example.org:0/team/", "ssh://git.example.org:65536/team/", "ssh://git.example.org:/team/",
            "ssh://a:b@git.example.org/team/", "ssh://-oX=y/team/", "ssh://git.example.org/team/../", "ssh://git.example.org/./",
            "ssh://git.example.org/team%2F..%2f/", "ssh://git.example.org/%2E%2e/", "ssh://git.example.org/team\\/",
            "ssh://git.example.org/te\x07am/", "ssh://git.example.org/team/\n", "ext::team/", "git@git.example.org:../")]
        for text in broken:
            with self.subTest(text=text):
                self.assertEqual(self.load(text), {})

    def test_a_push_needs_each_address_of_git_below_a_permitted_start(self):
        base = "ssh://git@git.example.org:2222/team/"
        with tempfile.TemporaryDirectory() as folder:
            os.mkdir(os.path.join(folder, "herdr-skill"))
            with open(os.path.join(folder, "herdr-skill", "permissions.json"), "w", encoding="utf-8") as f:
                json.dump({"push_to": [base, "git@git.example.org:team/"]}, f)
            env = dict(os.environ, XDG_CONFIG_HOME=folder, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
            for name in [name for name in env if name.startswith("GIT_") and not name.startswith("GIT_CONFIG_")]:
                del env[name]

            def git(*args):
                subprocess.run(["git", "-C", folder, *args], env=env, check=True, capture_output=True)

            def push(remote):
                done = subprocess.run([sys.executable, "-B", permissions.__file__, "--push", remote], cwd=folder, env=env,
                                      capture_output=True, text=True)
                return done.returncode, done.stdout + done.stderr

            git("init", "-q")
            word = "x" * 12
            for name, urls, code in (
                    ("good", [base + "repo.git"], 0), ("short", ["git@git.example.org:team/repo.git"], 0),
                    ("up", [base + "../other/repo.git"], 1), ("escape", [base + "%2e%2E/other/repo.git"], 1),
                    ("second", [base + "repo.git", "ssh://git@git.example.org:2222/other/repo.git"], 1),
                    ("start", [base], 1), ("word", [f"ssh://git:{word}@git.example.org:2222/team/repo.git"], 1)):
                git("remote", "add", name, urls[0])
                for url in urls[1:]:
                    git("remote", "set-url", "--add", name, url)
                with self.subTest(remote=name):
                    found, output = push(name)
                    self.assertEqual(found, code, output)
                    self.assertNotIn(word, output)
            self.assertEqual(push("absent")[0], 1)
            git("config", "url.ssh://git@git.example.org:2222/other/.pushInsteadOf", base)
            self.assertEqual(push("good")[0], 1)


if __name__ == "__main__":
    unittest.main()
