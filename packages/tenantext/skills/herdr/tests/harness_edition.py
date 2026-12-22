"""The harnesses of this kit edition for the tests of the herdr skill (_common.EDITION_HARNESSES).

The core edition starts pi panes only. A test that starts or names a claude or agy pane carries @full_edition and
skips there. A test that checks the same rule for each harness takes the harnesses of the edition with shipped().
"""
import os
import shutil
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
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
