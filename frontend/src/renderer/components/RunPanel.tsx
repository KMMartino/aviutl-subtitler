import { memo } from "react";
import { hostedOptions } from "../../shared/hostedModelCatalog";
import { Play, Square } from "lucide-react";
import StatusBadge from "./StatusBadge";
import type { CoreWorkflowSettings, RunState } from "../lib/types";
import { useI18n } from "../i18n";

type Props = {
  state: RunState;
  elapsed: React.ReactNode;
  canRun: boolean;
  blockedReason?: string;
  onConfigure?(): void;
  onRun(): void;
  onCancel(): void;
  processingMode?: "local" | "hosted";
  models?: Pick<CoreWorkflowSettings, "hosted" | "local">;
  onOpenModels?(): void;
  onProcessingMode?(mode: "local" | "hosted"): void;
  download?: boolean;
  downloadProgress?: number | null;
  variant?: "panel" | "footer";
};

function modelSummary(mode: Props["processingMode"], models: Props["models"]) {
  if (mode === "hosted" && models?.hosted) {
    const { transcriptionModel, transcriptionProvider, cleanupModel, cleanupProvider } = models.hosted;
    const transcription = hostedOptions("transcription").find(item => item.provider === transcriptionProvider && item.model === transcriptionModel);
    const cleanup = hostedOptions("cleanup").find(item => item.provider === cleanupProvider && item.model === cleanupModel);
    const details = [transcription?.label || transcriptionModel, cleanup?.label || cleanupModel];
    return { details, labels: details.map(label => label.replace(/^(OpenAI|Alibaba) /, "").split(/ · | - /)[0]) };
  }
  const details = [models?.local?.model, models?.local?.cleanupModel];
  return { details, labels: details.map(path => path?.split(/[\\/]/).pop()?.replace(/\.gguf$/i, "")) };
}

function RunPanel({ state, elapsed, canRun, blockedReason, onConfigure, onRun, onCancel, processingMode, models, onOpenModels, onProcessingMode, download, downloadProgress, variant = "panel" }: Props) {
  const { t } = useI18n();
  if (variant === "footer") {
    const summary = modelSummary(processingMode, models);
    return (
      <footer className="ae-foot ws-foot" aria-label={t("run.title")}>
        <div className="ae-foot-status">
          <StatusBadge state={state} />
          <span className="ae-elapsed">{elapsed}</span>
          {processingMode && (
            <div className="ae-seg" role="group" aria-label={t("moments.llm")}>
              {(["local", "hosted"] as const).map((mode) => (
                <button
                  key={mode}
                  type="button"
                  disabled={state === "running"}
                  aria-pressed={processingMode === mode}
                  className={processingMode === mode ? "active" : ""}
                  onClick={() => onProcessingMode?.(mode)}
                >
                  {t(`mode.${mode}`)}
                </button>
              ))}
            </div>
          )}
          {processingMode && onOpenModels && (
            <button type="button" className="ws-model-summary" onClick={onOpenModels}
              title={t("settings.tab.models") + "\n" + summary.details.filter(Boolean).join("\n")}>
              {summary.labels.filter(Boolean).join(" · ") || t("settings.tab.models")}
            </button>
          )}
          {!canRun && blockedReason && state !== "running" && (
            <span className="ae-foot-message tone-warn" role="status" title={blockedReason}>
              {blockedReason}
            </span>
          )}
          {!canRun && blockedReason && state !== "running" && onConfigure && (
            <button type="button" className="ghost-link" onClick={onConfigure}>
              {t("run.openSettings")}
            </button>
          )}
          {downloadProgress !== undefined && (
            <span className="ws-download-progress" role="status">
              <span>{t("input.downloadingSource")}</span>
              {downloadProgress !== null && <progress value={downloadProgress} max={100} />}
            </span>
          )}
        </div>
        <div className="ae-foot-actions">
          {state === "running" ? (
            <button type="button" className="ae-btn ae-cta" onClick={onCancel}>
              <Square size={14} /> {t("run.cancel")}
            </button>
          ) : (
            <button type="button" className="primary ae-cta" disabled={!canRun} onClick={onRun}>
              <Play size={14} /> {t(download ? "run.downloadAndRun" : "run.start")}
            </button>
          )}
        </div>
      </footer>
    );
  }
  return (
    <section className="panel run-panel">
      <div className="panel-title">{t("run.title")}</div>
      {processingMode && <div className="segmented" role="group" aria-label={t("moments.llm")}>
        {(["local", "hosted"] as const).map(mode => <button key={mode} disabled={state === "running"} aria-pressed={processingMode === mode} className={processingMode === mode ? "active" : ""} onClick={() => onProcessingMode?.(mode)}>{t(`mode.${mode}`)}</button>)}
      </div>}
      <div className="run-row">
        <StatusBadge state={state} />
        <span className="elapsed">{elapsed}</span>
      </div>
      {!canRun && blockedReason && state !== "running" && <div className="run-blocker" role="status">
        <span>{blockedReason}</span>
        {onConfigure && <button onClick={onConfigure}>{t("run.openSettings")}</button>}
      </div>}
      <div className="row">
        <button className="primary" disabled={!canRun || state === "running"} onClick={onRun}><Play size={16} /> {t(download ? "run.downloadAndRun" : "run.start")}</button>
        <button disabled={state !== "running"} onClick={onCancel}><Square size={16} /> {t("run.cancel")}</button>
      </div>
      {downloadProgress !== undefined && <div role="status">{t("input.downloadingSource")}{downloadProgress !== null && <progress value={downloadProgress} max={100} />}</div>}
    </section>
  );
}

export default memo(RunPanel);
