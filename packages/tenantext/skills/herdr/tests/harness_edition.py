"""The harnesses of this kit edition for the tests of the herdr skill (_common.EDITION_HARNESSES).

The core edition starts pi panes only. A test that starts or names a claude or agy pane carries @full_edition and
skips there. A test that checks the same rule for each harness takes the harnesses of the edition with shipped().

_common reads the state folder and the machine file of the catalog from the environment one time, at its import. This
module can be its first importer in a test run, so it sets test paths before the import, as the test files do. Else each
later test file of the run gets the real files of this computer.
"""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
os.environ.setdefault("HERDR_SKILL_STATE_DIR", tempfile.mkdtemp(prefix="herdr-skill-test-"))
os.environ.setdefault("HERDR_SKILL_RESOURCES", os.path.join(os.environ["HERDR_SKILL_STATE_DIR"], "no-machine-file.json"))
import _common  # noqa: E402

full_edition = unittest.skipUnless({"claude", "agy"} <= set(_common.EDITION_HARNESSES),
                                   "claude and agy are not in this kit edition")


def shipped(*harnesses):
    """The given harnesses that this kit edition starts, in their order."""
    return tuple(harness for harness in harnesses if harness in _common.EDITION_HARNESSES)


def copy_edition_markers(scripts):
    """Copy the marker files of this kit edition (_common.EDITION_HARNESSES) into the copy of the skill scripts in
    `scripts`, so that the copy starts the harnesses of this edition."""
    source = os.path.dirname(os.path.abspath(_common.__file__))
    for marker in ("harness_claude.py", "harness_agy.py"):
        if os.path.isfile(os.path.join(source, marker)):
            shutil.copy(os.path.join(source, marker), scripts)
