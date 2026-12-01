import path from "node:path";
import { validateIpcArguments } from "@canon/main/ipcSecurity";
import type {
  AcquiredSource,
  AppSettings,
  MediaAnalysis,
} from "@canon/renderer/lib/types";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { emptySlot } from "../../lib/autoEditSources";
import { run, runStore } from "../../state/runStore";
import { settingsStore } from "../../state/settingsStore";
import {
  acquireMomentSource,
  buildMomentSpec,
  momentsStore,
  startMoments,
} from "./momentsStore";

const base = path.resolve("fixtures");
const acquired: AcquiredSource = {
  type: "source_media",
  schemaVersion: 1,
  revisionId: "r",
  path: path.join(base, "download.mp4"),
  title: "Test recording",
  sourceStartSec: 92.5,
  sourceEndSec: 180,
  origin: {
    sourceUrl: "https://example.com/watch",
    sourcePageUrl: "https://example.com/recording",
    title: "Test recording",
    creator: "",
    licenseText: "",
    durationSec: 300,
    thumbnailUrl: "",
    extractor: "",
  },
};
const analysis: MediaAnalysis = {
  durationSeconds: 87.5,
  formatName: "mp4",
  videoCodec: "h264",
  width: 1920,
  height: 1080,
  averageFrameRate: 60,
  nominalFrameRate: 60,
  frameRateMode: "reported-cfr",
  thumbnailDataUrl: "",
  audioTracks: [
    {
      audioIndex: 0,
      streamIndex: 1,
      codec: "aac",
      sampleRate: 48000,
      channels: 2,
      channelLayout: "stereo",
      language: "",
      title: "",
    },
  ],
};
const initialDraft = momentsStore.get();
beforeEach(() => {
  run.reset();
  momentsStore.replace({
    ...initialDraft,
    url: acquired.origin.sourceUrl,
    start: "1:32.5",
    end: "3:00",
    query: " Boss fights ",
  });
  settingsStore.set({
    settings: {
      appLocale: "en",
      envFile: path.join(base, ".env"),
      cutSilenceEncoderPreset: "unconfigured",
      silencePreviewHeight: 480,
      silencePreviewFps: 12,
    } as AppSettings,
    configPaths: {
      "hosted-long-stream": path.join(base, "hosted-long-stream.json"),
    },
  });
});
afterEach(() => {
  run.reset();
  momentsStore.replace(initialDraft);
  settingsStore.set({ settings: null, configPaths: {} });
  vi.unstubAllGlobals();
});

it("downloads the requested VOD range and submits the clipped file from local zero", async () => {
  const acquireSource = vi
    .fn<Window["subtitler"]["acquireSource"]>()
    .mockResolvedValue(acquired);
  const startRun = vi
    .fn<Window["subtitler"]["startRun"]>()
    .mockImplementation(async (request) => {
      validateIpcArguments("run:start", [request]);
      return { runId: "moments-run" };
    });
  const offProgress = vi.fn();
  const offOutdated = vi.fn();
  vi.stubGlobal("window", {
    subtitler: {
      acquireSource,
      startRun,
      analyzeMedia: async () => analysis,
      onSourceProgress: () => offProgress,
      onYtDlpOutdated: () => offOutdated,
    },
  });
  await acquireMomentSource();
  expect(acquireSource).toHaveBeenCalledWith(acquired.origin.sourceUrl, {
    startSec: 92.5,
    endSec: 180,
  });
  expect(offProgress).toHaveBeenCalledOnce();
  expect(offOutdated).toHaveBeenCalledOnce();
  await startMoments();
  expect(startRun).toHaveBeenCalledOnce();
  const [request] = startRun.mock.calls[0];
  expect(request.workflow).toBe("hosted-long-stream");
  expect(request.moments).toEqual({
    sourcePath: acquired.path,
    speechSource: "gameplay",
    query: "Boss fights",
    locale: "en",
    startSec: 0,
    originOffsetSec: 92.5,
    sourceUrl: acquired.origin.sourcePageUrl,
    boundedEnd: true,
  });
  expect(
    Object.keys(request).filter((key) => /^(creator|editorial)/.test(key)),
  ).toEqual([]);
  expect(runStore.get()).toMatchObject({
    owner: "moments",
    runId: "moments-run",
  });
});

it("uses file-relative ranges for local media and marks a download to the VOD end as unbounded", () => {
  const draft = {
    ...momentsStore.get(),
    url: "",
    gameplay: { ...emptySlot(), path: acquired.path, analysis },
    start: "10",
    end: "45",
  };
  expect(buildMomentSpec(draft, "en")).toMatchObject({
    startSec: 10,
    endSec: 45,
    originOffsetSec: 0,
  });
  const toEnd = { ...acquired, sourceEndSec: acquired.origin.durationSec! };
  expect(
    buildMomentSpec({ ...draft, acquired: toEnd, start: "", end: "" }, "en"),
  ).toMatchObject({ startSec: 0, originOffsetSec: 92.5, boundedEnd: false });
});
