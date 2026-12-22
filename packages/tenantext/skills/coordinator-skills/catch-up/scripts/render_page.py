#!/usr/bin/env python3
"""Render a visual Walkr Feedback catch-up request from structured facts."""

import argparse
from html import escape
import json
import math
from pathlib import Path
import re
import shutil
import sys


MAX_ITEMS = 12
MAX_PROPOSALS = 3
MAX_PREVIEW_BYTES = 1024 * 1024
MAX_OVERVIEW_BYTES = 256 * 1024
APPROVAL_SENTENCE = "Accept approves exactly these ticket changes. Choose Another round to change or refuse them."

FORM_LIMITS = {
    "min_areas": 2,
    "max_areas": 4,
    "max_area_name_words": 4,
    "max_leaf_items": 18,
    "max_label_words": 6,
    "max_children": 5,
    "max_tree_depth": 1,
    "max_detail_words": 22,
    "max_waits_note_words": 25,
    "max_faster": 5,
    "min_paths": 3,
    "max_paths": 5,
    "max_answer_points": 6,
    "max_status_diagrams": 1,
    "max_roadmap_steps": 4,
    "max_sources": 3,
    "max_gaps": 4,
    "max_gates": 2,
}

SESSION_ID_RE = re.compile(r"^[0-9]{8}T[0-9]{6}Z-[a-f0-9]{12}$")
TOKEN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,48}$")
REPO_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
TEMPLATE_SLOT_RE = re.compile(r"\{\{(\w+)\.(\w+)\}\}")
SKETCH_BLOCK_RE = re.compile(
    r'(<div class="sketch (flow|stack|split)">)(?:<div class="part(?: hi)?">\{\{part\}\}</div>)+</div>'
)
SKILL_TEMPLATE_PATH_RE = re.compile(r"`([^`\n]+/skills/walkr-grill-me/templates)`")
SENTENCE_BREAK_RE = re.compile(
    r"(?<!\be\.g)(?<!\bi\.e)(?<!\bvs)(?<!\bDr)(?<!\bMr)(?<!\bMs)(?<!\bNo)[.!?][\"'\)\]]*\s+\S"
)
LABEL_END_PUNCT_RE = re.compile(r"[.!?][\"'\)\]]*$")
OTHER_AREA_RE = re.compile(r"\b(?:other|misc|miscellaneous)\b", re.I)
QUESTION_AREA_RE = re.compile(r"\b(?:question|questions|answer|answers)\b", re.I)
DATE_RE = re.compile(
    r"\b(?:\d{4}-\d{2}-\d{2}|\d{2}-\d{2}|"
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\s+\d{1,2}|"
    r"\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*)\b",
    re.I,
)
CODE_KEY_RE = re.compile(r"^([A-Z]+)(\d+)$")
CODE_PREFIX_ORDER = {"C": 0, "G": 1, "F": 2, "H": 3, "S": 4, "R": 5}

COUNTED_STATES = ("done", "running", "failed", "not-proven", "waits")
STATES = COUNTED_STATES
ALL_STATES = COUNTED_STATES + ("planned",)
SEVERITY_ORDER = ("failed", "waits", "not-proven", "running", "done")
SEVERITY_RANK = {state: idx for idx, state in enumerate(SEVERITY_ORDER)}

STATE_META = {
    "done": {
        "label": "Done",
        "bg": "#dcefe3",
        "fg": "#1d5c34",
        "border": "#9bd0ae",
        "stroke": "#1d5c34",
        "fill": "#2e8b57",
    },
    "running": {
        "label": "Running",
        "bg": "#e3f3f5",
        "fg": "#055a6d",
        "border": "#8fc4cd",
        "stroke": "#055a6d",
        "fill": "#0d7c93",
    },
    "failed": {
        "label": "Failed",
        "bg": "#f7d9d6",
        "fg": "#7a1f16",
        "border": "#e0a39d",
        "stroke": "#7a1f16",
        "fill": "#b9382c",
    },
    "not-proven": {
        "label": "Not proven",
        "bg": "#fbeccb",
        "fg": "#6b4a00",
        "border": "#e0c178",
        "stroke": "#6b4a00",
        "fill": "#b88208",
    },
    "waits": {
        "label": "Waits on you",
        "bg": "#ebe7f8",
        "fg": "#3c2a7a",
        "border": "#bfb3e6",
        "stroke": "#3c2a7a",
        "fill": "#5a43a8",
    },
    "planned": {
        "label": "Planned",
        "bg": "#f4f6f8",
        "fg": "#47515c",
        "border": "#8b96a3",
        "stroke": "#47515c",
        "fill": "#8b96a3",
    },
}

CHIPS_ALLOWED = {
    "cost": ("low", "medium", "high"),
    "risk": ("low", "medium", "high"),
    "undo": ("easy", "hard", "none"),
}
SKETCH_PATTERNS = ("flow", "stack", "split")
PROOFS = ("verified", "reported", "unknown")
VERDICTS = ("yes", "partly", "no")
THREAD_VERDICTS = ("still needed", "can stop")

LANE_COLORS = (
    ("#e3f3f5", "#055a6d", "#9ccbd4"),
    ("#ebe7f8", "#3c2a7a", "#c2b6e8"),
    ("#dcefe3", "#1d5c34", "#9bd0ae"),
    ("#fbeccb", "#6b4a00", "#e0c178"),
    ("#f5e6ef", "#6e214f", "#dfb4ce"),
    ("#e7edf7", "#1e4273", "#b1c6e4"),
)


class RenderError(ValueError):
    """Raised when catch-up facts or Walkr templates cannot be rendered safely."""


def esc(value):
    return escape(str(value), quote=True)


def require_str(value, name, *, max_len=None, allow_empty=False):
    if not isinstance(value, str):
        raise RenderError(f"{name} must be a string.")
    if not allow_empty and not value.strip():
        raise RenderError(f"{name} must be a non-empty string.")
    if max_len is not None and len(value) > max_len:
        raise RenderError(f"{name} exceeds {max_len} characters.")
    return value


def require_int(value, name, *, min_val=None, max_val=None):
    if isinstance(value, bool) or not isinstance(value, int):
        raise RenderError(f"{name} must be an integer.")
    if min_val is not None and value < min_val:
        raise RenderError(f"{name} must be at least {min_val}.")
    if max_val is not None and value > max_val:
        raise RenderError(f"{name} must be at most {max_val}.")
    return value


def require_token_id(value, name):
    text = require_str(value, name, max_len=64)
    if not TOKEN_ID_RE.fullmatch(text):
        raise RenderError(f"{name} must match 1-64 letters, digits, dots, underscores or hyphens.")
    return text


def require_state(value, name, *, allow_planned=False):
    text = require_str(value, name)
    allowed = ALL_STATES if allow_planned else COUNTED_STATES
    if text not in allowed:
        if text == "planned" and not allow_planned:
            raise RenderError(
                f"{name} cannot use 'planned'; 'planned' is allowed only for diagram nodes and roadmap steps."
            )
        raise RenderError(f"{name} must be one of {', '.join(allowed)} (got {text!r}).")
    return text


def derive_state(states):
    if not states:
        raise RenderError("Cannot derive a state from an empty list of items.")
    return min(states, key=lambda s: SEVERITY_RANK[s])


def clip(text, limit=160):
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    return text[: max(1, limit - 3)].rstrip() + "..."


