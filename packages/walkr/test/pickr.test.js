import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import fs from "node:fs/promises";
import path from "node:path";
import { JSDOM } from "jsdom";
import { bootCompare } from "../src/compare.js";
import { CompareStore } from "../src/compare-store.js";
import {
  PICKR_OVERLAY_ATTR, applyPickrKey, chainFromElement, createWheelStepper,
  findByPath, hoverSelection, partName, partPathString, renderTextBlocks, safeDom, spliceParts, stepSelection,
} from "../src/pickr.js";
import { tmpRoot } from "./tmp-root.js";

test("Splice part names do not change the saved paths of Compare or ordinary Feedback", (t) => {
  const { window } = new JSDOM('<div id="before" data-part="hero"><b data-c="title" data-part="after"></b></div>');
  t.after(() => window.close());
  const dom = safeDom(window), doc = window.document, hero = doc.querySelector("div"), title = doc.querySelector("b");
  assert.equal(partPathString(title, doc, dom), "body > #before > title");
  spliceParts(doc);
  assert.equal(partPathString(title, doc, dom), "title");
});

async function makeStore(t) {
  const dir = await fs.mkdtemp(path.join(tmpRoot, "walkr-pickr-"));
  t.after(() => fs.rm(dir, { recursive: true, force: true }));
  return new CompareStore({ root: path.join(dir, "compare") });
}

test("store saves valid pickr marks and refuses invalid marks", async (t) => {
  const store = await makeStore(t);
  const { view: htmlSession } = await store.create({
    actionId: "create-html",
    workflow: "ui-options",
    title: "Plan cards",
    brief: "Compare two layouts.",
    options: [
      { optionId: "a", label: "Option A", format: "html", content: "<div>Card A</div>" },
      { optionId: "b", label: "Option B", format: "html", content: "<div>Card B</div>" },
    ],
  });
  const { view: textSession } = await store.create({
    actionId: "create-text",
    workflow: "text-revision",
    title: "Ticket update",
    brief: "Shorten text.",
    options: [
      { optionId: "short", label: "Short", format: "text", content: "Done." },
      { optionId: "plain", label: "Plain", format: "markdown", content: "All checks passed." },
    ],
  });

  const baseMark = { optionId: "a", component: "div.card", path: "body > main > div.card[2]", comment: "Keep badge.", text: "Pro $19" };

  // Missing or blank comment, unknown option, 51 marks, over-long comment, client meaning and a second mark of one part are refused.
  for (const [index, comment] of ["", "   ", null, 42].entries()) {
    await assert.rejects(
      store.submit(htmlSession.sessionId, { actionId: `bad-comment-${index}`, pick: "a", pickr: [{ ...baseMark, comment }] }),
      { code: "INVALID_REQUEST" },
    );
  }
  await assert.rejects(
    store.submit(textSession.sessionId, { actionId: "bad-text-option", pick: "short", pickr: [{ ...baseMark, optionId: "missing" }] }),
    { code: "INVALID_REQUEST" },
  );
  const fiftyOne = Array.from({ length: 51 }, (_, i) => ({ ...baseMark, path: `body > div[${i + 1}]` }));
  await assert.rejects(
    store.submit(htmlSession.sessionId, { actionId: "too-many", pick: "a", pickr: fiftyOne }),
    { code: "INVALID_REQUEST" },
  );
  await assert.rejects(
    store.submit(htmlSession.sessionId, { actionId: "long-comment", pick: "a", pickr: [{ ...baseMark, comment: "x".repeat(8001) }] }),
    { code: "INVALID_REQUEST" },
  );

  await assert.rejects(
    store.submit(htmlSession.sessionId, { actionId: "client-meaning", pick: "a", pickr: [{ ...baseMark, meaning: "use" }] }),
    { code: "INVALID_REQUEST" },
  );
  await assert.rejects(
    store.submit(htmlSession.sessionId, { actionId: "same-part", pick: "a", pickr: [baseMark, { ...baseMark, comment: "Second note." }] }),
    { code: "INVALID_REQUEST" },
  );

  // Valid marks save without ratings; optional legacy rating from an older client is ignored.
  const saved = await store.submit(htmlSession.sessionId, {
    actionId: "valid-pickr",
    pick: "a",
    pickr: [
      { optionId: "a", component: "footer", path: "body > footer", comment: "Drop footer." },
      { optionId: "a", component: "div.toggle", path: "body > div.toggle", comment: "Move closer.", rating: 2 },
      { optionId: "b", component: "table", path: "body > table", comment: "Align columns." },
      baseMark,
    ],
  });
  assert.deepEqual(saved.view.result.pickr, [
    { optionId: "a", component: "footer", path: "body > footer", comment: "Drop footer." },
    { optionId: "a", component: "div.toggle", path: "body > div.toggle", comment: "Move closer." },
    { optionId: "b", component: "table", path: "body > table", comment: "Align columns." },
    { optionId: "a", component: "div.card", path: "body > main > div.card[2]", comment: "Keep badge.", text: "Pro $19" },
  ]);

  // Text and Markdown options accept Pickr marks with the same schema.
  const savedText = await store.submit(textSession.sessionId, {
    actionId: "valid-text-pickr",
    pick: "short",
    pickr: [
      { optionId: "short", component: "p", path: "option > p", comment: "Too brief.", text: "Done." },
      { optionId: "plain", component: "p", path: "option > p", comment: "Tighten wording.", text: "All checks passed." },
    ],
  });
  assert.deepEqual(savedText.view.result.pickr, [
    { optionId: "short", component: "p", path: "option > p", comment: "Too brief.", text: "Done." },
    { optionId: "plain", component: "p", path: "option > p", comment: "Tighten wording.", text: "All checks passed." },
  ]);
});

