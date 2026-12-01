import { EventEmitter } from "node:events";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { describe, expect, it, vi } from "vitest";
import type { MediaAssetSummary } from "../renderer/lib/types";

const mocks = vi.hoisted(() => ({ spawn: vi.fn() }));
vi.mock("node:child_process", () => mocks);
import { ensureMediaThumbnail } from "./mediaLibraryThumbnails";

describe("library thumbnail scheduling", () => {
  it("shares duplicate work, bounds overlapping requests, and reuses existing files", async () => {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), "subutl-thumbnails-"));
    const children: Array<{ child: EventEmitter; output: string }> = [];
    mocks.spawn.mockImplementation((_command: string, args: string[]) => {
      const child = Object.assign(new EventEmitter(), { stderr: new EventEmitter(), kill: vi.fn() });
      children.push({ child, output: args.at(-1)! });
      return child;
    });
    try {
      const source = path.join(root, "source.mp4");
      fs.writeFileSync(source, "video");
      const asset = (id: string) => ({ canonicalPath: source, quickFingerprint: id, availability: "active", mediaKind: "video" }) as MediaAssetSummary;
      const cache = path.join(root, "cache");
      const first = ensureMediaThumbnail(asset("a"), cache, "ffmpeg");
      expect(ensureMediaThumbnail(asset("a"), cache, "ffmpeg")).toBe(first);
      const second = ensureMediaThumbnail(asset("b"), cache, "ffmpeg");
      const third = ensureMediaThumbnail(asset("c"), cache, "ffmpeg");
      await vi.waitFor(() => expect(children).toHaveLength(2));
      const complete = (index: number) => {
        fs.writeFileSync(children[index].output, "jpeg");
        children[index].child.emit("close", 0);
      };
      complete(0);
      await vi.waitFor(() => expect(children).toHaveLength(3));
      complete(1);
      complete(2);
      const results = await Promise.all([first, second, third]);
      expect(results.every((file) => fs.existsSync(file))).toBe(true);
      expect(await ensureMediaThumbnail(asset("a"), cache, "ffmpeg")).toBe(results[0]);
      expect(children).toHaveLength(3);
    } finally {
      fs.rmSync(root, { recursive: true, force: true });
    }
  });
});
