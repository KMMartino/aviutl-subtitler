import type {
  EditorialCheckpointInspection,
  EditorialCheckpointStatus,
  EditorialSourceSelection,
  RunRequest,
} from "@canon/renderer/lib/types";
import { errorMessage } from "../lib/format";
import {
  dirname,
  defaultCheckpointPath,
  defaultExoPath,
  ensureExoExtension,
  joinPath,
  stem,
  validExoPath,
} from "../lib/paths";
import {
  buildSourceSelection,
  emptySlot,
  slotReady,
  speechSlotName,
  toSourceSpec,
  type MediaSlot,
  type SlotName,
  type SourceMode,
} from "../lib/autoEditSources";
import { createStore } from "./createStore";
import {
  bindProjectSource,
  projectStore,
  resumableProjectResults,
  sameMediaPath,
} from "./projectStore";
import { resumeProjectRun } from "./projectRuns";
import { readinessStore } from "./readinessStore";
import { isRunBusy, run, runStore } from "./runStore";
import { settingsStore } from "./settingsStore";
import { ui } from "./uiStore";

export type CheckpointMatch = {
  path: string;
  inspection: EditorialCheckpointInspection;
};
export type ResumeChoice = "resume" | "fresh";

export type AutoEditDraft = {
  mode: SourceMode;
  slots: Record<SlotName, MediaSlot>;
  audioTrack: number;
  gameTitle: string;
  outputPath: string;
  outputTouched: boolean;
  match: CheckpointMatch | null;
  matchLooking: boolean;
  resumeChoice: ResumeChoice;
  inspection: EditorialCheckpointInspection | null;
  checkpointStatus: EditorialCheckpointStatus | null;
  inspecting: boolean;
  inspectError: string;
};

const initialDraft = (): AutoEditDraft => ({
  mode: "paired",
  slots: { gameplay: emptySlot(), facecam: emptySlot(), single: emptySlot() },
  audioTrack: 0,
  gameTitle: "",
  outputPath: "",
  outputTouched: false,
  match: null,
  matchLooking: false,
  resumeChoice: "resume",
  inspection: null,
  checkpointStatus: null,
  inspecting: false,
  inspectError: "",
});

export const autoEditStore = createStore<AutoEditDraft>(initialDraft());

export type StartBlocker =
  "source" | "title" | "output" | "settings" | "analyzing";

export function selectionOf(
  draft: AutoEditDraft,
): EditorialSourceSelection | null {
  return buildSourceSelection(draft.mode, draft.slots);
}

/** The primary file the default output/checkpoint names are derived from. */
export function primaryPath(draft: AutoEditDraft): string {
  return draft.mode === "single"
    ? draft.slots.single.path
    : draft.slots.gameplay.path || draft.slots.facecam.path;
}

export function startBlockers(
  draft: AutoEditDraft,
  hasSettings: boolean,
  managedOutput = false,
): StartBlocker[] {
  const blockers: StartBlocker[] = [];
  const slots =
    draft.mode === "single"
      ? [draft.slots.single]
      : [draft.slots.gameplay, draft.slots.facecam];
  if (slots.some((slot) => slot.analyzing)) blockers.push("analyzing");
  if (!slots.every(slotReady) || !selectionOf(draft)) blockers.push("source");
  if (!draft.gameTitle.trim()) blockers.push("title");
  if (!managedOutput && !validExoPath(draft.outputPath))
    blockers.push("output");
  if (!hasSettings) blockers.push("settings");
  return blockers;
}

export function isCompatible(
  inspection: EditorialCheckpointInspection,
): boolean {
  return inspection.auto_edit?.compatible ?? inspection.matches_sources;
}

const slotTickets: Record<SlotName, number> = {
  gameplay: 0,
  facecam: 0,
  single: 0,
};
let lookupTicket = 0;
let inspectTicket = 0;

function invalidateCheckpoint(): void {
  lookupTicket++;
  inspectTicket++;
  autoEditStore.set({
    match: null,
    matchLooking: false,
    inspection: null,
    checkpointStatus: null,
    inspecting: false,
    inspectError: "",
  });
}

function isActiveSlot(name: SlotName): boolean {
  return (autoEditStore.get().mode === "single") === (name === "single");
}

function patchSlot(name: SlotName, slot: MediaSlot): void {
  autoEditStore.set((draft) => ({ slots: { ...draft.slots, [name]: slot } }));
}

function applyDefaultOutput(): void {
  const draft = autoEditStore.get();
  if (draft.outputTouched) return;
  autoEditStore.set({ outputPath: defaultExoPath(primaryPath(draft)) });
}

