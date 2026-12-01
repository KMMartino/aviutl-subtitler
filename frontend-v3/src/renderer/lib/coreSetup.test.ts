import { describe, expect, it } from "vitest";
import { catalogs } from "../../shared/i18n";
import { buildCodexLoginCommand, defaultAutoEditExoPath, evaluateCoreSetup, mapRunExitToState } from "./coreSetup";
import type { EnvStatus, LocalModelStatus, RuntimeSetupStatus } from "./types";

const readyRuntime: RuntimeSetupStatus = {
  python: {
    selectedPath: "",
    resolvedPath: "C:\\venv\\python.exe",
    source: "managed",
    ready: true,
    version: "3.11.9",
    venvPath: "C:\\venv",
    managedInstalled: true,
    requirementsInstalled: true,
    error: "",
  },
  ffmpeg: {
    source: "managed",
    ffmpegPath: "C:\\ffmpeg\\ffmpeg.exe",
    ffprobePath: "C:\\ffmpeg\\ffprobe.exe",
    version: "7.1",
    ready: true,
    managedInstalled: true,
    error: "",
  },
  ytDlp: {
    ready: true,
    executablePath: "C:\\yt-dlp.exe",
    version: "2026.01.01",
    managedInstalled: true,
    channel: "nightly",
    error: "",
  },
  alignment: {
    installed: true,
    modelPath: "C:\\models\\align",
    cachePath: "C:\\models",
    revision: "main",
    downloadBytes: 100,
    verified: true,
    error: "",
  },
};

const emptyEnv: EnvStatus = {
  exists: false,
  keysPresent: {
    OPENAI_API_KEY: false,
    GEMINI_API_KEY: false,
    DASHSCOPE_API_KEY: false,
    PERPLEXITY_API_KEY: false,
  },
};

describe("buildCodexLoginCommand", () => {
  it("creates the CODEX_HOME directory before setting CODEX_HOME and running codex login", () => {
    const cmd = buildCodexLoginCommand("C:\\Users\\demo\\.codex-subutl");
    expect(cmd).toBe(
      "New-Item -ItemType Directory -Force -Path 'C:\\Users\\demo\\.codex-subutl' | Out-Null; $env:CODEX_HOME = 'C:\\Users\\demo\\.codex-subutl'; codex login",
    );
    expect(cmd.indexOf("New-Item -ItemType Directory -Force -Path")).toBeLessThan(cmd.indexOf("$env:CODEX_HOME"));
    expect(cmd.indexOf("$env:CODEX_HOME")).toBeLessThan(cmd.indexOf("codex login"));
  });

  it("escapes single quotes and falls back when codexHome is empty", () => {
    expect(buildCodexLoginCommand("C:\\O'Brien\\.codex")).toContain("'C:\\O''Brien\\.codex'");
    const fallback = buildCodexLoginCommand("   ");
    expect(fallback).toContain("New-Item -ItemType Directory -Force -Path");
    expect(fallback).toContain("codex login");
  });
});

describe("Setup Guide copy & SubUtl branding", () => {
  it("never mentions Auto-Edit, Qwen, Perplexity, DashScope, or Studio in Setup Guide copy (EN & JA)", () => {
    const forbidden = [/auto[\s-]?edit/i, /自動編集/, /qwen/i, /perplexity/i, /dashscope/i, /studio/i];
    for (const locale of ["en", "ja"] as const) {
      const setupEntries = Object.entries(catalogs[locale]).filter(([key]) => key.startsWith("setupGuide."));
      expect(setupEntries.length).toBeGreaterThan(0);
      for (const [key, text] of setupEntries) {
        for (const pattern of forbidden) {
          expect(text, `${locale}:${key} matched forbidden pattern ${pattern}`).not.toMatch(pattern);
        }
      }
    }
  });

  it("never uses Studio branding in v3 UI copy", () => {
    const prefixes = ["sidebar.", "settings.tab.", "settings.apiKeys.", "settings.codex.", "setupGuide.", "autoEdit."];
    for (const locale of ["en", "ja"] as const) {
      for (const [key, text] of Object.entries(catalogs[locale])) {
        if (prefixes.some((prefix) => key.startsWith(prefix))) {
          expect(text, `${locale}:${key} must not mention Studio`).not.toMatch(/studio/i);
        }
      }
    }
  });
});

describe("mapRunExitToState", () => {
  it("maps exit code 2 and interrupted runs to paused rather than failed or cancelled", () => {
    expect(mapRunExitToState({ code: 2, cancelled: false, interrupted: true })).toBe("paused");
    expect(mapRunExitToState({ code: 2, cancelled: false })).toBe("paused");
    expect(mapRunExitToState({ code: 0, cancelled: true, interrupted: true })).toBe("paused");
  });

  it("maps normal exits accurately", () => {
    expect(mapRunExitToState({ code: 0, cancelled: false })).toBe("succeeded");
    expect(mapRunExitToState({ code: 1, cancelled: false })).toBe("failed");
    expect(mapRunExitToState({ code: 1, cancelled: true })).toBe("cancelled");
  });
});

describe("evaluateCoreSetup & defaultAutoEditExoPath", () => {
  it("marks core setup complete when runtime and hosted key or local model are ready", () => {
    expect(evaluateCoreSetup({
      runtimeStatus: readyRuntime,
      envStatus: emptyEnv,
      localModelStatus: null,
      llamaServerExists: false,
    }).complete).toBe(false);

    expect(evaluateCoreSetup({
      runtimeStatus: readyRuntime,
      envStatus: { exists: true, keysPresent: { ...emptyEnv.keysPresent, OPENAI_API_KEY: true } },
      localModelStatus: null,
      llamaServerExists: false,
    }).complete).toBe(true);

    const installedLocal: LocalModelStatus = {
      profile: "default",
      installed: true,
      needsVerification: false,
      downloading: false,
      managed: true,
      files: {
        transcription: { path: "a", exists: true },
        projector: { path: "b", exists: true },
        cleanup: { path: "c", exists: true },
      },
    };
    expect(evaluateCoreSetup({
      runtimeStatus: readyRuntime,
      envStatus: emptyEnv,
      localModelStatus: installedLocal,
      llamaServerExists: true,
    }).complete).toBe(true);
  });

  it("derives default .auto-edit.exo path from a video path", () => {
    expect(defaultAutoEditExoPath("D:\\Videos\\gameplay.mkv")).toBe("D:\\Videos\\gameplay.auto-edit.exo");
    expect(defaultAutoEditExoPath("")).toBe("");
  });
});