test("pickr wheel step walks the chain in both directions and stops at both ends", () => {
  const dom = new JSDOM("<!doctype html><body><main><section><button>Try</button></section></main></body>");
  const doc = dom.window.document;
  const button = doc.querySelector("button");
  const section = doc.querySelector("section");
  const main = doc.querySelector("main");

  const chain = chainFromElement(button, doc);
  assert.deepEqual(chain, [button, section, main, doc.body]);

  const wheel = createWheelStepper();
  let sel = hoverSelection({ level: null }, chain);
  assert.equal(sel.current, button);

  // Stop at inner end (deepest part).
  let res = stepSelection(sel, wheel.feed(-40, 100));
  assert.equal(res.moved, false);
  assert.equal(res.boundary, "inner");
  assert.equal(res.current, button);

  // Walk outward (deltaY > 0) to body, honoring 70 ms throttle.
  assert.equal(wheel.feed(40, 120), 0);
  res = stepSelection(sel, wheel.feed(40, 200));
  assert.equal(res.moved, true);
  assert.equal(res.current, section);
  sel = res;

  res = stepSelection(sel, wheel.feed(40, 300));
  assert.equal(res.current, main);
  sel = res;

  res = stepSelection(sel, wheel.feed(40, 400));
  assert.equal(res.current, doc.body);
  sel = res;

  // Stop at outer end (body).
  res = stepSelection(sel, wheel.feed(40, 500));
  assert.equal(res.moved, false);
  assert.equal(res.boundary, "outer");
  assert.equal(res.current, doc.body);

  // Walk back inward to deepest part.
  sel = stepSelection(sel, wheel.feed(-40, 600));
  assert.equal(sel.current, main);
  sel = stepSelection(sel, wheel.feed(-40, 700));
  assert.equal(sel.current, section);
  sel = stepSelection(sel, wheel.feed(-40, 800));
  assert.equal(sel.current, button);
  assert.equal(sel.level, null);
  dom.window.close();
});

test("pickr part path follows the naming rule and ignores the overlay", () => {
  const dom = new JSDOM(`<!doctype html><body>
    <main id="plans">
      <div class="card first" data-component="HeroCard"><span>One</span></div>
      <div class="card" data-c="PlanBox"><p class="lead muted">A</p><p class="lead">B</p></div>
      <div class="card"><span>Plain</span></div>
      <div class="card"><span>Second</span></div>
    </main>
  </body>`);
  const doc = dom.window.document;
  // Overlay appended to documentElement must not affect paths or sibling indexes.
  const overlay = doc.createElement("div");
  overlay.setAttribute(PICKR_OVERLAY_ATTR, "true");
  doc.documentElement.append(overlay);

  const hero = doc.querySelector('[data-component="HeroCard"]');
  const plan = doc.querySelector('[data-c="PlanBox"]');
  const secondLead = plan.querySelectorAll("p")[1];
  const plainCards = doc.querySelectorAll("div.card");

  assert.equal(partPathString(hero, doc), "body > #plans > HeroCard");
  assert.equal(partPathString(secondLead, doc), "body > #plans > PlanBox > p.lead[2]");
  assert.equal(partPathString(plainCards[2], doc), "body > #plans > div.card[1]");
  assert.equal(partPathString(plainCards[3], doc), "body > #plans > div.card[2]");
  assert.equal(partPathString(plainCards[3].querySelector("span"), doc), "body > #plans > div.card[2] > span");
  assert.equal(partPathString(overlay, doc), "");
  dom.window.close();
});

test("pickr reads the true part when a hostile option shadows the properties of a form and of its document", () => {
  const win = new JSDOM("<!doctype html><body><main><form class='plan'><input></form></main></body>").window;
  const doc = win.document;
  const [body, main, form, input] = ["body", "main", "form", "input"].map((tag) => doc.querySelector(tag));
  // JSDOM has no named-property override of its own, so own properties simulate one.
  for (const name of ["parentElement", "getAttribute", "tagName"]) Object.defineProperty(form, name, { value: input });
  Object.defineProperty(doc, "body", { value: input });

  const dom = safeDom(win);
  // The walk over form.parentElement never ends: input, form, input.
  assert.deepEqual(chainFromElement(input, doc, dom), [input, form, main, body]);
  assert.equal(partName(form, dom), "form.plan");
  assert.equal(partPathString(input, doc, dom), "body > main > form.plan > input");
  win.close();
});

test("pickr keys open the comment dialog and remove the mark under the reticle", () => {
  const dom = new JSDOM("<!doctype html><body><div class='card'>Pro</div></body>");
  const doc = dom.window.document;
  const card = doc.querySelector(".card");

  const removed = [];
  let dialogOpenedFor = null;
  const dispatch = (key) => applyPickrKey(key, {
    current: card,
    onRemove: (el) => removed.push(el),
    onOpenDialog: (el) => { dialogOpenedFor = el; },
  });

  // Number keys 1..4 do nothing now that Pickr ratings are removed.
  assert.equal(dispatch("4").handled, false);

  const rc = dispatch("c");
  assert.equal(rc.handled, true);
  assert.equal(dialogOpenedFor, card);

  // Key 0 removes the mark.
  const r0 = dispatch("0");
  assert.equal(r0.handled, true);
  assert.deepEqual(removed, [card]);
  dom.window.close();
});

