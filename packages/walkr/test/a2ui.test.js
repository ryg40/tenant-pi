// The A2UI module of Walkr pages (src/a2ui.js): the check, the boundaries of the renderer, and the ChoicePicker.
import test from "node:test";
import assert from "node:assert/strict";
import { JSDOM } from "jsdom";
import {
  A2UI_BASIC_CATALOG,
  A2UI_CHAT_ROLE,
  A2UI_COMPOSER,
  A2UI_DISPLAY,
  A2UI_DRAFT_KEY,
  A2UI_DRAW,
  A2UI_EXPANDED,
  A2UI_FIT_OVERVIEW,
  A2UI_HIDE_LABEL,
  A2UI_LIMITS,
  A2UI_OPTION_DETAILS,
  A2UI_PICKR,
  A2UI_READ_ONLY,
  A2UI_TILE_WIDTH,
  TILE_WIDTHS,
  checkA2uiMessages,
  createA2uiHost,
} from "../src/a2ui.js";
import { TILE_WIDTHS as STORE_TILE_WIDTHS } from "../src/feedback-store.js";

const create = (components, extra = {}, surfaceId = "main") => ({ version: "1.0", createSurface: { surfaceId, catalogId: A2UI_BASIC_CATALOG, components, ...extra } });
const refused = (messages, name) => assert.equal(checkA2uiMessages(messages).ok, false, name);

function page(t, options) {
  const dom = new JSDOM("<!doctype html><body></body>");
  t.after(() => dom.window.close());
  const host = createA2uiHost(dom.window.document, options);
  dom.window.document.body.append(host.element);
  return { window: dom.window, doc: dom.window.document, host };
}

test("the check refuses a wrong version, an unknown component, a surface over the limits, a javascript: URL and a __proto__ key", () => {
  const text = { id: "root", component: "Text", text: "Hello" };
  assert.equal(checkA2uiMessages([create([text])]).ok, true);
  refused([{ ...create([text]), version: "0.9" }], "a wrong version");
  refused([create([{ id: "root", component: "Chart" }])], "an unknown component");
  // A component name that is an object with a "toString" key is refused, not thrown.
  refused([create([{ id: "root", component: { toString: 1 } }])], "a component name that is an object");
  const many = Array.from({ length: A2UI_LIMITS.components }, (_, index) => ({ id: `t${index}`, component: "Divider" }));
  const column = (items) => create([{ id: "root", component: "Column", children: items.map((item) => item.id) }, ...items]);
  assert.equal(checkA2uiMessages([column(many.slice(1))]).ok, true, "a surface at the component limit");
  refused([column(many)], "a surface over the component limit");
  // Shared references that expand past the instance budget: 1 + 10 + 100 + 1000 + 10000 drawn components.
  const levels = Array.from({ length: 4 }, (_, level) => ({ id: `l${level}`, component: "Column", children: Array(10).fill(`l${level + 1}`) }));
  refused([create([{ ...levels[0], id: "root" }, ...levels.slice(1), { id: "l4", component: "Divider" }])], "a tree past the instance budget");
  refused([create([{ id: "root", component: "Image", url: "javascript:alert(1)" }])], "a javascript: URL");
  const proto = JSON.parse('{"version":"1.0","createSurface":{"surfaceId":"main","components":[{"id":"root","component":"Text","text":"x"}],"dataModel":{"__proto__":{"polluted":true}}}}');
  refused([proto], "a __proto__ key");
  refused([create([text], { dataModel: {} }), { version: "1.0", updateDataModel: { surfaceId: "main", path: "/constructor/prototype", value: 1 } }], "a constructor step");
  assert.equal({}.polluted, undefined);
});

