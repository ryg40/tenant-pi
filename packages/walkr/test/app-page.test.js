import "./no-outer-config.js"; // First: no test reads the servr config of the outer user.
import test from "./posix-only-mode.js";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import { brotliCompressSync, gunzipSync, gzipSync } from "node:zlib";
import { JSDOM } from "jsdom";
import { listen, request, useScratchDir } from "./server-fixtures.js";
import { createAppReader, inlineScriptHashes, sourceHash } from "../src/app-files.js";
import { withoutScripts } from "../src/compare-server.js";
import { tmpRoot } from "./tmp-root.js";

// The page route and the build files when the switch of the app page is on, with a fixture build; and the classic page
// when the switch is off or no build exists.

const START = "/_walkr/compare/_app/immutable/entry/start.js";
const VERSION = "/_walkr/compare/_app/version.json";
const SCRIPT = `import("${START}").then((kit) => kit.start());`;
const FALLBACK = `<!doctype html><html><head><script type="module" src="/theme.js"></script></head>
<body data-token="__TOKEN__" data-frames="__FRAMES__" data-feedback-frames="__FEEDBACK_FRAMES__">
<template id="walkr-foot"><!--walkr-foot--></template><template id="walkr-sections"><!--walkr-sections--></template>
<template id="walkr-guides"><!--walkr-guides--></template><div class="walkr-root"><!--walkr-page--><script>${SCRIPT}</script></div></body></html>`;
const CODE = Buffer.from(`export const start = () => {};\n${"// filler line of the fixture chunk\n".repeat(80)}`);

/** A scratch app source, page source and build root; `build` adds a valid build of that source and links current. */
async function fixture(t, { build = true } = {}) {
  const dir = await fs.mkdtemp(path.join(tmpRoot, "walkr-app-page-"));
  const stateDir = path.join(dir, "state");
  await fs.mkdir(stateDir, { mode: 0o700 });
  const scratch = useScratchDir(t, dir, { stateDir });
  const appDir = path.join(dir, "app"), srcDir = path.join(dir, "src"), root = path.join(dir, "build");
  await fs.mkdir(appDir);
  await fs.mkdir(srcDir);
  await fs.mkdir(root);
  await fs.writeFile(path.join(appDir, "package.json"), "{}\n");
  if (build) {
    const hash = sourceHash(appDir, srcDir);
    const folder = path.join(root, hash);
    await fs.mkdir(path.join(folder, "_app/immutable/entry"), { recursive: true });
    await fs.writeFile(path.join(folder, "build-meta.json"), JSON.stringify({ sourceHash: hash }));
    await fs.writeFile(path.join(folder, "200.html"), FALLBACK);
    await fs.writeFile(path.join(folder, START.slice("/_walkr/compare/".length)), CODE);
    await fs.writeFile(path.join(folder, `${START.slice("/_walkr/compare/".length)}.br`), brotliCompressSync(CODE));
    await fs.writeFile(path.join(folder, `${START.slice("/_walkr/compare/".length)}.gz`), gzipSync(CODE));
    await fs.writeFile(path.join(folder, "_app/version.json"), '{"version":"x"}');
    await fs.symlink(hash, path.join(root, "current"));
  }
  return { ...scratch, root: path.join(dir, "walkr", "compare"), feedbackRoot: path.join(dir, "walkr", "feedback"), reader: createAppReader({ root, appDir, srcDir }) };
}

async function serve(t, f, appPages, firstViewLimitMs) {
  const s = await listen(t, f, { HUMAN_REVIEW_COMPARE_ROOT: f.root, HUMAN_REVIEW_FEEDBACK_ROOT: f.feedbackRoot }, { appPages, appReader: f.reader, firstViewLimitMs });
  const page = (await s.api("/_walkr/compare/api/page")).json.path;
  const shell = page.split("/").pop();
  return { ...s, page, shell, get: (route, headers = {}) => request(s.port, route, { headers }) };
}

/** The page with the per-run secrets of its server in a fixed form, so two servers give the same text. */
function normal(answer, shell) {
  const token = /data-token="([0-9a-f]{64})"/.exec(answer.text)?.[1];
  assert.ok(token);
  return answer.text.replaceAll(shell, "SHELL").replaceAll(token, "TOKEN");
}

