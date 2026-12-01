import type { CutSilenceMode } from "@canon/renderer/lib/types";
import { workflowCatalog } from "@canon/shared/workflowCatalog";
import { buildSourceSelection, emptySlot } from "../../lib/autoEditSources";
import { errorMessage } from "../../lib/format";
import {
  dirname,
  ensureExoExtension,
  isAbsolutePath,
  joinPath,
  stem,
} from "../../lib/paths";
import { runOptions } from "../../lib/runRequest";
import { createStore } from "../../state/createStore";
import { bindProjectSource, projectStore } from "../../state/projectStore";
import { isRunBusy, run, runStore } from "../../state/runStore";
import { saveWorkflowConfig, settingsStore } from "../../state/settingsStore";

type SubtitleMode = "local" | "hosted";
type Options = {
  cutSilenceMode?: CutSilenceMode;
  renderCutVideo?: boolean;
  broll?: boolean;
};

export const subtitlesStore = createStore({
  mode: null as SubtitleMode | null,
  source: emptySlot(),
  audioTrack: null as number | null,
  output: null as string | null,
  sidecars: null as string | null,
  options: {} as Partial<Record<SubtitleMode, Options>>,
});
let mediaTicket = 0;

export async function setSubtitleInput(path: string) {
  const ticket = ++mediaTicket;
  subtitlesStore.set({
    source: { path, analyzing: true, analysis: null, error: "" },
  });
  try {
    const analysis = await window.subtitler.analyzeMedia(path);
    if (ticket !== mediaTicket) return;
    const draft = subtitlesStore.get();
    const state = settingsStore.get();
    const { mode } = subtitleOptions(draft, state);
    const preferredTrack =
      draft.audioTrack ?? state.configs[mode]?.audio?.track;
    subtitlesStore.set({
      source: { path, analysis, analyzing: false, error: "" },
      audioTrack:
        analysis.audioTracks.find(
          ({ audioIndex }) => audioIndex === preferredTrack,
        )?.audioIndex ??
        analysis.audioTracks[0]?.audioIndex ??
        0,
    });
  } catch (error) {
    if (ticket === mediaTicket)
      subtitlesStore.set({
        source: {
          path,
          analysis: null,
          analyzing: false,
          error: errorMessage(error),
        },
      });
  }
}

export function subtitleOptions(
  draft: ReturnType<typeof subtitlesStore.get>,
  state: ReturnType<typeof settingsStore.get>,
) {
  const mode =
    draft.mode ??
    (state.settings?.selectedWorkflow === "local" ? "local" : "hosted");
  const config = state.configs[mode]?.additional_settings;
  const cut = draft.options[mode]?.cutSilenceMode ?? config?.cut_silence_mode;
  const cutSilenceMode: CutSilenceMode =
    cut === "automatic" || cut === "review" ? cut : "off";
  const suffix = workflowCatalog[mode].outputSuffix;
  const input = draft.source.path;
  return {
    mode,
    cutSilenceMode,
    renderCutVideo:
      draft.options[mode]?.renderCutVideo ?? Boolean(config?.render_cut_video),
    broll:
      mode === "hosted" &&
      (draft.options[mode]?.broll ??
        (config?.broll_mode === "automatic" ||
          config?.broll_mode === "review")),
    output: (
      draft.output ??
      (input && joinPath(dirname(input), stem(input) + suffix + ".exo"))
    ).trim(),
    sidecars: (
      draft.sidecars ??
      (input && joinPath(dirname(input), "subtitle_files"))
    ).trim(),
  };
}

export function patchSubtitleOptions(mode: SubtitleMode, patch: Options) {
  subtitlesStore.set(({ options }) => ({
    options: { ...options, [mode]: { ...options[mode], ...patch } },
  }));
}

export async function startSubtitles() {
  const draft = subtitlesStore.get();
  const state = settingsStore.get();
  const { settings } = state;
  const { mode, cutSilenceMode, renderCutVideo, broll, output, sidecars } =
    subtitleOptions(draft, state);
  const configPath = state.configPaths[mode];
  const { source } = draft;
  const managed = Boolean(projectStore.get().project);
  if (
    !settings ||
    !configPath ||
    !source.analysis?.audioTracks.length ||
    (!managed &&
      (!isAbsolutePath(output) ||
        (settings.sidecarsEnabled && sidecars && !isAbsolutePath(sidecars)))) ||
    (cutSilenceMode !== "off" && !source.analysis.videoCodec) ||
    isRunBusy(runStore.get()) ||
    projectStore.get().busy
  )
    return;
  run.begin("subtitles");
  try {
    const selection = buildSourceSelection("single", {
      single: source,
      gameplay: emptySlot(),
      facecam: emptySlot(),
    });
    if (!selection) throw new Error("Choose a recording to transcribe.");
    const binding = await bindProjectSource(selection, mode);
    await saveWorkflowConfig(mode, {
      additional_settings: {
        cut_silence_mode: cutSilenceMode,
        render_cut_video: cutSilenceMode !== "off" && renderCutVideo,
        broll_mode: broll ? "automatic" : "off",
      },
    });
    await run.launch({
      ...runOptions(settings, mode, configPath),
      ...binding,
      inputPath: source.path,
      outputPath: managed
        ? joinPath(dirname(source.path), stem(source.path) + ".exo")
        : ensureExoExtension(output),
      audioTrack: draft.audioTrack ?? 0,
      sidecarDir:
        !managed && settings.sidecarsEnabled
          ? sidecars || undefined
          : undefined,
      sidecarsEnabled: settings.sidecarsEnabled,
      profile: Boolean(state.configs[mode]?.diagnostics?.profile),
    });
  } catch (error) {
    run.failStart(errorMessage(error));
  }
}