const SHELL = readFileSync(new URL("../src/compare.html", import.meta.url), "utf8");
const FRAME_BASE = `/_walkr/compare/o/${"a".repeat(64)}`;
const PAGE_SHELL = SHELL.replace("__FRAMES__", FRAME_BASE).replace("__TOKEN__", "b".repeat(64));

async function waitUntil(ready, expected, limit = 20_000) {
  const deadline = Date.now() + limit;
  while (!ready()) {
    if (Date.now() >= deadline) throw new Error(`Timed out waiting until ${expected}`);
    await new Promise((done) => setTimeout(done, 5));
  }
}

test("with the A2UI renderer and an HTML option, a Pickr mark reaches the submit body and shows read-only after submit", async (t) => {
  const sessionId = "20260101T000000Z-0123456789ab";
  const openView = {
    sessionId, workflow: "ui-options", title: "Plan cards", status: "open",
    brief: "Compare two layouts.", clarifications: [], revision: 1,
    options: [
      { optionId: "a", label: "Option A", format: "html", content: '<main><div class="card">Card A</div></main>' },
      { optionId: "b", label: "Option B", format: "html", content: '<main><div class="card">Card B</div></main>' },
    ],
  };
  let current = openView;
  let updatedAt = "v1";
  const submits = [];
  const dom = new JSDOM(PAGE_SHELL, { url: `http://localhost/#${sessionId};renderer=a2ui` });
  const win = dom.window, doc = win.document;
  const app = bootCompare(win, {
    refreshMs: 60000,
    fetch: async (route, options = {}) => {
      const tail = route.split("/").at(-1);
      if (options.method === "POST" && tail === "submit") {
        const body = JSON.parse(options.body);
        submits.push(body);
        const pickr = body.pickr ?? [];
        current = {
          ...openView, status: "submitted", revision: 2,
          result: { actionId: body.actionId, pick: body.pick, comments: body.comments ?? {}, ...(pickr.length ? { pickr } : {}), submittedAt: "2026-01-01T00:01:00.000Z" },
        };
        updatedAt = "v2";
        return { ok: true, json: async () => ({ view: current, result: { outcome: "submitted", result: current.result } }) };
      }
      const row = { ...current, ref: sessionId, type: "compare", updatedAt };
      return { ok: true, json: async () => (tail === "history" ? { rows: [row] } : { view: current }) };
    },
  });
  t.after(() => { app.close(); win.close(); });
  await app.ready;

  const frameA = doc.querySelector("#aStage #a-body-a iframe");
  const fdoc = frameA.contentDocument;
  const fwin = frameA.contentWindow;
  fdoc.open();
  fdoc.write('<!doctype html><body><main><div class="card">Card A</div></main></body>');
  fdoc.close();
  frameA.dispatchEvent(new win.Event("load"));

  const card = fdoc.querySelector(".card");
  card.dispatchEvent(new fwin.MouseEvent("mousemove", { bubbles: true, clientX: 10, clientY: 10 }));
  card.dispatchEvent(new fwin.MouseEvent("click", { bubbles: true, cancelable: true }));
  const popText = doc.getElementById("pickrPopText");
  popText.value = "Keep this card";
  popText.dispatchEvent(new win.Event("input"));
  doc.getElementById("pickrPopSave").click();

  doc.querySelector('#aStage [data-a2ui-id="pick"]').click();
  doc.querySelector('#decision [data-a2ui-id="submit"]').click();
  await waitUntil(() => submits.length === 1 && doc.getElementById("pickrToggle").hidden, "submit settles");

  assert.deepEqual(submits[0].pickr, [{
    optionId: "a",
    component: "div.card",
    path: "body > main > div.card",
    comment: "Keep this card",
    text: "Card A",
  }]);
  const rows = doc.querySelectorAll('#aStage [data-pickr-list="a"] [data-pickr-row]');
  assert.equal(rows.length, 1);
  assert.equal(rows[0].querySelector(".cmp-pickr-path").textContent, "body > main > div.card");
  assert.equal(rows[0].querySelector(".cmp-pickr-comment").textContent, "Keep this card");
  assert.equal(rows[0].querySelector(".cmp-pickr-x"), null);
});

