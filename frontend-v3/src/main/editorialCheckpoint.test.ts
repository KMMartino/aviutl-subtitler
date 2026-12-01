import { EventEmitter } from "node:events";
import { PassThrough } from "node:stream";
import { describe, expect, it, vi } from "vitest";
import { buildEditorialApplyCutsArgs, buildEditorialInspectionArgs, getEditorialCheckpointStatus, inspectEditorialCheckpoint, preflightAutoEdit } from "./editorialCheckpoint";
import type { RuntimePaths } from "./paths";

const spawn = vi.hoisted(() => vi.fn());
vi.mock("node:child_process", async (importOriginal) => ({ ...await importOriginal<typeof import("node:child_process")>(), spawn }));

const testPaths = { bundledBackendRoot: "C:\\SubUtl\\app-backend" } as RuntimePaths;
const python = "C:\\Python\\python.exe";
const checkpoint = "C:\\media\\run-editorial.json";

function reply(payload: unknown, code = 0, stderr = "") {
  const child = Object.assign(new EventEmitter(), { stdout: new PassThrough(), stderr: new PassThrough() });
  spawn.mockReturnValueOnce(child);
  queueMicrotask(() => {
    child.stdout.write(JSON.stringify(payload));
    child.stderr.write(stderr);
    child.emit("close", code);
  });
}

describe("auto-edit CLI results", () => {
  it("returns structured readiness, including unavailable providers, with resolved paths", async () => {
    const result = {
      ready: false,
      codex_home: "C:\\user\\.codex-subutl",
      providers: { qwen: { status: "missing", detail: "Key is missing.", remediation: "Set the key." } },
    };
    reply(result);
    await expect(preflightAutoEdit(testPaths, python, { envFile: "C:\\state\\.env", ffmpeg: "C:\\ffmpeg\\ffmpeg.exe", codexHome: result.codex_home })).resolves.toEqual(result);
    expect(spawn).toHaveBeenLastCalledWith(python, [
      "-m", "subtitler.editorial_project_cli", "preflight", "--env-file", "C:\\state\\.env", "--codex-home", result.codex_home, "--ffmpeg", "C:\\ffmpeg\\ffmpeg.exe",
    ], expect.objectContaining({ cwd: testPaths.bundledBackendRoot }));
  });

  it("lets Python resolve provider defaults and surfaces invalid or failed responses", async () => {
    const providers = { envFile: "C:\\state\\.env", codexHome: "" };
    reply({ ready: true });
    await expect(preflightAutoEdit(testPaths, python, providers)).rejects.toThrow(/unreadable response/);
    expect(spawn).toHaveBeenLastCalledWith(python,
      ["-m", "subtitler.editorial_project_cli", "preflight", "--env-file", providers.envFile], expect.any(Object));
    reply({}, 1, "Python preflight failed");
    await expect(preflightAutoEdit(testPaths, python, providers)).rejects.toThrow("Python preflight failed");
  });

  it("preserves the same managed workspace and stage view from both commands", async () => {
    const auto_edit = { workspace: "C:\\workspace", output: "C:\\output.exo", status: "interrupted", stages: { export: "pending" }, outputs: {}, compatible: true };
    const source = { mode: "single" as const, visualPath: "C:\\media\\one.mp4", audioPath: "C:\\media\\one.mp4" };
    const inspection = { project_id: "project", matches_sources: true, auto_edit };
    reply(inspection);
    await expect(inspectEditorialCheckpoint(testPaths, python, checkpoint, [source])).resolves.toEqual(inspection);
    expect(spawn).toHaveBeenLastCalledWith(python,
      ["-m", "subtitler.editorial_project_cli", "inspect", "--checkpoint", checkpoint, "--source-spec", JSON.stringify(source)], expect.any(Object));

    const status = { project_id: "project", status: "interrupted", sources: [{ stages: auto_edit.stages }], auto_edit };
    reply(status);
    await expect(getEditorialCheckpointStatus(testPaths, python, checkpoint)).resolves.toEqual(status);
    expect(spawn).toHaveBeenLastCalledWith(python,
      ["-m", "subtitler.editorial_project_cli", "status", "--checkpoint", checkpoint], expect.any(Object));
  });
});

describe("editorial checkpoint inspection command", () => {
  it("passes the checkpoint and selected logical sources without shell interpolation", () => {
    const source = {
      path: "C:\\media\\run-game.mp4",
      durationSeconds: 60,
      mode: "paired" as const,
      audioPath: "C:\\media\\run-face.mp4",
      visualPath: "C:\\media\\run-game.mp4",
      audioDurationSeconds: 60,
      visualDurationSeconds: 60,
      width: 1920,
      height: 1080,
      audioWidth: 1280,
      audioHeight: 720,
      frameRate: 60,
      audioFrameRate: 60,
      pairingBasis: "filename" as const,
      roleConfirmed: true,
    };
    const args = buildEditorialInspectionArgs("C:\\media\\run-editorial.json", [source]);
    expect(args.slice(0, 5)).toEqual([
      "-m", "subtitler.editorial_project_cli", "inspect", "--checkpoint", "C:\\media\\run-editorial.json",
    ]);
    expect(JSON.parse(args[args.indexOf("--source-spec") + 1])).toMatchObject({
      audioPath: source.audioPath,
      visualPath: source.visualPath,
    });
  });
});

it("builds the reviewed-cut application command without shell interpolation", () => {
  const paths = {
    userConfigRoot: "C:\\state\\configs",
    envFile: "C:\\state\\.env",
    bundledBackendRoot: "C:\\app\\backend",
  } as never;
  expect(buildEditorialApplyCutsArgs(paths, "C:\\media\\run-editorial.exo")).toEqual([
    "-m", "subtitler.editorial_project_cli", "apply-cuts",
    "--review-project", "C:\\media\\run-editorial.exo",
    "--config", "C:\\state\\configs\\hosted-long-stream.json",
    "--env-file", "C:\\state\\.env",
    "--workspace", "C:\\media\\run-editorial.files\\narration-review",
  ]);
});
