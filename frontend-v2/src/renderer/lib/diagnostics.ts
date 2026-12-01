import type { AppSettings, AutoEditPreflightResult, RuntimeSetupStatus } from "@canon/renderer/lib/types";

/** Replaces the user's home directory and name with "~" so diagnostics can be shared safely. */
export function redactPath(path: string | undefined): string {
  if (!path) return "(default)";
  return path.replace(/^[a-zA-Z]:[\\/]Users[\\/][^\\/]+/i, "~").replace(/^\/(?:home|Users)\/[^/]+/, "~");
}

export function buildDiagnostics(input: {
  appVersion: string;
  settings: AppSettings | null;
  readiness: AutoEditPreflightResult | null;
  runtime: RuntimeSetupStatus | null;
  userAgent: string;
}): string {
  const lines: string[] = [`SubUtl Studio ${input.appVersion}`, input.userAgent, ""];
  const { settings, readiness, runtime } = input;
  if (settings) {
    lines.push(
      "[settings]",
      `locale: ${settings.appLocale}`,
      `theme: ${settings.theme}`,
      `envFile: ${redactPath(settings.envFile)}`,
      `codexHome: ${redactPath(settings.codexHome)}`,
      `pythonPath: ${redactPath(settings.pythonPath)}`,
      `ffmpegMode: ${settings.ffmpegMode ?? "auto"}`,
      "",
    );
  }
  if (readiness) {
    lines.push("[auto-edit readiness]", `ready: ${readiness.ready}`, `codexHome: ${redactPath(readiness.codex_home)}`);
    for (const [key, provider] of Object.entries(readiness.providers)) lines.push(`${key}: ${provider.status} — ${provider.detail}`);
    lines.push("");
  }
  if (runtime) {
    lines.push(
      "[runtime]",
      `python: ${runtime.python.ready ? "ready" : "not ready"} (${runtime.python.source})`,
      `ffmpeg: ${runtime.ffmpeg.ready ? "ready" : "not ready"} (${runtime.ffmpeg.source}) ${runtime.ffmpeg.version}`,
      `yt-dlp: ${runtime.ytDlp.ready ? "ready" : "not ready"} ${runtime.ytDlp.version}`,
    );
  }
  return lines.join("\n");
}
