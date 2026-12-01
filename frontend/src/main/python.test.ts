import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { buildEditorialArgs, buildRunCommand } from "./python";
import type { RunRequest } from "../renderer/lib/types";
import type { RuntimePaths } from "./paths";

const paths: RuntimePaths = {
  appResourceRoot: "C:/repo",
  bundledBackendRoot: "C:/repo",
  bundledConfigRoot: "C:/repo/configs",
  userDataRoot: "C:/repo/.frontend-state",
  stateRoot: "C:/repo/.frontend-state",
  userConfigRoot: "C:/repo/.frontend-state/configs",
  userToolsRoot: "C:/repo/.frontend-state/tools",
  userModelsRoot: "C:/repo/.frontend-state/models",
  managedPythonRoot: "C:/repo/.frontend-state/python",
  managedFfmpegRoot: "C:/repo/.frontend-state/tools/ffmpeg",
  mediaLibraryRoot: "C:/repo/.frontend-state/media-library",
  mediaLibraryDatabase: "C:/repo/.frontend-state/media-library/library.sqlite3",
  managedMediaRoot: "C:/Videos/SubUtl Media",
  managedWebMediaRoot: "C:/Videos/SubUtl Web Media",
  managedYtDlpRoot: "C:/state/tools/yt-dlp",
  envFile: "C:/repo/.env",
  glossaryFile: "C:/repo/glossary.txt",
};

