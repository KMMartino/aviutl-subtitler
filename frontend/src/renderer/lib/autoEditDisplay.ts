import type { EditorialSourceSelection } from "./types";

export function basename(filePath: string): string {
  return filePath.split(/[\\/]/).pop() ?? filePath;
}

/** `h:mm:ss` (or `m:ss` under an hour); empty for unknown or non-positive durations. */
export function formatClock(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds <= 0) return "";
  const total = Math.round(seconds);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const ss = s.toString().padStart(2, "0");
  return h > 0 ? `${h}:${m.toString().padStart(2, "0")}:${ss}` : `${m}:${ss}`;
}

/** Nearest familiar aspect label for a frame size, e.g. `16:9`, `21:9`, `9:16`. */
export function aspectLabel(width: number | null | undefined, height: number | null | undefined): string {
  if (!width || !height || width <= 0 || height <= 0) return "";
  const ratio = width / height;
  const known: Array<[string, number]> = [["32:9", 32 / 9], ["21:9", 21 / 9], ["16:9", 16 / 9], ["16:10", 16 / 10], ["3:2", 3 / 2], ["4:3", 4 / 3], ["1:1", 1], ["3:4", 3 / 4], ["9:16", 9 / 16]];
  const [label, value] = known.reduce((best, entry) => Math.abs(entry[1] - ratio) < Math.abs(best[1] - ratio) ? entry : best);
  return Math.abs(value - ratio) / value < 0.06 ? label : `${(ratio).toFixed(2)}:1`;
}

/** Preview frame aspect ratio, clamped so the reserved preview slot never resizes. */
export function previewAspect(width: number | null | undefined, height: number | null | undefined, fallback = 16 / 9): number {
  if (!width || !height || width <= 0 || height <= 0) return fallback;
  return Math.min(Math.max(width / height, 9 / 16), 21 / 9);
}

export function formatFrameRate(rate: number | null | undefined): string {
  if (!rate || !Number.isFinite(rate) || rate <= 0) return "";
  return `${Number.isInteger(rate) ? rate : Math.round(rate * 100) / 100} fps`;
}

/** Stable identity for a recording regardless of which file currently plays which role. */
export function sourceKey(source: Pick<EditorialSourceSelection, "visualPath" | "audioPath"> | null | undefined): string {
  if (!source) return "";
  return Array.from(new Set([source.visualPath, source.audioPath].filter(Boolean))).sort().join("\u0000");
}
