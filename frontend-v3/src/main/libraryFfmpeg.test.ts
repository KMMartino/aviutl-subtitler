import { EventEmitter } from "node:events";
import { describe, expect, it, vi } from "vitest";
import type { RuntimePaths } from "./paths";

const mocks = vi.hoisted(() => ({ spawn: vi.fn(), spawnSync: vi.fn() }));
vi.mock("node:child_process", () => mocks);
import { resolveLibraryFfmpegCommand } from "./ffmpegManager";

describe("library FFmpeg setup", () => {
  it("keeps the event loop responsive and shares probes across 32 requests", async () => {
    const children: EventEmitter[] = [];
    mocks.spawn.mockImplementation(() => {
      const child = Object.assign(new EventEmitter(), { stdout: new EventEmitter(), stderr: new EventEmitter() });
      children.push(child);
      return child;
    });
    const paths = { managedFfmpegRoot: "nonexistent-library-test-tools" } as RuntimePaths;
    const requests = Array.from({ length: 32 }, () => resolveLibraryFfmpegCommand("ffmpeg", paths));
    await new Promise<void>((resolve) => setImmediate(resolve));
    expect(mocks.spawnSync).not.toHaveBeenCalled();
    expect(mocks.spawn).toHaveBeenCalledTimes(2);
    children.forEach((child) => child.emit("exit", 0));
    expect(await Promise.all(requests)).toEqual(Array(32).fill("ffmpeg"));
    expect(await resolveLibraryFfmpegCommand("ffprobe", paths)).toBe("ffprobe");
    expect(mocks.spawn).toHaveBeenCalledTimes(2);
  });
});
