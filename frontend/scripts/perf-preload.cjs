const { contextBridge, ipcRenderer } = require("electron");
contextBridge.exposeInMainWorld("listenLogs", (callback) => {
  ipcRenderer.on("perf:log", (_, text) => callback(text));
});
contextBridge.exposeInMainWorld("validateTitle", (update) =>
  ipcRenderer.invoke("perf:title", update),
);
