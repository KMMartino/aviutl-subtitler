import { describe, expect, it } from "vitest";
import { aspectLabel, formatClock, formatFrameRate, previewAspect, sourceKey } from "./autoEditDisplay";

describe("auto-edit source display", () => {
  it("formats recording durations as clock time", () => {
    expect(formatClock(12746)).toBe("3:32:26");
    expect(formatClock(65)).toBe("1:05");
    expect(formatClock(0)).toBe("");
    expect(formatClock(null)).toBe("");
  });

  it("labels familiar aspect ratios and falls back to a decimal ratio", () => {
    expect(aspectLabel(3360, 1440)).toBe("21:9");
    expect(aspectLabel(1920, 1080)).toBe("16:9");
    expect(aspectLabel(1080, 1920)).toBe("9:16");
    expect(aspectLabel(1000, 100)).toBe("10.00:1");
    expect(aspectLabel(null, 1080)).toBe("");
  });

  it("clamps preview frames so the reserved preview slot never grows", () => {
    expect(previewAspect(1920, 1080)).toBeCloseTo(16 / 9);
    expect(previewAspect(5120, 1080)).toBeCloseTo(21 / 9);
    expect(previewAspect(null, null)).toBeCloseTo(16 / 9);
  });

  it("formats frame rates compactly", () => {
    expect(formatFrameRate(60)).toBe("60 fps");
    expect(formatFrameRate(59.94006)).toBe("59.94 fps");
    expect(formatFrameRate(null)).toBe("");
  });

  it("identifies a recording by its files regardless of role assignment", () => {
    const pair = { visualPath: "C:\\rec\\game.mkv", audioPath: "C:\\rec\\cam.mp4" };
    const swapped = { visualPath: pair.audioPath, audioPath: pair.visualPath };
    expect(sourceKey(pair)).toBe(sourceKey(swapped));
    expect(sourceKey({ visualPath: "C:\\rec\\game.mkv", audioPath: "C:\\rec\\game.mkv" })).not.toBe(sourceKey(pair));
    expect(sourceKey(null)).toBe("");
  });
});
