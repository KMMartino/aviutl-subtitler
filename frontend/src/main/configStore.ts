import fs from "node:fs";
import path from "node:path";
import type { AppSettings, AppState, WorkflowConfig, WorkflowName } from "../renderer/lib/types";
import { workflows } from "../shared/workflowCatalog";
import { APPROVED_MODELS, hostedCleanupTuning, isHostedModelApproved, recommendedFallbackTranscription } from "../shared/hostedModelCatalog";
import { isAppLocale } from "../shared/i18n";
import { defaultPythonPath } from "./python";
import { runtimePaths, type RuntimePaths } from "./paths";

const legacyUserDataDirName = "subtitler-frontend";
const settingsSchemaVersion = 4;
const remoteAlignmentModel = "MahmoudAshraf/mms-300m-1130-forced-aligner";
const appStateMarkers = ["settings.json", "settings.json.bak", "configs", ".env", "glossary.txt", "tools", "models", "python"];

export function stateRoot(paths = runtimePaths()): string {
  return paths.stateRoot;
}

export function configsRoot(paths = runtimePaths()): string {
  return paths.userConfigRoot;
}

export function settingsPath(paths = runtimePaths()): string {
  return path.join(paths.stateRoot, "settings.json");
}

export function defaultSettings(paths = runtimePaths()): AppSettings {
  return {
    schemaVersion: settingsSchemaVersion,
    appLocale: "en",
    pythonPath: defaultPythonPath(paths),
    envFile: paths.envFile,
    codexHome: "",
    lastInputPath: "",
    lastOutputDir: "",
    lastSidecarDir: "",
    selectedWorkflow: "local",
    sidecarsEnabled: true,
    theme: "graphite",
    modelsDirectory: paths.userModelsRoot,
    localModelProfile: "16gb-gpu-gemma",
    llamaBackend: "vulkan",
    ffmpegMode: "auto",
    ytDlpDenoPath: "",
    ytDlpCookiesBrowser: "",
    ytDlpCookiesProfile: "",
    modelDownloadMode: "direct",
    alignmentModel: remoteAlignmentModel,
    alignmentOfflineModelCache: false,
    cutSilenceEncoderPreset: "unconfigured",
    silencePreviewHeight: 360,
    silencePreviewFps: 8,
  };
}

export function ensureFrontendState(paths = runtimePaths()): void {
  migrateLegacyStateRoot(paths);
  fs.mkdirSync(configsRoot(paths), { recursive: true });
  if (!fs.existsSync(paths.envFile)) {
    fs.writeFileSync(paths.envFile, "", "utf8");
  }
  for (const workflow of workflows) {
    const userPath = workflowConfigPath(workflow, paths);
    if (!fs.existsSync(userPath)) {
      fs.copyFileSync(path.join(paths.bundledConfigRoot, `${workflow}.json`), userPath);
    }
  }
  if (!fs.existsSync(settingsPath(paths))) {
    atomicWriteJson(settingsPath(paths), defaultSettings(paths));
  }
  migrateBrollAnalysisDefault(paths);
  migrateHostedDefaults(paths);
  migrateEditorialModels(paths);
  rewriteLegacyUserDataPaths(paths);
}

export function loadAppState(paths = runtimePaths()): AppState {
  ensureFrontendState(paths);
  const settings = migrateAndValidateSettings(readRecoverableJson(settingsPath(paths)), paths);
  if (settings.localModelProfile === "14gb-gpu-gemma") {
    settings.localModelProfile = "12gb-gpu-gemma";
    atomicWriteJson(settingsPath(paths), settings);
  }
  const configs = Object.fromEntries(
    workflows.map((workflow) => {
      const current = readWorkflowConfig(workflow, paths);
      const shared = withSharedAlignment(current, settings);
      if (JSON.stringify(current) !== JSON.stringify(shared)) atomicWriteJson(workflowConfigPath(workflow, paths), shared);
      return [workflow, shared];
    })
  ) as Record<WorkflowName, WorkflowConfig>;
  const configPaths = Object.fromEntries(
    workflows.map((workflow) => [workflow, workflowConfigPath(workflow, paths)])
  ) as Record<WorkflowName, string>;
  return { settings, configs, configPaths, projectRoot: paths.appResourceRoot };
}

