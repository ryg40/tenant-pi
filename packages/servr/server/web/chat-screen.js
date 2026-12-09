// Read-only screen snapshot loader for Chatr: fetches GET /chat/screen/<address> only.
// Used standalone on /chat/s/<address> (no WebSocket, no stream) and imported by chat.js for the thread overlay.
import { markSeek } from "/static/chat-oldest.js";

const text = (value) => (typeof value === "string" ? value : "");

export const createScreenLoader = ({ address, textEl, cutEl, statusEl, refreshBtn }) => {
  let activeAbort = null;

  const setStatus = (words, tone = "") => {
    if (!statusEl) return;
    statusEl.textContent = words;
    statusEl.hidden = !words;
    if (words && tone) statusEl.dataset.tone = tone;
    else delete statusEl.dataset.tone;
  };

  const abort = () => {
    if (activeAbort) {
      activeAbort.abort();
      activeAbort = null;
    }
    if (refreshBtn) refreshBtn.disabled = false;
  };

  const load = async () => {
    if (!address || !textEl) return;
    abort();
    const controller = new AbortController();
    activeAbort = controller;
    setStatus("Loading screen snapshot...");
    if (refreshBtn) refreshBtn.disabled = true;
    try {
      const response = await fetch(`/chat/screen/${address}`, { cache: "no-store", signal: controller.signal });
      let data = null;
      try {
        data = await response.json();
      } catch {
        data = null;
      }
      if (activeAbort !== controller) return;
      if (response.status === 401) {
        setStatus("Session ended. Log in again to read the screen.", "bad");
        return;
      }
      if (!response.ok || !data || typeof data.text !== "string") {
        const msg = text(data?.error?.message) || "Could not load the screen snapshot.";
        setStatus(msg, "bad");
        return;
      }
      textEl.textContent = data.text;
      if (cutEl) cutEl.hidden = data.cut !== true;
      const now = new Date().toLocaleTimeString([], {
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
        hourCycle: "h23",
      });
      setStatus(`Snapshot at ${now} (read-only)`);
    } catch (err) {
      if (err?.name !== "AbortError" && activeAbort === controller) {
        setStatus("Could not reach servr for the screen snapshot.", "bad");
      }
    } finally {
      if (activeAbort === controller) {
        activeAbort = null;
        if (refreshBtn) refreshBtn.disabled = false;
      }
    }
  };

  return { load, abort };
};

const root = document.getElementById("chat");
if (root && root.dataset.screenOnly === "true") {
  const refreshBtn = document.getElementById("screen-refresh");
  const loader = createScreenLoader({
    address: root.dataset.address || "",
    textEl: document.getElementById("screen-text"),
    cutEl: document.getElementById("screen-cut"),
    statusEl: document.getElementById("screen-status"),
    refreshBtn,
  });
  refreshBtn?.addEventListener("click", () => loader.load());
  window.addEventListener("pagehide", () => loader.abort());
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) loader.abort();
  });
  // A push tap: the inbox opens and moves to the oldest open item (chat-oldest.js). This page holds no draft.
  navigator.serviceWorker?.addEventListener("message", (event) => {
    if (event.data?.type !== "chat.oldest") return;
    markSeek();
    location.assign("/chat");
  });
  loader.load();
}
