import type { ProjectRecording } from "../../shared/creatorProject";
import { sourceKey } from "./autoEditDisplay";
import type { EditorialSourceSelection } from "./types";

/** Finds the project recording that holds the same media files, whichever role each file plays. */
export function findRecordingForSource(recordings: ProjectRecording[], source: EditorialSourceSelection): ProjectRecording | undefined {
  const key = sourceKey(source);
  return recordings.find((recording) => sourceKey(recording.source) === key)
    ?? recordings.find((recording) => recording.source.visualPath === source.visualPath);
}

/**
 * Auto-Edit edits one recording at a time. Upsert the edited source(s) into the
 * project's recordings instead of replacing the whole list, so other recordings
 * in the project survive a role swap, re-pick, or game title edit.
 */
export function upsertRecordings(
  recordings: ProjectRecording[],
  sources: EditorialSourceSelection[],
  ids: string[],
): ProjectRecording[] {
  const next = recordings.map((recording) => ({ ...recording }));
  sources.forEach((source, index) => {
    const id = ids[index];
    const existing = next.findIndex((recording) => recording.id === id);
    if (existing >= 0) next[existing] = { ...next[existing], source };
    else next.push({ id, source });
  });
  return next;
}

/** Resolves the recording id each source maps to, minting ids for new media. */
export function recordingIdsFor(recordings: ProjectRecording[], sources: EditorialSourceSelection[], mint: () => string): string[] {
  return sources.map((source) => findRecordingForSource(recordings, source)?.id ?? mint());
}
