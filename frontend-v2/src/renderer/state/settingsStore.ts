import type { AppSettings, EnvStatus, WorkflowConfig, WorkflowName } from "@canon/renderer/lib/types";
import { errorMessage } from "../lib/format";
import { appearanceFromTheme, themeFromAppearance, type Appearance } from "../lib/appearance";
import { createStore } from "./createStore";

type SettingsState = {
  status: "idle" | "loading" | "ready" | "error";
  error: string;
  settings: AppSettings | null;
  configs: Partial<Record<WorkflowName, WorkflowConfig>>;
  configPaths: Partial<Record<WorkflowName, string>>;
  projectRoot: string;
  env: EnvStatus | null;
};

export const settingsStore = createStore<SettingsState>({
  status: "idle",
  error: "",
  settings: null,
  configs: {},
  configPaths: {},
  projectRoot: "",
  env: null,
});

const savedListeners = new Set<() => void>();
/** Fires after AppSettings were persisted; used to recheck provider readiness. */
export function onSettingsSaved(listener: () => void): () => void {
  savedListeners.add(listener);
  return () => savedListeners.delete(listener);
}

const isPlainObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/** Shallow-merges each section so keys the UI doesn't know about survive a save. */
export function mergeWorkflowConfig(base: WorkflowConfig, patch: WorkflowConfig): WorkflowConfig {
  const next: Record<string, unknown> = { ...base };
  for (const [key, value] of Object.entries(patch)) {
    if (value === undefined) continue;
    const existing = next[key];
    next[key] = isPlainObject(existing) && isPlainObject(value) ? { ...existing, ...value } : value;
  }
  return next as WorkflowConfig;
}

export async function refreshEnv(): Promise<void> {
  const { settings } = settingsStore.get();
  if (!settings) return;
  try {
    settingsStore.set({ env: await window.subtitler.getEnvStatus(settings.envFile) });
  } catch {
    settingsStore.set({ env: null });
  }
}

export async function loadSettings(): Promise<void> {
  settingsStore.set({ status: "loading", error: "" });
  try {
    const state = await window.subtitler.getAppState();
    settingsStore.set({
      status: "ready",
      settings: state.settings,
      configs: state.configs,
      configPaths: state.configPaths,
      projectRoot: state.projectRoot,
    });
    await refreshEnv();
  } catch (error) {
    settingsStore.set({ status: "error", error: errorMessage(error) });
  }
}

let saveQueue: Promise<unknown> = Promise.resolve();

/** Saves a partial AppSettings patch on top of the latest persisted settings (serialized). */
export function saveSettings(update: Partial<AppSettings> | ((current: AppSettings) => Partial<AppSettings>)): Promise<void> {
  const run = async () => {
    const current = settingsStore.get().settings;
    if (!current) throw new Error("Settings are not loaded yet.");
    const patch = typeof update === "function" ? update(current) : update;
    const next: AppSettings = { ...current, ...patch };
    await window.subtitler.saveAppSettings(next);
    settingsStore.set({ settings: next });
    if (patch.envFile !== undefined && patch.envFile !== current.envFile) await refreshEnv();
    savedListeners.forEach((listener) => listener());
  };
  const result = saveQueue.then(run, run);
  saveQueue = result.catch(() => undefined);
  return result;
}

export async function saveWorkflowConfig(workflow: WorkflowName, patch: WorkflowConfig): Promise<void> {
  const fresh = await window.subtitler.getWorkflowConfig(workflow);
  const merged = mergeWorkflowConfig(fresh.config, patch);
  await window.subtitler.saveWorkflowConfig(workflow, merged);
  settingsStore.set((state) => ({
    configs: { ...state.configs, [workflow]: merged },
    configPaths: { ...state.configPaths, [workflow]: fresh.path },
  }));
}

export function currentAppearance(settings: AppSettings | null): Appearance {
  return appearanceFromTheme(settings?.theme);
}

export function saveAppearance(appearance: Partial<Appearance>): Promise<void> {
  return saveSettings((current) => ({ theme: themeFromAppearance({ ...currentAppearance(current), ...appearance }) }));
}
