import type { AutoEditOutputs, RunEvent } from "@canon/renderer/lib/types";

export type RunStatus =
  | "idle"
  | "starting"
  | "running"
  | "needs_review"
  | "stopping"
  | "interrupted"
  | "failed"
  | "complete";
export type StageStatus =
  "pending" | "running" | "complete" | "reused" | "blocked";
export type RunOwner = "autoedit" | "subtitles" | "moments";
export type ReviewInfo =
  | {
      kind: "silence";
      event: Extract<RunEvent, { type: "silence-review-required" }>;
    }
  | {
      kind: "broll";
      event: Extract<RunEvent, { type: "broll-review-required" }>;
    };

/** Editorial pipeline boundaries in execution order; unknown stages are appended as they appear. */
export const STAGE_ORDER = [
  "source_probe",
  "transcription",
  "visual_learning",
  "semantic_spans",
  "local_reconciliation",
  "global_reconciliation",
  "action_planning",
  "editorial_assets",
] as const;

export type RunState = {
  owner: RunOwner | null;
  outputPath: string;
  sidecarDir: string;
  cutVideo: string;
  projectDirectory: string;
  runId: string;
  status: RunStatus;
  logs: string;
  stages: Record<string, StageStatus>;
  stageOrder: string[];
  checkpoint: string;
  workspace: string;
  outputs: AutoEditOutputs | null;
  commandPreview: string;
  startedAt: number | null;
  elapsedMs: number | null;
  exitCode: number | null;
  error: string;
  review: ReviewInfo | null;
};

const MAX_LOG_CHARS = 400_000;

export const initialRunState = (): RunState => ({
  owner: null,
  outputPath: "",
  sidecarDir: "",
  cutVideo: "",
  projectDirectory: "",
  runId: "",
  status: "idle",
  logs: "",
  stages: Object.fromEntries(
    STAGE_ORDER.map((stage) => [stage, "pending" as StageStatus]),
  ),
  stageOrder: [...STAGE_ORDER],
  checkpoint: "",
  workspace: "",
  outputs: null,
  commandPreview: "",
  startedAt: null,
  elapsedMs: null,
  exitCode: null,
  error: "",
  review: null,
});

export function beginRunState(owner: RunOwner): RunState {
  return { ...initialRunState(), owner, status: "starting" };
}

const appendLog = (logs: string, text: string): string => {
  const next = logs + text;
  return next.length > MAX_LOG_CHARS
    ? next.slice(next.length - MAX_LOG_CHARS)
    : next;
};

const isActive = (status: RunStatus) =>
  status === "starting" ||
  status === "running" ||
  status === "needs_review" ||
  status === "stopping";

function mapStages(
  stages: Record<string, StageStatus>,
  from: StageStatus,
  to: StageStatus,
): Record<string, StageStatus> {
  return Object.fromEntries(
    Object.entries(stages).map(([name, status]) => [
      name,
      status === from ? to : status,
    ]),
  );
}

/** Pure reducer for the single run:event stream. Exit code 2 means "interrupted", never an error. */
export function reduceRunEvent(state: RunState, event: RunEvent): RunState {
  if (state.runId && event.runId !== state.runId) return state;
  if (!state.runId && (event.type === "stdout" || event.type === "stderr"))
    return state;
  if (!state.runId && !isActive(state.status) && event.type !== "started")
    return state;
  const adopted = state.runId ? state : { ...state, runId: event.runId };
  switch (event.type) {
    case "started":
      return {
        ...adopted,
        status: "running",
        commandPreview: event.commandPreview,
        startedAt: Date.parse(event.startedAt) || Date.now(),
        logs: appendLog(adopted.logs, `$ ${event.commandPreview}\n`),
      };
    case "stdout":
    case "stderr":
      return { ...adopted, logs: appendLog(adopted.logs, event.text) };
    case "auto-edit-progress": {
      const { progress } = event;
      const status = adopted.status === "starting" ? "running" : adopted.status;
      if ("checkpoint" in progress)
        return {
          ...adopted,
          status,
          checkpoint: progress.checkpoint,
          workspace: progress.workspace,
        };
      if ("exo_path" in progress) {
        return {
          ...adopted,
          status,
          outputs: {
            exo_path: progress.exo_path,
            narration_exo_paths: progress.narration_exo_paths,
          },
        };
      }
      if ("stage" in progress) {
        const stageOrder = adopted.stageOrder.includes(progress.stage)
          ? adopted.stageOrder
          : [...adopted.stageOrder, progress.stage];
        return {
          ...adopted,
          status,
          stageOrder,
          stages: { ...adopted.stages, [progress.stage]: progress.status },
          logs: appendLog(
            adopted.logs,
            `${progress.stage.replaceAll("_", " ")} · ${progress.status}\n`,
          ),
        };
      }
      return adopted;
    }
    case "silence-cut-output":
      return { ...adopted, cutVideo: event.path };
    case "silence-review-required":
      return {
        ...adopted,
        status: "needs_review",
        review: { kind: "silence", event },
      };
    case "broll-review-required":
      return {
        ...adopted,
        status: "needs_review",
        review: { kind: "broll", event },
      };
    case "error":
      return {
        ...adopted,
        status: "failed",
        review: null,
        error: event.message,
        logs: appendLog(adopted.logs, `\n${event.message}\n`),
      };
    case "exit": {
      const paused =
        event.code === 2 || event.interrupted === true || event.cancelled;
      const status: RunStatus = paused
        ? "interrupted"
        : event.code === 0
          ? "complete"
          : "failed";
      return {
        ...adopted,
        status,
        exitCode: event.code,
        elapsedMs: event.elapsedMs,
        review: null,
        stages:
          status === "interrupted"
            ? mapStages(adopted.stages, "running", "pending")
            : status === "failed"
              ? mapStages(adopted.stages, "running", "blocked")
              : adopted.stages,
        error:
          status === "failed" && !adopted.error
            ? `Process exited with code ${event.code ?? "unknown"}.`
            : status === "failed"
              ? adopted.error
              : "",
        logs: appendLog(
          adopted.logs,
          status === "interrupted"
            ? "\nPaused. Progress is saved in the checkpoint.\n"
            : status === "complete"
              ? "\nRun complete.\n"
              : "",
        ),
      };
    }
    default:
      return adopted;
  }
}
