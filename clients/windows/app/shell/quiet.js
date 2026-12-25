"use strict";
// Nothing of Chromium's own goes to the network: no components, no field trials, no word lists.

const { app } = require("electron");

function quiet() { // before the app is ready
  for (const off of ["disable-component-update", "disable-background-networking", "disable-domain-reliability", "no-pings"]) app.commandLine.appendSwitch(off);
}

function noWordLists(session) {
  session.setSpellCheckerEnabled(false);
  session.setSpellCheckerDictionaryDownloadURL("http://127.0.0.1:9/"); // it asks Google for word lists even so
}

module.exports = { quiet, noWordLists };
