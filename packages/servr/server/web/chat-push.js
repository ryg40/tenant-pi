// Web Push Notifications switch for the Chatr inbox header menu (#push-control).
// Queries GET /chat/push/key, asks Notification permission, registers /chat/sw.js, subscribes via PushManager,
// posts to /chat/push/subscribe, and unsubscribes via /chat/push/unsubscribe when turned off. On each load it asks
// /chat/push/held (read only), so the switch shows "On" only when the server holds the subscription. Only a turn-on
// adds a subscription on the server. `onState` gets "host-off" or "blocked" when push cannot work for this phone, and
// null in each other state (the inbox push line, chat-inbox.js).

function base64UrlToUint8Array(value) {
  const pad = "=".repeat((4 - (value.length % 4)) % 4);
  const b64 = (value + pad).replace(/-/g, "+").replace(/_/g, "/");
  const raw = atob(b64);
  const out = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i += 1) out[i] = raw.charCodeAt(i);
  return out;
}

function sameApplicationServerKey(sub, expectedBytes) {
  const raw = sub?.options?.applicationServerKey;
  if (!raw) return false;
  let actual;
  if (raw instanceof ArrayBuffer) {
    actual = new Uint8Array(raw);
  } else if (ArrayBuffer.isView(raw)) {
    actual = new Uint8Array(raw.buffer, raw.byteOffset, raw.byteLength);
  } else {
    return false;
  }
  if (actual.length !== expectedBytes.length) return false;
  for (let i = 0; i < actual.length; i += 1) {
    if (actual[i] !== expectedBytes[i]) return false;
  }
  return true;
}

// POST one browser subscription to `path`: /chat/push/subscribe (the server replaces a stored subscription of the
// same endpoint) or /chat/push/held (read only). Throws when the subscription has no endpoint or keys.
async function postSubscription(sub, path) {
  const json = typeof sub.toJSON === "function" ? sub.toJSON() : null;
  const endpoint = json?.endpoint || sub.endpoint;
  const keys = json?.keys;
  if (!endpoint || !keys?.p256dh || !keys?.auth) {
    throw new Error("missing_keys");
  }
  return fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ endpoint, keys: { p256dh: keys.p256dh, auth: keys.auth } }),
  });
}

async function getRegistration() {
  if (!("serviceWorker" in navigator)) return null;
  const existing = await navigator.serviceWorker.getRegistration("/chat");
  if (existing) return existing;
  return navigator.serviceWorker.register("/chat/sw.js", { scope: "/chat" });
}

const HOST_OFF = "Push is off on this host";
const BLOCKED = "Blocked in browser settings";

export function mountPushControl(container, { onState } = {}) {
  if (!container) return null;
  const button = container.querySelector("#push-toggle");
  const statusEl = container.querySelector("#push-status");
  if (!button || !statusEl) return null;

  let publicKey = null;
  let busy = false;

  const setState = (checked, status, disabled) => {
    button.setAttribute("aria-checked", checked ? "true" : "false");
    button.disabled = Boolean(disabled);
    statusEl.textContent = status;
    if (onState) onState(status === HOST_OFF ? "host-off" : status === BLOCKED ? "blocked" : null);
  };

  const refresh = async () => {
    let data = null;
    try {
      const res = await fetch("/chat/push/key", { cache: "no-store" });
      if (res.ok) data = await res.json();
    } catch {
      data = null;
    }
    if (!data || data.enabled !== true || typeof data.publicKey !== "string" || !data.publicKey) {
      publicKey = null;
      setState(false, HOST_OFF, true);
      return;
    }
    publicKey = data.publicKey;
    if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
      setState(false, "Not supported in this browser", true);
      return;
    }
    if (Notification.permission === "denied") {
      setState(false, BLOCKED, true);
      return;
    }
    try {
      const reg = await navigator.serviceWorker.getRegistration("/chat");
      const sub = reg && reg.pushManager ? await reg.pushManager.getSubscription() : null;
      // A subscription with no known key match is "Off"; a turn-on replaces it.
      if (!sub || !sameApplicationServerKey(sub, base64UrlToUint8Array(publicKey))) {
        setState(false, "Off", false);
        return;
      }
      // The server keeps only the newest subscriptions, its store can be lost, and a turn-off can remove the server
      // entry while the browser keeps its subscription. So ask the server; this check writes nothing.
      const res = await postSubscription(sub, "/chat/push/held");
      if (res.status === 503) {
        publicKey = null;
        setState(false, HOST_OFF, true);
        return;
      }
      const held = res.ok && (await res.json())?.held === true;
      setState(held, held ? "On" : "Off", false);
    } catch {
      setState(false, "Off", false);
    }
  };

  const turnOn = async () => {
    if (!publicKey) {
      setState(false, HOST_OFF, true);
      return;
    }
    setState(false, "Turning on...", true);
    let perm = Notification.permission;
    if (perm !== "granted") {
      try {
        perm = await Notification.requestPermission();
      } catch {
        perm = "default";
      }
    }
    if (perm !== "granted") {
      setState(false, perm === "denied" ? BLOCKED : "Permission not granted", perm === "denied");
      return;
    }
    let sub = null;
    try {
      await getRegistration();
      const ready = await navigator.serviceWorker.ready;
      const expectedKey = base64UrlToUint8Array(publicKey);
      sub = await ready.pushManager.getSubscription();
      if (sub && !sameApplicationServerKey(sub, expectedKey)) {
        const removed = await sub.unsubscribe();
        if (removed === false) {
          sub = null;
          throw new Error("old_unsubscribe_failed");
        }
        sub = null;
      }
      if (!sub) {
        sub = await ready.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: expectedKey,
        });
      }
      const res = await postSubscription(sub, "/chat/push/subscribe");
      if (res.status === 503) {
        await sub.unsubscribe().catch(() => {});
        publicKey = null;
        setState(false, HOST_OFF, true);
        return;
      }
      if (!res.ok) {
        await sub.unsubscribe().catch(() => {});
        setState(false, "Could not save subscription", false);
        return;
      }
      setState(true, "On", false);
    } catch {
      if (sub) await sub.unsubscribe().catch(() => {});
      setState(false, "Could not turn on notifications", false);
    }
  };

  const turnOff = async () => {
    setState(true, "Turning off...", true);
    let serverRemoved = false;
    let browserRemoved = false;
    try {
      const reg = await navigator.serviceWorker.getRegistration("/chat");
      const sub = reg && reg.pushManager ? await reg.pushManager.getSubscription() : null;
      if (!sub) {
        setState(false, "Off", false);
        return;
      }
      const endpoint = sub.endpoint;
      try {
        const res = await fetch("/chat/push/unsubscribe", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ endpoint }),
        });
        serverRemoved = res.ok;
      } catch {
        serverRemoved = false;
      }
      try {
        const result = await sub.unsubscribe();
        browserRemoved = result !== false;
      } catch {
        browserRemoved = false;
      }
      if (!browserRemoved) {
        setState(
          true,
          serverRemoved
            ? "Removed on server, but browser unsubscribe failed. Tap to retry."
            : "Could not turn off notifications. Tap to retry.",
          false,
        );
        return;
      }
      setState(false, "Off", false);
    } catch {
      setState(true, "Could not turn off notifications. Tap to retry.", false);
    }
  };

  button.addEventListener("click", async () => {
    if (busy || button.disabled) return;
    busy = true;
    try {
      const isOn = button.getAttribute("aria-checked") === "true";
      if (isOn) await turnOff();
      else await turnOn();
    } finally {
      busy = false;
    }
  });

  refresh();
  return { refresh };
}
