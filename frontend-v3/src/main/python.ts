import path from "node:path";
import fs from "node:fs";
import type { AutoEditSourceSpec, RunRequest } from "../renderer/lib/types";
import type { RuntimePaths } from "./paths";
import { managedFfmpegBinDir } from "./ffmpegManager";

export type AutoEditProviderPaths = { envFile: string; codexHome?: string; ffmpeg?: string };

export function buildAutoEditProviderArgs({ envFile, codexHome, ffmpeg }: AutoEditProviderPaths): string[] {
  const args = ["--env-file", envFile];
  if (codexHome?.trim()) args.push("--codex-home", codexHome.trim());
  if (ffmpeg) args.push("--ffmpeg", ffmpeg);
  return args;
}

export function defaultPythonPath(paths: RuntimePaths): string {
  const venvPython = path.join(paths.appResourceRoot, ".venv-win", "Scripts", "python.exe");
  return fs.existsSync(venvPython) ? venvPython : "";
}

export function buildRunCommand(paths: RuntimePaths, pythonPath: string, request: RunRequest, providerPaths?: AutoEditProviderPaths): { command: string; args: string[]; preview: string; cwd: string; env: NodeJS.ProcessEnv; autoEdit?: boolean } {
  const script = path.join(paths.bundledBackendRoot, "aviutl_subtitle.py");
  const env: NodeJS.ProcessEnv = { ...process.env, PYTHONUTF8: "1" };
  if (request.editorialProject || request.editorialCheckpoint) {
    const args = buildEditorialArgs(paths, request, providerPaths);
    return { command: pythonPath, args, preview: [pythonPath, ...args].map(quoteArg).join(" "), cwd: paths.bundledBackendRoot, env, autoEdit: true };
  }
  const ffmpegBin = managedFfmpegBinDir(paths);
  if (ffmpegBin) {
    env.PATH = `${ffmpegBin}${path.delimiter}${env.PATH ?? ""}`;
  }
  if (request.moments) {
    const args = ["-m", "subtitler.moments_cli", "--spec", JSON.stringify(request.moments),
      "--config", request.configPath, "--env-file", request.envFile, "--output", request.outputPath,
      "--audio-track", String(request.audioTrack ?? 0)];
    return { command: pythonPath, args, preview: [pythonPath, ...args].map(quoteArg).join(" "), cwd: paths.bundledBackendRoot, env };
  }
  const args = [
    script,
    request.inputPath,
    "--workflow",
    request.workflow,
    "--config",
    request.configPath,
    "--env-file",
    request.envFile,
    "--output",
    request.outputPath,
    "--frontend-protocol",
    "stdio-v1",
    "--media-library-db",
    paths.mediaLibraryDatabase,
  ];
  if (request.transcriptArtifacts?.[0]) args.push("--transcript-artifact", request.transcriptArtifacts[0]);
  if (request.freshRun) args.push("--fresh-run");
  if (request.audioTrack !== undefined) {
    args.push("--audio-track", String(request.audioTrack));
  }
  if (request.sidecarDir) {
    args.push("--sidecar-dir", request.sidecarDir);
  }
  if (!request.sidecarsEnabled) {
    args.push("--no-sidecars");
  }
  if (fs.existsSync(paths.glossaryFile)) {
    args.push("--glossary", paths.glossaryFile);
  }
  if (request.profile) {
    args.push("--profile");
  }
  if (request.cutSilenceEncoderPreset !== "unconfigured") {
    args.push("--cut-silence-encoder", request.cutSilenceEncoderPreset);
  }
  return {
    command: pythonPath,
    args,
    preview: [pythonPath, ...args].map(quoteArg).join(" "),
    cwd: paths.bundledBackendRoot,
    env,
  };
}

export function editorialOutputPath(request: RunRequest): string {
  if (request.editorialOutputPath && !request.creatorProjectDirectory) return request.editorialOutputPath;
  return `${request.outputPath.replace(/\.json$/i, "")}.exo`;
}

export function editorialWorkspacePath(request: RunRequest): string {
  if (request.creatorProjectDirectory && request.sidecarDir) return request.sidecarDir;
  const { dir, name } = path.parse(request.outputPath);
  return path.join(dir, `${name}.files`, "auto-edit");
}

export function buildEditorialArgs(paths: RuntimePaths, request: RunRequest, providers?: AutoEditProviderPaths): string[] {
  const resuming = Boolean(request.editorialCheckpoint);
  const sources = (resuming ? request.editorialCheckpointSources : request.editorialProject?.sources) ?? [];
  if (request.editorialExtend || (request.editorialRestartFrom && request.editorialRestartFrom !== "compatible")) {
    throw new Error("Auto-edit resumes the same recording from its checkpoint. Start a new run to change the recording or restart from the beginning.");
  }
  if (sources.length > 1 || (!resuming && sources.length !== 1)) {
    throw new Error("Select one recording or one gameplay and facecam pair for auto-edit.");
  }
  const args = ["-m", "subtitler.editorial_project_cli", resuming ? "run" : "start",
    "--checkpoint", request.editorialCheckpoint ?? request.outputPath];
  if (resuming) {
    args.push("--auto-edit");
  } else {
    const title = request.editorialProject?.titleOrGame.trim();
    if (!title) throw new Error("Enter a title for auto-edit.");
    args.push("--title", title, "--output", editorialOutputPath(request));
    if (request.creatorProjectDirectory && request.sidecarDir) args.push("--workspace", editorialWorkspacePath(request));
  }
  if (sources[0]) args.push("--source-spec", JSON.stringify(autoEditSourceSpec(sources[0])));
  args.push(...buildAutoEditProviderArgs(providers ?? { envFile: request.envFile || paths.envFile }));
  return args;
}

function autoEditSourceSpec({ mode, visualPath, audioPath, roleConfirmed, speechSource }: AutoEditSourceSpec): AutoEditSourceSpec {
  if ((mode !== "single" && mode !== "paired") || !visualPath.trim() || !audioPath.trim()) {
    throw new Error("Select the visual and audio recordings for auto-edit.");
  }
  const sameFile = path.resolve(visualPath).toLowerCase() === path.resolve(audioPath).toLowerCase();
  if ((mode === "single") !== sameFile) throw new Error("Select distinct files for paired mode and one file for single mode.");
  if (roleConfirmed === false) throw new Error("Confirm the recording roles before starting auto-edit.");
  if (mode === "paired" && speechSource === "gameplay") throw new Error("Select the facecam recording as the speech source for paired auto-edit.");
  return { mode, visualPath, audioPath, roleConfirmed, speechSource };
}

function quoteArg(value: string): string {
  return /\s/.test(value) ? `"${value.replace(/"/g, '\\"')}"` : value;
}
