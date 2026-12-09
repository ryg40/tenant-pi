import fs from "node:fs/promises";
import { createHash } from "node:crypto";

const STATIC_HEADERS = {
  "cache-control": "no-cache",
  "x-content-type-options": "nosniff",
  "referrer-policy": "no-referrer",
};

/** True when an If-None-Match header matches `etag` under weak comparison or `*`. */
export function etagMatches(header, etag) {
  if (typeof header !== "string" || !header) return false;
  for (const raw of header.split(",")) {
    const part = raw.trim();
    if (part === "*" || (part.startsWith("W/") ? part.slice(2) : part) === etag) return true;
  }
  return false;
}

/**
 * Serve one static file with `Cache-Control: no-cache`, a strong SHA-256 ETag of its bytes,
 * and `304 Not Modified` when `If-None-Match` matches.
 */
export async function sendStaticFile(req, res, filePath, type) {
  const body = await fs.readFile(filePath);
  const etag = `"${createHash("sha256").update(body).digest("hex")}"`;
  const headers = { ...STATIC_HEADERS, "content-type": type, etag };
  if (etagMatches(req.headers["if-none-match"], etag)) {
    res.writeHead(304, headers);
    res.end();
    return;
  }
  res.writeHead(200, headers);
  res.end(body);
}