test("stored Pickr choice defaults on, persists off across sessions, and ignores submitted sessions", async (t) => {
  const sHtml1 = "20260101T000001Z-0123456789ab";
  const sHtml2 = "20260101T000002Z-0123456789ab";
  const sText = "20260101T000003Z-0123456789ab";
  const sDone = "20260101T000004Z-0123456789ab";
  const htmlOpts = [
    { optionId: "a", label: "A", format: "html", content: "<div>A</div>" },
    { optionId: "b", label: "B", format: "html", content: "<div>B</div>" },
  ];
  const sessions = {
    [sHtml1]: { sessionId: sHtml1, workflow: "ui-options", title: "HTML 1", status: "open", brief: "One", clarifications: [], revision: 1, options: htmlOpts },
    [sHtml2]: { sessionId: sHtml2, workflow: "ui-options", title: "HTML 2", status: "open", brief: "Two", clarifications: [], revision: 1, options: htmlOpts },
    [sText]: {
      sessionId: sText, workflow: "text-revision", title: "Text only", status: "open", brief: "Three", clarifications: [], revision: 1,
      options: [
        { optionId: "a", label: "A", format: "text", content: "Alpha" },
        { optionId: "b", label: "B", format: "text", content: "Beta" },
      ],
    },
    [sDone]: {
      sessionId: sDone, workflow: "ui-options", title: "Submitted HTML", status: "submitted", brief: "Four", clarifications: [], revision: 2,
      options: htmlOpts, result: { actionId: "done-1", pick: "a", comments: {}, submittedAt: "2026-01-01T00:02:00.000Z" },
    },
  };
  const makeFetch = () => async (route) => {
    const tail = route.split("/").at(-1);
    if (tail === "history") return { ok: true, json: async () => ({ rows: Object.values(sessions).map((v) => ({ ...v, ref: v.sessionId, type: "compare", updatedAt: "v1" })) }) };
    return { ok: true, json: async () => ({ view: sessions[tail] }) };
  };

  // Nothing stored -> opens with Pickr on; toggling off stores "off" and opens next session off.
  const dom1 = new JSDOM(PAGE_SHELL, { url: `http://localhost/#${sHtml1};renderer=a2ui` });
  const win1 = dom1.window, doc1 = win1.document;
  const app1 = bootCompare(win1, { refreshMs: 60000, fetch: makeFetch() });
  t.after(() => { app1.close(); win1.close(); });
  await app1.ready;

  const toggle1 = doc1.getElementById("pickrToggle");
  assert.equal(win1.localStorage.getItem("walkr-compare:pickr"), null);
  assert.equal(toggle1.getAttribute("aria-pressed"), "true");

  toggle1.click();
  assert.equal(toggle1.getAttribute("aria-pressed"), "false");
  assert.equal(win1.localStorage.getItem("walkr-compare:pickr"), "off");

  doc1.querySelector(`#sessions button[data-session="${sHtml2}"]`).click();
  await waitUntil(() => doc1.getElementById("title").textContent === "HTML 2", "HTML 2 loads");
  assert.equal(toggle1.getAttribute("aria-pressed"), "false");

  // Pressing P writes "on"; an open text-only session shows the toggle on, while a submitted session hides it and leaves storage unchanged.
  doc1.dispatchEvent(new win1.KeyboardEvent("keydown", { key: "p", bubbles: true, cancelable: true }));
  assert.equal(toggle1.getAttribute("aria-pressed"), "true");
  assert.equal(win1.localStorage.getItem("walkr-compare:pickr"), "on");

  doc1.querySelector(`#sessions button[data-session="${sText}"]`).click();
  await waitUntil(() => doc1.getElementById("title").textContent === "Text only", "Text only loads");
  assert.equal(toggle1.hidden, false);
  assert.equal(toggle1.getAttribute("aria-pressed"), "true");

  doc1.querySelector(`#sessions button[data-session="${sDone}"]`).click();
  await waitUntil(() => doc1.getElementById("title").textContent === "Submitted HTML", "Submitted HTML loads");
  assert.equal(toggle1.hidden, true);
  doc1.dispatchEvent(new win1.KeyboardEvent("keydown", { key: "p", bubbles: true, cancelable: true }));
  assert.equal(win1.localStorage.getItem("walkr-compare:pickr"), "on");
});

test("a Pickr mark made in A2UI survives switching to Current and reaches the submit body unchanged", async (t) => {
  const sessionId = "20260101T000006Z-0123456789ab";
  const openView = {
    sessionId, workflow: "ui-options", title: "Renderer switch", status: "open",
    brief: "Compare two layouts.", clarifications: [], revision: 1,
    options: [
      { optionId: "a", label: "Option A", format: "html", content: '<main><div class="card">Card A</div></main>' },
      { optionId: "b", label: "Option B", format: "html", content: '<main><div class="card">Card B</div></main>' },
    ],
  };
  let current = openView;
  let updatedAt = "v1";
  const submits = [];
  const dom = new JSDOM(PAGE_SHELL, { url: `http://localhost/#${sessionId};renderer=a2ui` });
  const win = dom.window, doc = win.document;
  const app = bootCompare(win, {
    refreshMs: 60000,
    fetch: async (route, options = {}) => {
      const tail = route.split("/").at(-1);
      if (options.method === "POST" && tail === "submit") {
        const body = JSON.parse(options.body);
        submits.push(body);
        const pickr = body.pickr ?? [];
        current = {
          ...openView, status: "submitted", revision: 2,
          result: { actionId: body.actionId, pick: body.pick, comments: body.comments ?? {}, ...(pickr.length ? { pickr } : {}), submittedAt: "2026-01-01T00:01:00.000Z" },
        };
        updatedAt = "v2";
        return { ok: true, json: async () => ({ view: current, result: { outcome: "submitted", result: current.result } }) };
      }
      const row = { ...current, ref: sessionId, type: "compare", updatedAt };
      return { ok: true, json: async () => (tail === "history" ? { rows: [row] } : { view: current }) };
    },
  });
  t.after(() => { app.close(); win.close(); });
  await app.ready;

  const frameA = doc.querySelector("#aStage #a-body-a iframe");
  const fdoc = frameA.contentDocument;
  const fwin = frameA.contentWindow;
  fdoc.open();
  fdoc.write('<!doctype html><body><main><div class="card">Card A</div></main></body>');
  fdoc.close();
  frameA.dispatchEvent(new win.Event("load"));

  const card = fdoc.querySelector(".card");
  card.dispatchEvent(new fwin.MouseEvent("mousemove", { bubbles: true, clientX: 10, clientY: 10 }));
  card.dispatchEvent(new fwin.MouseEvent("click", { bubbles: true, cancelable: true }));
  const popText = doc.getElementById("pickrPopText");
  popText.value = "Keep after switch";
  popText.dispatchEvent(new win.Event("input"));
  doc.getElementById("pickrPopSave").click();

  const rendererSel = doc.getElementById("renderer");
  rendererSel.value = "current";
  rendererSel.dispatchEvent(new win.Event("change"));

  doc.querySelector('#stage [data-pick="a"]').click();
  doc.querySelector('#decision [data-a2ui-id="submit"]').click();
  await waitUntil(() => submits.length === 1 && doc.getElementById("pickrToggle").hidden, "submit settles after switch");

  assert.deepEqual(submits[0].pickr, [{
    optionId: "a",
    component: "div.card",
    path: "body > main > div.card",
    comment: "Keep after switch",
    text: "Card A",
  }]);
});

