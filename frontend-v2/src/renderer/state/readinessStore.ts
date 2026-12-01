import type { AutoEditPreflightResult } from "@canon/renderer/lib/types";
import { errorMessage } from "../lib/format";
import { createStore } from "./createStore";
import { onSettingsSaved, settingsStore } from "./settingsStore";

export type ReadinessState = {
  status: "idle" | "checking" | "ready" | "attention" | "error";
  result: AutoEditPreflightResult | null;
  error: string;
  checkedAt: number | null;
};

export const readinessStore = createStore<ReadinessState>({ status: "idle", result: null, error: "", checkedAt: null });

let inflight = 0;

/** Runs the Auto-Edit preflight, honoring the configured Codex home override. */
export async function recheckReadiness(): Promise<void> {
  const ticket = ++inflight;
  readinessStore.set({ status: "checking", error: "" });
  try {
    const codexHome = settingsStore.get().settings?.codexHome?.trim();
    const result = await window.subtitler.preflightAutoEdit(codexHome ? { codexHome } : undefined);
    if (ticket !== inflight) return;
    readinessStore.set({ status: result.ready ? "ready" : "attention", result, error: "", checkedAt: Date.now() });
  } catch (error) {
    if (ticket !== inflight) return;
    readinessStore.set({ status: "error", result: null, error: errorMessage(error), checkedAt: Date.now() });
  }
}

/** Starts automatic rechecks (mount, window focus, Settings save). Returns a disposer. */
export function startReadiness(): () => void {
  void recheckReadiness();
  const onFocus = () => {
    if (readinessStore.get().status !== "checking") void recheckReadiness();
  };
  window.addEventListener("focus", onFocus);
  const offSaved = onSettingsSaved(() => void recheckReadiness());
  return () => {
    window.removeEventListener("focus", onFocus);
    offSaved();
  };
}

export const needsAttention = (state: ReadinessState): boolean => state.status === "attention" || state.status === "error";
