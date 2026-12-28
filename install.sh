#!/bin/sh
# Choose one named profile, then approve its additive install and shell alias.
set -eu
fail() { echo "install: $*" >&2; exit 2; }
# Native zsh reserves modules. With stdin, $0 can be the zsh binary itself.
if [ -n "${ZSH_VERSION:-}" ]; then
  [ -n "${ZSH_SCRIPT:-}" ] && [ -f "$0" ] || fail "run: sh install.sh"
  unset ZSH_VERSION
  exec /bin/sh "$0" "$@"
fi
ask() {
  # INSTALL_TEST_TTY is a test seam, not a saved installer setting.
  tty=${INSTALL_TEST_TTY:-/dev/tty}
  [ -c "$tty" ] || [ -f "$tty" ] || fail "missing choice: $1 (use flags without a terminal)"
  if ! { exec 3<>"$tty"; } 2>/dev/null; then fail "missing choice: $1 (use flags without a terminal)"; fi
  printf '%s ' "$1" >&3
  IFS= read -r answer <&3 || fail "cancelled"
  exec 3>&-
}
# A [yes/no] question: yes or y, and no or n, in any letter case, set answer to yes or no. Another answer asks again.
ask_yes_no() {
  while :; do
    ask "$1"
    case $(printf '%s' "$answer" | tr '[:upper:]' '[:lower:]') in
      yes | y) answer=yes; return 0 ;;
      no | n) answer=no; return 0 ;;
    esac
  done
}
mode= name= shell= modules= runtime_choice= approved=no replace=no plugin= dummies= asked=no inventory=no dry_run=no
claude_aws= adopt=no
ui= tui_consent= tui_dummies=
while [ "$#" -gt 0 ]; do
  case $1 in
    -h|--help)
      cat <<'HELP'
Usage: ./install.sh [--new NAME | --upgrade NAME] [options]

With no options, choose a profile and modules in a terminal.
  --new NAME           Create a profile.
  --upgrade NAME       Update an existing profile.
  --shell SHELL        Set up aliases for bash or zsh, or use none to skip them.
  --with LIST          Select comma-separated modules, all or none. See INSTALL.md.
  --runtime RUNTIME    Use pi or an absolute path to the Pi executable.
  --tui | --plain      Use the terminal screens or plain questions.
  --inventory          Show the profile state and plan without making changes.
  --dry-run            Preview the changes before approval.
  --yes                Approve the plan, but not the separate choices below.
  --replace-alias      Approve replacing a conflicting profile command.
HELP
      # The Claude Code options are in the full edition only (claude_edition below). The core edition refuses them.
      [ ! -f "$(dirname "$0")/packages/tenantext/skills/herdr/scripts/harness_claude.py" ] || cat <<'HELP'
  --claude-plugin      Approve the computer-use plugin for Claude Code on Linux.
  --claude-aws         Approve the AWS plugins for Claude Code.
HELP
      cat <<'HELP'
  --adopt-aws          Move existing AWS entries to the kit version.
  --dummies            Turn on DUMMIES reports for Pi.
  -h, --help           Show this help and exit.

Warning: --with computer-use or --with computer-use-macos approves desktop control.
Warning: --with all includes computer-use on Linux. It excludes computer-use-macos on macOS.
HELP
      exit 0 ;;
    --inventory) inventory=yes; shift ;;
    --dry-run) dry_run=yes; shift ;;
    --new|--upgrade)
      [ -z "$mode" ] || fail "choose only one of --new and --upgrade"
      mode=${1#--}; [ "$#" -ge 2 ] || fail "$1 needs a name"; name=$2; shift 2 ;;
    --shell|--with)
      option=$1; [ "$#" -ge 2 ] || fail "$1 needs a value"
      if [ "$option" = --shell ]; then shell=$2; else modules=$2; fi; shift 2 ;;
    --runtime) [ "$#" -ge 2 ] || fail "$1 needs a value"; runtime_choice=$2; shift 2 ;;
    --yes) approved=yes; shift ;;
    --tui|--plain)
      [ -z "$ui" ] || [ "$ui" = "${1#--}" ] || fail "choose only one of --tui and --plain"
      ui=${1#--}; shift ;;
    --replace-alias) replace=yes; shift ;;
    --claude-plugin) plugin=yes; shift ;;
    # The yes to the Claude Code plugins of the AWS rows, and the move of an AWS entry of the user to the kit pin.
    --claude-aws) claude_aws=yes; shift ;;
    --adopt-aws) adopt=yes; shift ;;
    --dummies) dummies=yes; shift ;;
    *) fail "unknown option: $1" ;;
  esac
done
case ${HOME:-} in /*) ;; *) fail "HOME must be set to an absolute path" ;; esac
kit=$(cd "$(dirname "$0")" && pwd -P)
# The edition comes from the two marker files of the herdr skill only (the rule of packages/servr/server/edition.py):
# harness_claude.py for the Claude Code steps, harness_agy.py for agy. The core edition has neither
# (scripts/editions/core.txt), so it asks no Claude Code question and writes nothing below ~/.claude. A folder test
# is no proof: a pull that removes the tracked files of packages/tenantext/claude-code or packages/agy keeps the
# folder when it holds an ignored file. scripts/kit_inventory.py and packages/tenantext/skills/herdr/install.sh test
# the same markers.
herdr_markers=$kit/packages/tenantext/skills/herdr/scripts
claude_edition=no; [ ! -f "$herdr_markers/harness_claude.py" ] || claude_edition=yes
agy_edition=no; [ ! -f "$herdr_markers/harness_agy.py" ] || agy_edition=yes
if [ "$claude_edition" != yes ]; then
  [ -z "$plugin" ] || fail "--claude-plugin is not in this edition"
  [ -z "$claude_aws" ] || fail "--claude-aws is not in this edition"
fi
# The Mac extension has no per-action confirmation. Offer it separately from all.
all_modules=wiki,hermes,mcp-codemode
manual_modules=memory-search,agent-mail,commandr,confluence
if [ "$(uname -s)" = Darwin ]; then
  manual_modules=computer-use-macos,$manual_modules
else
  all_modules=$all_modules,computer-use
fi
all_modules=$all_modules,okknow,servr,heliumpublic,walkr,memory
# agy is a module for another harness (Antigravity CLI), so all leaves it out. all leaves out
# memory-search too: its tool guidelines go into each prompt, and its main store openviking is a manual module.
# all leaves out agent-mail at first: its hooks run a tracker check in each session.
# all leaves out commandr: a separate tool that reads Herdr app questions only on request.
# all leaves out confluence: it needs a command that the user installs and an account of a remote service.
# The AWS rows: the components of config/manifest.json with a git source (scripts/kit_aws.py). all leaves them out.
aws_modules=aws-core,aws-agents,aws-data-analytics,aws-agents-for-devsecops,aws-startup-advisor,aws-emulator
[ "$agy_edition" = yes ] && manual_modules=$manual_modules,agy
optional_modules=$all_modules,$manual_modules
# The checks of a --with value that ask nothing and write nothing. A refused platform exits before the first write.
check_modules() {
  # A person types the list, so spaces around a comma and around the list have no meaning.
  modules=$(printf '%s\n' "$modules" | sed 's/[[:space:]]*,[[:space:]]*/,/g; s/^[[:space:]]*//; s/[[:space:]]*$//')
  case ,$modules, in
    ,all,) modules=$all_modules ;;
    *,all,*) fail "all stands alone; use all, none or a list from $optional_modules,$aws_modules" ;;
  esac
  # Each name is known; none stands alone. The names after aws_modules are not in the shown list: mcp is an old
  # alias, questions is always installed, and the last three get the refusal of their platform or edition below.
  if [ "$modules" != none ]; then
    rest=$modules,
    while [ -n "$rest" ]; do
      one=${rest%%,*}; rest=${rest#*,}
      case ,$optional_modules,$aws_modules,mcp,questions,computer-use,computer-use-macos,agy, in
        *",$one,"*) ;;
        *) fail "unknown optional module '$one'; use all, none or a list from $optional_modules,$aws_modules" ;;
      esac
    done
  fi
  # The memory viewer is a section of servr, the local server of the servr module.
  case ,$modules, in
    *,memory,*)
      case ,$modules, in
        *,servr,*) ;;
        *) fail "memory needs servr: the memory viewer is a section of servr, the local server; use --with servr,memory" ;;
      esac ;;
  esac
  # An AWS plugin row needs aws-core.
  case ,$modules, in
    *,aws-*) python3 "$kit/scripts/kit_aws.py" check --kit "$kit" --with "$modules" || exit 2 ;;
  esac
  case ,$modules, in
    *,mcp,*)
      echo 'install: --with mcp is an alias for mcp-codemode for one release. Use --with mcp-codemode instead.' >&2
      modules=$(python3 -c 'import sys; print(",".join("mcp-codemode" if m == "mcp" else m for m in sys.argv[1].split(",")))' "$modules") ;;
  esac
  # agy is in the full edition only: a clone without the agy package (the core edition) refuses it before a write.
  case ,$modules, in
    *,agy,*) [ "$agy_edition" = yes ] || fail "agy is not in this edition" ;;
  esac
  case ,$modules, in
    *,computer-use,*) [ "$(uname -s)" = Linux ] || fail "computer-use supports Linux only. On macOS use computer-use-macos; see docs/guides/modules.md#computer-use" ;;
  esac
  case ,$modules, in
    *,computer-use-macos,*) [ "$(uname -s)" = Darwin ] || fail "computer-use-macos supports macOS only. On Linux use computer-use; see docs/guides/modules.md#computer-use-on-macos" ;;
  esac
}
# A bad --with value stops the run before the first question.
[ -z "$modules" ] || check_modules
# With a terminal, the user chooses the profile on a screen: a known profile for an upgrade, or a new name. The
# conditions are those of the module screen below. Without a terminal, and after an error of the screen, the
# questions follow.
choice_tty=${INSTALL_TEST_TTY:-/dev/tty}
if [ -z "$mode" ] && [ -z "$modules" ] && [ "$inventory" != yes ] && [ "$ui" != plain ] && [ "$approved" != yes ] &&
   [ -f "$kit/scripts/kit_tui.py" ] && [ -c "$choice_tty" ] && (true <"$choice_tty") 2>/dev/null; then
  trap 'fail "cancelled"' INT
  if chosen=$(python3 "$kit/scripts/kit_tui.py" --profiles "$HOME/.pi/profiles"); then
    chosen=$(printf '%s\n' "$chosen" | python3 -c '
import json, sys
try:
    data = json.loads(sys.stdin.read())
    valid = data["mode"] in ("new", "upgrade") and isinstance(data["name"], str) and "\n" not in data["name"]
except (ValueError, KeyError, TypeError):
    valid = False
if not valid:
    sys.exit(1)
print(data["mode"])
print(data["name"])
') || fail "the profile choice of the screen is not valid"
    mode=$(printf '%s\n' "$chosen" | sed -n 1p)
    name=$(printf '%s\n' "$chosen" | sed -n 2p)
  else
    case $? in
      1) fail "cancelled" ;;
      *) echo 'tui:     the profile screen stopped with an error (see the line above), so the plain questions follow' >&2 ;;
    esac
  fi
  trap - INT
fi
if [ -z "$mode" ]; then
  printf 'Choose upgrade or new. Inherited profile (suggestion only): %s\n' "${PI_CODING_AGENT_DIR:-none}"
  ask 'Profile action [upgrade/new]:'; mode=$answer
fi
case $mode in new|upgrade) ;; *) fail "choose upgrade or new" ;; esac
if [ "$mode" = upgrade ]; then
  echo 'Known profiles:'
  for dir in "$HOME"/.pi/profiles/*; do
    [ -d "$dir" ] || continue
    printf '  %s: %s\n' "${dir##*/}" "$dir"
  done
