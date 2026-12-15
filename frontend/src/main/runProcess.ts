import { forgetProcessTree, shutdownProcessTrees, terminateProcessTree } from "./processTree";
import { workflows } from "../shared/workflowCatalog";
import { BrowserWindow } from "electron";
import { spawn, ChildProcessWithoutNullStreams } from "node:child_process";
import crypto from "node:crypto";
import type { AutoEditProgress, BrollCandidate, BrollReviewDecision, RunEvent, RunRequest, SilenceCutDecision, SilenceCutCandidate } from "../renderer/lib/types";
import { buildRunCommand, type AutoEditProviderPaths } from "./python";
import { batchLogs, logStream } from "./logStream";
import type { RuntimePaths } from "./paths";

type ActiveRun = {
  runId: string;
  process: ChildProcessWithoutNullStreams;
  startedAtMs: number;
  cancelled: boolean;
  forceTimer?: NodeJS.Timeout;
  reviewId?: string;
  reviewCandidates?: Set<string>;
  brollReviewAssets?: Map<string, string>;
};

let activeRun: ActiveRun | null = null;

export function startRun(window: BrowserWindow, paths: RuntimePaths, pythonPath: string, request: RunRequest, callbacks?: { onControlEvent?(event: RunEvent): void; onFinish?(runId: string, status: "complete" | "failed" | "cancelled"): void | Promise<void> }, providers?: AutoEditProviderPaths, ffmpegBin?: string): { runId: string } {
  if (activeRun) {
    throw new Error("A run is already active");
  }
  const runId = crypto.randomUUID();
  const startedAtMs = Date.now();
  const command = buildRunCommand(paths, pythonPath, request, providers, ffmpegBin);
  const child = spawn(command.command, command.args, {
    cwd: command.cwd,
    env: command.env,
    windowsHide: true,
    detached: process.platform !== "win32",
  });
  activeRun = { runId, process: child, startedAtMs, cancelled: false };
  let checkpointBound = Boolean(request.editorialCheckpoint);
  let finished = false;
  const finish = async (code: number | null, signal: string | null) => {
    if (finished) return;
    finished = true;
    const cancelled = activeRun?.cancelled ?? false;
    const interrupted = command.autoEdit && (code === 2 || (cancelled && checkpointBound));
    // Keep the forced fallback alive after a cancelled parent exits: one of its
    // FFmpeg/llama-server descendants may have resisted graceful termination.
    if (activeRun?.forceTimer && !cancelled) {
      clearTimeout(activeRun.forceTimer);
      if (child.pid) forgetProcessTree(child.pid);
    }
    child.stdout.destroy();
    child.stderr.destroy();
    const elapsedMs = Date.now() - startedAtMs;
    activeRun = null;
    try {
      const published = callbacks?.onFinish?.(runId, cancelled || interrupted ? "cancelled" : code === 0 ? "complete" : "failed");
      if (published) await published;
    }
    catch (error) { code = 1; emit(window, { type: "error", runId, message: error instanceof Error ? error.message : String(error) }); }
    emit(window, { type: "exit", runId, code, signal, elapsedMs, cancelled, ...(interrupted ? { interrupted } : {}) });
  };
  emit(window, { type: "started", runId, commandPreview: command.preview, startedAt: new Date(startedAtMs).toISOString() });

  const logs = batchLogs((type, text) => emit(window, { type, runId, text }));
  const stdout = logStream((line) => {
    if (command.autoEdit) {
      const progress = parseAutoEditProgress(line);
      if (progress) {
        if ("checkpoint" in progress) checkpointBound = true;
        logs.flush();
        emit(window, { type: "auto-edit-progress", runId, progress });
      } else logs.write("stdout", line);
      return;
    }
    if (!line.startsWith(controlPrefix)) return logs.write("stdout", line);
    logs.flush();
    handleControlLine(window, runId, line, callbacks?.onControlEvent);
  }, { controlPrefix: command.autoEdit ? "{" : controlPrefix, write: text => logs.write("stdout", text) });
  const writeError = (text: string) => logs.write("stderr", text);
  const stderr = logStream(writeError, { controlPrefix: "", write: writeError });
  child.stdout.on("data", (data: Buffer) => stdout.write(data));
  child.stderr.on("data", (data: Buffer) => stderr.write(data));
  const endLogs = () => {
    stdout.end();
    stderr.end();
    logs.flush();
  };
  child.on("error", (error) => {
    endLogs();
    emit(window, { type: "error", runId, message: `Could not start workflow process: ${error.message}` });
    finish(null, null);
  });
  child.on("close", (code, signal) => {
    endLogs();
    finish(code, signal);
  });
  return { runId };
}

