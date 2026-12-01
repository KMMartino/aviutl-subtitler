import type {
  EditorialCheckpointInspection,
  EditorialCheckpointStatus,
  EditorialCheckpointSummary,
} from "@canon/renderer/lib/types";
import { X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useI18n } from "../../i18n";
import { errorMessage } from "../../lib/format";
import { basename } from "../../lib/paths";
import { autoEdit } from "../../state/autoEditStore";
import { invoke } from "../../ui/actions";
import { Button } from "../../ui/Button";
import { Pill } from "../../ui/Pill";
import { ResultsCard } from "./ResultsCard";
import { StageStepper } from "./StageStepper";

type Inspection = {
  detail: EditorialCheckpointInspection;
  status: EditorialCheckpointStatus;
};

function PastRun({
  summary,
  canResume,
  onResume,
  onRemove,
}: {
  summary: EditorialCheckpointSummary;
  canResume: boolean;
  onResume: (path: string) => void;
  onRemove: (path: string) => void;
}) {
  const { t, common, locale, statusLabel } = useI18n();
  const [inspection, setInspection] = useState<Inspection | null>(null);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState("");
  const { path, title, updatedAtUtc } = summary;
  const date = new Date(updatedAtUtc);
  const managed = inspection?.status.auto_edit;
  const available = Boolean(
    inspection?.detail.project_request.sources.length &&
    !inspection.status.unresolved_sources.length,
  );

  async function inspect() {
    setError("");
    setChecking(true);
    try {
      const [detail, status] = await Promise.all([
        window.subtitler.inspectEditorialCheckpoint(path),
        window.subtitler.getEditorialCheckpointStatus(path),
      ]);
      setInspection({ detail, status });
    } catch (failure) {
      setInspection(null);
      setError(errorMessage(failure));
    } finally {
      setChecking(false);
    }
  }

  return (
    <article className="past-run">
      <div className="row-between">
        <h3>{title || basename(path)}</h3>
        <Pill>{statusLabel(managed?.status ?? summary.status)}</Pill>
      </div>
      <p className="small mono truncate" title={path}>
        {basename(path)}
      </p>
      {!Number.isNaN(date.valueOf()) && (
        <time className="small muted" dateTime={updatedAtUtc}>
          {date.toLocaleString(locale)}
        </time>
      )}
      <div className="row">
        <Button small disabled={checking} onClick={() => void inspect()}>
          {checking ? common("common.checking") : t("inspect")}
        </Button>
        {managed?.compatible && available && managed.status !== "running" && (
          <Button
            small
            variant="primary"
            disabled={!canResume || checking}
            onClick={() => onResume(path)}
          >
            {t("resume")}
          </Button>
        )}
        <Button
          small
          variant="ghost"
          disabled={checking}
          onClick={() => onRemove(path)}
        >
          {t("removeRun")}
        </Button>
      </div>
      {error && (
        <p className="field-error" role="alert">
          {error}
        </p>
      )}
      {inspection && (
        <p className="small muted">
          {t(
            !managed?.compatible
              ? "checkpointUnsupported"
              : available
                ? "storedSources"
                : "unavailableSources",
          )}
        </p>
      )}
      {managed && <StageStepper stages={managed.stages} />}
      {managed && <ResultsCard outputs={managed.outputs} />}
    </article>
  );
}

export function PastRunsDrawer({
  onClose,
  canResume,
}: {
  onClose: () => void;
  canResume: boolean;
}) {
  const { t, common } = useI18n();
  const closeButton = useRef<HTMLDivElement>(null);
  const [items, setItems] = useState<EditorialCheckpointSummary[] | null>(null);
  const [error, setError] = useState("");
  const removing = useRef(new Set<string>());

  useEffect(() => {
    const previous = document.activeElement;
    closeButton.current?.querySelector("button")?.focus();
    return () => {
      if (previous instanceof HTMLElement && previous.isConnected)
        previous.focus();
    };
  }, []);

  useEffect(() => {
    let active = true;
    void window.subtitler
      .listEditorialCheckpoints()
      .then((list) => {
        if (active) setItems(list);
      })
      .catch((failure) => {
        if (active) setError(errorMessage(failure));
      });
    return () => {
      active = false;
    };
  }, []);

  function remove(path: string) {
    if (removing.current.has(path)) return;
    removing.current.add(path);
    void invoke(async () => {
      try {
        await window.subtitler.removeEditorialCheckpoint(path);
        setItems((list) => list?.filter((item) => item.path !== path) ?? null);
      } finally {
        removing.current.delete(path);
      }
    });
  }

  return (
    <aside
      className="drawer-panel"
      aria-labelledby="past-runs-title"
      onKeyDown={(event) => {
        if (event.key === "Escape") onClose();
      }}
    >
      <header className="drawer-head" ref={closeButton}>
        <h2 id="past-runs-title">{t("pastRuns")}</h2>
        <Button
          small
          iconOnly
          variant="ghost"
          aria-label={t("close")}
          onClick={onClose}
        >
          <X size={16} />
        </Button>
      </header>
      <div className="drawer-body">
        {error ? (
          <p className="field-error" role="alert">
            {error}
          </p>
        ) : !items ? (
          <p className="small muted" role="status">
            {common("common.checking")}
          </p>
        ) : (
          items.length === 0 && <p className="small muted">{t("noPastRuns")}</p>
        )}
        {items?.map((summary) => (
          <PastRun
            key={summary.path}
            summary={summary}
            canResume={canResume}
            onRemove={remove}
            onResume={(path) => {
              onClose();
              void autoEdit.resume(path);
            }}
          />
        ))}
      </div>
    </aside>
  );
}