fi
if [ -z "$name" ]; then ask "Name of $mode profile:"; name=$answer; fi
# --inventory prints the state of the profile and the plan of the given choices, then exits. It asks nothing more and
# writes no file. kit_inventory.py finds the runtime as a run does: --runtime, else the launcher choice, else pi.
if [ "$inventory" = yes ]; then
  case $name in [a-z]*) ;; *) fail "invalid name: use [a-z][a-z0-9-]{0,31}" ;; esac
  case $name in *[!a-z0-9-]*) fail "invalid name: use [a-z][a-z0-9-]{0,31}" ;; esac
  [ "${#name}" -le 32 ] || fail "invalid name: use [a-z][a-z0-9-]{0,31}"
  case $shell in '' | bash | zsh | none) ;; *) fail "shell must be bash, zsh or none" ;; esac
  dir=$HOME/.pi/profiles/$name
  if [ "$mode" = upgrade ] && [ ! -d "$dir" ]; then fail "upgrade profile does not exist"; fi
  if [ "$mode" = new ] && { [ -e "$dir" ] || [ -L "$dir" ]; }; then fail "new profile name already exists"; fi
  set -- --kit "$kit" --profile "$dir" --name "$name" --plain
  [ -z "$modules" ] || set -- "$@" --with "$modules"
  [ -z "$shell" ] || set -- "$@" --shell "$shell"
  [ -z "$dummies" ] || set -- "$@" --dummies
  [ -z "$plugin" ] || set -- "$@" --claude-plugin
  [ -z "$claude_aws" ] || set -- "$@" --claude-aws
  [ "$adopt" = no ] || set -- "$@" --adopt-aws
  [ -z "$runtime_choice" ] || set -- "$@" --runtime "$runtime_choice"
  exec python3 "$kit/scripts/kit_inventory.py" "$@"
fi
if [ -z "$shell" ]; then
  # The login shell is the default when the kit has aliases for it. An empty answer takes it.
  case ${SHELL:-} in bash | */bash) shell_default=bash ;; zsh | */zsh) shell_default=zsh ;; *) shell_default= ;; esac
  ask "Shell [bash/zsh/none]${shell_default:+ (default: $shell_default)}:"; shell=${answer:-$shell_default}
fi
# The Pi runtime: --runtime, else the choice in the launcher of an upgrade, else pi.
if [ -z "$runtime_choice" ] && [ "$mode" = upgrade ]; then
  case $name in
    '' | *[!a-z0-9-]*) ;;
    *)
      launcher=$HOME/.local/bin/$name
      if [ -f "$launcher" ] && grep -qxF "# tenant-pi launcher: $name" "$launcher"; then
        runtime_choice=$(sed -n 's/^# tenant-pi runtime: //p' "$launcher" | head -n 1)
      fi ;;
  esac
fi
# --tui, the default with a terminal, asks the optional modules and the runtime on one screen. --yes skips the
# screen, also with --tui. The selection takes the path of --with, and the consent questions follow it.
# --plain keeps the questions.
tui_tty=${INSTALL_TEST_TTY:-/dev/tty}
if [ -z "$modules" ] && [ "$ui" != plain ] && [ "$approved" != yes ] &&
   [ -c "$tui_tty" ] && (true <"$tui_tty") 2>/dev/null; then
  case $name in
    '' | *[!a-z0-9-]*) ;;
    *)
      if [ ! -f "$kit/scripts/kit_inventory.py" ] || [ ! -f "$kit/config/catalog.json" ]; then
        echo 'tui:     no scripts/kit_inventory.py or config/catalog.json in this clone, so the plain questions follow' >&2
      else
        runtimes=${runtime_choice:-pi}
        # The inventory reads state only, with the choices that are known now. The screen draws on the terminal and
        # prints the selection JSON. It runs the same inventory command with --with of its selection (and --runtime
        # after r) for the plan, as the dry run does. DUMMIES is no choice there: --dummies sets the plan of its row,
        # and without it the DUMMIES question follows the screen.
        # Exit 1 of the screen is an abort; another failure falls back to the questions.
        set -- --kit "$kit" --profile "$HOME/.pi/profiles/$name" --name "$name" --json
        case $shell in bash | zsh | none) set -- "$@" --shell "$shell" ;; esac
        [ -z "$dummies" ] || set -- "$@" --dummies
        [ -z "$plugin" ] || set -- "$@" --claude-plugin
        [ -z "$claude_aws" ] || set -- "$@" --claude-aws
        [ "$adopt" = no ] || set -- "$@" --adopt-aws
        [ -z "$runtime_choice" ] || set -- "$@" --runtime "$runtime_choice"
        # A clone without the agy marker or the Claude Code marker (the core edition) has no agy and no Claude Code
        # plugin: the screen leaves out their items, as edition_absent of scripts/kit_inventory.py does.
        tui_hide=
        [ "$agy_edition" = yes ] || tui_hide=agy
        [ "$claude_edition" = yes ] || tui_hide=${tui_hide:+$tui_hide,}claude-code-plugin,claude-aws-plugins
        # Ctrl-C ends the run as q does. The screen restores the terminal first; the trap runs after it exits.
        trap 'fail "cancelled"' INT
        if ! profile_state=$(python3 "$kit/scripts/kit_inventory.py" "$@"); then
          echo 'tui:     the inventory did not run (see the line above), so the plain questions follow' >&2
        elif selection=$(printf '%s\n' "$profile_state" |
            python3 "$kit/scripts/kit_tui.py" --inventory - --catalog "$kit/config/catalog.json" --no-remove --hide "$tui_hide" \
              --choices "$optional_modules,$aws_modules" \
              --requires aws-agents=aws-core --requires aws-data-analytics=aws-core \
              --requires aws-agents-for-devsecops=aws-core --requires aws-startup-advisor=aws-core \
              --runtime "${runtimes%%,*}" --runtimes "$runtimes" -- python3 "$kit/scripts/kit_inventory.py" "$@"); then
          parsed=$(printf '%s\n' "$selection" | python3 -c '
import json, sys
try:
    data = json.loads(sys.stdin.read())
    valid = data["confirmed"] is True and isinstance(data["runtime"], str) and all(
        isinstance(data[key], list) and all(isinstance(name, str) for name in data[key])
        for key in ("enable", "disable", "consent"))
except (ValueError, KeyError, TypeError):
    valid = False
if not valid:
    sys.exit(1)
known = sys.argv[1].split(",")
print(",".join(name for name in data["enable"] if name in known) or "none")
print(data["runtime"])
# The desktop modules have their own question below.
print(",".join(name for name in data["consent"] if name in known and name in data["enable"]
               and name not in ("computer-use", "computer-use-macos")))
# DUMMIES is active in the profile: its block is there and the Pi switch is on.
print("on" if "dummies" in data["enable"] else "")
' "$optional_modules,$aws_modules") || fail "the selection of the screen is not valid"
          modules=$(printf '%s\n' "$parsed" | sed -n 1p)
          [ -n "$runtime_choice" ] || runtime_choice=$(printf '%s\n' "$parsed" | sed -n 2p)
          tui_consent=$(printf '%s\n' "$parsed" | sed -n 3p)
          tui_dummies=$(printf '%s\n' "$parsed" | sed -n 4p)
          asked=yes
        else
          case $? in
            1) fail "cancelled" ;;
            *) echo 'tui:     the screen stopped with an error (see the line above), so the plain questions follow' >&2 ;;
          esac
        fi
        trap - INT
      fi ;;
  esac
fi
if [ -z "$modules" ]; then ask "Optional modules, separated by commas, or all, or none [$optional_modules,$aws_modules]:"; modules=$answer; asked=yes; fi
check_modules
# A module that needs consent and that the screen turned on gets an explicit yes here. A no cancels the run.
if [ -n "$tui_consent" ]; then
  ask_yes_no "These modules need your consent: $tui_consent. The screen showed the effect of each one. Install them? [yes/no]:"
  [ "$answer" = yes ] || fail "cancelled"
fi
case ,$modules, in
  *,computer-use,*)
    # --with computer-use is the yes to desktop control.
    if [ "$asked" = yes ]; then
      ask_yes_no 'computer-use lets the agent read your screen and send input to your desktop. Install it? [yes/no]:'
      [ "$answer" = yes ] || fail "cancelled"
    fi ;;
esac
case ,$modules, in
  *,computer-use-macos,*)
    # --with computer-use-macos approves desktop control. Setup installs the helper but does not start it.
    if [ "$asked" = yes ]; then
      ask_yes_no 'computer-use-macos allows desktop and browser control without per-action confirmation on macOS 14 or later. Browser tools can run JavaScript. Screenshots, screen text and typed text can reach the model provider. Setup can replace pi-computer-use.app. Pi can request Accessibility and Screen Recording at startup in terminal UI and RPC modes. Install it? [yes/no]:'
      [ "$answer" = yes ] || fail "cancelled"
    fi ;;
esac
# okknow: the origin comes from OKKNOW_ORIGIN, an existing user config or the wizard in a terminal.
okknow_cli=$kit/packages/okknow/skills/okknow/scripts/okknow
case ,$modules, in
  *,okknow,*)
    if [ -n "${OKKNOW_ORIGIN:-}" ]; then
      # No request: the form of the origin, and setup --yes keeps a different saved origin.
      python3 "$okknow_cli" setup --check --no-probe --yes >/dev/null || fail "OKKNOW_ORIGIN is refused (see the line above); see docs/guides/modules.md#okknow"
    elif python3 "$okknow_cli" origin >/dev/null 2>&1; then :
    elif ! (true <"${INSTALL_TEST_TTY:-/dev/tty}") 2>/dev/null || [ ! -c "${INSTALL_TEST_TTY:-/dev/tty}" ]; then
      fail "missing choice: the okknow origin (set OKKNOW_ORIGIN, or run in a terminal)"
    fi ;;
esac
# DUMMIES needs its own yes, as the Claude Code plugin: --dummies or a yes here. --yes does not give it.
# When the screen showed DUMMIES on in the profile, a no would change nothing, so the question is left out.
if [ -z "$dummies" ] && [ "$asked" = yes ] && [ "$tui_dummies" = on ]; then
  echo 'DUMMIES: on in this profile; the run keeps it'
elif [ -z "$dummies" ] && [ "$asked" = yes ]; then
  ask 'DUMMIES reports: a coordinator session ends each reply with a compact report for a junior developer, and next-prompt drafts the next action. Turn it on for Pi? All your profiles share the switch; the autostart block goes into this profile. [y/N]'
  case $answer in y | Y | yes | Yes) dummies=yes ;; *) dummies= ;; esac