def parse_progress(raw, name):
    """Validate counted evidence for a percentage. Never accepts an uncounted percent."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise RenderError(f"{name} must be an object with done and total.")
    unknown = set(raw) - {"done", "total", "unit"}
    if unknown:
        raise RenderError(f"{name} has unsupported fields: {', '.join(sorted(unknown))}. Provide counted done and total only.")
    if "done" not in raw or "total" not in raw:
        raise RenderError(f"{name} requires counted integer fields done and total.")
    done = require_int(raw["done"], f"{name}.done", min_val=0)
    total = require_int(raw["total"], f"{name}.total", min_val=1)
    if done > total:
        raise RenderError(f"{name}.done ({done}) cannot exceed {name}.total ({total}).")
    unit = require_str(raw.get("unit", "steps"), f"{name}.unit", max_len=40)
    pct = round(100 * done / total)
    return {"done": done, "total": total, "unit": unit, "pct": pct}


def posix_quote(value):
    return "'" + str(value).replace("'", "'\\''") + "'"


def _walkr_info_from_root(root):
    root = Path(root).resolve()
    templates = root / "skills" / "walkr-grill-me" / "templates"
    overview = templates / "overview.html"
    if not overview.is_file():
        return None
    waiter = root / "src" / "planning-wait.js"
    cli = root / "src" / "walkr-feedback.js"
    return {
        "walkrRoot": str(root),
        "templates": str(templates),
        "waiter": str(waiter) if waiter.is_file() else None,
        "feedbackCommand": f"node {posix_quote(cli)}" if cli.is_file() else "walkr-feedback",
    }


def resolve_walkr(*, templates=None, walkr_root=None, home=None, path_env=None):
    """Locate the installed Walkr templates and scripts without hardcoding one install path."""
    if walkr_root is not None:
        info = _walkr_info_from_root(walkr_root)
        if not info:
            raise RenderError(f"Walkr templates not found under --walkr-root: {walkr_root}")
        return info
    if templates is not None:
        tdir = Path(templates).resolve()
        if not (tdir / "overview.html").is_file():
            raise RenderError(f"Walkr overview.html not found in --templates: {tdir}")
        inferred = _walkr_info_from_root(tdir.parents[2]) if len(tdir.parents) >= 3 else None
        if inferred and Path(inferred["templates"]) == tdir:
            return inferred
        return {"walkrRoot": None, "templates": str(tdir), "waiter": None, "feedbackCommand": "walkr-feedback"}

    # 1. Sibling packages/walkr inside the same kit checkout (full or core edition).
    script_path = Path(__file__).resolve()
    for ancestor in script_path.parents[:7]:
        candidate = ancestor / "packages" / "walkr"
        info = _walkr_info_from_root(candidate)
        if info:
            return info

    # 2. Installed walkr-feedback symlink on PATH or in ~/.local/bin.
    home_dir = Path(home).resolve() if home is not None else Path.home().resolve()
    bins = []
    which_cmd = shutil.which("walkr-feedback", path=path_env)
    if which_cmd:
        bins.append(Path(which_cmd))
    bins.append(home_dir / ".local" / "bin" / "walkr-feedback")
    for binary in bins:
        if binary.exists():
            resolved = binary.resolve()
            if len(resolved.parents) >= 2:
                info = _walkr_info_from_root(resolved.parents[1])
                if info:
                    return info

    # 3. Rendered walkr-grill-me SKILL.md written by Walkr setup: ~/.claude only in an edition with Claude Code.
    for rel in WALKR_SKILL_ROOTS:
        skill_md = home_dir / rel / "skills" / "walkr-grill-me" / "SKILL.md"
        if not skill_md.is_file():
            continue
        try:
            text = skill_md.read_text(encoding="utf-8")
        except OSError:
            continue
        for match in SKILL_TEMPLATE_PATH_RE.finditer(text):
            tdir = Path(match.group(1))
            if tdir.is_absolute() and (tdir / "overview.html").is_file():
                inferred = _walkr_info_from_root(tdir.parents[2]) if len(tdir.parents) >= 3 else None
                if inferred:
                    return inferred
                return {"walkrRoot": None, "templates": str(tdir), "waiter": None, "feedbackCommand": "walkr-feedback"}

    raise RenderError(
        "Walkr templates not found. Install the optional walkr module, or pass --templates / --walkr-root."
    )


def claude_edition():
    """True when this kit edition has Claude Code: the marker file harness_claude.py of the herdr skill (the rule of
    packages/servr/server/edition.py). The kit nests catch-up below coordinator-skills; the Claude Code plugin puts
    the skills side by side. The core edition has no marker and reads nothing below ~/.claude."""
    skills = Path(__file__).resolve().parents[2]
    if skills.name == "coordinator-skills":
        skills = skills.parent
    return (skills / "herdr" / "scripts" / "harness_claude.py").is_file()


# The folders of the rendered Walkr skills that this edition searches, in order.
WALKR_SKILL_ROOTS = (".agents", ".claude", ".codex") if claude_edition() else (".agents", ".codex")


def overview_height(facts, pattern, part_count):
    """Frame height formula from walkr-grill-me/templates/worker-task.md."""
    lines = (
        math.ceil(len(facts["what"]) / 80)
        + math.ceil(len(facts["why"]) / 80)
        + math.ceil(len(facts["cost"]) / 65)
        + math.ceil(len(facts["risk"]) / 65)
        + math.ceil(len(facts["undo"]) / 65)
    )
    extra = 34 * (part_count - 1) if pattern == "stack" else 0
    return max(160, min(1200, 130 + 18 * lines + extra))


def validate_option(raw, idx, item_id):
    if not isinstance(raw, dict):
        raise RenderError(f"{item_id}.options[{idx}] must be an object.")
    option_id = require_token_id(raw.get("optionId", f"opt-{idx + 1}"), f"{item_id}.options[{idx}].optionId")
    label = require_str(raw.get("label"), f"{item_id}.{option_id}.label", max_len=200)
    summary = require_str(raw.get("summary"), f"{item_id}.{option_id}.summary", max_len=2000)

    facts_raw = raw.get("facts")
    if not isinstance(facts_raw, dict):
        raise RenderError(f"{item_id}.{option_id}.facts must be an object with what, why, cost, risk, undo.")
    facts = {}
    for key in ("what", "why", "cost", "risk", "undo"):
        facts[key] = require_str(facts_raw.get(key), f"{item_id}.{option_id}.facts.{key}", max_len=800)

    chips_raw = raw.get("chips")
    if not isinstance(chips_raw, dict):
        raise RenderError(f"{item_id}.{option_id}.chips must be an object with cost, risk, undo.")
    chips = {}
    for key, allowed in CHIPS_ALLOWED.items():
        val = require_str(chips_raw.get(key), f"{item_id}.{option_id}.chips.{key}")
        if val not in allowed:
            raise RenderError(
                f"{item_id}.{option_id}.chips.{key} must be one of {', '.join(allowed)} (got {val!r})."
            )
        chips[key] = val

    sketch_raw = raw.get("sketch")
    if not isinstance(sketch_raw, dict):
        raise RenderError(f"{item_id}.{option_id}.sketch must be an object.")
    pattern = require_str(sketch_raw.get("pattern"), f"{item_id}.{option_id}.sketch.pattern")
    if pattern not in SKETCH_PATTERNS:
        raise RenderError(
            f"{item_id}.{option_id}.sketch.pattern must be one of {', '.join(SKETCH_PATTERNS)} (got {pattern!r})."
        )
    parts_raw = sketch_raw.get("parts")
    if not isinstance(parts_raw, list) or not (2 <= len(parts_raw) <= 5):
        raise RenderError(f"{item_id}.{option_id}.sketch.parts must contain 2 to 5 labels.")
    parts = [require_str(part, f"{item_id}.{option_id}.sketch.parts[{i}]", max_len=80) for i, part in enumerate(parts_raw)]
    highlight = require_int(
        sketch_raw.get("highlight"),
        f"{item_id}.{option_id}.sketch.highlight",
        min_val=1,
        max_val=len(parts),
    )
    caption = require_str(sketch_raw.get("caption"), f"{item_id}.{option_id}.sketch.caption", max_len=240)

    return {
        "optionId": option_id,
        "label": label,
        "summary": summary,
        "facts": facts,
        "chips": chips,
        "sketch": {"pattern": pattern, "parts": parts, "highlight": highlight, "caption": caption},
    }


def render_option_overview(option, template_text):
    """Fill walkr-grill-me/templates/overview.html for one option with HTML escaping."""
    html = re.sub(r"<!--[\s\S]*?-->", "", template_text)
    sketch = option["sketch"]
    matched = False

    def replace_sketch(match):
        nonlocal matched
        start, pattern = match.group(1), match.group(2)
        if pattern != sketch["pattern"]:
            return ""
        matched = True
        part_html = "".join(
            f'<div class="part{" hi" if i + 1 == sketch["highlight"] else ""}">{esc(part)}</div>'
            for i, part in enumerate(sketch["parts"])
        )
        return start + part_html + "</div>"

    html = SKETCH_BLOCK_RE.sub(replace_sketch, html)
    if not matched:
        raise RenderError(f"Walkr overview.html template lacks sketch pattern {sketch['pattern']!r}.")

    fields = {"facts": option["facts"], "chips": option["chips"], "sketch": sketch}

    def fill_slot(match):
        group, key = match.group(1), match.group(2)
        if group not in fields or key not in fields[group] or not isinstance(fields[group][key], str):
            raise RenderError(f"Unfilled template slot {{{{{group}.{key}}}}}.")
        return esc(fields[group][key])

    rendered = TEMPLATE_SLOT_RE.sub(fill_slot, html)
    if len(rendered.encode("utf-8")) > MAX_OVERVIEW_BYTES:
        raise RenderError(f"Option {option['optionId']} overview exceeds {MAX_OVERVIEW_BYTES} bytes.")
    height = overview_height(option["facts"], sketch["pattern"], len(sketch["parts"]))
    return {"format": "html", "content": rendered, "height": height}


# ---- Shared visual HTML primitives (light architectural palette, inline SVG, no scripts) ----

COMMON_CSS = """
:root {
  --ink: #343741;
  --strong: #1a1446;
  --mute: #5b606b;
  --line: #c2d6d9;
  --line-soft: #dde9ec;
  --soft: #f2fcfc;
  --panel: #f8fbfc;
  --accent: #055a6d;
  --accent-soft: #e3f3f5;
  --done-bg: #dcefe3; --done-fg: #1d5c34; --done-bd: #9bd0ae;
  --run-bg: #e3f3f5; --run-fg: #055a6d; --run-bd: #8fc4cd;
  --fail-bg: #f7d9d6; --fail-fg: #7a1f16; --fail-bd: #e0a39d;
  --np-bg: #fbeccb; --np-fg: #6b4a00; --np-bd: #e0c178;
  --wait-bg: #ebe7f8; --wait-fg: #3c2a7a; --wait-bd: #bfb3e6;
  --plan-bg: #f4f6f8; --plan-fg: #47515c; --plan-bd: #8b96a3;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  padding: 12px 14px;
  background: #fff;
  color: var(--ink);
  font: 12.5px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif;
  overflow-wrap: anywhere;
}
h1, h2, h3, p { margin: 0; }
.wrap { display: flex; flex-direction: column; gap: 10px; max-width: 100%; }
.top {
  display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
  gap: 8px 12px; padding: 10px 12px; border: 1px solid var(--line);
  border-radius: 10px; background: var(--soft);
}
.top-main { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.eyebrow {
  font-size: 10px; font-weight: 700; text-transform: uppercase;
  letter-spacing: .06em; color: var(--mute);
}
.headline { font-size: 15px; font-weight: 700; color: var(--strong); }
.sub { font-size: 12px; color: var(--mute); }
.pill-row { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.pill {
  display: inline-flex; align-items: center; gap: 5px;
  padding: 2px 8px; border-radius: 999px; border: 1px solid var(--line);
  background: #fff; color: var(--ink); font-size: 11px; font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.pill.accent { background: var(--accent-soft); border-color: var(--accent); color: var(--accent); }
.chip {
  display: inline-flex; align-items: center; gap: 4px;
  padding: 1px 8px; border-radius: 999px; border: 1px solid transparent;
  font-size: 10.5px; font-weight: 700; white-space: nowrap;
}
.chip svg { flex-shrink: 0; }
.st-done { background: var(--done-bg); color: var(--done-fg); border-color: var(--done-bd); }
.st-running { background: var(--run-bg); color: var(--run-fg); border-color: var(--run-bd); }
.st-failed { background: var(--fail-bg); color: var(--fail-fg); border-color: var(--fail-bd); }
.st-not-proven { background: var(--np-bg); color: var(--np-fg); border-color: var(--np-bd); }
.st-waits { background: var(--wait-bg); color: var(--wait-fg); border-color: var(--wait-bd); }
.st-planned { background: var(--plan-bg); color: var(--plan-fg); border-color: var(--plan-bd); border-style: dashed; }
.legend {
  display: flex; flex-wrap: wrap; align-items: center; gap: 6px;
  padding: 6px 10px; border: 1px solid var(--line-soft); border-radius: 8px;
  background: var(--panel);
}
.legend-label {
  font-size: 10px; font-weight: 700; text-transform: uppercase;
  letter-spacing: .05em; color: var(--mute); margin-right: 2px;
}
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 260px), 1fr));
  gap: 10px;
}
.card {
  display: flex; flex-direction: column; gap: 8px; min-width: 0;
  padding: 10px 12px; border: 1px solid var(--line); border-radius: 10px; background: #fff;
}
.card-head {
  display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
  gap: 6px; padding-bottom: 6px; border-bottom: 1px solid var(--line-soft);
}
.card-title { font-size: 13px; font-weight: 700; color: var(--strong); }
.count-badge {
  padding: 1px 7px; border-radius: 999px; background: var(--soft);
  border: 1px solid var(--line); font-size: 10.5px; font-weight: 700;
  color: var(--accent); font-variant-numeric: tabular-nums;
}
.kpi-strip {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 105px), 1fr));
  gap: 6px;
}
.kpi {
  display: flex; align-items: center; justify-content: space-between; gap: 6px;
  padding: 7px 9px; border: 1px solid var(--line-soft); border-radius: 8px; background: #fff;
}
.kpi-num { font-size: 17px; font-weight: 800; font-variant-numeric: tabular-nums; color: var(--strong); }
.kpi-lbl { font-size: 10.5px; font-weight: 600; color: var(--mute); }
.banner {
  padding: 8px 11px; border: 1px solid var(--accent); border-left-width: 4px;
  border-radius: 8px; background: var(--accent-soft); color: var(--strong);
  font-size: 12px; font-weight: 600;
}
.banner.warn { border-color: var(--np-fg); background: var(--np-bg); color: var(--np-fg); }
.banner.gate { border-color: var(--wait-fg); background: var(--wait-bg); color: var(--wait-fg); }
.banner.ok { border-color: var(--done-fg); background: var(--done-bg); color: var(--done-fg); }
.section-title {
  font-size: 10.5px; font-weight: 700; text-transform: uppercase;
  letter-spacing: .06em; color: var(--mute); margin-bottom: 4px;
}
.call-list { display: flex; flex-direction: column; gap: 6px; }
.call-row {
  display: flex; flex-direction: column; gap: 3px;
  padding: 7px 9px; border: 1px solid var(--line-soft); border-radius: 8px; background: var(--panel);
}
.call-row-head { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.call-num {
  display: inline-flex; align-items: center; justify-content: center;
  min-width: 24px; height: 19px; padding: 0 5px; border-radius: 6px;
  background: var(--strong); color: #fff; font-size: 10.5px; font-weight: 700;
  font-variant-numeric: tabular-nums;
}
.item-code {
  display: inline-flex; align-items: center; justify-content: center;
  padding: 0 5px; height: 17px; border-radius: 5px;
  border: 1px solid var(--line); background: #fff; color: var(--accent);
  font-size: 10px; font-weight: 800; letter-spacing: .02em;
  font-variant-numeric: tabular-nums; white-space: nowrap; flex-shrink: 0;
}
.rm-head, .svg-head { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.svg-head .section-title { margin-bottom: 0; }
.call-title { font-size: 12.5px; font-weight: 700; color: var(--strong); flex: 1; min-width: 120px; }
.call-sum { font-size: 11.5px; color: var(--ink); }
.pbar-wrap { display: flex; flex-direction: column; gap: 3px; margin-top: 2px; }
.pbar-meta {
  display: flex; justify-content: space-between; gap: 8px;
  font-size: 10.5px; font-weight: 600; color: var(--mute); font-variant-numeric: tabular-nums;
}
.pbar-track { height: 7px; border-radius: 999px; background: #e6eff1; overflow: hidden; }
.pbar-fill { height: 100%; border-radius: 999px; background: var(--accent); }
.ring-row { display: flex; align-items: center; gap: 8px; }
.ring-cap { font-size: 11px; font-weight: 600; color: var(--mute); font-variant-numeric: tabular-nums; }
.tree { list-style: none; margin: 0; padding: 0 0 0 12px; border-left: 2px solid var(--line); display: flex; flex-direction: column; gap: 6px; }
.tree-root { border-left: 2px solid var(--line); }
.tree-node { position: relative; padding-left: 10px; }
.tree-node::before {
  content: ""; position: absolute; left: -12px; top: 11px;
  width: 10px; height: 2px; background: var(--line);
}
.node-box {
  display: flex; flex-direction: column; gap: 4px;
  padding: 6px 8px; border: 1px solid var(--line-soft); border-radius: 8px; background: var(--panel);
}
.node-head { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.node-label { font-size: 12px; font-weight: 700; color: var(--strong); flex: 1; min-width: 100px; }
.node-detail { font-size: 11.5px; color: var(--ink); }
.node-meta { display: flex; flex-wrap: wrap; gap: 5px; font-size: 10.5px; color: var(--mute); }
.proof {
  padding: 0 6px; border-radius: 4px; border: 1px solid var(--line);
  background: #fff; font-weight: 600; font-size: 10px; text-transform: uppercase;
}
.tree-children { margin-top: 6px; }
.timeline { display: flex; flex-direction: column; gap: 0; }
.tl-row {
  display: grid; grid-template-columns: 78px 22px minmax(0, 1fr);
  gap: 0 8px; align-items: stretch;
}
.tl-time {
  padding: 9px 2px 9px 0; text-align: right; font-size: 11px; font-weight: 700;
  color: var(--mute); font-variant-numeric: tabular-nums;
}
.tl-rail { position: relative; display: flex; justify-content: center; }
.tl-rail::before {
  content: ""; position: absolute; top: 0; bottom: 0; left: 50%; width: 2px;
  transform: translateX(-50%); background: var(--line);
}
.tl-row:first-child .tl-rail::before { top: 14px; }
.tl-row:last-child .tl-rail::before { bottom: calc(100% - 14px); }
.tl-dot {
  position: relative; z-index: 1; margin-top: 7px;
  width: 20px; height: 20px; border-radius: 999px; border: 2px solid var(--line);
  background: #fff; display: flex; align-items: center; justify-content: center;
}
.tl-body {
  margin: 0 0 8px; padding: 7px 10px; border: 1px solid var(--line-soft);
  border-radius: 8px; background: var(--panel); display: flex; flex-direction: column; gap: 3px;
}
.tl-head { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.tl-title { font-size: 12.5px; font-weight: 700; color: var(--strong); }
.lane {
  padding: 0 7px; border-radius: 999px; border: 1px solid transparent;
  font-size: 10.5px; font-weight: 700;
}
.roadmap { display: flex; flex-wrap: wrap; align-items: stretch; gap: 8px; }
.rm-step {
  flex: 1 1 155px; min-width: 0; display: flex; flex-direction: column; gap: 4px;
  padding: 8px 10px; border: 1px solid var(--line); border-radius: 9px; background: #fff;
}
.rm-step.rm-planned {
  border-style: dashed; border-color: var(--plan-bd); background: var(--plan-bg);
}
.rm-step.hi {
  border-color: var(--accent); background: var(--accent-soft);
  box-shadow: inset 0 -3px 0 var(--accent);
}
.rm-num {
  font-size: 10px; font-weight: 800; text-transform: uppercase;
  letter-spacing: .05em; color: var(--accent);
}
.rm-label { font-size: 12px; font-weight: 700; color: var(--strong); }
.rm-detail { font-size: 11px; color: var(--ink); }
.svg-box {
  padding: 8px 10px; border: 1px solid var(--line); border-radius: 10px; background: var(--panel);
  display: flex; flex-direction: column; gap: 6px;
}
.svg-box svg { width: 100%; height: auto; display: block; }
.foot-grid {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 210px), 1fr));
  gap: 8px;
}
.mini-list { margin: 0; padding-left: 16px; font-size: 11.5px; display: flex; flex-direction: column; gap: 3px; }
.table-wrap { width: 100%; overflow: hidden; border: 1px solid var(--line); border-radius: 10px; }
table { width: 100%; border-collapse: collapse; font-size: 12px; table-layout: fixed; }
th, td { padding: 7px 9px; text-align: left; border-bottom: 1px solid var(--line-soft); vertical-align: top; }
th { background: var(--soft); color: var(--mute); font-size: 10.5px; font-weight: 700; text-transform: uppercase; letter-spacing: .05em; }
tr:last-child td { border-bottom: none; }
.score-pill {
  display: inline-flex; align-items: center; justify-content: center;
  min-width: 28px; padding: 1px 6px; border-radius: 6px;
  font-weight: 800; font-variant-numeric: tabular-nums; font-size: 11.5px;
}
.band-high { background: var(--done-bg); color: var(--done-fg); }
.band-mid { background: var(--run-bg); color: var(--run-fg); }
.band-low { background: var(--np-bg); color: var(--np-fg); }
.band-off { background: var(--fail-bg); color: var(--fail-fg); }
.write-card {
  display: flex; flex-direction: column; gap: 5px;
  padding: 9px 11px; border: 1px solid var(--line); border-radius: 9px; background: #fff;
}
.write-head { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.write-id {
  padding: 1px 7px; border-radius: 6px; background: var(--strong); color: #fff;
  font-size: 11px; font-weight: 800; font-variant-numeric: tabular-nums;
}
.write-act {
  padding: 1px 7px; border-radius: 999px; background: var(--accent-soft);
  border: 1px solid var(--accent); color: var(--accent);
  font-size: 10.5px; font-weight: 700; text-transform: uppercase;
}
.write-dl {
  display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 3px 10px;
  margin: 0; font-size: 11.5px;
}
.write-dl dt { font-size: 10px; font-weight: 700; text-transform: uppercase; letter-spacing: .05em; color: var(--mute); }
.write-dl dd { margin: 0; }
@media (max-width: 520px) {
  body { padding: 8px 9px; }
  .tl-row { grid-template-columns: 22px minmax(0, 1fr); }
  .tl-time { grid-column: 2; text-align: left; padding: 2px 0 2px 2px; }
  .tl-rail { grid-row: 1 / 3; }
  .tl-body { grid-column: 2; }
  .write-dl { grid-template-columns: minmax(0, 1fr); }
  table, thead, tbody, th, td, tr { display: block; }
  thead { display: none; }
  tr { border-bottom: 1px solid var(--line); padding: 6px 8px; }
  td { border: none; padding: 2px 0; }
}
""".strip()


def wrap_html(title, body_html):
    doc = (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{esc(title)}</title>\n"
        f"<style>{COMMON_CSS}</style>\n"
        "</head>\n"
        f'<body><div class="wrap">{body_html}</div></body>\n'
        "</html>\n"
    )
    if len(doc.encode("utf-8")) > MAX_PREVIEW_BYTES:
        raise RenderError(f"Rendered HTML for {title!r} exceeds {MAX_PREVIEW_BYTES} bytes.")
    return doc


def svg_state_icon_inner(state):
    """Distinct geometric SVG shape per state (14x14 viewBox) for color-blind readability."""
    fg = STATE_META[state]["stroke"]
    if state == "done":
        return (
            f'<circle cx="7" cy="7" r="5.5" fill="none" stroke="{fg}" stroke-width="1.6"/>'
            f'<path d="M4.3 7.2 L6.2 9.1 L9.8 5.2" fill="none" stroke="{fg}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>'
        )
    if state == "running":
        return (
            f'<circle cx="7" cy="7" r="5.5" fill="none" stroke="{fg}" stroke-width="1.5" stroke-dasharray="22 10"/>'
            f'<polygon points="5.6,4.5 10.2,7 5.6,9.5" fill="{fg}"/>'
        )
    if state == "failed":
        return (
            f'<polygon points="7,1.2 12.8,7 7,12.8 1.2,7" fill="none" stroke="{fg}" stroke-width="1.5"/>'
            f'<path d="M5 5 L9 9 M9 5 L5 9" stroke="{fg}" stroke-width="1.6" stroke-linecap="round"/>'
        )
    if state == "not-proven":
        return (
            f'<polygon points="7,1.5 12.7,12 1.3,12" fill="none" stroke="{fg}" stroke-width="1.5" stroke-linejoin="round"/>'
            f'<text x="7" y="10.7" text-anchor="middle" font-size="8.2" font-weight="800" fill="{fg}" font-family="system-ui,sans-serif">?</text>'
        )
    if state == "planned":
        return (
            f'<rect x="1.8" y="1.8" width="10.4" height="10.4" rx="2.2" fill="none" stroke="{fg}" stroke-width="1.4" stroke-dasharray="2.6 1.8"/>'
            f'<path d="M4.6 7 H9.4 M7.4 5 L9.4 7 L7.4 9" fill="none" stroke="{fg}" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>'
        )
    # waits (padlock gate)
    return (
        f'<path d="M4.5 6.2 V4.5 A2.5 2.5 0 0 1 9.5 4.5 V6.2" fill="none" stroke="{fg}" stroke-width="1.5"/>'
        f'<rect x="3.2" y="6.2" width="7.6" height="6" rx="1.4" fill="none" stroke="{fg}" stroke-width="1.5"/>'
        f'<circle cx="7" cy="9.2" r="1" fill="{fg}"/>'
    )


def svg_state_icon(state, size=12):
    """Distinct geometric SVG shape per state for color-blind readability."""
    return f'<svg width="{size}" height="{size}" viewBox="0 0 14 14" aria-hidden="true">{svg_state_icon_inner(state)}</svg>'


def render_chip(state, label=None):
    text = label if label is not None else STATE_META[state]["label"]
    return f'<span class="chip st-{state}">{svg_state_icon(state, 12)}<span>{esc(text)}</span></span>'


def render_legend(states=STATES):
    chips = "".join(render_chip(state) for state in states)
    return f'<div class="legend"><span class="legend-label">Status</span>{chips}</div>'


def render_progress_bar(progress):
    if not progress:
        return ""
    pct = progress["pct"]
    base = f"{progress['done']} of {progress['total']} {progress['unit']}"
    return (
        '<div class="pbar-wrap">'
        f'<div class="pbar-meta"><span>{esc(base)}</span><span>{pct}%</span></div>'
        f'<div class="pbar-track" role="img" aria-label="{esc(base)}, {pct} percent">'
        f'<div class="pbar-fill" style="width:{pct}%"></div>'
        "</div></div>"
    )


def render_progress_ring(progress):
    if not progress:
        return ""
    pct = progress["pct"]
    radius = 15
    circ = 2 * math.pi * radius
    offset = circ * (1 - pct / 100)
    base = f"{progress['done']} of {progress['total']} {progress['unit']}"
    svg = (
        f'<svg width="40" height="40" viewBox="0 0 40 40" role="img" aria-label="{esc(base)}, {pct} percent">'
        '<circle cx="20" cy="20" r="15" fill="none" stroke="#dde9ec" stroke-width="4"/>'
        f'<circle cx="20" cy="20" r="15" fill="none" stroke="#055a6d" stroke-width="4" '
        f'stroke-linecap="round" stroke-dasharray="{circ:.2f}" stroke-dashoffset="{offset:.2f}" '
        'transform="rotate(-90 20 20)"/>'
        f'<text x="20" y="23.5" text-anchor="middle" font-size="9.5" font-weight="800" fill="#1a1446" '
        f'font-family="system-ui,sans-serif">{pct}%</text>'
        "</svg>"
    )
    return f'<div class="ring-row">{svg}<span class="ring-cap">{esc(base)}</span></div>'


def wrap_svg_lines(text, max_chars=18, max_lines=2):
    words = str(text).split()
    if not words:
        return [""]
    lines = []
    idx = 0
    while idx < len(words) and len(lines) < max_lines - 1:
        current = words[idx]
        idx += 1
        while idx < len(words) and len(current) + 1 + len(words[idx]) <= max_chars:
            current = f"{current} {words[idx]}"
            idx += 1
        lines.append(clip(current, max_chars))
    if idx < len(words):
        lines.append(clip(" ".join(words[idx:]), max_chars))
    return lines[:max_lines]


def render_svg_status_bar(counts):
    total = sum(counts.values())
    if total <= 0:
        return ""
    width = 600
    height = 14
    x = 0.0
    rects = []
    parts_label = []
    for state in COUNTED_STATES:
        count = counts.get(state, 0)
        if not count:
            continue
        seg = width * count / total
        rects.append(f'<rect x="{x:.1f}" y="0" width="{max(2.0, seg):.1f}" height="{height}" fill="{STATE_META[state]["fill"]}"/>')
        parts_label.append(f"{STATE_META[state]['label']}: {count}")
        x += seg
    aria = "; ".join(parts_label)
    return (
        f'<svg viewBox="0 0 {width} {height}" style="width:100%;height:12px;border-radius:999px;overflow:hidden;display:block" '
        f'role="img" aria-label="{esc(aria)}">{"".join(rects)}</svg>'
    )


def render_svg_flow(diagram, idx, used_states=None):
    """Inline SVG flow / dependency / approval-gate diagram."""
    title = require_str(diagram.get("title", "Flow"), f"diagrams[{idx}].title", max_len=140)
    nodes_raw = diagram.get("nodes")
    if not isinstance(nodes_raw, list) or not (2 <= len(nodes_raw) <= 6):
        raise RenderError(f"diagrams[{idx}].nodes must contain 2 to 6 nodes.")
    nodes = []
    by_id = {}
    for n_i, raw in enumerate(nodes_raw):
        if not isinstance(raw, dict):
            raise RenderError(f"diagrams[{idx}].nodes[{n_i}] must be an object.")
        nid = require_token_id(raw.get("id", f"n-{n_i + 1}"), f"diagrams[{idx}].nodes[{n_i}].id")
        if nid in by_id:
            raise RenderError(f"diagrams[{idx}] has duplicate node id {nid!r}.")
        label = require_str(raw.get("label"), f"diagrams[{idx}].nodes[{n_i}].label", max_len=80)
        state = require_state(raw.get("state", "planned"), f"diagrams[{idx}].nodes[{n_i}].state", allow_planned=True)
        if used_states is not None:
            used_states.add(state)
        gate = bool(raw.get("gate", False))
        node = {"id": nid, "label": label, "state": state, "gate": gate, "index": n_i}
        nodes.append(node)
        by_id[nid] = node

    edges_raw = diagram.get("edges")
    edges = []
    if edges_raw is None:
        for i in range(len(nodes) - 1):
            edges.append({"from": nodes[i]["id"], "to": nodes[i + 1]["id"], "label": "", "gate": False})
    else:
        if not isinstance(edges_raw, list):
            raise RenderError(f"diagrams[{idx}].edges must be a list.")
        for e_i, raw in enumerate(edges_raw):
            if not isinstance(raw, dict):
                raise RenderError(f"diagrams[{idx}].edges[{e_i}] must be an object.")
            src = require_str(raw.get("from"), f"diagrams[{idx}].edges[{e_i}].from")
            dst = require_str(raw.get("to"), f"diagrams[{idx}].edges[{e_i}].to")
            if src not in by_id or dst not in by_id:
                raise RenderError(f"diagrams[{idx}].edges[{e_i}] references unknown node ({src} -> {dst}).")
            elabel = require_str(raw.get("label", ""), f"diagrams[{idx}].edges[{e_i}].label", allow_empty=True, max_len=40)
            edges.append({"from": src, "to": dst, "label": elabel, "gate": bool(raw.get("gate", False))})

    # Layout in 1 row for <= 4 nodes, or 2 rows for 5-6 nodes so boxes stay legible on phones.
    cols = len(nodes) if len(nodes) <= 4 else math.ceil(len(nodes) / 2)
    rows = math.ceil(len(nodes) / cols)
    box_w, box_h = 160, 58
    gap_x, gap_y = 58, 62
    pad_x, pad_y = 14, 22
    has_skip_edge = any(
        (by_id[e["from"]]["index"] // cols == by_id[e["to"]]["index"] // cols)
        and abs((by_id[e["from"]]["index"] % cols) - (by_id[e["to"]]["index"] % cols)) > 1
        for e in edges
    )
    total_w = pad_x * 2 + cols * box_w + (cols - 1) * gap_x
    total_h = pad_y * 2 + rows * box_h + (rows - 1) * gap_y + (32 if has_skip_edge else 10)

    pos = {}
    for node in nodes:
        r = node["index"] // cols
        c = node["index"] % cols
        x = pad_x + c * (box_w + gap_x)
        y = pad_y + r * (box_h + gap_y)
        pos[node["id"]] = (x, y)

    marker_id = f"arr-{idx}"
    parts = [
        f'<defs><marker id="{marker_id}" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto">'
        '<path d="M 0 1 L 10 5 L 0 9 z" fill="#5b606b"/></marker></defs>'
    ]

    for edge in edges:
        sx, sy = pos[edge["from"]]
        dx, dy = pos[edge["to"]]
        sc = by_id[edge["from"]]["index"] % cols
        dc = by_id[edge["to"]]["index"] % cols
        if sy == dy and abs(sc - dc) > 1:
            x1, y1 = sx + box_w / 2, sy + box_h
            x2, y2 = dx + box_w / 2, dy + box_h + 4
            lane_y = sy + box_h + 22
            path_d = f"M {x1:.1f} {y1:.1f} L {x1:.1f} {lane_y:.1f} L {x2:.1f} {lane_y:.1f} L {x2:.1f} {y2:.1f}"
            mx, my = (x1 + x2) / 2, lane_y
            ly = lane_y + 18 if edge["gate"] else lane_y + 13
        elif sy == dy and sx < dx:
            x1, y1 = sx + box_w, sy + box_h / 2
            x2, y2 = dx - 4, dy + box_h / 2
            path_d = f"M {x1:.1f} {y1:.1f} L {x2:.1f} {y2:.1f}"
            mx, my = (x1 + x2) / 2, y1
            ly = y1 - 13 if edge["gate"] else y1 - 8
        elif sy == dy and sx > dx:
            x1, y1 = sx, sy + box_h / 2
            x2, y2 = dx + box_w + 4, dy + box_h / 2
            path_d = f"M {x1:.1f} {y1:.1f} L {x2:.1f} {y2:.1f}"
            mx, my = (x1 + x2) / 2, y1
            ly = y1 - 13 if edge["gate"] else y1 - 8
        else:
            x1, y1 = sx + box_w / 2, sy + box_h
            x2, y2 = dx + box_w / 2, dy - 4
            mid_y = (y1 + y2) / 2
            path_d = f"M {x1:.1f} {y1:.1f} L {x1:.1f} {mid_y:.1f} L {x2:.1f} {mid_y:.1f} L {x2:.1f} {y2:.1f}"
            mx, my = (x1 + x2) / 2, mid_y
            ly = mid_y - 12 if edge["gate"] else mid_y - 7
        stroke = "#5a43a8" if edge["gate"] else "#5b606b"
        dash = ' stroke-dasharray="4 3"' if edge["gate"] else ""
        parts.append(
            f'<path d="{path_d}" fill="none" stroke="{stroke}" stroke-width="1.6"{dash} marker-end="url(#{marker_id})"/>'
        )
        if edge["gate"]:
            parts.append(
                f'<g transform="translate({mx - 8:.1f},{my - 8:.1f})">'
                '<circle cx="8" cy="8" r="8" fill="#ebe7f8" stroke="#3c2a7a" stroke-width="1.2"/>'
                '<path d="M5.7 7.6 V6.3 A2.3 2.3 0 0 1 10.3 6.3 V7.6" fill="none" stroke="#3c2a7a" stroke-width="1.3"/>'
                '<rect x="4.6" y="7.6" width="6.8" height="4.8" rx="1" fill="none" stroke="#3c2a7a" stroke-width="1.3"/>'
                "</g>"
            )
        if edge["label"]:
            parts.append(
                f'<text x="{mx:.1f}" y="{ly:.1f}" text-anchor="middle" font-size="9.5" font-weight="600" '
                f'fill="#5b606b" font-family="system-ui,sans-serif">{esc(edge["label"])}</text>'
            )

    for node in nodes:
        x, y = pos[node["id"]]
        nstate = node["state"]
        meta = STATE_META[nstate]
        lines = wrap_svg_lines(node["label"], max_chars=15 if node["gate"] else 19, max_lines=2)
        if nstate == "planned":
            parts.append(
                f'<rect x="{x}" y="{y}" width="{box_w}" height="{box_h}" rx="9" '
                f'fill="{meta["bg"]}" stroke="{meta["border"]}" stroke-width="1.6" stroke-dasharray="5 3"/>'
            )
        else:
            parts.append(
                f'<rect x="{x}" y="{y}" width="{box_w}" height="{box_h}" rx="9" fill="#ffffff" stroke="{meta["border"]}" stroke-width="1.6"/>'
                f'<rect x="{x}" y="{y}" width="6" height="{box_h}" rx="3" fill="{meta["fill"]}"/>'
            )
        start_y = y + (26 if len(lines) == 1 else 20)
        for li, line in enumerate(lines):
            parts.append(
                f'<text x="{x + 14}" y="{start_y + li * 13}" font-size="11" font-weight="700" '
                f'fill="#1a1446" font-family="system-ui,sans-serif">{esc(line)}</text>'
            )
        parts.append(
            f'<g transform="translate({x + 14},{y + box_h - 17}) scale(0.75)">{svg_state_icon_inner(nstate)}</g>'
            f'<text x="{x + 28}" y="{y + box_h - 8}" font-size="9.5" font-weight="700" '
            f'fill="{meta["fg"]}" font-family="system-ui,sans-serif">{esc(meta["label"])}</text>'
        )
        if node["gate"]:
            gx, gy = x + box_w - 20, y + 6
            parts.append(
                f'<g transform="translate({gx},{gy})">'
                '<circle cx="7" cy="7" r="7" fill="#ebe7f8" stroke="#3c2a7a" stroke-width="1.2"/>'
                '<path d="M5 6.8 V5.6 A2 2 0 0 1 9 5.6 V6.8" fill="none" stroke="#3c2a7a" stroke-width="1.2"/>'
                '<rect x="4" y="6.8" width="6" height="4.2" rx="1" fill="none" stroke="#3c2a7a" stroke-width="1.2"/>'
                "</g>"
            )

    caption = diagram.get("caption", "")
    cap_html = f'<div class="sub">{esc(caption)}</div>' if caption else ""
    d_code = diagram.get("code")
    if d_code:
        head_html = f'<div class="svg-head"><span class="item-code">{esc(d_code)}</span><div class="section-title">{esc(title)}</div></div>'
    else:
        head_html = f'<div class="section-title">{esc(title)}</div>'
    return (
        '<div class="svg-box">'
        + head_html
        + f'<svg viewBox="0 0 {total_w} {total_h}" style="max-width:{total_w}px" role="img" aria-label="{esc(title)}">'
        + "".join(parts)
        + "</svg>"
        + cap_html
        + "</div>"
    )


def render_svg_before_after(diagram, idx):
    title = require_str(diagram.get("title", "Before and after"), f"diagrams[{idx}].title", max_len=140)
    before = diagram.get("before")
    after = diagram.get("after")
    if not isinstance(before, dict) or not isinstance(after, dict):
        raise RenderError(f"diagrams[{idx}] before-after requires before and after objects.")
    b_title = require_str(before.get("label", "Before"), f"diagrams[{idx}].before.label", max_len=60)
    a_title = require_str(after.get("label", "After"), f"diagrams[{idx}].after.label", max_len=60)
    b_lines = [require_str(x, f"diagrams[{idx}].before.items[{i}]", max_len=80) for i, x in enumerate(before.get("items", []))]
    a_lines = [require_str(x, f"diagrams[{idx}].after.items[{i}]", max_len=80) for i, x in enumerate(after.get("items", []))]
    if not b_lines or not a_lines:
        raise RenderError(f"diagrams[{idx}] before and after each require at least one item.")

    rows = max(len(b_lines), len(a_lines))
    box_w, pad, arrow_w = 246, 12, 44
    box_h = 34 + rows * 20 + 10
    total_w = pad * 2 + box_w * 2 + arrow_w
    total_h = pad * 2 + box_h
    mid_y = pad + box_h / 2
    marker_id = f"ba-{idx}"
    ax1 = pad + box_w + 4
    ax2 = pad + box_w + arrow_w - 6
    rx = pad + box_w + arrow_w

    svg_parts = [
        f'<defs><marker id="{marker_id}" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto">'
        '<path d="M 0 1 L 10 5 L 0 9 z" fill="#055a6d"/></marker></defs>',
        f'<rect x="{pad}" y="{pad}" width="{box_w}" height="{box_h}" rx="9" fill="#f8fbfc" stroke="#c2d6d9" stroke-width="1.5"/>',
        f'<text x="{pad + 12}" y="{pad + 22}" font-size="11.5" font-weight="800" fill="#5b606b" font-family="system-ui,sans-serif">{esc(b_title)}</text>',
        f'<line x1="{ax1}" y1="{mid_y:.1f}" x2="{ax2}" y2="{mid_y:.1f}" stroke="#055a6d" stroke-width="2" marker-end="url(#{marker_id})"/>',
        f'<rect x="{rx}" y="{pad}" width="{box_w}" height="{box_h}" rx="9" fill="#e3f3f5" stroke="#055a6d" stroke-width="1.6"/>',
        f'<text x="{rx + 12}" y="{pad + 22}" font-size="11.5" font-weight="800" fill="#055a6d" font-family="system-ui,sans-serif">{esc(a_title)}</text>',
    ]
    for i, item in enumerate(b_lines):
        svg_parts.append(
            f'<text x="{pad + 12}" y="{pad + 44 + i * 20}" font-size="11" fill="#343741" font-family="system-ui,sans-serif">- {esc(clip(item, 36))}</text>'
        )
    for i, item in enumerate(a_lines):
        svg_parts.append(
            f'<text x="{rx + 12}" y="{pad + 44 + i * 20}" font-size="11" font-weight="600" fill="#1a1446" font-family="system-ui,sans-serif">- {esc(clip(item, 36))}</text>'
        )
    caption = diagram.get("caption", "")
    cap_html = f'<div class="sub">{esc(caption)}</div>' if caption else ""
    return (
        '<div class="svg-box">'
        f'<div class="section-title">{esc(title)}</div>'
        f'<svg viewBox="0 0 {total_w} {total_h}" style="max-width:{total_w}px" role="img" aria-label="{esc(title)}">'
        + "".join(svg_parts)
        + "</svg>"
        + cap_html
        + "</div>"
    )


def render_diagrams(diagrams, used_states=None):
    if not diagrams:
        return ""
    if not isinstance(diagrams, list):
        raise RenderError("diagrams must be a list.")
    out = []
    for idx, diagram in enumerate(diagrams):
        if not isinstance(diagram, dict):
            raise RenderError(f"diagrams[{idx}] must be an object.")
        kind = diagram.get("type", "flow")
        if kind in ("flow", "dependencies", "gates"):
            out.append(render_svg_flow(diagram, idx, used_states=used_states))
        elif kind == "before-after":
            out.append(render_svg_before_after(diagram, idx))
        else:
            raise RenderError(f"diagrams[{idx}].type must be flow, dependencies, gates or before-after (got {kind!r}).")
    return "".join(out)


class CodeBook:
    """Give the item codes of one render.

    An item keeps its code from the earlier codes.json, and a new item gets a number never used
    before, so a code the owner saw names one item only. A call is known by the item id of the
    facts. Other items, and calls without an id, are known by their label: a changed label is a
    new item with a new number.
    """

    def __init__(self, previous=None, *, revising=False):
        self.revising = revising
        previous = previous if isinstance(previous, dict) else {}
        codes = previous.get("codes") if isinstance(previous.get("codes"), dict) else {}
        self.prior = {
            code: entry for code, entry in codes.items() if CODE_KEY_RE.fullmatch(code) and isinstance(entry, dict)
        }
        self.highest = {}
        for code in self.prior:
            self._use(code)
        highest = previous.get("highest") if isinstance(previous.get("highest"), dict) else {}
        for prefix, number in highest.items():
            if isinstance(number, int) and number > self.highest.get(prefix, 0):
                self.highest[prefix] = number
        self.codes = {}
        self.findings = []

    def _use(self, code):
        prefix, number = CODE_KEY_RE.fullmatch(code).groups()
        self.highest[prefix] = max(self.highest.get(prefix, 0), int(number))

    def revision_call_id(self, label):
        """An in-place revision without an id must name exactly one earlier call tile."""
        matches = [entry.get("itemId") for code, entry in self.prior.items()
                   if CODE_KEY_RE.fullmatch(code)[1] == "C" and entry.get("label") == label]
        if not label or len(matches) != 1 or not matches[0] or matches[0] == "waits":
            raise RenderError(f"Revised call {label!r} needs a unique earlier title or an itemId.")
        return matches[0]

    def give(self, prefix, *, section, item_id, label, place, key=None, reuse=False, wanted=None):
        """Return the code of one item.

        `key` is the item id that the facts give, else None. With `reuse`, an item that has a code
        in this render already keeps it: a waits row names a call of the page. `wanted` is a code
        that the facts name for the item.
        """
        code = None
        if reuse:
            # Within this page even a generated id identifies an exact waits row.
            code = next((c for c, entry in self.codes.items() if CODE_KEY_RE.fullmatch(c)[1] == prefix
                         and (entry["itemId"] == key if key is not None else entry["label"] == label)), None)
        if code is None:
            # Across pages a generated id is only a position. Prefer an explicit
            # identity over a matching label if the two name different calls.
            for candidate, entry in self.prior.items():
                if candidate in self.codes or CODE_KEY_RE.fullmatch(candidate)[1] != prefix:
                    continue
                if key is None or entry.get("generatedId"):
                    if entry.get("label") != label:
                        continue
                    if code is None:
                        code = candidate
                if key is not None and entry.get("itemId") == key:
                    code = candidate
                    break
            if code is None:
                code = f"{prefix}{self.highest.get(prefix, 0) + 1}"
            self._use(code)
            earlier = self.prior.get(code, {})
            self.codes[code] = {"section": section, "itemId": item_id or earlier.get("itemId") or "waits",
                                "label": label, "place": place}
            if prefix == "C":
                generated = earlier.get("generatedId", key is None) if self.revising else key is None
                self.codes[code]["generatedId"] = generated
        if wanted is not None and wanted != code:
            if isinstance(wanted, str) and wanted in self.prior:
                raise RenderError(
                    f"{place}.code {wanted!r} names another item in codes.json ({self.prior[wanted].get('label')!r})."
                )
            self.findings.append(f"form: {place}.code: the item code is {code}, not {wanted!r}")
        return code

    def document(self, codes=None):
        """Return the codes.json content: the codes, and the highest number used for each prefix."""
        order = lambda item: (CODE_PREFIX_ORDER.get(item[0], 99), item[0])
        return {"codes": sort_codes(self.codes if codes is None else codes),
                "highest": dict(sorted(self.highest.items(), key=order))}


def sort_codes(codes):
    def key_fn(item):
        code = item[0]
        m = CODE_KEY_RE.fullmatch(code)
        if m:
            return (CODE_PREFIX_ORDER.get(m.group(1), 99), int(m.group(2)), code)
        return (99, 0, code)

    return dict(sorted(codes.items(), key=key_fn))


def word_count(text):
    return len(str(text).split())


def has_multiple_sentences(text):
    return bool(SENTENCE_BREAK_RE.search(str(text).strip()))


def is_sentence_label(text):
    cleaned = str(text).strip()
    return bool(LABEL_END_PUNCT_RE.search(cleaned) or has_multiple_sentences(cleaned))


def check_form(data, *, is_revise=False):
    """Report form limits separately from missing or malformed facts."""
    findings = []

    def add(place, rule):
        findings.append(f"form: {place}: {rule}")

    if not isinstance(data, dict):
        return findings

    mode = data.get("mode", "project")
    check_waits = (mode == "project" and not is_revise) or (is_revise and data.get("waits") is not None)
    if check_waits:
        waits = data.get("waits") if isinstance(data.get("waits"), dict) else {}
        call_count = None
        if isinstance(data.get("calls"), list) and (not is_revise or data.get("calls")):
            call_count = len(data["calls"])
        elif isinstance(data.get("callsSummary"), list):
            call_count = len(data["callsSummary"])
        elif isinstance(waits.get("groups"), list):
            call_count = sum(len(g.get("calls", [])) for g in waits["groups"] if isinstance(g, dict) and isinstance(g.get("calls"), list))

        gates = waits.get("gates") if isinstance(waits.get("gates"), list) else []
        if call_count is not None:
            if call_count > 0 and not gates:
                add("waits.gates", f"needs gate lines for open calls ({call_count} open, 0 gates)")
            elif len(gates) > call_count:
                add("waits.gates", f"at most 1 gate line per open call ({len(gates)} gates for {call_count} open)")

        if waits.get("diagrams"):
            add("waits.diagrams", "use waits.gates lines instead of custom diagrams in What waits")

        note = waits.get("approvalNote") or ""
        if note and word_count(note) > FORM_LIMITS["max_waits_note_words"]:
            add(
                "waits.approvalNote",
                f"at most {FORM_LIMITS['max_waits_note_words']} words (got {word_count(note)})",
            )

        faster = waits.get("faster")
        if isinstance(faster, list) and len(faster) > FORM_LIMITS["max_faster"]:
            add("waits.faster", f"at most {FORM_LIMITS['max_faster']} suggestions (got {len(faster)})")

    happened = data.get("happened")
    if isinstance(happened, dict) and isinstance(happened.get("paths"), list):
        paths = happened["paths"]
        if not FORM_LIMITS["min_paths"] <= len(paths) <= FORM_LIMITS["max_paths"]:
            add("happened.paths", f"must have {FORM_LIMITS['min_paths']} to {FORM_LIMITS['max_paths']} paths (got {len(paths)})")
        for idx, entry in enumerate(paths):
            if not isinstance(entry, dict):
                continue
            place = f"happened.paths[{idx}]"
            words = word_count(entry.get("name", ""))
            if words > FORM_LIMITS["max_label_words"]:
                add(f"{place}.name", f"at most {FORM_LIMITS['max_label_words']} words (got {words})")
            for key in ("delivers", "helps"):
                if has_multiple_sentences(entry.get(key, "")):
                    add(f"{place}.{key}", "must be 1 sentence")

    answer = data.get("answer")
    if isinstance(answer, dict):
        points = answer.get("points")
        if isinstance(points, list) and len(points) > FORM_LIMITS["max_answer_points"]:
            add("answer.points", f"at most {FORM_LIMITS['max_answer_points']} points (got {len(points)})")
        if len(SENTENCE_BREAK_RE.findall(str(answer.get("short", "")))) > 1:
            add("answer.short", "at most 2 sentences")

    status = data.get("status")
    if isinstance(status, dict):
        groups = status.get("groups") if isinstance(status.get("groups"), list) else []
        if not (FORM_LIMITS["min_areas"] <= len(groups) <= FORM_LIMITS["max_areas"]):
            add(
                "status.groups",
                f"must have {FORM_LIMITS['min_areas']} to {FORM_LIMITS['max_areas']} areas (got {len(groups)})",
            )

        leaf_count = 0

        def walk_items(items, prefix, depth):
            nonlocal leaf_count
            for idx, item in enumerate(items):
                if not isinstance(item, dict):
                    continue
                path = f"{prefix}[{idx}]"
                label = item.get("label") or ""
                lw = word_count(label)
                if lw > FORM_LIMITS["max_label_words"]:
                    add(f"{path}.label", f"at most {FORM_LIMITS['max_label_words']} words (got {lw})")
                if is_sentence_label(label):
                    add(f"{path}.label", "must be a short label, not a sentence")

                detail = item.get("detail") or ""
                if detail:
                    dw = word_count(detail)
                    if dw > FORM_LIMITS["max_detail_words"]:
                        add(f"{path}.detail", f"at most {FORM_LIMITS['max_detail_words']} words (got {dw})")
                    if has_multiple_sentences(detail):
                        add(f"{path}.detail", "must be 1 sentence")

                proof = item.get("proof")
                source = str(item.get("source") or "").strip()
                if depth == 0:
                    if not proof:
                        add(path, "top item must include proof")
                    if not source:
                        add(path, "top item must include source")
                else:
                    if proof or source:
                        add(path, "child item should omit proof and source")

                children = item.get("children")
                if isinstance(children, list) and children:
                    if depth >= FORM_LIMITS["max_tree_depth"]:
                        add(f"{path}.children", "nested children are not allowed")
                    if len(children) > FORM_LIMITS["max_children"]:
                        add(
                            f"{path}.children",
                            f"at most {FORM_LIMITS['max_children']} children (got {len(children)})",
                        )
                    walk_items(children, f"{path}.children", depth + 1)
                else:
                    leaf_count += 1

        for g_i, group in enumerate(groups):
            if not isinstance(group, dict):
                continue
            g_name = group.get("name") or ""
            gw = word_count(g_name)
            if gw > FORM_LIMITS["max_area_name_words"]:
                add(
                    f"status.groups[{g_i}].name",
                    f"at most {FORM_LIMITS['max_area_name_words']} words (got {gw})",
                )
            if OTHER_AREA_RE.search(g_name):
                add(f"status.groups[{g_i}].name", 'no catch-all area for "other"')
            if QUESTION_AREA_RE.search(g_name):
                add(f"status.groups[{g_i}].name", "do not put a free question in a status area")
            items = group.get("items")
            if isinstance(items, list):
                walk_items(items, f"status.groups[{g_i}].items", 0)

        if leaf_count > FORM_LIMITS["max_leaf_items"]:
            add("status", f"at most {FORM_LIMITS['max_leaf_items']} leaf items (got {leaf_count})")

        s_diagrams = status.get("diagrams") if isinstance(status.get("diagrams"), list) else []
        if len(s_diagrams) > FORM_LIMITS["max_status_diagrams"]:
            add(
                "status.diagrams",
                f"at most {FORM_LIMITS['max_status_diagrams']} diagram (got {len(s_diagrams)})",
            )

        roadmap = status.get("roadmap") if isinstance(status.get("roadmap"), list) else []
        if len(roadmap) > FORM_LIMITS["max_roadmap_steps"]:
            add(
                "status.roadmap",
                f"at most {FORM_LIMITS['max_roadmap_steps']} steps (got {len(roadmap)})",
            )
        for r_i, step in enumerate(roadmap):
            if isinstance(step, dict) and str(step.get("detail") or "").strip():
                add(f"status.roadmap[{r_i}].detail", "roadmap steps must omit detail")

        sources = status.get("sources") if isinstance(status.get("sources"), list) else []
        if not sources:
            add("status.sources", "include at least 1 dated source")
        elif len(sources) > FORM_LIMITS["max_sources"]:
            add("status.sources", f"at most {FORM_LIMITS['max_sources']} entries (got {len(sources)})")
        for s_i, src in enumerate(sources):
            if isinstance(src, str) and not DATE_RE.search(src):
                add(f"status.sources[{s_i}]", "include a date on each source entry")

        gaps = status.get("gaps") if isinstance(status.get("gaps"), list) else []
        if len(gaps) > FORM_LIMITS["max_gaps"]:
            add("status.gaps", f"at most {FORM_LIMITS['max_gaps']} entries (got {len(gaps)})")

        sgates = status.get("gates") if isinstance(status.get("gates"), list) else []
        if len(sgates) > FORM_LIMITS["max_gates"]:
            add("status.gates", f"at most {FORM_LIMITS['max_gates']} entries (got {len(sgates)})")

    return findings


def render_roadmap(steps, used_states=None, book=None):
    if not steps:
        return ""
    if not isinstance(steps, list):
        raise RenderError("roadmap must be a list of step objects.")
    cards = []
    for idx, step in enumerate(steps, 1):
        if not isinstance(step, dict):
            raise RenderError(f"roadmap[{idx - 1}] must be an object.")
        label = require_str(step.get("label"), f"roadmap[{idx - 1}].label", max_len=120)
        state = require_state(
            step.get("state", "waits" if step.get("gate") else "planned"),
            f"roadmap[{idx - 1}].state",
            allow_planned=True,
        )
        if used_states is not None:
            used_states.add(state)
        detail = require_str(step.get("detail", ""), f"roadmap[{idx - 1}].detail", allow_empty=True, max_len=240)
        cost = require_str(step.get("cost", ""), f"roadmap[{idx - 1}].cost", allow_empty=True, max_len=80)
        code = (book or CodeBook()).give("R", section="status", item_id="status", label=label,
                                         place=f"status.roadmap[{idx - 1}]")
        cls_parts = ["rm-step"]
        if state == "planned":
            cls_parts.append("rm-planned")
        if step.get("recommended"):
            cls_parts.append("hi")
        head_tag = f"Step {idx}" + (" (First)" if step.get("recommended") else "")
        pills = [render_chip(state)]
        if cost:
            pills.append(f'<span class="pill">Cost: {esc(cost)}</span>')
        cards.append(
            f'<div class="{" ".join(cls_parts)}">'
            f'<div class="rm-head"><span class="item-code">{esc(code)}</span><span class="rm-num">{esc(head_tag)}</span></div>'
            f'<div class="rm-label">{esc(label)}</div>'
            + (f'<div class="rm-detail">{esc(detail)}</div>' if detail else "")
            + f'<div class="pill-row">{"".join(pills)}</div>'
            + "</div>"
        )
    return (
        '<div class="card">'
        '<div class="card-head"><span class="card-title">Roadmap</span>'
        f'<span class="count-badge">{len(steps)} step{"s" if len(steps) != 1 else ""}</span></div>'
        f'<div class="roadmap">{"".join(cards)}</div>'
        "</div>"
    )


def resolve_tree_nodes(items, prefix, counts=None, book=None):
    """Validate tree items, refuse explicit state on parents, derive parent states, and count leaves.

    With a code book, give each leaf an `S<n>` code.
    """
    if not isinstance(items, list) or not items:
        raise RenderError(f"{prefix} must be a non-empty list.")
    resolved = []
    for idx, raw in enumerate(items):
        if not isinstance(raw, dict):
            raise RenderError(f"{prefix}[{idx}] must be an object.")
        path = f"{prefix}[{idx}]"
        label = require_str(raw.get("label"), f"{path}.label", max_len=160)
        detail = require_str(raw.get("detail", ""), f"{path}.detail", allow_empty=True, max_len=300)
        progress = parse_progress(raw.get("progress"), f"{path}.progress")
        proof = raw.get("proof")
        if proof is not None and proof not in PROOFS:
            raise RenderError(f"{path}.proof must be one of {', '.join(PROOFS)}.")
        source = require_str(raw.get("source", ""), f"{path}.source", allow_empty=True, max_len=160)

        children_raw = raw.get("children")
        if children_raw is not None and not isinstance(children_raw, list):
            raise RenderError(f"{path}.children must be a list.")
        code = None
        if children_raw:
            if "state" in raw:
                raise RenderError(
                    f"{path}.state is not allowed when children are present; state is derived from its children."
                )
            children = resolve_tree_nodes(children_raw, f"{path}.children", counts=counts, book=book)
            state = derive_state([child["state"] for child in children])
        else:
            children = []
            state = require_state(raw.get("state"), f"{path}.state")
            if counts is not None:
                counts[state] += 1
            if book is not None:
                code = book.give("S", section="status", item_id="status", label=label, place=path)

        resolved.append(
            {
                "code": code,
                "label": label,
                "state": state,
                "detail": detail,
                "progress": progress,
                "proof": proof,
                "source": source,
                "children": children,
            }
        )
    return resolved


def render_resolved_tree(nodes, depth=0):
    if not nodes:
        return ""
    rows = []
    for node in nodes:
        meta_parts = []
        if node["proof"]:
            meta_parts.append(f'<span class="proof">{esc(node["proof"])}</span>')
        if node["source"]:
            meta_parts.append(f"<span>{esc(node['source'])}</span>")
        child_html = ""
        if node["children"]:
            child_html = f'<div class="tree-children">{render_resolved_tree(node["children"], depth + 1)}</div>'
        code_html = f'<span class="item-code">{esc(node["code"])}</span>' if node.get("code") else ""
        rows.append(
            '<li class="tree-node"><div class="node-box">'
            f'<div class="node-head">{code_html}<span class="node-label">{esc(node["label"])}</span>{render_chip(node["state"])}</div>'
            + (f'<div class="node-detail">{esc(node["detail"])}</div>' if node["detail"] else "")
            + render_progress_bar(node["progress"])
            + (f'<div class="node-meta">{"".join(meta_parts)}</div>' if meta_parts else "")
            + "</div>"
            + child_html
            + "</li>"
        )
    cls = "tree tree-root" if depth == 0 else "tree"
    return f'<ul class="{cls}">{"".join(rows)}</ul>'


def render_tree_nodes(items, prefix, depth=0):
    if not isinstance(items, list) or not items:
        return ""
    return render_resolved_tree(resolve_tree_nodes(items, prefix), depth=depth)


# ---- Item HTML Renderers ----

def format_window_text(window):
    if not isinstance(window, dict):
        return ""
    start = window.get("start", "")
    end = window.get("end", "")
    label = window.get("label", "")
    if start and end:
        text = f"{start} to {end}"
        return f"{text} ({label})" if label else text
    return str(label or start or end)


def text_rows(raw, name, fields):
    """Read flat records with required text fields, without accepting caller-supplied codes."""
    if not isinstance(raw, list):
        raise RenderError(f"{name} must be a list.")
    rows = []
    for idx, entry in enumerate(raw):
        place = f"{name}[{idx}]"
        if not isinstance(entry, dict):
            raise RenderError(f"{place} must be an object.")
        rows.append({key: require_str(entry.get(key), f"{place}.{key}") for key in fields})
    return rows


def render_fact_cards(rows, heading, title_key, fields):
    if not rows:
        return ""
    cards = []
    for row in rows:
        badge = f'<span class="item-code">{esc(row["code"])}</span>' if "code" in row else ""
        lines = "".join(
            f'<p class="node-detail"><strong>{esc(label)}:</strong> {esc(row[key])}</p>' for key, label in fields
        )
        cards.append(
            f'<div class="card"><div class="node-head">{badge}'
            f'<span class="node-label">{esc(row[title_key])}</span></div>{lines}</div>'
        )
    return f'<section class="wrap"><h3 class="card-title">{esc(heading)}</h3><div class="grid">{"".join(cards)}</div></section>'


def render_waits_html(waits_raw, calls_all, window, round_info, book=None):
    """Render What waits. A row keeps the code of its call; see CodeBook."""
    book = book if book is not None else CodeBook()
    waits = waits_raw if isinstance(waits_raw, dict) else {}
    window_text = format_window_text(window)
    total_calls = len(calls_all)
    headline = f"{total_calls} call{'s' if total_calls != 1 else ''} wait{'s' if total_calls == 1 else ''} on you" if total_calls else "No calls wait on you"
    if total_calls == 0:
        headline = "0 calls wait on you"

    top_pills = []
    if window_text:
        top_pills.append(f'<span class="pill">Window: {esc(window_text)}</span>')
    top_pills.append(render_chip("waits" if total_calls else "done", f"{total_calls} open" if total_calls else "Clear"))

    body = [
        '<div class="top">'
        f'<div class="top-main"><span class="eyebrow">Owner calls</span><h2 class="headline">{esc(headline)}</h2>'
        + (
            '<p class="sub">Pick an option in each call tile below. Only you can unlock these gates.</p>'
            if total_calls
            else '<p class="sub">Nothing requires an owner decision in this window.</p>'
        )
        + "</div>"
        f'<div class="pill-row">{"".join(top_pills)}</div>'
        "</div>"
    ]

    if round_info and round_info["total_rounds"] > 1:
        r_num = round_info["round"]
        r_tot = round_info["total_rounds"]
        shown = round_info["shown_calls"]
        rem = total_calls - shown
        rounds_left = r_tot - r_num
        next_phrase = "the next linked round" if rounds_left <= 1 else "the remaining linked rounds"
        if rem > 0:
            call_word = "call" if total_calls == 1 else "calls"
            rem_word = "call follows" if rem == 1 else "calls follow"
            banner_text = (
                f"Round {r_num} of {r_tot}: showing {shown} of {total_calls} {call_word} now; "
                f"{rem} more {rem_word} in {next_phrase} after you submit."
            )
        else:
            if total_calls == 0:
                shown_phrase = "0 calls wait on you"
            elif total_calls == 1:
                shown_phrase = "showing 1 of 1 call now"
            else:
                shown_phrase = f"showing all {total_calls} calls now"
            if round_info.get("tickets_follow"):
                follow_phrase = f"only the ticket changes item follows in {next_phrase} after you submit."
            else:
                follow_phrase = f"the remaining items follow in {next_phrase} after you submit."
            banner_text = f"Round {r_num} of {r_tot}: {shown_phrase}; {follow_phrase}"
        body.append(f'<div class="banner">{esc(banner_text)}</div>')

    # Group calls by area (either explicit waits.groups or derived from calls).
    call_round_map = round_info["call_round_map"] if round_info else {}
    if waits.get("groups") is not None and not isinstance(waits["groups"], list):
        raise RenderError("waits.groups must be a list.")
    explicit_groups = bool(waits.get("groups"))
    if explicit_groups:
        groups = waits["groups"]
    else:
        grouped = {}
        order = []
        for idx, call in enumerate(calls_all, 1):
            area = call.get("area") or "General"
            if area not in grouped:
                grouped[area] = []
                order.append(area)
            grouped[area].append((idx, call))
        # Rows of a revision come from callsSummary; rows of a new page from calls, with their codes.
        groups = [
            {
                "name": area,
                "calls": [
                    {
                        "code": call.get("code"),
                        "itemId": call.get("itemId"),
                        "key": call.get("key", call.get("itemId")),
                        "place": call.get("place", f"callsSummary[{idx - 1}]"),
                        "title": call.get("title"),
                        "summary": call.get("summary") or call.get("prompt") or "",
                        "state": call.get("state", "waits"),
                        "round": call_round_map.get(call.get("itemId"), 1),
                    }
                    for idx, call in grouped[area]
                ],
            }
            for area in order
        ]

    used_states = set()
    if groups:
        cards = []
        for g_i, group in enumerate(groups):
            if not isinstance(group, dict):
                raise RenderError(f"waits.groups[{g_i}] must be an object.")
            if "state" in group:
                raise RenderError(
                    f"waits.groups[{g_i}].state is not allowed; group state is derived from its items."
                )
            g_name = require_str(group.get("name"), f"waits.groups[{g_i}].name", max_len=80)
            g_calls = group.get("calls", [])
            if not isinstance(g_calls, list):
                raise RenderError(f"waits.groups[{g_i}].calls must be a list.")
            rows_html = []
            for c_i, c in enumerate(g_calls):
                if not isinstance(c, dict):
                    raise RenderError(f"waits.groups[{g_i}].calls[{c_i}] must be an object.")
                ctitle = require_str(c.get("title"), f"waits.groups[{g_i}].calls[{c_i}].title", max_len=200)
                csum = require_str(c.get("summary", ""), f"waits.groups[{g_i}].calls[{c_i}].summary", allow_empty=True, max_len=240)
                cstate = require_state(c.get("state", "waits"), f"waits.groups[{g_i}].calls[{c_i}].state")
                used_states.add(cstate)
                cplace = c.get("place") or f"waits.groups[{g_i}].calls[{c_i}]"
                code_str = book.give("C", section="calls", item_id=c.get("itemId"), label=ctitle, place=cplace,
                                     key=c.get("key", c.get("itemId")), reuse=True, wanted=c.get("code"))
                cround = c.get("round", 1)
                round_pill = f'<span class="pill accent">Round {cround}</span>' if round_info and round_info["total_rounds"] > 1 and cround > 1 else ""
                rows_html.append(
                    '<div class="call-row">'
                    f'<div class="call-row-head"><span class="call-num">{esc(code_str)}</span>'
                    f'<span class="call-title">{esc(ctitle)}</span>{round_pill}{render_chip(cstate)}</div>'
                    + (f'<div class="call-sum">{esc(csum)}</div>' if csum else "")
                    + "</div>"
                )
            cards.append(
                '<div class="card">'
                f'<div class="card-head"><span class="card-title">{esc(g_name)}</span>'
                f'<span class="count-badge">{len(g_calls)} call{"s" if len(g_calls) != 1 else ""}</span></div>'
                f'<div class="call-list">{"".join(rows_html)}</div>'
                "</div>"
            )
        body.append(f'<div class="grid">{"".join(cards)}</div>')
    else:
        body.append('<div class="banner ok">All clear: no open calls wait on your decision.</div>')

    if waits.get("gates"):
        gates_raw = waits["gates"]
        if not isinstance(gates_raw, list):
            raise RenderError("waits.gates must be a list of gate objects.")
        gate_diagrams = []
        for gi, gate in enumerate(gates_raw):
            if not isinstance(gate, dict):
                raise RenderError(f"waits.gates[{gi}] must be an object.")
            g_from = require_str(gate.get("from"), f"waits.gates[{gi}].from", max_len=80)
            g_mid = require_str(gate.get("gate"), f"waits.gates[{gi}].gate", max_len=80)
            g_to = require_str(gate.get("to"), f"waits.gates[{gi}].to", max_len=80)
            g_state = require_state(gate.get("state", "waits"), f"waits.gates[{gi}].state", allow_planned=True)
            g_title = gate.get("title") or f"Approval gate {gi + 1}"
            # An untitled gate is known by its line, not by its place.
            g_code = book.give("G", section="waits", item_id="waits", label=gate.get("title") or f"{g_from} / {g_mid} / {g_to}",
                               place=f"waits.gates[{gi}]")
            gate_diagrams.append({
                "type": "gates",
                "code": g_code,
                "title": g_title,
                "nodes": [
                    {"id": "src", "label": g_from, "state": "done"},
                    {"id": "gate", "label": g_mid, "state": g_state, "gate": True},
                    {"id": "dst", "label": g_to, "state": "planned"},
                ],
                "edges": [
                    {"from": "src", "to": "gate", "gate": True},
                    {"from": "gate", "to": "dst"},
                ],
            })
        body.append(render_diagrams(gate_diagrams, used_states=used_states))

    faster = text_rows(waits.get("faster", []), "waits.faster", ("title", "removes", "step"))
    for idx, suggestion in enumerate(faster):
        suggestion["code"] = book.give("F", section="waits", item_id="waits",
                                       label=suggestion["title"], place=f"waits.faster[{idx}]")
    body.append(render_fact_cards(faster, "Ways to go faster", "title",
                                  (("removes", "Wait it removes"), ("step", "First step"))))

    if waits.get("diagrams"):
        body.append(render_diagrams(waits["diagrams"], used_states=used_states))

    note = waits.get("approvalNote")
    if note:
        body.append(f'<div class="banner gate">{esc(require_str(note, "waits.approvalNote", max_len=400))}</div>')

    waits_legend = ["waits", "done", "failed", "not-proven"]
    if "running" in used_states:
        waits_legend.append("running")
    if "planned" in used_states:
        waits_legend.append("planned")
    body.append(render_legend(tuple(waits_legend)))
    return wrap_html("What waits on you", "".join(body))


def render_happened_html(happened_raw, window, book=None):
    if not isinstance(happened_raw, dict):
        raise RenderError("happened must be an object with events.")
    events = happened_raw.get("events")
    if not isinstance(events, list):
        raise RenderError("happened.events must be a list.")
    window_text = format_window_text(window)

    lane_index = {}
    lane_counts = {}
    for ev in events:
        if not isinstance(ev, dict):
            raise RenderError("Each entry in happened.events must be an object.")
        area = require_str(ev.get("area", "Project"), "happened.events[].area", max_len=60)
        if area not in lane_index:
            lane_index[area] = len(lane_index)
        lane_counts[area] = lane_counts.get(area, 0) + 1

    lane_pills = []
    for area, idx in lane_index.items():
        bg, fg, bd = LANE_COLORS[idx % len(LANE_COLORS)]
        lane_pills.append(
            f'<span class="lane" style="background:{bg};color:{fg};border-color:{bd}">{esc(area)} ({lane_counts[area]})</span>'
        )

    body = [
        '<div class="top">'
        f'<div class="top-main"><span class="eyebrow">Timeline</span>'
        f'<h2 class="headline">{len(events)} change{"s" if len(events) != 1 else ""} in this window</h2>'
        + (f'<p class="sub">{esc(window_text)}</p>' if window_text else "")
        + "</div>"
        f'<div class="pill-row">{"".join(lane_pills)}</div>'
        "</div>"
    ]

    paths = text_rows(happened_raw.get("paths", []), "happened.paths", ("name", "delivers", "helps"))
    body.append(render_fact_cards(paths, "What you got", "name",
                                  (("delivers", "What it delivers"), ("helps", "How it helps you"))))

    if not events:
        body.append('<div class="banner">No user-visible changes were recorded in this window.</div>')
    else:
        rows = []
        for idx, ev in enumerate(events):
            ev_time = require_str(ev.get("time", "Window"), f"happened.events[{idx}].time", max_len=40)
            area = require_str(ev.get("area", "Project"), f"happened.events[{idx}].area", max_len=60)
            title = require_str(ev.get("title"), f"happened.events[{idx}].title", max_len=160)
            detail = require_str(ev.get("detail", ""), f"happened.events[{idx}].detail", allow_empty=True, max_len=240)
            state = require_state(ev.get("state", "done"), f"happened.events[{idx}].state")
            progress = parse_progress(ev.get("progress"), f"happened.events[{idx}].progress")
            code = (book or CodeBook()).give("H", section="happened", item_id="happened", label=title,
                                             place=f"happened.events[{idx}]")
            bg, fg, bd = LANE_COLORS[lane_index[area] % len(LANE_COLORS)]
            meta = STATE_META[state]
            rows.append(
                '<div class="tl-row">'
                f'<div class="tl-time">{esc(ev_time)}</div>'
                '<div class="tl-rail">'
                f'<div class="tl-dot" style="background:{meta["bg"]};border-color:{meta["border"]}">{svg_state_icon(state, 11)}</div>'
                "</div>"
                '<div class="tl-body">'
                '<div class="tl-head">'
                f'<span class="item-code">{esc(code)}</span>'
                f'<span class="lane" style="background:{bg};color:{fg};border-color:{bd}">{esc(area)}</span>'
                f'<span class="tl-title">{esc(title)}</span>'
                f'{render_chip(state)}'
                "</div>"
                + (f'<div class="call-sum">{esc(detail)}</div>' if detail else "")
                + render_progress_bar(progress)
                + "</div></div>"
            )
        body.append(f'<div class="timeline">{"".join(rows)}</div>')

    used_states = set()
    if happened_raw.get("diagrams"):
        body.append(render_diagrams(happened_raw["diagrams"], used_states=used_states))

    legend_states = COUNTED_STATES + (("planned",) if "planned" in used_states else ())
    body.append(render_legend(legend_states))
    return wrap_html("What happened", "".join(body))


def render_status_html(status_raw, window, book=None):
    if not isinstance(status_raw, dict):
        raise RenderError("status must be an object.")
    groups = status_raw.get("groups")
    if not isinstance(groups, list) or not groups:
        raise RenderError("status.groups must be a non-empty list of area groups.")

    book = book if book is not None else CodeBook()
    counts = {state: 0 for state in COUNTED_STATES}
    resolved_groups = []
    for g_i, group in enumerate(groups):
        if not isinstance(group, dict):
            raise RenderError(f"status.groups[{g_i}] must be an object.")
        if "state" in group:
            raise RenderError(
                f"status.groups[{g_i}].state is not allowed; group state is derived from its items."
            )
        g_name = require_str(group.get("name"), f"status.groups[{g_i}].name", max_len=80)
        g_prog = parse_progress(group.get("progress"), f"status.groups[{g_i}].progress")
        items = group.get("items")
        if not isinstance(items, list) or not items:
            raise RenderError(f"status.groups[{g_i}].items must be a non-empty list.")
        resolved_items = resolve_tree_nodes(items, f"status.groups[{g_i}].items", counts=counts, book=book)
        g_state = derive_state([item["state"] for item in resolved_items])
        resolved_groups.append(
            {
                "name": g_name,
                "state": g_state,
                "progress": g_prog,
                "items": resolved_items,
            }
        )

    used_states = set()
    diagrams_html = render_diagrams(status_raw["diagrams"], used_states=used_states) if status_raw.get("diagrams") else ""
    roadmap_html = render_roadmap(status_raw["roadmap"], used_states=used_states, book=book) if status_raw.get("roadmap") else ""
    legend_states = COUNTED_STATES + (("planned",) if "planned" in used_states else ())

    total_nodes = sum(counts.values())
    window_text = format_window_text(window)
    kpis = "".join(
        f'<div class="kpi"><div><div class="kpi-num">{counts[s]}</div><div class="kpi-lbl">{esc(STATE_META[s]["label"])}</div></div>{svg_state_icon(s, 16)}</div>'
        for s in COUNTED_STATES
    )

    body = [
        '<div class="top">'
        f'<div class="top-main"><span class="eyebrow">Current state</span>'
        f'<h2 class="headline">{len(resolved_groups)} area{"s" if len(resolved_groups) != 1 else ""}, {total_nodes} tracked item{"s" if total_nodes != 1 else ""}</h2>'
        + (f'<p class="sub">{esc(window_text)}</p>' if window_text else "")
        + "</div>"
        + f'<div class="pill-row"><span class="pill accent">{counts["done"]} done</span><span class="pill">{counts["waits"]} wait on you</span></div>'
        "</div>",
        f'<div class="kpi-strip">{kpis}</div>',
        render_svg_status_bar(counts),
        render_legend(legend_states),
    ]

    cards = []
    for group in resolved_groups:
        head_right = (
            f'<div class="pill-row">'
            f'<span class="count-badge">{len(group["items"])} item{"s" if len(group["items"]) != 1 else ""}</span>'
            f'{render_chip(group["state"])}</div>'
        )
        cards.append(
            '<div class="card">'
            f'<div class="card-head"><span class="card-title">{esc(group["name"])}</span>{head_right}</div>'
            + render_progress_ring(group["progress"])
            + render_resolved_tree(group["items"])
            + "</div>"
        )
    body.append(f'<div class="grid">{"".join(cards)}</div>')

    if diagrams_html:
        body.append(diagrams_html)
    if roadmap_html:
        body.append(roadmap_html)

    foot = []
    for key, heading in (("sources", "Sources"), ("gaps", "Gaps"), ("gates", "Approval gates")):
        vals = status_raw.get(key)
        if vals:
            if not isinstance(vals, list):
                raise RenderError(f"status.{key} must be a list of strings.")
            items_li = "".join(f"<li>{esc(require_str(v, f'status.{key}[{i}]', max_len=240))}</li>" for i, v in enumerate(vals))
            cls = "card"
            foot.append(f'<div class="{cls}"><div class="section-title">{heading}</div><ul class="mini-list">{items_li}</ul></div>')
    if foot:
        body.append(f'<div class="foot-grid">{"".join(foot)}</div>')

    return wrap_html("Status now", "".join(body))


def render_answer_html(answer):
    if not isinstance(answer, dict):
        raise RenderError("answer must be an object.")
    question = require_str(answer.get("question"), "answer.question")
    short = require_str(answer.get("short"), "answer.short")
    points = text_rows(answer.get("points"), "answer.points", ("label", "state", "detail", "proof", "source"))
    step = require_str(answer.get("next"), "answer.next")
    body = [
        '<div class="top"><div class="top-main"><span class="eyebrow">Your question</span>'
        f'<h2 class="headline" style="white-space:pre-wrap">{esc(question)}</h2></div></div>',
        f'<div class="banner">{esc(short)}</div>',
    ]
    if points:
        body.append(render_legend())
        body.append(render_tree_nodes(points, "answer.points"))
    body.append(f'<div class="card"><div class="section-title">Next step</div><p>{esc(step)}</p></div>')
    return wrap_html("Answer to your question", "".join(body))


def render_thread_html(thread_raw):
    if not isinstance(thread_raw, dict):
        raise RenderError("thread must be an object in thread mode.")
    title = require_str(thread_raw.get("title"), "thread.title", max_len=160)
    ref = require_str(thread_raw.get("ref"), "thread.ref", max_len=120)
    state = require_state(thread_raw.get("state"), "thread.state")
    verdict = require_str(thread_raw.get("verdict"), "thread.verdict")
    if verdict not in THREAD_VERDICTS:
        raise RenderError(f"thread.verdict must be one of {', '.join(THREAD_VERDICTS)}.")
    verdict_ev = require_str(thread_raw.get("verdictEvidence"), "thread.verdictEvidence", max_len=300)
    what_is = require_str(thread_raw.get("whatThisIs"), "thread.whatThisIs", max_len=400)
    where_is = require_str(thread_raw.get("whereItIs"), "thread.whereItIs", max_len=400)
    next_step = require_str(thread_raw.get("nextStep"), "thread.nextStep", max_len=300)
    progress = parse_progress(thread_raw.get("progress"), "thread.progress")

    v_chip = render_chip("done" if verdict == "still needed" else "not-proven", verdict)
    body = [
        '<div class="top">'
        f'<div class="top-main"><span class="eyebrow">One thread</span><h2 class="headline">{esc(title)}</h2>'
        f'<p class="sub">Target: {esc(ref)}</p></div>'
        f'<div class="pill-row">{render_chip(state)}{v_chip}</div>'
        "</div>",
        render_progress_ring(progress),
        '<div class="grid">'
        f'<div class="card"><div class="section-title">What this is</div><p>{esc(what_is)}</p></div>'
        f'<div class="card"><div class="section-title">Where it is</div><p>{esc(where_is)}</p></div>'
        f'<div class="card"><div class="section-title">Still needed</div><div class="pill-row">{v_chip}</div><p>{esc(verdict_ev)}</p></div>'
        f'<div class="card"><div class="section-title">Next step</div><p><strong>{esc(next_step)}</strong></p></div>'
        "</div>",
    ]
    if thread_raw.get("items") is not None:
        if not isinstance(thread_raw["items"], list):
            raise RenderError("thread.items must be a list.")
        if thread_raw["items"]:
            resolved_items = resolve_tree_nodes(thread_raw["items"], "thread.items")
            body.append(
                '<div class="card"><div class="card-head"><span class="card-title">Work tree</span>'
                f'<span class="count-badge">{len(resolved_items)} item{"s" if len(resolved_items) != 1 else ""}</span></div>'
                + render_resolved_tree(resolved_items)
                + "</div>"
            )
    used_states = set()
    if thread_raw.get("diagrams"):
        body.append(render_diagrams(thread_raw["diagrams"], used_states=used_states))
    foot = []
    for key, heading in (("sources", "Sources"), ("gaps", "Gaps")):
        vals = thread_raw.get(key)
        if vals is not None:
            if not isinstance(vals, list):
                raise RenderError(f"thread.{key} must be a list of strings.")
            if vals:
                items_li = "".join(
                    f"<li>{esc(require_str(v, f'thread.{key}[{i}]', max_len=240))}</li>"
                    for i, v in enumerate(vals)
                )
                foot.append(f'<div class="card"><div class="section-title">{heading}</div><ul class="mini-list">{items_li}</ul></div>')
    if foot:
        body.append(f'<div class="foot-grid">{"".join(foot)}</div>')
    legend_states = COUNTED_STATES + (("planned",) if "planned" in used_states else ())
    body.append(render_legend(legend_states))
    return wrap_html(title, "".join(body))


def render_scores_html(scores_raw):
    if not isinstance(scores_raw, dict):
        raise RenderError("scores must be an object with rows.")
    rows = scores_raw.get("rows")
    if not isinstance(rows, list) or not rows:
        raise RenderError("scores.rows must be a non-empty list.")
    bands = [
        ("9-10 Critical path", lambda s: s >= 9, "#1d5c34"),
        ("7-8 On path", lambda s: 7 <= s <= 8, "#055a6d"),
        ("4-6 Useful", lambda s: 4 <= s <= 6, "#6b4a00"),
        ("2-3 Hardening", lambda s: 2 <= s <= 3, "#7a1f16"),
        ("1 Supplemental", lambda s: s == 1, "#5b606b"),
    ]
    validated = []
    for i, raw in enumerate(rows):
        if not isinstance(raw, dict):
            raise RenderError(f"scores.rows[{i}] must be an object.")
        ticket = require_str(raw.get("ticket"), f"scores.rows[{i}].ticket", max_len=120)
        score = require_int(raw.get("score"), f"scores.rows[{i}].score", min_val=1, max_val=10)
        state = require_state(raw.get("status", "running"), f"scores.rows[{i}].status")
        reason = require_str(raw.get("reason"), f"scores.rows[{i}].reason", max_len=240)
        validated.append({"ticket": ticket, "score": score, "state": state, "reason": reason})

    max_count = max(1, max(sum(1 for r in validated if pred(r["score"])) for _, pred, _ in bands))
    bar_w = 280
    svg_h = 16 + len(bands) * 26
    svg_w = 480
    svg_rows = []
    for b_i, (label, pred, color) in enumerate(bands):
        cnt = sum(1 for r in validated if pred(r["score"]))
        y = 10 + b_i * 26
        w = (bar_w * cnt / max_count) if cnt else 2
        svg_rows.append(
            f'<text x="140" y="{y + 13}" text-anchor="end" font-size="11" font-weight="600" fill="#343741" font-family="system-ui,sans-serif">{esc(label)}</text>'
            f'<rect x="150" y="{y + 2}" width="{w:.1f}" height="15" rx="4" fill="{color}"/>'
            f'<text x="{156 + w:.1f}" y="{y + 13}" font-size="11" font-weight="700" fill="#1a1446" font-family="system-ui,sans-serif">{cnt}</text>'
        )
    chart = (
        '<div class="svg-box"><div class="section-title">Open tickets by score band</div>'
        f'<svg viewBox="0 0 {svg_w} {svg_h}" style="max-width:{svg_w}px" role="img" aria-label="Open tickets by score band">'
        + "".join(svg_rows)
        + "</svg></div>"
    )

    tr_html = []
    for r in sorted(validated, key=lambda x: (-x["score"], x["ticket"])):
        band_cls = "band-high" if r["score"] >= 9 else "band-mid" if r["score"] >= 7 else "band-low" if r["score"] >= 4 else "band-off"
        tr_html.append(
            "<tr>"
            f'<td><span class="score-pill {band_cls}">{r["score"]}</span></td>'
            f'<td><strong>{esc(r["ticket"])}</strong></td>'
            f'<td>{render_chip(r["state"])}</td>'
            f'<td>{esc(r["reason"])}</td>'
            "</tr>"
        )
    table = (
        '<div class="table-wrap"><table>'
        '<colgroup><col style="width:56px"><col style="width:28%"><col style="width:128px"><col></colgroup>'
        "<thead><tr><th>Score</th><th>Ticket</th><th>Status</th><th>Reason</th></tr></thead>"
        f"<tbody>{''.join(tr_html)}</tbody></table></div>"
    )
    body = [
        '<div class="top"><div class="top-main"><span class="eyebrow">Full score table</span>'
        f'<h2 class="headline">{len(validated)} open ticket{"s" if len(validated) != 1 else ""} scored</h2></div>'
        f'<div class="pill-row"><span class="pill accent">1 to 10 scale</span></div></div>',
        chart,
        table,
        render_legend(STATES),
    ]
    return wrap_html("Open ticket scores", "".join(body))


def render_tickets_html(tickets_raw):
    if not isinstance(tickets_raw, dict):
        raise RenderError("tickets must be an object.")
    if tickets_raw.get("refusalReceipt"):
        msg = require_str(
            tickets_raw.get("message", "No ticket writes approved or made."),
            "tickets.message",
            max_len=400,
        )
        body = (
            '<div class="top"><div class="top-main"><span class="eyebrow">Ticket changes</span>'
            '<h2 class="headline">No ticket writes</h2></div>'
            f'<div class="pill-row">{render_chip("done", "No writes")}</div></div>'
            f'<div class="banner ok">{esc(msg)}</div>'
        )
        return wrap_html("Ticket changes", body)

    writes = tickets_raw.get("writes")
    if not isinstance(writes, list) or not writes:
        raise RenderError("tickets.writes must be a non-empty list when tickets is included.")
    cards = []
    for i, raw in enumerate(writes, 1):
        if not isinstance(raw, dict):
            raise RenderError(f"tickets.writes[{i - 1}] must be an object.")
        wid = require_str(raw.get("id", f"W{i}"), f"tickets.writes[{i - 1}].id", max_len=20)
        action = require_str(raw.get("action"), f"tickets.writes[{i - 1}].action", max_len=40)
        target = require_str(raw.get("target"), f"tickets.writes[{i - 1}].target", max_len=200)
        content = require_str(raw.get("content"), f"tickets.writes[{i - 1}].content", max_len=2000)
        proof = require_str(raw.get("proof"), f"tickets.writes[{i - 1}].proof", max_len=400)
        prereq = require_str(raw.get("prerequisites", "None"), f"tickets.writes[{i - 1}].prerequisites", max_len=300)
        cards.append(
            '<div class="write-card">'
            f'<div class="write-head"><span class="write-id">{esc(wid)}</span>'
            f'<span class="write-act">{esc(action)}</span><strong>{esc(target)}</strong></div>'
            '<dl class="write-dl">'
            f"<dt>Content</dt><dd>{esc(content)}</dd>"
            f"<dt>Proof</dt><dd>{esc(proof)}</dd>"
            f"<dt>Needs</dt><dd>{esc(prereq)}</dd>"
            "</dl></div>"
        )
    body = (
        '<div class="top"><div class="top-main"><span class="eyebrow">Approval required</span>'
        f'<h2 class="headline">{len(writes)} proposed ticket change{"s" if len(writes) != 1 else ""}</h2></div>'
        f'<div class="pill-row">{render_chip("waits", "Needs Accept")}</div></div>'
        f'<div class="banner gate">{esc(APPROVAL_SENTENCE)}</div>'
        + "".join(cards)
    )
    return wrap_html("Ticket changes", body)


# ---- Decision & Request Builders ----

def build_decision_item(raw, default_id, default_title, template_text, *, is_rails=False):
    if not isinstance(raw, dict):
        raise RenderError(f"{default_id} must be an object.")
    item_id = require_token_id(raw.get("itemId", default_id), f"{default_id}.itemId")
    title = require_str(raw.get("title", default_title), f"{item_id}.title", max_len=200)
    prompt = raw.get("prompt")

    if is_rails:
        verdict = raw.get("verdict")
        reason = raw.get("reason")
        proposals = raw.get("proposals")
        if proposals is not None:
            if not isinstance(proposals, list) or len(proposals) > MAX_PROPOSALS:
                raise RenderError(f"{item_id}.proposals allows at most {MAX_PROPOSALS} proposals.")
            proposals = [require_str(p, f"{item_id}.proposals[{i}]", max_len=240) for i, p in enumerate(proposals)]
        if verdict is not None:
            if verdict not in VERDICTS:
                raise RenderError(f"{item_id}.verdict must be one of {', '.join(VERDICTS)}.")
        if prompt is None:
            parts = []
            if verdict is not None:
                parts.append(f"On the rails: {verdict}.")
            if reason:
                parts.append(require_str(reason, f"{item_id}.reason", max_len=600))
            if proposals:
                parts.append("Proposals: " + "; ".join(f"{i}. {p}" for i, p in enumerate(proposals, 1)))
            if not parts:
                raise RenderError(f"{item_id} requires prompt or verdict/reason.")
            prompt = " ".join(parts)

    prompt = require_str(prompt, f"{item_id}.prompt", max_len=4000)

    options_raw = raw.get("options")
    if not isinstance(options_raw, list) or not (2 <= len(options_raw) <= 3):
        raise RenderError(f"{item_id}.options must contain 2 or 3 distinct options.")
    validated_opts = []
    seen_ids = set()
    seen_fps = set()
    rendered_opts = []
    for idx, opt_raw in enumerate(options_raw):
        opt = validate_option(opt_raw, idx, item_id)
        if opt["optionId"] in seen_ids:
            raise RenderError(f"{item_id} has duplicate optionId {opt['optionId']!r}.")
        seen_ids.add(opt["optionId"])
        overview = render_option_overview(opt, template_text)
        fp = (opt["label"], opt["summary"], overview["content"])
        if fp in seen_fps:
            raise RenderError(f"{item_id} has two options with identical content.")
        seen_fps.add(fp)
        validated_opts.append(opt)
        rendered_opts.append(
            {
                "optionId": opt["optionId"],
                "label": opt["label"],
                "summary": opt["summary"],
                "overview": overview,
            }
        )

    recommended = raw.get("recommended", validated_opts[0]["optionId"])
    if recommended not in seen_ids:
        raise RenderError(f"{item_id}.recommended ({recommended!r}) must name one optionId of that item.")

    item = {
        "itemId": item_id,
        "kind": "decision",
        "title": title,
        "prompt": prompt,
        "actions": "submit-revise",
        "recommended": recommended,
        "tileWidth": "half",
        "options": rendered_opts,
    }
    if raw.get("summary"):
        item["summary"] = require_str(raw["summary"], f"{item_id}.summary", max_len=2000)
    if raw.get("explanation"):
        item["explanation"] = require_str(raw["explanation"], f"{item_id}.explanation", max_len=8000)
    if raw.get("parentId"):
        item["parentId"] = require_token_id(raw["parentId"], f"{item_id}.parentId")
        if raw.get("branchLabel"):
            item["branchLabel"] = require_str(raw["branchLabel"], f"{item_id}.branchLabel", max_len=120)
    return item, {"itemId": item_id, "options": validated_opts}


def component_preview(item_id, html_content, height=None):
    """The HTML preview of one component view. A `height` from the facts keeps its meaning: the frame starts at it.
    Without one, `fit: "content"` asks Walkr to size the frame to the whole document, so the view never scrolls inside."""
    preview = {"format": "html", "content": html_content}
    if height is None:
        preview["fit"] = "content"
    else:
        preview["height"] = require_int(height, f"{item_id}.height", min_val=160, max_val=1200)
    return preview


def build_component_item(item_id, title, actions, html_content, *, summary=None, explanation=None, height=None):
    preview = component_preview(item_id, html_content, height)
    item = {
        "itemId": item_id,
        "kind": "component",
        "title": title,
        "actions": actions,
        "tileWidth": "full",
        "preview": preview,
    }
    if summary:
        item["summary"] = require_str(summary, f"{item_id}.summary", max_len=2000)
    if explanation:
        item["explanation"] = require_str(explanation, f"{item_id}.explanation", max_len=8000)
    return item


def build_settled_item(raw, idx):
    if not isinstance(raw, dict):
        raise RenderError(f"settled[{idx}] must be an object.")
    item_id = require_token_id(raw.get("itemId"), f"settled[{idx}].itemId")
    title = require_str(raw.get("title"), f"settled[{idx}].title", max_len=200)
    answer = require_str(raw.get("answer"), f"settled[{idx}].answer", max_len=500)
    item = {
        "itemId": item_id,
        "kind": "decision",
        "title": title,
        "status": "settled",
        "settledAnswer": answer,
    }
    if raw.get("parentId"):
        item["parentId"] = require_token_id(raw["parentId"], f"settled[{idx}].parentId")
        if raw.get("branchLabel"):
            item["branchLabel"] = require_str(raw["branchLabel"], f"settled[{idx}].branchLabel", max_len=120)
    return item


def plan_rounds(base_count, call_items, has_tickets):
    """Split calls and optional tickets across rounds of at most 12 items."""
    if base_count > MAX_ITEMS:
        raise RenderError(f"Base items ({base_count}) exceed the {MAX_ITEMS}-item Walkr limit.")
    total_single = base_count + len(call_items) + (1 if has_tickets else 0)
    if total_single <= MAX_ITEMS:
        return [{"include_base": True, "calls": list(call_items), "include_tickets": has_tickets}]

    rounds = []
    r1_room = MAX_ITEMS - base_count
    r1_calls = call_items[:r1_room]
    rem = call_items[r1_room:]
    rounds.append({"include_base": True, "calls": list(r1_calls), "include_tickets": False})
    while rem:
        chunk = rem[:MAX_ITEMS]
        rem = rem[MAX_ITEMS:]
        rounds.append({"include_base": False, "calls": list(chunk), "include_tickets": False})
    if has_tickets:
        last_round = rounds[-1]
        last_count = (base_count if last_round["include_base"] else 0) + len(last_round["calls"])
        if last_count < MAX_ITEMS:
            last_round["include_tickets"] = True
        else:
            rounds.append({"include_base": False, "calls": [], "include_tickets": True})
    return rounds


def render_create_request(data, template_text, *, round_num=None, previous_session_id=None, codes_out=None,
                          previous_codes=None, findings_out=None):
    """Render a create request. `previous_codes` is the codes.json content of the earlier round."""
    if not isinstance(data, dict):
        raise RenderError("Input JSON must be an object.")
    slug = require_str(data.get("slug", "session"), "slug", max_len=49)
    if not SLUG_RE.fullmatch(slug):
        raise RenderError("slug must use lowercase letters, digits, dots, underscores or hyphens.")
    title = require_str(data.get("title"), "title", max_len=200)
    brief = require_str(data.get("brief"), "brief", max_len=8000)
    mode = data.get("mode", "project")
    if mode not in ("project", "thread", "followup"):
        raise RenderError("mode must be 'project', 'thread' or 'followup'.")

    window = data.get("window")
    calls_raw = data.get("calls", [])
    if not isinstance(calls_raw, list):
        raise RenderError("calls must be a list.")

    # Pre-build decision calls so every call is validated up front. Number the calls in this order.
    book = CodeBook(previous_codes)
    call_built = []
    call_meta = []
    for idx, call_raw in enumerate(calls_raw, 1):
        item, wait_q = build_decision_item(call_raw, f"call-{idx}", f"Call {idx}", template_text)
        call_built.append((item, wait_q))
        book.give("C", section="calls", item_id=item["itemId"], label=item["title"], place=f"calls[{idx - 1}]",
                  key=call_raw.get("itemId"))
        meta_entry = {
            "key": item["itemId"],
            "place": f"calls[{idx - 1}]",
            "itemId": item["itemId"],
            "title": item["title"],
            "summary": call_raw.get("summary") or item["prompt"],
            "area": call_raw.get("area") or "General",
            "state": require_state(call_raw.get("state", "waits"), f"calls[{idx - 1}].state"),
        }
        call_meta.append(meta_entry)

    settled_raw = data.get("settled", [])
    if not isinstance(settled_raw, list):
        raise RenderError("settled must be a list.")
    settled_items = [build_settled_item(s, i) for i, s in enumerate(settled_raw)]

    has_scores = bool(data.get("scores") and data["scores"].get("rows"))
    tickets_raw = data.get("tickets")
    has_tickets = bool(
        isinstance(tickets_raw, dict) and (tickets_raw.get("writes") or tickets_raw.get("refusalReceipt"))
    )

    base_count = len(settled_items)
    if mode in ("project", "thread"):
        base_count += (5 if mode == "project" else 1) + int(has_scores) + int(data.get("answer") is not None)
    elif not call_built and not has_tickets:
        raise RenderError("followup mode requires at least one call or ticket change.")

    rounds = plan_rounds(base_count, call_built, has_tickets)
    total_rounds = len(rounds)
    if mode == "followup" and total_rounds > 1:
        total_items = base_count + len(call_built) + (1 if has_tickets else 0)
        raise RenderError(f"followup mode accepts at most {MAX_ITEMS} items per round (got {total_items}).")

    selected_round = round_num if round_num is not None else data.get("round")
    if selected_round is None:
        if total_rounds > 1:
            total_items = base_count + len(call_built) + (1 if has_tickets else 0)
            raise RenderError(
                f"{total_items} items exceed the {MAX_ITEMS}-item Walkr limit ({total_rounds} rounds needed). "
                "Pass --round 1 for the first session, then --round 2 --previous-session-id <session-id> after Round 1 is submitted."
            )
        selected_round = 2 if mode == "followup" else 1
    else:
        if mode == "followup":
            selected_round = require_int(selected_round, "round", min_val=2, max_val=20)
        else:
            selected_round = require_int(selected_round, "round", min_val=1, max_val=total_rounds)

    prev_id = previous_session_id if previous_session_id is not None else data.get("previousSessionId")
    if (selected_round > 1 or mode == "followup") and not prev_id:
        raise RenderError(f"Round {selected_round} requires --previous-session-id (or previousSessionId in input).")
    if prev_id is not None:
        prev_id = require_str(prev_id, "previousSessionId")
        if not SESSION_ID_RE.fullmatch(prev_id):
            raise RenderError("previousSessionId must be a Walkr Feedback session ID (YYYYMMDDTHHMMSSZ-<12 hex>).")

    if selected_round > 1 and previous_codes is None and findings_out is not None:
        findings_out.append("form: codes: pass --previous-codes with codes.json of the earlier round")

    plan_index = 0 if mode == "followup" else selected_round - 1
    plan = rounds[plan_index]
    call_round_map = {}
    for r_idx, r_plan in enumerate(rounds, 1):
        for item, _ in r_plan["calls"]:
            call_round_map[item["itemId"]] = r_idx
    round_info = {
        "round": selected_round,
        "total_rounds": total_rounds,
        "shown_calls": len(plan["calls"]),
        "call_round_map": call_round_map,
        "tickets_follow": has_tickets and not plan["include_tickets"],
    }

    items = []
    wait_questions = []
    if plan["include_base"]:
        items.extend(settled_items)
        if mode == "project":
            waits_raw = data.get("waits") or {}
            waits_html = render_waits_html(waits_raw, call_meta, window, round_info, book=book)
            waits_sum = waits_raw.get("summary") or clip(
                f"{len(call_meta)} call{'s' if len(call_meta) != 1 else ''} wait on you"
                + (f" ({format_window_text(window)})" if format_window_text(window) else "")
            )
            items.append(build_component_item("waits", "What waits on you", "accept-only", waits_html,
                                              summary=waits_sum, height=waits_raw.get("height")))

            happened_raw = data.get("happened")
            happened_html = render_happened_html(happened_raw, window, book=book)
            happened_sum = happened_raw.get("summary") or clip(
                f"{len(happened_raw['events'])} changes in the window"
            )
            items.append(build_component_item("happened", "What happened", "accept-only", happened_html,
                                              summary=happened_sum, height=happened_raw.get("height")))

            status_raw = data.get("status")
            status_html = render_status_html(status_raw, window, book=book)
            status_sum = status_raw.get("summary") or clip(
                f"{len(status_raw['groups'])} areas tracked"
            )
            items.append(build_component_item("status", "Status now", "accept-only", status_html,
                                              summary=status_sum, height=status_raw.get("height")))
        elif mode == "thread":
            thread_raw = data.get("thread")
            thread_html = render_thread_html(thread_raw)
            thread_title = require_str(thread_raw.get("title"), "thread.title", max_len=200)
            thread_sum = thread_raw.get("summary") or clip(f"{thread_raw.get('ref', '')}: {thread_raw.get('verdict', '')}")
            items.append(build_component_item("thread", thread_title, "accept-only", thread_html,
                                              summary=thread_sum, height=thread_raw.get("height")))

        if mode in ("project", "thread"):
            if data.get("answer") is not None:
                items.append(build_component_item("answer", "Answer to your question", "accept-only",
                                                  render_answer_html(data["answer"])))
            if has_scores:
                scores_html = render_scores_html(data["scores"])
                scores_sum = data["scores"].get("summary") or clip(f"{len(data['scores']['rows'])} open tickets scored")
                items.append(build_component_item("scores", "Open ticket scores", "accept-only", scores_html,
                                                  summary=scores_sum, height=data["scores"].get("height")))

        if mode == "project":
            next_item, next_q = build_decision_item(data.get("next"), "next", "What is next", template_text)
            items.append(next_item)
            wait_questions.append(next_q)

            rails_item, rails_q = build_decision_item(
                data.get("rails"), "rails", "On the rails", template_text, is_rails=True
            )
            items.append(rails_item)
            wait_questions.append(rails_q)

    for call_item, call_q in plan["calls"]:
        items.append(call_item)
        wait_questions.append(call_q)

    if plan["include_tickets"]:
        tickets_html = render_tickets_html(tickets_raw)
        is_receipt = bool(tickets_raw.get("refusalReceipt"))
        t_actions = "accept-only" if is_receipt else "accept-revise"
        t_sum = tickets_raw.get("summary") or (
            "No ticket writes will be made." if is_receipt else clip(f"{len(tickets_raw['writes'])} proposed ticket changes")
        )
        items.append(build_component_item("tickets", "Ticket changes", t_actions, tickets_html,
                                          summary=t_sum, height=tickets_raw.get("height")))

    # Verify unique itemIds, valid parentId references, and no tree cycles within this round.
    by_id = {}
    for item in items:
        if item["itemId"] in by_id:
            raise RenderError(f"Duplicate itemId detected in rendered round: {item['itemId']!r}.")
        by_id[item["itemId"]] = item
    for item in items:
        parent = item.get("parentId")
        if parent is not None and (parent == item["itemId"] or parent not in by_id):
            raise RenderError(f"parentId {parent!r} of item {item['itemId']!r} must name another visible item in this round.")
    marks = {}
    for iid in by_id:
        cur = iid
        trail = set()
        while cur is not None and marks.get(cur) != "done":
            if cur in trail:
                raise RenderError(f"Decision tree contains a cycle through item {cur!r}.")
            trail.add(cur)
            cur = by_id[cur].get("parentId")
        for node_id in trail:
            marks[node_id] = "done"

    has_tree = any("parentId" in item for item in items)
    action_id = f"catch-up-{slug}-r{selected_round}"
    req_title = title if selected_round == 1 else clip(f"{title} - round {selected_round}", 200)
    req = {
        "actionId": action_id,
        "workflow": "grill-me",
        "title": req_title,
        "brief": brief,
        "layout": "tree" if has_tree else "list",
        "items": items,
    }
    if prev_id is not None:
        req["previous"] = {"sessionId": prev_id}
    if isinstance(data.get("repo"), dict):
        rname = require_str(data["repo"].get("name"), "repo.name", max_len=100)
        if not REPO_NAME_RE.fullmatch(rname):
            raise RenderError("repo.name uses 1-100 letters, digits, dots, underscores or hyphens.")
        req["repo"] = {"name": rname}
        if data["repo"].get("revision"):
            req["repo"]["revision"] = require_str(data["repo"]["revision"], "repo.revision", max_len=200)
    if isinstance(data.get("herdr"), dict) and data["herdr"].get("workspace"):
        req["herdr"] = {"workspace": require_str(data["herdr"]["workspace"], "herdr.workspace", max_len=100)}

    if codes_out is not None:
        codes_out.clear()
        codes_out.update(book.document())
    if findings_out is not None:
        findings_out.extend(book.findings)
    return req, {"questions": wait_questions}, round_info


def render_revise_request(data, template_text, *, rev_num=1, previous_codes=None, codes_out=None, findings_out=None):
    """Render an in-place `walkr-feedback round` payload for items answered with another-round.

    `previous_codes` is the codes.json content of the round. A revision of an item with a code needs it.
    """
    if not isinstance(data, dict):
        raise RenderError("Revision input JSON must be an object.")
    rnum = require_int(data.get("round", 1), "round", min_val=1, max_val=20)
    rev = require_int(rev_num, "rev", min_val=1, max_val=20)
    if "actionId" in data:
        action_id = require_token_id(data["actionId"], "actionId")
    else:
        slug = require_str(data.get("slug", "session"), "slug", max_len=49)
        if not SLUG_RE.fullmatch(slug):
            raise RenderError("slug must use lowercase letters, digits, dots, underscores or hyphens.")
        action_id = f"catch-up-{slug}-r{rnum}-v{rev}"
    window = data.get("window")

    calls_raw = data.get("calls") or []
    if not isinstance(calls_raw, list):
        raise RenderError("calls must be a list.")
    coded = [name for name in ("calls", "waits", "happened", "status")
             if (calls_raw if name == "calls" else data.get(name) is not None)]
    if coded and previous_codes is None:
        raise RenderError(
            f"A revision of {', '.join(coded)} needs codes.json of the round in --out-dir, so that each code stays with its item."
        )
    book = CodeBook(previous_codes, revising=True)
    revised_sections = set()

    # Give the revised calls their codes first, so that a waits row of such a call shows the same code.
    built_calls = []
    for idx, call_raw in enumerate(calls_raw, 1):
        default_id = f"call-{idx}"
        if isinstance(call_raw, dict) and "itemId" not in call_raw:
            default_id = book.revision_call_id(call_raw.get("title"))
        built, wait_q = build_decision_item(call_raw, default_id, f"Call {idx}", template_text)
        built_calls.append((built, wait_q))
        book.give("C", section="calls", item_id=built["itemId"], label=built["title"], place=f"calls[{idx - 1}]",
                  key=call_raw.get("itemId"))

    items = []
    wait_questions = []
    if data.get("waits") is not None:
        revised_sections.add("waits")
        calls_meta = data.get("callsSummary") or []
        if not isinstance(calls_meta, list):
            raise RenderError("callsSummary must be a list.")
        html = render_waits_html(data["waits"], calls_meta, window, None, book=book)
        items.append({"itemId": "waits", "preview": component_preview("waits", html, data["waits"].get("height"))})
    if data.get("happened") is not None:
        revised_sections.add("happened")
        html = render_happened_html(data["happened"], window, book=book)
        items.append({"itemId": "happened", "preview": component_preview("happened", html, data["happened"].get("height"))})
    if data.get("status") is not None:
        revised_sections.add("status")
        html = render_status_html(data["status"], window, book=book)
        items.append({"itemId": "status", "preview": component_preview("status", html, data["status"].get("height"))})
    if data.get("thread") is not None:
        html = render_thread_html(data["thread"])
        items.append({"itemId": "thread", "preview": component_preview("thread", html, data["thread"].get("height"))})
    if data.get("answer") is not None:
        html = render_answer_html(data["answer"])
        items.append({"itemId": "answer", "preview": component_preview("answer", html)})
    if data.get("scores") is not None:
        html = render_scores_html(data["scores"])
        items.append({"itemId": "scores", "preview": component_preview("scores", html, data["scores"].get("height"))})
    if data.get("next") is not None:
        built, wait_q = build_decision_item(data["next"], "next", "What is next", template_text)
        items.append({k: built[k] for k in ("itemId", "prompt", "recommended", "options") if k in built})
        wait_questions.append(wait_q)
    if data.get("rails") is not None:
        built, wait_q = build_decision_item(data["rails"], "rails", "On the rails", template_text, is_rails=True)
        items.append({k: built[k] for k in ("itemId", "prompt", "recommended", "options") if k in built})
        wait_questions.append(wait_q)
    for built, wait_q in built_calls:
        items.append({k: built[k] for k in ("itemId", "prompt", "recommended", "options") if k in built})
        wait_questions.append(wait_q)
    if data.get("tickets") is not None:
        html = render_tickets_html(data["tickets"])
        entry = {"itemId": "tickets", "preview": component_preview("tickets", html, data["tickets"].get("height"))}
        if data["tickets"].get("explanation"):
            entry["explanation"] = require_str(data["tickets"]["explanation"], "tickets.explanation", max_len=8000)
        items.append(entry)

    if not items:
        raise RenderError("Revision input must include at least one revised item.")
    if len(items) > MAX_ITEMS:
        raise RenderError(f"Revision cannot update more than {MAX_ITEMS} items at once.")

    if codes_out is not None:
        # The codes of a revised section that the revision drops are retired: "highest" keeps their numbers.
        merged = {code: dict(entry) for code, entry in book.prior.items() if entry.get("section") not in revised_sections}
        merged.update(book.codes)
        codes_out.clear()
        codes_out.update(book.document(merged))
    if findings_out is not None:
        findings_out.extend(book.findings)

    return {"actionId": action_id, "items": items}, {"questions": wait_questions}


def dump_previews(request_obj, folder):
    """Save each HTML component preview and option overview as standalone HTML files."""
    out = Path(folder)
    try:
        out.mkdir(parents=True, exist_ok=True)
        written = []
        for item in request_obj.get("items", []):
            iid = item["itemId"]
            preview = item.get("preview")
            if isinstance(preview, dict) and preview.get("format") == "html":
                dest = out / f"sample-{iid}.html"
                dest.write_text(preview["content"], encoding="utf-8")
                written.append(dest)
            for opt in item.get("options", []):
                overview = opt.get("overview")
                if isinstance(overview, dict) and overview.get("format") == "html":
                    dest = out / f"sample-{iid}-{opt['optionId']}.html"
                    dest.write_text(overview["content"], encoding="utf-8")
                    written.append(dest)
        return written
    except OSError as exc:
        raise RenderError(f"Cannot write previews to {out}: {exc.strerror or exc}") from exc


def read_codes(path):
    """Read a codes.json file of an earlier render."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RenderError(f"Cannot read codes file {path}: {exc}") from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("codes"), dict):
        raise RenderError(f"Invalid codes file format in {path}.")
    return doc


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", nargs="?", type=Path, help="Structured catch-up facts JSON file")
    parser.add_argument("--resolve-walkr", action="store_true", help="Print resolved Walkr paths as JSON and exit")
    parser.add_argument("--templates", type=Path, default=None, help="Override walkr-grill-me templates directory")
    parser.add_argument("--walkr-root", type=Path, default=None, help="Override installed packages/walkr directory")
    parser.add_argument("--out", type=Path, default=None, help="Write rendered request JSON to this file")
    parser.add_argument("--out-dir", type=Path, default=None, help="Write request.json, wait-input.json, codes.json and form-findings.txt to this directory")
    parser.add_argument("--dump-previews", type=Path, default=None, help="Also save standalone HTML files to this directory")
    parser.add_argument("--round", type=int, default=None, help="Round number to render when items exceed 12")
    parser.add_argument("--previous-session-id", default=None, help="Prior Walkr Feedback session ID for round > 1")
    parser.add_argument("--previous-codes", type=Path, default=None,
                        help="codes.json of the earlier round, so that each item keeps its code in round > 1")
    parser.add_argument("--revise", action="store_true", help="Render an in-place walkr-feedback round revision payload")
    parser.add_argument("--rev", type=int, default=1, help="Revision number for --revise (default: 1)")
    parser.add_argument("--strict", action="store_true", help="Exit 1 when any form finding is reported")
    args = parser.parse_args(argv)

    try:
        walkr = resolve_walkr(templates=args.templates, walkr_root=args.walkr_root)
        if args.resolve_walkr:
            print(json.dumps(walkr, indent=2))
            return 0
        if args.input is None:
            raise RenderError("Supply an input JSON file, or use --resolve-walkr.")
        if args.out is not None and args.out_dir is not None:
            raise RenderError("Use either --out or --out-dir, not both.")
        try:
            raw_text = args.input.read_text(encoding="utf-8")
        except OSError as exc:
            raise RenderError(f"Cannot read input file {args.input}: {exc.strerror or exc}") from exc
        try:
            data = json.loads(raw_text)
        except ValueError as exc:
            raise RenderError(f"Invalid JSON in {args.input}: {exc}") from exc

        previous_codes = None
        if args.revise:
            if args.previous_codes is not None:
                raise RenderError("--revise reads codes.json in --out-dir; --previous-codes is for a new round.")
            if args.out_dir is not None and (args.out_dir / "codes.json").is_file():
                previous_codes = read_codes(args.out_dir / "codes.json")
        elif args.previous_codes is not None:
            previous_codes = read_codes(args.previous_codes)

        template_text = (Path(walkr["templates"]) / "overview.html").read_text(encoding="utf-8")
        codes_out = {}
        code_findings = []
        if args.revise:
            payload, wait_input = render_revise_request(
                data,
                template_text,
                rev_num=args.rev,
                previous_codes=previous_codes,
                codes_out=codes_out,
                findings_out=code_findings,
            )
        else:
            payload, wait_input, _ = render_create_request(
                data,
                template_text,
                round_num=args.round,
                previous_session_id=args.previous_session_id,
                codes_out=codes_out,
                previous_codes=previous_codes,
                findings_out=code_findings,
            )

        findings = check_form(data, is_revise=args.revise) + code_findings
        for line in findings:
            print(line, file=sys.stderr)

        findings_text = "".join(f"{line}\n" for line in findings)
        if args.out_dir is not None:
            try:
                args.out_dir.mkdir(parents=True, exist_ok=True)
                (args.out_dir / "form-findings.txt").write_text(findings_text, encoding="utf-8")
            except OSError as exc:
                raise RenderError(f"Cannot write output directory {args.out_dir}: {exc.strerror or exc}") from exc

        if args.strict and findings:
            print(
                f"render_page: strict form check failed ({len(findings)} finding{'s' if len(findings) != 1 else ''}).",
                file=sys.stderr,
            )
            return 1

        encoded = json.dumps(payload, indent=2) + "\n"
        if args.out_dir is not None:
            req_name = f"round-rev-{args.rev}.json" if args.revise else "request.json"
            wait_name = f"wait-input-rev-{args.rev}.json" if args.revise else "wait-input.json"
            try:
                (args.out_dir / req_name).write_text(encoded, encoding="utf-8")
                (args.out_dir / wait_name).write_text(json.dumps(wait_input, indent=2) + "\n", encoding="utf-8")
                (args.out_dir / "codes.json").write_text(json.dumps(codes_out, indent=2) + "\n", encoding="utf-8")
            except OSError as exc:
                raise RenderError(f"Cannot write output directory {args.out_dir}: {exc.strerror or exc}") from exc
        elif args.out is not None:
            try:
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(encoded, encoding="utf-8")
            except OSError as exc:
                raise RenderError(f"Cannot write output file {args.out}: {exc.strerror or exc}") from exc
        else:
            sys.stdout.write(encoded)

        if args.dump_previews is not None:
            dump_previews(payload, args.dump_previews)
        return 0
    except RenderError as exc:
        print(f"render_page: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