test("remote paths refuse prototype steps but can shadow and remove Object.prototype names in the data model", (t) => {
  const { doc, host } = page(t);
  const update = (path, value) => host.apply([{ version: "1.0", updateDataModel: { surfaceId: "main", path, value } }]);
  const before = Object.getOwnPropertyDescriptors(Object.prototype);
  assert.equal(host.apply([create([{ id: "root", component: "Text", text: { "@path": "" } }])]).ok, true);
  const model = () => JSON.parse(doc.querySelector(".a2-text").textContent);
  for (const name of ["__proto__", "constructor", "prototype"]) {
    assert.equal(update(`/form/${name}/item`, true).ok, false);
    assert.deepEqual(model(), {});
  }
  assert.equal(update("/toString/hasOwnProperty", "local").ok, true);
  assert.deepEqual(model(), { toString: { hasOwnProperty: "local" } });
  assert.deepEqual(Object.getOwnPropertyDescriptors(Object.prototype), before);
  assert.equal(update("/toString/hasOwnProperty").ok, true);
  assert.deepEqual(model(), { toString: {} });
  assert.deepEqual(Object.getOwnPropertyDescriptors(Object.prototype), before);
});

test("the renderer stops a tree past the instance budget, and a refused surface does not stop the next one", (t) => {
  const { doc, host } = page(t);
  // Nested templates pass the check (3 components) and would draw 200 * 200 leaves without the budget of the pass.
  const big = create([
    { id: "root", component: "List", children: { componentId: "row", path: "/items" } },
    { id: "row", component: "Row", children: { componentId: "leaf", path: "/items" } },
    { id: "leaf", component: "Text", text: "x" },
  ], { dataModel: { items: Array(200).fill(0) } }, "big");
  const broken = create([{ id: "top", component: "Text", text: "No root" }], {}, "broken");
  const good = create([{ id: "root", component: "Text", text: { "@path": "/name" } }], { dataModel: { name: "Still drawn" } }, "good");
  const result = host.apply([big, broken, good]);
  assert.equal(result.ok, false);
  assert.equal(result.errors.length, 1, "only the broken surface is refused");
  const surface = (id) => doc.querySelector(`[data-a2ui-surface="${id}"]`);
  assert.ok(surface("big").querySelectorAll('[data-a2ui-id="leaf"]').length < A2UI_DRAW.instances, "the draw stops inside the budget");
  assert.equal(surface("broken").querySelector('[role="alert"]').hidden, false, "the broken surface shows its error line");
  assert.equal(surface("good").textContent, "Still drawn");
  // The host goes on after the refusal: a later update of the good surface draws.
  assert.deepEqual(host.apply([{ version: "1.0", updateDataModel: { surfaceId: "good", path: "/name", value: "Updated" } }]), { ok: true, errors: [] });
  assert.equal(surface("good").textContent, "Updated");
});

