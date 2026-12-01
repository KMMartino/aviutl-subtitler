import path from "node:path";
import { validateIpcArguments } from "@canon/main/ipcSecurity";
import type {
  AppSettings,
  EditorialCheckpointInspection,
  EditorialCheckpointStatus,
  MediaAnalysis,
  RunEvent,
  RunRequest,
} from "@canon/renderer/lib/types";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  autoEdit,
  autoEditStore,
  selectionOf,
} from "../../state/autoEditStore";
import { initRunSubscription, run, runStore } from "../../state/runStore";
import { readinessStore, recheckReadiness } from "../../state/readinessStore";
import { projectStore, selectProject } from "../../state/projectStore";
import { resumeProjectRun } from "../../state/projectRuns";
import {
  projectSourceRevision,
  type CreatorProject,
} from "@canon/shared/creatorProject";
import { saveAppearance, settingsStore } from "../../state/settingsStore";
import { sourceProblems } from "./SourceCard";

const root = path.resolve("fixtures");
const gameplay = path.join(root, "gameplay.mp4");
const facecam = path.join(root, "facecam.mp4");
const checkpoint = path.join(root, "gameplay-editorial.json");
const output = path.join(root, "gameplay-auto-edit.exo");
const narration = path.join(root, "narration.exo");

function analysis(durationSeconds: number): MediaAnalysis {
  return {
    durationSeconds,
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
        title: "",
        language: "",
      },
    ],
  };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

