import type { EditorialCheckpointInspection } from "@canon/renderer/lib/types";
import { FileOutput, ListChecks } from "lucide-react";
import { useEffect, useState } from "react";
import { useI18n } from "../../i18n";
import { validExoPath } from "../../lib/paths";
import { autoEdit, autoEditStore } from "../../state/autoEditStore";
import { useStore } from "../../state/createStore";
import { projectStore } from "../../state/projectStore";
import { invoke } from "../../ui/actions";
import { Button } from "../../ui/Button";
import { Card } from "../../ui/Card";
import { Combobox } from "../../ui/Combobox";
import { Field } from "../../ui/Field";
import { PathField } from "../../ui/PathField";

export function DetailsCard({
  resumeInspection,
}: {
  resumeInspection?: EditorialCheckpointInspection;
}) {
  const { t } = useI18n();
  const { gameTitle, outputPath, outputTouched } = useStore(
    autoEditStore,
    (state) => state,
  );
  const [games, setGames] = useState<string[]>([]);
  const project = useStore(projectStore, (state) => state.project);
  const resuming = Boolean(resumeInspection);
  const displayedTitle =
    resumeInspection?.project_request.titleOrGame ?? gameTitle;
  const displayedOutput = resumeInspection?.auto_edit?.output ?? outputPath;
  useEffect(() => {
    let active = true;
    void window.subtitler
      .listEditorialGames()
      .then((items) => {
        if (active) setGames([...new Set(items.map(({ title }) => title))]);
      })
      .catch(() => {
        /* The title field also accepts free text. */
      });
    return () => {
      active = false;
    };
  }, []);

  return (
    <Card
      title={t("details")}
      icon={<ListChecks size={16} aria-hidden="true" />}
    >
      <div className="form-grid">
        <Field label={t("gameTitle")}>
          {(props) => (
            <Combobox
              {...props}
              value={displayedTitle}
              options={games}
              placeholder={t("gamePlaceholder")}
              onChange={autoEdit.setGameTitle}
              disabled={resuming}
            />
          )}
        </Field>
        <Field
          label={t("outputExo")}
          error={
            !project && !resuming && outputPath && !validExoPath(outputPath)
              ? t("invalidOutput")
              : undefined
          }
        >
          {(props) => (
            <PathField
              {...props}
              value={displayedOutput}
              onChange={(event) => autoEdit.setOutputPath(event.target.value)}
              onBrowse={() => void invoke(autoEdit.chooseOutput)}
              disabled={resuming || Boolean(project)}
            />
          )}
        </Field>
      </div>
      {project && !resuming && (
        <p className="muted small">{t("projectManagedOutput")}</p>
      )}
      {outputPath && !resuming && !project && (
        <div className="output-preview">
          <FileOutput size={14} aria-hidden="true" />
          <span className="truncate mono" title={outputPath}>
            {outputPath}
          </span>
          {outputTouched && (
            <Button small variant="ghost" onClick={autoEdit.useDefaultOutput}>
              {t("defaultOutput")}
            </Button>
          )}
        </div>
      )}
    </Card>
  );
}
