// The Configuratr page: draw each part of the module guide (a `pre.md-source` with Markdown as text) with the
// Markdown renderer of the Chatr pages (chat-markdown.js and the vendored marked). That renderer escapes raw HTML and
// keeps only http, https, mailto and in-page links. Without this script the reader sees the Markdown as text.
import { markdownHtml } from "/static/chat-markdown.js";

for (const source of document.querySelectorAll("pre.md-source")) {
  const drawn = markdownHtml(globalThis.marked, source.textContent);
  if (drawn === null) break;
  const view = document.createElement("article");
  view.className = "markdown";
  view.innerHTML = drawn;
  // A link of the guide to one of its own headings (#name) goes to the explanation of that item when the page has
  // one (#x-name).
  for (const link of view.querySelectorAll('a[href^="#"]')) {
    let id;
    try {
      id = decodeURIComponent(link.getAttribute("href").slice(1));
    } catch {
      continue;
    }
    if (!document.getElementById(id) && document.getElementById(`x-${id}`)) link.setAttribute("href", `#x-${id}`);
  }
  source.replaceWith(view);
}

// The edit forms of the local address (none on the public address). Review sends the change to the preview and shows
// the changed entry; Save sends it again with the version of the preview. Servr then keeps a backup copy and replaces
// the file. Each request goes to this origin only.
const dialog = document.getElementById("cfg-review");
let pending = null;