describe("Auto-Edit desktop workflow", () => {
  const analyzeMedia = vi.fn(async (_path: string) => analysis(100));
  const findEditorialCheckpoint =
    vi.fn<Window["subtitler"]["findEditorialCheckpoint"]>();
  const inspectEditorialCheckpoint =
    vi.fn<Window["subtitler"]["inspectEditorialCheckpoint"]>();
  const getEditorialCheckpointStatus =
    vi.fn<Window["subtitler"]["getEditorialCheckpointStatus"]>();
  const rememberEditorialGame = vi.fn(async (title: string) => ({
    title,
    revision: 1,
    lastUsedAtUtc: "",
  }));
  let emit: (event: RunEvent) => void;
  let nextRunId: string;
  const startRun = vi.fn(async (request: RunRequest) => {
    validateIpcArguments("run:start", [request]);
    emit({
      type: "started",
      runId: nextRunId,
      commandPreview: "auto-edit",
      startedAt: "2026-12-01T00:00:00Z",
    });
    return { runId: nextRunId };
  });
  const cancelRun = vi.fn(
    async (_runId: string, _immediate?: boolean) => undefined,
  );
  const saveAppSettings = vi.fn(async (_settings: AppSettings) => undefined);
  const preflightAutoEdit = vi.fn<Window["subtitler"]["preflightAutoEdit"]>();
  let unsubscribe: () => void;

  beforeEach(() => {
    vi.clearAllMocks();
    autoEdit.reset();
    run.reset();
    readinessStore.set({ status: "ready" });
    selectProject(null);
    nextRunId = "initial";
    settingsStore.set({
      settings: {
        appLocale: "ja",
        theme: "graphite",
        envFile: path.join(root, ".env"),
        cutSilenceEncoderPreset: "unconfigured",
        silencePreviewHeight: 480,
        silencePreviewFps: 12,
      } as AppSettings,
      configPaths: {
        "hosted-long-stream": path.join(root, "hosted-long-stream.json"),
      },
    });
    findEditorialCheckpoint.mockResolvedValue(null);
    vi.stubGlobal("window", {
      subtitler: {
        preflightAutoEdit,
        analyzeMedia,
        findEditorialCheckpoint,
        inspectEditorialCheckpoint,
        getEditorialCheckpointStatus,
        rememberEditorialGame,
        pathExists: async () => false,
        startRun,
        cancelRun,
        saveAppSettings,
        onRunEvent: (callback: typeof emit) => {
          emit = callback;
          return () => undefined;
        },
      },
    });
    unsubscribe = initRunSubscription();
  });

  afterEach(() => {
    unsubscribe();
    autoEdit.reset();
    run.reset();
    readinessStore.set({ status: "idle", result: null });
    selectProject(null);
    projectStore.set({ busy: false });
    settingsStore.set({ settings: null, configPaths: {} });
    vi.unstubAllGlobals();
  });

  it("starts a paired run, pauses on exit code 2, and resumes from the saved checkpoint", async () => {
    await autoEdit.assignFiles("gameplay", [gameplay, facecam]);
    autoEdit.setGameTitle("  Example Game  ");
    await Promise.all([autoEdit.startNew(), autoEdit.startNew()]);
    expect(startRun).toHaveBeenCalledTimes(1);

    const request = startRun.mock.calls[0][0];
    const savedSource = request.editorialProject?.sources[0];
    expect(request.editorialOutputPath).toBe(output);
    expect(savedSource).toMatchObject({
      visualPath: gameplay,
      audioPath: facecam,
      speechSource: "facecam",
    });
    expect(rememberEditorialGame).toHaveBeenCalledWith("Example Game");
    emit({
      type: "auto-edit-progress",
      runId: "initial",
      progress: { status: "running", checkpoint, workspace: root },
    });
    emit({
      type: "auto-edit-progress",
      runId: "initial",
      progress: { stage: "source_evidence", status: "complete" },
    });
    emit({
      type: "auto-edit-progress",
      runId: "initial",
      progress: { stage: "integrated_collection", status: "running" },
    });
    await run.stop();
    expect(cancelRun).toHaveBeenCalledWith("initial", false);
    emit({
      type: "exit",
      runId: "initial",
      code: 2,
      signal: null,
      elapsedMs: 100,
      cancelled: false,
    });
    expect(runStore.get()).toMatchObject({
      status: "interrupted",
      checkpoint,
      error: "",
      stages: { source_evidence: "complete", integrated_collection: "pending" },
    });

    inspectEditorialCheckpoint.mockResolvedValue({
      project_request: { sources: [savedSource] },
    } as EditorialCheckpointInspection);
    nextRunId = "resumed";
    await autoEdit.resumePaused();
    expect(startRun.mock.calls[1][0]).toMatchObject({
      editorialCheckpoint: checkpoint,
      editorialRestartFrom: "compatible",
      editorialCheckpointSources: [
        { visualPath: gameplay, audioPath: facecam, speechSource: "facecam" },
      ],
    });
    emit({
      type: "auto-edit-progress",
      runId: "resumed",
      progress: { stage: "source_evidence", status: "reused" },
    });
    emit({
      type: "auto-edit-progress",
      runId: "resumed",
      progress: {
        status: "complete",
        exo_path: output,
        narration_exo_paths: [narration],
      },
    });
    emit({
      type: "exit",
      runId: "resumed",
      code: 0,
      signal: null,
      elapsedMs: 100,
      cancelled: false,
    });
    expect(runStore.get()).toMatchObject({
      status: "complete",
      stages: { source_evidence: "reused" },
      outputs: { exo_path: output, narration_exo_paths: [narration] },
    });
  });

  it("discards a checkpoint match when its source is cleared during lookup", async () => {
    const lookup =
      deferred<Awaited<ReturnType<typeof findEditorialCheckpoint>>>();
    findEditorialCheckpoint.mockReturnValueOnce(lookup.promise);
    autoEdit.setMode("single");
    await autoEdit.setSlot("single", gameplay);
    expect(autoEditStore.get().matchLooking).toBe(true);

    autoEdit.clearSlot("single");
    lookup.resolve({
      path: checkpoint,
      inspection: {
        project_request: { titleOrGame: "Old game" },
      } as EditorialCheckpointInspection,
    });
    await lookup.promise;

    expect(autoEditStore.get()).toMatchObject({
      match: null,
      matchLooking: false,
      gameTitle: "",
    });
  });

  it("discards checkpoint inspection results for a previous source mode", async () => {
    const pending = deferred<EditorialCheckpointInspection>();
    inspectEditorialCheckpoint.mockReturnValueOnce(pending.promise);
    getEditorialCheckpointStatus.mockResolvedValue({
      status: "complete",
    } as EditorialCheckpointStatus);
    const inspecting = autoEdit.inspect(checkpoint);
    expect(autoEditStore.get().inspecting).toBe(true);

    autoEdit.setMode("single");
    pending.resolve({
      artifact_status: "complete",
    } as EditorialCheckpointInspection);
    await inspecting;
    expect(autoEditStore.get()).toMatchObject({
      mode: "single",
      inspection: null,
      checkpointStatus: null,
      inspecting: false,
    });
  });

  it("blocks a fresh run when the analyzed pair exceeds the runner's one-second limit", async () => {
    analyzeMedia
      .mockResolvedValueOnce(analysis(100))
      .mockResolvedValueOnce(analysis(101.001));
    await autoEdit.assignFiles("gameplay", [gameplay, facecam]);
    expect(sourceProblems(autoEditStore.get()).durationBlocked).toBe(true);
  });

  it("gates new runs and checkpoint resumes until the actual preflight reports readiness", async () => {
    const firstCheck =
      deferred<Awaited<ReturnType<typeof preflightAutoEdit>>>();
    preflightAutoEdit.mockReturnValueOnce(firstCheck.promise);
    const checking = recheckReadiness();
    await autoEdit.assignFiles("gameplay", [gameplay, facecam]);
    autoEdit.setGameTitle("Example");
    await autoEdit.startNew();
    await autoEdit.resume(checkpoint);
    expect(startRun).not.toHaveBeenCalled();
    expect(inspectEditorialCheckpoint).not.toHaveBeenCalled();

    firstCheck.resolve({ ready: false, providers: {}, codex_home: "" });
    await checking;
    await autoEdit.startNew();
    expect(startRun).not.toHaveBeenCalled();
    preflightAutoEdit.mockResolvedValueOnce({
      ready: true,
      providers: {},
      codex_home: "",
    });
    await recheckReadiness();
    await autoEdit.startNew();
    expect(startRun).toHaveBeenCalledTimes(1);
  });

  it("binds a creator recording on fresh runs and uses its result ID to resume", async () => {
    await autoEdit.assignFiles("gameplay", [gameplay, facecam]);
    autoEdit.setGameTitle("Example");
    const source = selectionOf(autoEditStore.get())!;
    const project: CreatorProject = {
      schemaVersion: 1,
      id: "project",
      name: "Example",
      directory: path.join(root, "project"),
      revision: 1,
      updatedAt: "",
      recordings: [{ id: "recording", source }],
      editorial: {
        titleOrGame: "Example",
        objective: "",
        targetDurationMinSeconds: 60,
        targetDurationMaxSeconds: 60,
      },
      results: [],
    };
    selectProject(project);
    await autoEdit.startNew();
    expect(startRun.mock.calls[0][0]).toMatchObject({
      creatorProjectDirectory: project.directory,
      creatorRecordingId: "recording",
    });
    expect(startRun.mock.calls[0][0]).not.toHaveProperty("editorialOutputPath");

    run.reset();
    const result: CreatorProject["results"][number] = {
      id: "saved",
      workflow: "hosted-long-stream",
      recordingId: "recording",
      createdAt: "",
      status: "interrupted",
      outputPath: checkpoint,
      sidecarDir: root,
      sourceRevision: projectSourceRevision(project, "recording"),
      editorialRevision: JSON.stringify(project.editorial),
    };
    selectProject({ ...project, results: [result] });
    await resumeProjectRun(project, result);
    expect(startRun.mock.calls[1][0]).toMatchObject({
      creatorProjectDirectory: project.directory,
      creatorRecordingId: "recording",
      creatorResumeResultId: "saved",
    });
  });

  it("preserves both appearance changes when the saves overlap", async () => {
    await Promise.all([
      saveAppearance({ mode: "light" }),
      saveAppearance({ accent: "indigo" }),
    ]);
    expect(settingsStore.get().settings?.theme).toBe("sky");
  });
});
