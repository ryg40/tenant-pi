import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { execFileSync, spawn } from "node:child_process";
import { createHash, randomBytes } from "node:crypto";
import { brotliCompressSync, constants as zlibConstants, gzipSync } from "node:zlib";
import {
  APP_DIR, APP_FALLBACK, APP_ROUTE, BUILD_DIR_NAME, BUILD_META, BUILD_ROOT, CURRENT_LINK, PREVIOUS_LINK, SRC_DIR,
  loadBuild, sourceHash,
} from "./app-files.js";

// `walkr build [--if-needed] [--no-install]`: build the SvelteKit app of the Walkr page (app/) into app/build/. The
// build needs Node 24 (SvelteKit 3.5 and Vite 8); the server that serves it keeps the Node range of the package.
// One build at a time. A build goes into a staging folder, is checked, gets its final name <source hash>/, and then
// the link `current` names it and `previous` the build before it. The prune removes only build folders and stale
// staging folders that no link names; it leaves every other entry. Exit codes as `servr build`: 2 usage, 3 a failed
// build, 4 no Node 24 or no npm.

export const NODE_MAJOR = 24;
const LOCK_ENTRY = /^\.build\.lock-([1-9][0-9]*)-([0-9a-f]{8})$/;
const STAGING = /^\.staging-[0-9a-f]{16}-([1-9][0-9]*)-[0-9a-f]{8}$/;
const DEPS_STAMP = "node_modules/.walkr-lock.sha256";
const REQUIRED_MODULES = ["node_modules/@sveltejs/kit/svelte-kit.js", "node_modules/vite/bin/vite.js", "node_modules/@sveltejs/adapter-static/index.js"];
const STEP_TIMEOUT_MS = 600_000;
const SIGNALS = { SIGINT: 130, SIGTERM: 143, SIGHUP: 129 };
const USAGE = "Usage: walkr build [--if-needed] [--no-install]";
// The client manifest of Vite: the kit output folder of app/vite.config.ts (outDir) and the place of the kit there.
const CLIENT_MANIFEST = "node_modules/.cache/svelte-kit/output/client/.vite/manifest.json";
// A page node of the kit (nodes/0 the root layout, nodes/1 the root error page, then each layout and page).
const PAGE_NODE = /^nodes\/[0-9]+$/;

/** A failure of `walkr build` with its exit code. */
export class BuildError extends Error {
  constructor(exitCode, message) {
    super(message);
    this.exitCode = exitCode;
  }
}

const nonce = () => randomBytes(4).toString("hex");
const sha256 = (bytes) => createHash("sha256").update(bytes).digest("hex");

function executable(file) {
  try {
    if (!fs.statSync(file).isFile()) return false;
    fs.accessSync(file, fs.constants.X_OK);
    return true;
  } catch {
    return false;
  }
}

const isFile = (file) => {
  try { return fs.statSync(file).isFile(); } catch { return false; }
};
const present = (file) => {
  try { fs.lstatSync(file); return true; } catch { return false; }
};

function which(name, searchPath = "") {
  for (const dir of searchPath.split(path.delimiter)) {
    if (dir && executable(path.join(dir, name))) return path.join(dir, name);
  }
  return null;
}

function nodeVersion(file) {
  try {
    const out = execFileSync(file, ["--version"], { encoding: "utf8", timeout: 5000, stdio: ["ignore", "pipe", "ignore"] });
    const match = /^v(\d+)\.(\d+)\.(\d+)/.exec(out.trim());
    return match ? match.slice(1, 4).map(Number) : null;
  } catch {
    return null;
  }
}

/** The Node executables to try, in order: WALKR_NODE alone when set; this Node; `node` on PATH; the managers. */
function candidateNodes(env, execPath) {
  if (env.WALKR_NODE) return executable(env.WALKR_NODE) ? [env.WALKR_NODE] : [];
  const list = [execPath, which("node", env.PATH)];
  const home = os.homedir();
  const roots = [env.NVM_DIR && path.join(env.NVM_DIR, "versions/node"), path.join(home, ".nvm/versions/node"),
    path.join(home, ".local/share/fnm/node-versions"), path.join(home, ".volta/tools/image/node"), path.join(home, ".asdf/installs/nodejs")];
  const found = [];
  for (const base of roots) {
    if (!base) continue;
    let names;
    try { names = fs.readdirSync(base); } catch { continue; }
    for (const name of names) {
      if (name.startsWith(`v${NODE_MAJOR}.`)) found.push(path.join(base, name, "bin/node"), path.join(base, name, "installation/bin/node"));
      else if (name.startsWith(`${NODE_MAJOR}.`)) found.push(path.join(base, name, "bin/node"));
    }
  }
  found.push(`/opt/homebrew/opt/node@${NODE_MAJOR}/bin/node`, `/usr/local/opt/node@${NODE_MAJOR}/bin/node`);
  const scored = found.filter(executable).map((file) => [nodeVersion(file), file]).filter(([version]) => version?.[0] === NODE_MAJOR)
    .sort(([a], [b]) => b[0] - a[0] || b[1] - a[1] || b[2] - a[2]);
  return [...new Set([...list.filter((file) => file && executable(file)), ...scored.map(([, file]) => file)])];
}

