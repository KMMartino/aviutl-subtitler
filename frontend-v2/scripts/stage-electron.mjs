// Copies the canonical Electron main/preload/shared sources verbatim from ../frontend
// into .staged/src so frontend-v2 compiles against the same IPC contract without
// duplicating or modifying frontend/.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, "..");
const canonical = path.resolve(root, "..", "frontend", "src");
const staged = path.join(root, ".staged", "src");

const entries = [
  ["main", "main"],
  ["preload", "preload"],
  ["shared", "shared"],
  ["shared.d.ts", "shared.d.ts"],
  [
    path.join("renderer", "lib", "types.ts"),
    path.join("renderer", "lib", "types.ts"),
  ],
];

const isTest = (name) => /\.test\.[cm]?[jt]sx?$/.test(name);

function copyEntry(from, to) {
  const stat = fs.statSync(from);
  if (stat.isDirectory()) {
    fs.mkdirSync(to, { recursive: true });
    for (const name of fs.readdirSync(from)) {
      if (isTest(name)) continue;
      copyEntry(path.join(from, name), path.join(to, name));
    }
    return;
  }
  fs.mkdirSync(path.dirname(to), { recursive: true });
  fs.copyFileSync(from, to);
}

if (!fs.existsSync(canonical)) {
  console.error(`Canonical frontend sources not found at ${canonical}`);
  process.exit(1);
}

fs.rmSync(path.join(root, ".staged"), { recursive: true, force: true });
for (const [source, target] of entries)
  copyEntry(path.join(canonical, source), path.join(staged, target));
console.log(
  `Staged canonical Electron sources into ${path.relative(process.cwd(), staged) || staged}`,
);
