"""Shared helpers of the dummies skill scripts. Python 3.11 standard library only."""
import json
import os
import re
import shutil
import subprocess
import tempfile

HARNESSES = ("claude", "pi", "agy")


def edition_harnesses(here=None):
    """The harnesses of this kit edition, in the order of HARNESSES: pi, and claude and agy when the herdr skill holds
    their marker file `scripts/harness_claude.py` or `scripts/harness_agy.py` (the rule of
    packages/servr/server/edition.py). The core edition has neither. The kit nests this skill below coordinator-skills;
    the Claude Code plugin puts the skills side by side. Without a herdr skill beside, each harness stays."""
    here = os.path.dirname(os.path.realpath(__file__)) if here is None else here
    skill = os.path.dirname(here)
    for root in (os.path.dirname(skill), os.path.dirname(os.path.dirname(skill))):
        scripts = os.path.join(root, "herdr", "scripts")
        if os.path.isdir(scripts):
            return tuple(one for one in HARNESSES
                         if one == "pi" or os.path.isfile(os.path.join(scripts, f"harness_{one}.py")))
    return HARNESSES


EDITION_HARNESSES = edition_harnesses()


def harness_options(*extra):
    """The options that name a harness of this edition, for a message: `--harness pi, --harness claude or ...`."""
    words = [f"--harness {one}" for one in ("pi", "claude", "agy") if one in EDITION_HARNESSES] + list(extra)
    return ", ".join(words[:-1]) + " or " + words[-1] if len(words) > 1 else words[0]


def edition_harness(harness):
    """The harness, or a refusal with exit 2 when this kit edition lacks it. Each script calls it before its first
    read or write of a file of the harness, also for a harness that it detected."""
    if harness is not None and harness not in EDITION_HARNESSES:
        raise Stop(2, f"the harness {harness} is not part of this kit edition: use {harness_options()}")
    return harness
# The agent names of a Herdr record for each harness. herdr-core names an agy pane `antigravity`.
HERDR_NAMES = {"claude": "claude", "pi": "pi", "agy": "agy", "antigravity": "agy"}
# The two forms of the report, the default first. `REPORT.md` gives the compact form, `DETAILED.md` the detailed form.
FORMATS = ("compact", "detailed")


class Stop(Exception):
    """An error with its exit code."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def home():
    return os.path.expanduser("~")


def short(path):
    """A path with `~` for the home directory, for a message."""
    base = home()
    return "~" + path[len(base):] if base and (path == base or path.startswith(base + os.sep)) else path


def config_dir(env=None):
    """The directory `dummies-skill` of the user in `XDG_CONFIG_HOME`, or in `~/.config`."""
    env = os.environ if env is None else env
    base = env.get("XDG_CONFIG_HOME") or ""
    # A relative value is not valid: it names a place below the current directory.
    if not os.path.isabs(base):
        base = os.path.join(home(), ".config")
    return os.path.join(base, "dummies-skill")


def state_path(env=None):
    """The state file of the user: `dummies-skill/state.json` in `XDG_CONFIG_HOME`, or in `~/.config`."""
    return os.path.join(config_dir(env), "state.json")


def local_log_path(project, page="DUMMIES", env=None):
    """The local log file of a project on a host with no okknow command: `dummies-skill/logs/<project>/<page>.md`.

    It is in the config directory of the user and not in a repository. Each harness of the user shares it.
    """
    return os.path.join(config_dir(env), "logs", project, page.rsplit("/", 1)[-1] + ".md")


def project_slug(cwd=None):
    """The name of the directory of the repository, of the main checkout for a worktree, as a slug.

    None when the directory is not in a Git repository: the name of such a directory is no project.
    """
    name = os.path.basename(os.path.abspath(cwd or os.getcwd()))
    try:
        done = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=cwd, capture_output=True, text=True, timeout=10)
        if done.returncode != 0:
            return None
        common = os.path.abspath(os.path.join(cwd or os.getcwd(), done.stdout.strip()))
        if os.path.basename(common) == ".git":
            name = os.path.basename(os.path.dirname(common))
        else:
            top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=cwd, capture_output=True, text=True, timeout=10)
            name = os.path.basename(top.stdout.strip()) or name
    except (OSError, subprocess.SubprocessError):
        return None
    return re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-") or "project"


def log_state(env=None):
    """`on` or `off`: the shared page log switch of `state.py log`. No file, a link or a file that is not valid
    keeps the default, on."""
    path = state_path(env)
    try:
        if os.path.islink(path):
            return "on"
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return "on"
    return "off" if isinstance(data, dict) and data.get("log") == "off" else "on"


def write_text(path, text, follow=True, mode=None):
    """Write a file through a temporary file in the same directory, with each line end as the text has it.

    A link stays a link: its target is written. With `follow` false the path itself is replaced. A `mode`
    sets the mode of the file; else a file keeps its mode, and a new file gets the mode of the umask.
    """
    path = os.path.realpath(path) if follow else path
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=directory, prefix=".dummies-")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as out:
            out.write(text)
        if mode is not None:
            os.chmod(temporary, mode)
        elif os.path.exists(path):
            shutil.copymode(path, temporary)
        else:
            mask = os.umask(0)
            os.umask(mask)
            os.chmod(temporary, 0o666 & ~mask)
        os.replace(temporary, path)
    except OSError:
        if os.path.exists(temporary):
            os.unlink(temporary)
        raise


def herdr_agent(env=None):
    """The Herdr record of the agent in this pane, or None outside Herdr."""
    env = os.environ if env is None else env
    pane = env.get("HERDR_PANE_ID")
    if env.get("HERDR_ENV") != "1" or not pane or not shutil.which("herdr"):
        return None
    try:
        done = subprocess.run(["herdr", "agent", "get", pane], capture_output=True, text=True, timeout=10)
        agent = json.loads(done.stdout)["result"]["agent"]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return None
    return agent if isinstance(agent, dict) else None


def detect_harness(named=None, env=None, agent=None):
    """`claude`, `pi` or `agy`: the argument, then the marker of the harness, then the Herdr record. Else None.

    `ANTIGRAVITY_AGENT` is set in each shell command of agy. It means agy only when no marker of claude or pi
    is set: two markers of different harnesses give no guess, and the Herdr record or the argument decides.
    """
    env = os.environ if env is None else env
    if named:
        return named
    marker = (env.get("AI_AGENT") or "").lower()
    in_pi, in_claude = env.get("PI_CODING_AGENT") == "true", env.get("CLAUDECODE") == "1"
    in_agy = bool(env.get("ANTIGRAVITY_AGENT"))
    other = marker == "pi" or marker.startswith("claude") or in_pi or in_claude
    if not in_agy or not other:
        if marker == "pi":
            return "pi"
        if marker.startswith("claude"):
            return "claude"
        if in_pi != in_claude:
            return "pi" if in_pi else "claude"
        if in_agy:
            return "agy"
    return HERDR_NAMES.get((agent or {}).get("agent"))