export function saveAppSettings(settings: AppSettings, paths = runtimePaths()): void {
  ensureFrontendState(paths);
  atomicWriteJson(settingsPath(paths), validateSettings(settings, paths));
}

export function resetFrontendState(paths = runtimePaths()): AppState {
  const suffix = `.invalid-${Date.now()}`;
  for (const file of [settingsPath(paths), ...workflows.map((workflow) => workflowConfigPath(workflow, paths))]) {
    if (fs.existsSync(file)) fs.renameSync(file, `${file}${suffix}`);
    fs.rmSync(`${file}.bak`, { force: true });
  }
  return loadAppState(paths);
}

export function workflowConfigPath(workflow: WorkflowName, paths = runtimePaths()): string {
  if (!workflows.includes(workflow)) throw new Error("Invalid workflow name.");
  return path.join(configsRoot(paths), `${workflow}.json`);
}

export function readWorkflowConfig(workflow: WorkflowName, paths = runtimePaths()): WorkflowConfig {
  ensureFrontendState(paths);
  return validateWorkflowConfig(readRecoverableJson(workflowConfigPath(workflow, paths)), workflow);
}

export function saveWorkflowConfig(workflow: WorkflowName, config: WorkflowConfig, paths = runtimePaths()): void {
  ensureFrontendState(paths);
  atomicWriteJson(workflowConfigPath(workflow, paths), validateWorkflowConfig(config, workflow));
}

export function saveActiveAlignmentModel(model: string, offlineModelCache: boolean, paths = runtimePaths()): void {
  const state = loadAppState(paths);
  saveAppSettings({ ...state.settings, alignmentModel: model, alignmentOfflineModelCache: offlineModelCache }, paths);
  for (const workflow of workflows) {
    saveWorkflowConfig(workflow, withAlignmentModel(state.configs[workflow], model, offlineModelCache), paths);
  }
}

export function withAlignmentModel(config: WorkflowConfig, model: string, offlineModelCache: boolean): WorkflowConfig {
  return {
    ...config,
    alignment: {
      ...(config.alignment ?? {}),
      model,
      offline_model_cache: offlineModelCache,
    },
  };
}

export function glossaryPath(paths = runtimePaths()): string {
  return paths.glossaryFile;
}

export function readGlossary(paths = runtimePaths()): string {
  const file = glossaryPath(paths);
  return fs.existsSync(file) ? fs.readFileSync(file, "utf8") : "";
}

export function saveGlossary(text: string, paths = runtimePaths()): void {
  fs.mkdirSync(path.dirname(glossaryPath(paths)), { recursive: true });
  fs.writeFileSync(glossaryPath(paths), text, "utf8");
}

export function importGlossary(sourcePath: string, paths = runtimePaths()): string {
  const destination = glossaryPath(paths);
  fs.mkdirSync(path.dirname(destination), { recursive: true });
  fs.copyFileSync(sourcePath, destination);
  return readGlossary(paths);
}

function readJson<T>(file: string): T {
  return JSON.parse(fs.readFileSync(file, "utf8")) as T;
}

function atomicWriteJson(file: string, value: unknown): void {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const temporary = `${file}.${process.pid}.tmp`;
  const backup = `${file}.bak`;
  try {
    fs.writeFileSync(temporary, `${JSON.stringify(value, null, 2)}\n`, "utf8");
    if (fs.existsSync(file)) fs.copyFileSync(file, backup);
    fs.renameSync(temporary, file);
  } finally {
    fs.rmSync(temporary, { force: true });
  }
}

