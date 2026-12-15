import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { deleteManagedFfmpeg, FFMPEG_ARTIFACT, managedFfmpegBinDir, resolveFfmpegCommand } from "./ffmpegManager";
import type { RuntimePaths } from "./paths";

const roots: string[] = [];

afterEach(() => {
  for (const root of roots.splice(0)) fs.rmSync(root, { recursive: true, force: true });
});

describe("ffmpeg manager", () => {
  it("uses managed ffmpeg when PATH tools are unavailable", async () => {
    const paths = makePaths();
    const bin = path.join(paths.managedFfmpegRoot, "current", "ffmpeg-7", "bin");
    fs.mkdirSync(bin, { recursive: true });
    fs.writeFileSync(path.join(bin, "ffmpeg.exe"), "");
    fs.writeFileSync(path.join(bin, "ffprobe.exe"), "");
    fs.writeFileSync(path.join(paths.managedFfmpegRoot, "current", "artifact.json"), JSON.stringify({ bytes: FFMPEG_ARTIFACT.bytes, sha256: FFMPEG_ARTIFACT.sha256, revision: FFMPEG_ARTIFACT.version }));

    if (await resolveFfmpegCommand("ffmpeg", paths) === "ffmpeg") {
      expect(await resolveFfmpegCommand("ffprobe", paths)).toBe("ffprobe");
      expect(await managedFfmpegBinDir(paths)).toBe("");
    } else {
      expect(await resolveFfmpegCommand("ffmpeg", paths)).toBe(path.join(bin, "ffmpeg.exe"));
      expect(await resolveFfmpegCommand("ffprobe", paths)).toBe(path.join(bin, "ffprobe.exe"));
      expect(await managedFfmpegBinDir(paths)).toBe(bin);
    }
  });

  it("falls back to PATH command names when managed binaries are missing", async () => {
    const paths = makePaths();

    expect(await resolveFfmpegCommand("ffmpeg", paths)).toBe("ffmpeg");
    expect(await resolveFfmpegCommand("ffprobe", paths)).toBe("ffprobe");
    expect(await managedFfmpegBinDir(paths)).toBe("");
  });

  it("deletes only the managed ffmpeg directory", async () => {
    const paths = makePaths();
    const managedFile = path.join(paths.managedFfmpegRoot, "current", "ffmpeg", "bin", "ffmpeg.exe");
    const siblingFile = path.join(paths.userToolsRoot, "other-tool", "tool.exe");
    fs.mkdirSync(path.dirname(managedFile), { recursive: true });
    fs.mkdirSync(path.dirname(siblingFile), { recursive: true });
    fs.writeFileSync(managedFile, "");
    fs.writeFileSync(siblingFile, "");

    await deleteManagedFfmpeg(paths);

    expect(fs.existsSync(paths.managedFfmpegRoot)).toBe(false);
    expect(fs.existsSync(siblingFile)).toBe(true);
  });
});

function makePaths(): RuntimePaths {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "subtitler-ffmpeg-"));
  roots.push(root);
  return {
    appResourceRoot: root,
    bundledBackendRoot: root,
    bundledConfigRoot: path.join(root, "configs"),
    userDataRoot: root,
    stateRoot: root,
    userConfigRoot: path.join(root, "configs"),
    userToolsRoot: path.join(root, "tools"),
    userModelsRoot: path.join(root, "models"),
    managedPythonRoot: path.join(root, "python"),
    managedFfmpegRoot: path.join(root, "tools", "ffmpeg"),
    mediaLibraryRoot: path.join(root, "media-library"),
    mediaLibraryDatabase: path.join(root, "media-library", "library.sqlite3"),
    managedMediaRoot: path.join(root, "SubUtl Media"),
    managedWebMediaRoot: path.join(root, "SubUtl Web Media"),
    managedYtDlpRoot: path.join(root, "tools", "yt-dlp"),
    envFile: path.join(root, ".env"),
    glossaryFile: path.join(root, "glossary.txt"),
  };
}