/** `{ node, npm }` for a Node 24 executable and the npm beside it (or on PATH), or a BuildError with exit code 4. */
export function findNode24({ env = process.env, execPath = process.execPath } = {}) {
  for (const node of candidateNodes(env, execPath)) {
    if (nodeVersion(node)?.[0] !== NODE_MAJOR) continue;
    const sibling = path.join(path.dirname(node), "npm");
    return { node, npm: executable(sibling) ? sibling : which("npm", env.PATH) };
  }
  throw new BuildError(4, `walkr: Node ${NODE_MAJOR} is required to build the app page; install Node ${NODE_MAJOR} or set WALKR_NODE to a Node ${NODE_MAJOR} executable`);
}

/** True when `node_modules` of `appDir` holds the build tools and matches package.json and package-lock.json. */
export function depsReady(appDir = APP_DIR) {
  if (!REQUIRED_MODULES.every((rel) => isFile(path.join(appDir, rel)))) return false;
  let pkg, lockBytes, lock, installed;
  try {
    pkg = JSON.parse(fs.readFileSync(path.join(appDir, "package.json"), "utf8"));
    lockBytes = fs.readFileSync(path.join(appDir, "package-lock.json"));
    lock = JSON.parse(lockBytes.toString("utf8"));
    installed = JSON.parse(fs.readFileSync(path.join(appDir, "node_modules/.package-lock.json"), "utf8"));
  } catch {
    return false;
  }
  const packages = installed?.packages, lockPackages = lock?.packages;
  if (!packages || typeof packages !== "object" || !lockPackages || typeof lockPackages !== "object") return false;
  const wanted = { ...(pkg.dependencies ?? {}), ...(pkg.devDependencies ?? {}) };
  for (const [name, version] of Object.entries(wanted)) if (packages[`node_modules/${name}`]?.version !== version) return false;
  const stamp = path.join(appDir, DEPS_STAMP);
  let stampStat = null;
  try { stampStat = fs.lstatSync(stamp); } catch {}
  if (stampStat && (!stampStat.isFile() || fs.readFileSync(stamp, "utf8").trim() !== sha256(lockBytes))) return false;
  // Always compare the installed tree with package-lock.json: version, integrity and resolved when the lock has them.
  const mods = (table) => Object.fromEntries(Object.entries(table).filter(([key, value]) => key.startsWith("node_modules/") && value && typeof value === "object"));
  const lockMods = mods(lockPackages), instMods = mods(packages);
  if (Object.keys(instMods).some((key) => !Object.hasOwn(lockMods, key))) return false;
  for (const [key, entry] of Object.entries(lockMods)) {
    const inst = instMods[key];
    if (!inst) {
      if (!entry.optional) return false;
      continue;
    }
    if (inst.version !== entry.version) return false;
    if (entry.integrity != null && inst.integrity !== entry.integrity) return false;
    if (entry.resolved != null && inst.resolved !== entry.resolved) return false;
  }
  return true;
}

function pidAlive(pid) {
  try {
    process.kill(pid, 0);
    return true;
  } catch (error) {
    return error.code === "EPERM";
  }
}

/**
 * One build at a time: each build writes its own entry `.build.lock-<pid>-<8 hex>` first, and then refuses when the
 * folder holds the entry of another live build. Two builds that start together cannot both miss each other: the later
 * one sees the entry of the earlier one. An entry of an ended process is stale and is removed. The answer releases.
 */
