import { ListChecks, Pause, Play } from "lucide-react";
import { useI18n } from "../../i18n";
import { formatDuration } from "../../lib/format";
import { autoEdit } from "../../state/autoEditStore";
import { useStore } from "../../state/createStore";
import { projectStore } from "../../state/projectStore";
import { readinessStore } from "../../state/readinessStore";
import { isRunBusy, run, runStore } from "../../state/runStore";
import { ui } from "../../state/uiStore";
import { Banner } from "../../ui/Banner";
import { Button } from "../../ui/Button";
import { Card } from "../../ui/Card";
import { ResultsCard } from "./ResultsCard";
import { StageStepper } from "./StageStepper";

export function RunView() {
  const { t, common } = useI18n();
  const state = useStore(runStore, (snapshot) => snapshot);
  const readiness = useStore(readinessStore, (snapshot) => snapshot.status);
  const projectBusy = useStore(projectStore, (snapshot) => snapshot.busy);
  const busy = isRunBusy(state);
  const canPause =
    Boolean(state.runId) &&
    (state.status === "running" || state.status === "needs_review");
  const paused = state.status === "interrupted";

  return (
    <>
      <div className="run-head">
        <h1>{t("autoedit")}</h1>
        <div className="row">
          <Button onClick={() => ui.setDrawer(true)}>{t("activity")}</Button>
          {busy ? (
            <Button disabled={!canPause} onClick={() => void run.stop()}>
              <Pause size={15} aria-hidden="true" />
              {state.status === "stopping" ? t("stopping") : t("pause")}
            </Button>
          ) : (
            <Button onClick={run.reset}>{t("editSources")}</Button>
          )}
        </div>
      </div>
      {paused && (
        <Banner
          tone="warn"
          title={t("interrupted")}
          actions={
            state.checkpoint && (
              <>
                <Button
                  small
                  variant="primary"
                  disabled={readiness !== "ready" || projectBusy}
                  onClick={() => void autoEdit.resumePaused()}
                >
                  <Play size={14} aria-hidden="true" />
                  {t("resume")}
                </Button>
                {(readiness === "attention" || readiness === "error") && (
                  <Button small onClick={() => ui.openSettings()}>
                    {common("run.openSettings")}
                  </Button>
                )}
              </>
            )
          }
        >
          <p className="small">
            {t(state.checkpoint ? "pausedHelp" : "checkpointMissing")}
          </p>
        </Banner>
      )}
      {state.error && (
        <Banner tone="danger" title={t("failed")}>
          <p className="small">{state.error}</p>
        </Banner>
      )}
      {state.status === "needs_review" && (
        <Banner tone="warn" title={t("needs_review")} />
      )}
      <Card
        title={t("runProgress")}
        icon={<ListChecks size={16} aria-hidden="true" />}
        actions={
          state.elapsedMs !== null && (
            <span className="small muted">
              {formatDuration(state.elapsedMs / 1000)}
            </span>
          )
        }
      >
        <StageStepper stages={state.stages} />
      </Card>
      {state.outputs && (
        <ResultsCard
          outputs={{
            ...state.outputs,
            exo_path:
              state.status === "complete" &&
              state.projectDirectory &&
              state.outputPath
                ? state.outputPath
                : state.outputs.exo_path,
          }}
        />
      )}
    </>
  );
}
