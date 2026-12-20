"""Offline rendering and Walkr validation tests for the catch-up visual page."""

from html import escape
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CATCH_UP_DIR = ROOT / "packages/tenantext/skills/coordinator-skills/catch-up"
RENDER_SCRIPT = CATCH_UP_DIR / "scripts/render_page.py"
FORMAT_DOC = CATCH_UP_DIR / "FORMAT.md"
WALKR_STORE = ROOT / "packages/walkr/src/feedback-store.js"
WALKR_FILES = ROOT / "packages/walkr/src/store-files.js"
WALKR_PAGE = ROOT / "packages/walkr/src/feedback.js"
WALKR_A2UI = ROOT / "packages/walkr/src/a2ui.js"
WALKR_TEMPLATES = ROOT / "packages/walkr/skills/walkr-grill-me/templates"
NODE = shutil.which("node")

VALIDATE_CREATE_JS = """
import fs from "node:fs";
import { normalizeCreate } from STORE_URL;
import { capture } from FILES_URL;
import { tileWidthOf, feedbackSurfaceMessages } from PAGE_URL;
import { checkA2uiMessages } from A2UI_URL;

const raw = JSON.parse(fs.readFileSync(process.argv[1], "utf8"));
const body = capture(raw);
const normalized = normalizeCreate(body);
const syntheticView = {
  schema: "walkr-feedback-session",
  version: 1,
  sessionId: "20261217T120000Z-abcdef012345",
  createdAt: "2026-12-17T12:00:00.000Z",
  updatedAt: "2026-12-17T12:00:00.000Z",
  revision: 1,
  status: "open",
  ...normalized,
  expandRequests: [],
  actionableCount: normalized.items.filter((i) => i.status === "open").length,
  answeredCount: 0,
  openCount: normalized.items.filter((i) => i.status === "open").length,
  pendingExpands: [],
  isNew: true,
};
const surfaces = feedbackSurfaceMessages(syntheticView);
for (const surface of Object.values(surfaces)) {
  if (Array.isArray(surface)) checkA2uiMessages(surface);
}
const summary = normalized.items.map((item) => ({
  itemId: item.itemId,
  kind: item.kind,
  actions: item.actions,
  tileWidth: tileWidthOf(item),
  status: item.status,
  options: item.options?.map((o) => ({
    optionId: o.optionId,
    format: o.overview?.format,
    height: o.overview?.height,
    expandable: o.expandable,
  })),
  previewFormat: item.preview?.format,
  previewFit: item.preview?.fit ?? null,
  previewHeight: item.preview?.height ?? null,
}));
process.stdout.write(JSON.stringify({ layout: normalized.layout, previous: normalized.previous ?? null, items: summary }));
"""

VALIDATE_ROUND_JS = """
import fs from "node:fs";
import { LIMITS, normalizeRoundContent } from STORE_URL;
import { capture, id } from FILES_URL;

const spec = JSON.parse(fs.readFileSync(process.argv[1], "utf8"));
const body = capture(spec.round);
id(body.actionId);
if (body.actionId.length > LIMITS.short) {
  throw new Error(`actionId exceeds ${LIMITS.short} characters`);
}
const kinds = new Map(spec.kinds);
const out = body.items.map((entry) => {
  const kind = kinds.get(entry.itemId);
  return { itemId: entry.itemId, ...normalizeRoundContent({ itemId: entry.itemId, kind }, entry) };
});
process.stdout.write(JSON.stringify({
  actionId: body.actionId,
  count: out.length,
  itemIds: out.map((x) => x.itemId),
  previewFits: Object.fromEntries(out.filter((x) => x.preview).map((x) => [x.itemId, x.preview.fit ?? null])),
}));
"""


def make_option(option_id, label, summary, *, pattern="flow", parts=None, highlight=1, cost="low", risk="low", undo="easy"):
    return {
        "optionId": option_id,
        "label": label,
        "summary": summary,
        "facts": {
            "what": f"Do {label.lower()} with verified scope.",
            "why": f"Matches the goal for {label.lower()}.",
            "cost": "Small bounded step.",
            "risk": "Low impact on active users.",
            "undo": "Revert the commit or setting.",
        },
        "sketch": {
            "pattern": pattern,
            "parts": parts or ["Current state", label[:16], "Result"],
            "highlight": highlight,
            "caption": f"Effect of {label.lower()}.",
        },
        "chips": {"cost": cost, "risk": risk, "undo": undo},
    }


def make_call(item_id, title, area="App", *, option_count=2):
    options = [
        make_option("opt-1", f"Approve {item_id}", f"Proceed with {title.lower()}.", highlight=2),
        make_option("opt-2", f"Hold {item_id}", f"Wait on {title.lower()}.", pattern="split", parts=["Keep current", "Defer change"], highlight=1),
    ]
    if option_count == 3:
        options.append(
            make_option("opt-3", f"Partial {item_id}", f"Apply only top fixes for {title.lower()}.",
                        pattern="stack", parts=["Top fixes", "Defer rest"], highlight=1, cost="medium")
        )
    return {
        "itemId": item_id,
        "area": area,
        "title": title,
        "prompt": f"Choose how to proceed on {title.lower()}.",
        "options": options,
    }


def sample_project_data():
    return {
        "slug": "sample-check",
        "title": "Catch-up: demo-project, last 24 hours",
        "brief": "What changed in the last 24 hours, current status, and two calls that wait on you.",
        "mode": "project",
        "window": {
            "start": "2026-12-16 12:00 UTC",
            "end": "2026-12-17 12:00 UTC",
            "label": "last 24 hours",
        },
        "waits": {
            "approvalNote": "Merges, deploys, restarts and deletions still need your word.",
            "gates": [
                {"title": "Release gate", "from": "Faster build ready", "gate": "Owner approval", "to": "Dev live", "state": "waits"}
            ],
        },
        "happened": {
            "events": [
                {"time": "08:10 UTC", "area": "App", "title": "Saved filters live", "detail": "Users can save filter presets.", "state": "done"},
                {
                    "time": "10:45 UTC",
                    "area": "Checks",
                    "title": "Live smoke suite",
                    "detail": "9 of 10 checks passed; export check failed.",
                    "state": "failed",
                    "progress": {"done": 9, "total": 10, "unit": "checks"},
                },
                {"time": "Pending", "area": "App", "title": "Faster startup build", "detail": "Built and reviewed; waits on restart.", "state": "waits"},
            ]
        },
        "status": {
            "groups": [
                {
                    "name": "App",
                    "progress": {"done": 3, "total": 5, "unit": "steps"},
                    "items": [
                        {
                            "label": "Faster startup build",
                            "detail": "Reviewed and tested; waits on restart word.",
                            "proof": "verified",
                            "source": "review log, 2026-12-17",
                            "progress": {"done": 2, "total": 2, "unit": "checks"},
                            "children": [
                                {"label": "Unit suite", "state": "done", "detail": "Passed"},
                                {"label": "Service restart", "state": "waits", "detail": "Needs approval"},
                            ],
                        },
                        {"label": "Export job", "state": "failed", "detail": "Fails on empty filter", "proof": "verified", "source": "smoke test"},
                    ],
                },
                {
                    "name": "Trackers",
                    "items": [
                        {"label": "Tracker sync", "state": "not-proven", "detail": "Token expired; not read", "proof": "unknown"},
                    ],
                },
            ],
            "diagrams": [
                {
                    "type": "dependencies",
                    "title": "Release dependencies",
                    "nodes": [
                        {"id": "build", "label": "Reviewed build", "state": "done"},
                        {"id": "gate", "label": "Owner word", "state": "waits", "gate": True},
                        {"id": "live", "label": "Live app", "state": "planned"},
                    ],
                    "edges": [
                        {"from": "build", "to": "gate", "gate": True, "label": "approve"},
                        {"from": "gate", "to": "live", "label": "restart"},
                    ],
                },
                {
                    "type": "before-after",
                    "title": "Startup improvement",
                    "before": {"label": "Before", "items": ["Cold load 4.2 s", "Blocking cache read"]},
                    "after": {"label": "After", "items": ["Cold load 1.1 s", "Lazy cache warmup"]},
                },
            ],
            "roadmap": [
                {"label": "Approve release restart", "state": "waits", "cost": "10 s restart", "recommended": True},
                {"label": "Fix empty filter export", "state": "planned", "cost": "1 worker task"},
            ],
            "sources": ["Session notes and integration branch checked 2026-12-17 12:00 UTC."],
            "gaps": ["Issue tracker read failed; token refresh needed."],
            "gates": ["Restarting the dev service requires owner approval."],
        },
        "next": make_call("next", "What is next", "Direction"),
        "rails": {
            "itemId": "rails",
            "title": "On the rails",
            "verdict": "partly",
            "reason": "Core app ships quickly; one export failure needs focus.",
            "proposals": ["Release the faster build", "Fix the export check", "Leave minor UI nits for later"],
            "options": [
                make_option("opt-1", "Follow proposals", "Release first, then fix export.", highlight=1),
                make_option("opt-2", "Fix export first", "Hold release until export passes.", pattern="stack", parts=["Fix export", "Release build"], highlight=1),
            ],
        },
        "calls": [
            make_call("call-release", "Release the faster build?", "App", option_count=2),
            make_call("call-findings", "Handle the panel findings?", "UI panel", option_count=3),
        ],
        "tickets": {
            "writes": [
                {
                    "id": "W1",
                    "action": "close",
                    "target": "Saved filters",
                    "content": "Close after deployment at 08:10 UTC.",
                    "proof": "Deployment check log, 08:10 UTC",
                    "prerequisites": "None",
                },
                {
                    "id": "W2",
                    "action": "comment",
                    "target": "Export job",
                    "content": "Record failing smoke check on empty filter.",
                    "proof": "Smoke suite output, 10:45 UTC",
                    "prerequisites": "W1 independent",
                },
            ]
        },
    }


