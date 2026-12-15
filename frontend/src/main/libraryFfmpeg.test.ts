import { describe, expect, it, vi } from "vitest";
import type { RuntimePaths } from "./paths";

const mocks = vi.hoisted(() => ({ execFile: vi.fn(), spawnSync: vi.fn() }));
vi.mock("node:child_process", () => mocks);
import { resolveLibraryFfmpegCommand } from "./ffmpegManager";

describe("library FFmpeg setup", () => {
  it("keeps the event loop responsive and shares probes across 32 requests", async () => {
    const complete: Array<() => void> = [];
    mocks.execFile.mockImplementation((_file, _args, _options, callback) => {
      complete.push(() => callback(null, "fixture version", ""));
    });
    const paths = { managedFfmpegRoot: "nonexistent-library-test-tools" } as RuntimePaths;
    const requests = Array.from({ length: 32 }, () => resolveLibraryFfmpegCommand("ffmpeg", paths));
    await new Promise<void>((resolve) => setImmediate(resolve));
    expect(mocks.spawnSync).not.toHaveBeenCalled();
    expect(mocks.execFile).toHaveBeenCalledTimes(2);
    complete.forEach(finish => finish());
    expect(await Promise.all(requests)).toEqual(Array(32).fill("ffmpeg"));
    expect(await resolveLibraryFfmpegCommand("ffprobe", paths)).toBe("ffprobe");
    expect(mocks.execFile).toHaveBeenCalledTimes(2);
  });
});
