"""The marked full-only parts of a guide in the snapshot trees of the publisher (scripts/edition_blocks.py)."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import edition_blocks  # noqa: E402
from publish_portable import snapshot_tree  # noqa: E402

SHARED = "Shared line.\n"
GUIDE = ("# Guide\n\n" + SHARED + "\n<!-- edition:full -->\nFULL-BLOCK-CANARY\n<!-- /edition:full -->\n\n"
         "| Row | Note |\n| --- | --- |\n| shared | kept |\n| FULL-ROW-CANARY | gone | <!-- edition:full-line -->\n"
         "\n```text\n<!-- edition:full -->\n```\n")
BROKEN = {
    "unbalanced": "<!-- edition:full -->\nno end\n",
    "end without begin": "text\n<!-- /edition:full -->\n",
    "nested": "<!-- edition:full -->\n<!-- edition:full -->\n<!-- /edition:full -->\n<!-- /edition:full -->\n",
    "unknown": "<!-- edition:core -->\ntext\n<!-- /edition:core -->\n",
}


def git(root, *args, data=None):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, check=True, input=data).stdout.decode()


class SnapshotTreeEditionTests(unittest.TestCase):
    def repository(self, guide):
        temp = tempfile.TemporaryDirectory(prefix="tenant-pi-edition-blocks-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        git(root, "init", "-q", "-b", "main")
        git(root, "config", "user.email", "test@example.invalid")
        git(root, "config", "user.name", "test")
        (root / "guide.md").write_text(guide, encoding="utf-8")
        (root / "notes.txt").write_text("<!-- edition:full -->\n", encoding="utf-8")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "first")
        return root

    def test_the_core_tree_leaves_out_the_marked_parts_and_the_full_tree_keeps_them(self):
        root = self.repository(GUIDE)
        full = git(root, "show", snapshot_tree(root, ("guide.md", "notes.txt"), "HEAD", "full") + ":guide.md")
        core = git(root, "show", snapshot_tree(root, ("guide.md", "notes.txt"), "HEAD", "core") + ":guide.md")
        self.assertEqual(GUIDE, full)
        self.assertNotIn("FULL-BLOCK-CANARY", core)
        self.assertNotIn("FULL-ROW-CANARY", core)
        self.assertNotIn("<!-- /edition:full -->", core)
        self.assertIn(SHARED, core)
        self.assertIn("| shared | kept |\n", core)
        # A marker in a code fence is text, and a file that is not Markdown is not read.
        self.assertIn("```text\n<!-- edition:full -->\n```\n", core)
        tree = snapshot_tree(root, ("guide.md", "notes.txt"), "HEAD", "core")
        self.assertEqual("<!-- edition:full -->\n", git(root, "show", tree + ":notes.txt"))
        # The working tree and the source commit do not change.
        self.assertEqual(GUIDE, (root / "guide.md").read_text(encoding="utf-8"))
        self.assertEqual(GUIDE, git(root, "show", "HEAD:guide.md"))

    def test_a_broken_marker_stops_both_editions(self):
        for case, guide in BROKEN.items():
            root = self.repository(guide)
            for edition in ("full", "core"):
                with self.subTest(case=case, edition=edition):
                    with self.assertRaises(SystemExit):
                        snapshot_tree(root, ("guide.md",), "HEAD", edition)

    def test_a_doubtful_code_fence_keeps_no_full_part_in_the_core(self):
        block = "\n<!-- edition:full -->\nFULL-BLOCK-CANARY\n<!-- /edition:full -->\n"
        # Inline code of three backticks opens no fence, so the block after it leaves the core.
        core = edition_blocks.strip("Text\n```code``` is inline code.\n" + block, "core")
        self.assertNotIn("FULL-BLOCK-CANARY", core)
        self.assertIn("```code``` is inline code.", core)
        # A line of inline code is text: its line marker removes it.
        self.assertEqual("kept\n", edition_blocks.strip("`code` <!-- edition:full-line -->\nkept\n", "core"))
        # An indented code line that looks like a fence, and a fence without an end, are refused.
        for guide in ("Text\n\n    ```\n" + block, "Text\n```sh\n" + block):
            with self.subTest(guide=guide), self.assertRaises(edition_blocks.MarkerError):
                edition_blocks.strip(guide, "core")

    def test_a_closing_fence_line_with_a_deep_indent_is_code_text(self):
        # Defect: a fence line with an indent of four or more columns closes the fence of a fence with no indent
        # (CommonMark keeps it as a code line), so the core keeps a full block or deletes a marker example in code.
        quirk = "~~~\n    ~~~\n~~~\n"
        block = "<!-- edition:full -->\nFULL-BLOCK-CANARY\n<!-- /edition:full -->\n"
        core = edition_blocks.strip(quirk + block + quirk, "core")
        self.assertNotIn("FULL-BLOCK-CANARY", core)
        self.assertEqual(quirk + quirk, core)
        example = "~~~\n    ~~~\n" + block + "    ~~~\n~~~\n"
        self.assertEqual(example, edition_blocks.strip(example, "core"))
        # A passing control: a closing fence of the same indent as its list item fence still closes it.
        listed = "1. Step\n\n   ```sh\n   cmd\n   ```\n\n" + block
        self.assertEqual("1. Step\n\n   ```sh\n   cmd\n   ```\n", edition_blocks.strip(listed, "core"))


if __name__ == "__main__":
    unittest.main()
