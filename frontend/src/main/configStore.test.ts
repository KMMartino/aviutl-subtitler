import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { ensureFrontendState, importGlossary, loadAppState, readGlossary, resetFrontendState, saveActiveAlignmentModel, saveAppSettings, saveWorkflowConfig, withAlignmentModel } from "./configStore";
import type { RuntimePaths } from "./paths";

const roots: string[] = [];

afterEach(() => {
  for (const root of roots.splice(0)) fs.rmSync(root, { recursive: true, force: true });
});

describe("config store runtime paths", () => {
  it("migrates editorial models once without changing transcription or subtitle cleanup", () => {
    const paths = makePaths();
    writeWorkflowTemplates(paths);
    const file = path.join(paths.userConfigRoot, "hosted-long-stream.json");
    fs.mkdirSync(paths.userConfigRoot, { recursive: true });
    fs.writeFileSync(file, JSON.stringify({
      cleanup: { api_model: "gpt-5.6-luna" },
      editorial: { analysis_model: "gpt-5.6-luna", director_model: "gpt-5.6-terra", escalation_model: "gpt-5.6-sol", subtitle_cleanup_model: "gpt-5.6-luna" },
    }));
    ensureFrontendState(paths);
    const config = JSON.parse(fs.readFileSync(file, "utf8"));
    expect(config.editorial).toEqual({ analysis_model: "gpt-6-luna", director_model: "gpt-6-sol", escalation_model: "gpt-6-sol", subtitle_cleanup_model: "gpt-5.6-luna" });
    expect(config.cleanup.api_model).toBe("gpt-5.6-luna");
    config.editorial.director_model = "gpt-5.6-terra";
    fs.writeFileSync(file, JSON.stringify(config));
    ensureFrontendState(paths);
    expect(JSON.parse(fs.readFileSync(file, "utf8")).editorial.director_model).toBe("gpt-5.6-terra");
  });

  it.each(["gpt-5.6-terra", "gpt-5.6-luna"])("migrates the previous B-roll default %s once while preserving discovery and later model choices", (model) => {
    const paths = makePaths();
    writeWorkflowTemplates(paths);
    const file = path.join(paths.userConfigRoot, "hosted.json");
    fs.mkdirSync(paths.userConfigRoot, { recursive: true });
    fs.writeFileSync(file, JSON.stringify({ broll: { analysis_model: model, web_search_model: "gpt-5.6-terra", discover_web_assets: true } }));
    fs.mkdirSync(paths.stateRoot, { recursive: true });
    fs.writeFileSync(path.join(paths.stateRoot, "broll-luna-default-v1.json"), JSON.stringify({ complete: true }));
    ensureFrontendState(paths);
    expect(JSON.parse(fs.readFileSync(file, "utf8")).broll).toEqual({ analysis_model: "gpt-6-luna", web_search_model: "gpt-5.6-terra", discover_web_assets: true });
    fs.writeFileSync(file, JSON.stringify({ broll: { analysis_model: "gpt-5.6-terra" } }));
    ensureFrontendState(paths);
    expect(JSON.parse(fs.readFileSync(file, "utf8")).broll.analysis_model).toBe("gpt-5.6-terra");
  });

  it("preserves a custom B-roll analysis model on migration", () => {
    const paths = makePaths();
    writeWorkflowTemplates(paths);
    fs.writeFileSync(path.join(paths.bundledConfigRoot, "hosted.json"), JSON.stringify({ broll: { analysis_model: "gpt-5.4-mini" } }));
    ensureFrontendState(paths);
    expect(JSON.parse(fs.readFileSync(path.join(paths.userConfigRoot, "hosted.json"), "utf8")).broll.analysis_model).toBe("gpt-5.4-mini");
  });

  it("updates alignment selection without discarding unrelated workflow settings", () => {
    expect(withAlignmentModel({ backend: { name: "existing" }, alignment: { language: "ja" } }, "C:/managed/alignment", true)).toEqual({
      backend: { name: "existing" },
      alignment: { language: "ja", model: "C:/managed/alignment", offline_model_cache: true },
    });
  });

  it("immediately saves alignment selection to the active workflow", () => {
    const paths = makePaths();
    writeWorkflowTemplates(paths);
    ensureFrontendState(paths);
    saveActiveAlignmentModel("C:/managed/alignment", true, paths);

    const state = loadAppState(paths);
    expect(state.configs.local.alignment).toEqual({
      model: "C:/managed/alignment",
      offline_model_cache: true,
    });
    expect(state.configs.hosted.alignment).toEqual({
      model: "C:/managed/alignment",
      offline_model_cache: true,
    });
    expect(state.settings.alignmentModel).toBe("C:/managed/alignment");
  });

  it("copies bundled config templates into writable user config state", () => {
    const paths = makePaths();
    fs.mkdirSync(paths.bundledConfigRoot, { recursive: true });
    fs.writeFileSync(path.join(paths.bundledConfigRoot, "local.json"), JSON.stringify({ backend: { name: "existing-pipeline" } }));
    fs.writeFileSync(path.join(paths.bundledConfigRoot, "hosted.json"), JSON.stringify({ hosted: true }));
    fs.writeFileSync(path.join(paths.bundledConfigRoot, "hosted-long-stream.json"), JSON.stringify({ long: "hosted" }));

    ensureFrontendState(paths);

    expect(fs.existsSync(path.join(paths.userConfigRoot, "local.json"))).toBe(true);
    expect(fs.existsSync(path.join(paths.stateRoot, "settings.json"))).toBe(true);
    expect(fs.existsSync(paths.envFile)).toBe(true);
    const settings = loadAppState(paths).settings;
    expect(settings.appLocale).toBe("en");
    expect(settings.cutSilenceEncoderPreset).toBe("unconfigured");
    expect(settings.silencePreviewHeight).toBe(360);
    expect(settings.silencePreviewFps).toBe(8);
  });

  it("migrates existing settings to English without changing other selections", () => {
    const paths = makePaths();
    writeWorkflowTemplates(paths);
    ensureFrontendState(paths);
    const file = path.join(paths.stateRoot, "settings.json");
    const legacy = JSON.parse(fs.readFileSync(file, "utf8"));
    delete legacy.appLocale;
    delete legacy.codexHome;
    legacy.theme = "forest";
    fs.writeFileSync(file, JSON.stringify(legacy), "utf8");

    const settings = loadAppState(paths).settings;

    expect(settings.appLocale).toBe("en");
    expect(settings.codexHome).toBe("");
    expect(settings.theme).toBe("forest");
    expect(JSON.parse(fs.readFileSync(file, "utf8")).appLocale).toBe("en");

    const codexHome = path.join(paths.stateRoot, "codex-home");
    saveAppSettings({ ...settings, codexHome }, paths);
    expect(loadAppState(paths).settings.codexHome).toBe(codexHome);
  });

  it("does not overwrite existing user workflow configs", () => {
    const paths = makePaths();
    fs.mkdirSync(paths.bundledConfigRoot, { recursive: true });
    for (const workflow of ["local", "hosted", "hosted-long-stream"]) {
      fs.writeFileSync(path.join(paths.bundledConfigRoot, `${workflow}.json`), JSON.stringify({ template: workflow }));
    }
    ensureFrontendState(paths);
    saveWorkflowConfig("hosted", { user: "edited" }, paths);
    ensureFrontendState(paths);

    expect(loadAppState(paths).configs.hosted.user).toBe("edited");
  });

  it("recovers a truncated primary settings file from its backup", () => {
    const paths = makePaths();
    writeWorkflowTemplates(paths);
    ensureFrontendState(paths);
    const first = loadAppState(paths).settings;
    saveAppSettings({ ...first, theme: "forest" }, paths);
    fs.writeFileSync(path.join(paths.stateRoot, "settings.json"), "{", "utf8");

    expect(loadAppState(paths).settings.theme).toBe(first.theme);
    expect(() => JSON.parse(fs.readFileSync(path.join(paths.stateRoot, "settings.json"), "utf8"))).not.toThrow();
    fs.writeFileSync(path.join(paths.stateRoot, "settings.json"), "{", "utf8");
    expect(loadAppState(paths).settings.theme).toBe(first.theme);
  });

  it("reports an actionable error when primary and backup state are corrupt", () => {
    const paths = makePaths();
    writeWorkflowTemplates(paths);
    ensureFrontendState(paths);
    fs.writeFileSync(path.join(paths.stateRoot, "settings.json"), "{", "utf8");
    fs.writeFileSync(path.join(paths.stateRoot, "settings.json.bak"), "{", "utf8");
    expect(() => loadAppState(paths)).toThrow(/Reset or restore/);
  });

  it("resets invalid persisted state while retaining a recovery copy", () => {
    const paths = makePaths();
    writeWorkflowTemplates(paths);
    ensureFrontendState(paths);
    fs.writeFileSync(path.join(paths.stateRoot, "settings.json"), "{", "utf8");
    const state = resetFrontendState(paths);
    expect(state.settings.selectedWorkflow).toBe("local");
    expect(fs.readdirSync(paths.stateRoot).some((name) => name.startsWith("settings.json.invalid-"))).toBe(true);
  });

  it("migrates one legacy alignment choice to every workflow while preserving options", () => {
    const paths = makePaths();
    writeWorkflowTemplates(paths);
    ensureFrontendState(paths);
    const settingsFile = path.join(paths.stateRoot, "settings.json");
    const settings = JSON.parse(fs.readFileSync(settingsFile, "utf8"));
    delete settings.alignmentModel;
    delete settings.alignmentOfflineModelCache;
    fs.writeFileSync(settingsFile, JSON.stringify(settings), "utf8");
    saveWorkflowConfig("local", { alignment: { model: "MahmoudAshraf/mms-300m-1130-forced-aligner", offline_model_cache: false } }, paths);
    saveWorkflowConfig("hosted", { alignment: { model: "C:/legacy", offline_model_cache: true, language: "ja", split_size: "char" } }, paths);

    const state = loadAppState(paths);
    expect(state.settings.alignmentModel).toBe("C:/legacy");
    expect(state.configs.local.alignment?.model).toBe("C:/legacy");
    expect(state.configs.hosted.alignment?.language).toBe("ja");
    expect(state.configs.hosted.alignment?.split_size).toBe("char");
  });

  it("migrates the legacy Gemini default to Gemini 3.8 with a GPT fallback", () => {
    const paths = makePaths();
    writeWorkflowTemplates(paths);
    ensureFrontendState(paths);
    saveWorkflowConfig("hosted", {
      backend: {
        transcriber: "gemini",
        transcription_model: "gemini-3.5-flash",
        fallback_transcriber: "openai",
        fallback_transcription_model: "retired-default-fallback"
      },
      cleanup: {
        backend: "openai",
        api_model: "gpt-5.4-mini",
        window_subtitles: 8,
        skip_final_review: true
      }
    }, paths);

    const state = loadAppState(paths);

    expect(state.configs.hosted.backend.transcriber).toBe("gemini");
    expect(state.configs.hosted.backend.transcription_model).toBe("gemini-3.8-flash");
    expect(state.configs.hosted.backend.fallback_transcriber).toBe("openai");
    expect(state.configs.hosted.backend.fallback_transcription_model).toBe("gpt-transcribe");
    expect(state.configs.hosted.cleanup.skip_final_review).toBe(false);
  });

  it("migrates the previous overall default and raises long-stream concurrency", () => {
    const paths = makePaths();
    writeWorkflowTemplates(paths);
    ensureFrontendState(paths);
    saveWorkflowConfig("hosted-long-stream", {
      backend: {
        transcriber: "openai",
        transcription_model: "gpt-transcribe",
        fallback_transcriber: "openai",
        fallback_transcription_model: "gpt-transcribe",
        transcription_workers: 2,
      },
      cleanup: {
        backend: "openai",
        api_model: "gpt-5.6-luna",
        reasoning_effort: "low",
      },
    }, paths);

    const state = loadAppState(paths);

    expect(state.configs["hosted-long-stream"].backend.transcriber).toBe("gemini");
    expect(state.configs["hosted-long-stream"].backend.transcription_model).toBe("gemini-3.8-flash");
    expect(state.configs["hosted-long-stream"].backend.fallback_transcriber).toBe("openai");
    expect(state.configs["hosted-long-stream"].backend.fallback_transcription_model).toBe("gpt-transcribe");
    expect(state.configs["hosted-long-stream"].backend.transcription_workers).toBe(4);
    expect(state.configs["hosted-long-stream"].backend.auto_select_hosted_models).toBe(true);
    expect(state.configs["hosted-long-stream"].cleanup.api_model).toBe("gpt-6-luna");
  });

  it("preserves a manual Alibaba profile across persistence migration", () => {
    const paths = makePaths();
    writeWorkflowTemplates(paths);
    ensureFrontendState(paths);
    saveWorkflowConfig("hosted", {
      backend: { transcriber: "dashscope", transcription_model: "qwen-audio-3.1-asr-flash", auto_select_hosted_models: false },
      cleanup: { backend: "dashscope", api_model: "qwen3.7-flash" },
    }, paths);
    const state = loadAppState(paths);
    expect(state.configs.hosted.backend).toMatchObject({ transcriber: "dashscope", transcription_model: "qwen-audio-3.1-asr-flash", auto_select_hosted_models: false });
    expect(state.configs.hosted.cleanup).toMatchObject({ backend: "dashscope", api_model: "qwen3.7-flash", reasoning_effort: null, thinking_level: null });
  });

  it("migrates unsupported OpenAI transcription options", () => {
    const paths = makePaths();
    writeWorkflowTemplates(paths);
    ensureFrontendState(paths);
    saveWorkflowConfig("hosted", {
      backend: {
        transcriber: "openai",
        transcription_model: "retired-openai-transcription",
        fallback_transcriber: "openai",
        fallback_transcription_model: "retired-openai-fallback"
      }
    }, paths);

    const state = loadAppState(paths);

    expect(state.configs.hosted.backend.transcription_model).toBe("gemini-3.8-flash");
    expect(state.configs.hosted.backend.fallback_transcription_model).toBe("gpt-transcribe");
  });

  it("migrates an unsupported fallback to Gemini 3.8 while migrating Gemini 3.5 cleanup to 3.6", () => {
    const paths = makePaths();
    writeWorkflowTemplates(paths);
    ensureFrontendState(paths);
    saveWorkflowConfig("hosted", {
      backend: {
        transcriber: "gemini",
        transcription_model: "gemini-3.1-pro-preview",
        fallback_transcriber: "openai",
        fallback_transcription_model: "retired-fallback"
      },
      cleanup: {
        backend: "gemini",
        api_model: "gemini-3.5-flash",
        skip_final_review: true
      }
    }, paths);

    const state = loadAppState(paths);

    expect(state.configs.hosted.backend.fallback_transcriber).toBe("gemini");
    expect(state.configs.hosted.backend.fallback_transcription_model).toBe("gemini-3.8-flash");
    expect(state.configs.hosted.cleanup.backend).toBe("gemini");
    expect(state.configs.hosted.cleanup.api_model).toBe("gemini-3.6-flash");
    expect(state.configs.hosted.cleanup.thinking_level).toBe("minimal");
    expect(state.configs.hosted.cleanup.skip_final_review).toBe(true);
  });

  it("imports a glossary by copying it into managed user state", () => {
    const paths = makePaths();
    const source = path.join(paths.appResourceRoot, "external-glossary.txt");
    fs.mkdirSync(path.dirname(source), { recursive: true });
    fs.writeFileSync(source, "PSSR | PlayStation image upscaling\n", "utf8");

    const imported = importGlossary(source, paths);
    fs.writeFileSync(source, "changed\n", "utf8");

    expect(imported).toBe("PSSR | PlayStation image upscaling\n");
    expect(readGlossary(paths)).toBe("PSSR | PlayStation image upscaling\n");
  });

  it("migrates SubUtl state from the old packaged user-data folder", () => {
    const paths = makeSubUtlPaths();
    writeWorkflowTemplates(paths);
    // Electron pre-creates Chromium-internal entries before application state.
    fs.mkdirSync(path.join(paths.stateRoot, "Cache"), { recursive: true });
    fs.writeFileSync(path.join(paths.stateRoot, "Cache", "index"), "internal", "utf8");
    const legacyRoot = path.join(path.dirname(paths.stateRoot), "subtitler-frontend");
    fs.mkdirSync(path.join(legacyRoot, "configs"), { recursive: true });
    fs.writeFileSync(path.join(legacyRoot, ".env"), "", "utf8");
    fs.writeFileSync(path.join(legacyRoot, "settings.json"), JSON.stringify({
      pythonPath: path.join(legacyRoot, "python", "Scripts", "python.exe"),
      modelsDirectory: path.join(legacyRoot, "models"),
      selectedWorkflow: "local",
    }, null, 2));
    for (const workflow of ["local", "hosted", "hosted-long-stream"]) {
      fs.writeFileSync(path.join(legacyRoot, "configs", `${workflow}.json`), JSON.stringify({
        local: { model: path.join(legacyRoot, "models", "model.gguf") }
      }, null, 2));
    }

    const state = loadAppState(paths);

    expect(fs.existsSync(legacyRoot)).toBe(false);
    expect(fs.existsSync(paths.stateRoot)).toBe(true);
    expect(state.settings.pythonPath).toContain(paths.stateRoot);
    expect(state.configs.local.local.model).toContain(paths.stateRoot);
    expect(state.configs.local.local.model).not.toContain("subtitler-frontend");
    expect(fs.readFileSync(path.join(paths.stateRoot, "Cache", "index"), "utf8")).toBe("internal");
  });

  it("does not overwrite SubUtl state when an application marker exists", () => {
    const paths = makeSubUtlPaths();
    writeWorkflowTemplates(paths);
    const legacyRoot = path.join(path.dirname(paths.stateRoot), "subtitler-frontend");
    fs.mkdirSync(legacyRoot, { recursive: true });
    fs.writeFileSync(path.join(legacyRoot, "settings.json"), JSON.stringify({ theme: "forest" }));
    fs.mkdirSync(paths.stateRoot, { recursive: true });
    fs.writeFileSync(path.join(paths.stateRoot, "settings.json"), JSON.stringify({ theme: "graphite" }));

    const state = loadAppState(paths);

    expect(fs.existsSync(legacyRoot)).toBe(true);
    expect(state.settings.theme).toBe("graphite");
  });

  it("preserves both roots without a partial merge when an internal entry collides", () => {
    const paths = makeSubUtlPaths();
    writeWorkflowTemplates(paths);
    const legacyRoot = path.join(path.dirname(paths.stateRoot), "subtitler-frontend");
    fs.mkdirSync(path.join(legacyRoot, "Cache"), { recursive: true });
    fs.writeFileSync(path.join(legacyRoot, "Cache", "legacy"), "legacy", "utf8");
    fs.writeFileSync(path.join(legacyRoot, "settings.json"), JSON.stringify({ theme: "forest" }));
    fs.mkdirSync(path.join(paths.stateRoot, "Cache"), { recursive: true });
    fs.writeFileSync(path.join(paths.stateRoot, "Cache", "current"), "current", "utf8");

    expect(() => loadAppState(paths)).toThrow("destination entries already exist: Cache");
    expect(fs.existsSync(path.join(legacyRoot, "settings.json"))).toBe(true);
    expect(fs.existsSync(path.join(legacyRoot, "Cache", "legacy"))).toBe(true);
    expect(fs.existsSync(path.join(paths.stateRoot, "Cache", "current"))).toBe(true);
    expect(fs.existsSync(path.join(paths.stateRoot, "settings.json"))).toBe(false);
  });
});