function readRecoverableJson(file: string): unknown {
  try {
    return readJson<unknown>(file);
  } catch (primaryError) {
    const backup = `${file}.bak`;
    try {
      const recovered = readJson<unknown>(backup);
      restorePrimaryJson(file, recovered);
      return recovered;
    } catch {
      const message = primaryError instanceof Error ? primaryError.message : String(primaryError);
      throw new Error(`Could not load ${file}. The file and its backup are invalid. Reset or restore this state file. (${message})`);
    }
  }
}

function restorePrimaryJson(file: string, value: unknown): void {
  const temporary = `${file}.${process.pid}.recovery.tmp`;
  try {
    fs.writeFileSync(temporary, `${JSON.stringify(value, null, 2)}\n`, "utf8");
    fs.renameSync(temporary, file);
  } finally {
    fs.rmSync(temporary, { force: true });
  }
}

function isObject(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function validateSettings(value: unknown, paths: RuntimePaths): AppSettings {
  if (!isObject(value)) throw new Error("Settings must be a JSON object.");
  const defaults = defaultSettings(paths);
  const merged = { ...defaults, ...value } as Record<string, unknown>;
  if (!workflows.includes(merged.selectedWorkflow as WorkflowName)) throw new Error("Settings contain an invalid workflow.");
  if (!isAppLocale(merged.appLocale)) throw new Error("Settings contain an invalid application language.");
  if (!["paper", "sage", "sky", "rose", "graphite", "forest", "midnight", "plum"].includes(String(merged.theme))) throw new Error("Settings contain an invalid theme.");
  if (!["vulkan", "cuda-12"].includes(String(merged.llamaBackend))) throw new Error("Settings contain an invalid llama backend.");
  if (!["auto", "managed", "path"].includes(String(merged.ffmpegMode))) throw new Error("Settings contain an invalid FFmpeg mode.");
  if (!["direct", "huggingface"].includes(String(merged.modelDownloadMode))) throw new Error("Settings contain an invalid model download mode.");
  if (!["unconfigured", "hevc-amf-cqp21", "hevc-nvenc-qp21", "hevc-qsv-q21", "libx265-crf21"].includes(String(merged.cutSilenceEncoderPreset))) throw new Error("Settings contain an invalid Cut silence encoder.");
  if (![240, 360, 480, 720].includes(Number(merged.silencePreviewHeight))) throw new Error("Settings contain an invalid silence preview height.");
  if (![4, 8, 12, 24].includes(Number(merged.silencePreviewFps))) throw new Error("Settings contain an invalid silence preview frame rate.");
  for (const key of ["pythonPath", "envFile", "codexHome", "lastInputPath", "lastOutputDir", "lastSidecarDir", "modelsDirectory", "localModelProfile", "alignmentModel", "ytDlpDenoPath", "ytDlpCookiesProfile"] as const) {
    if (typeof merged[key] !== "string") throw new Error(`Settings field ${key} must be a string.`);
  }
  if (!["", "brave", "chrome", "chromium", "edge", "firefox", "opera", "safari", "vivaldi", "whale"].includes(String(merged.ytDlpCookiesBrowser ?? ""))) {
    throw new Error("Settings contain an invalid yt-dlp cookies browser.");
  }
  for (const key of ["sidecarsEnabled", "alignmentOfflineModelCache"] as const) {
    if (typeof merged[key] !== "boolean") throw new Error(`Settings field ${key} must be a boolean.`);
  }
  return { ...merged, schemaVersion: settingsSchemaVersion } as AppSettings;
}

function migrateAndValidateSettings(value: unknown, paths: RuntimePaths): AppSettings {
  if (!isObject(value)) return validateSettings(value, paths);
  const migrated = { ...value };
  if (typeof migrated.alignmentModel !== "string") {
    let legacySelection: { model: string; offline: boolean } | undefined;
    for (const workflow of workflows) {
      const file = workflowConfigPath(workflow, paths);
      if (!fs.existsSync(file)) continue;
      try {
        const config = readRecoverableJson(file);
        if (isObject(config) && isObject(config.alignment) && typeof config.alignment.model === "string") {
          const candidate = { model: config.alignment.model, offline: config.alignment.offline_model_cache === true };
          if (!legacySelection || candidate.offline || candidate.model !== remoteAlignmentModel) legacySelection = candidate;
          if (candidate.offline) break;
        }
      } catch { /* surfaced when configs are loaded */ }
    }
    if (legacySelection) {
      migrated.alignmentModel = legacySelection.model;
      migrated.alignmentOfflineModelCache = legacySelection.offline;
    }
  }
  const settings = validateSettings(migrated, paths);
  if (JSON.stringify(settings) !== JSON.stringify(value)) atomicWriteJson(settingsPath(paths), settings);
  return settings;
}

function validateWorkflowConfig(value: unknown, workflow: WorkflowName): WorkflowConfig {
  if (!isObject(value)) throw new Error(`${workflow} configuration must be a JSON object.`);
  if (!isJsonValue(value)) throw new Error(`${workflow} configuration contains an unsupported or non-finite value.`);
  for (const section of ["workflow", "audio", "backend", "cleanup", "diagnostics", "cost", "additional_settings", "alignment", "vad", "subtitles", "exo"]) {
    if (value[section] !== undefined && !isObject(value[section])) throw new Error(`${workflow}.${section} must be a JSON object.`);
  }
  return value as WorkflowConfig;
}

function isJsonValue(value: unknown): boolean {
  if (value === null || typeof value === "string" || typeof value === "boolean") return true;
  if (typeof value === "number") return Number.isFinite(value);
  if (Array.isArray(value)) return value.every(isJsonValue);
  return isObject(value) && Object.values(value).every(isJsonValue);
}

function withSharedAlignment(config: WorkflowConfig, settings: AppSettings): WorkflowConfig {
  return withAlignmentModel(config, settings.alignmentModel, settings.alignmentOfflineModelCache);
}

function migrateLegacyStateRoot(paths: RuntimePaths): void {
  if (!isSubUtlStateRoot(paths)) return;
  const legacyRoot = legacyStateRoot(paths);
  if (!fs.existsSync(legacyRoot)) return;
  if (!fs.existsSync(paths.stateRoot)) {
    fs.renameSync(legacyRoot, paths.stateRoot);
    return;
  }

  // Electron creates cache and Chromium-internal entries before application
  // state is loaded. Those entries alone must not suppress legacy migration.
  // Any actual SubUtl marker makes the destination authoritative.
  if (appStateMarkers.some((marker) => fs.existsSync(path.join(paths.stateRoot, marker)))) return;

  const legacyEntries = fs.readdirSync(legacyRoot);
  const collisions = legacyEntries.filter((entry) => fs.existsSync(path.join(paths.stateRoot, entry)));
  if (collisions.length > 0) {
    // Preflight all targets so a collision cannot produce a partial migration.
    throw new Error(`Could not migrate legacy SubUtl state because destination entries already exist: ${collisions.join(", ")}`);
  }
  for (const entry of legacyEntries) {
    fs.renameSync(path.join(legacyRoot, entry), path.join(paths.stateRoot, entry));
  }
  fs.rmdirSync(legacyRoot);
}

function rewriteLegacyUserDataPaths(paths: RuntimePaths): void {
  if (!isSubUtlStateRoot(paths)) return;
  const legacyRoot = legacyStateRoot(paths);
  const files = [
    settingsPath(paths),
    ...workflows.map((workflow) => workflowConfigPath(workflow, paths)),
  ];
  for (const file of files) {
    if (!fs.existsSync(file)) continue;
    const current = readRecoverableJson(file);
    const rewritten = rewriteStrings(current, legacyRoot, paths.stateRoot);
    if (JSON.stringify(rewritten) !== JSON.stringify(current)) {
      atomicWriteJson(file, rewritten);
    }
  }
}

function migrateEditorialModels(paths: RuntimePaths): void {
  const marker = path.join(paths.stateRoot, "editorial-gpt6-defaults-v2.json");
  if (fs.existsSync(marker)) return;
  const file = workflowConfigPath("hosted-long-stream", paths);
  const config = validateWorkflowConfig(readRecoverableJson(file), "hosted-long-stream");
  const editorial = config.editorial as Record<string, unknown> | undefined;
  const replacements: Record<string, string> = {
    "gpt-5.6-luna": "gpt-6-luna",
    "gpt-5.6-terra": "gpt-6-sol",
    "gpt-5.6-sol": "gpt-6-sol",
  };
  if (editorial) {
    for (const key of ["analysis_model", "director_model", "collection_model", "cutting_model", "escalation_model", "recommendation_model", "narration_model", "subtitle_cleanup_model"]) {
      const model = editorial[key];
      if (typeof model === "string" && replacements[model]) editorial[key] = replacements[model];
    }
    if (!editorial.analysis_model) editorial.analysis_model = "gpt-6-luna";
    atomicWriteJson(file, config);
  }
  atomicWriteJson(marker, { complete: true });
}

function migrateBrollAnalysisDefault(paths: RuntimePaths): void {
  const marker = path.join(paths.stateRoot, "broll-gpt6-luna-default-v1.json");
  if (fs.existsSync(marker)) return;
  const file = workflowConfigPath("hosted", paths);
  const config = validateWorkflowConfig(readRecoverableJson(file), "hosted");
  const broll = config.broll as Record<string, unknown> | undefined;
  if (broll && (broll.analysis_model === "gpt-5.6-terra" || broll.analysis_model === "gpt-5.6-luna")) {
    broll.analysis_model = "gpt-6-luna";
    atomicWriteJson(file, config);
  }
  atomicWriteJson(marker, { complete: true });
}

function migrateHostedDefaults(paths: RuntimePaths): void {
  for (const workflow of ["hosted", "hosted-long-stream"] as const) {
    const file = workflowConfigPath(workflow, paths);
    if (!fs.existsSync(file)) continue;
    const config = validateWorkflowConfig(readRecoverableJson(file), workflow);
    // Partial/user-authored fixtures and forward-compatible configs may omit
    // hosted backend settings entirely; there is nothing to migrate in them.
    if (!config.backend) continue;
    let changed = false;
    if (workflow === "hosted-long-stream" && config.backend.transcription_workers === 2) {
      config.backend.transcription_workers = 4;
      changed = true;
    }
    const primaryProvider = config.backend.transcriber;
    const primaryModel = String(config.backend.transcription_model ?? "");
    const primarySupported = (
      (primaryProvider === "openai" || primaryProvider === "gemini" || primaryProvider === "dashscope")
      && isHostedModelApproved(primaryProvider, primaryModel, "transcription")
    );
    const fallbackProvider = config.backend.fallback_transcriber;
    const fallbackModel = String(config.backend.fallback_transcription_model ?? "");
    const fallbackConfigured = Boolean(fallbackProvider || fallbackModel);
    const fallbackSupported = (
      (fallbackProvider === "openai" || fallbackProvider === "gemini" || fallbackProvider === "dashscope")
      && isHostedModelApproved(fallbackProvider, fallbackModel, "transcription")
    );
    const legacyGeminiDefault = (
      primaryProvider === "gemini"
      && primaryModel === APPROVED_MODELS.gemini
      && (!fallbackSupported || (
        fallbackProvider === "gemini"
        && fallbackModel === APPROVED_MODELS.gemini31Pro
      ))
    );
    const oldHostedDefaultCleanup = (
      config.cleanup?.backend === "openai"
      && config.cleanup.api_model === APPROVED_MODELS.openaiCleanup
      && (config.cleanup.window_subtitles === 8 || config.cleanup.window_subtitles === 256 || config.cleanup.window_subtitles === undefined)
    );
    const previousOverallDefaultCleanup = (
      config.cleanup?.backend === "openai"
      && config.cleanup.api_model === APPROVED_MODELS.openaiCleanup56Luna
      && (config.cleanup.reasoning_effort === "low" || config.cleanup.reasoning_effort === undefined)
    );
    const previousOverallDefault = (
      primaryProvider === "openai"
      && primaryModel === APPROVED_MODELS.openaiTranscriptionGpt
      && (oldHostedDefaultCleanup || previousOverallDefaultCleanup)
      && (!fallbackConfigured || (
        fallbackProvider === "openai"
        && fallbackModel === APPROVED_MODELS.openaiTranscriptionGpt
      ))
    );
    if (!primarySupported || legacyGeminiDefault || previousOverallDefault) {
      config.backend.transcriber = "gemini";
      config.backend.transcription_model = APPROVED_MODELS.gemini38Flash;
      config.backend.fallback_transcriber = "openai";
      config.backend.fallback_transcription_model = APPROVED_MODELS.openaiTranscriptionGpt;
      changed = true;
    } else if (fallbackConfigured && !fallbackSupported) {
      const fallback = recommendedFallbackTranscription(primaryProvider === "dashscope" ? "dashscope" : primaryProvider === "gemini" ? "gemini" : "openai", primaryModel);
      config.backend.fallback_transcriber = fallback.provider;
      config.backend.fallback_transcription_model = fallback.model;
      changed = true;
    }
    if (legacyGeminiDefault && oldHostedDefaultCleanup && config.cleanup?.skip_final_review === true) {
      config.cleanup.skip_final_review = false;
      changed = true;
    }
    if ((oldHostedDefaultCleanup || previousOverallDefaultCleanup) && config.cleanup) {
      config.cleanup.api_model = APPROVED_MODELS.openaiCleanup6Luna;
      changed = true;
    }
    if (config.backend.auto_select_hosted_models === undefined) {
      config.backend.auto_select_hosted_models = config.backend.transcription_model === APPROVED_MODELS.gemini38Flash
        && config.cleanup?.api_model === APPROVED_MODELS.openaiCleanup6Luna;
      changed = true;
    }
    if (config.cleanup?.backend === "openai" || config.cleanup?.backend === "gemini" || config.cleanup?.backend === "dashscope") {
      let tuning = hostedCleanupTuning(config.cleanup.backend, String(config.cleanup.api_model ?? ""));
      if (!tuning) {
        config.cleanup.api_model = config.cleanup.backend === "gemini"
          ? APPROVED_MODELS.gemini36Flash
          : config.cleanup.backend === "dashscope" ? APPROVED_MODELS.qwenCleanup : APPROVED_MODELS.openaiCleanup6Luna;
        tuning = hostedCleanupTuning(config.cleanup.backend, String(config.cleanup.api_model));
        changed = true;
      }
      if (config.cleanup.reasoning_effort !== tuning?.reasoningEffort) {
        config.cleanup.reasoning_effort = tuning?.reasoningEffort ?? null;
        changed = true;
      }
      if (config.cleanup.thinking_level !== tuning?.thinkingLevel) {
        config.cleanup.thinking_level = tuning?.thinkingLevel ?? null;
        changed = true;
      }
    }
    if (changed) atomicWriteJson(file, config);
  }
}

function legacyStateRoot(paths: RuntimePaths): string {
  return path.join(path.dirname(paths.stateRoot), legacyUserDataDirName);
}

function isSubUtlStateRoot(paths: RuntimePaths): boolean {
  return path.basename(paths.stateRoot) === "SubUtl";
}

function rewriteStrings(value: unknown, from: string, to: string): unknown {
  if (typeof value === "string") {
    return value.split(from).join(to);
  }
  if (Array.isArray(value)) {
    return value.map((item) => rewriteStrings(item, from, to));
  }
  if (value && typeof value === "object") {
    return Object.fromEntries(
      Object.entries(value).map(([key, item]) => [key, rewriteStrings(item, from, to)])
    );
  }
  return value;
}