fi
runtime_choice=${runtime_choice:-pi}
runtime=$(python3 -B - "$kit" "$runtime_choice" "$name" <<'PY'
import os
from pathlib import Path
import sys
sys.path.insert(0, sys.argv[1])
from scripts.kit_commands import runtime_path
try:
    print(runtime_path(sys.argv[2], Path(os.environ["HOME"]), sys.argv[3]))
except (ValueError, OSError, RuntimeError) as error:
    sys.exit("install: " + str(error))
PY
) || exit 2
export kit mode name shell modules runtime_choice runtime replace dummies plugin claude_aws adopt aws_modules claude_edition
# Python handles JSON and shell quoting; prompts remain plain POSIX sh.
helper() {
dry_run=$dry_run python3 - "$1" <<'PY'
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import sys
import tempfile


PLUGIN = 'computer-use-linux@computer-use-linux'
# The Claude Code plugin of the kit, from the folder marketplace packages/tenantext of the clone.
TENANTEXT_PLUGIN = 'tenantext@tenantext'
# Block foreground retries, not all input. The package has no tool profile or confirmation settings.
MACOS_DESKTOP_DEFAULTS = {'browser_use': False, 'headless': True}


def fail(message):
    raise ValueError(message)


def backup(path):
    fd, filename = tempfile.mkstemp(prefix=path.name + '.backup-', dir=path.parent)
    os.close(fd)
    shutil.copy2(path, filename)
    print('backup: ' + filename)


def put(path, content, mode=0o600, *, expect=...):
    fd, filename = tempfile.mkstemp(prefix='.' + path.name + '-', dir=path.parent)
    with os.fdopen(fd, 'w', newline='') as stream:
        stream.write(content)
    os.chmod(filename, mode)
    if expect is not ... and (path.is_symlink() or kit_aws.content(path) != expect):
        os.unlink(filename)
        fail(str(path) + ' changed during setup; run the installer again')
    os.replace(filename, path)


def claude_telemetry(path, *, plan):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        fail('Claude Code telemetry: expected a regular file, not a link or special file: ' + str(path))
    raw = kit_aws.content(path)
    try:
        data = json.loads(raw) if raw is not None else {}
    except ValueError:
        fail('Claude Code telemetry: invalid JSON in ' + str(path))
    if not isinstance(data, dict) or not isinstance(data.setdefault('env', {}), dict):
        fail('Claude Code telemetry: the settings and env must be JSON objects in ' + str(path))
    env = data['env']
    missing = [key for key in ('DISABLE_TELEMETRY', 'DISABLE_ERROR_REPORTING') if key not in env]
    if plan:
        change = 'add ' + ', '.join(missing) + ' to env' if missing else 'keep existing env values'
        print('Claude Code telemetry: ' + change + ' in ' + str(path))
        return
    if not missing:
        print('Claude Code telemetry: already set in ' + str(path))
        return
    env.update(dict.fromkeys(missing, '1'))
    mode = stat.S_IMODE(path.stat().st_mode) if raw is not None else 0o600
    if raw is not None:
        backup(path)
    put(path, json.dumps(data, indent=kit_aws.json_indent(raw)) + '\n', mode, expect=raw)
    print('Claude Code telemetry: added ' + ', '.join(missing) + ' to env in ' + str(path))


try:
    action = sys.argv[1]
    home = Path(os.environ['HOME'])
    kit = Path(os.environ['kit'])
    name = os.environ['name']
    shell = os.environ['shell']
    if not re.fullmatch(r'[a-z][a-z0-9-]{0,31}', name):
        fail('invalid name: use [a-z][a-z0-9-]{0,31}')
    if shell not in ('bash', 'zsh', 'none'):
        fail('shell must be bash, zsh or none')
    profile = home / '.pi/profiles' / name
    target = profile.resolve()
    if target.is_relative_to((home / '.pi/agent').resolve()) or target.is_relative_to(kit.resolve()):
        fail('profile must not be in ~/.pi/agent or the clone')
    if action in ('plan', 'conflict'):
        if os.environ['mode'] == 'new' and (profile.exists() or profile.is_symlink()):
            fail('new profile name already exists')
        if os.environ['mode'] == 'upgrade' and not profile.is_dir():
            fail('upgrade profile does not exist')
    modules = os.environ['modules'].split(',')
    if modules == ['none']:
        modules = []
    aws_names = os.environ['aws_modules'].split(',')
    # The launcher ~/.local/bin/<name> would take the place of the wrapper link confluence-kit or of the command
    # confluence of confluence-cli. The plan is the first helper action, so the refusal comes before the first write.
    if 'confluence' in modules and shell != 'none' and name in ('confluence', 'confluence-kit'):
        fail('the profile name ' + name + ' is a command name of the confluence module; choose another name')
    if 'commandr' in modules and shell != 'none' and name == 'commandr':
        fail('the profile launcher would replace commandr; choose another name')
    manifest = json.loads((kit / 'config/manifest.json').read_text())
    # questions is mandatory; accept its old --with name without installing twice. Only an npm source is a Pi package
    # install: okknow, servr, heliumpublic, confluence, walkr and memory-search are tree packages, the AWS rows come from one git clone, and
    # mcp-codemode has no package (Pi carries the MCP client and codemode).
    specs = ['npm:' + manifest['components'][module]['source']['spec']
             for module in dict.fromkeys([*modules, 'questions'])
             if manifest['components'].get(module, {}).get('source', {}).get('kind') == 'npm']
    # The AWS rows: Pi skills entries into the kit clone, and the plan lines of scripts/kit_aws.py.
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(kit))
    from scripts import kit_aws, kit_commands, kit_skills_off, mcp_to_native, pi_links
    aws_rows = kit_aws.components(manifest)
    if sorted(aws_rows) != sorted(aws_names):
        fail('the AWS rows of install.sh differ from config/manifest.json')
    aws_clone = kit_aws.clone_dir(home, kit_aws.source(aws_rows)[0])
    aws_selected = [module for module in modules if module in aws_rows]
    adopt = os.environ.get('adopt') == 'yes'
    okknow_package = kit / manifest['components']['okknow']['source']['path']
    okknow_script = okknow_package / 'skills/okknow/scripts/okknow'
    okknow_link = home / '.local/bin/okknow'
    # The servr module: one package with the two CLIs servr (the server) and artifactr (the files of the store).
    servr_package = kit / manifest['components']['servr']['source']['path']
    servr_links = {cid: (servr_package / f'skills/{cid}/scripts/{cid}', home / '.local/bin' / cid)
                   for cid in ('servr', 'artifactr')}
    # Commandr is a shell command only. It adds no entry to a Pi profile.
    commandr = manifest['components']['commandr']
    commandr_script = kit / commandr['source']['path'] / commandr['resources']['commands'][0]
    commandr_link = home / '.local/bin/commandr'
    if 'commandr' in modules and not (commandr_script.is_file() and os.access(commandr_script, os.X_OK)):
        fail('missing or not executable: ' + str(commandr_script))
    # The heliumpublic module: one package with the skill and CLI heliumpublic.
    heliumpublic_package = kit / manifest['components']['heliumpublic']['source']['path']
    heliumpublic_script = heliumpublic_package / 'skills/heliumpublic/scripts/heliumpublic'
    heliumpublic_link = home / '.local/bin/heliumpublic'
    # The confluence module: one package with the skill confluence and the wrapper confluence-kit. The kit leaves the
    # name confluence to the command of confluence-cli, which the user installs.
    confluence_package = kit / manifest['components']['confluence']['source']['path']
    confluence_script = confluence_package / 'skills/confluence/scripts/confluence-kit'
    confluence_link = home / '.local/bin/confluence-kit'
    # The memory-search module: the package of the memory chain. Pi loads the tool memory_find and its Pi skill from
    # the package entry; agy gets the agy skill of the package. It has no dependency, so no npm step.
    memory_search_package = kit / manifest['components']['memory-search']['source']['path']
    # The agent-mail module: the package (Pi extension and skill), a command copy beside the kit Betterleaks rules
    # (agent_mail.py reads .gitleaks.toml beside its own file), its link on PATH and a Claude Code plugin with the hooks.
    agent_mail_package = kit / manifest['components']['agent-mail']['source']['path']
    agent_mail_copy = home / '.local/share/tenant-pi/agent-mail'
    agent_mail_files = {agent_mail_copy / 'agent_mail.py': agent_mail_package / 'agent_mail.py',
                        agent_mail_copy / '.gitleaks.toml': kit / '.gitleaks.toml'}
    agent_mail_link = home / '.local/bin/agent_mail.py'
    herdr_role_set_script = kit / 'packages/tenantext/skills/herdr/scripts/role_set.py'
    herdr_role_set_link = home / '.local/bin/herdr-role-set'
    herdr_place_script = kit / 'packages/tenantext/skills/herdr/scripts/place.py'
    herdr_place_link = home / '.local/bin/herdr-place'
    herdr_cli_links = {link: script for link, script in ((herdr_role_set_link, herdr_role_set_script),
                                                         (herdr_place_link, herdr_place_script)) if script.is_file()}
    # The Pi commands of the herdr skill: Pi names a prompt after its file, so each command gets a link under its plain
    # name and one under the name of the Claude Code plugin, tenantext:<command>. Pi loads one prompt for each real file,
    # so the plain name links to the file of the skill and the plugin name to the copy in shared/commands, which a Pi-only
    # tree also has; a test of the package keeps the files equal.
    herdr_prompt_links = {profile / 'prompts' / (prefix + command + '.md'): kit / 'packages/tenantext' / folder / (command + '.md')
                          for command in ('handoff_coordinator', 'spawn_agent', 'free-review')
                          for prefix, folder in (('', 'skills/herdr/commands'), ('tenantext:', 'shared/commands'))}
    herdr_link_targets = {**herdr_cli_links, **herdr_prompt_links}
    choice = os.environ['runtime_choice']
    runtime = Path(os.environ['runtime'])
    tenantext_package = kit / 'packages/tenantext'
    pi_modules = pi_links.runtime_modules(runtime)
    launcher = home / '.local/bin' / name
    launcher_mark = '# tenant-pi launcher: ' + name
    # With the okknow CLI link of the kit, the launcher puts its directory at the end of PATH.
    # The same holds for the servr, artifactr, commandr, heliumpublic, confluence-kit, agent_mail.py, Walkr and Herdr command links of the kit, which are in the same directory.
    walkr_link = home / '.local/bin/walkr-compare'

    def links_to(link, script):
        # A link that resolves to the script. A link loop or another resolution error is no match: Python 3.12
        # raises RuntimeError on a loop, later versions OSError in strict mode only.
        try:
            return link.is_symlink() and link.resolve() == script.resolve()
        except (OSError, RuntimeError):
            return False

    okknow_path = ['export PATH="$PATH":' + shlex.quote(str(okknow_link.parent))] if (
        links_to(okknow_link, okknow_script)
        or any(links_to(link, script) for script, link in servr_links.values())
        or links_to(commandr_link, commandr_script)
        or links_to(heliumpublic_link, heliumpublic_script)
        or links_to(confluence_link, confluence_script)
        or links_to(agent_mail_link, agent_mail_copy / 'agent_mail.py')
        or links_to(walkr_link, kit / 'packages/walkr/src/walkr-compare.js')
        or any(links_to(link, script) for link, script in herdr_cli_links.items())) else []
    # Only the first argument is an option of the launcher. --setup opens the installer of this kit for this profile;
    # the upgrade reads the runtime from the launcher. Without a later --shell, it passes the shell of this run, so the
    # screen opens with no shell question. --help or -h prints the kit part, and the help of the runtime follows.
    # scripts/kit_inventory.py (launcher_state) checks the setup and account lines for an upgrade.
    installer = shlex.quote(str(kit / 'install.sh'))
    launcher_case = ['case ${1-} in',
        '  --setup)',
        '    shift',
        '    [ -r ' + installer + ' ] || { echo ' + shlex.quote(name + ': cannot read the installer ' + str(kit / 'install.sh')) + ' >&2; exit 1; }',
        '    for arg in "$@"; do [ "$arg" = --shell ] && exec /bin/sh ' + installer + ' --upgrade ' + name + ' "$@"; done',
        '    exec /bin/sh ' + installer + ' --upgrade ' + name + ' --shell ' + shell + ' "$@" ;;',
        '  account)',
        '    shift',
        '    exec node ' + shlex.quote(str(kit / 'packages/tenantext/scripts/account.mjs')) + ' ' + shlex.quote(str(runtime)) + ' ' + name + ' "$@" ;;',
        '  --help | -h)',
        '    printf \'%s\\n\' ' + ' '.join(shlex.quote(line) for line in (
            'tenant-pi profile: ' + name, '  kit:      ' + str(kit), '  runtime:  ' + choice,
            '  --setup   open the installer screen and', '            change the settings of this profile',
            '  account   sign in to Claude, Codex or Antigravity; switch Claude or Codex accounts (account help)', '')) + ' ;;',
        'esac']
    chat_extension = r'''# Keep Pi's help, metadata and commands that need the first argument unchanged.
case ${1-} in
  --help|-h|--version|-v|--list-models|auth|install|uninstall|remove|update|list|\
  config|doctor|mcp) ;;
  *)
    tenant_chat_extension=${HERDR_APP_HOME:-"$HOME/.config/herdr-app"}/mods/chat-pane/pi-session.js
    tenant_chat_missing() {
      while [ "$#" -gt 0 ]; do
        case $1 in
          --) break ;;
          --extension|-e)
            [ "$#" -ge 2 ] || break
            case $2 in
              "~/"*) [ "$HOME/${2#\~/}" -ef "$tenant_chat_extension" ] && return 1 ;;
              *) [ "$2" -ef "$tenant_chat_extension" ] && return 1 ;;
            esac
            shift ;;
        esac
        shift
      done
      return 0
    }
    if [ -n "${HC_TERMINAL_ID-}" ] && [ -f "$tenant_chat_extension" ] && [ -r "$tenant_chat_extension" ] &&
       tenant_chat_missing "$@"; then
      set -- --extension "$tenant_chat_extension" "$@"
    fi ;;
esac'''
    launch_text = '\n'.join(['#!/bin/sh', launcher_mark, '# tenant-pi runtime: ' + choice,
        'export PI_CODING_AGENT_DIR=' + shlex.quote(str(profile)),
        'unset PI_CODING_AGENT_SESSION_DIR',
        kit_commands.path_line(home, runtime), *okknow_path, *launcher_case, chat_extension,
        'if [ -r ' + shlex.quote(str(kit / 'packages/tenantext/skills/herdr/scripts/credsync-launch.sh')) + ' ] && { [ -e .credsync.json ] || [ "${TENANT_CREDSYNC_PID-}" = "$$" ]; }; then',
        '  exec /bin/sh ' + shlex.quote(str(kit / 'packages/tenantext/skills/herdr/scripts/credsync-launch.sh')) + ' ' + shlex.quote(str(runtime)) + ' "$@"',
        'fi',
        'exec ' + shlex.quote(str(runtime)) + ' "$@"', ''])
    if shell == 'none':
        kit_commands.check_isolation(home, profile)
    else:
        startup, changes, conflict, block = kit_commands.plan(home, name, shell, runtime, named=True,
                                                             replace=os.environ['replace'] == 'yes')
        if action == 'conflict':
            sys.exit(10 if conflict else 0)
    settings_path = profile / 'settings.json'
    models_path = profile / 'models.json'
    for path in (settings_path, models_path):
        if path.is_symlink():
            fail('refusing symlink template file: ' + str(path))
    # Substitute after parsing, so quotes and backslashes in clone paths remain valid JSON.
    defaults = json.loads((kit / 'config/settings.example.json').read_text())
    defaults['packages'] = [item.replace('{kit}', str(kit)) for item in defaults['packages']]
    settings = json.loads(settings_path.read_text()) if settings_path.exists() else defaults
    before = json.loads(json.dumps(settings))
    # The built-in Pi theme of the template gives the reply colors of the kit: amber headings, violet inline code.
    # An upgrade adds it when the key is absent; a theme that the user set stays.
    theme = settings.setdefault('theme', defaults['theme'])
    packages = settings.setdefault('packages', [])
    if not isinstance(packages, list):
        fail('settings packages must be a list')
    for desired in ([str(kit / 'packages/tenantext')] + ([str(okknow_package)] if 'okknow' in modules else [])
                    + ([str(servr_package)] if 'servr' in modules else [])
                    + ([str(heliumpublic_package)] if 'heliumpublic' in modules else [])
                    + ([str(confluence_package)] if 'confluence' in modules else [])
                    + ([str(memory_search_package)] if 'memory-search' in modules else [])
                    + ([str(agent_mail_package)] if 'agent-mail' in modules else [])):
        found = False
        tail = '/packages/' + Path(desired).name
        for index, entry in enumerate(packages):
            source = entry.get('source') if isinstance(entry, dict) else entry
            # An npm version can end in a path that looks like a kit directory.
            if not isinstance(source, str) or source.startswith('npm:'):
                continue
            resolved = (profile / source).resolve()
            if source == desired or resolved == Path(desired).resolve() or source.rstrip('/').endswith(tail):
                found = True
                if isinstance(entry, dict):
                    entry['source'] = desired
                else:
                    packages[index] = desired
        if not found:
            packages.append(desired)
    legacy_macos = None
    if 'computer-use-macos' in modules and action in ('plan', 'profile'):
        from scripts import kit_inventory
        # Upstream can recursively replace the destination. Grant attribution also needs this bundle name.
        override = os.environ.get('PI_COMPUTER_USE_HELPER_APP_PATH', '').strip(kit_inventory.JS_SPACE)
        if override and (not Path(override).is_absolute() or Path(override).name != 'pi-computer-use.app'):
            fail('PI_COMPUTER_USE_HELPER_APP_PATH must name an absolute path to pi-computer-use.app')
        desktop_path = profile / 'extensions/pi-computer-use.json'
        # check_macos_sources checks the npm path below the profile, including the install destination.
        folder = desktop_path.parent
        if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
            fail('expected a profile directory, not a link or file: ' + str(folder))
        if desktop_path.is_symlink() or (desktop_path.exists() and not desktop_path.is_file()):
            fail('expected a regular file, not a link or special file: ' + str(desktop_path))
        desktop_raw = kit_aws.content(desktop_path)
        desktop = json.loads(desktop_raw.decode('utf-8')) if desktop_raw is not None else {}
        # Upstream reads either the top-level object or its computer_use object, not settings.json.
        values = desktop.get('computer_use', desktop) if isinstance(desktop, dict) else None
        if not isinstance(values, dict):
            fail('expected a desktop settings object in ' + str(desktop_path))
        # Match parseBoolean in the package's src/config.ts. Invalid values select upstream defaults.
        def valid_desktop_boolean(value):
            if isinstance(value, str):
                return value.strip(kit_inventory.JS_SPACE).lower() in (
                    '1', 'true', 'yes', 'on', 'enabled', '0', 'false', 'no', 'off', 'disabled')
            return value in (0, 1)  # JSON booleans and the numbers 0 and 1

        desktop_missing = [key for key in MACOS_DESKTOP_DEFAULTS if not valid_desktop_boolean(values.get(key))]
        for key in desktop_missing:
            values[key] = MACOS_DESKTOP_DEFAULTS[key]
        # JSON.parse rejects a non-finite token anywhere in the file, even in an unrelated key.
        desktop_json = json.dumps(desktop, indent=kit_aws.json_indent(desktop_raw), allow_nan=False) + '\n'
        desktop_component = manifest['components']['computer-use-macos']
        desktop_spec = desktop_component['source']['spec']
        replacement = kit_inventory.npm_parts(desktop_spec)[0]
        kit_inventory.check_macos_sources(before.get('packages', []), profile, desktop_component)
        legacy_macos, _ = kit_inventory.npm_entry(packages, kit_inventory.LEGACY_MACOS_PACKAGE)
        disable_replacement = False
        if legacy_macos is not None and os.environ.get('INSTALL_SKIP_PACKAGES') != '1':
            # A filter on dist/index.js does not match the new entry point. Keep a disabled extension off.
            existing, _ = kit_inventory.npm_entry(packages, replacement)
            disable_replacement = existing is None and not kit_inventory.macos_extension_enabled(legacy_macos, profile)
            if disable_replacement:
                packages.append({'source': 'npm:' + desktop_spec, 'extensions': []})
    adapter_path = profile / 'mcp-adapter.json'
    native_path = profile / 'mcp.json'
    adapter_on = any(map(mcp_to_native.is_adapter, packages))
    convert_mcp = adapter_on or (adapter_path.is_file() and not native_path.exists())
    enable_codemode = convert_mcp or 'mcp-codemode' in modules
    if enable_codemode:
        settings = mcp_to_native.switch_settings(settings)
    aws_lines = kit_aws.pi_skills(settings, aws_clone, aws_rows, aws_selected, adopt, profile)
    changed = before != settings
    models = (kit / 'config/models.example.json').read_text()
    # Claude Code gets the skills that the manifest declares for the package, not each folder with a SKILL.md.
    folder = home / '.claude/skills'
    # The Claude Code steps of the full edition (claude_edition of the shell part); the core edition has none.
    claude_edition = os.environ.get('claude_edition') == 'yes'
    skills = [kit / 'packages/tenantext' / item for component in manifest['components'].values()
              if component['source'] == {'kind': 'tree', 'path': 'packages/tenantext'}
              for item in component['resources']['skills']]
    if 'okknow' in modules:
        skills += [okknow_package / item for item in manifest['components']['okknow']['resources']['skills']]
    if 'servr' in modules:
        skills += [servr_package / item for cid in ('servr', 'artifactr')
                   for item in manifest['components'][cid]['resources']['skills']]
    if 'heliumpublic' in modules:
        skills += [heliumpublic_package / item for item in manifest['components']['heliumpublic']['resources']['skills']]
    if 'confluence' in modules:
        skills += [confluence_package / item for item in manifest['components']['confluence']['resources']['skills']]
    if 'agent-mail' in modules:
        # Claude Code and agy get the skill; with agy, scripts/kit_agy.py also links its rule and the check rule.
        skills += [agent_mail_package / item for item in manifest['components']['agent-mail']['resources']['skills']]
    # The skills that the Configuratr page turned off for Claude Code get no link (scripts/kit_skills_off.py); a bad
    # record counts as no skill turned off. The agy installer of the full edition reads the same record for agy.
    off_names, off_note = kit_skills_off.read(home)
    off_record = kit_skills_off.path(home)

    def agy_step(step):
        # The kit list of skills for agy: the skills of the Claude Code links above, with a SKILL.md.
        import subprocess
        args = [sys.executable, str(kit / 'scripts/kit_agy.py'), step]
        for skill in skills:
            if (skill / 'SKILL.md').is_file():
                args += ['--skill', str(skill)]
        if 'servr' in modules:
            args.append('--artifactr')
        if 'memory-search' in modules:
            # The agy skill of the memory search; with it, the agy installer of the full edition also links its rule and allow rule.
            args += ['--skill', str(memory_search_package / 'agy-skills/memory-search')]
        if 'walkr' in modules:
            # The Walkr skills of the kit are templates: agy gets links to the copies that the Walkr setup renders.
            args.append('--walkr')
        if 'mcp-codemode' in modules:
            # The codemode server of agy reaches the servers of <profile>/mcp.json that its list file names.
            args += ['--mcp-codemode', str(profile)]
        done = subprocess.run(args, capture_output=True, text=True)
        sys.stderr.write(done.stderr)
        for line in done.stdout.splitlines():
            print(line if line.startswith('agy:') else 'agy: ' + line)
        if done.returncode:
            fail('scripts/kit_agy.py ' + step + ' exited ' + str(done.returncode))

    def okknow_link_state():
        # Make or replace only a link of this kit; keep another okknow command.
        if not okknow_link.exists() and not okknow_link.is_symlink():
            return None
        if okknow_link.is_symlink() and (not okknow_link.exists() or okknow_link.resolve().is_relative_to(kit.resolve())):
            return None
        return 'skipped: ' + str(okknow_link) + ' exists and is not a link of this kit'

    def cli_link_state(link):
        # Make or replace only a link of this kit; keep another command.
        if not link.exists() and not link.is_symlink():
            return None
        if link.is_symlink() and (not link.exists() or link.resolve().is_relative_to(kit.resolve())):
            return None
        return 'skipped: ' + str(link) + ' exists and is not a link of this kit'

    def heliumpublic_link_state():
        # Make or replace only a link of this kit; keep another heliumpublic command.
        if not heliumpublic_link.exists() and not heliumpublic_link.is_symlink():
            return None
        if heliumpublic_link.is_symlink() and (not heliumpublic_link.exists() or heliumpublic_link.resolve().is_relative_to(kit.resolve())):
            return None
        return 'skipped: ' + str(heliumpublic_link) + ' exists and is not a link of this kit'

    def confluence_link_state():
        # Make or replace only a link of this kit; keep another confluence-kit command.
        if not confluence_link.exists() and not confluence_link.is_symlink():
            return None
        if confluence_link.is_symlink() and (not confluence_link.exists() or confluence_link.resolve().is_relative_to(kit.resolve())):
            return None
        return 'skipped: ' + str(confluence_link) + ' exists and is not a link of this kit'

    def agent_mail_link_state():
        # Make or replace only a link to the command copy or into this kit (also dangling); keep another command.
        link = agent_mail_link
        if not link.exists() and not link.is_symlink():
            return None
        if link.is_symlink() and (not link.exists() or link.resolve() == (agent_mail_copy / 'agent_mail.py').resolve()
                                  or link.resolve().is_relative_to(kit.resolve())):
            return None
        return 'skipped: ' + str(link) + ' exists and is not a link of this kit'

    def agent_mail_changes():
        # The files of the command copy that differ from the kit: the run writes only these.
        return [dest for dest, src in agent_mail_files.items()
                if dest.is_symlink() or not dest.is_file() or dest.read_bytes() != src.read_bytes()]

    def herdr_skill(folder):
        # The files of a Herdr skill (in a kit or an installed skill copy): its SKILL.md with the name herdr and its scripts.
        try:
            head = (folder / 'SKILL.md').read_text(encoding='utf-8').split('\n---', 1)[0]
        except (OSError, UnicodeDecodeError):
            return False
        return '\nname: herdr\n' in head + '\n' and all((folder / 'scripts' / name).is_file()
                                                       for name in ('_common.py', 'role_set.py', 'spawn.py'))

    def other_kit_link(link):
        # The core edition uses its own copy: a link to the same file of another kit (a full one, or an older one
        # without marker files) can start other harnesses, so the core replaces it. The resolved target decides, through
        # each link on the way (also the installed skill path that the skill installer gives): it is that file of a
        # folder with the files of a Herdr skill. A link to another file, at a lookalike path too, or a dangling link stays.
        target = herdr_link_targets.get(link)
        if claude_edition or target is None or not link.is_symlink():
            return False
        try:
            given = link.resolve(strict=True)
        except (OSError, RuntimeError):
            return False
        skill_root = kit / 'packages/tenantext/skills/herdr'
        tail = (target.relative_to(skill_root) if target.is_relative_to(skill_root)
                else target.relative_to(kit / 'packages/tenantext')).parts
        if given.parts[-len(tail):] != tail:
            return False
        root = given.parents[len(tail) - 1]
        # The copy of the Pi commands in packages/tenantext/shared belongs to the skill in packages/tenantext/skills/herdr.
        return herdr_skill(root.parent / 'skills/herdr' if root.name == 'shared' and root.parent.name == 'tenantext'
                           else root)

    def herdr_link_state(link):
        # Make or replace only a link into this kit (also dangling), in the core also a link of another kit
        # (other_kit_link); keep another command, prompt or link.
        if not link.exists() and not link.is_symlink():
            return None
        if link.is_symlink():
            try:
                if link.resolve().is_relative_to(kit.resolve()):
                    return None
            except (OSError, RuntimeError):
                pass
            if other_kit_link(link):
                return None
        return 'skipped: ' + str(link) + ' exists and is not a link of this kit'

    def herdr_prompts_state():
        # The Pi command links go only into a missing prompts folder or a folder inside the profile; another path
        # (a file, a dangling link or a link out of the profile) stays as it is.
        prompts = profile / 'prompts'
        if not prompts.exists() and not prompts.is_symlink():
            return None
        try:
            if prompts.is_dir() and prompts.resolve().is_relative_to(profile.resolve()):
                return None
        except (OSError, RuntimeError):
            pass
        return 'skipped: ' + str(prompts) + ' is not a folder of the profile, so no Pi command link'
    def convert_step(*extra):
        import subprocess
        done = subprocess.run([sys.executable, str(kit / 'scripts/mcp_to_native.py'), '--profile', str(profile), *extra],
                              capture_output=True, text=True)
        for line in done.stdout.splitlines():
            print('mcp-codemode: ' + line)
        sys.stderr.write(done.stderr)
        if done.returncode:
            fail('scripts/mcp_to_native.py exited ' + str(done.returncode) + '; see docs/guides/modules.md#mcp-with-codemode')

    def claude_links():
        # Replace a broken link or a link into this clone; keep a link to another skill source.
        names = [skill.name for skill in skills]
        for skill_name in names:
            if names.count(skill_name) > 1:
                fail('two declared skills have the name ' + skill_name + '; one Claude skill link cannot carry both')
        for skill in skills:
            dest = folder / skill.name
            if not (skill / 'SKILL.md').is_file():
                yield skill, dest, 'warning: the manifest declares ' + str(skill) + ' but it has no SKILL.md; no link'
            elif skill.name in off_names['claude']:
                # An off skill: no new link, and its place stays as it is.
                yield skill, dest, ('off: ' + skill.name + ' (turned off for Claude Code in ' + str(off_record)
                                    + '); no link')
            elif not dest.exists() and not dest.is_symlink():
                yield skill, dest, None
            elif dest.is_symlink() and (not dest.is_dir() or dest.resolve().is_relative_to(kit.resolve())):
                yield skill, dest, None
            elif dest.is_symlink():
                yield skill, dest, 'skipped: ' + str(dest) + ' links to another place: ' + str(dest.resolve())
            else:
                yield skill, dest, 'skipped: ' + str(dest) + ' exists and is not a link'
    if action == 'plan':
        print('profile: ' + name + '\npath: ' + str(profile))
        print('runtime: ' + choice + ' (' + str(runtime) + ')')
        print('launch: ' + shlex.quote(str(launcher)) if shell != 'none' else 'launch: PI_CODING_AGENT_DIR=' + shlex.quote(str(profile)) + ' ' + shlex.quote(str(runtime)))
        if shell != 'none':
            print('alias: ' + name + '\nlauncher: ' + str(launcher) + '\nstartup: ' + str(startup))
            print('pi: ' + str(launcher) + '\npi-core: ' + str(runtime) + ' with ' + str(home / '.pi/core'))
            print(block, end='')
        else:
            print('alias: none (shell setup disabled)\nstartup: none')
        if shutil.which('herdr'):
            print('herdr: Pi integration in ' + str(profile / 'extensions'))
        for link in herdr_cli_links:
            print('herdr: CLI link ' + str(link) + (' (' + herdr_link_state(link) + ')' if herdr_link_state(link) else ''))
        if herdr_prompts_state():
            print('herdr: Pi command links (' + herdr_prompts_state() + ')')
        else:
            for link in herdr_prompt_links:
                print('herdr: Pi command link ' + str(link) + (' (' + herdr_link_state(link) + ')' if herdr_link_state(link) else ''))
        for line in pi_links.format_lines(pi_links.plan_links(pi_modules, tenantext_package),
                                          modules=pi_modules, runtime=runtime):
            print(line)
        if settings_path.exists() and changed:
            print('Proposed settings.json change:')
            for key in ('theme', 'packages', 'skills', 'extensions', 'defaultTools'):
                if before.get(key) != settings.get(key):
                    print(key + ':')
                    print('- ' + json.dumps(before.get(key), ensure_ascii=True))
                    print('+ ' + json.dumps(settings.get(key), ensure_ascii=True))
        if theme != defaults['theme']:
            print('theme: ' + json.dumps(theme, ensure_ascii=True) + ' stays (a value of the profile); the kit theme is '
                  + json.dumps(defaults['theme']))
        for spec in specs:
            print('install module: ' + spec)
        if enable_codemode:
            print('mcp-codemode: servers from ' + str(native_path) + '; no adapter package in settings; defaultTools ' + json.dumps(settings['defaultTools']))
            if convert_mcp:
                convert_step('--dry-run')
            if os.environ['dry_run'] == 'yes':
                mcp_to_native.remove_adapter_npm(profile, dry_run=True)
            else:
                print('mcp-codemode: after the installs, back up and remove unused adapter files from the profile npm folder')
        if 'computer-use-macos' in modules:
            print('desktop: ' + str(desktop_path) + ' (keep valid values; use defaults for missing or invalid keys: '
                  + (', '.join(key + '=' + json.dumps(values[key]) for key in sorted(desktop_missing)) or 'none') + ')')
            print('desktop: setup can replace pi-computer-use.app; no helper start or macOS grants during install')
            if legacy_macos is not None:
                print('desktop: back up settings.json and remove npm:' + kit_inventory.LEGACY_MACOS_PACKAGE
                      + ' after installing the replacement; keep the old settings block')
                if disable_replacement:
                    print('desktop: leave the replacement disabled because the old filter disables it or is unclear')
        if 'walkr' in modules:
            # Walkr has its own installer for the skills and the Pi prompts; the kit runs it after the profile step.
            print('walkr: package ' + str(kit / manifest['components']['walkr']['source']['path'])
                  + ' (its setup writes the Walkr skills to ' + ('~/.claude, ' if claude_edition else '')
                  + '~/.codex and ~/.agents, and the prompts to the profile)')
            if (kit / 'packages/walkr/app/package.json').is_file():
                print('walkr: app build (runs walkr build into packages/walkr/app/build/ when Node 24 and npm are available; keeps the classic page otherwise)')
        if 'memory' in modules:
            print('memory: package ' + str(kit / 'packages/memory')
                  + ' (npm ci installs its dependencies; servr start runs it as the section /memory/)')
        if 'memory-search' in modules:
            print('memory-search: package ' + str(memory_search_package)
                  + ' (Pi loads the tool memory_find and its skill; the tool uses the memory stores of the profile)')
        if 'okknow' in modules:
            print('okknow: package ' + str(okknow_package))
            print('okknow: CLI link ' + str(okknow_link) + (' (' + okknow_link_state() + ')' if okknow_link_state() else ''))
            import subprocess
            saved = subprocess.run([sys.executable, str(okknow_script), 'origin'], capture_output=True, text=True)
            if os.environ.get('OKKNOW_ORIGIN'):
                print('okknow: origin ' + os.environ['OKKNOW_ORIGIN'] + ' (from OKKNOW_ORIGIN; the probe sends no credentials)')
            elif saved.returncode == 0:
                print('okknow: origin ' + saved.stdout.strip() + ' (kept from the user config)')
            else:
                print('okknow: origin: the setup wizard asks for it')
            print('okknow: MCP server okknow in ' + str(native_path))
        if 'servr' in modules:
            print('servr: package ' + str(servr_package))
            for cid, (_, link) in servr_links.items():
                print(cid + ': CLI link ' + str(link) + (' (' + cli_link_state(link) + ')' if cli_link_state(link) else ''))
            if (servr_package / 'app/package.json').is_file():
                print('servr: app build (runs servr build into ~/.local/share/tenant-servr/app/ when Node 24 and npm are available; keeps classic pages otherwise)')
        if 'commandr' in modules:
            reason = cli_link_state(commandr_link)
            print('commandr: CLI link ' + str(commandr_link) + (' (' + reason + ')' if reason else ''))
        if 'heliumpublic' in modules:
            print('heliumpublic: package ' + str(heliumpublic_package))
            print('heliumpublic: CLI link ' + str(heliumpublic_link)
                  + (' (' + heliumpublic_link_state() + ')' if heliumpublic_link_state() else ''))
        if 'confluence' in modules:
            print('confluence: package ' + str(confluence_package))
            print('confluence: wrapper link ' + str(confluence_link)
                  + (' (' + confluence_link_state() + ')' if confluence_link_state() else '')
                  + '; you install the confluence command (npm package confluence-cli) yourself')
        if 'agent-mail' in modules:
            print('agent-mail: package ' + str(agent_mail_package)
                  + ' (Pi loads its extension, which adds one line when agent mail waits, and its skill)')
            changes = agent_mail_changes()
            print('agent-mail: command copy ' + str(agent_mail_copy) + ' with the kit Betterleaks rules .gitleaks.toml'
                  + (' (writes ' + ', '.join(dest.name for dest in changes) + ')' if changes else ' (unchanged)'))
            print('agent-mail: CLI link ' + str(agent_mail_link)
                  + (' (' + agent_mail_link_state() + ')' if agent_mail_link_state() else ''))
            if claude_edition and (home / '.claude').is_dir() and (agent_mail_package / 'claude-code').is_dir():
                print('agent-mail: Claude Code plugin agent-mail@agent-mail with the check hooks'
                      + (' (install from ' + str(agent_mail_package) + ' when absent, else update)'
                         if shutil.which('claude') else ' skipped: no claude command on PATH'))
        if 'agy' in modules:
            # The lines of the agy step; the step writes only when <home>/.gemini/config exists.
            agy_step('plan')
        if os.environ.get('dummies') == 'yes':
            print('DUMMIES: on for Pi, shared by all profiles of this user; autostart block in the instruction file of the profile, else a new AGENTS.md')
        for line in aws_lines + kit_aws.plan_lines(home, profile, aws_rows, modules, os.environ.get('claude_aws') == 'yes',
                                                   adopt, skills=False):
            print(line)
        if claude_edition and 'computer-use' in modules and (home / '.claude').is_dir() and shutil.which('claude'):
            print('Claude Code plugin: ' + PLUGIN + (' (chosen)' if os.environ.get('plugin') == 'yes'
                                                      else ' (not chosen; --claude-plugin or a yes in a terminal is the yes)'))
        if claude_edition and (home / '.claude').is_dir() and (kit / 'packages/tenantext/claude-code').is_dir():
            print('Claude Code plugin: ' + TENANTEXT_PLUGIN
                  + (' (install from ' + str(kit / 'packages/tenantext') + ' when absent, else update)'
                     if shutil.which('claude') else ' skipped: no claude command on PATH'))
            if shutil.which('claude'):
                claude_telemetry(home / '.claude/settings.json', plan=True)
        if claude_edition and ((home / '.claude').is_dir() or 'walkr' in modules):
            found = list(claude_links())
            links = [dest.name for _, dest, skipped in found if not skipped]
            print('Claude skill links: ' + str(len(links)) + '\ntarget: ' + str(folder))
            for link in links:
                print('link: ' + link)
            if off_note:
                print(off_note)
            for _, _, skipped in found:
                if skipped and skipped.startswith('off: '):
                    print(skipped)
    elif action == 'profile':
        os.umask(0o077)
        profile.mkdir(parents=True, exist_ok=True)
        for line in aws_lines:
            print(line)
        # The switch backs up the profile before its first change, so it comes before the settings write.
        if convert_mcp:
            convert_step()
        if 'computer-use-macos' in modules and desktop_missing:
            desktop_path.parent.mkdir(exist_ok=True)
            if desktop_raw is not None:
                backup(desktop_path)
            put(desktop_path, desktop_json, expect=desktop_raw)
        if settings_path.exists() and (changed or legacy_macos is not None):
            backup(settings_path)
        if not settings_path.exists() or changed:
            put(settings_path, json.dumps(settings, indent=2) + '\n')
        if not models_path.exists():
            put(models_path, models)
        import subprocess
        env = dict(os.environ, PI_CODING_AGENT_DIR=str(profile))
        env.pop('PI_CODING_AGENT_SESSION_DIR', None)
        env['PATH'] = str(runtime.parent) + os.pathsep + env.get('PATH', '')
        # Offline qualification checks loading separately with a local package fixture.
        if os.environ.get('INSTALL_SKIP_PACKAGES') != '1':
            for spec in specs:
                print('Installing: ' + spec, flush=True)
                subprocess.run([str(runtime), 'install', spec], env=env, check=True)
                if legacy_macos is not None and spec == 'npm:' + desktop_spec:
                    # Pi matches npm packages by name. Installing a different name leaves the old one active.
                    old = 'npm:' + kit_inventory.LEGACY_MACOS_PACKAGE
                    print('Removing: ' + old, flush=True)
                    subprocess.run([str(runtime), 'remove', old], env=env, check=True)
        if enable_codemode:
            # An install can bring back the adapter. Check the final npm tree and clean it up last.
            mcp_to_native.remove_adapter_npm(profile)
    elif action == 'claude-telemetry':
        claude_telemetry(home / '.claude/settings.json', plan=False)
    elif action == 'links':
        folder.mkdir(parents=True, exist_ok=True)
        if off_note:
            print(off_note, file=sys.stderr)
        for skill, dest, skipped in claude_links():
            if skipped:
                print(skipped, file=sys.stderr)
                continue
            if dest.is_symlink():
                dest.unlink()
            dest.symlink_to(skill)
            print('link:    ' + str(dest))
    elif action == 'okknow-cli':
        state = okknow_link_state()
        if state:
            print(state, file=sys.stderr)
        else:
            okknow_link.parent.mkdir(parents=True, exist_ok=True)
            if okknow_link.is_symlink():
                okknow_link.unlink()
            okknow_link.symlink_to(okknow_script)
            print('okknow:  ' + str(okknow_link))
        found = shutil.which('okknow')
        if not found or Path(found).resolve() != okknow_script.resolve():
            print('okknow:  ' + ('the okknow on PATH is ' + found if found else str(okknow_link.parent) + ' is not on PATH')
                  + '; the profile launcher adds ' + str(okknow_link.parent) + ' at the end of PATH')
    elif action in ('servr-cli', 'commandr-cli'):
        commands = servr_links if action == 'servr-cli' else {'commandr': (commandr_script, commandr_link)}
        for cid, (script, link) in commands.items():
            state = cli_link_state(link)
            if state:
                print(state, file=sys.stderr)
                continue
            link.parent.mkdir(parents=True, exist_ok=True)
            if link.is_symlink():
                link.unlink()
            link.symlink_to(script)
            print(cid + ': ' + str(link))
    elif action == 'heliumpublic-cli':
        state = heliumpublic_link_state()
        if state:
            print(state, file=sys.stderr)
        else:
            heliumpublic_link.parent.mkdir(parents=True, exist_ok=True)
            if heliumpublic_link.is_symlink():
                heliumpublic_link.unlink()
            heliumpublic_link.symlink_to(heliumpublic_script)
            print('heliumpublic: ' + str(heliumpublic_link))
    elif action == 'confluence-link':
        state = confluence_link_state()
        if state:
            print(state, file=sys.stderr)
        else:
            confluence_link.parent.mkdir(parents=True, exist_ok=True)
            if confluence_link.is_symlink():
                confluence_link.unlink()
            confluence_link.symlink_to(confluence_script)
            print('confluence: ' + str(confluence_link))
        if not shutil.which('confluence'):
            print('confluence: no confluence command on PATH; install it with: npm install -g confluence-cli@2.31.6')
    elif action == 'agent-mail-cli':
        # The command copy beside the kit Betterleaks rules, then the link on PATH. A repeat run writes nothing.
        if agent_mail_copy.is_symlink() or (agent_mail_copy.exists() and not agent_mail_copy.is_dir()):
            fail('refusing ' + str(agent_mail_copy) + ': it is not a folder')
        agent_mail_copy.mkdir(parents=True, exist_ok=True)
        for dest in agent_mail_changes():
            if dest.is_symlink():
                fail('refusing a symlink ' + str(dest))
            put(dest, agent_mail_files[dest].read_text(), 0o755 if dest.suffix == '.py' else 0o644)
            print('agent-mail: ' + str(dest))
        state = agent_mail_link_state()
        if state:
            print(state, file=sys.stderr)
        elif not (agent_mail_link.is_symlink() and agent_mail_link.resolve() == (agent_mail_copy / 'agent_mail.py').resolve()):
            agent_mail_link.parent.mkdir(parents=True, exist_ok=True)
            if agent_mail_link.is_symlink():
                agent_mail_link.unlink()
            agent_mail_link.symlink_to(agent_mail_copy / 'agent_mail.py')
            print('agent-mail: ' + str(agent_mail_link))
    elif action == 'herdr-links':
        links = list(herdr_cli_links.items())
        if herdr_prompts_state():
            print(herdr_prompts_state(), file=sys.stderr)
        else:
            links += list(herdr_prompt_links.items())
        for link, target in links:
            state = herdr_link_state(link)
            if state:
                print(state, file=sys.stderr)
                continue
            link.parent.mkdir(parents=True, exist_ok=True)
            if link.is_symlink():
                link.unlink()
            link.symlink_to(target)
            print('herdr:   ' + str(link))
    elif action == 'tenantext-links':
        entries = pi_links.plan_links(pi_modules, tenantext_package)
        pi_links.apply_plan(entries)
        for line in pi_links.format_lines(entries, modules=pi_modules, runtime=runtime, applied=True):
            print(line)
    elif action == 'agy':
        agy_step('apply')
    elif action == 'okknow-mcp':
        # Only the command of a header helper enters the file, never a credential.
        import subprocess
        command = str(okknow_link) if not okknow_link_state() else str(okknow_script)
        done = subprocess.run([sys.executable, str(okknow_script), 'origin'], capture_output=True, text=True)
        if done.returncode:
            print('okknow:  no origin configured, so no MCP entry; run okknow setup, then install.sh again')
            sys.exit(0)
        header = '!' + shlex.quote(command) + ' auth-header'
        entry = {'type': 'http', 'url': done.stdout.strip() + '/mcp', 'headers': {'Authorization': header},
                 'timeout': 60, 'exposure': 'codemode'}
        data, servers = kit_aws.read_servers(native_path)
        old = servers.get('okknow')
        ours = isinstance(old, dict) and str(old.get('headers', {}).get('Authorization', '')).endswith(' auth-header')
        if old == entry:
            print('okknow:  MCP entry okknow unchanged')
        elif old is not None and not ours:
            print('skipped: ' + str(native_path) + ' has its own okknow entry', file=sys.stderr)
        else:
            if native_path.exists():
                backup(native_path)
            servers['okknow'] = entry
            put(native_path, json.dumps(data, indent=2) + '\n')
            print('okknow:  MCP entry okknow in ' + str(native_path))
        # Remove only the matching old kit entry, after the native write succeeds.
        if servers.get('okknow') == entry and adapter_path.is_file() and not adapter_path.is_symlink():
            legacy, previous = kit_aws.read_servers(adapter_path)
            if previous.get('okknow') == {'type': 'http', 'url': entry['url'], 'headers': entry['headers'],
                                         'lifecycle': 'lazy', 'requestTimeoutMs': 60000}:
                backup(adapter_path)
                del previous['okknow']
                put(adapter_path, json.dumps(legacy, indent=2) + '\n')
    elif action == 'plugin':
        # Compare the installed Claude Code plugin with the kit pin; report a difference, never hide it.
        import subprocess
        claude_env = {k: v for k, v in os.environ.items() if k != 'CLAUDE_CONFIG_DIR'}
        pin = manifest['components']['computer-use']['source']['spec'].rsplit('@', 1)[1]
        listed = subprocess.run(['claude', 'plugin', 'list', '--json'], capture_output=True, text=True, env=claude_env)
        if listed.returncode:
            fail('`claude plugin list --json` exited ' + str(listed.returncode) + '; kit pin ' + pin)
        try:
            items = json.loads(listed.stdout)
            entry = next((item for item in items if item['id'] == PLUGIN), None)
        except (ValueError, TypeError, KeyError) as error:
            fail('cannot parse `claude plugin list --json` (' + type(error).__name__ + ': ' + str(error)
                 + '); kit pin ' + pin)
        version = None if entry is None else entry.get('version')
        if entry is None:
            print('plugin:  ' + PLUGIN + ' is not in `claude plugin list`; kit pin ' + pin)
        elif not isinstance(version, str):
            fail(PLUGIN + ' in `claude plugin list --json` has no version; kit pin ' + pin)
        elif version == pin:
            print('plugin:  ' + PLUGIN + ' ' + version + ' equals the kit pin')
        else:
            print('plugin:  ' + PLUGIN + ' ' + version + ' differs from the kit pin ' + pin
                  + '; see docs/guides/modules.md#computer-use')
    elif action in ('tenantext-plugin', 'agent-mail-plugin'):
        # A kit plugin for the user: add the marketplace and install the plugin when absent, else update both.
        import subprocess
        claude_env = {k: v for k, v in os.environ.items() if k != 'CLAUDE_CONFIG_DIR'}
        plugin_id, plugin_source = ((TENANTEXT_PLUGIN, kit / 'packages/tenantext') if action == 'tenantext-plugin'
                                    else ('agent-mail@agent-mail', agent_mail_package))

        def claude(*args):
            done = subprocess.run(['claude', *args], env=claude_env)
            if done.returncode:
                fail('`claude ' + ' '.join(args) + '` exited ' + str(done.returncode))

        def listed(*args):
            done = subprocess.run(['claude', *args, '--json'], capture_output=True, text=True, env=claude_env)
            if done.returncode:
                fail('`claude ' + ' '.join(args) + ' --json` exited ' + str(done.returncode))
            try:
                items = json.loads(done.stdout)
                return [item for item in items if isinstance(item, dict)]
            except (ValueError, TypeError) as error:
                fail('cannot parse `claude ' + ' '.join(args) + ' --json` (' + type(error).__name__ + ')')

        market = plugin_id.split('@')[1]
        known = any(item.get('name') == market for item in listed('plugin', 'marketplace', 'list'))
        installed = any(item.get('id') == plugin_id and item.get('scope') == 'user'
                        for item in listed('plugin', 'list'))
        # A marketplace of the user keeps its source; the update reads it again.
        if not known:
            claude('plugin', 'marketplace', 'add', str(plugin_source))
        elif installed:
            claude('plugin', 'marketplace', 'update', market)
        if installed:
            claude('plugin', 'update', plugin_id, '--scope', 'user')
            print('plugin:  ' + plugin_id + ' updated')
        else:
            claude('plugin', 'install', plugin_id, '--scope', 'user')
            print('plugin:  ' + plugin_id + ' installed for the user')
    elif action == 'alias' and shell != 'none':
        if conflict and os.environ['replace'] != 'yes':
            fail('new conflict for ' + name + ' since approval')
        kit_commands.apply({launcher: launch_text, **changes})
    if action == 'alias':
        print('profile: ' + str(profile))
        print('alias: ' + (name + ', pi, pi-core' if shell != 'none' else 'none'))
        print('startup: ' + (str(startup) if shell != 'none' else 'none'))
        if shell != 'none':
            print('Open a new interactive ' + shell + ' shell to load the aliases.')
