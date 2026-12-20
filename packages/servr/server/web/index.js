// The server applies the controls to the whole store and returns only the requested page. Keep old fragment
// links working, but save the options in the query so a reload or a page link needs just one list read.
import { askBand, bindAction } from "/static/archive.js";
import { localTimes, watch } from "/static/live.js";

const table = document.getElementById("artifactr");
const main = table.closest("main");
const tools = document.getElementById("tools");
const filter = document.getElementById("filter");
const newOnly = document.getElementById("new-only");
const repo = document.getElementById("repo");
const views = document.getElementById("views");
const sort = document.getElementById("sort");
// The page of an older server has no button "Filters" and no panel.
const filters = document.getElementById("filters");
const filtersCount = filters?.querySelector(".filters-count");
const displayed = (element) => element?.getClientRects().length > 0;
const body = table.tBodies[0];
// An eager thumbnail can fail before this module runs. Keep its text tile in that case too.
body.addEventListener("error", (event) => {
  if (event.target instanceof HTMLImageElement) event.target.remove();
}, true);
const checkThumbnails = () => {
  for (const image of body.querySelectorAll("img[src]")) {
    if (image.complete && !image.naturalWidth) image.remove();
  }
};
checkThumbnails();
const heads = Array.from(table.querySelectorAll("th[data-column]"));
const note = document.getElementById("note");
const params = () => new URLSearchParams(location.hash.slice(1) || location.search);
let view = params();
let known = document.body.dataset.state;
let fresh = null;
let pending;
let debounce;

const save = () => {
  const query = view.toString();
  history.replaceState(null, "", location.pathname + (query ? `?${query}` : ""));
};

// The count on the button "Filters" (a phone shows the panel only when it is open): the settings of the panel that
// differ from the default, so that a closed panel still tells why the list is short or in another order.
const signs = () => {
  if (!filtersCount) return;
  const count = [newOnly.getAttribute("aria-pressed") === "true", repo.selectedIndex > 0,
    sort.value !== "updated:desc"].filter(Boolean).length;
  const spoken = (text) => Object.assign(document.createElement("span"),
    { className: "hidden-label", textContent: text });
  filtersCount.hidden = !count;
  filtersCount.replaceChildren(...(count ? [spoken(", "), String(count), spoken(" active")] : []));
};

const marks = () => {
  const count = fresh?.size ?? 0;
  if (!count && document.activeElement === newOnly) repo.focus();
  newOnly.hidden = fresh === null;
  newOnly.disabled = !count;
  newOnly.setAttribute("aria-pressed", String(count > 0 && view.get("new") === "1"));
  newOnly.textContent = `New only (${count})`;
  signs();
  for (const row of body.rows) {
    const title = row.querySelector("a.title");
    const mark = title.querySelector(".new-mark");
    if (!fresh?.has(row.dataset.slug)) {
      mark?.remove();
    } else if (!mark) {
      const added = document.createElement("span");
      added.className = "new-mark";
      const comma = document.createElement("span");
      comma.className = "hidden-label";
      comma.textContent = ", ";
      added.append(comma, "New");
      title.append(added);
    }
  }
};

// During an upgrade the old server can serve this script with one unpaged table. It supplies the search
// and sort values on the rows, but ignores query options and leaves the repo menu empty.
function unpaged() {
  const rows = Array.from(body.rows);
  const name = (row) => row.querySelector("button.repo")?.textContent ?? "";
  const names = new Set(rows.map(name));
  repo.replaceChildren(new Option("All repos", ""));
  for (const value of names) repo.add(new Option(value || "No repo", value));
  const column = (heads.find((head) => head.dataset.column === view.get("sort"))
    ?? heads.find((head) => head.dataset.column === "updated")).cellIndex;
  const key = (row) => row.cells[column].dataset.sort;
  const asc = view.get("dir") === "asc" ? 1 : -1;
  rows.sort((a, b) => asc * key(a).localeCompare(key(b), undefined, { numeric: true }));
  const words = view.get("filter")?.toLowerCase().match(/repo:"[^"]*"|\S+/g) ?? [];
  const selected = view.get("repo");
  for (const row of rows) {
    row.hidden = (selected !== null && name(row) !== selected)
      || (view.get("new") === "1" && fresh?.size > 0 && !fresh.has(row.dataset.slug))
      || !words.every((word) => word.startsWith("repo:")
        ? name(row).toLowerCase() === word.slice(5).replace(/^"|"$/g, "") : row.dataset.filter.includes(word));
  }
  body.replaceChildren(...rows);
  const count = rows.filter((row) => !row.hidden).length;
  document.getElementById("shown").textContent = `${count} of ${rows.length} artifacts`;
  table.hidden = !count;
}