function parseAutoEditProgress(line: string): AutoEditProgress | undefined {
  if (!line.startsWith("{")) return;
  let record: Record<string, unknown>;
  try { record = JSON.parse(line); } catch { return; }
  const { status, stage, checkpoint, workspace, exo_path, narration_exo_paths } = record;
  if (typeof stage === "string" && (status === "running" || status === "complete" || status === "reused" || status === "blocked")) {
    return { stage, status };
  }
  if (status === "running" && typeof checkpoint === "string" && typeof workspace === "string") return { status, checkpoint, workspace };
  if (status === "complete" && typeof exo_path === "string" && Array.isArray(narration_exo_paths)
    && narration_exo_paths.every((item) => typeof item === "string")) return { status, exo_path, narration_exo_paths };
}

export function submitSilenceReview(runId: string, reviewId: string, decisions: Array<{ candidateId: string; decision: SilenceCutDecision }>): void {
  if (!activeRun || activeRun.runId !== runId || activeRun.reviewId !== reviewId || !activeRun.reviewCandidates) {
    throw new Error("No matching Cut silence review is active");
  }
  const valid = new Set(["accept_cut", "reject_cut", "mark_and_reject"]);
  const seen = new Set<string>();
  for (const item of decisions) {
    if (!activeRun.reviewCandidates.has(item.candidateId) || !valid.has(item.decision) || seen.has(item.candidateId)) {
      throw new Error("Invalid Cut silence review decisions");
    }
    seen.add(item.candidateId);
  }
  if (seen.size !== activeRun.reviewCandidates.size) throw new Error("Every Cut silence candidate requires a decision");
  activeRun.process.stdin.write(`${JSON.stringify({ type: "silence-review-result", reviewId, decisions })}\n`);
  activeRun.reviewId = undefined;
  activeRun.reviewCandidates = undefined;
}

export async function submitBrollReview(
  runId: string,
  reviewId: string,
  decisions: BrollReviewDecision[],
  saveDescription?: (assetId: string, description: string) => Promise<unknown>,
): Promise<void> {
  if (!activeRun || activeRun.runId !== runId || activeRun.reviewId !== reviewId || !activeRun.reviewCandidates) {
    throw new Error("No matching B-roll review is active");
  }
  const valid = new Set(["describe", "use_library", "reject"]);
  const seen = new Set<string>();
  for (const item of decisions) {
    if (
      !activeRun.reviewCandidates.has(item.candidateId)
      || !valid.has(item.decision)
      || seen.has(item.candidateId)
      || (item.decision === "describe" && (typeof item.description !== "string" || !item.description.trim() || item.description.length > 4000))
    ) {
      throw new Error("Invalid B-roll review decisions");
    }
    seen.add(item.candidateId);
  }
  if (seen.size !== activeRun.reviewCandidates.size) throw new Error("Every B-roll candidate requires a decision");
  if (saveDescription) {
    for (const item of decisions) {
      if (item.decision !== "describe" || !item.description) continue;
      const assetId = activeRun.brollReviewAssets?.get(item.candidateId);
      if (!assetId) throw new Error("B-roll review asset is unavailable");
      await saveDescription(assetId, item.description.trim());
    }
  }
  activeRun.process.stdin.write(`${JSON.stringify({ type: "broll-review-result", reviewId, decisions })}\n`);
  activeRun.reviewId = undefined;
  activeRun.reviewCandidates = undefined;
  activeRun.brollReviewAssets = undefined;
}

export function cancelRun(runId: string, immediate = false): void {
  if (!activeRun || activeRun.runId !== runId) return;
  activeRun.cancelled = true;
  if (activeRun.forceTimer) clearTimeout(activeRun.forceTimer);
  activeRun.forceTimer = terminateProcessTree(activeRun.process, immediate);
}

export function shutdownActiveRun(): void {
  const activePid = activeRun?.process.pid;
  if (activeRun) {
    activeRun.cancelled = true;
    if (activeRun.forceTimer) clearTimeout(activeRun.forceTimer);
    terminateProcessTree(activeRun.process, true);
  }
  shutdownProcessTrees(activePid);
}

function emit(window: BrowserWindow, event: RunEvent): void {
  try {
    if (window.isDestroyed() || window.webContents.isDestroyed()) return;
    window.webContents.send("run:event", event);
  } catch {
    // The window can be destroyed between the checks and send while a child
    // process is closing during application shutdown.
  }
}

