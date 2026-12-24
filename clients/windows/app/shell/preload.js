"use strict";
// The pages say things the way they do in a WebKit view; here that goes to main.js.
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("webkit", {
  messageHandlers: { colleo: { postMessage: (value) => ipcRenderer.send("said", value) } },
});