const isPaged = (doc) => doc.getElementById("artifactr")?.dataset.page !== undefined
  || Boolean(doc.querySelector(".pager"));

const syncPager = (page, slot, insert) => {
  const selector = `.pager[data-pager="${slot}"]`;
  const current = document.querySelector(selector)
    ?? (slot === "top" ? document.querySelector(".pager:not([data-pager])") : null);
  const next = page.querySelector(selector)
    ?? (slot === "top" ? page.querySelector(".pager:not([data-pager])") : null);
  if (current && next) {
    if (!current.isEqualNode(next)) current.replaceWith(next);
  } else if (next) {
    insert(next);
  } else if (current) {
    current.remove();
  }
};

const show = () => {
  if (!isPaged(document)) unpaged();
  const page = table.dataset.page ?? document.querySelector(".pager")?.dataset.page ?? "1";
  if (page === "1") view.delete("page");
  else view.set("page", page);
  const name = view.get("repo");
  repo.selectedIndex = name === null ? 0 : Array.from(repo.options).findIndex((o, i) => i && o.value === name);
  if (repo.selectedIndex < 0) return change("repo", null);
  save();
  main.dataset.view = view.get("view") === "gallery" ? "gallery" : "table";
  for (const button of views.querySelectorAll("button")) {
    button.setAttribute("aria-pressed", String(button.dataset.view === main.dataset.view));
  }
  const column = heads.find((head) => head.dataset.column === view.get("sort"))?.dataset.column ?? "updated";
  const asc = view.get("dir") === "asc";
  for (const head of heads) {
    head.setAttribute("aria-sort", head.dataset.column === column ? (asc ? "ascending" : "descending") : "none");
  }
  sort.value = `${column}:${asc ? "asc" : "desc"}`;
  filter.value = view.get("filter") ?? "";
  tools.hidden = !document.getElementById("empty").hidden;
  document.getElementById("nomatch").hidden = tools.hidden || !table.hidden;
  for (const image of body.querySelectorAll("img[data-src]")) {
    image.src = image.dataset.src;
    delete image.dataset.src;
  }
  localTimes(table);
  marks();
};

async function refresh() {
  clearTimeout(debounce);
  pending?.abort();
  const request = new AbortController();
  pending = request;
  try {
    const reply = await fetch(`/artifactr?${view}`, { cache: "no-store", signal: request.signal });
    if (!reply.ok) throw new Error();
    const page = new DOMParser().parseFromString(await reply.text(), "text/html");
    if (request.signal.aborted) return;
    const rows = page.getElementById("artifactr")?.tBodies[0];
    if (!rows) throw new Error();
    if (isPaged(page) !== isPaged(document)) return location.reload();
    const changed = page.body.dataset.state !== known;
    known = page.body.dataset.state;
    const active = document.activeElement ?? document.body;
    const slug = active.closest("tr")?.dataset.slug;
    const activePager = active.closest(".pager");
    const pagerSlot = activePager?.dataset.pager ?? "";
    const pagerSide = activePager ? (active.previousElementSibling ? "last" : "first") : "";
    const old = new Map(Array.from(body.rows, (row) => [row.dataset.key, row]));
    body.replaceChildren(...Array.from(rows.rows, (row) => old.get(row.dataset.key) ?? row));
    checkThumbnails();
    table.hidden = !body.rows.length;
    const nextPage = page.getElementById("artifactr")?.dataset.page;
    if (nextPage === undefined) delete table.dataset.page;
    else table.dataset.page = nextPage;
    repo.replaceChildren(...page.getElementById("repo").options);
    for (const selector of ["#list-total", ".facts", "#empty"]) {
      const current = document.querySelector(selector);
      const next = page.querySelector(selector);
      if (current && next && !current.isEqualNode(next)) current.replaceWith(next);
    }
    syncPager(page, "top", (el) => document.getElementById("empty").before(el));
    syncPager(page, "bottom", (el) => table.after(el));
    note.hidden = true;
    show();
    // A new picture can replace even the row that holds keyboard focus.
    if (slug && active.classList.length) {
      const row = Array.from(body.rows).find((row) => row.dataset.slug === slug);
      row?.querySelector(`.${CSS.escape(active.classList[0])}`)?.focus({ preventScroll: true });
    } else if (tools.hidden && (activePager || tools.contains(active))) {
      // An empty store removes the pagers and hides the whole toolbar, unlike a filter with no matches.
      document.getElementById("empty").focus();
    } else if (activePager && !active.isConnected) {
      const scope = pagerSlot ? `.pager[data-pager="${CSS.escape(pagerSlot)}"]` : ".pager";
      const link = document.querySelector(`${scope} a:${pagerSide}-child`) ?? document.querySelector(`${scope} a`);
      if (link) link.focus({ preventScroll: true });
      else {
        // The list has one page now, so no pager is left: focus the title of the row next to the old pager, or with
        // no row the button "Filters" (a phone) or the filter field.
        const row = table.hidden ? null : body.rows[pagerSlot === "bottom" ? body.rows.length - 1 : 0];
        (row?.querySelector("a.title") ?? [filters, filter].find(displayed))?.focus();
      }
    }
    if (changed) askBand();
  } catch {
    if (!request.signal.aborted) {
      note.textContent = "The page did not load. Retrying.";
      note.hidden = false;
      known = null;
    }
  } finally {
    if (pending === request) pending = null;
  }
}