except Exception as error:
    print('install: ' + str(error), file=sys.stderr)
    sys.exit(2)
PY
}
# The Claude Code plugin needs its own yes; --yes does not give it. Without a terminal, no plugin. The choice writes
# nothing, so it comes before the plan and the dry-run exit.
case ,$modules, in
  *,computer-use,*)
    if [ "$claude_edition" != yes ] || [ ! -d "$HOME/.claude" ]; then
      plugin=
    elif ! command -v claude >/dev/null 2>&1; then
      echo "plugin:  no claude command on PATH, so no Claude Code plugin"
      plugin=
    elif [ -z "$plugin" ]; then
      # A subshell: a failed redirection of a special built-in would end this shell.
      if (true <"${INSTALL_TEST_TTY:-/dev/tty}") 2>/dev/null; then
        ask_yes_no "Install the Claude Code plugin computer-use-linux too? Each new Claude Code session then gets the desktop tools. [yes/no]:"
        plugin=$answer
      else
        echo "plugin:  no terminal and no --claude-plugin, so no Claude Code plugin"
      fi
    fi ;;
  *) plugin= ;;
esac
# The AWS rows of this run. One yes covers the Claude Code plugins of all of them, as for the plugin above:
# --claude-aws or a yes in a terminal; --yes does not give it, and without a terminal there is none.
aws_chosen=
for row in $(printf '%s\n' "$aws_modules" | tr , ' '); do
  case ,$modules, in *,"$row",*) aws_chosen=$aws_chosen${aws_chosen:+,}$row ;; esac
