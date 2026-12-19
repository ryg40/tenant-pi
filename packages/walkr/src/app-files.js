import fs from "node:fs";
import path from "node:path";
import { createHash } from "node:crypto";
import { fileURLToPath } from "node:url";

// The SvelteKit app of the Walkr page (app/ of this package) and its build folder app/build/: the reader that the
// server uses (src/compare-server.js) and the checks that `walkr build` runs (src/app-build.js). A build folder is
// `<source hash>/` (or `<source hash>-<8 hex>/` for a rebuild of the same source); the link `current` names the
// served build and `previous` the one before it, so an open tab still loads its content-hashed chunks. Node standard
// library only: the server runs on Node 20 and needs no package of the app.

const here = path.dirname(fileURLToPath(import.meta.url));
export const APP_DIR = path.join(here, "..", "app");
export const BUILD_ROOT = path.join(APP_DIR, "build");
export const SRC_DIR = here;
export const APP_FALLBACK = "200.html";
export const BUILD_META = "build-meta.json";
export const CURRENT_LINK = "current";
export const PREVIOUS_LINK = "previous";
/** The URL path of the build files: kit.paths.base of app/vite.config.ts and the app folder of the kit. */
export const APP_ROUTE = "/_walkr/compare/_app/";
export const IMMUTABLE_ROUTE = `${APP_ROUTE}immutable/`;
export const BUILD_DIR_NAME = /^[0-9a-f]{16}(?:-[0-9a-f]{8})?$/;
/** The values that the server writes into the fallback page. A valid build holds each of them exactly once. */
export const PLACEHOLDERS = Object.freeze(["__TOKEN__", "__FRAMES__", "__FEEDBACK_FRAMES__", "<!--walkr-foot-->", "<!--walkr-sections-->", "<!--walkr-guides-->"]);
/**
 * The marker of the fallback page where the server draws the first view of the page (src/compare-server.js). The app
 * build holds it once (app/tests/build.test.ts); a page without it, such as the no-framework page of
 * the Walkr phone benchmark (full edition only), gets no drawn view.
 */
export const PAGE_MARKER = "<!--walkr-page-->";
const SKIP_DIRS = new Set(["node_modules", ".svelte-kit", "build", ".vite"]);
const TYPES = {
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".ico": "image/x-icon",
  ".woff2": "font/woff2",
  ".webmanifest": "application/manifest+json",
};
// A <script> element of the fallback page: its attributes and its exact text.
// As in the HTML tokenizer, an end tag is </script and then ">", or a space, TAB, LF, FF, CR or "/" and any text up to ">".
const SCRIPT_ELEMENT = /<script((?:\s[^>]*)?)>([\s\S]*?)<\/script(?:[\t\n\f\r /][^>]*)?>/gi;
// A quoted /_walkr/compare/_app/... path in the fallback page; a query or a fragment is not part of the path.
const APP_REF = /(["'])(\/_walkr\/compare\/_app\/[^"'\s?#]+)(?:[?#][^"'\s]*)?\1/g;
// A quoted relative path in a source file: an import of page code, a style or a markup file.
const RELATIVE = /(["'])(\.{1,2}\/[^"'?#\s]+)(?:[?#][^"'\s]*)?\1/g;
const SOURCE_TEXT = /\.(?:svelte|ts|js|mjs|css|html)$/;
const NOFOLLOW = fs.constants.O_RDONLY | (fs.constants.O_NOFOLLOW ?? 0);

const byName = (a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0);
const inside = (root, target) => {
  const rel = path.relative(root, target);
  return rel !== "" && !rel.startsWith("..") && !path.isAbsolute(rel);
};
const regularFile = (file) => {
  try { return fs.lstatSync(file).isFile(); } catch { return false; }
};

/** The bytes of `name` in `folder`: a regular file, never through a symbolic link. */
function readRegular(folder, name) {
  const fd = fs.openSync(path.join(folder, name), NOFOLLOW);
  try {
    if (!fs.fstatSync(fd).isFile()) throw new Error(`${path.join(folder, name)} is not a regular file`);
    return fs.readFileSync(fd);
  } finally {
    fs.closeSync(fd);
  }
}

/**
 * The source hash of the app: 16 hex of a SHA-256 over each file of `appDir` (no dependencies, no build output) and
 * each file of `srcDir` that the app reads: the page code that it imports, and what that code imports in turn. A
 * change of compare.js therefore needs a new build, and a change of the server code does not. Null for no files.
 */
