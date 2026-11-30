// The theme of the pages of the server origin: one of the eleven themes of Walkr, Torch Light by default.
//
// The choice is the value of the localStorage key "human-review:theme", the key of Walkr (packages/walkr/src/theme.js).
// The Walkr page runs on this origin, so one choice serves both. This file applies the stored value as it is, and the
// Theme list of a page writes its value as it is: a page never replaces the value with another one. An unknown value
// and no value give Torch Light, and the page writes nothing for them. The system setting of the reader does not
// count. THEMES holds the values of THEMES of packages/walkr/src/theme.js, in the same order.
//
// A page loads this file as a plain script in its head, before its styles: the script runs before the first paint,
// so a page never shows the other theme first. The policy of the pages (script-src 'self') allows no inline script.
"use strict";

(() => {
  const KEY = "human-review:theme";
  const THEMES = ["torch-light", "torch-dark", "lavender-light", "lavender-dark", "plum", "night", "day",
    "statue-light", "statue-dark", "light", "dark"];
  const themeOf = (value) => (THEMES.includes(value) ? value : "torch-light");
  const stored = () => {
    try {
      return localStorage.getItem(KEY);
    } catch {
      return null; // a browser that gives a page no storage
    }
  };
  const root = document.documentElement;
  const pickers = () => document.querySelectorAll("select[data-theme-picker]");
  const apply = (value) => {
    const theme = themeOf(value);
    const changed = root.dataset.theme !== theme;
    root.dataset.theme = theme;
    for (const picker of pickers()) picker.value = theme;
    // The page scripts (the previews, the Markdown frame of the viewer) follow this event.
    if (changed) document.dispatchEvent(new CustomEvent("servr-theme", { detail: theme }));
  };
  apply(stored());

  // A change in another tab of this origin, for example in the Walkr page.
  window.addEventListener("storage", (event) => {
    if (event.key === KEY || event.key === null) apply(stored());
  });
  // The Theme list of the band. The list is not in the document yet when this script runs.
  document.addEventListener("DOMContentLoaded", () => {
    for (const picker of pickers()) {
      picker.value = root.dataset.theme;
      picker.closest("label")?.removeAttribute("hidden");
      picker.addEventListener("change", () => {
        const theme = themeOf(picker.value);
        try {
          localStorage.setItem(KEY, theme);
        } catch {
          // The choice holds for this page only.
        }
        apply(theme);
      });
    }
  });
})();
