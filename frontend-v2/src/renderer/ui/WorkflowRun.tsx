import { useI18n } from "../i18n";
import { useStore } from "../state/createStore";
import { isRunBusy, run, runStore } from "../state/runStore";
import { invoke, openPath } from "./actions";
import { Banner } from "./Banner";
import { Button } from "./Button";
import { Card } from "./Card";
import { LogView } from "./LogView";

export function WorkflowRun({
  owner,
  results,
}: {
  owner: "subtitles" | "moments";
  results: (
    output: string,
    sidecars: string,
    cutVideo: string,
  ) => Array<[string, string]>;
}) {
  const state = useStore(runStore, (value) => value);
  const { common, t } = useI18n();
  if (state.owner !== owner || state.status === "idle") return null;
  const busy = isRunBusy(state);
  return (
    <Card
      title={t(state.status)}
      actions={
        busy && (
          <Button
            disabled={!state.runId || state.status === "stopping"}
            onClick={() => void run.stop(true)}
          >
            {common("common.cancel")}
          </Button>
        )
      }
    >
      {state.error && <Banner tone="danger" title={state.error} />}
      {state.status === "complete" &&
        results(state.outputPath, state.sidecarDir, state.cutVideo)
          .filter(([, path]) => path)
          .map(([label, path]) => (
            <div className="result-row" key={path}>
              <div className="result-path">
                <strong>{label}</strong>
                <p title={path} className="mono truncate">
                  {path}
                </p>
              </div>
              <Button small onClick={() => void openPath(path)}>
                {common("project.openResult")}
              </Button>
              <Button
                small
                onClick={() =>
                  void invoke(() => window.subtitler.showItemInFolder(path))
                }
              >
                {common("project.files")}
              </Button>
            </div>
          ))}
      <LogView text={state.logs} />
    </Card>
  );
}