export function takeLock(root) {
  const own = `.build.lock-${process.pid}-${nonce()}`;
  const ownPath = path.join(root, own);
  fs.writeFileSync(ownPath, `${process.pid}\n`, { flag: "wx", mode: 0o600 });
  let released = false;
  const release = () => {
    if (released) return;
    released = true;
    try { fs.unlinkSync(ownPath); } catch {}
  };
  try {
    for (const name of fs.readdirSync(root)) {
      const match = LOCK_ENTRY.exec(name);
      if (!match || name === own) continue;
      const pid = Number(match[1]);
      if (pid !== process.pid && pidAlive(pid)) {
        throw new BuildError(3, `walkr: another walkr build is running (pid ${pid}, lock ${path.join(root, name)}); nothing changed`);
      }
      try {
        if (fs.lstatSync(path.join(root, name)).isFile()) fs.unlinkSync(path.join(root, name));
      } catch {}
    }
  } catch (error) {
    release();
    throw error;
  }
  return release;
}

/** Point the link `name` of `root` at `target` (a direct child name) in one rename. */
function switchLink(root, name, target) {
  const temp = path.join(root, `.${name}-${process.pid}-${nonce()}`);
  fs.symlinkSync(target, temp);
  try {
    fs.renameSync(temp, path.join(root, name));
  } catch (error) {
    try { fs.unlinkSync(temp); } catch {}
    throw error;
  }
}

/** The names of the direct child folders that `current` or `previous` names, also when the folder is not valid. */
function linkedNames(root) {
  const keep = new Set();
  let rootReal;
  try { rootReal = fs.realpathSync(root); } catch { return keep; }
  for (const link of [CURRENT_LINK, PREVIOUS_LINK]) {
    const full = path.join(root, link);
    try {
      const real = fs.realpathSync(full);
      if (path.dirname(real) === rootReal) keep.add(path.basename(real));
    } catch {}
    try {
      const raw = fs.readlinkSync(full);
      if (!raw.includes("/") && raw !== "." && raw !== "..") keep.add(raw);
    } catch {}
  }
  return keep;
}

/** Remove the build folders and the stale staging folders that no link names. Each other entry stays. */
export function prune(root) {
  const keep = linkedNames(root);
  for (const entry of fs.readdirSync(root, { withFileTypes: true })) {
    if (keep.has(entry.name) || !entry.isDirectory()) continue;
    const staging = STAGING.exec(entry.name);
    const owned = staging ? Number(staging[1]) !== process.pid && !pidAlive(Number(staging[1])) : BUILD_DIR_NAME.test(entry.name);
    if (!owned) continue;
    try { fs.rmSync(path.join(root, entry.name), { recursive: true, force: true }); } catch {}
  }
}

/** Run one build step; a failure gives a BuildError with exit code 3 and the last lines of its output. */
function runStep(command, args, { cwd, env, label, onChild }) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, { cwd, env, stdio: ["ignore", "pipe", "pipe"] });
    onChild(child);
    const output = [];
    child.stdout.on("data", (chunk) => output.push(chunk));
    child.stderr.on("data", (chunk) => output.push(chunk));
    const timer = setTimeout(() => child.kill("SIGTERM"), STEP_TIMEOUT_MS);
    child.once("error", (error) => {
      clearTimeout(timer);
      onChild(null);
      reject(new BuildError(3, `walkr: ${label} could not start: ${error.message}`));
    });
    child.once("close", (code, signal) => {
      clearTimeout(timer);
      onChild(null);
      if (code === 0) return resolve();
      const tail = Buffer.concat(output).toString("utf8").trim().split("\n").slice(-12).join("\n");
      reject(new BuildError(3, `walkr: ${label} failed (${signal ? `signal ${signal}` : `exit ${code}`})${tail ? `\n${tail}` : ""}`));
    });
  });
}

/**
 * Build `appDir` into `root/<source hash>/`, check it, and switch `current` (and `previous`) in one rename each.
 * `install`: "auto" runs `npm ci --ignore-scripts --include=dev` only when node_modules does not match the lock;
 * "never" requires it to match. `ifNeeded`: return at once when `current` is a valid build of the source.
 */
/**
 * The preload links of the fallback page for the load chain of the first view: each entry and each page node of the
 * kit, their static imports and their CSS. With one bundle (kit.output.bundleStrategy 'single' in app/vite.config.ts)
 * the kit names the whole chain itself: one entry, no page node, and no link to add. With split chunks the kit names
 * only its entries; the client then imports the nodes, so each node and its imports would wait for the entries (one
 * more round trip). `page` is the fallback page; a file that it already names gets no second link. Throws when the
 * manifest names no entry.
 */
