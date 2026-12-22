"""The harnesses of this edition of the kit: the pages and the jobs of this server use only these.

Pi is in each edition. One setting of the kit decides the others: the marker files `harness_claude.py` and
`harness_agy.py` of the herdr skill (packages/tenantext/skills/herdr/scripts). The full edition holds them, and the core
edition leaves them out (scripts/editions/core.txt). The herdr skill (`_common.EDITION_HARNESSES`) and the Pi extensions
(`packages/tenantext/src/edition.ts`) read the same files, so all three give the same list.

This module reads the files and imports no code of the herdr skill: Servr starts without the herdr skill, and the
herdr skill runs without Servr (also from the copy in the Claude Code plugin, which holds only the skill folder, so the
setting lives in that folder). Python 3 standard library only.
"""
from pathlib import Path
import re

# The kit of this server: the folder three levels above this file, as DEFAULT_KIT of configuratr_page.
KIT = Path(__file__).resolve().parents[3]
# The folder of the marker files, as path parts below the kit.
MARKERS = ('packages', 'tenantext', 'skills', 'herdr', 'scripts')
# Each harness beside Pi, in the order pi, claude, agy, with the catalog items (config/catalog.json) that are parts of
# it. An edition without the harness shows none of its items.
HARNESS_ITEMS = (('claude', ('claude-code-plugin', 'claude-aws-plugins')), ('agy', ('agy',)))


def harnesses(kit=None):
    """('pi', ...): the harnesses of the edition of `kit` (default KIT), in the order pi, claude, agy."""
    folder = (Path(kit) if kit is not None else KIT).joinpath(*MARKERS)
    return ('pi',) + tuple(name for name, _ in HARNESS_ITEMS if (folder / f'harness_{name}.py').is_file())


def absent_items(kit=None):
    """The names of the catalog items of the harnesses that the edition of `kit` leaves out."""
    kept = harnesses(kit)
    return frozenset(item for name, items in HARNESS_ITEMS if name not in kept for item in items)


# The words of the texts of a harness beside Pi. A sentence of a catalog text with one of them is about that harness.
HARNESS_WORDS = {'claude': re.compile(r'Claude Code|~/\.claude|claude-code|CLAUDE_CONFIG_DIR'),
                 'agy': re.compile(r'\bagy\b|Antigravity|~/\.gemini')}
SENTENCE = re.compile(r'(?<=[.!?])\s+(?=[A-Z~(`])')


def text(value, kit=None):
    """`value` without the sentences about a harness that the edition of `kit` leaves out. The catalog keeps each part of
    a harness in sentences of its own, so the other sentences stay true."""
    absent = [HARNESS_WORDS[name] for name, _ in HARNESS_ITEMS if name not in harnesses(kit)]
    if not absent or not isinstance(value, str):
        return value
    return ' '.join(part for part in SENTENCE.split(value) if not any(word.search(part) for word in absent))
