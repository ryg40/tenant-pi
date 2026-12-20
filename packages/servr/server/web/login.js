"use strict";

const key = document.getElementById("current-password");
const show = document.getElementById("show-key");
show.addEventListener("click", () => {
  const reveal = key.type === "password";
  key.type = reveal ? "text" : "password";
  show.setAttribute("aria-pressed", String(reveal));
});
key.form.addEventListener("submit", () => {
  key.type = "password";
  show.setAttribute("aria-pressed", "false");
});
show.hidden = false;