export function routePreloads(manifest, page) {
  const named = new Set([...page.matchAll(/(["'])(\/_walkr\/compare\/_app\/[^"'\s?#]+)\1/g)].map((match) => match[2]));
  const scripts = [], styles = [];
  const seen = new Set();
  const visit = (key) => {
    const chunk = manifest[key];
    if (!chunk || seen.has(key)) return;
    seen.add(key);
    if (typeof chunk.file !== "string" || !chunk.file) throw new Error(`the Vite manifest entry ${key} names no file`);
    scripts.push(chunk.file);
    for (const css of chunk.css ?? []) styles.push(css);
    for (const next of chunk.imports ?? []) visit(next);
  };
  const entries = Object.keys(manifest).filter((key) => manifest[key]?.isEntry === true).sort();
  if (!entries.length) throw new Error("the Vite manifest names no entry");
  const nodes = Object.keys(manifest).filter((key) => PAGE_NODE.test(manifest[key]?.name ?? "")).sort();
  for (const key of [...entries, ...nodes]) visit(key);
  const href = (file) => `${APP_ROUTE}${file.replace(/^_app\//, "")}`;
  const links = [];
  for (const file of new Set(scripts)) if (!named.has(href(file))) links.push(`<link href="${href(file)}" rel="modulepreload">`);
  // The preload helper of Vite adds the stylesheet with crossorigin="", so the preload has the same CORS mode.
  for (const file of new Set(styles)) if (!named.has(href(file))) links.push(`<link href="${href(file)}" rel="preload" as="style" crossorigin>`);
  return links;
}

/** Writes the route preloads into the fallback page of `folder` before </head>, and its stored .br and .gz copies. */
function addRoutePreloads(folder, appDir) {
  const file = path.join(folder, APP_FALLBACK);
  let manifest;
  try { manifest = JSON.parse(fs.readFileSync(path.join(appDir, CLIENT_MANIFEST), "utf8")); }
  catch (error) { throw new BuildError(3, `walkr: cannot read the Vite manifest ${path.join(appDir, CLIENT_MANIFEST)}: ${error.message}`); }
  const page = fs.readFileSync(file, "utf8");
  if (page.split("</head>").length !== 2) throw new BuildError(3, `walkr: ${APP_FALLBACK} has no single </head>`);
  let links;
  try { links = routePreloads(manifest, page); }
  catch (error) { throw new BuildError(3, `walkr: ${error.message}`); }
  if (!links.length) return;
  const out = page.replace("</head>", `${links.map((link) => `\t${link}\n`).join("")}\t</head>`);
  fs.writeFileSync(file, out);
  const bytes = Buffer.from(out, "utf8");
  if (present(`${file}.br`)) fs.writeFileSync(`${file}.br`, brotliCompressSync(bytes, { params: { [zlibConstants.BROTLI_PARAM_QUALITY]: 11 } }));
  if (present(`${file}.gz`)) fs.writeFileSync(`${file}.gz`, gzipSync(bytes, { level: 9 }));
}

export async function buildApp({ appDir = APP_DIR, root = BUILD_ROOT, srcDir = SRC_DIR, install = "auto", ifNeeded = false, env = process.env, execPath = process.execPath } = {}) {
  if (!isFile(path.join(appDir, "package.json"))) throw new BuildError(2, `walkr: no app package.json in ${appDir}`);
  let hash;
  try { hash = sourceHash(appDir, srcDir); } catch (error) { throw new BuildError(3, `walkr: cannot read the app source: ${error.message}`); }
  if (!hash) throw new BuildError(2, `walkr: no source files in ${appDir}`);
  if (ifNeeded) {
    try {
      const found = loadBuild(path.join(root, CURRENT_LINK), { root, expectedHash: hash });
      return { reused: true, sourceHash: hash, dir: found.folder, current: path.join(root, CURRENT_LINK), files: found.files.size, hashes: found.hashes };
    } catch {}
  }
  const { node, npm } = findNode24({ env, execPath });
  const stepEnv = { ...env, PATH: `${path.dirname(node)}${path.delimiter}${env.PATH ?? ""}` };
  fs.mkdirSync(root, { recursive: true, mode: 0o700 });
  const release = takeLock(root);
  let staging = null, placed = null, child = null;
  const cleanUp = () => {
    if (staging) {
      try { fs.rmSync(staging, { recursive: true, force: true }); } catch {}
      staging = null;
    }
    if (placed && !linkedNames(root).has(path.basename(placed))) {
      try { fs.rmSync(placed, { recursive: true, force: true }); } catch {}
    }
    placed = null;
  };
  // A signal ends the build step, removes what this build made and releases the lock before the exit.
  const handlers = Object.entries(SIGNALS).map(([signal, code]) => {
    const handler = () => {
      child?.kill("SIGTERM");
      cleanUp();
      release();
      process.exit(code);
    };
    process.once(signal, handler);
    return [signal, handler];
  });
  const step = (command, args, cwd, stepLabel, extraEnv = {}) =>
    runStep(command, args, { cwd, env: { ...stepEnv, ...extraEnv }, label: stepLabel, onChild: (next) => { child = next; } });
  try {
    const ready = depsReady(appDir);
    if (install === "auto" && !ready) {
      if (!npm) throw new BuildError(4, `walkr: npm is not found beside Node ${NODE_MAJOR}; cannot install the app dependencies`);
      let lockDigest;
      try { lockDigest = sha256(fs.readFileSync(path.join(appDir, "package-lock.json"))); }
      catch (error) { throw new BuildError(3, `walkr: cannot read ${path.join(appDir, "package-lock.json")}: ${error.message}`); }
      await step(npm, ["ci", "--ignore-scripts", "--include=dev"], appDir, "npm ci --ignore-scripts --include=dev");
      fs.writeFileSync(path.join(appDir, DEPS_STAMP), `${lockDigest}\n`);
    } else if (!ready) {
      throw new BuildError(3, `walkr: the app dependencies in ${path.join(appDir, "node_modules")} are missing or do not match package-lock.json; run walkr build without --no-install`);
    }
    staging = path.join(root, `.staging-${hash}-${process.pid}-${nonce()}`);
    fs.mkdirSync(staging, { mode: 0o700 });
    const buildEnv = { WALKR_APP_VERSION: hash, WALKR_APP_OUT_DIR: staging };
    await step(node, ["node_modules/@sveltejs/kit/svelte-kit.js", "sync"], appDir, "svelte-kit sync", buildEnv);
    await step(node, ["node_modules/vite/bin/vite.js", "build"], appDir, "vite build", buildEnv);
    addRoutePreloads(staging, appDir);
    fs.writeFileSync(path.join(staging, BUILD_META), `${JSON.stringify({ sourceHash: hash, version: hash }, null, 2)}\n`);
    let built;
    try { built = loadBuild(staging, { expectedHash: hash }); }
    catch (error) { throw new BuildError(3, `walkr: the build failed its check: ${error.message}`); }
    let final = path.join(root, hash);
    if (present(final) || linkedNames(root).has(hash)) final = path.join(root, `${hash}-${nonce()}`);
    fs.renameSync(staging, final);
    staging = null;
    placed = final;
    let prior = null;
    try {
      const outgoing = loadBuild(path.join(root, CURRENT_LINK), { root });
      if (outgoing.folder !== fs.realpathSync(final)) prior = path.basename(outgoing.folder);
    } catch {}
    switchLink(root, CURRENT_LINK, path.basename(final));
    if (prior) switchLink(root, PREVIOUS_LINK, prior);
    placed = null;
    prune(root);
    return { reused: false, sourceHash: hash, dir: final, current: path.join(root, CURRENT_LINK), files: built.files.size, hashes: built.hashes };
  } catch (error) {
    cleanUp();
    throw error instanceof BuildError ? error : new BuildError(3, `walkr: the build failed: ${error.message}`);
  } finally {
    for (const [signal, handler] of handlers) process.removeListener(signal, handler);
    release();
  }
}

/** The command `walkr build`: prints the result and answers the exit code. */
export async function runBuild(argv, { out = (line) => console.log(line), err = (line) => console.error(line) } = {}) {
  if (argv.some((arg) => ["--help", "-h", "help"].includes(arg))) {
    out(`${USAGE}\n\nBuilds the app page of Walkr into ${BUILD_ROOT} with Node ${NODE_MAJOR} (WALKR_NODE names one).\n` +
      "  --if-needed   do nothing when current is already a build of the source\n" +
      "  --no-install  use the installed app dependencies; never run npm ci");
    return 0;
  }
  const unknown = argv.filter((arg) => !["--if-needed", "--no-install"].includes(arg));
  if (unknown.length) {
    err(`walkr: unknown build argument ${unknown[0]}. ${USAGE}`);
    return 2;
  }
  try {
    const info = await buildApp({ install: argv.includes("--no-install") ? "never" : "auto", ifNeeded: argv.includes("--if-needed") });
    if (info.reused) {
      out(`up to date: ${info.sourceHash} (${info.dir})`);
      return 0;
    }
    out(`source: ${info.sourceHash}\ndir: ${info.dir}\ncurrent: ${info.current}\nfiles: ${info.files}\nhashes: ${info.hashes.join(" ") || "none"}`);
    return 0;
  } catch (error) {
    err(error instanceof BuildError ? error.message : `walkr: the build failed: ${error.message}`);
    return error instanceof BuildError ? error.exitCode : 3;
  }
}