test("a frame showing a foreign document refuses Pickr attachment and saves no mark", async (t) => {
  const sessionId = "20260101T000007Z-0123456789ab";
  for (const renderer of ["a2ui", "current"]) {
    const openView = {
      sessionId, workflow: "ui-options", title: "Foreign frame", status: "open",
      brief: "Compare two layouts.", clarifications: [], revision: 1,
      options: [
        { optionId: "a", label: "Option A", format: "html", content: '<main><div class="card">Card A</div></main>' },
        { optionId: "b", label: "Option B", format: "html", content: '<main><div class="foreign">Card B</div></main>' },
      ],
    };
    let current = openView;
    let updatedAt = "v1";
    const submits = [];
    const dom = new JSDOM(PAGE_SHELL, { url: `http://localhost/#${sessionId};renderer=${renderer}` });
    const win = dom.window, doc = win.document;
    const app = bootCompare(win, {
      refreshMs: 60000,
      fetch: async (route, options = {}) => {
        const tail = route.split("/").at(-1);
        if (options.method === "POST" && tail === "submit") {
          const body = JSON.parse(options.body);
          submits.push(body);
          const pickr = body.pickr ?? [];
          current = {
            ...openView, status: "submitted", revision: 2,
            result: { actionId: body.actionId, pick: body.pick, comments: body.comments ?? {}, ...(pickr.length ? { pickr } : {}), submittedAt: "2026-01-01T00:01:00.000Z" },
          };
          updatedAt = "v2";
          return { ok: true, json: async () => ({ view: current, result: { outcome: "submitted", result: current.result } }) };
        }
        const row = { ...current, ref: sessionId, type: "compare", updatedAt };
        return { ok: true, json: async () => (tail === "history" ? { rows: [row] } : { view: current }) };
      },
    });
    t.after(() => { app.close(); win.close(); });
    await app.ready;

    const stageSel = renderer === "a2ui" ? "#aStage" : "#stage";
    const bodySel = renderer === "a2ui" ? "#a-body-a" : "#cmp-body-a";
    const frameA = doc.querySelector(`${stageSel} ${bodySel} iframe`);
    const loadDoc = (src, html) => {
      if (src !== null) frameA.src = src;
      const d = frameA.contentDocument;
      d.open();
      d.write(html);
      d.close();
      frameA.dispatchEvent(new win.Event("load"));
      return { fdoc: frameA.contentDocument, fwin: frameA.contentWindow };
    };

    // Save one legitimate mark on option A first.
    let loaded = loadDoc(null, '<!doctype html><body><main><div class="card">Card A</div></main></body>');
    const cardA = loaded.fdoc.querySelector(".card");
    cardA.dispatchEvent(new loaded.fwin.MouseEvent("mousemove", { bubbles: true, clientX: 10, clientY: 10 }));
    cardA.dispatchEvent(new loaded.fwin.MouseEvent("click", { bubbles: true, cancelable: true }));
    const popText = doc.getElementById("pickrPopText");
    popText.value = "Keep card A";
    popText.dispatchEvent(new win.Event("input"));
    doc.getElementById("pickrPopSave").click();

    // Navigate frame A to option B: Pickr must not attach, must show notice, and must save nothing.
    loaded = loadDoc(`${FRAME_BASE}/${sessionId}/b`, '<!doctype html><body><main><div class="foreign">Card B</div></main></body>');
    const notice = doc.querySelector(`${stageSel} [data-pickr-unreadable="a"]`);
    assert.equal(notice.hidden, false, renderer);
    assert.equal(loaded.fdoc.querySelector(`[${PICKR_OVERLAY_ATTR}]`), null, renderer);
    const foreign = loaded.fdoc.querySelector(".foreign");
    foreign.dispatchEvent(new loaded.fwin.MouseEvent("mousemove", { bubbles: true, clientX: 10, clientY: 10 }));
    foreign.dispatchEvent(new loaded.fwin.MouseEvent("click", { bubbles: true, cancelable: true }));
    loaded.fdoc.dispatchEvent(new loaded.fwin.KeyboardEvent("keydown", { key: "c", bubbles: true, cancelable: true }));
    assert.equal(doc.getElementById("pickrPop").hidden, true, renderer);

    // Return frame A to its own option URL: notice clears and Pickr attaches again.
    loaded = loadDoc(`${FRAME_BASE}/${sessionId}/a`, '<!doctype html><body><main><div class="card">Card A</div></main></body>');
    assert.equal(notice.hidden, true, renderer);

    // Change the document URL without a load event while the dialog is open: save must refuse and keep the original mark.
    const cardAgain = loaded.fdoc.querySelector(".card");
    cardAgain.dispatchEvent(new loaded.fwin.MouseEvent("mousemove", { bubbles: true, clientX: 10, clientY: 10 }));
    cardAgain.dispatchEvent(new loaded.fwin.MouseEvent("click", { bubbles: true, cancelable: true }));
    popText.value = "Changed on foreign";
    popText.dispatchEvent(new win.Event("input"));
    loaded.fwin.history.replaceState(null, "", `${FRAME_BASE}/${sessionId}/b`);
    doc.getElementById("pickrPopSave").click();
    assert.equal(notice.hidden, false, renderer);

    doc.querySelector(renderer === "a2ui" ? `${stageSel} [data-a2ui-id="pick"]` : `${stageSel} [data-pick="a"]`).click();
    doc.querySelector('#decision [data-a2ui-id="submit"]').click();
    await waitUntil(() => submits.length === 1 && doc.getElementById("pickrToggle").hidden, `${renderer} submit settles`);

    assert.deepEqual(submits[0].pickr, [{
      optionId: "a",
      component: "div.card",
      path: "body > main > div.card",
      comment: "Keep card A",
      text: "Card A",
    }], renderer);
  }
});

