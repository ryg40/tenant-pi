// This classic script runs inside the hidden wrapper, before the browser parses the private content.
"use strict";

(() => {
  const page = document.currentScript.parentElement;
  let check;

  async function restore() {
    // Read the position before the Artifactr list updates the history entry with its filters.
    const y = history.state?.servrY;
    check = new AbortController();
    const { signal } = check;
    let valid = false;
    try {
      const reply = await fetch("/api/v1/session", {
        method: "HEAD", cache: "no-store", credentials: "same-origin", redirect: "error",
        signal: AbortSignal.any([signal, AbortSignal.timeout(5000)]),
      });
      valid = reply.ok;
    } catch {
      // A timeout or a network error does not confirm the session.
    }
    if (signal.aborted) return; // The browser left this page during the check.
    if (!valid) return location.replace("/login");
    page.hidden = false;
    if (y != null) scrollTo({ top: y, behavior: "instant" });
  }

  window.addEventListener("pagehide", () => {
    check?.abort();
    if (page.hidden) return;
    // The browser can try to restore the scroll position while the page is still hidden.
    const y = scrollY;
    page.hidden = true;
    history.replaceState({ ...history.state, servrY: y }, "");
  });
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) restore();
  });
  // A history load from the HTTP cache creates a new document, with persisted=false.
  if (performance.getEntriesByType("navigation")[0]?.type === "back_forward") restore();
  else page.hidden = false;
  document.getElementById("session-retry").hidden = true;
})();
