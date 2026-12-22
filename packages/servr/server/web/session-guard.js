// This classic script runs inside the hidden wrapper, before the browser parses the private content.
"use strict";

(() => {
  const page = document.currentScript.parentElement;
  const retry = document.getElementById("session-retry");
  // The link shows only after a failed check (and when this script does not run): hide it before any check.
  retry.hidden = true;
  // The time that a check can take. A later answer counts as none.
  const CHECK_TIMEOUT_MS = 5000;
  // The title of a page can name a private item, and the head is outside the hidden wrapper. So the viewer sends a
  // neutral title in its head and its own title in the data of the wrapper. While the page is hidden the tab shows a
  // neutral title; the real one comes at a normal load and after a good check.
  const NEUTRAL_TITLE = "Servr";
  let title = page.dataset.title ?? null;
  const hideTitle = () => {
    if (title === null) title = document.title;
    document.title = NEUTRAL_TITLE;
  };
  const showTitle = () => {
    if (title !== null) document.title = title;
    title = null;
  };
  let check;
  // A modal dialog of the page (the review of Configuratr) that was open before Back or Forward makes the rest of the
  // document inert, also while the page is hidden. So the line of a failed check shows in a modal dialog of its own,
  // above it. After a good check that dialog is usable again.
  let notice;
  // The last focused control of a dialog of the page. A hidden control loses the focus, so the notice cannot give it
  // back.
  let last;

  // After a good check: the focus goes back into the dialog that is still open. When its last control is gone or
  // disabled, the first control that takes the focus gets it.
  function focusDialog() {
    if (!last?.dialog.open) return;
    const others = last.dialog.querySelectorAll("button, input, select, textarea, a[href], summary, [tabindex='0']");
    for (const control of [last.control, ...others]) {
      control.focus({ preventScroll: true });
      if (document.activeElement === control) return;
    }
  }

  function showRetry(on) {
    retry.hidden = !on;
    if (!on) {
      const shown = notice;
      notice = null;
      shown?.close?.();
      // A later failed check makes a new notice, with the same link.
      shown?.remove();
      return;
    }
    if (!notice) {
      notice = document.createElement("dialog");
      notice.className = "session-check";
      notice.setAttribute("aria-label", "Session check");
      // Only a good check closes it: Escape does not leave a dead page.
      notice.addEventListener("cancel", (event) => event.preventDefault());
      notice.addEventListener("close", (event) => {
        if (notice === event.target) notice.showModal();
      });
      notice.append(retry);
      document.body.append(notice);
    }
    // A browser with no dialog support shows the element as plain text, with the link.
    if (!notice.open) notice.showModal?.();
  }

  async function restore() {
    // Read the position before the Artifactr list updates the history entry with its filters.
    const y = history.state?.servrY;
    hideTitle();
    // The notice of an earlier failed check stays, with its link, until the page shows: then its close can give the
    // focus back to a control of the page.
    // A timer, not AbortSignal.timeout or AbortSignal.any: an older browser can do the check too.
    const request = new AbortController();
    check = request;
    const timer = setTimeout(() => request.abort(), CHECK_TIMEOUT_MS);
    let status = 0;
    try {
      const reply = await fetch("/api/v1/session", {
        method: "HEAD", cache: "no-store", credentials: "same-origin", redirect: "error", signal: request.signal,
      });
      status = reply.status;
    } catch {
      // A timeout or a network error does not confirm the session.
    } finally {
      clearTimeout(timer);
    }
    if (check !== request) return; // The browser left this page during the check.
    check = undefined;
    // Only a 401 says that the request has no session. A lost or slow answer keeps the page hidden, with its reload
    // link: the server sends a new load to the login when the session ended.
    if (status === 401) return location.replace(`/login?next=${encodeURIComponent(location.pathname + location.search)}`);
    if (status < 200 || status > 299) return showRetry(true);
    page.hidden = false;
    showTitle();
    showRetry(false);
    focusDialog();
    if (y != null) scrollTo({ top: y, behavior: "instant" });
  }

  window.addEventListener("focusin", (event) => {
    const control = event.target;
    const dialog = control.closest("dialog");
    if (dialog && dialog === notice) return;
    last = dialog ? { dialog, control } : null;
  });
  // A close request (Escape) can close the dialog below the notice too: a browser closes the dialogs that opened with
  // no user action as one group. So Escape closes nothing while the notice is open, and no handler of the hidden page
  // gets it.
  window.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || !notice?.open) return;
    event.preventDefault();
    event.stopImmediatePropagation();
  }, true);
  window.addEventListener("pagehide", () => {
    check?.abort();
    check = undefined;
    if (page.hidden) return;
    // The browser can try to restore the scroll position while the page is still hidden.
    const y = scrollY;
    page.hidden = true;
    hideTitle();
    history.replaceState({ ...history.state, servrY: y }, "");
  });
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) restore();
  });
  // A history load from the HTTP cache creates a new document, with persisted=false.
  if (performance.getEntriesByType("navigation")[0]?.type === "back_forward") restore();
  else {
    page.hidden = false;
    showTitle();
  }
})();
