// Built-in Node Web Push sender for servr: RFC 8291 (aes128gcm) + RFC 8292 (VAPID ES256) + RFC 8030 (HTTPS POST).
// Uses only built-in `node:crypto` and `node:https` with zero external dependencies.
// CLI mode: reads one JSON job on stdin, writes one JSON result line on stdout.
import crypto from "node:crypto";
import https from "node:https";

export const RECORD_SIZE = 4096;
export const MAX_PLAINTEXT_BYTES = 3993;
export const DEFAULT_TTL = 300;
export const MAX_TTL = 2419200;
export const DEFAULT_TIMEOUT_MS = 8000;
export const MAX_TIMEOUT_MS = 30000;
export const MAX_STDIN_BYTES = 64 * 1024;
export const ALLOWED_ENDPOINT_ORIGIN = "https://fcm.googleapis.com";
const VAPID_EXP_SECONDS = 12 * 3600;
const BASE64URL_RE = /^[A-Za-z0-9_-]+={0,2}$/;

export function toBase64Url(buf) {
  return Buffer.from(buf).toString("base64url");
}

function decodeBase64Url(value, expectedBytes, label) {
  if (typeof value !== "string" || !value || !BASE64URL_RE.test(value)) {
    throw new Error(`invalid_${label}`);
  }
  const stripped = value.replace(/=+$/, "");
  const buf = Buffer.from(stripped, "base64url");
  if (buf.length !== expectedBytes) {
    throw new Error(`invalid_${label}_length`);
  }
  return buf;
}

