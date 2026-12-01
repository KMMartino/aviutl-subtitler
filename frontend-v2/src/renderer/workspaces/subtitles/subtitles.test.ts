import path from "node:path";
import { validateIpcArguments } from "@canon/main/ipcSecurity";
import type {
  AppSettings,
  MediaAnalysis,
  WorkflowConfig,
} from "@canon/renderer/lib/types";
import { afterEach, expect, it, vi } from "vitest";
import { run, runStore } from "../../state/runStore";
import { settingsStore } from "../../state/settingsStore";
import { ui, uiStore } from "../../state/uiStore";
import {
  patchSubtitleOptions,
  setSubtitleInput,
  startSubtitles,
  subtitlesStore,
} from "./subtitlesStore";

const initialDraft = subtitlesStore.get();
const initialSettings = settingsStore.get();
const initialUi = uiStore.get();

afterEach(() => {
  subtitlesStore.replace(initialDraft);
  settingsStore.replace(initialSettings);
  uiStore.replace(initialUi);
  run.reset();
  vi.unstubAllGlobals();
});

it("preserves explicit subtitle paths across workspace changes and source selection", async () => {
  const root = path.resolve("fixtures");
  const output = path.join(root, "explicit.exo");
  const sidecars = path.join(root, "explicit-sidecars");
  const configPath = path.join(root, "hosted.json");
  const config: WorkflowConfig = {
    audio: { track: 1 },
    additional_settings: { unrelated: true },
  };
  const analysis: MediaAnalysis = {
    durationSeconds: 120,
    formatName: "mp4",
    videoCodec: "h264",
    width: 1920,
    height: 1080,
    averageFrameRate: 60,
    nominalFrameRate: 60,
    frameRateMode: "reported-cfr",
    thumbnailDataUrl: "",
    audioTracks: [0, 1].map((audioIndex) => ({
      audioIndex,
      streamIndex: audioIndex + 1,
      codec: "aac",
      sampleRate: 48000,
      channels: 2,
      channelLayout: "stereo",
      title: "",
      language: "",
    })),
  };
  const startRun = vi
    .fn<Window["subtitler"]["startRun"]>()
    .mockImplementation(async (request) => {
      validateIpcArguments("run:start", [request]);
      return { runId: "subtitles" };
    });
  const saveWorkflowConfig = vi
    .fn<Window["subtitler"]["saveWorkflowConfig"]>()
    .mockResolvedValue(undefined);
  settingsStore.set({
    settings: {
      appLocale: "en",
      selectedWorkflow: "hosted",
      envFile: path.join(root, ".env"),
      sidecarsEnabled: true,
      cutSilenceEncoderPreset: "unconfigured",
      silencePreviewHeight: 480,
      silencePreviewFps: 12,
    } as AppSettings,
    configs: { hosted: config },
    configPaths: { hosted: configPath },
  });
  vi.stubGlobal("window", {
    subtitler: {
      analyzeMedia: async () => analysis,
      getWorkflowConfig: async () => ({ config, path: configPath }),
      saveWorkflowConfig,
      startRun,
    },
  });

  ui.navigate("subtitles");
  await setSubtitleInput(path.join(root, "initial.mp4"));
  subtitlesStore.set({ output, sidecars });
  patchSubtitleOptions("hosted", { cutSilenceMode: "review", broll: true });
  ui.navigate("moments");
  ui.navigate("subtitles");
  const inputPath = path.join(root, "replacement.mp4");
  await setSubtitleInput(inputPath);
  await startSubtitles();

  expect(saveWorkflowConfig).toHaveBeenCalledWith("hosted", {
    ...config,
    additional_settings: {
      unrelated: true,
      cut_silence_mode: "review",
      render_cut_video: false,
      broll_mode: "automatic",
    },
  });
  expect(startRun).toHaveBeenCalledWith(
    expect.objectContaining({
      inputPath,
      outputPath: output,
      sidecarDir: sidecars,
      audioTrack: 1,
    }),
  );
  expect(startRun.mock.calls[0][0]).not.toHaveProperty(
    "creatorProjectDirectory",
  );
  expect(runStore.get()).toMatchObject({
    owner: "subtitles",
    outputPath: output,
    sidecarDir: sidecars,
  });
});