done
# Decide on the kit plugin before approval. Walkr can create ~/.claude later in this run.
# The core edition has no Claude Code step (claude_edition): no telemetry, no plugin and no AWS plugin question.
claude_setup=yes
if [ "$claude_edition" != yes ]; then
  claude_setup=no
  claude_aws=
elif [ ! -d "$HOME/.claude" ]; then
  claude_setup=no
  echo 'Claude Code telemetry: skipped: no ~/.claude directory'
  claude_aws=
elif ! command -v claude >/dev/null 2>&1; then
  claude_setup=no
  echo 'Claude Code telemetry: skipped: no claude command on PATH'
  [ -z "$aws_chosen$claude_aws" ] || echo "claude-aws: no claude command on PATH, so no Claude Code AWS plugins"
  claude_aws=
elif [ -z "$claude_aws" ] && [ -n "$aws_chosen" ]; then
  if (true <"${INSTALL_TEST_TTY:-/dev/tty}") 2>/dev/null; then
    ask_yes_no "Install the Claude Code plugins of the AWS rows $aws_chosen too, from a folder marketplace at the kit clone? The kit also adds deniedMcpServers entries to ~/.claude/settings.json. They turn off each server with the command of a plugin aws-mcp server, also a server of yours. One yes covers all of them. [yes/no]:"
    claude_aws=$answer
  else
    echo "claude-aws: no terminal and no --claude-aws, so no Claude Code AWS plugins"
  fi