export function sourceHash(appDir = APP_DIR, srcDir = SRC_DIR) {
  const appReal = fs.realpathSync(appDir);
  const srcReal = fs.realpathSync(srcDir);
  const files = [];
  const walk = (dir, rel) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true }).sort(byName)) {
      const name = rel ? `${rel}/${entry.name}` : entry.name;
      if (entry.isDirectory()) {
        if (!SKIP_DIRS.has(entry.name)) walk(path.join(dir, entry.name), name);
      } else if (entry.isFile() && !entry.name.endsWith(".tsbuildinfo")) {
        files.push([`app/${name}`, path.join(dir, entry.name)]);
      }
    }
  };
  walk(appReal, "");
  if (!files.length) return null;
  const seen = new Set();
  const todo = [];
  const scan = (file) => {
    for (const match of fs.readFileSync(file, "utf8").matchAll(RELATIVE)) {
      const target = path.resolve(path.dirname(file), match[2]);
      if (!inside(srcReal, target) || seen.has(target) || !regularFile(target)) continue;
      seen.add(target);
      todo.push(target);
    }
  };
  for (const [, file] of files) if (SOURCE_TEXT.test(file)) scan(file);
  while (todo.length) {
    const file = todo.pop();
    if (SOURCE_TEXT.test(file)) scan(file);
  }
  for (const file of seen) files.push([`src/${path.relative(srcReal, file).split(path.sep).join("/")}`, file]);
  files.sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
  const digest = createHash("sha256");
  for (const [label, file] of files) {
    digest.update(label);
    digest.update("\0");
    digest.update(fs.readFileSync(file));
    digest.update("\0");
  }
  return digest.digest("hex").slice(0, 16);
}

/** The CSP source `'sha256-<base64>'` of each inline <script> element of `page` (one with no `src` attribute). */
export function inlineScriptHashes(page) {
  const hashes = [];
  for (const [, attrs, text] of page.matchAll(SCRIPT_ELEMENT)) {
    if (/\ssrc\s*=/i.test(attrs)) continue;
    hashes.push(`'sha256-${createHash("sha256").update(text, "utf8").digest("base64")}'`);
  }
  return hashes;
}

/**
 * The stored encoding to send for an Accept-Encoding header (RFC 9110 q-values): "br" or "gzip" of `available`, br
 * first on an equal q-value, or null for the raw bytes.
 */
export function preferredEncoding(header, available) {
  if (!available.length || typeof header !== "string") return null;
  const scores = new Map();
  let star = null;
  for (const item of header.split(",")) {
    const [first, ...params] = item.split(";").map((part) => part.trim());
    let coding = first.toLowerCase();
    if (!coding) continue;
    let q = 1;
    for (const param of params) {
      const at = param.indexOf("=");
      if (at < 0 || param.slice(0, at).trim().toLowerCase() !== "q") continue;
      const value = param.slice(at + 1).trim();
      q = value === "" ? 0 : Number(value);
      if (!(q >= 0 && q <= 1)) q = 0;
    }
    if (coding === "x-gzip") coding = "gzip";
    if (coding === "br" || coding === "gzip") scores.set(coding, Math.max(scores.get(coding) ?? 0, q));
    else if (coding === "*") star = Math.max(star ?? 0, q);
  }
  const qOf = (name) => (scores.has(name) ? scores.get(name) : star ?? 0);
  const ranked = available
    .map((name) => [qOf(name), name === "br" ? 1 : 0, name])
    .filter(([q]) => q > 0)
    .sort((a, b) => b[0] - a[0] || b[1] - a[1]);
  return ranked.length ? ranked[0][2] : null;
}

/** The smaller stored variant `file` + suffix: a regular file smaller than the raw file, or null. */
function smaller(file, suffix, size) {
  try {
    const stat = fs.lstatSync(file + suffix);
    return stat.isFile() && stat.size < size ? file + suffix : null;
  } catch {
    return null;
  }
}

/**
 * One build folder as a unit: the fallback page, the CSP hashes of its inline scripts and the map of the files under
 * /_walkr/compare/_app/ with their stored .br and .gz variants. `root`: the folder must be a direct build folder of
 * it. `expectedHash`: the build must be of that source. Throws when the build is not complete.
 */
export function loadBuild(folder, { root = null, expectedHash = null } = {}) {
  const real = fs.realpathSync(folder);
  if (root !== null && (path.dirname(real) !== fs.realpathSync(root) || !BUILD_DIR_NAME.test(path.basename(real)))) {
    throw new Error(`${folder} is not a build folder of ${root}`);
  }
  const meta = JSON.parse(readRegular(real, BUILD_META).toString("utf8"));
  if (!meta || typeof meta !== "object" || typeof meta.sourceHash !== "string") throw new Error(`${path.join(real, BUILD_META)} has no sourceHash`);
  if (expectedHash !== null && meta.sourceHash !== expectedHash) {
    throw new Error(`the build of source ${meta.sourceHash} does not match the source ${expectedHash}`);
  }
  const page = readRegular(real, APP_FALLBACK).toString("utf8");
  for (const name of PLACEHOLDERS) {
    const count = page.split(name).length - 1;
    if (count !== 1) throw new Error(`${APP_FALLBACK} holds ${name} ${count} times, not once`);
  }
  const files = new Map();
  const walk = (dir, rel) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true }).sort(byName)) {
      const name = rel ? `${rel}/${entry.name}` : entry.name;
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) walk(full, name);
      else if (entry.isFile() && !/\.(?:br|gz)$/.test(entry.name) && Object.hasOwn(TYPES, path.extname(entry.name))) {
        const size = fs.lstatSync(full).size;
        files.set(`/_walkr/compare/${name}`, { path: full, type: TYPES[path.extname(entry.name)], br: smaller(full, ".br", size), gz: smaller(full, ".gz", size) });
      }
    }
  };
  const appFolder = path.join(real, "_app");
  if (fs.lstatSync(appFolder).isDirectory()) walk(appFolder, "_app");
  if (!files.size) throw new Error(`${real} has no app files`);
  const refs = [...new Set([...page.matchAll(APP_REF)].map((match) => match[2]))];
  if (!refs.length) throw new Error(`${APP_FALLBACK} names no ${APP_ROUTE} file`);
  const missing = refs.filter((ref) => !files.has(ref));
  if (missing.length) throw new Error(`${APP_FALLBACK} names missing files: ${missing.join(", ")}`);
  return Object.freeze({ folder: real, sourceHash: meta.sourceHash, page, hashes: inlineScriptHashes(page), files });
}