class CatchUpPageTests(unittest.TestCase):
    def run_render(self, *args):
        return subprocess.run([sys.executable, str(RENDER_SCRIPT), *args], capture_output=True, text=True)

    def validate_create_offline(self, request_path):
        script = (
            VALIDATE_CREATE_JS
            .replace("STORE_URL", json.dumps(WALKR_STORE.as_uri()))
            .replace("FILES_URL", json.dumps(WALKR_FILES.as_uri()))
            .replace("PAGE_URL", json.dumps(WALKR_PAGE.as_uri()))
            .replace("A2UI_URL", json.dumps(WALKR_A2UI.as_uri()))
        )
        res = subprocess.run([NODE, "--input-type=module", "-e", script, str(request_path)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, f"Walkr offline validation failed:\n{res.stderr}")
        return json.loads(res.stdout)

    def validate_round_offline(self, round_payload, kinds):
        script = (
            VALIDATE_ROUND_JS
            .replace("STORE_URL", json.dumps(WALKR_STORE.as_uri()))
            .replace("FILES_URL", json.dumps(WALKR_FILES.as_uri()))
        )
        with tempfile.TemporaryDirectory() as folder:
            spec_path = Path(folder) / "spec.json"
            spec_path.write_text(json.dumps({"round": round_payload, "kinds": list(kinds.items())}), encoding="utf-8")
            res = subprocess.run([NODE, "--input-type=module", "-e", script, str(spec_path)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"Walkr round validation failed:\n{res.stderr}")
            return json.loads(res.stdout)

    @unittest.skipUnless(NODE, "node is not installed")
    def test_sample_catch_up_renders_and_validates_offline_with_walkr(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            inp = root / "facts.json"
            out_dir = root / "round-1"
            previews = root / "previews"
            inp.write_text(json.dumps(sample_project_data()), encoding="utf-8")

            res = self.run_render(str(inp), "--out-dir", str(out_dir), "--dump-previews", str(previews))
            self.assertEqual(res.returncode, 0, res.stderr)

            req_path = out_dir / "request.json"
            wait_path = out_dir / "wait-input.json"
            self.assertTrue(req_path.is_file())
            self.assertTrue(wait_path.is_file())

            validated = self.validate_create_offline(req_path)
            by_id = {item["itemId"]: item for item in validated["items"]}
            self.assertEqual(
                ["waits", "happened", "status", "next", "rails", "call-release", "call-findings", "tickets"],
                [item["itemId"] for item in validated["items"]],
            )
            for comp_id in ("waits", "happened", "status"):
                self.assertEqual(by_id[comp_id]["kind"], "component")
                self.assertEqual(by_id[comp_id]["actions"], "accept-only")
                self.assertEqual(by_id[comp_id]["tileWidth"], "full")
                self.assertEqual(by_id[comp_id]["previewFormat"], "html")
            # Each component view asks Walkr to size its frame to the whole document, so the view never scrolls inside.
            for comp_id in ("waits", "happened", "status", "tickets"):
                self.assertEqual(by_id[comp_id]["previewFit"], "content", comp_id)

            self.assertEqual(by_id["tickets"]["kind"], "component")
            self.assertEqual(by_id["tickets"]["actions"], "accept-revise")
            self.assertEqual(by_id["tickets"]["tileWidth"], "full")

            for dec_id in ("next", "rails", "call-release", "call-findings"):
                item = by_id[dec_id]
                self.assertEqual(item["kind"], "decision")
                self.assertEqual(item["tileWidth"], "half")
                self.assertEqual(item["actions"], "submit-revise")
                self.assertTrue(all(o["format"] == "html" and not o["expandable"] for o in item["options"]))
                self.assertTrue(all(160 <= o["height"] <= 1200 for o in item["options"]))

            request_data = json.loads(req_path.read_text(encoding="utf-8"))
            req_by_id = {item["itemId"]: item for item in request_data["items"]}
            # Visual elements & sandbox hygiene
            self.assertIn("3 of 5 steps", req_by_id["status"]["preview"]["content"])
            self.assertIn("60%", req_by_id["status"]["preview"]["content"])
            self.assertIn("9 of 10 checks", req_by_id["happened"]["preview"]["content"])
            self.assertIn("90%", req_by_id["happened"]["preview"]["content"])
            self.assertIn("Accept approves exactly these ticket changes. Choose Another round to change or refuse them.",
                          req_by_id["tickets"]["preview"]["content"])
            self.assertIn("W1", req_by_id["tickets"]["preview"]["content"])
            self.assertIn("W2", req_by_id["tickets"]["preview"]["content"])
            # Uncounted Trackers item must show no progress bar
            trackers_chunk = req_by_id["status"]["preview"]["content"].split("Trackers", 1)[1].split("Release dependencies", 1)[0]
            self.assertNotIn("pbar-track", trackers_chunk)

            for html_file in previews.glob("*.html"):
                text = html_file.read_text(encoding="utf-8")
                self.assertNotRegex(text.lower(), r"<script\b|<iframe\b|<form\b|javascript:")
                self.assertNotIn("<!--", text)

            wait_data = json.loads(wait_path.read_text(encoding="utf-8"))
            self.assertEqual(["next", "rails", "call-release", "call-findings"],
                             [q["itemId"] for q in wait_data["questions"]])

    @unittest.skipUnless(NODE, "node is not installed")
    def test_format_doc_json_example_renders_and_validates_offline(self):
        text = FORMAT_DOC.read_text(encoding="utf-8")
        match = re.search(r"```json\n(.*?)\n```", text, re.S)
        self.assertIsNotNone(match, "FORMAT.md must include a fenced JSON example")
        with tempfile.TemporaryDirectory() as folder:
            inp = Path(folder) / "doc-example.json"
            out = Path(folder) / "request.json"
            inp.write_text(match.group(1), encoding="utf-8")
            res = self.run_render(str(inp), "--strict", "--out", str(out))
            self.assertEqual(res.returncode, 0, res.stderr)
            self.validate_create_offline(out)

    def _add_page_parts(self, data):
        data["happened"]["paths"] = [
            {"name": "Reusable filters", "delivers": "You can save a filter (H1).", "helps": "Repeat a search in one click."},
            {"name": "Export warning", "delivers": "A check found a failure (H2).", "helps": "You know which exports to avoid."},
            {"name": "Startup speed", "delivers": "A faster build awaits approval (H3).", "helps": "You can plan the restart."},
        ]
        data["waits"]["faster"] = [{
            "title": "Schedule the restart", "removes": "One build waits for release.",
            "step": "Ask the owner for a restart time.",
        }]
        data["answer"] = {
            "question": "Can I export all items?", "short": "Not yet. The export check failed.",
            "points": [{"label": "Empty filter", "state": "failed", "detail": "No file appeared.",
                        "proof": "verified", "source": "Export check log"}],
            "next": "Retest the export after the fix.",
        }

    def test_optional_page_parts_keep_existing_items(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            inp = root / "facts.json"
            data = self._reference_shape_data()

            def render():
                inp.write_text(json.dumps(data), encoding="utf-8")
                result = self.run_render(str(inp), "--strict", "--out-dir", str(root))
                self.assertEqual(result.returncode, 0, result.stderr)
                return json.loads((root / "request.json").read_text(encoding="utf-8"))["items"]

            original = render()
            self._add_page_parts(data)
            items = render()
            ids = [item["itemId"] for item in original]
            self.assertNotIn("answer", ids)
            ids.insert(ids.index("status") + 1, "answer")
            self.assertEqual([item["itemId"] for item in items], ids)
            by_id = {item["itemId"]: item for item in items}
            self.assertEqual(by_id["answer"]["kind"], "component")
            self.assertEqual(by_id["answer"]["actions"], "accept-only")
            self.assertIn(data["answer"]["short"], by_id["answer"]["preview"]["content"])
            for path in data["happened"]["paths"]:
                self.assertIn(path["helps"], by_id["happened"]["preview"]["content"])
            codes = json.loads((root / "codes.json").read_text(encoding="utf-8"))["codes"]
            self.assertEqual(codes["F1"]["label"], data["waits"]["faster"][0]["title"])
            self.assertIn("F1", by_id["waits"]["preview"]["content"])

    def test_answer_moves_overflow_calls_to_the_next_round(self):
        data = self._reference_shape_data()
        self._add_page_parts(data)
        data["calls"] = [make_call(f"call-{i}", f"Decision {i}?") for i in range(1, 8)]
        with tempfile.TemporaryDirectory() as folder:
            inp = Path(folder) / "facts.json"
            inp.write_text(json.dumps(data), encoding="utf-8")
            first = self.run_render(str(inp), "--round", "1")
            second = self.run_render(str(inp), "--round", "2", "--previous-session-id", "20261217T120000Z-0123456789ab")
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertEqual(second.returncode, 0, second.stderr)
            first_ids = [item["itemId"] for item in json.loads(first.stdout)["items"]]
            second_ids = [item["itemId"] for item in json.loads(second.stdout)["items"]]
            self.assertEqual(second_ids, ["call-7", "tickets"])
            self.assertEqual(first_ids + second_ids, ["waits", "happened", "status", "answer", "next", "rails",
                                                      *[call["itemId"] for call in data["calls"]], "tickets"])

    @unittest.skipUnless(NODE, "node is not installed")
    def test_over_twelve_items_splits_into_linked_rounds_with_previous(self):
        data = sample_project_data()
        data["calls"] = [make_call(f"call-{i}", f"Decision {i}?", "Area A" if i % 2 else "Area B") for i in range(1, 10)]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            inp = root / "many.json"
            inp.write_text(json.dumps(data), encoding="utf-8")

            # Without --round, refuses >12 items clearly instead of collapsing into a numbered text item.
            too_many = self.run_render(str(inp))
            self.assertNotEqual(too_many.returncode, 0)
            self.assertIn("12-item", too_many.stderr)

            r1 = root / "r1.json"
            res1 = self.run_render(str(inp), "--round", "1", "--out", str(r1))
            self.assertEqual(res1.returncode, 0, res1.stderr)
            v1 = self.validate_create_offline(r1)
            self.assertEqual(len(v1["items"]), 12)
            self.assertIsNone(v1["previous"])
            self.assertNotIn("tickets", [i["itemId"] for i in v1["items"]])
            r1_waits = json.loads(r1.read_text(encoding="utf-8"))["items"][0]["preview"]["content"]
            self.assertIn("Round 1 of 2", r1_waits)

            # Round 2 without previousSessionId fails.
            no_prev = self.run_render(str(inp), "--round", "2")
            self.assertNotEqual(no_prev.returncode, 0)
            self.assertIn("--previous-session-id", no_prev.stderr)

            prev_id = "20261217T120000Z-0123456789ab"
            r2 = root / "r2.json"
            res2 = self.run_render(str(inp), "--round", "2", "--previous-session-id", prev_id, "--out", str(r2))
            self.assertEqual(res2.returncode, 0, res2.stderr)
            v2 = self.validate_create_offline(r2)
            self.assertEqual(v2["previous"], {"sessionId": prev_id})
            self.assertEqual(["call-8", "call-9", "tickets"], [i["itemId"] for i in v2["items"]])

            # Dedicated followup mode with settled items also validates offline.
            followup = {
                "slug": "sample-check",
                "title": "Catch-up: demo-project follow-up",
                "brief": "Remaining calls after Round 1.",
                "mode": "followup",
                "round": 2,
                "previousSessionId": prev_id,
                "settled": [{"itemId": "call-1", "title": "Decision 1?", "answer": "Approved opt-1"}],
                "calls": [make_call("call-8", "Decision 8?"), make_call("call-9", "Decision 9?")],
                "tickets": data["tickets"],
            }
            f_in = root / "followup.json"
            f_out = root / "followup-req.json"
            f_in.write_text(json.dumps(followup), encoding="utf-8")
            res_f = self.run_render(str(f_in), "--out", str(f_out))
            self.assertEqual(res_f.returncode, 0, res_f.stderr)
            vf = self.validate_create_offline(f_out)
            self.assertEqual(vf["previous"], {"sessionId": prev_id})
            self.assertEqual(["call-1", "call-8", "call-9", "tickets"], [i["itemId"] for i in vf["items"]])

    @unittest.skipUnless(NODE, "node is not installed")
    def test_thread_mode_with_full_scores_and_revise_payload(self):
        thread_data = {
            "slug": "thread-42",
            "title": "Catch-up thread: export fix",
            "brief": "Status of one branch and project scores.",
            "mode": "thread",
            "thread": {
                "title": "Export empty filter fix",
                "ref": "branch topic/export-fix",
                "state": "running",
                "verdict": "still needed",
                "verdictEvidence": "Smoke suite still fails on empty filter.",
                "whatThisIs": "Fixes crash when exporting with zero active filters.",
                "whereItIs": "Patch passes unit tests; live smoke run pending.",
                "nextStep": "Run live smoke check after review.",
                "progress": {"done": 2, "total": 3, "unit": "steps"},
                "items": [
                    {"label": "Unit tests", "state": "done", "proof": "verified", "source": "local run"},
                    {"label": "Live smoke", "state": "not-proven", "proof": "unknown"},
                ],
                "sources": ["Branch log 2026-12-17"],
            },
            "scores": {
                "rows": [
                    {"ticket": "#42 Export crash", "score": 9, "status": "running", "reason": "Blocks user export"},
                    {"ticket": "#50 Extra theme", "score": 2, "status": "waits", "reason": "Polish off the path"},
                ],
                "height": 900,
            },
            "calls": [make_call("call-smoke", "Run the live smoke test?")],
        }
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            inp = root / "thread.json"
            rev_dir = root / "rev-out"
            inp.write_text(json.dumps(thread_data), encoding="utf-8")
            res = self.run_render(str(inp), "--out-dir", str(rev_dir))
            self.assertEqual(res.returncode, 0, res.stderr)
            vt = self.validate_create_offline(rev_dir / "request.json")
            self.assertEqual(["thread", "scores", "call-smoke"], [i["itemId"] for i in vt["items"]])
            # The thread view fits its content; a height in the facts keeps its meaning and takes the place of the fit.
            vt_by_id = {i["itemId"]: i for i in vt["items"]}
            self.assertEqual((vt_by_id["thread"]["previewFit"], vt_by_id["thread"]["previewHeight"]), ("content", None))
            self.assertEqual((vt_by_id["scores"]["previewFit"], vt_by_id["scores"]["previewHeight"]), (None, 900))

            # In-place revision payload (decision + refusal receipt on tickets)
            rev_data = {
                "slug": "thread-42",
                "round": 1,
                "calls": [make_call("call-smoke", "Run the live smoke test after merge?")],
                "tickets": {"refusalReceipt": True, "message": "No ticket writes approved or made."},
            }
            rev_in = root / "rev.json"
            rev_in.write_text(json.dumps(rev_data), encoding="utf-8")
            res_r = self.run_render(str(rev_in), "--revise", "--rev", "2", "--out-dir", str(rev_dir))
            self.assertEqual(res_r.returncode, 0, res_r.stderr)
            rev_payload = json.loads((rev_dir / "round-rev-2.json").read_text(encoding="utf-8"))
            vr = self.validate_round_offline(rev_payload, {"call-smoke": "decision", "tickets": "component"})
            self.assertEqual(vr["itemIds"], ["call-smoke", "tickets"])
            self.assertEqual(vr["previewFits"], {"tickets": "content"}, "a revised view fits its content too")

    def test_html_escaping_and_literal_braces_are_safe(self):
        data = sample_project_data()
        payload = '<script>alert("x")</script> & {{facts.what}}'
        self._add_page_parts(data)
        text_fields = (
            ("happened", data["happened"]["paths"][0], ("name", "delivers", "helps")),
            ("waits", data["waits"]["faster"][0], ("title", "removes", "step")),
            ("answer", data["answer"], ("question", "short", "next")),
            ("answer", data["answer"]["points"][0], ("label", "detail", "source")),
        )
        for _, entry, keys in text_fields:
            for key in keys:
                entry[key] = f"{key}: {payload}"
        data["happened"]["events"][0]["title"] = payload
        data["status"]["groups"][0]["items"][0]["label"] = payload
        data["calls"][0]["options"][0]["facts"]["what"] = payload
        data["calls"][0]["options"][0]["sketch"]["parts"] = [payload[:20], "Safe part"]
        with tempfile.TemporaryDirectory() as folder:
            inp = Path(folder) / "xss.json"
            out = Path(folder) / "req.json"
            inp.write_text(json.dumps(data), encoding="utf-8")
            res = self.run_render(str(inp), "--out", str(out))
            self.assertEqual(res.returncode, 0, res.stderr)
            req = json.loads(out.read_text(encoding="utf-8"))
            by_id = {i["itemId"]: i for i in req["items"]}
            for item_id, entry, keys in text_fields:
                preview = by_id[item_id]["preview"]["content"]
                self.assertNotIn("<script>", preview)
                for key in keys:
                    self.assertIn(escape(entry[key]), preview)
            happened_html = by_id["happened"]["preview"]["content"]
            overview_html = by_id["call-release"]["options"][0]["overview"]["content"]
            for doc in (happened_html, overview_html):
                self.assertNotIn("<script>", doc)
                self.assertIn("&lt;script&gt;", doc)
                self.assertIn("{{facts.what}}", doc)

    def test_failure_paths_refuse_invalid_inputs_and_missing_templates(self):
        mod = runpy.run_path(str(RENDER_SCRIPT))
        resolve_walkr = mod["resolve_walkr"]
        RenderError = mod["RenderError"]

        # 1. Missing input file
        missing = self.run_render("/nonexistent/catch-up-missing.json")
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("Cannot read input file", missing.stderr)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            # 2. Malformed JSON
            bad_json = root / "bad.json"
            bad_json.write_text("{not json", encoding="utf-8")
            r_json = self.run_render(str(bad_json))
            self.assertNotEqual(r_json.returncode, 0)
            self.assertIn("Invalid JSON", r_json.stderr)

            # 3. Uncounted percent refused
            d = sample_project_data()
            d["status"]["groups"][0]["progress"] = {"percent": 60}
            p_bad = root / "bad-progress.json"
            p_bad.write_text(json.dumps(d), encoding="utf-8")
            r_prog = self.run_render(str(p_bad))
            self.assertNotEqual(r_prog.returncode, 0)
            self.assertIn("unsupported fields", r_prog.stderr)

            # 4. done > total refused
            d2 = sample_project_data()
            d2["status"]["groups"][0]["progress"] = {"done": 6, "total": 5, "unit": "steps"}
            p_over = root / "over-progress.json"
            p_over.write_text(json.dumps(d2), encoding="utf-8")
            r_over = self.run_render(str(p_over))
            self.assertNotEqual(r_over.returncode, 0)
            self.assertIn("cannot exceed", r_over.stderr)

            # 5. More than 3 proposals in On the rails refused
            d3 = sample_project_data()
            d3["rails"]["proposals"] = ["A", "B", "C", "D"]
            p_rails = root / "rails4.json"
            p_rails.write_text(json.dumps(d3), encoding="utf-8")
            r_rails = self.run_render(str(p_rails))
            self.assertNotEqual(r_rails.returncode, 0)
            self.assertIn("at most 3 proposals", r_rails.stderr)

            # 6. Unknown status state refused
            d4 = sample_project_data()
            d4["happened"]["events"][0]["state"] = "mystery"
            p_state = root / "bad-state.json"
            p_state.write_text(json.dumps(d4), encoding="utf-8")
            r_state = self.run_render(str(p_state))
            self.assertNotEqual(r_state.returncode, 0)
            self.assertIn("must be one of", r_state.stderr)

            # 7. Corrupt template directory refused
            bad_tpl = root / "empty-tpl"
            bad_tpl.mkdir()
            with self.assertRaises(RenderError):
                resolve_walkr(templates=bad_tpl)

            # 8. Direct call with --templates and --resolve-walkr
            r_res = self.run_render("--resolve-walkr", "--templates", str(WALKR_TEMPLATES))
            self.assertEqual(r_res.returncode, 0, r_res.stderr)
            info = json.loads(r_res.stdout)
            self.assertEqual(Path(info["templates"]), WALKR_TEMPLATES.resolve())
            self.assertTrue(Path(info["waiter"]).is_file())

            # 9. Tree cycle refused
            d5 = sample_project_data()
            d5["calls"][0]["parentId"] = "call-findings"
            d5["calls"][1]["parentId"] = "call-release"
            p_cyc = root / "cycle.json"
            p_cyc.write_text(json.dumps(d5), encoding="utf-8")
            r_cyc = self.run_render(str(p_cyc))
            self.assertNotEqual(r_cyc.returncode, 0)
            self.assertIn("cycle", r_cyc.stderr)

    def _extract_group_chip(self, status_html, group_name):
        pattern = (
            r'<span class="card-title">' + re.escape(group_name) + r'</span>'
            r'<div class="pill-row"><span class="count-badge">[^<]+</span>'
            r'<span class="chip st-([a-z-]+)">'
        )
        m = re.search(pattern, status_html)
        self.assertIsNotNone(m, f"Group card header not found for {group_name!r}")
        return m.group(1)

    def _extract_node_chip(self, html, node_label):
        pattern = (
            r'<span class="node-label">' + re.escape(node_label) + r'</span>'
            r'<span class="chip st-([a-z-]+)">'
        )
        m = re.search(pattern, html)
        self.assertIsNotNone(m, f"Tree node header not found for {node_label!r}")
        return m.group(1)

    def _extract_kpis(self, status_html):
        return {
            label: int(num)
            for num, label in re.findall(
                r'<div class="kpi-num">(\d+)</div><div class="kpi-lbl">([^<]+)</div>',
                status_html,
            )
        }

    def _extract_legend_states(self, html):
        m = re.search(r'<div class="legend">(.*?)</div>', html, re.S)
        self.assertIsNotNone(m, "Legend block not found")
        return re.findall(r'class="chip st-([a-z-]+)"', m.group(1))

    def test_group_and_tree_parent_states_derive_by_severity_and_refuse_explicit_state(self):
        data = sample_project_data()
        data["status"]["groups"] = [
            {
                "name": "Trackers & Disk",
                "items": [
                    {"label": "Tracker reads", "state": "not-proven"},
                    {"label": "Old worktrees", "state": "waits"},
                ],
            },
            {
                "name": "Block tests",
                "items": [
                    {"label": "Core blocks", "state": "done"},
                    {"label": "Minor flaws", "state": "not-proven"},
                ],
            },
            {
                "name": "Active jobs",
                "items": [
                    {"label": "Build step", "state": "done"},
                    {"label": "Smoke run", "state": "running"},
                ],
            },
            {
                "name": "Shipped",
                "items": [
                    {"label": "Prompt library", "state": "done"},
                    {"label": "Gallery", "state": "done"},
                ],
            },
            {
                "name": "Deep failure",
                "items": [
                    {
                        "label": "Release pipeline",
                        "children": [
                            {
                                "label": "Verification",
                                "children": [
                                    {"label": "Unit suite", "state": "done"},
                                    {"label": "Export smoke", "state": "failed"},
                                ],
                            },
                            {"label": "Restart gate", "state": "waits"},
                        ],
                    },
                    {"label": "Docs sync", "state": "running"},
                ],
            },
        ]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            inp = root / "derived.json"
            out = root / "req.json"
            inp.write_text(json.dumps(data), encoding="utf-8")
            res = self.run_render(str(inp), "--out", str(out))
            self.assertEqual(res.returncode, 0, res.stderr)

            req = json.loads(out.read_text(encoding="utf-8"))
            status_html = {i["itemId"]: i for i in req["items"]}["status"]["preview"]["content"]

            # Fixed severity order: failed > waits > not-proven > running > done
            self.assertEqual(self._extract_group_chip(status_html, "Trackers &amp; Disk"), "waits")
            self.assertEqual(self._extract_group_chip(status_html, "Block tests"), "not-proven")
            self.assertEqual(self._extract_group_chip(status_html, "Active jobs"), "running")
            self.assertEqual(self._extract_group_chip(status_html, "Shipped"), "done")
            self.assertEqual(self._extract_group_chip(status_html, "Deep failure"), "failed")

            # Parent tree nodes derive recursively from children without double-counting in KPI
            self.assertEqual(self._extract_node_chip(status_html, "Verification"), "failed")
            self.assertEqual(self._extract_node_chip(status_html, "Release pipeline"), "failed")
            self.assertEqual(
                self._extract_kpis(status_html),
                {"Done": 5, "Running": 2, "Failed": 1, "Not proven": 2, "Waits on you": 2},
            )
            self.assertIn("5 areas, 12 tracked items", status_html)

            # Explicit state on a status group is refused (even when contradicting or matching)
            bad_group = json.loads(json.dumps(data))
            bad_group["status"]["groups"][0]["state"] = "failed"
            p_bg = root / "bad-group-state.json"
            p_bg.write_text(json.dumps(bad_group), encoding="utf-8")
            r_bg = self.run_render(str(p_bg))
            self.assertNotEqual(r_bg.returncode, 0)
            self.assertIn("status.groups[0].state", r_bg.stderr)
            self.assertIn("derived", r_bg.stderr)

            # Explicit state on a tree node with children is refused
            bad_parent = json.loads(json.dumps(data))
            bad_parent["status"]["groups"][4]["items"][0]["state"] = "done"
            p_bp = root / "bad-parent-state.json"
            p_bp.write_text(json.dumps(bad_parent), encoding="utf-8")
            r_bp = self.run_render(str(p_bp))
            self.assertNotEqual(r_bp.returncode, 0)
            self.assertIn("children", r_bp.stderr)
            self.assertIn("derived", r_bp.stderr)

            # Explicit state on waits.groups is refused
            bad_waits_group = json.loads(json.dumps(data))
            bad_waits_group["waits"]["groups"] = [
                {"name": "App", "state": "failed", "calls": [{"title": "Ship?"}]}
            ]
            p_bwg = root / "bad-waits-group.json"
            p_bwg.write_text(json.dumps(bad_waits_group), encoding="utf-8")
            r_bwg = self.run_render(str(p_bwg))
            self.assertNotEqual(r_bwg.returncode, 0)
            self.assertIn("waits.groups[0].state", r_bwg.stderr)

            # thread.items parent node derives its state and refuses explicit state
            thread_ok = {
                "slug": "thread-tree",
                "title": "Catch-up thread: tree test",
                "brief": "Check thread tree derivation.",
                "mode": "thread",
                "thread": {
                    "title": "Tree check",
                    "ref": "branch topic/tree",
                    "state": "waits",
                    "verdict": "still needed",
                    "verdictEvidence": "Pending check.",
                    "whatThisIs": "Verifies parent derivation.",
                    "whereItIs": "One sub-item waits.",
                    "nextStep": "Approve sub-item.",
                    "items": [
                        {
                            "label": "Release bundle",
                            "children": [
                                {"label": "Build", "state": "done"},
                                {"label": "Approval", "state": "waits"},
                            ],
                        }
                    ],
                },
            }
            p_tok = root / "thread-ok.json"
            out_tok = root / "thread-ok-req.json"
            p_tok.write_text(json.dumps(thread_ok), encoding="utf-8")
            r_tok = self.run_render(str(p_tok), "--out", str(out_tok))
            self.assertEqual(r_tok.returncode, 0, r_tok.stderr)
            t_html = json.loads(out_tok.read_text(encoding="utf-8"))["items"][0]["preview"]["content"]
            self.assertEqual(self._extract_node_chip(t_html, "Release bundle"), "waits")

            thread_bad = json.loads(json.dumps(thread_ok))
            thread_bad["thread"]["items"][0]["state"] = "done"
            p_tbad = root / "thread-bad.json"
            p_tbad.write_text(json.dumps(thread_bad), encoding="utf-8")
            r_tbad = self.run_render(str(p_tbad))
            self.assertNotEqual(r_tbad.returncode, 0)
            self.assertIn("thread.items[0].state", r_tbad.stderr)

    @unittest.skipUnless(NODE, "node is not installed")
    def test_planned_state_renders_in_diagrams_and_roadmap_only_and_is_not_counted(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            # 1. With planned in status diagram, status roadmap, and waits gate diagram
            with_planned = sample_project_data()
            inp_p = root / "with-planned.json"
            out_p = root / "with-planned-req.json"
            inp_p.write_text(json.dumps(with_planned), encoding="utf-8")
            res_p = self.run_render(str(inp_p), "--out", str(out_p))
            self.assertEqual(res_p.returncode, 0, res_p.stderr)
            self.validate_create_offline(out_p)
            items_p = {i["itemId"]: i["preview"]["content"] for i in json.loads(out_p.read_text(encoding="utf-8"))["items"] if "preview" in i}

            # Diagram node has dashed outline, planned icon, and label Planned
            self.assertIn('stroke-dasharray="5 3"', items_p["status"])
            self.assertIn(">Planned</text>", items_p["status"])
            # Roadmap step uses rm-planned and st-planned chip
            self.assertIn('class="rm-step rm-planned"', items_p["status"])
            self.assertIn('class="chip st-planned"', items_p["status"])
            # waits gate diagram marks destination node as Planned with dashed outline
            self.assertIn('stroke-dasharray="5 3"', items_p["waits"])
            self.assertIn(">Planned</text>", items_p["waits"])
            # Legend includes planned ONLY on previews that actually use planned
            self.assertIn("planned", self._extract_legend_states(items_p["status"]))
            self.assertIn("planned", self._extract_legend_states(items_p["waits"]))
            self.assertNotIn("planned", self._extract_legend_states(items_p["happened"]))

            # 2. Without planned anywhere: KPI counts match identically, and legend omits planned
            no_planned = sample_project_data()
            no_planned["waits"].pop("gates", None)
            no_planned["status"]["diagrams"][0]["nodes"][2]["state"] = "waits"
            no_planned["status"]["roadmap"][1]["state"] = "waits"
            inp_n = root / "no-planned.json"
            out_n = root / "no-planned-req.json"
            inp_n.write_text(json.dumps(no_planned), encoding="utf-8")
            res_n = self.run_render(str(inp_n), "--out", str(out_n))
            self.assertEqual(res_n.returncode, 0, res_n.stderr)
            items_n = {i["itemId"]: i["preview"]["content"] for i in json.loads(out_n.read_text(encoding="utf-8"))["items"] if "preview" in i}

            kpis_with = self._extract_kpis(items_p["status"])
            kpis_without = self._extract_kpis(items_n["status"])
            self.assertEqual(kpis_with, kpis_without)
            self.assertNotIn("Planned", kpis_with)
            self.assertEqual(kpis_with, {"Done": 1, "Running": 0, "Failed": 1, "Not proven": 1, "Waits on you": 1})
            self.assertIn("2 areas, 4 tracked items", items_p["status"])
            self.assertNotIn("planned", self._extract_legend_states(items_n["status"]))
            self.assertNotIn("planned", self._extract_legend_states(items_n["waits"]))
            self.assertNotIn("planned", self._extract_legend_states(items_n["happened"]))

            # 3. planned in happened.diagrams adds planned to happened's legend
            hap_planned = sample_project_data()
            hap_planned["happened"]["diagrams"] = [
                {
                    "type": "flow",
                    "title": "Next rollout",
                    "nodes": [
                        {"id": "a", "label": "Merged", "state": "done"},
                        {"id": "b", "label": "Next deploy", "state": "planned"},
                    ],
                }
            ]
            inp_hp = root / "hap-planned.json"
            out_hp = root / "hap-planned-req.json"
            inp_hp.write_text(json.dumps(hap_planned), encoding="utf-8")
            res_hp = self.run_render(str(inp_hp), "--out", str(out_hp))
            self.assertEqual(res_hp.returncode, 0, res_hp.stderr)
            hap_html = {i["itemId"]: i["preview"]["content"] for i in json.loads(out_hp.read_text(encoding="utf-8"))["items"] if "preview" in i}["happened"]
            self.assertIn("planned", self._extract_legend_states(hap_html))

            # 4. planned is refused on every counted / non-diagram-or-roadmap item
            refusal_cases = []
            c_status_leaf = sample_project_data()
            c_status_leaf["status"]["groups"][1]["items"][0]["state"] = "planned"
            refusal_cases.append(("status-leaf", c_status_leaf, "status.groups[1].items[0].state"))

            c_status_child = sample_project_data()
            c_status_child["status"]["groups"][0]["items"][0]["children"][1]["state"] = "planned"
            refusal_cases.append(("status-child", c_status_child, "children[1].state"))

            c_event = sample_project_data()
            c_event["happened"]["events"][0]["state"] = "planned"
            refusal_cases.append(("happened-event", c_event, "happened.events[0].state"))

            c_call = sample_project_data()
            c_call["calls"][0]["state"] = "planned"
            refusal_cases.append(("call-state", c_call, "calls[0].state"))

            c_scores = sample_project_data()
            c_scores["scores"] = {
                "rows": [{"ticket": "#12", "score": 8, "status": "planned", "reason": "Future"}]
            }
            refusal_cases.append(("scores-row", c_scores, "scores.rows[0].status"))

            c_thread_state = {
                "slug": "t-plan",
                "title": "Thread planned",
                "brief": "Bad state.",
                "mode": "thread",
                "thread": {
                    "title": "T",
                    "ref": "branch x",
                    "state": "planned",
                    "verdict": "still needed",
                    "verdictEvidence": "Yes.",
                    "whatThisIs": "A.",
                    "whereItIs": "B.",
                    "nextStep": "C.",
                },
            }
            refusal_cases.append(("thread-state", c_thread_state, "thread.state"))

            c_thread_item = json.loads(json.dumps(c_thread_state))
            c_thread_item["thread"]["state"] = "running"
            c_thread_item["thread"]["items"] = [{"label": "Future step", "state": "planned"}]
            refusal_cases.append(("thread-item", c_thread_item, "thread.items[0].state"))

            for name, payload, expected_field in refusal_cases:
                case_path = root / f"refuse-{name}.json"
                case_path.write_text(json.dumps(payload), encoding="utf-8")
                res_bad = self.run_render(str(case_path))
                self.assertNotEqual(res_bad.returncode, 0, f"{name} should have been refused")
                self.assertIn("planned", res_bad.stderr, f"{name} error should mention planned")
                self.assertIn(expected_field, res_bad.stderr, f"{name} error should name {expected_field}")

    def test_isolated_copy_discovers_walkr_via_binary_link_or_rendered_skill(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            isolated = root / "plugin-copy" / "render_page.py"
            isolated.parent.mkdir(parents=True)
            shutil.copy2(RENDER_SCRIPT, isolated)

            empty_home = root / "empty-home"
            empty_home.mkdir()
            env_none = {"PATH": "/usr/bin:/bin", "HOME": str(empty_home)}
            none_res = subprocess.run([sys.executable, str(isolated), "--resolve-walkr"],
                                      capture_output=True, text=True, env=env_none)
            self.assertNotEqual(none_res.returncode, 0)
            self.assertIn("Walkr templates not found", none_res.stderr)

            # Discover through ~/.local/bin/walkr-feedback symlink (install.sh --with walkr layout)
            home_bin = root / "home-bin"
            link = home_bin / ".local/bin/walkr-feedback"
            link.parent.mkdir(parents=True)
            link.symlink_to(ROOT / "packages/walkr/src/walkr-feedback.js")
            bin_res = subprocess.run([sys.executable, str(isolated), "--resolve-walkr"],
                                     capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "HOME": str(home_bin)})
            self.assertEqual(bin_res.returncode, 0, bin_res.stderr)
            self.assertEqual(Path(json.loads(bin_res.stdout)["templates"]), WALKR_TEMPLATES.resolve())

            # Discover through rendered ~/.agents/skills/walkr-grill-me/SKILL.md (setup.js layout)
            home_skill = root / "home-skill"
            skill_md = home_skill / ".agents/skills/walkr-grill-me/SKILL.md"
            skill_md.parent.mkdir(parents=True)
            skill_md.write_text(f"Set `T` to `{WALKR_TEMPLATES}`.\n", encoding="utf-8")
            skill_res = subprocess.run([sys.executable, str(isolated), "--resolve-walkr"],
                                       capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "HOME": str(home_skill)})
            self.assertEqual(skill_res.returncode, 0, skill_res.stderr)
            self.assertEqual(Path(json.loads(skill_res.stdout)["templates"]), WALKR_TEMPLATES.resolve())

    def test_plan_rounds_exhaustive_matrix_and_waits_banner(self):
        mod = runpy.run_path(str(RENDER_SCRIPT))
        plan_rounds = mod["plan_rounds"]
        render_create_request = mod["render_create_request"]
        RenderError = mod["RenderError"]
        template_text = (WALKR_TEMPLATES / "overview.html").read_text(encoding="utf-8")

        base_template = sample_project_data()
        sample_scores = {
            "rows": [
                {"ticket": "#11 Core task", "score": 9, "status": "running", "reason": "On path"},
            ]
        }
        all_calls = [make_call(f"call-{i}", f"Decision {i}?", "Area A" if i % 2 else "Area B") for i in range(1, 21)]
        boundary_requests = []

        for base_items in (5, 6):
            expected_base_ids = (
                ["waits", "happened", "status", "next", "rails"]
                if base_items == 5
                else ["waits", "happened", "status", "scores", "next", "rails"]
            )
            for num_calls in range(0, 21):
                for has_tickets in (False, True):
                    label = f"base={base_items}, calls={num_calls}, tickets={has_tickets}"
                    # 1. Direct plan_rounds invariants
                    call_stubs = [(f"call-{i}", i) for i in range(1, num_calls + 1)]
                    planned = plan_rounds(base_items, call_stubs, has_tickets)
                    self.assertGreaterEqual(len(planned), 1, label)
                    planned_calls = []
                    planned_ticket_rounds = []
                    for r_idx, rp in enumerate(planned, 1):
                        self.assertEqual(rp["include_base"], r_idx == 1, label)
                        r_count = (base_items if rp["include_base"] else 0) + len(rp["calls"]) + (1 if rp["include_tickets"] else 0)
                        self.assertGreaterEqual(r_count, 1, label)
                        self.assertLessEqual(r_count, 12, label)
                        planned_calls.extend(c[0] for c in rp["calls"])
                        if rp["include_tickets"]:
                            planned_ticket_rounds.append(r_idx)
                    self.assertEqual(planned_calls, [f"call-{i}" for i in range(1, num_calls + 1)], label)
                    if has_tickets:
                        self.assertEqual(planned_ticket_rounds, [len(planned)], label)
                        if len(planned) > 1:
                            self.assertFalse(planned[0]["include_tickets"], label)
                    else:
                        self.assertEqual(planned_ticket_rounds, [], label)

                    # 2. Full render_create_request across all rounds and previous linkage
                    data = json.loads(json.dumps(base_template))
                    if base_items == 6:
                        data["scores"] = sample_scores
                    else:
                        data.pop("scores", None)
                    data["calls"] = all_calls[:num_calls]
                    if not has_tickets:
                        data.pop("tickets", None)

                    total_items = base_items + num_calls + (1 if has_tickets else 0)
                    if total_items > 12:
                        with self.assertRaises(RenderError) as ctx:
                            render_create_request(data, template_text)
                        self.assertIn("12-item", str(ctx.exception), label)

                    seen_calls = []
                    ticket_rounds = []
                    prev_session = None
                    for r_idx in range(1, len(planned) + 1):
                        if r_idx > 1:
                            with self.assertRaises(RenderError):
                                render_create_request(data, template_text, round_num=r_idx)
                        req, _, r_info = render_create_request(
                            data,
                            template_text,
                            round_num=r_idx,
                            previous_session_id=prev_session,
                        )
                        item_ids = [item["itemId"] for item in req["items"]]
                        self.assertGreaterEqual(len(item_ids), 1, label)
                        self.assertLessEqual(len(item_ids), 12, label)
                        if r_idx == 1:
                            self.assertNotIn("previous", req, label)
                            self.assertEqual(item_ids[:base_items], expected_base_ids, label)
                            waits_html = req["items"][0]["preview"]["content"]
                            self.assertNotRegex(waits_html.lower(), r"\b0 more call", label)
                            if len(planned) > 1:
                                self.assertIn(f"Round 1 of {len(planned)}", waits_html, label)
                                rem_calls = num_calls - r_info["shown_calls"]
                                if rem_calls == 0:
                                    self.assertTrue(has_tickets, label)
                                    self.assertIn("only the ticket changes item follows", waits_html, label)
                                else:
                                    self.assertIn(f"{rem_calls} more call", waits_html, label)
                        else:
                            self.assertEqual(req["previous"], {"sessionId": prev_session}, label)
                            for base_id in expected_base_ids:
                                self.assertNotIn(base_id, item_ids, label)

                        for iid in item_ids:
                            if iid.startswith("call-"):
                                seen_calls.append(iid)
                            elif iid == "tickets":
                                ticket_rounds.append(r_idx)

                        if (base_items, num_calls, has_tickets) in (
                            (5, 7, True),
                            (6, 6, True),
                            (5, 19, True),
                            (6, 18, True),
                        ):
                            boundary_requests.append((label, r_idx, len(planned), req))

                        prev_session = f"20261217T12000{r_idx}Z-abcdef0123{r_idx:02x}"

                    self.assertEqual(seen_calls, [f"call-{i}" for i in range(1, num_calls + 1)], label)
                    self.assertEqual(ticket_rounds, [len(planned)] if has_tickets else [], label)

        # Verify critical ticket-only final rounds validate offline against Walkr Feedback
        if NODE:
            with tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                for idx, (label, r_idx, r_tot, req) in enumerate(boundary_requests):
                    req_path = root / f"boundary-{idx}.json"
                    req_path.write_text(json.dumps(req), encoding="utf-8")
                    validated = self.validate_create_offline(req_path)
                    self.assertLessEqual(len(validated["items"]), 12, label)
                    if r_idx == r_tot:
                        self.assertEqual([i["itemId"] for i in validated["items"]], ["tickets"], label)
                        self.assertIsNotNone(validated["previous"], label)

    def test_thread_and_waits_input_type_checks(self):
        base_thread = {
            "slug": "thread-types",
            "title": "Catch-up thread: type checks",
            "brief": "Verify list and object checks.",
            "mode": "thread",
            "thread": {
                "title": "Type check thread",
                "ref": "branch topic/types",
                "state": "running",
                "verdict": "still needed",
                "verdictEvidence": "Check in progress.",
                "whatThisIs": "Validates thread list inputs.",
                "whereItIs": "Under test.",
                "nextStep": "Run test suite.",
                "sources": [],
                "gaps": [],
            },
        }
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            # Empty lists for thread.sources and thread.gaps are accepted
            ok_thread = root / "thread-ok.json"
            ok_thread.write_text(json.dumps(base_thread), encoding="utf-8")
            res_ok = self.run_render(str(ok_thread))
            self.assertEqual(res_ok.returncode, 0, res_ok.stderr)

            # Non-list thread.sources and thread.gaps are refused with field name
            for field in ("sources", "gaps"):
                for tag, bad_val in (("str", "single-entry"), ("empty-str", ""), ("dict", {"k": "v"}), ("int", 42)):
                    bad = json.loads(json.dumps(base_thread))
                    bad["thread"][field] = bad_val
                    p = root / f"thread-bad-{field}-{tag}.json"
                    p.write_text(json.dumps(bad), encoding="utf-8")
                    res = self.run_render(str(p))
                    self.assertNotEqual(res.returncode, 0, f"thread.{field}={bad_val!r} should fail")
                    self.assertIn(f"thread.{field}", res.stderr)

            # Valid explicit waits.groups renders cleanly
            good_waits = sample_project_data()
            good_waits["waits"]["groups"] = [
                {"name": "App", "calls": [{"code": "C1", "title": "Ship release?", "state": "waits"}]}
            ]
            p_gw = root / "waits-good.json"
            p_gw.write_text(json.dumps(good_waits), encoding="utf-8")
            res_gw = self.run_render(str(p_gw))
            self.assertEqual(res_gw.returncode, 0, res_gw.stderr)

            # Non-list waits.groups refused with field name
            for tag, bad_groups in (("str", "App"), ("dict", {"name": "App"})):
                bad = sample_project_data()
                bad["waits"]["groups"] = bad_groups
                p = root / f"waits-bad-groups-{tag}.json"
                p.write_text(json.dumps(bad), encoding="utf-8")
                res = self.run_render(str(p))
                self.assertNotEqual(res.returncode, 0)
                self.assertIn("waits.groups", res.stderr)

            # Non-list waits.groups[].calls refused with field name
            for tag, bad_calls in (("str", "not-a-list"), ("null", None), ("dict", {"title": "x"}), ("int", 5)):
                bad = sample_project_data()
                bad["waits"]["groups"] = [{"name": "App", "calls": bad_calls}]
                p = root / f"waits-bad-calls-{tag}.json"
                p.write_text(json.dumps(bad), encoding="utf-8")
                res = self.run_render(str(p))
                self.assertNotEqual(res.returncode, 0, f"waits.groups[0].calls={bad_calls!r} should fail")
                self.assertIn("waits.groups[0].calls", res.stderr)

            # Non-object entry inside waits.groups[].calls refused with indexed field name
            for tag, bad_entry in (("str", "Ship?"), ("int", 7), ("list", ["Ship?"]), ("null", None)):
                bad = sample_project_data()
                bad["waits"]["groups"] = [
                    {
                        "name": "App",
                        "calls": [
                            {"title": "Valid call", "state": "waits"},
                            bad_entry,
                        ],
                    }
                ]
                p = root / f"waits-bad-entry-{tag}.json"
                p.write_text(json.dumps(bad), encoding="utf-8")
                res = self.run_render(str(p))
                self.assertNotEqual(res.returncode, 0, f"waits.groups[0].calls[1]={bad_entry!r} should fail")
                self.assertIn("waits.groups[0].calls[1]", res.stderr)

    def test_revise_request_validates_slug_and_explicit_action_id(self):
        base_rev = {
            "round": 1,
            "tickets": {"refusalReceipt": True, "message": "No ticket writes approved or made."},
        }
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            # Invalid slugs refused when actionId is derived from slug
            for tag, bad_slug in (
                ("upper", "BadSlug"),
                ("space", "bad slug"),
                ("leading-dash", "-bad"),
                ("slash", "bad/slug"),
                ("too-long", "a" * 50),
                ("empty", ""),
                ("int", 123),
            ):
                payload = dict(base_rev, slug=bad_slug)
                p = root / f"rev-bad-slug-{tag}.json"
                p.write_text(json.dumps(payload), encoding="utf-8")
                res = self.run_render(str(p), "--revise", "--rev", "1")
                self.assertNotEqual(res.returncode, 0, f"slug={bad_slug!r} should fail")
                self.assertIn("slug", res.stderr)

            # Valid derived slug succeeds and validates offline
            good_derived = dict(base_rev, slug="good-slug_1.2")
            p_gd = root / "rev-good-derived.json"
            out_gd = root / "rev-good-derived-out.json"
            p_gd.write_text(json.dumps(good_derived), encoding="utf-8")
            res_gd = self.run_render(str(p_gd), "--revise", "--rev", "2", "--out", str(out_gd))
            self.assertEqual(res_gd.returncode, 0, res_gd.stderr)
            gd_json = json.loads(out_gd.read_text(encoding="utf-8"))
            self.assertEqual(gd_json["actionId"], "catch-up-good-slug_1.2-r1-v2")
            if NODE:
                vr = self.validate_round_offline(gd_json, {"tickets": "component"})
                self.assertEqual(vr["actionId"], "catch-up-good-slug_1.2-r1-v2")

            # Explicit valid actionId succeeds (even without slug or with unused invalid slug)
            good_explicit = dict(base_rev, slug="INVALID SLUG", actionId="Custom_Action.1-v2")
            p_ge = root / "rev-good-explicit.json"
            out_ge = root / "rev-good-explicit-out.json"
            p_ge.write_text(json.dumps(good_explicit), encoding="utf-8")
            res_ge = self.run_render(str(p_ge), "--revise", "--rev", "1", "--out", str(out_ge))
            self.assertEqual(res_ge.returncode, 0, res_ge.stderr)
            ge_json = json.loads(out_ge.read_text(encoding="utf-8"))
            self.assertEqual(ge_json["actionId"], "Custom_Action.1-v2")
            if NODE:
                vr2 = self.validate_round_offline(ge_json, {"tickets": "component"})
                self.assertEqual(vr2["actionId"], "Custom_Action.1-v2")

            # Invalid explicit actionId refused by require_token_id rule
            for tag, bad_aid in (
                ("space", "bad id"),
                ("slash", "bad/id"),
                ("leading-dash", "-bad"),
                ("newline", "bad\nid"),
                ("empty", ""),
                ("null", None),
                ("too-long", "a" * 65),
                ("int", 99),
            ):
                payload = dict(base_rev, slug="ok-slug", actionId=bad_aid)
                p = root / f"rev-bad-aid-{tag}.json"
                p.write_text(json.dumps(payload), encoding="utf-8")
                res = self.run_render(str(p), "--revise", "--rev", "1")
                self.assertNotEqual(res.returncode, 0, f"actionId={bad_aid!r} should fail")
                self.assertIn("actionId", res.stderr)

    def _reference_shape_data(self):
        data = sample_project_data()
        data["status"]["diagrams"] = []
        data["status"]["groups"][0]["items"][1]["source"] = "smoke log, 2026-12-17"
        data["status"]["groups"][1]["items"][0]["source"] = "tracker check, 2026-12-17"
        return data

    def test_form_check_passes_reference_shape_and_flags_limit_breaks_with_strict(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            good_path = root / "reference-shape.json"
            good_dir = root / "good-out"
            good_path.write_text(json.dumps(self._reference_shape_data()), encoding="utf-8")

            res_good = self.run_render(str(good_path), "--strict", "--out-dir", str(good_dir))
            self.assertEqual(res_good.returncode, 0, res_good.stderr)
            self.assertEqual((good_dir / "form-findings.txt").read_text(encoding="utf-8"), "")
            self.assertTrue((good_dir / "request.json").is_file())

            # One break of a limit from the limit table of the renderer.
            limits = runpy.run_path(str(RENDER_SCRIPT))["FORM_LIMITS"]
            broken = self._reference_shape_data()
            broken["status"]["gaps"] = [f"Gap {i}" for i in range(limits["max_gaps"] + 1)]

            bad_path = root / "broken.json"
            bad_path.write_text(json.dumps(broken), encoding="utf-8")

            warn_dir = root / "warn-out"
            res_warn = self.run_render(str(bad_path), "--out-dir", str(warn_dir))
            self.assertEqual(res_warn.returncode, 0, res_warn.stderr)
            self.assertTrue((warn_dir / "request.json").is_file())
            warn_findings = [
                line for line in (warn_dir / "form-findings.txt").read_text(encoding="utf-8").splitlines() if line
            ]
            self.assertTrue(warn_findings)
            self.assertTrue(all(line.startswith("form: ") for line in warn_findings))
            for line in warn_findings:
                self.assertIn(line, res_warn.stderr)

            strict_dir = root / "strict-out"
            res_strict = self.run_render(str(bad_path), "--strict", "--out-dir", str(strict_dir))
            self.assertEqual(res_strict.returncode, 1)
            self.assertFalse((strict_dir / "request.json").exists())
            strict_findings = [
                line for line in (strict_dir / "form-findings.txt").read_text(encoding="utf-8").splitlines() if line
            ]
            self.assertEqual(strict_findings, warn_findings)

    def assert_codes_stay(self, earlier, later, seen):
        """An item keeps its code, and a new item gets a code that no earlier render used."""
        def item(code, entry):
            return code[0], entry["itemId"] if entry["section"] == "calls" else entry["label"]

        earlier_items = {item(code, entry): code for code, entry in earlier.items()}
        later_items = {item(code, entry): code for code, entry in later.items()}
        for key, code in earlier_items.items():
            if key in later_items:
                self.assertEqual(later_items[key], code, key)
        for key, code in later_items.items():
            if key not in earlier_items:
                self.assertNotIn(code, seen, key)
        seen.update(later)

    def test_item_codes_stay_with_their_items(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            out_dir = root / "round-1"
            data = self._reference_shape_data()

            def render(name, payload, *args):
                path = root / f"{name}.json"
                path.write_text(json.dumps(payload), encoding="utf-8")
                result = self.run_render(str(path), *args)
                self.assertEqual(result.returncode, 0, result.stderr)

            def codes_in(folder):
                return json.loads((folder / "codes.json").read_text(encoding="utf-8"))["codes"]

            render("facts", data, "--strict", "--out-dir", str(out_dir))
            if NODE:
                self.validate_create_offline(out_dir / "request.json")
            codes = codes_in(out_dir)
            self.assertTrue(codes)
            req = json.loads((out_dir / "request.json").read_text(encoding="utf-8"))
            text = {
                item["itemId"]: re.sub(r"<[^>]+>", " ", item["preview"]["content"])
                for item in req["items"]
                if "preview" in item
            }
            for code, entry in codes.items():
                self.assertTrue(entry["label"])
                self.assertTrue(entry["place"])
                shown_in = "waits" if entry["section"] in ("calls", "waits") else entry["itemId"]
                self.assertRegex(text[shown_in], rf"\b{code}\b")
            seen = set(codes)

            # A revision removes the first event and the first status item, and adds one event.
            events = data["happened"]["events"][1:] + [
                {"time": "11:45 UTC", "area": "App", "title": "Revised event", "state": "done"}
            ]
            status = json.loads(json.dumps(data["status"]))
            status["groups"][0]["items"].pop(0)
            render("rev1", {"slug": data["slug"], "round": 1, "happened": {"events": events}, "status": status},
                   "--revise", "--rev", "1", "--out-dir", str(out_dir))
            after_rev1 = codes_in(out_dir)
            self.assert_codes_stay(codes, after_rev1, seen)
            labels = {entry["label"] for entry in after_rev1.values()}
            self.assertLessEqual({event["title"] for event in events}, labels)

            # A waits revision names a new call, and a revised call gets a new title.
            render("rev2", {
                "slug": data["slug"],
                "round": 1,
                "waits": data["waits"],
                "callsSummary": [{"itemId": "call-new", "title": "New call?", "area": "App"}],
                "calls": [make_call("call-findings", "Handle panel findings now?", "UI panel")],
            }, "--revise", "--rev", "2", "--out-dir", str(out_dir))
            after_rev2 = codes_in(out_dir)
            self.assert_codes_stay(after_rev1, after_rev2, seen)
            self.assertIn("call-new", {entry["itemId"] for entry in after_rev2.values()})

            # A follow-up round keeps the code of a call from round 1.
            render("followup", {
                "slug": data["slug"],
                "title": "Catch-up: follow-up",
                "brief": "Remaining calls after round 1.",
                "mode": "followup",
                "round": 2,
                "previousSessionId": "20261217T120000Z-0123456789ab",
                "calls": [make_call("call-extra", "Extra decision?"), make_call("call-findings", "Handle findings?")],
            }, "--strict", "--previous-codes", str(out_dir / "codes.json"), "--out-dir", str(root / "round-2"))
            self.assert_codes_stay(after_rev2, codes_in(root / "round-2"), seen)

            # Revising only the second call without an ID must not target the first tile.
            def call_codes(entries):
                return {code: (e["itemId"], e["label"]) for code, e in entries.items() if e["section"] == "calls"}

            unnamed = root / "unnamed"
            for call in data["calls"]:
                del call["itemId"]
            render("unnamed-facts", data, "--out-dir", str(unnamed))
            before = codes_in(unnamed)
            second = data["calls"][1]
            request = json.loads((unnamed / "request.json").read_text(encoding="utf-8"))
            target = next(item["itemId"] for item in request["items"] if item["title"] == second["title"])
            render("unnamed-rev", {"calls": [dict(second, prompt="Choose again.")]},
                   "--revise", "--rev", "1", "--out-dir", str(unnamed))
            revision = json.loads((unnamed / "round-rev-1.json").read_text(encoding="utf-8"))
            self.assertEqual([item["itemId"] for item in revision["items"]], [target])
            self.assertEqual(call_codes(codes_in(unnamed)), call_codes(before))

if __name__ == "__main__":
    unittest.main()
