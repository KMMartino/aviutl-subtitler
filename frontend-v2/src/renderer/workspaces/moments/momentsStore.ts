import type {
  AcquiredSource,
  MomentExtractionRequest,
  SourceRange,
} from "@canon/renderer/lib/types";
import { emptySlot, slotReady } from "../../lib/autoEditSources";
import { errorMessage } from "../../lib/format";
import { dirname, joinPath, stem } from "../../lib/paths";
import { runOptions } from "../../lib/runRequest";
import { createStore } from "../../state/createStore";
import { isRunBusy, run, runStore } from "../../state/runStore";
import { settingsStore } from "../../state/settingsStore";

export function timeSeconds(text: string) {
  const parts = text.trim().split(":");
  const values = parts.map(Number);
  if (
    parts.length > 3 ||
    parts.some(
      (part, index) =>
        !(index === parts.length - 1 ? /^\d+(\.\d{1,3})?$/ : /^\d+$/).test(
          part,
        ) ||
        (index > 0 && values[index] >= 60),
    )
  )
    return NaN;
  const seconds = values.reduce((sum, value) => sum * 60 + value, 0);
  return Number.isFinite(seconds) ? seconds : NaN;
}

export function parseRange(
  start: string,
  end: string,
  duration?: number | null,
): SourceRange | null {
  const startSec = start.trim() ? timeSeconds(start) : 0;
  const endSec = end.trim() ? timeSeconds(end) : undefined;
  if (
    !Number.isFinite(startSec) ||
    (endSec !== undefined && (!Number.isFinite(endSec) || endSec <= startSec))
  )
    return null;
  if (
    duration &&
    (startSec >= duration || (endSec !== undefined && endSec > duration + 0.05))
  )
    return null;
  return endSec === undefined ? { startSec } : { startSec, endSec };
}

export function acquisitionOrigin(acquired: AcquiredSource) {
  return {
    originOffsetSec: acquired.sourceStartSec,
    sourceUrl: acquired.origin.sourcePageUrl || acquired.origin.sourceUrl,
    boundedEnd:
      acquired.sourceEndSec <
      (acquired.origin.durationSec ?? acquired.sourceEndSec),
  };
}

type SlotName = "gameplay" | "facecam";
export const momentsStore = createStore({
  gameplay: emptySlot(),
  facecam: emptySlot(),
  acquired: null as AcquiredSource | null,
  speechSource: "gameplay" as SlotName,
  audioTrack: 0,
  url: "",
  start: "",
  end: "",
  query: "",
  acquiring: false,
  cancelling: false,
  progress: null as number | null,
  outdated: false,
  error: "",
});

const tickets = { gameplay: 0, facecam: 0 };
export function selectMomentSpeech(speechSource: SlotName) {
  momentsStore.set({
    speechSource,
    audioTrack:
      momentsStore.get()[speechSource].analysis?.audioTracks[0]?.audioIndex ??
      0,
  });
}

export function clearMomentFacecam() {
  ++tickets.facecam;
  momentsStore.set({ facecam: emptySlot() });
  selectMomentSpeech("gameplay");
}

export async function setMomentInput(
  slot: SlotName,
  path: string,
  acquired: AcquiredSource | null = null,
) {
  const ticket = ++tickets[slot];
  momentsStore.set({
    [slot]: { path, analyzing: true, analysis: null, error: "" },
    ...(slot === "gameplay" ? { acquired } : {}),
  });
  try {
    const analysis = await window.subtitler.analyzeMedia(path);
    if (tickets[slot] !== ticket) return;
    momentsStore.set({
      [slot]: { path, analysis, analyzing: false, error: "" },
    });
    if (momentsStore.get().speechSource === slot) selectMomentSpeech(slot);
  } catch (error) {
    if (tickets[slot] === ticket)
      momentsStore.set({
        [slot]: {
          path,
          analysis: null,
          analyzing: false,
          error: errorMessage(error),
        },
      });
  }
}

export async function acquireMomentSource() {
  const draft = momentsStore.get();
  const range = parseRange(draft.start, draft.end);
  if (
    !range ||
    !draft.url.trim() ||
    draft.acquiring ||
    isRunBusy(runStore.get())
  )
    return;
  momentsStore.set({
    acquiring: true,
    cancelling: false,
    error: "",
    progress: null,
  });
  const api = window.subtitler;
  const stopProgress = api.onSourceProgress((progress) =>
    momentsStore.set({ progress }),
  );
  const stopOutdated = api.onYtDlpOutdated(() =>
    momentsStore.set({ outdated: true }),
  );
  try {
    const acquired = await api.acquireSource(
      draft.url.trim(),
      draft.start.trim() || draft.end.trim() ? range : undefined,
    );
    if (momentsStore.get().cancelling) return;
    clearMomentFacecam();
    momentsStore.set({ url: "", start: "", end: "" });
    await setMomentInput("gameplay", acquired.path, acquired);
  } catch (error) {
    if (!momentsStore.get().cancelling)
      momentsStore.set({ error: errorMessage(error) });
  } finally {
    stopProgress();
    stopOutdated();
    momentsStore.set({ acquiring: false, cancelling: false, progress: null });
  }
}

export async function cancelMomentSource() {
  if (!momentsStore.get().acquiring || momentsStore.get().cancelling) return;
  momentsStore.set({ cancelling: true });
  try {
    await window.subtitler.cancelSourceAcquisition();
  } catch (error) {
    momentsStore.set({ cancelling: false, error: errorMessage(error) });
  }
}

export function buildMomentSpec(
  draft: ReturnType<typeof momentsStore.get>,
  locale: MomentExtractionRequest["locale"],
): MomentExtractionRequest | null {
  const { gameplay, facecam, speechSource, acquired } = draft;
  const range = parseRange(
    draft.start,
    draft.end,
    gameplay.analysis?.durationSeconds,
  );
  const query = draft.query.trim();
  if (
    !range ||
    !query ||
    draft.acquiring ||
    draft.url.trim() ||
    !slotReady(gameplay) ||
    !gameplay.analysis?.videoCodec ||
    !draft[speechSource].analysis?.audioTracks.length ||
    (facecam.path && (!slotReady(facecam) || !facecam.analysis?.videoCodec))
  )
    return null;
  return {
    ...range,
    query,
    sourcePath: gameplay.path,
    ...(facecam.path ? { facecamPath: facecam.path } : {}),
    speechSource,
    locale,
    ...(acquired ? acquisitionOrigin(acquired) : { originOffsetSec: 0 }),
  };
}

export async function startMoments() {
  const { settings, configPaths } = settingsStore.get();
  const configPath = configPaths["hosted-long-stream"];
  const draft = momentsStore.get();
  if (!settings || !configPath || isRunBusy(runStore.get())) return;
  const moments = buildMomentSpec(draft, settings.appLocale);
  if (!moments) return;
  run.begin("moments");
  try {
    await run.launch({
      ...runOptions(settings, "hosted-long-stream", configPath),
      profile: true,
      sidecarsEnabled: true,
      inputPath: moments.sourcePath,
      outputPath: joinPath(
        dirname(moments.sourcePath),
        stem(moments.sourcePath) + ".moments-" + Date.now() + ".json",
      ),
      audioTrack: draft.audioTrack,
      moments,
    });
  } catch (error) {
    run.failStart(errorMessage(error));
  }
}