fi
[ "$claude_aws" = yes ] || claude_aws=
helper plan || exit 2
# --dry-run: the plan of the choices, then exit 0 before the conflict question, the approval and the first write.
if [ "$dry_run" = yes ]; then
  if helper conflict; then :; else
    status=$?
    [ "$status" -eq 10 ] || exit "$status"
    if [ "$replace" = yes ]; then
      echo "conflict: the run replaces the alias, function or command $name (--replace-alias)"
    else
      echo "conflict: $name is another alias, function or command; the run asks before it replaces it"
    fi
  fi
  set -- --kit "$kit" --profile "$HOME/.pi/profiles/$name" --name "$name" --plain --with "$modules" --shell "$shell" --runtime "$runtime"
  [ -z "$dummies" ] || set -- "$@" --dummies
  [ "$plugin" != yes ] || set -- "$@" --claude-plugin
  [ -z "$claude_aws" ] || set -- "$@" --claude-aws
  [ "$adopt" = no ] || set -- "$@" --adopt-aws
  python3 "$kit/scripts/kit_inventory.py" "$@" || exit 2
  echo 'dry run: no file was written'
  exit 0
fi
if helper conflict; then :; else
  status=$?
  [ "$status" -eq 10 ] || exit "$status"
  if [ "$replace" != yes ]; then
    ask_yes_no "Conflict for $name. Replace this alias/function/command with the shown launcher? [yes/no]:"
    [ "$answer" = yes ] || fail "cancelled"
    replace=yes
  fi
