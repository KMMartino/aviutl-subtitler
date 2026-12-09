import type { EnvStatus, LocalModelStatus, RunState, RuntimeSetupStatus } from "./types";

export const DEFAULT_CODEX_HOME_FALLBACK = "$HOME\\.codex-subutl";

function quotePowerShellSingle(value: string): string {
  return value.replaceAll("'", "''");
}

export function buildCodexLoginCommand(codexHome?: string): string {
  const target = (codexHome ?? "").trim() || DEFAULT_CODEX_HOME_FALLBACK;
  const escaped = quotePowerShellSingle(target);
  return `New-Item -ItemType Directory -Force -Path '${escaped}' | Out-Null; $env:CODEX_HOME = '${escaped}'; codex login`;
}

export type CoreSetupSummary = {
  pythonReady: boolean;
  ffmpegReady: boolean;
  alignmentReady: boolean;
  runtimeReady: boolean;
  hostedKeyReady: boolean;
  localReady: boolean;
  processingReady: boolean;
  complete: boolean;
  attentionNeeded: boolean;
};

export function evaluateCoreSetup(input: {
  runtimeStatus: RuntimeSetupStatus | null;
  envStatus: EnvStatus;
  localModelStatus: LocalModelStatus | null;
  llamaServerExists: boolean;
}): CoreSetupSummary {
  const pythonReady = Boolean(input.runtimeStatus?.python.ready && input.runtimeStatus?.python.requirementsInstalled);
  const ffmpegReady = Boolean(input.runtimeStatus?.ffmpeg.ready);
  const alignmentReady = Boolean(input.runtimeStatus?.alignment.installed);
  const runtimeReady = pythonReady && ffmpegReady && alignmentReady;
  const hostedKeyReady = Boolean(input.envStatus.keysPresent.OPENAI_API_KEY || input.envStatus.keysPresent.GEMINI_API_KEY);
  const localReady = Boolean(input.localModelStatus?.installed && input.llamaServerExists);
  const processingReady = hostedKeyReady || localReady;
  const complete = runtimeReady && processingReady;
  return {
    pythonReady,
    ffmpegReady,
    alignmentReady,
    runtimeReady,
    hostedKeyReady,
    localReady,
    processingReady,
    complete,
    attentionNeeded: !complete,
  };
}

export function mapRunExitToState(event: {
  code: number | null;
  cancelled: boolean;
  interrupted?: boolean;
}): RunState {
  if (event.interrupted || event.code === 2) return "paused";
  if (event.cancelled) return "cancelled";
  if (event.code === 0) return "succeeded";
  return "failed";
}

export function defaultAutoEditExoPath(visualPath: string): string {
  const trimmed = visualPath.trim();
  if (!trimmed) return "";
  return `${trimmed.replace(/\.[^\\/.]+$/, "")}.auto-edit.exo`;
}
