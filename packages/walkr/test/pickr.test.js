import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs/promises";
import path from "node:path";
import { JSDOM } from "jsdom";
import { CompareStore } from "../src/compare-store.js";
import {
  PICKR_OVERLAY_ATTR, applyPickrKey, chainFromElement, createWheelStepper,
  hoverSelection, partName, partPathString, safeDom, stepSelection,
} from "../src/pickr.js";
import { tmpRoot } from "./tmp-root.js";

async function makeStore(t) {
  const dir = await fs.mkdtemp(path.join(tmpRoot, "walkr-pickr-"));
  t.after(() => fs.rm(dir, { recursive: true, force: true }));
  return new CompareStore({ root: path.join(dir, "compare") });
}

test("store saves valid pickr marks with derived meaning and refuses invalid marks", async (t) => {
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

  const baseMark = { optionId: "a", component: "div.card", path: "body > main > div.card[2]", rating: 4, comment: "Keep badge.", text: "Pro $19" };

  // Bad rating, unknown option, 51 marks, over-long comment, client meaning and a second mark of one part are refused.
  for (const rating of [0, 5, 2.5, "3", null]) {
    await assert.rejects(
      store.submit(htmlSession.sessionId, { actionId: `bad-rating-${rating}`, pick: "a", pickr: [{ ...baseMark, rating }] }),
      { code: "INVALID_REQUEST" },
    );
  }
  await assert.rejects(
    store.submit(htmlSession.sessionId, { actionId: "bad-option", pick: "a", pickr: [{ ...baseMark, optionId: "z" }] }),
    { code: "INVALID_REQUEST" },
  );
  await assert.rejects(
    store.submit(textSession.sessionId, { actionId: "bad-non-html", pick: "short", pickr: [{ ...baseMark, optionId: "short" }] }),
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
    store.submit(htmlSession.sessionId, { actionId: "same-part", pick: "a", pickr: [baseMark, { ...baseMark, rating: 1 }] }),
    { code: "INVALID_REQUEST" },
  );

  // Valid marks save with store-derived meanings for 1..4 stars.
  const saved = await store.submit(htmlSession.sessionId, {
    actionId: "valid-pickr",
    pick: "a",
    pickr: [
      { optionId: "a", component: "footer", path: "body > footer", rating: 1 },
      { optionId: "a", component: "div.toggle", path: "body > div.toggle", rating: 2, comment: "Move closer." },
      { optionId: "b", component: "table", path: "body > table", rating: 3 },
      baseMark,
    ],
  });
  assert.deepEqual(saved.view.result.pickr.map((item) => [item.rating, item.meaning]), [
    [1, "do-not-use"],
    [2, "redeeming"],
    [3, "like-needs-work"],
    [4, "use"],
  ]);
  assert.equal(saved.view.result.pickr[3].comment, "Keep badge.");
  assert.equal(saved.view.result.pickr[3].text, "Pro $19");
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

test("pickr rating key sets the stars of the part under the reticle", () => {
  const dom = new JSDOM("<!doctype html><body><div class='card'>Pro</div></body>");
  const doc = dom.window.document;
  const card = doc.querySelector(".card");

  const ratings = new Map();
  let dialogOpenedFor = null;
  const dispatch = (key) => applyPickrKey(key, {
    current: card,
    existingComment: "",
    onSetRating: (el, rating) => ratings.set(el, rating),
    onRemove: (el) => ratings.delete(el),
    onOpenDialog: (el) => { dialogOpenedFor = el; },
  });

  const r4 = dispatch("4");
  assert.equal(r4.handled, true);
  assert.equal(ratings.get(card), 4);
  assert.equal(dialogOpenedFor, null);

  // Key 2 with no comment sets 2 stars and opens the dialog.
  const r2 = dispatch("2");
  assert.equal(r2.handled, true);
  assert.equal(ratings.get(card), 2);
  assert.equal(dialogOpenedFor, card);

  // Key 0 removes the mark.
  const r0 = dispatch("0");
  assert.equal(r0.handled, true);
  assert.equal(ratings.has(card), false);
  dom.window.close();
});