test("the app page: the fallback page with the values of this run and the hash of its script in the policy", async (t) => {
  const s = await serve(t, await fixture(t), true);
  const answer = await s.get(s.page);
  assert.equal(answer.status, 200);
  assert.equal(answer.headers["cache-control"], "no-store");
  for (const name of ["__TOKEN__", "__FRAMES__", "__FEEDBACK_FRAMES__", "<!--walkr-foot-->", "<!--walkr-guides-->", "<!--walkr-sections-->", "<!--walkr-page-->"]) {
    assert.equal(answer.text.includes(name), false, name);
  }
  assert.match(answer.text, /data-token="[0-9a-f]{64}"/);
  assert.equal(/ data-frames="([^"]*)"/.exec(answer.text)?.[1], `/_walkr/compare/o/${s.shell}`);
  assert.equal(/ data-feedback-frames="([^"]*)"/.exec(answer.text)?.[1], `/_walkr/feedback/o/${s.shell}`);
  assert.match(answer.text, /<template id="walkr-foot"><svg class="walkr-foot"/);
  assert.match(answer.text, /<template id="walkr-guides"><template data-guide="compare">/);
  assert.match(answer.text, /<template id="walkr-sections"><\/template>/);
  const hash = `'sha256-${createHash("sha256").update(SCRIPT).digest("base64")}'`;
  const scriptSrc = answer.headers["content-security-policy"].split(";").map((part) => part.trim()).find((part) => part.startsWith("script-src "));
  assert.deepEqual(scriptSrc.split(" ").slice(1).sort(), ["'self'", hash].sort());

  const zipped = await s.get(s.page, { "accept-encoding": "gzip, br" });
  assert.equal(zipped.headers["content-encoding"], "gzip");
  assert.equal(normal({ text: gunzipSync(zipped.bytes).toString("utf8") }, s.shell), normal(answer, s.shell));
  const brOnly = await s.get(s.page, { "accept-encoding": "br" });
  assert.equal(brOnly.headers["content-encoding"], undefined);
  assert.equal(normal(brOnly, s.shell), normal(answer, s.shell));
});

// Each end tag that ends a script in a browser: with attributes, with a TAB and a line feed, in mixed case, with "/".
const END_TAGS = `<script>a</script foo="bar"><p>b</p><SCRIPT>c</SCRIPT\t\n bar><script src="/s.js"></script/>`;

test("the policy hashes of the fallback page take each end tag form of a script", () => {
  const sha = (text) => `'sha256-${createHash("sha256").update(text).digest("base64")}'`;
  assert.deepEqual(inlineScriptHashes(END_TAGS), [sha("a"), sha("c")]);
});

test("the first view keeps no script of compare.html, whatever the form of its end tag", () => {
  assert.equal(withoutScripts(END_TAGS), "<p>b</p>");
});

// These two tests need the server to draw the rows. Give the read the full test timeout.
const ROW_READ_LIMIT_MS = 60_000;

test("the app page draws the session list with each value escaped: a title is user content", async (t) => {
  const s = await serve(t, await fixture(t), true, ROW_READ_LIMIT_MS);
  const title = `<img src=x onerror="alert(1)"> & 'it'`;
  const options = [{ optionId: "a", label: "A", format: "text", content: "A" }, { optionId: "b", label: "B", format: "text", content: "B" }];
  const created = await s.api("/_walkr/compare/api/sessions", { method: "POST", body: { actionId: "escape-1", workflow: "cfn-options", title, brief: "A title.", options } });
  assert.equal(created.status, 200, created.text);
  const list = /<ol id="sessions">([\s\S]*?)<\/ol>/.exec((await s.get(s.page)).text)?.[1] ?? "";
  assert.equal(/<span class="cmp-row-title">([^<]*)<\/span>/.exec(list)?.[1], "&lt;img src=x onerror=&quot;alert(1)&quot;&gt; &amp; &#39;it&#39;");
  assert.doesNotMatch(list, /<img|<script|\sstyle=/i);
});