function parseHttpsUrl(value, label) {
  if (typeof value !== "string" || !value || value.length > 2048 || /[\x00-\x20\x7f]/.test(value)) {
    throw new Error(`invalid_${label}`);
  }
  const schemeEnd = value.indexOf("://");
  if (schemeEnd === -1) {
    throw new Error(`invalid_${label}`);
  }
  const rest = value.slice(schemeEnd + 3);
  const authorityEnd = rest.search(/[/?#]/);
  const authority = authorityEnd === -1 ? rest : rest.slice(0, authorityEnd);
  if (!authority || authority.includes("@") || authority.endsWith(":")) {
    throw new Error(`invalid_${label}`);
  }
  let url;
  try {
    url = new URL(value);
  } catch {
    throw new Error(`invalid_${label}`);
  }
  if (url.protocol !== "https:" || !url.hostname || url.username || url.password) {
    throw new Error(`invalid_${label}`);
  }
  return url;
}

function isLoopbackTestOrigin(value) {
  if (typeof value !== "string" || !value) return false;
  let url;
  try {
    url = parseHttpsUrl(value, "test_origin");
  } catch {
    return false;
  }
  return url.origin === value && (url.hostname === "127.0.0.1" || url.hostname === "[::1]");
}

export function validateEndpointUrl(value, testAllowedOrigin = null) {
  const url = parseHttpsUrl(value, "endpoint");
  if (testAllowedOrigin !== null && testAllowedOrigin !== undefined) {
    if (!isLoopbackTestOrigin(testAllowedOrigin) || url.origin !== testAllowedOrigin) {
      throw new Error("endpoint_not_allowed");
    }
    return url;
  }
  if (url.origin !== ALLOWED_ENDPOINT_ORIGIN || url.port !== "") {
    throw new Error("endpoint_not_allowed");
  }
  return url;
}

export function generatePrivateKey() {
  const { privateKey } = crypto.generateKeyPairSync("ec", { namedCurve: "prime256v1" });
  const jwk = privateKey.export({ format: "jwk" });
  if (typeof jwk.d !== "string" || decodeBase64Url(jwk.d, 32, "vapid_private_key").length !== 32) {
    throw new Error("keygen_failed");
  }
  return jwk.d;
}

export function derivePublicKey(privateKeyBuf) {
  if (!Buffer.isBuffer(privateKeyBuf) || privateKeyBuf.length !== 32) {
    throw new Error("invalid_vapid_private_key");
  }
  const ecdh = crypto.createECDH("prime256v1");
  ecdh.setPrivateKey(privateKeyBuf);
  return ecdh.getPublicKey();
}

export function encryptPayload({ plaintext, uaPublic, authSecret, asPrivate = null, salt = null }) {
  const plaintextBuf = Buffer.isBuffer(plaintext) ? plaintext : Buffer.from(String(plaintext), "utf8");
  if (plaintextBuf.length > MAX_PLAINTEXT_BYTES) {
    throw new Error("payload_too_large");
  }
  if (!Buffer.isBuffer(uaPublic) || uaPublic.length !== 65 || uaPublic[0] !== 0x04) {
    throw new Error("invalid_p256dh");
  }
  if (!Buffer.isBuffer(authSecret) || authSecret.length !== 16) {
    throw new Error("invalid_auth");
  }
  const saltBuf = salt === null ? crypto.randomBytes(16) : Buffer.from(salt);
  if (saltBuf.length !== 16) {
    throw new Error("invalid_salt");
  }

  const ecdh = crypto.createECDH("prime256v1");
  if (asPrivate !== null) {
    const asPrivBuf = Buffer.from(asPrivate);
    if (asPrivBuf.length !== 32) {
      throw new Error("invalid_as_private");
    }
    ecdh.setPrivateKey(asPrivBuf);
  } else {
    ecdh.generateKeys();
  }
  const asPublic = ecdh.getPublicKey();
  const sharedSecret = ecdh.computeSecret(uaPublic);

  // RFC 8291 Section 3.3: combine ECDH shared secret with auth secret.
  const keyInfo = Buffer.concat([Buffer.from("WebPush: info\x00", "ascii"), uaPublic, asPublic]);
  const ikm = Buffer.from(crypto.hkdfSync("sha256", sharedSecret, authSecret, keyInfo, 32));

  // RFC 8291 Section 3.4 / RFC 8188 Section 2.2-2.3: derive CEK and NONCE.
  const cek = Buffer.from(
    crypto.hkdfSync("sha256", ikm, saltBuf, Buffer.from("Content-Encoding: aes128gcm\x00", "ascii"), 16),
  );
  const nonce = Buffer.from(
    crypto.hkdfSync("sha256", ikm, saltBuf, Buffer.from("Content-Encoding: nonce\x00", "ascii"), 12),
  );

  // RFC 8188 Section 2.1: salt (16) || rs (4) || idlen (1) || keyid (65).
  const rs = Buffer.alloc(4);
  rs.writeUInt32BE(RECORD_SIZE, 0);
  const header = Buffer.concat([saltBuf, rs, Buffer.from([asPublic.length]), asPublic]);

  // RFC 8188 Section 2: single final record ends with delimiter octet 0x02.
  const padded = Buffer.concat([plaintextBuf, Buffer.from([0x02])]);
  const cipher = crypto.createCipheriv("aes-128-gcm", cek, nonce);
  const ciphertext = Buffer.concat([cipher.update(padded), cipher.final(), cipher.getAuthTag()]);
  return Buffer.concat([header, ciphertext]);
}

export function buildVapidHeader({ endpoint, subject, privateKey, nowSeconds = null, expSeconds = VAPID_EXP_SECONDS }) {
  const endpointUrl = parseHttpsUrl(endpoint, "endpoint");
  const subjectUrl = parseHttpsUrl(subject, "subject");
  if (subjectUrl.search || subjectUrl.hash) {
    throw new Error("invalid_subject");
  }
  const privBuf = Buffer.isBuffer(privateKey)
    ? privateKey
    : decodeBase64Url(privateKey, 32, "vapid_private_key");
  const pubBuf = derivePublicKey(privBuf);
  const keyObj = crypto.createPrivateKey({
    key: {
      kty: "EC",
      crv: "P-256",
      d: toBase64Url(privBuf),
      x: toBase64Url(pubBuf.subarray(1, 33)),
      y: toBase64Url(pubBuf.subarray(33, 65)),
    },
    format: "jwk",
  });

  const now = nowSeconds === null ? Math.floor(Date.now() / 1000) : Math.floor(nowSeconds);
  const headerB64 = toBase64Url(Buffer.from(JSON.stringify({ typ: "JWT", alg: "ES256" }), "utf8"));
  const claimsB64 = toBase64Url(
    Buffer.from(JSON.stringify({ aud: endpointUrl.origin, exp: now + expSeconds, sub: subjectUrl.origin }), "utf8"),
  );
  const signingInput = `${headerB64}.${claimsB64}`;
  const sig = crypto.sign("sha256", Buffer.from(signingInput, "ascii"), {
    key: keyObj,
    dsaEncoding: "ieee-p1363",
  });
  const jwt = `${signingInput}.${toBase64Url(sig)}`;
  const publicKey = toBase64Url(pubBuf);
  return { authorization: `vapid t=${jwt}, k=${publicKey}`, jwt, publicKey };
}

function normalizeJob(job) {
  if (!job || typeof job !== "object" || Array.isArray(job)) {
    throw new Error("invalid_job");
  }
  const testAllowedOrigin = job.testAllowedOrigin === undefined ? null : job.testAllowedOrigin;
  const endpointUrl = validateEndpointUrl(job.endpoint, testAllowedOrigin);
  const keys = job.keys;
  if (!keys || typeof keys !== "object" || Array.isArray(keys)) {
    throw new Error("invalid_keys");
  }
  const uaPublic = decodeBase64Url(keys.p256dh, 65, "p256dh");
  if (uaPublic[0] !== 0x04) {
    throw new Error("invalid_p256dh");
  }
  const authSecret = decodeBase64Url(keys.auth, 16, "auth");

  let plaintext;
  if (typeof job.payload === "string") {
    plaintext = Buffer.from(job.payload, "utf8");
  } else if (job.payload && typeof job.payload === "object") {
    plaintext = Buffer.from(JSON.stringify(job.payload), "utf8");
  } else {
    throw new Error("invalid_payload");
  }
  if (plaintext.length > MAX_PLAINTEXT_BYTES) {
    throw new Error("payload_too_large");
  }

  const rawTtl = job.ttl === undefined ? DEFAULT_TTL : job.ttl;
  if (!Number.isInteger(rawTtl) || rawTtl < 0 || rawTtl > MAX_TTL) {
    throw new Error("invalid_ttl");
  }

  const rawTimeout = job.timeoutMs === undefined ? DEFAULT_TIMEOUT_MS : job.timeoutMs;
  if (!Number.isInteger(rawTimeout) || rawTimeout < 100 || rawTimeout > MAX_TIMEOUT_MS) {
    throw new Error("invalid_timeout");
  }

  const vapid = job.vapid;
  if (!vapid || typeof vapid !== "object" || Array.isArray(vapid)) {
    throw new Error("invalid_vapid");
  }
  const vapidPrivate = decodeBase64Url(vapid.privateKey, 32, "vapid_private_key");
  const subjectUrl = parseHttpsUrl(vapid.subject, "subject");
  if (subjectUrl.search || subjectUrl.hash) {
    throw new Error("invalid_subject");
  }

  return {
    endpointUrl,
    uaPublic,
    authSecret,
    plaintext,
    ttl: rawTtl,
    timeoutMs: rawTimeout,
    vapidPrivate,
    subject: subjectUrl.origin,
  };
}

export function sendPush(job) {
  return new Promise((resolve) => {
    let spec;
    let body;
    let authorization;
    try {
      spec = normalizeJob(job);
      body = encryptPayload({
        plaintext: spec.plaintext,
        uaPublic: spec.uaPublic,
        authSecret: spec.authSecret,
      });
      ({ authorization } = buildVapidHeader({
        endpoint: spec.endpointUrl.href,
        subject: spec.subject,
        privateKey: spec.vapidPrivate,
      }));
    } catch (err) {
      resolve({ ok: false, status: null, error: err instanceof Error ? err.message : "invalid_job" });
      return;
    }

    let settled = false;
    const finish = (result) => {
      if (settled) return;
      settled = true;
      resolve(result);
    };

    // node:https never follows HTTP redirects; 3xx responses are returned as non-2xx failures.
    const req = https.request(
      spec.endpointUrl,
      {
        method: "POST",
        headers: {
          "Content-Type": "application/octet-stream",
          "Content-Encoding": "aes128gcm",
          "Content-Length": String(body.length),
          TTL: String(spec.ttl),
          Authorization: authorization,
        },
        timeout: spec.timeoutMs,
      },
      (res) => {
        const status = typeof res.statusCode === "number" ? res.statusCode : 0;
        let seen = 0;
        res.on("data", (chunk) => {
          seen += chunk.length;
          if (seen > 8192) res.destroy();
        });
        res.on("end", () => {
          const ok = status >= 200 && status < 300;
          finish(ok ? { ok: true, status } : { ok: false, status, error: `http_${status}` });
        });
        res.on("close", () => {
          const ok = status >= 200 && status < 300;
          finish(ok ? { ok: true, status } : { ok: false, status, error: `http_${status}` });
        });
        res.on("error", (err) => {
          finish({ ok: false, status: status || null, error: err?.code || "response_error" });
        });
      },
    );

    req.on("timeout", () => {
      req.destroy(new Error("timeout"));
    });

    req.on("error", (err) => {
      const code = err && typeof err === "object" && typeof err.code === "string" ? err.code : "";
      const msg = err instanceof Error && err.message === "timeout" ? "timeout" : code || "request_failed";
      finish({ ok: false, status: null, error: msg });
    });

    req.end(body);
  });
}

async function readStdin() {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let total = 0;
    process.stdin.on("data", (chunk) => {
      total += chunk.length;
      if (total > MAX_STDIN_BYTES) {
        reject(new Error("stdin_too_large"));
        process.stdin.destroy();
        return;
      }
      chunks.push(chunk);
    });
    process.stdin.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
    process.stdin.on("error", () => reject(new Error("stdin_error")));
  });
}

