import { constants } from "node:fs";
import fs from "node:fs/promises";
import path from "node:path";
import { fail, inspect } from "./store-files.js";

// The archive of a Walkr store (Compare or Feedback). The folder of a session stands in one of two places of the
// root: <root>/sessions/<session-id> (the list) or <root>/archive/<session-id>. Archive and restore are one rename
// of that folder, so the record keeps its bytes, and each reader of sessions/ (the waiting count of servr, the mirror
// copy) leaves an archived session out with no rule of its own. The store calls these functions inside its queue, so no
// write of an agent runs at the same time.

export const LISTED = "sessions";
export const ARCHIVED = "archive";
const RECORD = "session.json";
// A deleted session first gets this name in the archive folder, so no reader finds it while its files go.
const REMOVED = ".deleted-";
const SESSION = /^[0-9]{8}T[0-9]{6}Z-[a-f0-9]{12}$/;
const DUPLICATE = "The session is in the list and in the archive. Remove one of the two folders by hand.";

export async function syncDir(dir) {
  const handle = await fs.open(dir, constants.O_RDONLY | constants.O_DIRECTORY | constants.O_NOFOLLOW);
  try { await handle.sync(); } finally { await handle.close(); }
}

/** Make a directory of mode 0700, or check that the existing one is private. */
export async function privateDir(dir) {
  try { await inspect(dir, true, true); return; }
  catch (error) { if (error.code !== "ENOENT") throw error; }
  await fs.mkdir(dir, { mode: 0o700 });
  await inspect(dir, true, true);
}

/** True when the place holds the record of the session. A path that is not private is an error. The record is not read. */
async function holds(root, place, sessionId) {
  const dir = path.join(root, place, sessionId);
  try {
    for (const part of [path.join(root, place), dir]) await inspect(part, true, true);
    await inspect(path.join(dir, RECORD), false, true);
    return true;
  } catch (error) {
    if (error.code === "ENOENT") return false;
    throw error;
  }
}

async function confirmed(dir, { allowMissing = false } = {}) {
  try { await syncDir(dir); }
  catch (error) {
    if (allowMissing && error.code === "ENOENT" && error.syscall === "open") return;
    fail("COMMIT_UNCERTAIN", "The change is not confirmed on disk. Do the same action again.", { reason: error.code || "UNKNOWN" });
  }
}

async function rename(source, target) {
  try { await fs.rename(source, target); }
  catch (error) { fail("WRITE_FAILED", "The folder of the session did not move. Do the same action again.", { fsCode: error.code || "UNKNOWN" }); }
}

/** Move a session to the place `to` (LISTED or ARCHIVED). A session that is there already is a replay. `mode`: Compare or Feedback. */
export async function moveSession(root, sessionId, to, mode) {
  const from = to === ARCHIVED ? LISTED : ARCHIVED;
  const target = path.join(root, to);
  const source = path.join(root, from);
  const there = await holds(root, to, sessionId);
  if (!await holds(root, from, sessionId)) {
    if (!there) fail("NOT_FOUND", `The ${mode} session does not exist.`);
    await confirmed(target);
    // A restore before the first archive has no source folder. Otherwise retry its sync too.
    await confirmed(source, { allowMissing: true });
    return { archived: to === ARCHIVED, replay: true };
  }
  // Never made by this store: a copy by hand. A rename would hide or replace one of the two records.
  if (there) fail("RECOVERY_REQUIRED", DUPLICATE);
  await privateDir(target);
  // Persist the destination directory entry before moving the session, also on a retry after a failed sync.
  await confirmed(root);
  await rename(path.join(source, sessionId), path.join(target, sessionId));
  await confirmed(target);
  await confirmed(source);
  return { archived: to === ARCHIVED, replay: false };
}

/** Remove an archived session for good. */
export async function deleteSession(root, sessionId, mode) {
  const dir = path.join(root, ARCHIVED);
  const listed = await holds(root, LISTED, sessionId);
  if (!await holds(root, ARCHIVED, sessionId)) {
    if (listed) fail("INVALID_TRANSITION", "Archive the session first. Only an archived session can be deleted.");
    fail("NOT_FOUND", `The ${mode} session does not exist.`);
  }
  if (listed) fail("RECOVERY_REQUIRED", DUPLICATE);
  await rename(path.join(dir, sessionId), path.join(dir, `${REMOVED}${sessionId}`));
  try {
    await syncDir(dir);
    // Also the folders that an earlier delete could not remove.
    for (const name of await fs.readdir(dir)) {
      if (name.startsWith(REMOVED) && SESSION.test(name.slice(REMOVED.length))) await fs.rm(path.join(dir, name), { recursive: true });
    }
    await syncDir(dir);
  } catch (error) {
    fail("COMMIT_UNCERTAIN", `The session left Walkr, but its files can still be in the folder ${ARCHIVED}/${REMOVED}${sessionId} of the ${mode} root. The next delete removes them.`, { reason: error.code || "UNKNOWN" });
  }
  return { deleted: true, sessionId };
}
