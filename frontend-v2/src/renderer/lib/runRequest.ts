import type {
  AppSettings,
  RunRequest,
  WorkflowName,
} from "@canon/renderer/lib/types";

export function runOptions(
  settings: AppSettings,
  workflow: WorkflowName,
  configPath: string,
) {
  return {
    workflow,
    configPath,
    envFile: settings.envFile,
    profile: false,
    sidecarsEnabled: false,
    cutSilenceEncoderPreset: settings.cutSilenceEncoderPreset,
    silencePreviewHeight: settings.silencePreviewHeight,
    silencePreviewFps: settings.silencePreviewFps,
  } satisfies Partial<RunRequest>;
}
