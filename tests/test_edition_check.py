"""Edition check: a fixture tree without the listed paths; offline and read-only."""
import contextlib
import io
from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts import edition_check


def write(root, name, text=""):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class EditionCheckTest(unittest.TestCase):
    def tree(self, files):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        for name, text in files.items():
            write(root, name, text)
        return root

    def test_unguarded_import_of_a_removed_module_is_reported_and_a_guarded_one_is_not(self):
        root = self.tree({
            "server/main.py": "import kept\nimport phone\n",
            "server/lazy.py": "try:\n    import phone\nexcept ImportError:\n    phone = None\n",
            "server/kept.py": "",
        })
        findings = edition_check.check(root, ["server/phone.py"])
        imports = [(kind, path, line) for kind, path, line, _ in findings if kind == "python-import"]
        self.assertEqual(imports, [("python-import", "server/main.py", 2)])

    def test_a_listed_path_that_still_exists_is_reported(self):
        root = self.tree({"server/main.py": "import extra.tool\n", "extra/tool.py": "", "extra/data.json": "{}"})
        findings = edition_check.check(root, ["extra/", "gone.py"])
        # The files below a listed folder count as removed, so the import of one of them is reported too.
        self.assertEqual({(kind, path, line) for kind, path, line, _ in findings
                          if kind in ("listed-path-exists", "python-import")},
                         {("listed-path-exists", "extra/", None), ("python-import", "server/main.py", 1)})

    def test_from_import_of_a_removed_module_is_reported(self):
        root = self.tree({
            "scripts/__init__.py": "",
            "scripts/kit_inventory.py": "import json\n\n\ndef extra():\n    from scripts import kit_extra\n",
        })
        findings = edition_check.check(root, ["scripts/kit_extra.py"])
        imports = [(kind, path, line) for kind, path, line, _ in findings if kind == "python-import"]
        self.assertEqual(imports, [("python-import", "scripts/kit_inventory.py", 5)])

    def test_a_kept_file_that_names_a_removed_file_by_base_name_or_static_url_is_reported(self):
        root = self.tree({
            "web/chat-markdown.js": "",
            "web/index.js": "",
            "web/configuratr.js": 'import { markdownHtml } from "/static/chat-markdown.js";\n',
            "app/markdown.ts": "const a = 1;\nconst url = `${web}chat-markdown.js`;\n",
            "app/index.js": "",
            "app/page.svelte": "<script>\nimport x from './index.js';\n</script>\n",
        })
        findings = edition_check.check(root, ["web/chat-markdown.js", "web/index.js"])
        names = {(kind, path, line) for kind, path, line, _ in findings if kind == "names-removed-path"}
        # index.js is a generic name that a kept file also has: the kept page that loads its own index.js is not one.
        self.assertEqual(names, {("names-removed-path", "app/markdown.ts", 2),
                                 ("names-removed-path", "web/configuratr.js", 1)})

    def test_fail_mode_allow_list_and_stale_entry(self):
        root = self.tree({
            "pkg/kept.py": "import gone\n",
        })
        meta = self.tree({
            "core.txt": "pkg/gone.py\n",
            "core-allow.txt": "pkg/kept.py python-import gone # runtime guard\n",
            "stale-allow.txt": (
                "pkg/kept.py python-import gone # runtime guard\n"
                "pkg/kept.py names-removed-path pkg/gone.py # unused entry\n"
            ),
        })
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            unallowed = edition_check.main(["--root", str(root), "--list", str(meta / "core.txt"),
                                            "--no-allow", "--fail"])
        self.assertEqual(unallowed, 1)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            allowed = edition_check.main(["--root", str(root), "--list", str(meta / "core.txt"),
                                          "--allow", str(meta / "core-allow.txt"), "--fail"])
        self.assertEqual(allowed, 0)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            stale = edition_check.main(["--root", str(root), "--list", str(meta / "core.txt"),
                                        "--allow", str(meta / "stale-allow.txt"), "--fail"])
        self.assertEqual(stale, 1)
        findings = edition_check.check(root, ["pkg/gone.py"])
        active, _ = edition_check.apply_allow(findings, edition_check.read_allow(meta / "stale-allow.txt"))
        self.assertEqual({kind for kind, *_ in active}, {"stale-allow"})

    def test_source_list_finds_names_from_removed_folder(self):
        repo = self.tree({
            "pkg/extra/special-helper.mjs": "export const x = 1;\n",
            "app/kept.ts": 'const helper = "special-helper.mjs";\n',
        })
        for args in (("init", "-q", "-b", "main"),
                     ("config", "user.email", "test@example.invalid"),
                     ("config", "user.name", "test"),
                     ("add", "-A"),
                     ("-c", "commit.gpgsign=false", "commit", "-q", "-m", "init")):
            subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
        reduced = self.tree({"app/kept.ts": 'const helper = "special-helper.mjs";\n'})
        without_source = edition_check.check(reduced, ["pkg/extra/"])
        self.assertEqual({kind for kind, *_ in without_source}, set())
        source_files = edition_check.source_tree_files(repo, "HEAD")
        with_source = edition_check.check(reduced, ["pkg/extra/"], source_files=source_files)
        self.assertEqual({(kind, path) for kind, path, _, _ in with_source},
                         {("names-removed-path", "app/kept.ts")})

    def test_glob_entry_is_refused_with_exit_2(self):
        root = self.tree({"pkg/kept.py": ""})
        meta = self.tree({"core.txt": "pkg/extra/*\n"})
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = edition_check.main(["--root", str(root), "--list", str(meta / "core.txt")])
        self.assertEqual(code, 2)

    def test_by_name_finding_requires_name_allow_entry_not_folder_entry(self):
        root = self.tree({
            "pkg/extra/special-helper.mjs": "export const x = 1;\n",
            "app/kept.ts": 'const helper = "special-helper.mjs";\n',
        })
        meta = self.tree({
            "core.txt": "pkg/extra/\n",
            "folder-allow.txt": "app/kept.ts names-removed-path pkg/extra/ # folder entry\n",
            "name-allow.txt": "app/kept.ts names-removed-path special-helper.mjs # name entry\n",
        })
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            folder_code = edition_check.main(["--root", str(root), "--list", str(meta / "core.txt"),
                                              "--allow", str(meta / "folder-allow.txt"), "--fail", "--allow-listed"])
        self.assertEqual(folder_code, 1)
        findings = edition_check.check(root, ["pkg/extra/"], allow_listed=True)
        active, _ = edition_check.apply_allow(findings, edition_check.read_allow(meta / "folder-allow.txt"))
        self.assertEqual({kind for kind, *_ in active}, {"names-removed-path", "stale-allow"})
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            name_code = edition_check.main(["--root", str(root), "--list", str(meta / "core.txt"),
                                            "--allow", str(meta / "name-allow.txt"), "--fail", "--allow-listed"])
        self.assertEqual(name_code, 0)

    def test_allow_listed_reports_partial_listed_paths(self):
        root = self.tree({"pkg/one.py": "", "app/kept.py": ""})
        meta = self.tree({"core.txt": "pkg/one.py\npkg/two.py\n"})
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            partial = edition_check.main(["--root", str(root), "--list", str(meta / "core.txt"),
                                          "--no-allow", "--fail", "--allow-listed"])
        self.assertEqual(partial, 1)
        findings = edition_check.check(root, ["pkg/one.py", "pkg/two.py"], allow_listed=True)
        self.assertEqual({(kind, path) for kind, path, _, _ in findings if kind == "listed-path-exists"},
                         {("listed-path-exists", "pkg/one.py")})
        write(root, "pkg/two.py", "")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            full = edition_check.main(["--root", str(root), "--list", str(meta / "core.txt"),
                                       "--no-allow", "--fail", "--allow-listed"])
        self.assertEqual(full, 0)


if __name__ == "__main__":
    unittest.main()