/**
 * The switch of the app page, read once at the server start: HUMAN_REVIEW_APP=1 or 0 when it is set (a host with no
 * Servr), else the key appPages of the servr config file names "walkr". Default off; a bad value warns and stays off.
 */
export function appPagesOn(file, env = process.env, warn = () => {}) {
  const forced = env.HUMAN_REVIEW_APP;
  if (forced === "1") return true;
  if (forced === "0") return false;
  if (forced !== undefined && forced !== "") {
    warn("walkr: app page off: HUMAN_REVIEW_APP is not 1 or 0");
    return false;
  }
  let data;
  try { data = JSON.parse(fs.readFileSync(file, "utf8")); }
  catch (error) {
    if (error.code !== "ENOENT") warn(`walkr: app page off: cannot read ${file} (${error.code || error.name})`);
    return false;
  }
  const value = data && typeof data === "object" && !Array.isArray(data) ? data.appPages : undefined;
  if (value === undefined || value === null) return false;
  if (!Array.isArray(value)) {
    warn(`walkr: app page off: appPages in ${file} is not a list`);
    return false;
  }
  return value.includes("walkr");
}

/**
 * The reader of the build folder for the server. `current()` gives the build of `current` that matches the source,
 * or null: the server then sends the classic page. `file(path)` gives a file of /_walkr/compare/_app/ from that build,
 * and a content-hashed one also from `previous` (or from a `current` of another source), so an open tab finishes
 * loading across a rebuild. A build loads once for each folder that a link names; a failed load is tried again after
 * `retryMs`. The source hash of `current` is checked again at most once each `sourceTtlMs` (as the source TTL of the
 * servr app manager), so a pull that changes the source with no new build gives the classic page within that time.
 * Neither function throws.
 */
export function createAppReader({ root = BUILD_ROOT, appDir = APP_DIR, srcDir = SRC_DIR, log = () => {}, retryMs = 2000, sourceTtlMs = 2000 } = {}) {
  let lastNote = null;
  const note = (line) => {
    if (line === lastNote) return;
    lastNote = line;
    log(line);
  };
  const slots = { current: {}, previous: {}, disk: {} };
  function load(slot, link, checkSource) {
    let real, key;
    try {
      real = fs.realpathSync(path.join(root, link));
      const stat = fs.statSync(path.join(real, BUILD_META), { bigint: true });
      key = `${real}\0${stat.ino}\0${stat.mtimeNs}`;
    } catch (error) {
      Object.assign(slot, { key: null, build: null, failedAt: 0, error });
      return slot;
    }
    if (key === slot.key && slot.build && !(checkSource && Date.now() - slot.checkedAt >= sourceTtlMs)) return slot;
    if (key === slot.key && !slot.build && Date.now() - slot.failedAt < retryMs) return slot;
    try {
      const checkedAt = Date.now();
      const expectedHash = checkSource ? sourceHash(appDir, srcDir) : null;
      if (key === slot.key && slot.build && slot.build.sourceHash === expectedHash) {
        slot.checkedAt = checkedAt;
        return slot;
      }
      const build = loadBuild(real, { root, expectedHash });
      Object.assign(slot, { key, build, failedAt: 0, error: null, checkedAt });
    } catch (error) {
      Object.assign(slot, { key, build: null, failedAt: Date.now(), error });
    }
    return slot;
  }
  function current() {
    try {
      const { build, error } = load(slots.current, CURRENT_LINK, true);
      note(build ? `walkr: app page on: build ${build.folder}, source ${build.sourceHash}`
        : `walkr: app page off: ${error?.message ?? "no build"}; run walkr build (the classic page stays)`);
      return build;
    } catch {
      return null;
    }
  }
  function file(name) {
    try {
      const build = current();
      const found = build?.files.get(name);
      if (found) return found;
      if (!name.startsWith(IMMUTABLE_ROUTE)) return null;
      for (const [slot, link] of [[slots.previous, PREVIOUS_LINK], ...(build ? [] : [[slots.disk, CURRENT_LINK]])]) {
        const other = load(slot, link, false).build?.files.get(name);
        if (other) return other;
      }
      return null;
    } catch {
      return null;
    }
  }
  return { current, file };
}