describe("python command builder", () => {
  it("routes extraction directly to its CLI and preserves the request as one argument", () => {
    const moments = { sourcePath: "C:/media/stream.mp4", query: 'find "topic four"', speechSource: "gameplay" as const,
      startSec: 30, endSec: 60, originOffsetSec: 3600, locale: "en" as const };
    const command = buildRunCommand(paths, "python", {
      workflow: "hosted-long-stream", moments, inputPath: moments.sourcePath, outputPath: "C:/media/moments.json",
      configPath: "C:/state/hosted-long-stream.json", envFile: "C:/state/.env", profile: true, sidecarsEnabled: true,
      cutSilenceEncoderPreset: "unconfigured", silencePreviewHeight: 360, silencePreviewFps: 8,
    });
    expect(command.args.slice(0, 3)).toEqual(["-m", "subtitler.moments_cli", "--spec"]);
    expect(JSON.parse(command.args[3])).toEqual(moments);
    expect(command.args).not.toContain("--analysis");
    expect(command.args).not.toContain("subtitler.editorial_project_cli");
  });
  it("emits only supported CLI flags", () => {
    const command = buildRunCommand(paths, "python", {
      workflow: "local",
      inputPath: "C:/media/in.mkv",
      outputPath: "C:/media/in.exo",
      configPath: "C:/repo/.frontend-state/configs/local.json",
      envFile: "C:/repo/.env",
      audioTrack: 0,
      sidecarDir: "C:/media/subtitle_files",
      sidecarsEnabled: true,
      profile: true
    });

    expect(command.args).toContain("--workflow");
    expect(command.args).toContain("--config");
    expect(command.args).toContain("--env-file");
    expect(command.args).toContain("--output");
    expect(command.args).toContain("--audio-track");
    expect(command.args).toContain("--sidecar-dir");
    expect(command.args).toContain("--profile");
    expect(command.args).not.toContain("--model");
    expect(command.args).not.toContain("--cleanup-model");
  });

  it("disables sidecars explicitly", () => {
    const command = buildRunCommand(paths, "python", {
      workflow: "hosted",
      inputPath: "C:/media/in.mkv",
      outputPath: "C:/media/in.exo",
      configPath: "C:/repo/config.json",
      envFile: "C:/repo/.env",
      profile: false,
      freshRun: true,
      sidecarsEnabled: false
    });
    expect(command.args).toContain("--no-sidecars");
    expect(command.args).toContain("--fresh-run");
    expect(command.args).not.toContain("--sidecar-dir");
  });

  it("runs from the bundled backend root", () => {
    const command = buildRunCommand({ ...paths, bundledBackendRoot: "C:/app/resources/app-backend" }, "python", {
      workflow: "hosted",
      inputPath: "C:/media/in.mkv",
      outputPath: "C:/media/in.exo",
      configPath: "C:/state/configs/hosted.json",
      envFile: "C:/state/.env",
      profile: false,
      sidecarsEnabled: true
    });
    expect(command.cwd).toBe("C:/app/resources/app-backend");
    expect(command.args[0]).toBe("C:\\app\\resources\\app-backend\\aviutl_subtitle.py");
    expect(command.env.PYTHONUTF8).toBe("1");
  });

  it("passes the managed glossary when it exists", () => {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), "subtitler-python-"));
    try {
      const glossaryFile = path.join(root, "userData", "glossary.txt");
      fs.mkdirSync(path.dirname(glossaryFile), { recursive: true });
      fs.writeFileSync(glossaryFile, "PSSR | PlayStation image upscaling\n", "utf8");
      const command = buildRunCommand({ ...paths, glossaryFile }, "python", {
        workflow: "hosted",
        inputPath: "C:/media/in.mkv",
        outputPath: "C:/media/in.exo",
        configPath: "C:/repo/config.json",
        envFile: "C:/repo/.env",
        profile: false,
        sidecarsEnabled: true
      });

      expect(command.args).toContain("--glossary");
      expect(command.args).toContain(glossaryFile);
    } finally {
      fs.rmSync(root, { recursive: true, force: true });
    }
  });

  const editorialRequest: RunRequest = {
    workflow: "hosted-long-stream",
    inputPath: "C:/media/part-1.mp4",
    outputPath: "C:/media/run-editorial.json",
    configPath: "C:/state/configs/hosted-long-stream.json",
    envFile: "C:/state/.env",
    sidecarsEnabled: true,
    profile: false,
    cutSilenceEncoderPreset: "unconfigured",
    silencePreviewHeight: 360,
    silencePreviewFps: 8,
  };

  const paired = {
    mode: "paired" as const,
    visualPath: "C:/media/part 1 game.mp4",
    audioPath: "C:/media/part 1 face.mp4",
    roleConfirmed: true,
    speechSource: "facecam" as const,
  };
  const single = { mode: "single" as const, visualPath: editorialRequest.inputPath, audioPath: editorialRequest.inputPath };

  it("starts one pair with an explicit EXO and the resolved provider paths", () => {
    const output = "C:/media/editing guide.exo";
    const providers = { envFile: "C:/app state/.env", codexHome: "C:/profile/subutl home", ffmpeg: "C:/tools/ffmpeg.exe" };
    const command = buildRunCommand(paths, "python", {
      ...editorialRequest,
      editorialProject: { sources: [paired], titleOrGame: "Challenge run", objective: "Legacy objective" },
      editorialOutputPath: output,
      sidecarDir: "C:/media/subtitle_files",
    }, providers);

    expect(command.autoEdit).toBe(true);
    expect(command.args).toEqual([
      "-m", "subtitler.editorial_project_cli", "start", "--checkpoint", editorialRequest.outputPath,
      "--title", "Challenge run", "--output", output, "--source-spec", JSON.stringify(paired),
      "--env-file", providers.envFile, "--codex-home", providers.codexHome, "--ffmpeg", providers.ffmpeg,
    ]);
  });

  it("writes a creator project's EXO beside its checkpoint for publication and uses its dedicated workspace", () => {
    const args = buildEditorialArgs(paths, {
      ...editorialRequest,
      creatorProjectDirectory: "C:/project",
      deliverablePath: "C:/published/guide.exo",
      sidecarDir: "C:/project/result/artifacts",
      editorialProject: { sources: [single], titleOrGame: "Game" },
      envFile: "",
    });
    expect(args).toEqual([
      "-m", "subtitler.editorial_project_cli", "start", "--checkpoint", editorialRequest.outputPath,
      "--title", "Game", "--output", "C:/media/run-editorial.exo", "--workspace", "C:/project/result/artifacts",
      "--source-spec", JSON.stringify(single), "--env-file", paths.envFile,
    ]);
  });

  it("resumes the bound workspace and output with or without a selected recording", () => {
    const request = { ...editorialRequest, editorialCheckpoint: "C:/media/bound.json", sidecarDir: "C:/media/other-workspace" };
    expect(buildEditorialArgs(paths, request)).toEqual([
      "-m", "subtitler.editorial_project_cli", "run", "--checkpoint", request.editorialCheckpoint,
      "--auto-edit", "--env-file", editorialRequest.envFile,
    ]);
    const args = buildEditorialArgs(paths, { ...request, editorialCheckpointSources: [single] });
    expect(JSON.parse(args[args.indexOf("--source-spec") + 1])).toEqual(single);
  });

  it("rejects unsupported recording selections and restart modes", () => {
    for (const sources of [[], [paired, single]]) {
      expect(() => buildEditorialArgs(paths, { ...editorialRequest, editorialProject: { sources, titleOrGame: "Game" } }))
        .toThrow(/one recording/);
    }
    const request = { ...editorialRequest, editorialCheckpoint: editorialRequest.outputPath };
    expect(() => buildEditorialArgs(paths, { ...request, editorialCheckpointSources: [paired, single] })).toThrow(/one recording/);
    expect(() => buildEditorialArgs(paths, { ...request, editorialRestartFrom: "transcription" })).toThrow(/same recording/);
    expect(() => buildEditorialArgs(paths, { ...request, editorialCheckpointSources: [{ ...paired, speechSource: "gameplay" }] }))
      .toThrow(/facecam recording/);
    expect(() => buildEditorialArgs(paths, { ...request, editorialCheckpointSources: [{ ...single, mode: "paired" }] }))
      .toThrow(/distinct files/);
  });
});
