import { useI18n } from "../../i18n";
import { formatDuration } from "../../lib/format";
import { useStore } from "../../state/createStore";
import { isRunBusy, runStore } from "../../state/runStore";
import { ui } from "../../state/uiStore";
import { Banner } from "../../ui/Banner";
import { Button } from "../../ui/Button";
import { Card } from "../../ui/Card";
import { Field } from "../../ui/Field";
import { AudioTrackField, MediaInput } from "../../ui/MediaInput";
import { WorkflowRun } from "../../ui/WorkflowRun";
import {
  acquireMomentSource,
  buildMomentSpec,
  cancelMomentSource,
  clearMomentFacecam,
  momentsStore,
  parseRange,
  selectMomentSpeech,
  setMomentInput,
  startMoments,
} from "./momentsStore";

export function MomentsWorkspace() {
  const { common, locale, t } = useI18n();
  const draft = useStore(momentsStore, (state) => state);
  const busy = useStore(runStore, isRunBusy);
  const {
    acquiring,
    cancelling,
    gameplay,
    facecam,
    speechSource,
    audioTrack,
    url,
    start,
    end,
    query,
    acquired,
    progress,
    outdated,
    error,
  } = draft;
  const disabled = busy || acquiring;
  const range = parseRange(
    start,
    end,
    url.trim() ? undefined : gameplay.analysis?.durationSeconds,
  );
  const speech = draft[speechSource].analysis;
  return (
    <div className="workspace-inner workspace-wide">
      <header className="workspace-head">
        <div>
          <h1>{t("moments")}</h1>
          <p className="muted">{common("moments.help")}</p>
        </div>
      </header>
      <Card title={common("input.title")}>
        <div className="slot-grid">
          <div className="stack">
            <h3>{t("gameplay")}</h3>
            <MediaInput
              slot={gameplay}
              label={t("gameplay")}
              disabled={disabled}
              onChange={async (path) => {
                momentsStore.set({ url: "", start: "", end: "" });
                await setMomentInput("gameplay", path);
              }}
            />
          </div>
          <div className="stack">
            <h3>{t("facecam")}</h3>
            <MediaInput
              slot={facecam}
              label={t("facecam")}
              disabled={disabled}
              onChange={(path) => setMomentInput("facecam", path)}
            />
            {facecam.path && (
              <div className="row">
                <Button small disabled={disabled} onClick={clearMomentFacecam}>
                  {common("moments.removeFacecam")}
                </Button>
              </div>
            )}
          </div>
        </div>
        <div className="form-grid">
          <Field label={common("project.speech")}>
            {(props) => (
              <select
                {...props}
                className="input"
                disabled={disabled}
                value={speechSource}
                onChange={(event) =>
                  selectMomentSpeech(
                    event.target.value === "facecam" ? "facecam" : "gameplay",
                  )
                }
              >
                <option value="gameplay">{t("gameplay")}</option>
                <option value="facecam" disabled={!facecam.path}>
                  {t("facecam")}
                </option>
              </select>
            )}
          </Field>
          {!!speech?.audioTracks.length && (
            <AudioTrackField
              label={common("moments.audioTrack")}
              tracks={speech.audioTracks}
              value={audioTrack}
              onChange={(audioTrack) => momentsStore.set({ audioTrack })}
            />
          )}
        </div>
        {speech && !speech.audioTracks.length && (
          <Banner tone="warn" title={t("noAudio")} />
        )}
        <Field label={common("input.sourceUrl")}>
          {(props) => (
            <input
              {...props}
              type="url"
              className="input"
              disabled={disabled}
              value={url}
              onChange={(event) =>
                momentsStore.set({ url: event.target.value })
              }
            />
          )}
        </Field>
        <div className="form-grid">
          <Field label={common("moments.start")}>
            {(props) => (
              <input
                {...props}
                className="input input-mono"
                disabled={disabled}
                placeholder="0:00"
                value={start}
                onChange={(event) =>
                  momentsStore.set({ start: event.target.value })
                }
              />
            )}
          </Field>
          <Field label={common("moments.end")}>
            {(props) => (
              <input
                {...props}
                className="input input-mono"
                disabled={disabled}
                placeholder={common("moments.toEnd")}
                value={end}
                onChange={(event) =>
                  momentsStore.set({ end: event.target.value })
                }
              />
            )}
          </Field>
        </div>
        {!range ? (
          <Banner tone="warn" title={common("moments.invalidRange")} />
        ) : (
          <p className="small muted">{common("moments.rangeHelp")}</p>
        )}
        {acquired && !url.trim() && (
          <p className="small muted">
            {common("moments.origin", {
              time: formatDuration(acquired.sourceStartSec),
            })}
          </p>
        )}
        <div className="row">
          <Button
            disabled={disabled || !url.trim() || !range}
            onClick={() => void acquireMomentSource()}
          >
            {common(
              acquiring ? "input.downloadingSource" : "input.downloadSource",
            )}
          </Button>
          {acquiring && (
            <Button
              disabled={cancelling}
              onClick={() => void cancelMomentSource()}
            >
              {common("common.cancel")}
            </Button>
          )}
          {progress !== null && (
            <progress
              aria-label={common("input.downloadingSource")}
              value={progress}
              max={100}
            />
          )}
        </div>
        {outdated && (
          <Banner
            title={common("moments.outdated")}
            tone="warn"
            actions={
              <Button onClick={() => ui.openSettings("tools")}>
                {common("moments.update")}
              </Button>
            }
          />
        )}
        {error && <Banner title={error} tone="danger" />}
      </Card>
      <Card title={common("moments.query")}>
        <Field
          label={common("moments.query")}
          hint={common("moments.outputHelp")}
        >
          {(props) => (
            <textarea
              {...props}
              className="input"
              rows={3}
              disabled={disabled}
              placeholder={common("moments.queryHint")}
              value={query}
              onChange={(event) =>
                momentsStore.set({ query: event.target.value })
              }
            />
          )}
        </Field>
        <div className="row">
          <Button
            variant="primary"
            disabled={disabled || !buildMomentSpec(draft, locale)}
            onClick={() => void startMoments()}
          >
            {common("moments.title")}
          </Button>
        </div>
      </Card>
      <WorkflowRun
        owner="moments"
        results={(output) => [
          [t("momentsJson"), output],
          [common("moments.report"), output.replace(/\.json$/i, ".html")],
          [common("output.exo"), output.replace(/\.json$/i, ".exo")],
        ]}
      />
    </div>
  );
}
