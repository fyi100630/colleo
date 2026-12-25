"use strict";
// Colleo's Python, one of its scripts, and Colleo's client: in a checkout what
// the environment names, otherwise what was installed.

const path = require("node:path");
const { app } = require("electron");

module.exports = (script) => {
  if (!app.isPackaged && process.env.COLLEO_APP_PYTHON) {
    return [process.env.COLLEO_APP_PYTHON, path.join(__dirname, "..", script), process.env.COLLEO_APPRUN || ""];
  }
  const root = path.join(path.dirname(process.execPath), "..");
  return [
    path.join(root, "brain", "python", "python.exe"), path.join(__dirname, "app", script),
    path.join(root, "bin", "colleo-windows.exe"),
  ];
};
