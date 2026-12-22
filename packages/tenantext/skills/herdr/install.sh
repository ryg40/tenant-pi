#!/usr/bin/env bash
# Install the herdr skill at user level for Pi or Claude Code without the plugin.
# Claude Code plugin users do not need this installer.
# Usage: skills/herdr/install.sh
# It is safe to run again. The installed path becomes a link to this folder, so a pull of the kit
# updates the skill at once. A real directory at that path moves to a backup name beside it.
# The commands /spawn_agent, /handoff_coordinator and /free-review are links to commands/ of this folder too; a real file at
# their path (a copy of an earlier install) moves to a backup name beside it. Another link or entry there stays.
# The core edition does not repoint the installed path when Claude Code links of a full install go through it; its
# Pi links then give this folder directly.
set -euo pipefail

src=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
dest="${HERDR_SKILL_HOME:-$HOME/.agents/skills/herdr}"
# The edition comes from the marker files of this skill only (the rule of packages/servr/server/edition.py): the core
# edition has no scripts/harness_claude.py. A leftover folder of the full edition proves nothing.
claude_edition=no; [ ! -f "$src/scripts/harness_claude.py" ] || claude_edition=yes
# The copy that the Pi links give: the installed path, or this folder when the installed path keeps another copy.
pi_src=$dest

backup() { # <path>: move it to a free backup name beside it
  stamp="$1.backup-$(date +%Y%m%d-%H%M%S)"
  backup="$stamp" n=1
  while [ -e "$backup" ] || [ -L "$backup" ]; do backup="$stamp-$n"; n=$((n + 1)); done
  mv "$1" "$backup"
  echo "backup:  $backup"
}

