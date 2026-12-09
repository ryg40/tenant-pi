import "./no-outer-config.js"; // First: no test reads the servr config of the outer user.
import test from "./posix-only-mode.js";
import assert from "node:assert/strict";
import fs from "node:fs/promises";
import path from "node:path";
import { hasChatSection } from "../src/compare-server.js";
import { createServer } from "../src/server.js";
import { listen, request, useScratchDir } from "./server-fixtures.js";
import { tmpRoot } from "./tmp-root.js";

// Exercise the request handler without binding an interface or trusting the host of the test machine.
test("an allowed host opens Compare, not health; health also needs a loopback peer", async (t) => {
  const dir = await fs.mkdtemp(path.join(tmpRoot, "walkr-host-"));
  const stateDir = path.join(dir, "state");
  await fs.mkdir(stateDir, { mode: 0o700 });
  const scratch = useScratchDir(t, dir, { stateDir });
  const port = 4802;
  const host = `review.example:${port}`;
  const saved = process.env.HUMAN_REVIEW_ALLOWED_HOSTS;
  const savedState = process.env.HUMAN_REVIEW_STATE_DIR;
  process.env.HUMAN_REVIEW_ALLOWED_HOSTS = host;
  process.env.HUMAN_REVIEW_STATE_DIR = stateDir;
  scratch.addCleanup(() => {
    if (saved === undefined) delete process.env.HUMAN_REVIEW_ALLOWED_HOSTS;
    else process.env.HUMAN_REVIEW_ALLOWED_HOSTS = saved;
    if (savedState === undefined) delete process.env.HUMAN_REVIEW_STATE_DIR;
    else process.env.HUMAN_REVIEW_STATE_DIR = savedState;
  });
  const service = createServer({ root: path.join(dir, "compare"), feedbackRoot: path.join(dir, "feedback") });
  scratch.addCleanup(() => service.dispose());
  const [handle] = service.server.listeners("request");
  async function status(host, url, remoteAddress = "127.0.0.1") {
    let code;
    await handle({ method: "GET", url, headers: { host }, socket: { localPort: port, remoteAddress } }, {
      writeHead(value) { code = value; }, end() {},
    });
    return code;
  }
  const css = "/_walkr/compare/compare.css";
  assert.equal(await status(`other.example:${port}`, "/health"), 403);
  assert.equal(await status(host, css), 200);
  assert.equal(await status(host, "/theme.css"), 200);
  assert.equal(await status(host, "/health"), 403);
  assert.equal(await status(`review.example:${port + 1}`, css), 403);
  assert.equal(await status(`localhost:${port}`, "/health", "198.51.100.8"), 403);
});

// The key publicOrigin of the servr config file (src/allowed-hosts.js): the public host reaches the page with
// the rules of the public origin and the band of servr; without the key it is refused as before.
test("the public host needs the public Origin for a page write and never takes the agent token", async (t) => {
  const dir = await fs.mkdtemp(path.join(tmpRoot, "walkr-public-"));
  const stateDir = path.join(dir, "state");
  const config = path.join(dir, "config", "tenant-servr");
  await fs.mkdir(config, { recursive: true });
  await fs.mkdir(stateDir, { mode: 0o700 });
  const scratch = useScratchDir(t, dir, { stateDir });
  const f = { ...scratch, root: path.join(dir, "compare"), feedbackRoot: path.join(dir, "feedback") };
  const name = ["walkr", "example", "org"].join(".");
  const origin = `https://${name}`;
  const env = { HUMAN_REVIEW_COMPARE_ROOT: f.root, HUMAN_REVIEW_FEEDBACK_ROOT: f.feedbackRoot, XDG_CONFIG_HOME: path.join(dir, "config") };
  const write = (data) => fs.writeFile(path.join(config, "config.json"), JSON.stringify(data));

  await write({ publicOrigin: origin });
  const s = await listen(t, f, env);
  const api = "/_walkr/compare/api";
  const made = await s.api(`${api}/sessions`, { method: "POST", body: {
    actionId: "public-1", workflow: "text-options", title: "Pick one", brief: "Two texts.",
    options: [{ optionId: "a", label: "A", format: "text", content: "one" }, { optionId: "b", label: "B", format: "text", content: "two" }],
  } });
  assert.equal(made.status, 200);
  const sessionId = made.json.result.sessionId;
  const page = await request(s.port, made.json.path.split("#")[0]);
  const pageToken = page.text.match(/data-token="([a-f0-9]{64})"/)[1];
  const as = (headers, options = {}) => request(s.port, options.route, { ...options, headers: { host: name, ...headers } });
  const submit = (headers) => as(headers, { route: `${api}/sessions/${sessionId}/seen`, method: "POST", token: pageToken, body: {} });

  // The page and its reads work on the public host, and the page has the sections of servr.
  const publicPage = await as({}, { route: made.json.path.split("#")[0] });
  assert.equal(publicPage.status, 200);
  assert.match(publicPage.text, /<nav class="app-nav"[^>]*>.*Artifactr.*Walkr.*href="\/logout"/);
  if (hasChatSection()) assert.match(publicPage.text, /<nav class="app-nav"[^>]*>.*href="\/chat"/);
  else assert.doesNotMatch(publicPage.text, /href="\/chat"/);
  assert.doesNotMatch(page.text, /class="app-nav"/);
  assert.equal((await as({}, { route: `${api}/history`, token: pageToken })).status, 200);
  // A page write: no Origin and a foreign Origin are refused; the public Origin passes.
  assert.equal((await submit({})).status, 403);
  assert.equal((await submit({ origin: "http://" + name })).status, 403);
  assert.equal((await submit({ origin: `https://other.${name}` })).status, 403);
  assert.equal((await submit({ origin })).status, 200);
  // The agent token is never valid for the public host.
  for (const [route, method, body] of [["capabilities", "GET"], ["page", "GET"], ["sessions", "POST", {}],
    [`sessions/${sessionId}/received`, "POST", {}], [`sessions/${sessionId}/outcome`, "POST", {}]]) {
    const answer = await as({ origin }, { route: `${api}/${route}`, method, body, token: s.token });
    assert.equal(answer.status, 401, route);
  }
  assert.equal((await as({}, { route: "/health" })).status, 403);
  await s.close();

  // Without the key, and with a bad publicOrigin beside a valid old key, the same host is refused.
  for (const data of [{}, { publicOrigin: "https://127.0.0.1", walkrPublicOrigin: origin }]) {
    await write(data);
    const plain = await listen(t, f, env);
    const refused = await request(plain.port, `${api}/history`, { token: pageToken, headers: { host: name } });
    assert.equal(refused.status, 403, JSON.stringify(data));
    await plain.close();
  }
  // The old key alone opens the page there, with no band: on that host servr shows only the Walkr page.
  await write({ walkrPublicOrigin: origin });
  const old = await listen(t, f, env);
  const oldPage = await request(old.port, (await old.api(`${api}/page`)).json.path, { headers: { host: name } });
  assert.equal(oldPage.status, 200);
  assert.doesNotMatch(oldPage.text, /class="app-nav"/);
});
