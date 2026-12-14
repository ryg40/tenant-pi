// The count badges on the Artifactr and Walkr links of the band: a server-drawn band (servr_server.section_links), the
// Walkr page through servr and the memory viewer inside servr load this file. The Svelte app draws the same badge
// itself (packages/servr/app/src/routes/+layout.svelte).
// The counts come from GET /api/v1/band/counts on page load, every minute while the page is visible, at once when it is
// shown again, and when an Artifactr list asks (the event servr-band-counts-refresh). A count of 0, a count that the
// answer leaves out and a failed read show no badge.
const READ = "/api/v1/band/counts";
const EVERY_MS = 60_000;
const LINKS = { artifactr: "/artifactr", walkr: "/walkr" };
// The look of the badge. A page of Walkr or of the memory viewer has no stylesheet of servr, so the badge carries its
// own look (set through the style object: the policy of each page refuses a style attribute, not this).
const LOOK = {
  display: "inline-block", minWidth: "1.5em", marginLeft: "4px", padding: "0 5px", borderRadius: "999px",
  background: "var(--brand, var(--accent))", color: "var(--brand-ink, var(--btn-fg))", fontSize: "0.85em",
  lineHeight: "1.5", textAlign: "center", fontVariantNumeric: "tabular-nums",
};

let counts = {};

// Put the badges of `counts` on the links of each band of the page. A badge changes only when its count or label
// changes, so a call on an unchanged page changes no node.
const apply = () => {
  for (const nav of document.querySelectorAll("nav.app-nav")) {
    for (const [id, href] of Object.entries(LINKS)) {
      const link = nav.querySelector(`a[href="${href}"]`);
      if (!link) continue;
      const entry = counts[id];
      let badge = link.querySelector(".nav-count");
      if (!(entry && Number.isInteger(entry.count) && entry.count > 0 && typeof entry.label === "string")) {
        badge?.remove();
        continue;
      }
      if (!badge) {
        badge = document.createElement("span");
        badge.className = "nav-count";
        badge.setAttribute("role", "img");
        Object.assign(badge.style, LOOK);
        link.append(badge);
      }
      const text = String(entry.count);
      if (badge.textContent !== text) badge.textContent = text;
      if (badge.getAttribute("aria-label") !== entry.label) badge.setAttribute("aria-label", entry.label);
    }
  }
};

// A read that is asked during a read runs once more after it, so the last answer is not older than the change that
// asked it.
let busy = false;
let again = false;
const read = async () => {
  if (document.hidden) return;
  if (busy) {
    again = true;
    return;
  }
  busy = true;
  try {
    do {
      again = false;
      try {
        const reply = await fetch(READ, { cache: "no-store", credentials: "same-origin" });
        const data = reply.ok ? await reply.json() : null;
        counts = data && typeof data.counts === "object" && data.counts !== null ? data.counts : {};
      } catch {
        counts = {};
      }
      apply();
      // The Artifactr list (web/index.js) takes the counts of each read for its mark "New", so the marks and the badge
      // come from one read.
      document.dispatchEvent(new CustomEvent("servr-band-counts", { detail: counts }));
    } while (again);
  } finally {
    busy = false;
  }
};

// A page that draws its band later (the app page of Walkr) gets the badges when the links appear.
new MutationObserver(apply).observe(document.documentElement, { childList: true, subtree: true });
document.addEventListener("visibilitychange", () => { if (!document.hidden) read(); });
// An Artifactr list asks a read when rows join or leave it (web/index.js, web/archive.js), so the badge and the marks
// agree again.
document.addEventListener("servr-band-counts-refresh", read);
setInterval(read, EVERY_MS);
read();
