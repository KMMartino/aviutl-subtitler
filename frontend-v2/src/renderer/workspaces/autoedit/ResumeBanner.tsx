import { useI18n } from "../../i18n";
import { basename } from "../../lib/paths";
import { autoEdit, autoEditStore } from "../../state/autoEditStore";
import { useStore } from "../../state/createStore";
import { Banner } from "../../ui/Banner";
import { Button } from "../../ui/Button";
import { Segmented } from "../../ui/Segmented";
import { StageStepper } from "./StageStepper";

export function ResumeBanner({ compatible }: { compatible: boolean }) {
  const { t, common, statusLabel } = useI18n();
  const draft = useStore(autoEditStore, (state) => state);
  const {
    match,
    matchLooking,
    inspecting,
    inspection,
    checkpointStatus,
    inspectError,
    resumeChoice,
  } = draft;
  if (matchLooking)
    return (
      <p className="small muted" role="status">
        {t("matchLooking")}
      </p>
    );
  if (!match) return null;
  const checkpoint = inspection ?? match.inspection;
  const stages = checkpointStatus?.auto_edit?.stages;

  return (
    <Banner
      title={t("checkpointFound")}
      tone={compatible ? "info" : "warn"}
      actions={
        <Button
          small
          disabled={inspecting}
          onClick={() => void autoEdit.inspect(match.path)}
        >
          {inspecting ? common("common.checking") : t("inspect")}
        </Button>
      }
    >
      <p className="small" title={match.path}>
        {basename(match.path)} · {statusLabel(checkpoint.artifact_status)}
      </p>
      {!compatible && <p className="small">{t("checkpointMismatch")}</p>}
      {inspectError && (
        <p className="field-error" role="alert">
          {inspectError}
        </p>
      )}
      {compatible && (
        <div className="row">
          <Segmented
            label={t("resumeChoice")}
            value={resumeChoice}
            onChange={autoEdit.setResumeChoice}
            options={[
              { value: "resume", label: t("resume") },
              { value: "fresh", label: t("fresh") },
            ]}
          />
        </div>
      )}
      {stages && <StageStepper stages={stages} />}
    </Banner>
  );
}
