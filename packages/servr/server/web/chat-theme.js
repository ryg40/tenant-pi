// Chatr theme and text-size controller, loaded before styles so the first paint uses the right theme and size.
//
// Themes: the four Chatr themes (torch-light, statue-light, statue-dark, day "Fleet / Soft Day"). With no saved choice,
// or an unknown one, the page starts in Torch Light on each device, like the other pages of servr. The menu item
// "Auto (Phone)" saves the value "auto": the page then follows the light or dark setting of the device, with Torch
// Light in light mode and Statue Dark in dark mode.
// Text size: A-/A+ steps from -1 to 4, defaulting to 1 (+1 step above desktop base, 15.5px body) and saved in
// localStorage. Also registers the minimal no-cache service worker (/chat/sw.js, scope /chat) for Android Chrome PWA
// installability.
"use strict";

(() => {
  const THEME_KEY = "chatr:theme";
  const SIZE_KEY = "chatr:text-size";
  const THEMES = ["torch-light", "statue-light", "statue-dark", "day"];
  const DEFAULT_THEME = "torch-light";
  const MIN_SIZE = -1;
  const MAX_SIZE = 4;
  const DEFAULT_SIZE = 1;
  const root = document.documentElement;
  const darkQuery = typeof window.matchMedia === "function"
    ? window.matchMedia("(prefers-color-scheme: dark)")
    : null;

  const readStore = (key) => {
    try {
      return localStorage.getItem(key);
    } catch {
      return null;
    }
  };
  const writeStore = (key, value) => {
    try {
      localStorage.setItem(key, value);
    } catch {
      // Storage unavailable; setting holds for this page load only.
    }
  };

  const systemTheme = () => (darkQuery && darkQuery.matches ? "statue-dark" : "torch-light");
  const choiceOf = (value) => (value === "auto" || THEMES.includes(value) ? value : DEFAULT_THEME);
  const sizeOf = (raw) => {
    if (raw === null || !/^-?\d+$/.test(raw)) return DEFAULT_SIZE;
    const num = Number.parseInt(raw, 10);
    return num >= MIN_SIZE && num <= MAX_SIZE ? num : DEFAULT_SIZE;
  };

  let currentChoice = choiceOf(readStore(THEME_KEY));
  let currentSize = sizeOf(readStore(SIZE_KEY));

  const syncThemeUI = () => {
    for (const btn of document.querySelectorAll("[data-theme-choice]")) {
      btn.setAttribute("aria-pressed", String(btn.dataset.themeChoice === currentChoice));
    }
  };

  const applyTheme = (choice) => {
    currentChoice = choiceOf(choice);
    const resolved = currentChoice === "auto" ? systemTheme() : currentChoice;
    const changed = root.dataset.theme !== resolved;
    root.dataset.theme = resolved;
    root.dataset.themeChoice = currentChoice;
    syncThemeUI();
    if (changed) document.dispatchEvent(new CustomEvent("servr-theme", { detail: resolved }));
  };

  const syncSizeUI = () => {
    for (const dec of document.querySelectorAll("[data-size-dec]")) {
      dec.disabled = currentSize <= MIN_SIZE;
    }
    for (const inc of document.querySelectorAll("[data-size-inc]")) {
      inc.disabled = currentSize >= MAX_SIZE;
    }
  };

  const applySize = (step) => {
    const clamped = Math.max(MIN_SIZE, Math.min(MAX_SIZE, step));
    currentSize = clamped;
    root.dataset.textSize = String(clamped);
    syncSizeUI();
  };

  applyTheme(currentChoice);
  applySize(currentSize);

  const syncViewportHeight = () => {
    const vv = window.visualViewport;
    const unzoomed = vv && Math.abs((vv.scale || 1) - 1) < 0.01;
    const height = unzoomed ? Math.min(window.innerHeight, Math.round(vv.height)) : window.innerHeight;
    if (height > 0) root.style.setProperty("--chat-vh", `${height}px`);
  };
  syncViewportHeight();
  window.addEventListener("resize", syncViewportHeight);
  window.addEventListener("orientationchange", syncViewportHeight);
  window.addEventListener("pageshow", syncViewportHeight);
  if (window.visualViewport) {
    window.visualViewport.addEventListener("resize", syncViewportHeight);
  }

  if (darkQuery) {
    const onScheme = () => {
      if (currentChoice === "auto") applyTheme("auto");
    };
    if (typeof darkQuery.addEventListener === "function") darkQuery.addEventListener("change", onScheme);
    else if (typeof darkQuery.addListener === "function") darkQuery.addListener(onScheme);
  }

  // Two senders. The browser (isTrusted) reports a change in another tab or a cleared storage: read the storage, because
  // such an event can arrive after a newer choice of this tab. The app menu of this page (HeadControls.svelte) sends the
  // value in the event: the storage does not have it when the browser refused to save it.
  window.addEventListener("storage", (event) => {
    const valueOf = (key) => (event.isTrusted ? null : event.newValue) ?? readStore(key);
    if (event.key === THEME_KEY || event.key === null) applyTheme(valueOf(THEME_KEY));
    if (event.key === SIZE_KEY || event.key === null) applySize(sizeOf(valueOf(SIZE_KEY)));
  });

  document.addEventListener("DOMContentLoaded", () => {
    syncThemeUI();
    syncSizeUI();

    for (const dec of document.querySelectorAll("[data-size-dec]")) {
      dec.addEventListener("click", () => {
        const next = Math.max(MIN_SIZE, currentSize - 1);
        writeStore(SIZE_KEY, String(next));
        applySize(next);
      });
    }
    for (const inc of document.querySelectorAll("[data-size-inc]")) {
      inc.addEventListener("click", () => {
        const next = Math.min(MAX_SIZE, currentSize + 1);
        writeStore(SIZE_KEY, String(next));
        applySize(next);
      });
    }

    const menu = document.getElementById("chat-theme-menu");
    const toggle = document.querySelector("[data-theme-toggle]");
    if (menu && toggle) {
      // A running server can still send the old menu markup with this script.
      const native = "popover" in HTMLElement.prototype
        && menu.hasAttribute("popover") && toggle.hasAttribute("popovertarget");
      const closeMenu = () => {
        if (native) menu.hidePopover();
        else {
          menu.hidden = true;
          toggle.setAttribute("aria-expanded", "false");
        }
      };

      if (native) {
        menu.hidden = false;
      } else {
        menu.removeAttribute("popover");
        toggle.removeAttribute("popovertarget");
        toggle.setAttribute("aria-expanded", "false");
        toggle.addEventListener("click", (event) => {
          event.stopPropagation();
          menu.hidden = !menu.hidden;
          toggle.setAttribute("aria-expanded", String(!menu.hidden));
        });
        document.addEventListener("click", (event) => {
          if (!menu.hidden && !menu.contains(event.target) && !toggle.contains(event.target)) closeMenu();
        });
        document.addEventListener("keydown", (event) => {
          if (event.key === "Escape" && !menu.hidden) {
            closeMenu();
            toggle.focus();
          }
        });
      }
      for (const btn of menu.querySelectorAll("[data-theme-choice]")) {
        btn.addEventListener("click", () => {
          const picked = choiceOf(btn.dataset.themeChoice);
          writeStore(THEME_KEY, picked);
          applyTheme(picked);
          closeMenu();
        });
      }
    }

    if ("serviceWorker" in navigator && document.querySelector('link[rel="manifest"]')) {
      navigator.serviceWorker.register("/chat/sw.js", { scope: "/chat" }).catch(() => {});
    }
  });
})();