mkdir -p "$(dirname "$dest")"
claude_uses_dest() { # true when a Claude Code link of an earlier full install goes through $dest
  local path
  for path in "$HOME/.claude/skills/herdr" "$HOME/.claude/commands/"{spawn_agent,handoff_coordinator,free-review}.md; do
    if [ -L "$path" ]; then
      case "$(readlink "$path")" in "$dest" | "$dest"/*) return 0 ;; esac
    fi
  done
  return 1
}

if [ ! -L "$dest" ] && [ "$(cd "$dest" 2>/dev/null && pwd -P || true)" = "$src" ]; then
  echo "skill:   $dest is this folder"
elif [ "$claude_edition" = no ] && [ -L "$dest" ] && [ -d "$dest" ] && [ ! "$dest" -ef "$src" ] \
  && claude_uses_dest; then
  # The core edition has no Claude Code part. A repoint would give the Claude Code links of a full install the
  # Pi-only copy, so the shared link keeps its full copy for them. Pi gets this folder: the core uses its own copy.
  pi_src=$src
  echo "kept:    $dest -> $(readlink "$dest"): Claude Code links use it, so the core edition does not repoint it"
else
  if [ -e "$dest" ] && [ ! -L "$dest" ]; then
    backup "$dest"
  fi
  ln -sfn "$src" "$dest"
  echo "skill:   $dest -> $src"
fi

link() { # <skills directory of a harness> [<target>, default $dest]
  local target="${2:-$dest}"
  mkdir -p "$1"
  if [ -L "$1/herdr" ] || [ ! -e "$1/herdr" ]; then
    ln -sfn "$target" "$1/herdr"
    echo "link:    $1/herdr"
  else
    echo "skipped: $1/herdr exists and is not a link" >&2
  fi
}

own_link() { # <link> <source file>: true when the link gives the source file, or dangles into this skill folder
  [ "$1" -ef "$2" ] && return 0
  [ ! -e "$1" ] && python3 - "$1" "$src" "$dest" <<'PY'
from pathlib import Path
import sys

try:
    target = Path(sys.argv[1]).resolve()
except (OSError, RuntimeError):
    sys.exit(1)
sys.exit(0 if any(target.is_relative_to(Path(root).resolve()) for root in sys.argv[2:]) else 1)
PY
}

other_kit_link() { # <link> <path in the skill>: true in the core edition when the link gives that file of another skill copy
  # The core edition uses its own copy: the copy of another kit (a full one, or an older one without marker files) can
  # start other harnesses. The link counts as one of a kit only when its resolved target (through each link on the way,
  # also an installed skill path) is that file of a folder with the files of a Herdr skill. Each other link stays: a
  # link of the user to a file at a lookalike path, or a dangling link.
  [ "$claude_edition" = no ] && [ -L "$1" ] || return 1
  python3 - "$1" "$2" <<'PY'
from pathlib import Path
import sys

tail = Path(sys.argv[2]).parts
try:
    given = Path(sys.argv[1]).resolve(strict=True)
except (OSError, RuntimeError):
    sys.exit(1)
if given.parts[-len(tail):] != tail:
    sys.exit(1)
root = given.parents[len(tail) - 1]
# The copy of the Pi commands in packages/tenantext/shared belongs to the skill in packages/tenantext/skills/herdr.
skill = root.parent / "skills/herdr" if root.name == "shared" and root.parent.name == "tenantext" else root


def herdr_skill(folder):
    try:
        head = (folder / "SKILL.md").read_text(encoding="utf-8").split("\n---", 1)[0]
    except (OSError, UnicodeDecodeError):
        return False
    return ("\nname: herdr\n" in head + "\n" and all((folder / "scripts" / name).is_file()
            for name in ("_common.py", "role_set.py", "spawn.py")))


sys.exit(0 if herdr_skill(skill) else 1)
PY
}

command_link() { # <commands directory of a harness> <command> [<target>, default $dest]
  local path="$1/$2.md" target="${3:-$dest}"
  if [ "$(cd "$1" 2>/dev/null && pwd -P || true)" = "$src/commands" ]; then
    echo "skipped: $1 is the commands folder of this skill" >&2
    return 0
  fi
  mkdir -p "$1"
  if [ -L "$path" ]; then
    # A link with a target that this script writes is of this skill, also when $dest gives another copy.
    if [ "$(readlink "$path")" != "$dest/commands/$2.md" ] && [ "$(readlink "$path")" != "$target/commands/$2.md" ] \
      && ! own_link "$path" "$src/commands/$2.md" && ! other_kit_link "$path" "commands/$2.md"; then
      echo "skipped: $path links to a file that is not of this skill" >&2
      return 0
    fi
  elif [ -f "$path" ]; then
    backup "$path"
  elif [ -e "$path" ]; then
    echo "skipped: $path exists and is not a file or a link" >&2
    return 0
  fi
  ln -sfn "$target/commands/$2.md" "$path"
  echo "command: $path"
}

plugin_command() { # <command>: true when an installed Claude Code plugin tenantext ships the command
  python3 - "$HOME/.claude/plugins/installed_plugins.json" "$1" "$HOME/.claude/settings.json" <<'PY'
import json
import os
import sys

try:
    # A plugin that the user turned off gives no command; a missing or broken settings file turns none off.
    with open(sys.argv[3], encoding="utf-8") as handle:
        disabled = {key for key, value in json.load(handle)["enabledPlugins"].items() if value is False}
except (OSError, ValueError, KeyError, TypeError, AttributeError):
    disabled = set()
try:
    with open(sys.argv[1], encoding="utf-8") as handle:
        plugins = json.load(handle)["plugins"]
    paths = [record["installPath"] for key, records in plugins.items() if key.startswith("tenantext@")
             and key not in disabled for record in records]
    sys.exit(0 if any(os.path.isfile(os.path.join(path, "commands", sys.argv[2] + ".md")) for path in paths) else 1)
except (OSError, ValueError, KeyError, TypeError, AttributeError):
    sys.exit(1)
PY
}

# The Claude Code links are in the full edition only. The core edition has no Claude Code marker
# (scripts/editions/core.txt), the file that install.sh of the kit tests too, so it writes nothing below ~/.claude.
if [ -d "$HOME/.claude" ] && [ "$claude_edition" = yes ]; then
  link "$HOME/.claude/skills"
  for command in spawn_agent handoff_coordinator free-review; do
    if plugin_command "$command"; then
      # The plugin gives /tenantext:<command>; a user command beside it would be a second copy.
      echo "skipped: $HOME/.claude/commands/$command.md: the Claude Code plugin tenantext gives /tenantext:$command"
      if [ -e "$HOME/.claude/commands/$command.md" ] && [ ! -L "$HOME/.claude/commands/$command.md" ]; then
        echo "note:    $HOME/.claude/commands/$command.md is a file, not a link; Claude Code shows it as /$command" >&2
      fi
    else
      command_link "$HOME/.claude/commands" "$command"
    fi
  done
fi
if [ -d "$HOME/.pi/agent" ]; then
  # Pi can find the skill in more than one place. The user directory has priority,
  # so this link decides which copy Pi loads.
  link "$HOME/.pi/agent/skills" "$pi_src"
  for command in spawn_agent handoff_coordinator free-review; do
    command_link "$HOME/.pi/agent/prompts" "$command" "$pi_src"
  done
fi
mkdir -p "$HOME/.local/bin"
role_set_link="$HOME/.local/bin/herdr-role-set"
if [ ! -e "$role_set_link" ] && [ ! -L "$role_set_link" ]; then
  ln -sfn "$pi_src/scripts/role_set.py" "$role_set_link"
  echo "link:    $role_set_link"
elif other_kit_link "$role_set_link" "scripts/role_set.py"; then
  ln -sfn "$pi_src/scripts/role_set.py" "$role_set_link"
  echo "link:    $role_set_link"
elif [ -L "$role_set_link" ] && python3 - "$role_set_link" "$src" "$dest" <<'PY'
from pathlib import Path
import sys

link = Path(sys.argv[1])
src = Path(sys.argv[2]).resolve()
dest = Path(sys.argv[3]).resolve()
roots = [src, dest]
if src.parts[-4:] == ("packages", "tenantext", "skills", "herdr") and (src.parents[3] / "install.sh").is_file():
    roots.append(src.parents[3].resolve())
try:
    target = link.resolve()
except (OSError, RuntimeError):
    sys.exit(1)
sys.exit(0 if any(target.is_relative_to(root) for root in roots) else 1)
PY
then
  ln -sfn "$pi_src/scripts/role_set.py" "$role_set_link"
  echo "link:    $role_set_link"
else
  echo "kept:    $role_set_link exists and is not a link of this kit" >&2
fi
echo "Start a new session, or run /reload in pi, to load the skill."
