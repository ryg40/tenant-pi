"""Edition check: a fixture tree without the listed paths; offline and read-only."""
import contextlib
import io
from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts import edition_check


def stale(test, findings, allow, *context):
    """The (kept file, kind, target) of each allow entry that apply_allow reports as stale. Each entry runs alone, so
    the answer reads no word of the diagnostic text and no order. apply_allow marks each matching entry used, so the
    whole list must report a stale finding for the files of the same entries."""
    alone = {entry[:3] for entry in allow if any(
        kind == "stale-allow" for kind, *_ in edition_check.apply_allow(findings, [entry], *context)[0])}
    batch = edition_check.apply_allow(findings, allow, *context)[0]
    test.assertCountEqual([entry[0] for entry in allow if entry[:3] in alone],
                          [path for kind, path, *_ in batch if kind == "stale-allow"])
    return alone


def entries(allow):
    """The (kept file, kind, target) of each allow entry."""
    return {entry[:3] for entry in allow}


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
        root = self.tree({"server/main.py": "import agy.tool\n", "agy/tool.py": "", "agy/data.json": "{}"})
        findings = edition_check.check(root, ["agy/", "gone.py"])
        # The files below a listed folder count as removed, so the import of one of them is reported too.
        self.assertEqual({(kind, path, line) for kind, path, line, _ in findings
                          if kind in ("listed-path-exists", "python-import")},
                         {("listed-path-exists", "agy/", None), ("python-import", "server/main.py", 1)})

    def test_from_import_of_a_removed_module_is_reported(self):
        root = self.tree({
            "scripts/__init__.py": "",
            "scripts/kit_inventory.py": "import json\n\n\ndef agy():\n    from scripts import kit_agy\n",
        })
        findings = edition_check.check(root, ["scripts/kit_agy.py"])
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

    def test_only_a_name_entry_of_an_unknown_folder_waits_and_only_without_source(self):
        # A reduced tree: plugin/ is gone, so without --source the check cannot build the name hook-run.mjs.
        root = self.tree({"pkg/kept.mjs": "// the hook hook-run.mjs\n"})
        allow = [("pkg/kept.mjs", "names-removed-path", "hook-run.mjs@plugin/", "comment"),
                 ("pkg/kept.mjs", "names-removed-path", "bogus-marker.py", "typo"),
                 ("pkg/kept.mjs", "names-removed-path", "bogus-marker.py@other/", "typo")]
        unknown = edition_check.unknown_folders(root, ["plugin/"])
        self.assertEqual({"plugin/"}, unknown)
        _, scanned = edition_check.scan(root, ["plugin/"])
        self.assertEqual(entries(allow[1:]), stale(self, [], allow, unknown, root, scanned))
        # With --source, each entry is judged, also when the source commit lacks the folder.
        self.assertEqual(set(), edition_check.unknown_folders(root, ["plugin/"], []))
        self.assertEqual(entries(allow), stale(self, [], allow, set()))
        # The folder form matches a by-name finding of the folder.
        finding = ("names-removed-path", "pkg/kept.mjs", 1, "plugin/ (by the name hook-run.mjs)")
        active, allowed = edition_check.apply_allow([finding], allow[:1], set())
        self.assertEqual(([], [finding]), (active, allowed))

    def test_a_malformed_or_unmatchable_entry_of_an_unknown_folder_is_stale_without_source(self):
        # The entry waits only for a distinctive code-file base name that a kept file of the name scan holds as a
        # word. The tree is not a Git work tree, so the scan skips build/.
        root = self.tree({"pkg/kept.mjs": "// the hook hook-run.mjs, probe-twin.mjs\n",
                          "pkg/notes.md": "hook-run.mjs\n", "pkg/probe-twin.mjs": "", "scripts/kit_inventory.py": "# loads index.js\n",
                          "build/ignored.py": "# unique-hook.py\n"})
        allow = [("no-such-kept-file.md", "names-removed-path", "@plugin/", "probe"),
                 ("pkg/kept.mjs", "names-removed-path", "@plugin/", "no base name"),
                 ("pkg/kept.mjs", "names-removed-path", "other-hook.mjs@plugin/", "not in the file"),
                 ("pkg/notes.md", "names-removed-path", "hook-run.mjs@plugin/", "file not scanned"),
                 ("scripts/kit_inventory.py", "names-removed-path", "index.js@plugin/", "generic stem"),
                 ("pkg/kept.mjs", "names-removed-path", "probe-twin.mjs@plugin/", "name of a kept file"),
                 ("build/ignored.py", "names-removed-path", "unique-hook.py@plugin/", "skipped by the scan"),
                 ("pkg/kept.mjs", "names-removed-path", "hook-run.mjs@plugin/", "may match")]
        unknown = edition_check.unknown_folders(root, ["plugin/"])
        findings, scanned = edition_check.scan(root, ["plugin/"])
        self.assertEqual(entries(allow[:-1]), stale(self, findings, allow, unknown, root, scanned))
        # Without the Scanned of the check, no entry waits.
        self.assertEqual(entries(allow), stale(self, findings, allow, unknown, root))
        # The present folder with its file plugin/unique-hook.py still gives no finding in the skipped file.
        write(root, "plugin/unique-hook.py")
        findings, _ = edition_check.scan(root, ["plugin/"])
        self.assertNotIn("build/ignored.py", {path for _kind, path, *_ in findings})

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

    def test_names_harness_scans_kept_text_files_and_allow_removes_finding(self):
        root = self.tree({
            "docs/guide.md": "intro\nUses Alpha here\nand alpha again\nBETA_FLAG=1\n",
            "docs/lower.md": "beta_flag is lowercase\n",
            "dropped/gone.md": "Alpha BETA_FLAG\n",
        })
        (root / "docs/image.bin").write_bytes(b"\x89PNG\r\n\x1a\n\x00Alpha BETA_FLAG\n")
        meta = self.tree({
            "core.txt": "dropped/\n",
            "core-words.txt": "# harness patterns\n\\balpha\\b\nBETA_[A-Z_]+\n",
            "core-allow.txt": "docs/guide.md names-harness \\balpha\\b # kept model mention\n",
        })
        words = edition_check.read_words(meta / "core-words.txt")
        findings = edition_check.check(root, ["dropped/"], allow_listed=True, words=words)
        harness = [(kind, path, line, detail) for kind, path, line, detail in findings if kind == "names-harness"]
        self.assertCountEqual(harness, [
            ("names-harness", "docs/guide.md", 2, r"\balpha\b"),
            ("names-harness", "docs/guide.md", 4, "BETA_[A-Z_]+"),
        ])
        active, allowed = edition_check.apply_allow(findings, edition_check.read_allow(meta / "core-allow.txt"))
        self.assertCountEqual([(kind, path, line, detail) for kind, path, line, detail in allowed],
                              [("names-harness", "docs/guide.md", 2, r"\balpha\b")])
        self.assertCountEqual([(kind, path, line, detail) for kind, path, line, detail in active],
                              [("names-harness", "docs/guide.md", 4, "BETA_[A-Z_]+")])

    def test_names_harness_is_report_only_in_fail_mode_while_other_kinds_still_fail(self):
        root = self.tree({
            "docs/guide.md": "Mentions Alpha\n",
            "pkg/kept.py": "x = 1\n",
        })
        meta = self.tree({
            "core.txt": "pkg/gone.py\n",
            "core-words.txt": "\\balpha\\b\n",
            "core-allow.txt": "docs/other.md names-harness \\balpha\\b # stale report-only entry\n",
        })
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            only_harness = edition_check.main(["--root", str(root), "--list", str(meta / "core.txt"), "--fail"])
        self.assertEqual(only_harness, 0)
        harness_lines = [line for line in out.getvalue().splitlines() if line.startswith("names-harness ")]
        self.assertTrue(any("docs/guide.md" in line and r"\balpha\b" in line for line in harness_lines), out.getvalue())
        write(root, "pkg/kept.py", "import gone\n")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            with_import = edition_check.main(["--root", str(root), "--list", str(meta / "core.txt"), "--fail"])
        self.assertEqual(with_import, 1)

    def test_static_url_match_waits_without_source_for_generic_and_shared_names(self):
        prefix = "/static/"
        root = self.tree({
            "web/page.js": f'const a = "{prefix}index.js";\nconst b = "{prefix}probe-twin.mjs";\n',
            "web/plain.js": 'const a = "index.js";\n',
            "web/probe-twin.mjs": "",
            "docs/notes.md": f"{prefix}index.js\n",
        })
        allow = [
            ("web/page.js", "names-removed-path", "index.js@plugin/", "static URL of generic stem"),
            ("web/page.js", "names-removed-path", "probe-twin.mjs@plugin/", "static URL of shared name"),
            ("web/plain.js", "names-removed-path", "index.js@plugin/", "not a static URL"),
            ("docs/notes.md", "names-removed-path", "index.js@plugin/", "file not in name scan"),
        ]
        unknown = edition_check.unknown_folders(root, ["plugin/"])
        findings, scanned = edition_check.scan(root, ["plugin/"])
        self.assertEqual(entries(allow[2:]), stale(self, findings, allow, unknown, root, scanned))
        # With --source (empty unknown), every unmatched entry is judged.
        self.assertEqual(entries(allow), stale(self, findings, allow, set(), root, scanned))
        # When source supplies plugin/index.js, the static-URL finding matches index.js@plugin/.
        findings_with_source = edition_check.check(root, ["plugin/"], source_files=["plugin/index.js"])
        active_matched, allowed_matched = edition_check.apply_allow(findings_with_source, allow[:1], set())
        self.assertEqual(active_matched, [])
        self.assertTrue(allowed_matched)
        self.assertCountEqual([finding for finding in findings_with_source if finding[1] == "web/page.js"
                               and allow[0][2] in edition_check.finding_targets(finding[0], finding[3])],
                              allowed_matched)


if __name__ == "__main__":
    unittest.main()