const post = async (action, body) => {
  const reply = await fetch(`/api/configuratr/${action}`, {
    method: "POST", mode: "same-origin", referrerPolicy: "same-origin", redirect: "error",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const data = await reply.json().catch(() => null);
  if (!reply.ok) throw new Error(data?.error?.message || `The server answered ${reply.status}.`);
  return data;
};

// The request body of a form: {file, key, entry?, value}. A wrong type stays as typed: the server refuses it.
const change = (form) => {
  const { file, key, kind } = form.dataset;
  const field = (name) => form.elements.namedItem(name);
  if (kind === "cell" || kind === "slot") {
    const entry = kind === "cell" ? `${field("role").value}.${field("harness").value}` : `slot.${field("slot").value}`;
    if (field("action").value === "remove") return { file, key, entry, value: null };
    const value = { model: field("model").value.trim() };
    if (kind === "slot") value.harness = field("harness").value;
    if (field("thinking").value) value.thinking = field("thinking").value;
    return { file, key, entry, value };
  }
  const raw = field("value").value;
  if (kind === "levels") return { file, key, entry: field("entry").value.trim(), value: raw || null };
  if (kind === "bool") return { file, key, value: raw === "true" };
  if (kind === "int") return { file, key, value: /^-?\d+$/.test(raw.trim()) ? Number(raw.trim()) : raw };
  if (kind === "list") return { file, key, value: raw.split("\n").map((line) => line.trim()).filter(Boolean) };
  return { file, key, value: raw };
};

const show = (path, lines, note) => {
  document.getElementById("cfg-review-path").textContent = path || "";
  const diff = document.getElementById("cfg-review-diff");
  diff.replaceChildren(...lines.map(([sign, text]) => {
    const line = document.createElement("span");
    line.className = sign === "+" ? "cfg-add" : "cfg-del";
    line.textContent = `${sign} ${text}\n`;
    return line;
  }));
  diff.hidden = lines.length === 0;
  document.getElementById("cfg-review-note").textContent = note;
  if (!dialog.open) dialog.showModal();
};

// The note after a Save of the skills table: the rows that did not change as asked, and the changes that were not
// done after an error.
const skillsNote = (saved) => {
  const parts = [saved.error ? `Stopped: ${saved.error}` : "Saved."];
  if (saved.backup) parts.push(`Backup copy of the Pi settings: ${saved.backup}.`);
  if (saved.notDone?.length) parts.push(`Not done: ${saved.notDone.join("; ")}.`);
  if (saved.failed?.length) parts.push(`Not in the asked state now: ${saved.failed.join("; ")}.`);
  parts.push("A new session of the harness gets the change.");
  return parts.join(" ");
};

// The Herdr forms fill the model and the thinking level of the chosen cell or slot from the table of the page.
const fill = (form) => {
  let current = {};
  try {
    current = JSON.parse(form.dataset.current || "{}");
  } catch {
    return;
  }
  const field = (name) => form.elements.namedItem(name);
  const entry = form.dataset.kind === "cell" ? `${field("role").value}.${field("harness").value}`
    : `slot.${field("slot").value}`;
  const found = current[entry] || {};
  field("model").value = found.model || "";
  field("thinking").value = found.thinking || "";
  if (form.dataset.kind === "slot" && found.harness) field("harness").value = found.harness;
};

// The snapshot of the page (local address only): the button uploads the read-only page to the artifactr store, and a
// save answer holds the result of the snapshot that it made.
const snapshotText = (snap) => {
  if (!snap) return "";
  if (!snap.ok) return `The snapshot failed: ${snap.reason || "no reason given"}`;
  const when = (snap.time || "").replace("T", " ").replace("Z", " UTC");
  return snap.configLine
    ? `Snapshot saved ${when} as the new artifact ${snap.slug}. Add it to the servr config, so a save replaces it: `
      + snap.configLine
    : `Snapshot saved ${when} (artifact ${snap.slug}).`;
};
const snapButton = document.getElementById("cfg-snapshot");
if (snapButton) {
  const note = document.getElementById("cfg-snapshot-note");
  snapButton.addEventListener("click", async () => {
    snapButton.disabled = true;
    note.textContent = "Uploading the snapshot...";
    try {
      const reply = await fetch("/api/configuratr/snapshot", {
        method: "POST", mode: "same-origin", referrerPolicy: "same-origin", redirect: "error",
        headers: { "Content-Type": "application/json" }, body: "{}",
      });
      const data = await reply.json().catch(() => null);
      note.textContent = data?.error?.message || snapshotText(data) || `The server answered ${reply.status}.`;
    } catch (error) {
      note.textContent = error.message;
    } finally {
      snapButton.disabled = false;
    }
  });
}

if (dialog) {
  const confirm = document.getElementById("cfg-confirm");
  for (const form of document.querySelectorAll("form.cfg-herdr")) {
    fill(form);
    for (const name of ["role", "slot", ...(form.dataset.kind === "cell" ? ["harness"] : [])]) {
      form.elements.namedItem(name)?.addEventListener("change", () => fill(form));
    }
  }
  document.addEventListener("submit", async (event) => {
    const form = event.target.closest("form.cfg-edit");
    if (!form) return;
    event.preventDefault();
    pending = null;
    confirm.hidden = true;
    const body = change(form);
    try {
      const preview = await post("preview", body);
      if (!preview.changed) {
        show(preview.path, [], "This value is already in the file. Nothing to save.");
        return;
      }
      pending = { ...body, version: preview.version };
      confirm.hidden = false;
      confirm.disabled = false;
      show(preview.path, preview.diff, "Save writes a backup copy beside the file, then the new file.");
    } catch (error) {
      show("", [], error.message);
    }
  });
  confirm.addEventListener("click", async () => {
    if (!pending) return;
    confirm.disabled = true;
    try {
      const { action, body } = pending.action ? pending : { action: "save", body: pending };
      const saved = await post(action, body);
      pending = null;
      confirm.hidden = true;
      const said = action === "skills/save" ? skillsNote(saved) : saved.backup
        ? `Saved. Backup copy: ${saved.backup}. A new session of the harness gets the change.`
        : "Nothing changed.";
      show(saved.path, saved.diff, saved.snapshot ? `${said} ${snapshotText(saved.snapshot)}` : said);
      dialog.dataset.saved = "1";
    } catch (error) {
      confirm.disabled = false;
      document.getElementById("cfg-review-note").textContent = error.message;
    }
  });
  // The skills table: a box for each harness cell and a select-all box in each harness head. Review sends each box
  // that differs from the page to the preview, with the version of the page; Save sends the same list again.
  const skills = document.querySelector("form.cfg-skills");
  if (skills) {
    const boxes = (harness) => [
      ...skills.querySelectorAll(`input.cfg-switch[data-harness="${harness}"]:not(:disabled)`),
    ];
    const sync = (all) => {
      const open = boxes(all.dataset.harness);
      const on = open.filter((box) => box.checked).length;
      all.disabled = open.length === 0;
      all.checked = open.length > 0 && on === open.length;
      all.indeterminate = on > 0 && on < open.length;
    };
    const heads = [...skills.querySelectorAll("input.cfg-all")];
    for (const all of heads) {
      sync(all);
      all.addEventListener("change", () => {
        for (const box of boxes(all.dataset.harness)) box.checked = all.checked;
        sync(all);
      });
    }
    skills.addEventListener("change", (event) => {
      if (!event.target.matches("input.cfg-switch")) return;
      const all = heads.find((head) => head.dataset.harness === event.target.dataset.harness);
      if (all) sync(all);
    });
    skills.addEventListener("submit", async (event) => {
      event.preventDefault();
      pending = null;
      confirm.hidden = true;
      const changes = [...skills.querySelectorAll("input.cfg-switch:not(:disabled)")]
        .filter((box) => box.checked !== box.defaultChecked)
        .map((box) => ({ skill: box.closest("tr").dataset.skill, harness: box.dataset.harness, on: box.checked }));
      if (changes.length === 0) {
        show("", [], "No box differs from the page. Nothing to review.");
        return;
      }
      const body = { changes, version: skills.dataset.version };
      try {
        const preview = await post("skills/preview", body);
        pending = { action: "skills/save", body };
        confirm.hidden = false;
        confirm.disabled = false;
        show(preview.path, preview.diff, "Nothing changed yet. Save changes each row above; the Pi settings file "
          + "gets a backup copy first.");
      } catch (error) {
        show("", [], error.message);
      }
    });
  }
  document.getElementById("cfg-cancel").addEventListener("click", () => dialog.close());
  // After a save, the page loads again, so each value on it is the one of the file.
  dialog.addEventListener("close", () => {
    pending = null;
    if (dialog.dataset.saved) location.reload();
  });
}