test("in the page, a Pickr mark on a Markdown block reaches the submit body and shows read-only on the same block", async (t) => {
  const sessionId = "20260101T000005Z-0123456789ab";
  const markdown = "# Plan\n\nDeploy in two steps.\n\n- Build image\n- Run smoke test";
  const plainText = "First paragraph.\n\nSecond paragraph.";
  for (const renderer of ["current", "a2ui"]) {
    const openView = {
      sessionId, workflow: "text-revision", title: "Release notes", status: "open",
      brief: "Compare notes.", clarifications: [], revision: 1,
      options: [
        { optionId: "a", label: "Markdown", format: "markdown", content: markdown },
        { optionId: "b", label: "Plain text", format: "text", content: plainText },
      ],
    };
    let current = openView;
    let updatedAt = "v1";
    const submits = [];
    const dom = new JSDOM(PAGE_SHELL, { url: `http://localhost/#${sessionId};renderer=${renderer}` });
    const win = dom.window, doc = win.document;
    const app = bootCompare(win, {
      refreshMs: 60000,
      fetch: async (route, options = {}) => {
        const tail = route.split("/").at(-1);
        if (options.method === "POST" && tail === "submit") {
          const body = JSON.parse(options.body);
          submits.push(body);
          const pickr = body.pickr ?? [];
          current = {
            ...openView, status: "submitted", revision: 2,
            result: { actionId: body.actionId, pick: body.pick, comments: body.comments ?? {}, ...(pickr.length ? { pickr } : {}), submittedAt: "2026-01-01T00:01:00.000Z" },
          };
          updatedAt = "v2";
          return { ok: true, json: async () => ({ view: current, result: { outcome: "submitted", result: current.result } }) };
        }
        const row = { ...current, ref: sessionId, type: "compare", updatedAt };
        return { ok: true, json: async () => (tail === "history" ? { rows: [row] } : { view: current }) };
      },
    });
    t.after(() => { app.close(); win.close(); });
    await app.ready;

    const stageSel = renderer === "a2ui" ? "#aStage" : "#stage";
    const bodySel = renderer === "a2ui" ? "#a-body-a" : "#cmp-body-a";
    const toggle = doc.getElementById("pickrToggle");
    assert.equal(toggle.hidden, false, renderer);
    assert.equal(toggle.getAttribute("aria-pressed"), "true", renderer);

    const listItems = doc.querySelectorAll(`${stageSel} ${bodySel} li`);
    const secondItem = listItems[1];
    secondItem.dispatchEvent(new win.MouseEvent("mousemove", { bubbles: true, clientX: 10, clientY: 10 }));
    secondItem.dispatchEvent(new win.MouseEvent("click", { bubbles: true, cancelable: true }));
    const popText = doc.getElementById("pickrPopText");
    popText.value = "Keep this step";
    popText.dispatchEvent(new win.Event("input"));
    doc.getElementById("pickrPopSave").click();

    doc.querySelector(renderer === "a2ui" ? `${stageSel} [data-a2ui-id="pick"]` : `${stageSel} [data-pick="a"]`).click();
    doc.querySelector('#decision [data-a2ui-id="submit"]').click();
    await waitUntil(() => submits.length === 1 && doc.getElementById("pickrToggle").hidden, `${renderer} submit settles`);

    assert.deepEqual(submits[0].pickr, [{
      optionId: "a",
      component: "li",
      path: "option > section > ul > li[2]",
      comment: "Keep this step",
      text: "- Run smoke test",
    }], renderer);
    const savedRows = doc.querySelectorAll(`${stageSel} [data-pickr-list="a"] [data-pickr-row]`);
    assert.equal(savedRows.length, 1, renderer);
    assert.equal(savedRows[0].querySelector(".cmp-pickr-x"), null, renderer);
    const optionRoot = doc.querySelector(`${stageSel} ${bodySel} [data-component="option"]`);
    const resolved = findByPath(optionRoot, submits[0].pickr[0].path, safeDom(win));
    assert.equal(resolved, doc.querySelectorAll(`${stageSel} ${bodySel} li`)[1], renderer);
    const overlay = doc.querySelector(`${stageSel} ${bodySel} [${PICKR_OVERLAY_ATTR}]`);
    assert.equal(overlay.querySelectorAll("[data-pickr-mark]").length, 1, renderer);
  }
});

