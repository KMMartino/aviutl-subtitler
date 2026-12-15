import type { LogSource } from "../hooks/useBatchedLog";
import { ExternalLink, FolderOpen } from "lucide-react";
import type { AutoEditOutputs, RunState } from "../lib/types";
import type { TranslationKey } from "../../shared/i18n";
import { basename } from "../lib/autoEditDisplay";
import LogViewer from "./LogViewer";
import { useI18n } from "../i18n";

export type AutoEditStageStatus = "pending" | "running" | "complete" | "reused" | "blocked";

const STAGE_STATUS_KEY: Record<AutoEditStageStatus, TranslationKey> = {
  pending: "autoEdit.stagePending",
  running: "autoEdit.stageRunning",
  complete: "autoEdit.stageComplete",
  reused: "autoEdit.stageReused",
  blocked: "autoEdit.stageBlocked",
};

type Props = {
  stages: Array<[string, AutoEditStageStatus]>;
  runState: RunState;
  completedOutputs: Partial<AutoEditOutputs> | null;
  logs: LogSource;
  onClearLogs(): void;
};

/** Calm right rail: status dots + stage label + status text, outputs, then the live log. */
export default function AutoEditPipelineRail({ stages, runState, completedOutputs, logs, onClearLogs }: Props) {
  const { t } = useI18n();
  const finished = stages.filter(([, status]) => status === "complete" || status === "reused").length;
  const exoPath = completedOutputs?.exo_path;
  const narration = completedOutputs?.narration_exo_paths ?? [];

  return (
    <aside className="ae-rail" aria-label={t("autoEdit.pipeline")}>
      <div className="ae-rail-head">
        <span className="ae-kicker">{t("autoEdit.pipeline")}</span>
        {stages.length > 0 && <span className={`ae-rail-count state-${runState}`}>{finished} / {stages.length}</span>}
      </div>
      <ol className="ae-stages">
        {stages.length === 0 ? (
          <li className="ae-stage-empty">{t("autoEdit.pipelineEmpty")}</li>
        ) : stages.map(([stage, status]) => (
          <li key={stage} className={`ae-stage stage-${status}`} aria-current={status === "running" ? "step" : undefined}>
            <span className="ae-stage-dot" aria-hidden="true" />
            <span className="ae-stage-name">{stage.replaceAll("_", " ")}</span>
            <span className="ae-stage-status">{t(STAGE_STATUS_KEY[status] ?? "autoEdit.stagePending")}</span>
          </li>
        ))}
      </ol>

      {exoPath && (
        <div className="ae-outputs" role="status" aria-label={t("autoEdit.outputs")}>
          <div className="ae-outputs-head">
            <span className="ae-kicker">{runState === "succeeded" ? t("autoEdit.completeTitle") : t("autoEdit.outputs")}</span>
            <button type="button" className="ghost-link" onClick={() => void window.subtitler.showItemInFolder(exoPath)}><FolderOpen size={13} />{t("autoEdit.openFolder")}</button>
          </div>
          {[exoPath, ...narration].map((file, index) => (
            <div className={`ae-output-row${index === 0 ? " primary" : ""}`} key={file}>
              <span className="ae-output-ext">{file.split(".").pop()?.toUpperCase()}</span>
              <span className="ae-output-name" title={file}>{basename(file)}</span>
              <button type="button" className="ghost-link" onClick={() => void window.subtitler.openPath(file)}><ExternalLink size={12} />{t("autoEdit.openFile")}</button>
            </div>
          ))}
          {narration.length > 0 && <small className="ae-output-note">{t("autoEdit.narrationFiles", { count: narration.length })}</small>}
        </div>
      )}

      <LogViewer variant="console" logs={logs} onClear={onClearLogs} />
    </aside>
  );
}
