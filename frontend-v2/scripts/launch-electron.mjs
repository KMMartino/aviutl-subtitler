// Stage + compile Electron, start Vite on 5174, then launch Electron from frontend-v2/.
// Flags: --no-vite  reuse an already running Vite server instead of starting one.
import { spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, "..");
const require = createRequire(import.meta.url);
const devUrl = "http://127.0.0.1:5174";
const reuseVite = process.argv.includes("--no-vite");

function run(script, args) {
  const result = spawnSync(process.execPath, [script, ...args], {
    cwd: root,
    stdio: "inherit",
  });
  if (result.status !== 0) process.exit(result.status ?? 1);
}

function waitForServer(url, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  return new Promise((resolve, reject) => {
    const attempt = () => {
      const request = http.get(url, (response) => {
        response.resume();
        resolve();
      });
      request.on("error", () => {
        if (Date.now() > deadline)
          reject(new Error(`Timed out waiting for ${url}`));
        else setTimeout(attempt, 300);
      });
    };
    attempt();
  });
}

run(path.join(here, "stage-electron.mjs"), []);
fs.rmSync(path.join(root, "dist-electron"), { recursive: true, force: true });
run(path.join(root, "node_modules", "typescript", "bin", "tsc"), [
  "-p",
  "tsconfig.node.json",
]);

let vite = null;
if (!reuseVite) {
  vite = spawn(
    process.execPath,
    [
      path.join(root, "node_modules", "vite", "bin", "vite.js"),
      "--host",
      "127.0.0.1",
      "--port",
      "5174",
      "--strictPort",
    ],
    {
      cwd: root,
      stdio: "inherit",
    },
  );
  vite.on("exit", (code) => {
    if (code) process.exit(code);
  });
}

const stopVite = () => {
  if (vite && !vite.killed) vite.kill();
};

try {
  await waitForServer(devUrl, 60_000);
} catch (error) {
  console.error(String(error));
  stopVite();
  process.exit(1);
}

const env = { ...process.env, VITE_DEV_SERVER_URL: devUrl };
delete env.ELECTRON_RUN_AS_NODE;
const electron = spawn(require("electron"), ["."], {
  cwd: root,
  stdio: "inherit",
  env,
});
electron.on("exit", (code) => {
  stopVite();
  process.exit(code ?? 0);
});
for (const signal of ["SIGINT", "SIGTERM"]) {
  process.on(signal, () => {
    electron.kill();
    stopVite();
  });
}