function change(name, value, delay = 0) {
  if (value === null) view.delete(name);
  else view.set(name, value);
  view.delete("page");
  pending?.abort();
  clearTimeout(debounce);
  debounce = setTimeout(refresh, delay);
}

for (const head of heads) {
  const button = head.querySelector("button");
  button.addEventListener("click", () => {
    view.set("dir", head.getAttribute("aria-sort") === "ascending" ? "desc" : "asc");
    change("sort", head.dataset.column);
  });
  for (const [dir, word] of [["asc", "ascending"], ["desc", "descending"]]) {
    sort.add(new Option(`${button.textContent} ${word}`, `${head.dataset.column}:${dir}`));
  }
}
sort.addEventListener("change", () => {
  const [column, dir] = sort.value.split(":");
  view.set("dir", dir);
  change("sort", column);
});
views.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-view]");
  if (button) change("view", button.dataset.view === "gallery" ? "gallery" : null);
});
filter.addEventListener("input", () => change("filter", filter.value || null, 150));
// The panel stays open while the person changes its settings; a second tap on the button or Escape closes it.
const openPanel = (open) => filters.setAttribute("aria-expanded", String(open));
filters?.addEventListener("click", () => openPanel(filters.getAttribute("aria-expanded") !== "true"));
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || (event.target === filter && filter.value) || !displayed(filters)
    || filters.getAttribute("aria-expanded") !== "true") return;
  const inside = document.getElementById("filter-panel").contains(document.activeElement);
  openPanel(false);
  if (inside) filters.focus();
});
newOnly.addEventListener("click", () => change("new", view.get("new") === "1" ? null : "1"));
repo.addEventListener("change", () => change("repo", repo.selectedIndex === 0 ? null : repo.value));
body.addEventListener("click", (event) => {
  const button = event.target.closest("button.repo");
  if (button) change("repo", button.textContent);
});
// A fragment navigation would replace the filters of an old link and trigger another list read.
document.querySelector(".skip-link")?.addEventListener("click", (event) => {
  event.preventDefault();
  main.focus();
});
// A browser fires popstate for a fragment link and for each Back or Forward in this document. It fires hashchange only
// for some of them, always together with popstate, so a second listener would only load the list twice.
window.addEventListener("popstate", () => {
  view = params();
  refresh();
});
document.addEventListener("servr-band-counts", (event) => {
  const slugs = event.detail?.artifactr?.slugs;
  const next = Array.isArray(slugs) ? new Set(slugs) : null;
  if (next === fresh || (next && fresh && next.size === fresh.size && [...next].every((slug) => fresh.has(slug)))) return;
  fresh = next;
  marks();
  if (view.get("new") === "1") {
    if (fresh?.size === 0) change("new", null);
    else refresh();
  }
});
bindAction(table, "archive", (_, row) => {
  row.remove();
  refresh();
});
watch("/api/state", async (state) => {
  if (state.state !== known && !pending) await refresh();
});
if (location.hash) refresh();
else show();
