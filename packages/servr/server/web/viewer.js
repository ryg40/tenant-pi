// The viewer page of servr: local times, the theme of a Markdown view, and a note when the
// artifact has a new version or is gone. The frame never loads again by itself: the reader would lose the place.
import { localTimes, watch } from "/static/live.js";

const { slug, version } = document.body.dataset;
const note = document.getElementById("note");
const noteText = document.getElementById("note-text");
const reload = document.getElementById("reload");
const frame = document.querySelector("iframe.frame");

localTimes(document);
// The page loads again as a whole, so the bar shows the new facts too.
reload.addEventListener("click", () => location.reload());

// A Markdown view takes the theme of this page (theme.js sets data-theme to one of its eleven names) from the query
// of its address: the server gave the frame the address in data-src and no src. An HTML artifact keeps its own
// colors, and its frame has its address already. When the reader changes the theme, the view gets the new name as a
// message, so it does not load again. The view gets the message at its load too: a change while the view loads does
// not reach it before that. The message goes to a sandboxed page with no origin of its own; it holds the name of the
// theme and no other value. With no data-theme (theme.js did not run), the address has no theme.
const address = frame?.dataset.src;
if (address) {
  const alone = document.querySelector(".nav a.alone");
  const theme = () => document.documentElement.dataset.theme;
  const themed = () => (theme() ? `${address}?theme=${encodeURIComponent(theme())}` : address);
  const send = () => {
    if (theme()) frame.contentWindow?.postMessage({ servrTheme: theme() }, "*");
  };
  frame.addEventListener("load", send);
  frame.src = themed();
  frame.hidden = false;
  if (alone) alone.href = themed();
  document.addEventListener("servr-theme", () => {
    send();
    if (alone) alone.href = themed();
  });
}

watch(`/api/state/${encodeURIComponent(slug)}`, (state) => {
  if (state.artifact === null) {
    noteText.textContent = "This artifact is no longer in the store.";
    reload.hidden = true;
    note.hidden = false;
  } else if (state.artifact && state.artifact.version !== version) {
    noteText.textContent = "A new version is stored.";
    reload.hidden = false;
    note.hidden = false;
  }
});
