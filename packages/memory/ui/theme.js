// The theme of the memory viewer: one of the eleven themes of Walkr, Torch Light by default.
//
// The choice is the value of the localStorage key "human-review:theme", the key of Walkr and of the artifactr pages of
// the kit. The viewer runs on the origin of the local server as its section /memory/, so one choice serves each
// section. This file applies the stored value as it is, and the Theme list of the band writes its value as it is: the
// page never replaces the value with another one. An unknown value and no value give Torch Light, and the page writes
// nothing for them. The system setting of the reader does not count. THEMES holds the values of THEMES of
// packages/walkr/src/theme.js of the kit, in the same order.
//
// The page loads this file as a plain script in its head, before its styles: the script runs before the first paint,
// so the page never shows the other theme first. The policy of the page (script-src 'self') allows no inline script.
// The logic is the one of packages/servr/server/web/theme.js.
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
    // A page script can follow this event.
    if (changed) document.dispatchEvent(new CustomEvent("memory-theme", { detail: theme }));
  };
  apply(stored());

  // A change in another tab of this origin, for example in the Walkr page or in the artifactr pages.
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
