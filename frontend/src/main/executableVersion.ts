import { execFile } from "node:child_process";
import { AsyncCache } from "./asyncCache";

const versions = new AsyncCache<string>(30_000);

export function executableVersion(command: string, flag: "-version" | "--version"): Promise<string> {
  const key = JSON.stringify([command, flag, process.env.PATH]);
  return versions.get(key, () => new Promise((resolve, reject) => {
    execFile(command, [flag], { timeout: 5000, windowsHide: true }, (error, stdout, stderr) => {
      if (error) reject(error);
      else resolve((stdout + stderr).trim());
    });
  }));
}