test("a Pickr mark on a Markdown block survives a renderer switch and pending-submit reload, then shows read-only on the same block", async (t) => {
  const sessionId = "20260101T000008Z-0123456789ab";
  const markdown = "# Plan\n\n- Build image\n  - Tag release\n- Run smoke test";
  const openView = {
    sessionId, workflow: "text-revision", title: "Release plan", status: "open",
    brief: "Compare plans.", clarifications: [], revision: 1,
    options: [
      { optionId: "a", label: "Markdown", format: "markdown", content: markdown },
      { optionId: "b", label: "Plain", format: "text", content: "Ship directly." },
    ],
  };

  let failSubmit = true;
  let current = openView;
  let updatedAt = "v1";
  const submits = [];
  const makeFetch = () => async (route, options = {}) => {
    const tail = route.split("/").at(-1);
    if (options.method === "POST" && tail === "submit") {
      if (failSubmit) throw new Error("offline");
      const body = JSON.parse(options.body);
      submits.push(body);
      const pickr = body.pickr ?? [];
      current = {
        ...openView, status: "submitted", revision: 2,
        result: { actionId: body.actionId, pick: body.pick, comments: body.comments ?? {}, ...(pickr.length ? { pickr } : {}), submittedAt: "2026-01-01T00:01:00.000Z" },
      };
      updatedAt = "v2";
      return { ok: true, json: async () => ({ view: current, result: { outcome: "submitted", result: current.result } }) };
    }
    const row = { ...current, ref: sessionId, type: "compare", updatedAt };
    return { ok: true, json: async () => (tail === "history" ? { rows: [row] } : { view: current }) };
  };

  const dom1 = new JSDOM(PAGE_SHELL, { url: `http://localhost/#${sessionId};renderer=current` });
  const win1 = dom1.window, doc1 = win1.document;
  const app1 = bootCompare(win1, { refreshMs: 60000, fetch: makeFetch() });
  t.after(() => { app1.close(); win1.close(); });
  await app1.ready;

  // Mark a nested Markdown list item in Current, then switch to A2UI.
  const nestedItem1 = doc1.querySelector("#stage #cmp-body-a li ul li");
  nestedItem1.dispatchEvent(new win1.MouseEvent("mousemove", { bubbles: true, clientX: 10, clientY: 10 }));
  nestedItem1.dispatchEvent(new win1.MouseEvent("click", { bubbles: true, cancelable: true }));
  const popText1 = doc1.getElementById("pickrPopText");
  popText1.value = "Keep tag step";
  popText1.dispatchEvent(new win1.Event("input"));
  doc1.getElementById("pickrPopSave").click();

  const rendererSel = doc1.getElementById("renderer");
  rendererSel.value = "a2ui";
  rendererSel.dispatchEvent(new win1.Event("change"));

  const switchedRow = doc1.querySelector('#aStage [data-pickr-list="a"] [data-pickr-row]');
  assert.ok(switchedRow);
  const switchedPath = switchedRow.querySelector(".cmp-pickr-path").textContent;
  const rootAfterSwitch = doc1.querySelector('#aStage #a-body-a [data-component="option"]');
  const nestedItemA2 = doc1.querySelector("#aStage #a-body-a li ul li");
  assert.equal(findByPath(rootAfterSwitch, switchedPath, safeDom(win1)), nestedItemA2);

  // Trigger an unresolved submit so the draft mark persists in walkr-compare:pending.
  doc1.querySelector('#aStage [data-a2ui-id="pick"]').click();
  doc1.querySelector('#decision [data-a2ui-id="submit"]').click();
  await waitUntil(() => Boolean(win1.localStorage.getItem("walkr-compare:pending")) && !doc1.getElementById("resolve").hidden && !doc1.getElementById("resolve").disabled, "pending submit recorded");
  const pendingPayload = win1.localStorage.getItem("walkr-compare:pending");
  const pendingPath = JSON.parse(pendingPayload).body.pickr[0].path;

  // Load a fresh page with the pending submit, verify resolution before retry, then retry and verify read-only display.
  failSubmit = false;
  const dom2 = new JSDOM(PAGE_SHELL, { url: `http://localhost/#${sessionId};renderer=a2ui` });
  const win2 = dom2.window, doc2 = win2.document;
  win2.localStorage.setItem("walkr-compare:pending", pendingPayload);
  const app2 = bootCompare(win2, { refreshMs: 60000, fetch: makeFetch() });
  t.after(() => { app2.close(); win2.close(); });
  await app2.ready;

  const rootReloaded = doc2.querySelector('#aStage #a-body-a [data-component="option"]');
  const nestedReloaded = doc2.querySelector("#aStage #a-body-a li ul li");
  assert.equal(findByPath(rootReloaded, pendingPath, safeDom(win2)), nestedReloaded);
  assert.equal(doc2.querySelectorAll(`#aStage #a-body-a [${PICKR_OVERLAY_ATTR}] [data-pickr-mark]`).length, 1);

  doc2.getElementById("resolve").click();
  await waitUntil(() => submits.length === 1 && doc2.getElementById("pickrToggle").hidden, "retried submit settles");

  assert.deepEqual(submits[0].pickr, [{
    optionId: "a",
    component: "li",
    path: switchedPath,
    comment: "Keep tag step",
    text: "- Tag release",
  }]);
  const rootSubmitted = doc2.querySelector('#aStage #a-body-a [data-component="option"]');
  const nestedSubmitted = doc2.querySelector("#aStage #a-body-a li ul li");
  assert.equal(findByPath(rootSubmitted, submits[0].pickr[0].path, safeDom(win2)), nestedSubmitted);
  const savedRow = doc2.querySelector('#aStage [data-pickr-list="a"] [data-pickr-row]');
  assert.ok(savedRow);
  assert.equal(savedRow.querySelector(".cmp-pickr-x"), null);
  assert.equal(doc2.querySelectorAll(`#aStage #a-body-a [${PICKR_OVERLAY_ATTR}] [data-pickr-mark]`).length, 1);
});