test("one arrow key moves the pick of a one-choice picker, and the filter hides an option without losing the pick", (t) => {
  const changes = [];
  const { window, doc, host } = page(t, { onChange: (change) => changes.push(change) });
  const options = [{ label: "Queue only", value: "a" }, { label: "Queue and alarm", value: "b" }, { label: "No queue", value: "c" }];
  const picker = {
    id: "root", component: "ChoicePicker", variant: "mutuallyExclusive", filterable: true, options, value: { "@path": "/pick" },
    "@metadata": { extensions: { [A2UI_OPTION_DETAILS]: [{ value: "b", description: "Two new resources", recommended: true }] } },
  };
  assert.deepEqual(host.apply([create([picker], { dataModel: { pick: ["a"] } })]), { ok: true, errors: [] });
  const radios = [...doc.querySelectorAll('input[type="radio"]')];
  assert.deepEqual(radios.map((radio) => radio.checked), [true, false, false]);
  radios[0].focus();
  radios[0].dispatchEvent(new window.KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
  assert.deepEqual(radios.map((radio) => radio.checked), [false, true, false]);
  assert.equal(doc.activeElement, radios[1]);
  assert.deepEqual(changes, [{ surfaceId: "main", path: "/pick", value: ["b"] }]);

  const filter = doc.querySelector('input[type="search"]');
  // An option shows while no element around its radio is hidden.
  const search = (text) => { filter.value = text; filter.dispatchEvent(new window.Event("input")); return radios.map((radio) => !radio.closest("[hidden]")); };
  assert.deepEqual(search("two resources"), [false, true, false], "the filter reads the description too");
  assert.deepEqual(search("no queue"), [false, false, true]);
  assert.equal(radios[1].checked, true, "the hidden option keeps its pick");
  assert.equal(changes.length, 1, "the filter writes nothing");
  search("nothing like this");
  assert.equal(doc.querySelector('[role="status"]').hidden, false, "a filter with no match says so");
});

test("a control of a replaced or deleted surface does nothing", (t) => {
  const actions = [], changes = [];
  const { window, doc, host } = page(t, { onAction: (message) => actions.push(message), onChange: (change) => changes.push(change) });
  const form = create([
    { id: "root", component: "Column", children: ["note", "send"] },
    { id: "note", component: "TextField", label: "Note", value: { "@path": "/note" } },
    { id: "send", component: "Button", child: "sendLabel", action: { event: { name: "submit", context: { note: { "@path": "/note" } } } } },
    { id: "sendLabel", component: "Text", text: "Submit" },
  ], { dataModel: { note: "" } });
  const controls = () => ({ field: doc.querySelector('[data-a2ui-id="note"] input'), button: doc.querySelector('button[data-a2ui-id="send"]') });
  const use = ({ field, button }) => {
    field.value = "typed";
    field.dispatchEvent(new window.Event("input"));
    button.click();
  };
  assert.equal(host.apply([form]).ok, true);
  const first = controls();
  use(first);
  assert.equal(actions.length, 1, "the controls of the current draw act");
  assert.equal(changes.length, 1);
  assert.equal(host.apply([form]).ok, true, "the same surface ID again replaces the surface");
  const second = controls();
  use(first);
  assert.deepEqual([actions.length, changes.length], [1, 1], "the controls of the replaced draw do nothing");
  assert.equal(host.apply([{ version: "1.0", deleteSurface: { surfaceId: "main" } }]).ok, true);
  use(second);
  assert.deepEqual([actions.length, changes.length], [1, 1], "the controls of a deleted surface do nothing");
});

test("repeated fields with failed checks stay inside the draw budget and do not throw", (t) => {
  const actions = [];
  const { window, doc, host } = page(t, { onAction: (message) => actions.push(message) });
  const items = Array(A2UI_DRAW.items).fill({});
  // Each field fails its check: without a charge, the messages would draw 200 times 2000 characters.
  const messages = create([
    { id: "root", component: "List", children: { componentId: "field", path: "/items" } },
    { id: "field", component: "TextField", label: "Name", value: { "@path": "name" },
      "@checks": [{ condition: { "@call": "required", args: { value: { "@path": "name" } } }, message: "m".repeat(2000) }] },
  ], { dataModel: { items } }, "messages");
  // Each rule passes when it is evaluated to its end, but no budget can finish it: `not` around more condition steps
  // than one pass has, and `or` around a formatString text longer than the text budget.
  const call = (name, args) => ({ "@call": name, args });
  const button = (id, condition) => [{ id, component: "Button", child: `${id}Label`, action: { event: { name: id } }, "@checks": [{ condition }] },
    { id: `${id}Label`, component: "Text", text: id }];
  const steps = create([
    { id: "root", component: "List", children: { componentId: "go", path: "/items" } },
    ...button("go", call("not", { value: call("and", { values: [...Array(A2UI_DRAW.steps).fill(true), false] }) })),
  ], { dataModel: { items } }, "steps");
  const either = create(button("root", call("or", { values: [call("required", { value: call("formatString", { value: "${/long}".repeat(70) }) }), true] })),
    { dataModel: { long: "x".repeat(1000) } }, "either");
  host.apply([messages, steps, either]);
  const surface = (id) => doc.querySelector(`[data-a2ui-surface="${id}"]`);
  // The message lines of the checks are the live regions of the surface.
  const shown = () => [...surface("messages").querySelectorAll("[aria-live]")].reduce((sum, line) => sum + line.textContent.length, 0);
  assert.ok(shown() <= A2UI_DRAW.text, "the check messages take characters of the budget");
  const buttons = surface("steps").querySelectorAll('button[data-a2ui-id="go"]');
  assert.ok(buttons.length > 0 && buttons.length < items.length, "the condition steps end the pass");
  const used = { not: buttons[0], or: surface("either").querySelector('button[data-a2ui-id="root"]') };
  for (const [name, node] of Object.entries(used)) {
    assert.equal(node.disabled, true, `a used-up budget fails the rule with ${name}`);
    node.disabled = false;
    node.click();
  }
  assert.equal(actions.length, 0, "a click checks again with its own budget, and a used-up budget sends nothing");
  // An input refreshes the surface in one pass, inside the same budget.
  const field = surface("messages").querySelector("input");
  field.value = "x";
  field.dispatchEvent(new window.Event("input"));
  assert.ok(shown() <= A2UI_DRAW.text);
});

test("a preview of a wrong shape is refused; a text preview draws inside its card, and a click on it selects the card", (t) => {
  const changes = [];
  const { doc, host } = page(t, { onChange: (change) => changes.push(change) });
  const options = [{ label: "Short", value: "a" }, { label: "Shorter", value: "b" }];
  const picker = (preview) => create([{
    id: "root", component: "ChoicePicker", variant: "mutuallyExclusive", options, value: { "@path": "/pick" },
    "@metadata": { extensions: { [A2UI_OPTION_DETAILS]: [{ value: "b", description: "One line", preview }] } },
  }], { dataModel: { pick: ["a"] } });
  const wrong = { "a plain text": "Deployed.", "both keys": { text: "Deployed.", frame: "/doc/1" }, "an unknown key": { html: "<p>x</p>" },
    "an empty text": { text: "" }, "a frame of another origin": { frame: "//other/doc" }, "a frame with a scheme": { frame: "javascript:alert(1)" } };
  for (const [name, preview] of Object.entries(wrong)) refused([picker(preview)], name);
  assert.deepEqual(host.apply([picker({ text: "Deployed.\nAll checks passed." })]), { ok: true, errors: [] });
  const card = doc.querySelector('[data-value="b"]');
  const preview = card.querySelector(".a2-option-preview");
  assert.equal(preview.textContent, "Deployed.\nAll checks passed.");
  assert.equal(preview.getAttribute("aria-hidden"), "true");
  preview.click();
  assert.equal(card.querySelector('input[type="radio"]').checked, true, "a click on the preview selects its card");
  assert.deepEqual(changes, [{ surfaceId: "main", path: "/pick", value: ["b"] }]);
});

test("session extensions refuse malformed values and draw only their checked content", (t) => {
  const { host, doc } = page(t);
  const ext = (key, value) => ({ "@metadata": { extensions: { [key]: value } } });
  const literal = { id: "root", component: "Text", text: "<b>word</b>" };
  const frame = { id: "root", component: "WalkrFrame", label: "Sketch", frame: `/_walkr/compare/o/${"a".repeat(64)}/20260101T000000Z-0123456789ab/fig` };
  for (const value of ["/doc/1", frame.frame + "/more", frame.frame + "?query", "//outside", frame.frame + "x".repeat(64)]) refused([create([{ ...frame, frame: value }])]);
  assert.equal(host.apply([create([frame])]).ok, true);
  assert.equal(doc.querySelector("iframe").getAttribute("sandbox"), "allow-same-origin");
  assert.equal(doc.querySelector("iframe").getAttribute("src"), frame.frame);
  for (const ranges of [null, [[-1, 2]], [[2, 1]], [[0, 2], [1, 3]], [[0, 12]], Array(201).fill([0, 1])]) refused([create([{ ...literal, ...ext("walkr_marks", ranges) }])]);
  assert.equal(host.apply([create([{ ...literal, ...ext("walkr_marks", [[3, 7]]) }])]).ok, true);
  assert.equal(doc.querySelector("mark").textContent, "word"); assert.equal(doc.querySelector("b"), null);
  const column = { id: "root", component: "Column", children: [] };
  for (const summary of [false, "", "x".repeat(257)]) refused([create([{ ...column, ...ext("walkr_fold", summary) }])]);
  const tabs = { id: "root", component: "Tabs", tabs: [{ title: "One", child: "leaf" }] };
  refused([create([{ ...tabs, ...ext("walkr_activeTab", 1) }, { ...literal, id: "leaf" }])]);
  refused([create([{ ...literal, ...ext("walkr_activeTab", { "@path": "/tab" }) }])]);
});

test("walkr_hideLabel refuses invalid uses, moves the field label to aria-label, and updates bound placeholders", (t) => {
  const { host, doc } = page(t);
  const field = (extensions, extra = {}) => ({ id: "root", component: "TextField", label: "Comment on First", variant: "longText",
    value: { "@path": "/comment" }, placeholder: { "@path": "/hint" }, ...extra, "@metadata": { extensions } });
  for (const bad of [false, "yes", 1, { "@path": "/hide" }]) refused([create([field({ [A2UI_HIDE_LABEL]: bad })])], `hideLabel ${String(bad)}`);
  refused([create([{ id: "root", component: "Text", text: "Hello", "@metadata": { extensions: { [A2UI_HIDE_LABEL]: true } } }])], "hideLabel on Text");
  for (const blank of ["", "   "]) refused([create([field({ [A2UI_HIDE_LABEL]: true }, { label: blank })])], "hideLabel blank label");
  assert.equal(checkA2uiMessages([create([field({ [A2UI_HIDE_LABEL]: true }, { label: { "@path": "/label" } })])]).ok, true);
  assert.equal(host.apply([create([field({ [A2UI_HIDE_LABEL]: true })], { dataModel: { comment: "", hint: "Comment on First (optional)" } })]).ok, true);
  assert.equal(doc.querySelector(".a2-label"), null);
  const input = doc.querySelector("textarea");
  assert.equal(input.getAttribute("aria-label"), "Comment on First");
  assert.equal(input.placeholder, "Comment on First (optional)");
  assert.equal(host.apply([{ version: "1.0", updateDataModel: { surfaceId: "main", path: "/hint", value: "No comment" } }]).ok, true);
  assert.equal(input.placeholder, "No comment");
});

test("Feedback A2UI extensions refuse wrong forms and accept valid forms", (t) => {
  const ext = (values) => ({ "@metadata": { extensions: values } });
  const col = (values) => create([{ id: "root", component: "Column", children: [], ...ext(values) }]);
  const txt = (values) => create([{ id: "root", component: "Text", text: "Hi", ...ext(values) }]);

  // walkr_chatRole: Column only, "agent" or "owner", mutually exclusive with walkr_fold and walkr_composer.
  for (const bad of ["system", "", true, 1]) refused([col({ [A2UI_CHAT_ROLE]: bad })], `chatRole ${String(bad)}`);
  refused([create([{ id: "root", component: "Row", children: [], ...ext({ [A2UI_CHAT_ROLE]: "agent" }) }])], "chatRole on Row");
  refused([col({ [A2UI_CHAT_ROLE]: "agent", [A2UI_COMPOSER]: true })], "chatRole + composer");
  refused([col({ [A2UI_CHAT_ROLE]: "owner", walkr_fold: "Fold" })], "chatRole + fold");
  for (const ok of ["agent", "owner"]) assert.equal(checkA2uiMessages([col({ [A2UI_CHAT_ROLE]: ok })]).ok, true, `chatRole ${ok}`);

  // walkr_composer: Column only, boolean true, mutually exclusive with walkr_fold.
  for (const bad of [false, "yes", 1, { "@path": "/c" }]) refused([col({ [A2UI_COMPOSER]: bad })], `composer ${String(bad)}`);
  refused([create([{ id: "root", component: "Row", children: [], ...ext({ [A2UI_COMPOSER]: true }) }])], "composer on Row");
  refused([col({ [A2UI_COMPOSER]: true, walkr_fold: "Fold" })], "composer + fold");
  assert.equal(checkA2uiMessages([col({ [A2UI_COMPOSER]: true })]).ok, true);

  // walkr_display: Text only, known display kinds.
  for (const bad of ["badge", "", true, 42]) refused([txt({ [A2UI_DISPLAY]: bad })], `display ${String(bad)}`);
  refused([col({ [A2UI_DISPLAY]: "pill" })], "display on Column");
  for (const ok of ["pill", "pill-accent", "pill-ok", "pill-warn", "code", "status"]) {
    assert.equal(checkA2uiMessages([txt({ [A2UI_DISPLAY]: ok })]).ok, true, `display ${ok}`);
  }

  // walkr_optionDetails.content: valid target ID, no cycle, not on chips picker.
  const pickerWith = (detail, extra = {}) => ({
    id: "root", component: "ChoicePicker", variant: "mutuallyExclusive", label: "Choices",
    options: [{ label: "A", value: "a" }], value: { "@path": "/pick" }, ...extra,
    ...ext({ [A2UI_OPTION_DETAILS]: [{ value: "a", ...detail }] }),
  });
  refused([create([pickerWith({ content: "missing" })])], "optionDetails.content missing target");
  refused([create([pickerWith({ content: "bad id!" })])], "optionDetails.content invalid id");
  refused([create([pickerWith({ content: "body" }, { displayStyle: "chips" }), { id: "body", component: "Text", text: "Detail" }])], "optionDetails.content on chips");
  refused([create([pickerWith({ content: "loop" }), { id: "loop", component: "Column", children: ["root"] }])], "optionDetails.content cycle");
  assert.equal(checkA2uiMessages([create([pickerWith({ content: "body" }), { id: "body", component: "Text", text: "Detail" }])]).ok, true);

  // walkr_readOnly on CheckBox and walkr_hideLabel on ChoicePicker.
  refused([create([{ id: "root", component: "CheckBox", label: "Include", value: { "@path": "/inc" }, ...ext({ [A2UI_READ_ONLY]: "yes" }) }])], "readOnly bad value on CheckBox");
  assert.equal(checkA2uiMessages([create([{ id: "root", component: "CheckBox", label: "Include", value: { "@path": "/inc" }, ...ext({ [A2UI_READ_ONLY]: { "@path": "/locked" } }) }])]).ok, true);
  refused([create([{ id: "root", component: "ChoicePicker", options: [{ label: "A", value: "a" }], value: { "@path": "/p" }, ...ext({ [A2UI_HIDE_LABEL]: true }) }])], "hideLabel ChoicePicker without label");
  refused([create([{ id: "root", component: "ChoicePicker", label: "   ", options: [{ label: "A", value: "a" }], value: { "@path": "/p" }, ...ext({ [A2UI_HIDE_LABEL]: true }) }])], "hideLabel ChoicePicker blank label");
  assert.equal(checkA2uiMessages([create([{ id: "root", component: "ChoicePicker", label: "Choices", options: [{ label: "A", value: "a" }], value: { "@path": "/p" }, ...ext({ [A2UI_HIDE_LABEL]: true }) }])]).ok, true);

  // Feedback frames keep an empty sandbox unless a checked current-round extension grants same-origin.
  const base = `/_walkr/feedback/o/${"a".repeat(64)}/20260101T000000Z-0123456789ab/item-1`;
  for (const bad of [base, `${base}/rounds/0/preview`, `${base}/rounds/1/preview/extra`, `${base}/preview?x=1`]) {
    refused([create([{ id: "root", component: "WalkrFrame", label: "Preview", frame: bad }])], `WalkrFrame ${bad}`);
  }
  const otherMode = `/_walkr/compare/o/${"a".repeat(64)}/20260101T000000Z-0123456789ab/opt-1`;
  for (const badPickr of [`${base}/rounds/2/opt-1`, `${base}/rounds/2/preview`, otherMode]) {
    refused([create([{ id: "root", component: "WalkrFrame", label: "Preview", frame: badPickr, ...ext({ [A2UI_PICKR]: true }) }])], `walkr_pickr ${badPickr}`);
  }
  refused([create([{ id: "root", component: "WalkrFrame", label: "Preview", frame: `${base}/preview`, ...ext({ [A2UI_PICKR]: false }) }])], "walkr_pickr false");
  refused([txt({ [A2UI_PICKR]: true })], "walkr_pickr on Text");
  const { host, doc } = page(t);
  for (const ok of [`${base}/preview`, `${base}/opt-1`, `${base}/rounds/2/preview`, `${base}/rounds/2/opt-1`]) {
    assert.equal(host.apply([create([{ id: "root", component: "WalkrFrame", label: "Preview", frame: ok }])]).ok, true, `WalkrFrame ${ok}`);
    assert.equal(doc.querySelector("iframe").getAttribute("sandbox"), "");
  }
  assert.equal(host.apply([create([{ id: "root", component: "WalkrFrame", label: "Preview", frame: `${base}/preview`, ...ext({ [A2UI_PICKR]: true }) }])]).ok, true);
  assert.equal(doc.querySelector("iframe").getAttribute("sandbox"), "allow-same-origin");
});

test("walkr_draftKey accepts 1 to 128 visible ASCII characters on a non-number TextField and refuses all other forms", () => {
  const field = (draftKey, extra = {}) => ({
    id: "root",
    component: "TextField",
    label: "Other answer",
    variant: "shortText",
    value: { "@path": "/other" },
    ...extra,
    "@metadata": { extensions: { [A2UI_DRAFT_KEY]: draftKey } },
  });
  for (const ok of ["a", "q-1a2b3c4d-1", "!~".repeat(64)]) {
    assert.equal(checkA2uiMessages([create([field(ok)])]).ok, true, `draftKey ${ok.length}`);
  }
  for (const bad of ["", "a".repeat(129), "has space", "line\nbreak", "café", 42, true, null, { "@path": "/key" }]) {
    refused([create([field(bad)])], `draftKey ${JSON.stringify(bad)}`);
  }
  refused([create([field("q-1", { variant: "number" })])], "draftKey on number TextField");
  refused([create([{ id: "root", component: "Text", text: "Hi", "@metadata": { extensions: { [A2UI_DRAFT_KEY]: "q-1" } } }])], "draftKey on Text");
});

test("tile extensions", (t) => {
  const ext = (values) => ({ "@metadata": { extensions: values } });
  const col = (values) => create([{ id: "root", component: "Column", children: [], ...ext(values) }]);
  const button = (values, extra = {}) => create([
    { id: "root", component: "Button", child: "label", action: { event: { name: "toggleTile", context: {} } }, ...extra, ...ext(values) },
    { id: "label", component: "Text", text: "Title", variant: "h3" },
  ]);

  // walkr_tileWidth: a Column with full, half or third; not beside walkr_fold.
  for (const ok of ["full", "half", "third"]) assert.equal(checkA2uiMessages([col({ [A2UI_TILE_WIDTH]: ok })]).ok, true, `tileWidth ${ok}`);
  refused([create([{ id: "root", component: "Text", text: "Hi", ...ext({ [A2UI_TILE_WIDTH]: "full" }) }])], "tileWidth on Text");
  refused([col({ [A2UI_TILE_WIDTH]: "wide" })], "tileWidth wide");
  refused([col({ [A2UI_TILE_WIDTH]: "half", walkr_fold: "Fold" })], "tileWidth + fold");

  // walkr_expanded: a Button with true or false; no @checks beside it.
  for (const ok of [true, false]) assert.equal(checkA2uiMessages([button({ [A2UI_EXPANDED]: ok })]).ok, true, `expanded ${ok}`);
  refused([create([{ id: "root", component: "Text", text: "Hi", ...ext({ [A2UI_EXPANDED]: true }) }])], "expanded on Text");
  refused([button({ [A2UI_EXPANDED]: "yes" })], "expanded yes");
  refused([button({ [A2UI_EXPANDED]: true }, { "@checks": [{ condition: { "@path": "/ok" }, message: "" }] })], "expanded + @checks");

  // The draw: the tile width on the Column, and an h3 that holds the button of a heading child.
  const { host, doc } = page(t);
  assert.equal(host.apply([col({ [A2UI_TILE_WIDTH]: "third" })]).ok, true);
  assert.equal(doc.querySelector('[data-a2ui-id="root"]').dataset.a2uiTileWidth, "third");
  assert.equal(host.apply([button({ [A2UI_EXPANDED]: false })]).ok, true);
  const heading = doc.querySelector('[data-a2ui-part="heading"]');
  assert.equal(heading.tagName, "H3");
  const btn = doc.querySelector('[data-a2ui-id="root"]');
  assert.equal(btn.tagName, "BUTTON", "the Button ID names the button, not the heading");
  assert.equal(btn.parentElement, heading);
  assert.equal(btn.getAttribute("aria-expanded"), "false");
  assert.equal(btn.querySelector("h1, h2, h3, h4, h5"), null, "the button holds no heading");
  assert.equal(btn.textContent, "Title");

  // One list of widths: the store and the renderer agree.
  assert.deepEqual(new Set(STORE_TILE_WIDTHS), new Set(TILE_WIDTHS));
});

test("walkr_fitOverview refuses archived rounds and non-overview paths, and grants same-origin only on current-round overviews", (t) => {
  const ext = (values) => ({ "@metadata": { extensions: values } });
  const base = `/_walkr/feedback/o/${"a".repeat(64)}/20260101T000000Z-0123456789ab/item-1`;
  const comparePath = `/_walkr/compare/o/${"a".repeat(64)}/20260101T000000Z-0123456789ab/opt-1`;

  for (const bad of [`${base}/rounds/1/opt-1`, `${base}/rounds/2/preview`, comparePath, base, `${base}/opt-1/extra`, `${base}/opt-1?x=1`, "/doc/1"]) {
    refused([create([{ id: "root", component: "WalkrFrame", label: "Overview", frame: bad, ...ext({ [A2UI_FIT_OVERVIEW]: true }) }])], `walkr_fitOverview ${bad}`);
  }
  for (const badVal of [false, "yes", 1, null]) {
    refused([create([{ id: "root", component: "WalkrFrame", label: "Overview", frame: `${base}/opt-1`, ...ext({ [A2UI_FIT_OVERVIEW]: badVal }) }])], `walkr_fitOverview ${String(badVal)}`);
  }
  refused([create([{ id: "root", component: "Text", text: "Hi", ...ext({ [A2UI_FIT_OVERVIEW]: true }) }])], "walkr_fitOverview on Text");
  for (const frame of [`${base}/rounds/1/opt-1`, comparePath]) {
    refused([create([{ id: "root", component: "WalkrFrame", label: "Both", frame, ...ext({ [A2UI_PICKR]: true, [A2UI_FIT_OVERVIEW]: true }) }])], "Pickr and fit outside a current overview");
  }

  const { host, doc } = page(t);
  for (const ok of [`${base}/opt-1`, `${base}/preview`]) {
    assert.equal(host.apply([create([{ id: "root", component: "WalkrFrame", label: "Overview", frame: ok, ...ext({ [A2UI_FIT_OVERVIEW]: true }) }])]).ok, true, `walkr_fitOverview ${ok}`);
    assert.equal(doc.querySelector("iframe").getAttribute("sandbox"), "allow-same-origin");
  }
  assert.equal(host.apply([create([{ id: "root", component: "WalkrFrame", label: "Archived", frame: `${base}/rounds/1/opt-1` }])]).ok, true);
  assert.equal(doc.querySelector("iframe").getAttribute("sandbox"), "");
});