function makePaths(): RuntimePaths {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "subtitler-config-"));
  roots.push(root);
  return {
    appResourceRoot: path.join(root, "resources"),
    bundledBackendRoot: path.join(root, "resources", "app-backend"),
    bundledConfigRoot: path.join(root, "resources", "app-backend", "configs"),
    userDataRoot: path.join(root, "userData"),
    stateRoot: path.join(root, "userData"),
    userConfigRoot: path.join(root, "userData", "configs"),
    userToolsRoot: path.join(root, "userData", "tools"),
    userModelsRoot: path.join(root, "userData", "models"),
    managedPythonRoot: path.join(root, "userData", "python"),
    managedFfmpegRoot: path.join(root, "userData", "tools", "ffmpeg"),
    mediaLibraryRoot: path.join(root, "userData", "media-library"),
    mediaLibraryDatabase: path.join(root, "userData", "media-library", "library.sqlite3"),
    managedMediaRoot: path.join(root, "Videos", "SubUtl Media"),
    managedWebMediaRoot: path.join(root, "Videos", "SubUtl Web Media"),
    managedYtDlpRoot: path.join(root, "tools", "yt-dlp"),
    envFile: path.join(root, "userData", ".env"),
    glossaryFile: path.join(root, "userData", "glossary.txt"),
  };
}