fi
if [ "$approved" != yes ]; then
  ask_yes_no 'Apply the shown profile and shell changes? [yes/no]:'
  [ "$answer" = yes ] || fail "cancelled"
fi
# The AWS clone comes first: the skills entries of the profile step name its folders.
if [ -n "$aws_chosen" ]; then
  python3 "$kit/scripts/kit_aws.py" clone --kit "$kit" || { echo 'install: the AWS clone step failed; nothing was written' >&2; exit 1; }
fi
helper profile || { echo 'install: profile step failed; alias unchanged' >&2; exit 1; }
profile=$HOME/.pi/profiles/$name
# The aws-mcp entry of aws-core, or the removal of the kit entry when aws-core is off.
aws_failed=no
set -- mcp --kit "$kit" --profile "$profile" --with "$modules"
[ "$adopt" = no ] || set -- "$@" --adopt
python3 "$kit/scripts/kit_aws.py" "$@" || aws_failed=yes
# Herdr reads the transcript path of a Pi pane from its Pi integration. Pi loads it from <profile>/extensions.
# The step is best effort: a failure prints a warning and the install still exits 0.
if command -v herdr >/dev/null 2>&1; then
  PI_CODING_AGENT_DIR=$profile herdr integration install pi ||
    echo "herdr:   warning: the Herdr Pi integration step failed; the install continues" >&2
else
  echo "herdr:   no herdr command on PATH, so no Herdr Pi integration"
fi
# The links of the herdr skill: herdr-role-set (the Start helper of the Herdr app), herdr-place (the machine for a new space) and the Pi commands of the profile.
herdr_links_failed=no
helper herdr-links || herdr_links_failed=yes
# The three Pi package links of packages/tenantext for the Claude Code status line and package checks.
tenantext_links_failed=no
helper tenantext-links || tenantext_links_failed=yes
# okknow: the CLI link, then the setup wizard writes the user config, then the MCP entry.
okknow_failed=no
case ,$modules, in
  *,okknow,*)
    helper okknow-cli || okknow_failed=yes
    if [ -n "${OKKNOW_ORIGIN:-}" ]; then
      python3 "$okknow_cli" setup --origin "$OKKNOW_ORIGIN" --yes || okknow_failed=yes
    elif python3 "$okknow_cli" origin >/dev/null 2>&1; then
      echo "okknow:  keeps the origin $(python3 "$okknow_cli" origin) of the user config"
    else
      python3 "$okknow_cli" setup <"${INSTALL_TEST_TTY:-/dev/tty}" || okknow_failed=yes
    fi
    helper okknow-mcp || okknow_failed=yes ;;
esac
# servr: the CLI links servr and artifactr, then the optional SvelteKit app build when Node 24 and npm are available.
# Without npm or Node 24, print one line and keep the classic pages. The run writes no user config and starts no server.
servr_failed=no
case ,$modules, in
  *,servr,*)
    helper servr-cli || servr_failed=yes
    if [ "$servr_failed" = no ] && [ "${INSTALL_SKIP_PACKAGES:-}" != 1 ] && [ -f "$kit/packages/servr/app/package.json" ]; then
      servr_build_rc=0
      servr_build_out=$(python3 "$kit/packages/servr/skills/servr/scripts/servr" build --if-needed 2>&1) || servr_build_rc=$?
      if [ "$servr_build_rc" -eq 0 ]; then
        [ -n "$servr_build_out" ] && printf '%s\n' "$servr_build_out"
      elif [ "$servr_build_rc" -eq 4 ]; then
        servr_missing=$(printf '%s\n' "$servr_build_out" | sed -n '1{s/^servr: *//;p;}')
        echo "servr:   ${servr_missing:-Node 24 or npm is not available}; keeping the classic pages (run servr build for app pages)"
      else
        [ -n "$servr_build_out" ] && printf '%s\n' "$servr_build_out" >&2
        echo "servr:   warning: app build failed (exit $servr_build_rc); keeping the classic pages (retry with: servr build)" >&2
      fi
    fi ;;
esac
# Commandr: install the command only. No question read or state change during install.
commandr_failed=no
case ,$modules, in
  *,commandr,*) helper commandr-cli || commandr_failed=yes ;;
esac
# heliumpublic: the CLI link heliumpublic. The run writes no user config and starts no SSH connection.
heliumpublic_failed=no
case ,$modules, in
  *,heliumpublic,*) helper heliumpublic-cli || heliumpublic_failed=yes ;;
esac
# confluence: the link confluence-kit. The run installs no confluence command, writes no config and sends no request.
confluence_failed=no
case ,$modules, in
  *,confluence,*) helper confluence-link || confluence_failed=yes ;;
esac
# agent-mail: the command copy with the kit Betterleaks rules and its link agent_mail.py. The run makes no tracker call.
agent_mail_failed=no
case ,$modules, in
  *,agent-mail,*) helper agent-mail-cli || agent_mail_failed=yes ;;