const evalMode = process.execArgv.some((arg) => arg === "-e" || arg === "--eval" || arg === "-p" || arg === "--print");
const deriveMode = process.argv.includes("--derive-public");
const keygenMode = process.argv.includes("--keygen");
const invoked = deriveMode || keygenMode || process.argv.includes("--stdin")
  || (!evalMode && Boolean(process.argv[1] && /(?:^|[\\/])push_sender\.mjs$/.test(process.argv[1])));
if (invoked) {
  (async () => {
    let result;
    try {
      if (keygenMode) {
        result = { ok: true, privateKey: generatePrivateKey() };
      } else if (deriveMode) {
        const raw = await readStdin();
        const obj = JSON.parse(raw);
        if (!obj || typeof obj !== "object" || Array.isArray(obj)) {
          throw new Error("invalid_input");
        }
        const privBuf = decodeBase64Url(obj.privateKey, 32, "vapid_private_key");
        const pubBuf = derivePublicKey(privBuf);
        result = { ok: true, publicKey: toBase64Url(pubBuf) };
      } else {
        const raw = await readStdin();
        const job = JSON.parse(raw);
        result = await sendPush(job);
      }
    } catch (err) {
      result = { ok: false, status: null, error: err instanceof Error ? err.message : "invalid_json" };
    }
    process.stdout.write(`${JSON.stringify(result)}\n`);
  })();
}