test("drawn text and Markdown options equal the exact source including leading, inner, and trailing blank lines and white space", async (t) => {
  const sessionId = "20260101T000009Z-0123456789ab";
  const textContent = "\nAlpha line\n \t\nBeta line\n\n   \n";
  const markdownContent = "\n \t\n# Heading\n\n- Parent\n  - Child\n\n---\n\n| A | B |\n| - | - |\n| 1 | 2 |\n\n```js\nconst x = 1;\n```\n\n";
  const sourceContent = "Alpha line\nOld line\n";
  for (const renderer of ["current", "a2ui"]) {
    const view = {
      sessionId, workflow: "text-revision", title: "Exact text", status: "open",
      brief: "Preserve white space.", clarifications: [], revision: 1,
      source: { label: "Original", format: "text", content: sourceContent },
      options: [
        { optionId: "a", label: "Text", format: "text", content: textContent },
        { optionId: "b", label: "Markdown", format: "markdown", content: markdownContent },
      ],
    };
    const dom = new JSDOM(PAGE_SHELL, { url: `http://localhost/#${sessionId};renderer=${renderer}` });
    const win = dom.window, doc = win.document;
    const app = bootCompare(win, {
      refreshMs: 60000,
      fetch: async (route) => {
        const tail = route.split("/").at(-1);
        const row = { ...view, ref: sessionId, type: "compare", updatedAt: "v1" };
        return { ok: true, json: async () => (tail === "history" ? { rows: [row] } : { view }) };
      },
    });
    t.after(() => { app.close(); win.close(); });
    await app.ready;

    const stageSel = renderer === "a2ui" ? "#aStage" : "#stage";
    const textRoot = doc.querySelector(`${stageSel} ${renderer === "a2ui" ? "#a-body-a" : "#cmp-body-a"} [data-component="option"]`);
    const mdRoot = doc.querySelector(`${stageSel} ${renderer === "a2ui" ? "#a-body-b" : "#cmp-body-b"} [data-component="option"]`);
    assert.equal(textRoot.textContent, textContent, `${renderer} text`);
    assert.equal(mdRoot.textContent, markdownContent, `${renderer} markdown`);
  }

  // Beyond the 2,000-block limit, the drawn text still equals the full source including trailing blank lines.
  const dom = new JSDOM("<main></main>");
  t.after(() => dom.window.close());
  const doc = dom.window.document;
  const root = doc.querySelector("main");
  const cappedSource = `\n${Array.from({ length: 2002 }, (_, i) => `Block ${i + 1}`).join("\n \t\n")}\n\n`;
  renderTextBlocks(doc, root, cappedSource);
  assert.equal(root.textContent, cappedSource);
});

test("large runs of thematic breaks and long fence-like lines preserve exact source without creating hr mark targets", (t) => {
  const dom = new JSDOM("<main></main>");
  t.after(() => dom.window.close());
  const doc = dom.window.document;
  const root = doc.querySelector("main");

  const onlyBreaks = "---\n".repeat(20000);
  renderTextBlocks(doc, root, onlyBreaks);
  assert.equal(root.textContent, onlyBreaks);
  assert.equal(root.querySelector('hr, [data-component="hr"]'), null);

  const mixedBreaks = `Intro\n\n${"---\n\n".repeat(10000)}Outro`;
  renderTextBlocks(doc, root, mixedBreaks);
  assert.equal(root.textContent, mixedBreaks);
  assert.equal(root.querySelector('hr, [data-component="hr"]'), null);

  const longFenceLike = `${"`".repeat(500000)}\u2028`;
  renderTextBlocks(doc, root, longFenceLike);
  assert.equal(root.textContent, longFenceLike);
});