esac
# walkr: the command links, then its own setup writes the skills and the Pi prompts, then the optional build of the
# app page (walkr build --if-needed). The command finds Node 24 by its own list, so no shell startup file is read.
# Without Node 24 or npm it prints one line and the classic page stays; a failed build is a warning, not a failure.
# The package is not a Pi package of the profile: the skills hold the path of this clone.
walkr_failed=no
case ,$modules, in
  *,walkr,*)
    walkr_dir=$kit/packages/walkr
    if ! command -v node >/dev/null 2>&1; then
      echo 'walkr:   no node command on PATH' >&2; walkr_failed=yes
    fi
    # True when the link $1 points to the file $2 in the src directory of a package named walkr. A matching file
    # name proves no ownership. Read the package metadata, but do not follow a second link.
    walkr_owned() {
      python3 - "$1" "$2" <<'PY'
import json, os, sys
from pathlib import Path
try:
    link = Path(sys.argv[1])
    target = link.parent / os.readlink(link)
    # A direct link can be dangling after the package removed a retired command.
    owned = (not target.is_symlink() and target.parent.name == 'src' and target.name == sys.argv[2]
             and (target.is_file() or not target.exists())
             and json.loads((target.parent.parent / 'package.json').read_text()).get('name') == 'walkr')
except (OSError, ValueError, RuntimeError, AttributeError):
    owned = False
sys.exit(0 if owned else 1)
PY
    }
    # The skills call their command by name, so the three commands get links, as in the Walkr installer.
    if [ "$walkr_failed" = no ]; then
      mkdir -p "$HOME/.local/bin"
      for pair in walkr:cli.js walkr-compare:walkr-compare.js walkr-feedback:walkr-feedback.js; do
        link=$HOME/.local/bin/${pair%%:*} target=$walkr_dir/src/${pair#*:}
        if [ -L "$link" ]; then
          if walkr_owned "$link" "${pair#*:}"; then
            rm -f "$link"
          else
            echo "walkr:   $link is a link to another place; move it away and run again" >&2; walkr_failed=yes; continue
          fi
        elif [ -e "$link" ]; then
          echo "walkr:   $link exists and is not a link; move it away and run again" >&2; walkr_failed=yes; continue
        fi
        if ln -s "$target" "$link"; then
          echo "walkr:   $link"
        else
          echo "walkr:   could not create $link" >&2; walkr_failed=yes
        fi
      done
      # The commands of the retired modes (packages/walkr/CHANGELOG.md): an earlier install linked them. Remove a
      # link only when it is a link of a walkr package; a file or a link of another owner with such a name stays.
      for pair in walkr-core:walkr-core.js walkr-double:walkr-double.js walkr-coinflip:walkr-coinflip.js walkr-trainer:walkr-trainer.js; do
        link=$HOME/.local/bin/${pair%%:*}
        if [ -L "$link" ] && walkr_owned "$link" "${pair#*:}"; then
          if rm -f "$link"; then
            echo "walkr:   removed $link (the command is retired)"
          else
            echo "walkr:   could not remove $link" >&2; walkr_failed=yes
          fi
        fi
      done
    fi
    if [ "$walkr_failed" = no ]; then
      node --input-type=module -e '
        const [setup, home, profile, claude] = process.argv.slice(1);
        const { installSkills } = await import(setup);
        for (const line of installSkills(home, { global: true, home, piAgentDir: profile, claude: claude === "yes" })) console.log("walkr:   " + line);
      ' "$walkr_dir/src/setup.js" "$HOME" "$profile" "$claude_edition" || walkr_failed=yes
    fi
    if [ "$walkr_failed" = no ] && [ "${INSTALL_SKIP_PACKAGES:-}" != 1 ] && [ -f "$walkr_dir/app/package.json" ]; then
      walkr_build_rc=0
      walkr_build_out=$(node "$walkr_dir/src/cli.js" build --if-needed 2>&1) || walkr_build_rc=$?
      if [ "$walkr_build_rc" -eq 0 ]; then
        [ -n "$walkr_build_out" ] && printf '%s\n' "$walkr_build_out" | sed 's/^/walkr:   /'
      elif [ "$walkr_build_rc" -eq 4 ]; then
        walkr_missing=$(printf '%s\n' "$walkr_build_out" | sed -n '1{s/^walkr: *//;s/;.*//;p;}')
        echo "walkr:   ${walkr_missing:-Node 24 or npm is not available}; keeping the classic page (run walkr build for the app page)"
      else
        [ -n "$walkr_build_out" ] && printf '%s\n' "$walkr_build_out" >&2
        echo "walkr:   warning: app build failed (exit $walkr_build_rc); keeping the classic page (retry with: walkr build)" >&2
      fi
    fi ;;
esac
# agy (full edition only): the rules, the kit skills, the command rules and, with the OpenViking Claude Code plugin, the memory hooks in
# ~/.gemini/config (handled by the agy installer). With walkr, also the links to the Walkr skills that the Walkr setup renders
# into ~/.agents/skills, so this step runs after the walkr step. Without that folder the step prints one line and
# writes nothing. A later run without agy removes nothing: the remove subcommand of the agy installer does that.
# With mcp-codemode too: first the dependencies of the codemode server of agy (full edition only), then the step
# writes its entry, its list file and the allow rule of codemode_read.
agy_failed=no
case ,$modules, in
  *,agy,*)
    case ,$modules, in
      *,mcp-codemode,*)
        codemode_dir=$kit/packages/agy-codemode
        if ! command -v node >/dev/null 2>&1; then
          echo 'agy:     no node command on PATH for the codemode server' >&2; agy_failed=yes
        elif [ "${INSTALL_SKIP_PACKAGES:-}" != 1 ]; then
          # A node_modules folder proves nothing: an interrupted npm run leaves one. Load each dependency.
          codemode_deps() { (cd "$codemode_dir" && node --input-type=module -e 'await import("@earendil-works/pi-codemode"); await import("@earendil-works/pi-mcp");') >/dev/null 2>&1; }
          if ! codemode_deps; then
            (cd "$codemode_dir" && npm ci --ignore-scripts --omit=dev) && codemode_deps || {
              echo 'agy:     the dependencies of packages/agy-codemode are not complete' >&2; agy_failed=yes; }
          fi
        fi ;;
    esac
    [ "$agy_failed" = yes ] || helper agy || agy_failed=yes ;;
esac
# memory: the dependencies of the memory viewer (the AWS SDK of its AgentCore source). The run links nothing and
# changes no profile: servr, the local server of the servr module, starts the viewer as its section /memory/.
memory_failed=no
case ,$modules, in
  *,memory,*)
    memory_dir=$kit/packages/memory
    if ! command -v node >/dev/null 2>&1; then
      echo 'memory:  no node command on PATH' >&2; memory_failed=yes
    elif [ "${INSTALL_SKIP_PACKAGES:-}" != 1 ]; then
      # A node_modules folder proves nothing: an interrupted npm run leaves one. Load each dependency, with Node 24.
      memory_deps() { (cd "$memory_dir" && node --input-type=module -e 'if (Number(process.versions.node.split(".")[0]) < 24) process.exit(3); await import("@aws-sdk/client-bedrock-agentcore"); await import("@aws-sdk/credential-provider-ini");') >/dev/null 2>&1; }
      if ! memory_deps; then
        (cd "$memory_dir" && npm ci --ignore-scripts --omit=dev) && memory_deps || {
          echo 'memory:  the dependencies of packages/memory are not complete, or node is older than version 24' >&2; memory_failed=yes; }
      fi
    fi
    [ "$memory_failed" = yes ] || echo "memory:  $memory_dir (servr start runs it as the section /memory/)" ;;
esac
# The skill's own script turns DUMMIES on for Pi and writes the autostart block into the profile.
dummies_failed=no dummies_on= dummies_status=
if [ "$dummies" = yes ]; then
  state=$kit/packages/tenantext/skills/coordinator-skills/dummies/scripts/state.py
  if dummies_on=$(PI_CODING_AGENT_DIR=$profile python3 "$state" on --harness pi --autostart) &&
     dummies_status=$(PI_CODING_AGENT_DIR=$profile python3 "$state" status --harness pi); then :
  else
    dummies_failed=yes
  fi
fi
# Set the user defaults before the first claude command, including the optional desktop plugin.
if [ "$claude_setup" = yes ]; then
  helper claude-telemetry || exit 1
fi
plugin_failed=no
if [ "$plugin" = yes ] && [ "$claude_edition" = yes ]; then
  # Target live ~/.claude and ~/.claude.json even if run inside a slot session (CLAUDE_CONFIG_DIR set).
  # On a rerun the marketplace exists and its add can fail; continue only when the list names it.
  if (unset CLAUDE_CONFIG_DIR; claude plugin marketplace add agent-sh/computer-use-linux); then :
  elif (unset CLAUDE_CONFIG_DIR; claude plugin marketplace list 2>/dev/null) | grep -q computer-use-linux; then
    echo "plugin:  the marketplace computer-use-linux exists"
  else
    plugin_failed=yes
  fi
  if [ "$plugin_failed" = no ] && (unset CLAUDE_CONFIG_DIR; claude plugin install computer-use-linux@computer-use-linux); then
    helper plugin || plugin_failed=yes
  else
    plugin_failed=yes
  fi
fi
# The Claude Code plugin of the kit: the approval of the run covers it, as it covers the Claude skill links. It comes
# before the links, because the link step leaves out a command that an installed tenantext plugin ships. Each plugin
# step needs its plugin folder too; claude_setup is yes only with the Claude Code marker (the full edition).
tenantext_failed=no
if [ "$claude_setup" = yes ]; then
  [ ! -d "$kit/packages/tenantext/claude-code" ] || helper tenantext-plugin || tenantext_failed=yes
  # The hooks of agent-mail are a plugin of their own, so a host without the module runs no such hook.
  case ,$modules, in
    *,agent-mail,*) [ ! -d "$kit/packages/agent-mail/claude-code" ] || helper agent-mail-plugin || agent_mail_failed=yes ;;
  esac
fi
# The Claude Code AWS plugins after the yes: for the chosen rows, and off for the kit plugins of the other rows.
aws_claude_failed=no
if [ -n "$claude_aws" ] && { [ -n "$aws_chosen" ] || python3 "$kit/scripts/kit_aws.py" claude-installed --kit "$kit"; }; then
  set -- claude --kit "$kit" --with "$modules" --claude
  [ "$adopt" = no ] || set -- "$@" --adopt
  python3 "$kit/scripts/kit_aws.py" "$@" || aws_claude_failed=yes
fi
if [ "$claude_edition" = yes ] && [ -d "$HOME/.claude" ]; then
  helper links || { echo 'install: Claude skill links failed after profile success; alias unchanged' >&2; exit 1; }
elif [ "$claude_edition" = yes ]; then
  echo "skills:  no ~/.claude directory, so no Claude Code skill link"
fi
helper alias || { echo 'install: alias setup failed after profile success' >&2; exit 1; }
if [ -n "$dummies_status" ]; then
  printf '%s\n' "$dummies_status"
  printf '%s\n' "$dummies_on" | grep '^autostart: ' || :
fi
if [ "$okknow_failed" = yes ]; then
  echo 'install: an okknow step failed; the profile and the alias are in place. Run okknow setup' >&2
  exit 1
fi
if [ "$herdr_links_failed" = yes ]; then
  echo 'install: the herdr links (herdr-role-set, herdr-place and the Pi commands) failed; the profile and the alias are in place' >&2
  exit 1
fi
if [ "$tenantext_links_failed" = yes ]; then
  echo 'install: the tenantext Pi package links failed; the profile and the alias are in place' >&2
  exit 1
fi
if [ "$servr_failed" = yes ]; then
  echo 'install: the servr CLI links failed; the profile and the alias are in place. See docs/guides/modules.md#servr' >&2
  exit 1
fi
if [ "$commandr_failed" = yes ]; then
  echo 'install: the commandr CLI link failed; the profile and the alias are in place. See docs/guides/modules.md#commandr' >&2
  exit 1
fi
if [ "$heliumpublic_failed" = yes ]; then
  echo 'install: the heliumpublic CLI link failed; the profile and the alias are in place. See docs/guides/modules.md#heliumpublic' >&2
  exit 1
fi
if [ "$confluence_failed" = yes ]; then
  echo 'install: the confluence-kit link failed; the profile and the alias are in place. See docs/guides/modules.md#confluence' >&2
  exit 1
fi
if [ "$agent_mail_failed" = yes ]; then
  echo 'install: an agent-mail step (the command copy, its link or the Claude Code plugin) failed; the profile and the alias are in place. See docs/guides/modules.md#agent-mail' >&2
  exit 1
fi
if [ "$agy_failed" = yes ]; then
  echo 'install: the agy step failed; the profile and the alias are in place. See docs/guides/modules.md#agy' >&2
  exit 1
fi
if [ "$walkr_failed" = yes ]; then
  echo 'install: the walkr step failed; the profile and the alias are in place. See docs/guides/modules.md#walkr' >&2
  exit 1
fi
if [ "$memory_failed" = yes ]; then
  echo 'install: the memory step failed; the profile and the alias are in place. See docs/guides/modules.md#memory' >&2
  exit 1
fi
if [ "$dummies_failed" = yes ]; then
  echo 'install: the DUMMIES step failed; the profile and the alias are in place' >&2
  exit 1
fi
if [ "$plugin_failed" = yes ]; then
  echo 'install: the Claude Code plugin step failed; the profile and the alias are in place' >&2
  exit 1
fi
if [ "$tenantext_failed" = yes ]; then
  echo 'install: the step of the Claude Code plugin tenantext failed; the profile and the alias are in place. See packages/tenantext/README.md#claude-code-plugin' >&2
  exit 1
fi
if [ "$aws_failed" = yes ]; then
  echo 'install: the aws-mcp step failed; the profile and the alias are in place. See docs/guides/aws-agent-toolkit.md' >&2
  exit 1
fi
if [ "$aws_claude_failed" = yes ]; then
  echo 'install: the Claude Code AWS step failed; the profile and the alias are in place. See docs/guides/aws-agent-toolkit.md' >&2
  exit 1
fi
printf 'Complete: %s\n' "$name"
