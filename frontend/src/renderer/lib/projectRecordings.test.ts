import { describe, expect, it } from "vitest";
import type { ProjectRecording } from "../../shared/creatorProject";
import type { EditorialSourceSelection } from "./types";
import { findRecordingForSource, recordingIdsFor, upsertRecordings } from "./projectRecordings";

const single = (path: string): EditorialSourceSelection => ({
  path, durationSeconds: 60, mode: "single", audioPath: path, visualPath: path, audioDurationSeconds: 60, visualDurationSeconds: 60,
  width: 1920, height: 1080, audioWidth: 1920, audioHeight: 1080, frameRate: 60, audioFrameRate: 60, pairingBasis: "single", roleConfirmed: true,
});
const pair = (visualPath: string, audioPath: string): EditorialSourceSelection => ({
  ...single(visualPath), mode: "paired", audioPath, pairingBasis: "manual", audioWidth: 1280, audioHeight: 720,
});

describe("auto-edit project recordings", () => {
  const recordings: ProjectRecording[] = [
    { id: "a", source: single("C:\\rec\\one.mkv") },
    { id: "b", source: pair("C:\\rec\\two-game.mkv", "C:\\rec\\two-cam.mp4") },
    { id: "c", source: single("C:\\rec\\three.mkv") },
  ];

  it("keeps the other project recordings when the selected recording changes", () => {
    const swapped = pair("C:\\rec\\two-cam.mp4", "C:\\rec\\two-game.mkv");
    const ids = recordingIdsFor(recordings, [swapped], () => "new");
    expect(ids).toEqual(["b"]);
    const next = upsertRecordings(recordings, [swapped], ids);
    expect(next.map((recording) => recording.id)).toEqual(["a", "b", "c"]);
    expect(next[1].source.visualPath).toBe("C:\\rec\\two-cam.mp4");
    expect(recordings[1].source.visualPath).toBe("C:\\rec\\two-game.mkv");
  });

  it("appends newly picked media as a new recording", () => {
    const fresh = single("D:\\new.mkv");
    const ids = recordingIdsFor(recordings, [fresh], () => "minted");
    expect(upsertRecordings(recordings, [fresh], ids).map((recording) => recording.id)).toEqual(["a", "b", "c", "minted"]);
  });

  it("leaves recordings untouched when the selection is cleared", () => {
    expect(upsertRecordings(recordings, [], [])).toEqual(recordings);
  });

  it("matches a gameplay file that later gained a facecam pair", () => {
    expect(findRecordingForSource(recordings, pair("C:\\rec\\one.mkv", "C:\\rec\\one-cam.mp4"))?.id).toBe("a");
  });
});
