// Both lists use the same write request. Only the main list loads the preview code.
import { localTimes } from "/static/live.js";

// A button with data-confirm (Delete) sends its write only on a second click within ARM_MS. The first click arms
// it and shows the data-confirm text; the time limit, or a click elsewhere, disarms it. A second click sooner than
// CONFIRM_MIN_MS after the first writes nothing and keeps the arm, so a double tap does not delete.
const ARM_MS = 4000;
const CONFIRM_MIN_MS = 500;
const disarm = (button) => {
  if (!button.dataset.label) return;
  clearTimeout(Number(button.dataset.timer));
  button.textContent = button.dataset.label;
  delete button.dataset.label;
  delete button.dataset.timer;
  delete button.dataset.since;
};
const armed = (button) => {
  if (!button.dataset.confirm) return true;
  if (button.dataset.label) return performance.now() - Number(button.dataset.since) >= CONFIRM_MIN_MS;
  button.dataset.label = button.textContent;
  button.dataset.since = String(performance.now());
  button.textContent = button.dataset.confirm;
  button.dataset.timer = String(setTimeout(() => disarm(button), ARM_MS));
  return false;
};
document.addEventListener("click", (event) => {
  for (const button of document.querySelectorAll("button.row-action[data-label]")) {
    if (!button.contains(event.target)) disarm(button);
  }
}, true);

// `action` names the write of a button without data-action. `done(slug, row, action)` runs after the write.
export const bindAction = (table, action, done) => {
  const note = document.getElementById("note");
  table.addEventListener("click", async (event) => {
    const button = event.target.closest("button.row-action");
    if (!button || button.disabled || !armed(button)) return;
    const name = button.dataset.action || action;
    const row = button.closest("tr");
    disarm(button);
    button.disabled = true;
    note.hidden = true;
    try {
      // Send the page origin for this write, even with the no-referrer policy of the page.
      const reply = await fetch(`/api/${name}/${encodeURIComponent(row.dataset.slug)}`, {
        method: "POST", mode: "same-origin", referrerPolicy: "same-origin", redirect: "error",
        headers: { "Content-Type": "application/json" }, body: "{}",
      });
      if (!reply.ok) {
        const data = await reply.json().catch(() => null);
        throw new Error(data?.error?.message || `The server answered ${reply.status}.`);
      }
      done(row.dataset.slug, row, name);
    } catch (error) {
      note.textContent = error.message;
      note.hidden = false;
      button.disabled = false;
    }
  });
  table.classList.add("actions-ready");
};

const archive = document.getElementById("archive");
if (archive) {
  localTimes(archive);
  // A restore and a delete both take the row out of this list.
  bindAction(archive, "restore", (_, row) => {
    row.remove();
    const count = archive.tBodies[0].rows.length;
    document.getElementById("archive-count").textContent = `${count} archived`;
    archive.hidden = count === 0;
    document.getElementById("empty").hidden = count !== 0;
  });
}