export const autoEdit = {
  setMode(mode: SourceMode) {
    const draft = autoEditStore.get();
    if (mode === draft.mode) return;
    invalidateCheckpoint();
    const audioTrack =
      draft.slots[speechSlotName(mode)].analysis?.audioTracks[0]?.audioIndex ??
      0;
    autoEditStore.set({ mode, audioTrack });
    applyDefaultOutput();
    void autoEdit.lookupCheckpoint();
  },

  async setSlot(name: SlotName, path: string) {
    const ticket = ++slotTickets[name];
    patchSlot(name, { path, analysis: null, analyzing: true, error: "" });
    if (isActiveSlot(name)) invalidateCheckpoint();
    applyDefaultOutput();
    try {
      const analysis = await window.subtitler.analyzeMedia(path);
      if (ticket !== slotTickets[name]) return;
      patchSlot(name, { path, analysis, analyzing: false, error: "" });
      if (name === speechSlotName(autoEditStore.get().mode))
        autoEditStore.set({
          audioTrack: analysis.audioTracks[0]?.audioIndex ?? 0,
        });
    } catch (error) {
      if (ticket !== slotTickets[name]) return;
      patchSlot(name, {
        path,
        analysis: null,
        analyzing: false,
        error: errorMessage(error),
      });
    }
    if (isActiveSlot(name)) void autoEdit.lookupCheckpoint();
  },

  clearSlot(name: SlotName) {
    slotTickets[name]++;
    patchSlot(name, emptySlot());
    if (isActiveSlot(name)) invalidateCheckpoint();
    applyDefaultOutput();
  },

  /** Swaps which file is gameplay and which is facecam. */
  swapRoles() {
    const { slots } = autoEditStore.get();
    if (slots.gameplay.analyzing || slots.facecam.analyzing) return;
    slotTickets.gameplay++;
    slotTickets.facecam++;
    invalidateCheckpoint();
    autoEditStore.set({
      slots: { ...slots, gameplay: slots.facecam, facecam: slots.gameplay },
    });
    const facecam = autoEditStore.get().slots.facecam;
    autoEditStore.set({
      audioTrack: facecam.analysis?.audioTracks[0]?.audioIndex ?? 0,
    });
    applyDefaultOutput();
    void autoEdit.lookupCheckpoint();
  },

  async pickFiles(name: SlotName) {
    const chosen =
      name === "single"
        ? await window.subtitler.chooseInputFile()
        : await window.subtitler.chooseInputFiles();
    const paths = Array.isArray(chosen) ? chosen : chosen ? [chosen] : [];
    await autoEdit.assignFiles(name, paths);
  },

  /** Assigns the first file to the targeted slot and the second to the other paired slot. */
  async assignFiles(name: SlotName, paths: string[]) {
    if (!paths.length) return;
    if (name === "single" || paths.length === 1) {
      await autoEdit.setSlot(name, paths[0]);
      return;
    }
    const other: SlotName = name === "gameplay" ? "facecam" : "gameplay";
    await Promise.all([
      autoEdit.setSlot(name, paths[0]),
      autoEdit.setSlot(other, paths[1]),
    ]);
  },

  setAudioTrack(audioTrack: number) {
    autoEditStore.set({ audioTrack });
  },
  setGameTitle(gameTitle: string) {
    autoEditStore.set({ gameTitle });
  },
  setOutputPath(outputPath: string) {
    autoEditStore.set({ outputPath, outputTouched: true });
  },
  useDefaultOutput() {
    autoEditStore.set({ outputTouched: false });
    applyDefaultOutput();
  },
  setResumeChoice(resumeChoice: ResumeChoice) {
    autoEditStore.set({ resumeChoice });
  },

  async chooseOutput() {
    const draft = autoEditStore.get();
    const chosen = await window.subtitler.chooseOutputFile(
      draft.outputPath || defaultExoPath(primaryPath(draft)) || undefined,
    );
    if (chosen) autoEdit.setOutputPath(ensureExoExtension(chosen));
  },

  async lookupCheckpoint() {
    const ticket = ++lookupTicket;
    const selection = selectionOf(autoEditStore.get());
    if (!selection) {
      autoEditStore.set({ match: null, matchLooking: false });
      return;
    }
    autoEditStore.set({ matchLooking: true });
    try {
      const found = await window.subtitler.findEditorialCheckpoint([selection]);
      if (ticket !== lookupTicket) return;
      const draft = autoEditStore.get();
      autoEditStore.set({
        match: found,
        matchLooking: false,
        resumeChoice: "resume",
        gameTitle:
          draft.gameTitle ||
          found?.inspection.project_request.titleOrGame ||
          "",
      });
    } catch {
      if (ticket === lookupTicket)
        autoEditStore.set({ match: null, matchLooking: false });
    }
  },

  /** On-demand: reads checkpoint compatibility and per-stage status without starting a run. */
  async inspect(path: string) {
    const ticket = ++inspectTicket;
    const selection = selectionOf(autoEditStore.get());
    autoEditStore.set({ inspecting: true, inspectError: "" });
    try {
      const [inspection, checkpointStatus] = await Promise.all([
        window.subtitler.inspectEditorialCheckpoint(
          path,
          selection ? [toSourceSpec(selection)] : undefined,
        ),
        window.subtitler.getEditorialCheckpointStatus(path),
      ]);
      if (ticket !== inspectTicket) return;
      autoEditStore.set({ inspection, checkpointStatus, inspecting: false });
    } catch (error) {
      if (ticket === inspectTicket)
        autoEditStore.set({
          inspecting: false,
          inspectError: errorMessage(error),
        });
    }
  },

  async startNew() {
    const draft = autoEditStore.get();
    const selection = selectionOf(draft);
    const settings = settingsStore.get().settings;
    const configPath = settingsStore.get().configPaths["hosted-long-stream"];
    if (
      !selection ||
      !settings ||
      !configPath ||
      readinessStore.get().status !== "ready" ||
      startBlockers(draft, true, Boolean(projectStore.get().project)).length ||
      isRunBusy(runStore.get()) ||
      projectStore.get().busy
    )
      return;
    run.begin();
    ui.setDrawer(false);
    try {
      const binding = await bindProjectSource(selection, "hosted-long-stream");
      let checkpoint = defaultCheckpointPath(selection.path);
      if (
        !binding.creatorProjectDirectory &&
        (await window.subtitler.pathExists(checkpoint))
      ) {
        checkpoint = joinPath(
          dirname(checkpoint),
          `${stem(selection.path)}-editorial-${Date.now()}.json`,
        );
      }
      void window.subtitler
        .rememberEditorialGame(draft.gameTitle.trim())
        .catch(() => undefined);
      const request: RunRequest = {
        ...baseRequest(settings, configPath, draft.audioTrack),
        ...binding,
        inputPath: selection.path,
        outputPath: checkpoint,
        editorialProject: {
          titleOrGame: draft.gameTitle.trim(),
          sources: [selection],
          objective: "",
          targetDurationMinSeconds: 60,
          targetDurationMaxSeconds: 60,
          outputLocale: settings.appLocale,
        },
        ...(!binding.creatorProjectDirectory
          ? { editorialOutputPath: draft.outputPath }
          : {}),
      };
      await run.launch(request);
    } catch (error) {
      run.failStart(errorMessage(error));
    }
  },

  /** Resumes a checkpoint: the current draft's sources when they match, otherwise the stored ones. */
  async resume(checkpointPath: string) {
    const settings = settingsStore.get().settings;
    const configPath = settingsStore.get().configPaths["hosted-long-stream"];
    if (
      !settings ||
      !configPath ||
      !checkpointPath ||
      readinessStore.get().status !== "ready" ||
      isRunBusy(runStore.get()) ||
      projectStore.get().busy
    )
      return;
    const { project } = projectStore.get();
    const result =
      project &&
      resumableProjectResults(project).find(({ outputPath }) =>
        sameMediaPath(outputPath, checkpointPath),
      );
    if (project && result) {
      await resumeProjectRun(project, result);
      return;
    }
    const previous = runStore.get();
    if (
      previous.projectDirectory &&
      sameMediaPath(previous.checkpoint, checkpointPath)
    )
      return;
    run.begin();
    ui.setDrawer(false);
    try {
      const draft = autoEditStore.get();
      let selection = selectionOf(draft);
      if (!selection || draft.match?.path !== checkpointPath) {
        const inspection =
          await window.subtitler.inspectEditorialCheckpoint(checkpointPath);
        selection = inspection.project_request.sources[0] ?? null;
      }
      if (!selection)
        throw new Error("This checkpoint has no recorded source to resume.");
      const request: RunRequest = {
        ...baseRequest(settings, configPath, draft.audioTrack),
        inputPath: checkpointPath,
        outputPath: checkpointPath,
        editorialCheckpoint: checkpointPath,
        editorialCheckpointSources: [toSourceSpec(selection)],
        editorialRestartFrom: "compatible",
      };
      await run.launch(request);
    } catch (error) {
      run.failStart(errorMessage(error));
    }
  },

  /** Resume after a pause, using the checkpoint reported by the run. */
  async resumePaused() {
    const checkpoint = runStore.get().checkpoint;
    if (checkpoint) await autoEdit.resume(checkpoint);
  },

  reset() {
    slotTickets.gameplay++;
    slotTickets.facecam++;
    slotTickets.single++;
    lookupTicket++;
    inspectTicket++;
    autoEditStore.replace(initialDraft());
  },
};

function baseRequest(
  settings: NonNullable<ReturnType<typeof settingsStore.get>["settings"]>,
  configPath: string,
  audioTrack: number,
) {
  return {
    workflow: "hosted-long-stream" as const,
    configPath,
    envFile: settings.envFile,
    audioTrack,
    profile: false,
    sidecarsEnabled: false,
    cutSilenceEncoderPreset: settings.cutSilenceEncoderPreset,
    silencePreviewHeight: settings.silencePreviewHeight,
    silencePreviewFps: settings.silencePreviewFps,
  };
}
