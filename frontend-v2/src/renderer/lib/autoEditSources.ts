import type { AutoEditSourceSpec, EditorialSourceSelection, MediaAnalysis } from "@canon/renderer/lib/types";

export type SourceMode = "paired" | "single";
export type MediaSlot = { path: string; analysis: MediaAnalysis | null; analyzing: boolean; error: string };
export type SlotName = "gameplay" | "facecam" | "single";

export const emptySlot = (): MediaSlot => ({ path: "", analysis: null, analyzing: false, error: "" });

export function slotReady(slot: MediaSlot): boolean {
  return Boolean(slot.path && slot.analysis && !slot.analyzing);
}

const frameRate = (analysis: MediaAnalysis): number | null => analysis.averageFrameRate ?? analysis.nominalFrameRate;
const duration = (analysis: MediaAnalysis): number => analysis.durationSeconds ?? 0;

/**
 * Builds the single editorial source auto-edit accepts.
 * Paired: gameplay is the visual recording and facecam is the speech/audio recording
 * (the backend requires the facecam as speech source). Roles are confirmed by explicit slot assignment.
 */
export function buildSourceSelection(mode: SourceMode, slots: Record<SlotName, MediaSlot>): EditorialSourceSelection | null {
  if (mode === "single") {
    const slot = slots.single;
    if (!slot.analysis || !slot.path) return null;
    const analysis = slot.analysis;
    return {
      path: slot.path,
      durationSeconds: duration(analysis),
      mode: "single",
      audioPath: slot.path,
      visualPath: slot.path,
      audioDurationSeconds: duration(analysis),
      visualDurationSeconds: duration(analysis),
      width: analysis.width,
      height: analysis.height,
      audioWidth: analysis.width,
      audioHeight: analysis.height,
      frameRate: frameRate(analysis),
      audioFrameRate: frameRate(analysis),
      pairingBasis: "single",
      roleConfirmed: true,
    };
  }
  const { gameplay, facecam } = slots;
  if (!gameplay.analysis || !facecam.analysis || !gameplay.path || !facecam.path) return null;
  if (gameplay.path === facecam.path) return null;
  return {
    path: gameplay.path,
    durationSeconds: duration(gameplay.analysis),
    mode: "paired",
    audioPath: facecam.path,
    visualPath: gameplay.path,
    audioDurationSeconds: duration(facecam.analysis),
    visualDurationSeconds: duration(gameplay.analysis),
    width: gameplay.analysis.width,
    height: gameplay.analysis.height,
    audioWidth: facecam.analysis.width,
    audioHeight: facecam.analysis.height,
    frameRate: frameRate(gameplay.analysis),
    audioFrameRate: frameRate(facecam.analysis),
    pairingBasis: "manual",
    roleConfirmed: true,
    speechSource: "facecam",
  };
}

export function toSourceSpec(source: EditorialSourceSelection): AutoEditSourceSpec {
  return {
    mode: source.mode,
    visualPath: source.visualPath,
    audioPath: source.audioPath,
    roleConfirmed: source.roleConfirmed,
    ...(source.speechSource ? { speechSource: source.speechSource } : {}),
  };
}

export const DURATION_MISMATCH_SECONDS = 2;

/** Seconds of difference when gameplay and facecam durations disagree beyond the tolerance, else null. */
export function durationMismatch(gameplay: MediaSlot, facecam: MediaSlot): number | null {
  const gameplaySeconds = gameplay.analysis?.durationSeconds;
  const facecamSeconds = facecam.analysis?.durationSeconds;
  if (gameplaySeconds == null || facecamSeconds == null) return null;
  const difference = Math.abs(gameplaySeconds - facecamSeconds);
  return difference > DURATION_MISMATCH_SECONDS ? difference : null;
}

/** The slot whose file carries speech (and therefore the selectable audio track). */
export function speechSlotName(mode: SourceMode): SlotName {
  return mode === "single" ? "single" : "facecam";
}