const controlPrefix = "@@SUBUTL_EVENT@@";
function handleControlLine(window: BrowserWindow, runId: string, line: string, onControlEvent?: (event: RunEvent) => void): void {
  try {
    const value = JSON.parse(line.slice(controlPrefix.length)) as Record<string, unknown>;
    let event: RunEvent;
    if (value.type === "silence-candidates" || value.type === "silence-review-required") {
      const candidates = validateCandidates(value.candidates);
      if (value.type === "silence-candidates") {
        if (!workflows.some((workflow) => workflow === value.workflow)) throw new Error();
        event = { type: "silence-candidates", runId, workflow: value.workflow as RunRequest["workflow"], candidates };
      } else {
        if (typeof value.reviewId !== "string" || !value.reviewId) throw new Error();
        event = { type: "silence-review-required", runId, reviewId: value.reviewId, candidates };
        if (!activeRun || activeRun.runId !== runId) throw new Error();
        activeRun.reviewId = value.reviewId;
        activeRun.reviewCandidates = new Set(candidates.map((candidate) => candidate.id));
      }
    } else if (value.type === "broll-review-required") {
      if (typeof value.reviewId !== "string" || !value.reviewId) throw new Error();
      const candidates = validateBrollCandidates(value.candidates);
      event = { type: "broll-review-required", runId, reviewId: value.reviewId, candidates };
      if (!activeRun || activeRun.runId !== runId) throw new Error();
      activeRun.reviewId = value.reviewId;
      activeRun.reviewCandidates = new Set(candidates.map((candidate) => candidate.id));
      activeRun.brollReviewAssets = new Map(candidates.map((candidate) => [candidate.id, candidate.assetId]));
    } else if (value.type === "silence-cut-output") {
      if (typeof value.path !== "string" || !value.path) throw new Error();
      event = { type: "silence-cut-output", runId, path: value.path };
    } else {
      throw new Error();
    }
    onControlEvent?.(event);
    emit(window, event);
  } catch {
    emit(window, { type: "stderr", runId, text: "Invalid workflow control event was rejected.\n" });
  }
}

function validateBrollCandidates(value: unknown): BrollCandidate[] {
  if (!Array.isArray(value) || value.length > 10_000) throw new Error();
  const ids = new Set<string>();
  return value.map((item) => {
    if (!item || typeof item !== "object" || Array.isArray(item)) throw new Error();
    const candidate = item as Record<string, unknown>;
    if (typeof candidate.id !== "string" || !candidate.id || ids.has(candidate.id)) throw new Error();
    for (const key of ["assetId", "assetPath", "title", "reason"]) {
      if (typeof candidate[key] !== "string" || String(candidate[key]).length > 32_768) throw new Error();
    }
    if (!["video", "image"].includes(String(candidate.mediaKind))) throw new Error();
    for (const key of ["startLine", "endLine", "sourceStartSec", "confidence"]) {
      if (typeof candidate[key] !== "number" || !Number.isFinite(candidate[key])) throw new Error();
    }
    if (candidate.sourceEndSec !== null && (typeof candidate.sourceEndSec !== "number" || !Number.isFinite(candidate.sourceEndSec))) throw new Error();
    if (candidate.sceneLabel !== undefined && (typeof candidate.sceneLabel !== "string" || candidate.sceneLabel.length > 1000)) throw new Error();
    if (typeof candidate.transcriptText !== "string" || candidate.transcriptText.length > 4000 || typeof candidate.descriptionRequired !== "boolean") throw new Error();
    if (Number(candidate.startLine) < 1 || Number(candidate.endLine) < Number(candidate.startLine) || Number(candidate.confidence) < 0 || Number(candidate.confidence) > 1) throw new Error();
    ids.add(candidate.id);
    return candidate as unknown as BrollCandidate;
  });
}

function validateCandidates(value: unknown): SilenceCutCandidate[] {
  if (!Array.isArray(value) || value.length > 10_000) throw new Error();
  const ids = new Set<string>();
  return value.map((item) => {
    if (!item || typeof item !== "object" || Array.isArray(item)) throw new Error();
    const candidate = item as Record<string, unknown>;
    const numbers = [candidate.silenceStart, candidate.silenceEnd, candidate.cutStart, candidate.cutEnd, candidate.cutDuration];
    if (typeof candidate.id !== "string" || !candidate.id || ids.has(candidate.id) || numbers.some((number) => typeof number !== "number" || !Number.isFinite(number))) throw new Error();
    if (Number(candidate.cutStart) < 0 || Number(candidate.cutEnd) <= Number(candidate.cutStart) || Number(candidate.cutDuration) <= 0) throw new Error();
    ids.add(candidate.id);
    return candidate as unknown as SilenceCutCandidate;
  });
}