test("the app page draws at most 20 rows of the session list, with the count and Load more", async (t) => {
  const s = await serve(t, await fixture(t), true, ROW_READ_LIMIT_MS);
  const options = [{ optionId: "a", label: "A", format: "text", content: "A" }, { optionId: "b", label: "B", format: "text", content: "B" }];
  const create = (n) => s.api("/_walkr/compare/api/sessions", { method: "POST", body: { actionId: `many-${n}`, workflow: "cfn-options", title: `Session ${n}`, brief: "One of many.", options } });
  const checkList = async (total, moreHidden) => {
    const page = JSDOM.fragment((await s.get(s.page)).text);
    assert.deepEqual(Array.from(page.querySelectorAll(".walkr-root script"), (script) => script.textContent), [SCRIPT]);
    assert.equal(page.querySelectorAll("#sessions > li").length, 20);
    assert.match(page.querySelector("#rowCount").textContent, new RegExp(`^20 of ${total}\\b`));
    assert.equal(page.querySelector("#more").hidden, moreHidden);
  };
  for (let n = 1; n <= 20; n += 1) assert.equal((await create(n)).status, 200);
  await checkList(20, true);
  assert.equal((await create(21)).status, 200);
  await checkList(21, false);
});

test("the app files: immutable names cached for a year, a stored encoding when accepted, nothing outside the map", async (t) => {
  const s = await serve(t, await fixture(t), true);
  const br = await s.get(START, { "accept-encoding": "gzip;q=0.5, br" });
  assert.equal(br.status, 200);
  assert.equal(br.headers["cache-control"], "public, max-age=31536000, immutable");
  assert.equal(br.headers["content-encoding"], "br");
  assert.equal(br.headers.vary, "Accept-Encoding");
  assert.equal(br.headers["x-content-type-options"], "nosniff");
  assert.deepEqual(br.bytes, brotliCompressSync(CODE));
  const gz = await s.get(START, { "accept-encoding": "gzip" });
  assert.equal(gz.headers["content-encoding"], "gzip");
  assert.deepEqual(gunzipSync(gz.bytes), CODE);
  const plain = await s.get(START);
  assert.equal(plain.headers["content-encoding"], undefined);
  assert.deepEqual(plain.bytes, CODE);
  const version = await s.get(VERSION);
  assert.equal(version.status, 200);
  assert.equal(version.headers["cache-control"], "no-cache");

  for (const route of ["/_walkr/compare/_app/immutable/../../../package.json", "/_walkr/compare/_app/immutable/entry/%2e%2e/start.js",
    "/_walkr/compare/_app/immutable/entry/../entry/start.js", "/_walkr/compare/_app/build-meta.json", "/_walkr/compare/_app/"]) {
    const answer = await s.get(route);
    assert.equal(answer.status, 404, route);
    assert.notDeepEqual(answer.bytes, CODE, route);
  }
  const query = await s.get(`${START}?v=1`);
  assert.notEqual(query.status, 200);
  assert.notDeepEqual(query.bytes, CODE);
  const post = await request(s.port, START, { method: "POST", body: {} });
  assert.equal(post.status, 405);
  const wrong = await s.get(`/_walkr/compare/g/${"0".repeat(64)}`);
  assert.equal(wrong.status, 404);
});

test("the classic page answers as before with the switch off or with no build", async (t) => {
  const classic = await serve(t, await fixture(t, { build: false }), false);
  const expected = await classic.get(classic.page);
  assert.equal(expected.status, 200);
  assert.equal(/<script type="module" src="([^"]*)"><\/script>\s*<\/body>/.exec(expected.text)?.[1], "/_walkr/compare/app.js");
  for (const [build, appPages] of [[true, false], [false, true]]) {
    const s = await serve(t, await fixture(t, { build }), appPages);
    const answer = await s.get(s.page, { "accept-encoding": "gzip, br" });
    assert.equal(answer.status, 200);
    assert.equal(answer.headers["content-encoding"], undefined);
    assert.equal(answer.headers["content-security-policy"], expected.headers["content-security-policy"]);
    assert.equal(normal(answer, s.shell), normal(expected, classic.shell));
    assert.equal((await s.get(START)).status, 404);
  }
});
