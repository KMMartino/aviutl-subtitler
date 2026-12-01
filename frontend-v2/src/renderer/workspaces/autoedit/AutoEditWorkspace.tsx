import { History, Play } from "lucide-react";
import { useState } from "react";
import { useI18n } from "../../i18n";
import {
  autoEdit,
  autoEditStore,
  isCompatible,
  startBlockers,
} from "../../state/autoEditStore";
import { useStore } from "../../state/createStore";
import { readinessStore } from "../../state/readinessStore";
import {
  projectStore,
  resumableProjectResults,
  sameMediaPath,
} from "../../state/projectStore";
import { isRunBusy, runStore } from "../../state/runStore";
import { settingsStore } from "../../state/settingsStore";
import { ui } from "../../state/uiStore";
import { Banner } from "../../ui/Banner";
import { Button } from "../../ui/Button";
import { DetailsCard } from "./DetailsCard";
import { PastRunsDrawer } from "./PastRunsDrawer";
import { ReadinessBar } from "./ReadinessBar";
import { ResumeBanner } from "./ResumeBanner";
import { RunView } from "./RunView";
import { SourceCard, sourceProblems } from "./SourceCard";

export function AutoEditWorkspace() {
  const { t, common } = useI18n();
  const [historyOpen, setHistoryOpen] = useState(false);
  const draft = useStore(autoEditStore, (state) => state);
  const readiness = useStore(readinessStore, (state) => state);
  const runState = useStore(runStore, (state) => state);
  const { project, busy: projectBusy } = useStore(
    projectStore,
    (state) => state,
  );
  const hasSettings = useStore(settingsStore, (state) =>
    Boolean(state.settings && state.configPaths["hosted-long-stream"]),
  );
  const inspection = draft.inspection ?? draft.match?.inspection;
  const matchPath = draft.match?.path;
  const checkpointEligible =
    !project ||
    Boolean(
      matchPath &&
      resumableProjectResults(project).some(({ outputPath }) =>
        sameMediaPath(outputPath, matchPath),
      ),
    );
  const compatible = Boolean(
    inspection?.auto_edit &&
    isCompatible(inspection) &&
    inspection.matches_sources &&
    inspection.auto_edit.status !== "running" &&
    !draft.checkpointStatus?.unresolved_sources.length,
  );
  const resuming = Boolean(
    matchPath &&
    compatible &&
    checkpointEligible &&
    draft.resumeChoice === "resume",
  );
  const ready = readiness.status === "ready" && hasSettings;
  const blockers = startBlockers(draft, hasSettings, Boolean(project));
  const newRunAllowed =
    !blockers.length && !Object.values(sourceProblems(draft)).some(Boolean);
  const canStart =
    ready &&
    !isRunBusy(runState) &&
    !projectBusy &&
    !draft.matchLooking &&
    !draft.inspecting &&
    (resuming || newRunAllowed);

  return (
    <div className="workspace-inner">
      {runState.owner === "autoedit" && runState.status !== "idle" ? (
        <>
          <ReadinessBar />
          <RunView />
        </>
      ) : (
        <>
          <header className="workspace-head">
            <h1>{t("autoedit")}</h1>
            <Button
              aria-expanded={historyOpen}
              aria-controls={historyOpen ? "past-runs-title" : undefined}
              onClick={() => setHistoryOpen(!historyOpen)}
            >
              <History size={16} aria-hidden="true" />
              {t("pastRuns")}
            </Button>
          </header>
          <ReadinessBar />
          {(readiness.status === "attention" ||
            readiness.status === "error") && (
            <Banner
              title={t("providersBlocked")}
              tone="warn"
              actions={
                <Button small onClick={() => ui.openSettings()}>
                  {common("run.openSettings")}
                </Button>
              }
            >
              {readiness.error && <p className="small">{readiness.error}</p>}
            </Banner>
          )}
          <SourceCard />
          {checkpointEligible && <ResumeBanner compatible={compatible} />}
          <DetailsCard resumeInspection={resuming ? inspection : undefined} />
          <div className="row">
            <Button
              variant="primary"
              disabled={!canStart}
              onClick={() => {
                if (resuming && draft.match)
                  void autoEdit.resume(draft.match.path);
                else void autoEdit.startNew();
              }}
            >
              <Play size={15} aria-hidden="true" />
              {t(resuming ? "resume" : "start")}
            </Button>
          </div>
          {historyOpen && (
            <PastRunsDrawer
              onClose={() => setHistoryOpen(false)}
              canResume={ready && !isRunBusy(runState) && !projectBusy}
            />
          )}
        </>
      )}
    </div>
  );
}
