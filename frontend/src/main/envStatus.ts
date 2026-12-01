import fs from "node:fs";
import path from "node:path";
import type { EnvStatus } from "../renderer/lib/types";

const trackedKeys = ["OPENAI_API_KEY", "GEMINI_API_KEY", "DASHSCOPE_API_KEY", "PERPLEXITY_API_KEY"] as const;
const allowedWriteKeys = new Set<string>([...trackedKeys, "DASHSCOPE_BASE_URL"]);

export function getEnvStatus(envFile: string): EnvStatus {
  if (!envFile || !fs.existsSync(envFile)) {
    return {
      exists: false,
      keysPresent: {
        OPENAI_API_KEY: false,
        GEMINI_API_KEY: false,
        DASHSCOPE_API_KEY: false,
        PERPLEXITY_API_KEY: false
      }
    };
  }
  const parsed = parseEnvKeys(fs.readFileSync(envFile, "utf8"));
  return {
    exists: true,
    keysPresent: {
      OPENAI_API_KEY: parsed.has("OPENAI_API_KEY"),
      GEMINI_API_KEY: parsed.has("GEMINI_API_KEY"),
      DASHSCOPE_API_KEY: parsed.has("DASHSCOPE_API_KEY"),
      PERPLEXITY_API_KEY: parsed.has("PERPLEXITY_API_KEY")
    }
  };
}

export function saveEnvKeys(envFile: string, updates: Record<string, string>): EnvStatus {
  if (!envFile || !envFile.trim()) {
    throw new Error("Environment file path is required.");
  }
  const cleanUpdates = new Map<string, string>();
  for (const [rawKey, rawVal] of Object.entries(updates)) {
    const key = rawKey.trim();
    if (!allowedWriteKeys.has(key)) continue;
    cleanUpdates.set(key, String(rawVal ?? "").replace(/[\r\n]+/g, "").trim());
  }
  const dir = path.dirname(envFile);
  if (dir) fs.mkdirSync(dir, { recursive: true });
  const existingLines = fs.existsSync(envFile) ? fs.readFileSync(envFile, "utf8").split(/\r?\n/) : [];
  const handled = new Set<string>();
  const nextLines: string[] = [];
  for (const rawLine of existingLines) {
    const trimmed = rawLine.trim();
    if (!trimmed || trimmed.startsWith("#") || !trimmed.includes("=")) {
      nextLines.push(rawLine);
      continue;
    }
    const key = trimmed.split("=", 1)[0].trim();
    if (!cleanUpdates.has(key)) {
      nextLines.push(rawLine);
      continue;
    }
    handled.add(key);
    const nextVal = cleanUpdates.get(key) ?? "";
    if (nextVal) nextLines.push(`${key}=${nextVal}`);
  }
  for (const [key, value] of cleanUpdates.entries()) {
    if (!handled.has(key) && value) nextLines.push(`${key}=${value}`);
  }
  const body = nextLines.filter((line, idx, arr) => !(idx === arr.length - 1 && line === "")).join("\n");
  fs.writeFileSync(envFile, body ? `${body}\n` : "", "utf8");
  return getEnvStatus(envFile);
}

export function parseEnvKeys(text: string): Set<string> {
  const keys = new Set<string>();
  for (const rawLine of text.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith("#") || !line.includes("=")) continue;
    const [rawKey, ...rest] = line.split("=");
    const key = rawKey.trim();
    const value = rest.join("=").trim().replace(/^['"]|['"]$/g, "");
    if (trackedKeys.includes(key as (typeof trackedKeys)[number]) && value) {
      keys.add(key);
    }
  }
  return keys;
}
