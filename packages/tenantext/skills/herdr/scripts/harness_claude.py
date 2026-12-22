"""The claude harness (Claude Code) of the herdr skill.

The core edition of the kit leaves this file out (scripts/editions/core.txt): _common.EDITION_HARNESSES then has no
claude, so spawn.py refuses --harness claude and role_set.py offers no claude model label.
"""
# The command that installs the account launchers claude1, claude2 and claude3 of spawn.py --account.
SLOT_INSTALL = "node packages/tenantext/claude-code/install-launcher.mjs --slots"
