"use strict";
// The line above a page in Colleo Browser: what its buttons do, and where the page is.
const { ipcRenderer } = require("electron");

addEventListener("DOMContentLoaded", () => {
  const field = document.querySelector("input");
  for (const b of document.querySelectorAll("button")) b.addEventListener("click", () => ipcRenderer.send("bar", b.id));
  field.addEventListener("keydown", (e) => { if (e.key === "Enter") { ipcRenderer.send("bar", "go", field.value); field.blur(); } });
  ipcRenderer.on("type", () => field.select());
  ipcRenderer.on("at", (_e, { url, back, forward }) => {
    if (document.activeElement !== field) field.value = url;
    document.querySelector("#back").disabled = !back;
    document.querySelector("#forward").disabled = !forward;
  });
});