function makeSubUtlPaths(): RuntimePaths {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "subtitler-config-"));
  roots.push(root);
  return {
    appResourceRoot: path.join(root, "resources"),
    bundledBackendRoot: path.join(root, "resources", "app-backend"),
    bundledConfigRoot: path.join(root, "resources", "app-backend", "configs"),
    userDataRoot: path.join(root, "SubUtl"),
    stateRoot: path.join(root, "SubUtl"),
    userConfigRoot: path.join(root, "SubUtl", "configs"),
    userToolsRoot: path.join(root, "SubUtl", "tools"),
    userModelsRoot: path.join(root, "SubUtl", "models"),
    managedPythonRoot: path.join(root, "SubUtl", "python"),
    managedFfmpegRoot: path.join(root, "SubUtl", "tools", "ffmpeg"),
    mediaLibraryRoot: path.join(root, "SubUtl", "media-library"),
    mediaLibraryDatabase: path.join(root, "SubUtl", "media-library", "library.sqlite3"),
    managedMediaRoot: path.join(root, "Videos", "SubUtl Media"),
    managedWebMediaRoot: path.join(root, "Videos", "SubUtl Web Media"),
    managedYtDlpRoot: path.join(root, "tools", "yt-dlp"),
    envFile: path.join(root, "SubUtl", ".env"),
    glossaryFile: path.join(root, "SubUtl", "glossary.txt"),
  };
}

function writeWorkflowTemplates(paths: RuntimePaths): void {
  fs.mkdirSync(paths.bundledConfigRoot, { recursive: true });
  for (const workflow of ["local", "hosted", "hosted-long-stream"]) {
    fs.writeFileSync(path.join(paths.bundledConfigRoot, `${workflow}.json`), JSON.stringify({ template: workflow }));
  }
}
