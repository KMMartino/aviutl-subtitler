import type { AutoEditPreflightResult } from "@canon/renderer/lib/types";

export type ProviderKey = "codex_cli" | "qwen" | "perplexity" | "ffmpeg";
export type Tone = "ok" | "warn" | "danger" | "info" | "neutral";
export const providerKeys: ProviderKey[] = ["codex_cli", "qwen", "perplexity", "ffmpeg"];

export type ProviderView = {
  key: string;
  status: string;
  detail: string;
  remediation: string;
  tone: Tone;
};

export function toneForStatus(status: string): Tone {
  const value = status.trim().toLowerCase();
  if (["ready", "ok", "available", "configured", "verified"].includes(value)) return "ok";
  if (/(unavailable|missing|error|fail|invalid|blocked|unauthenticated|not_)/.test(value)) return "danger";
  if (!value) return "neutral";
  return "warn";
}

export function providerView(result: AutoEditPreflightResult | null, key: string): ProviderView | null {
  const entry = result?.providers[key];
  if (!entry) return null;
  return { key, status: entry.status, detail: entry.detail, remediation: entry.remediation, tone: toneForStatus(entry.status) };
}

export type ReadinessSummary = { ready: boolean; blocking: ProviderView[] };

/** Providers that need attention, including backend entries beyond the four pills (e.g. configuration). */
export function summarizeReadiness(result: AutoEditPreflightResult | null): ReadinessSummary {
  if (!result) return { ready: false, blocking: [] };
  const blocking = Object.keys(result.providers)
    .map((key) => providerView(result, key))
    .filter((view): view is ProviderView => view !== null && view.tone !== "ok");
  return { ready: result.ready, blocking };
}
