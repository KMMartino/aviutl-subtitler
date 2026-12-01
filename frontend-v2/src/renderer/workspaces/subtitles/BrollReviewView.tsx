import { useEffect, useState } from "react";
import { useI18n } from "../../i18n";
import { useStore } from "../../state/createStore";
import type { ReviewInfo } from "../../state/runReducer";
import { run, runStore } from "../../state/runStore";
import { Banner } from "../../ui/Banner";
import { Button } from "../../ui/Button";
import { Card } from "../../ui/Card";
import { Field } from "../../ui/Field";
import { Segmented } from "../../ui/Segmented";
import { createReviewSession, type ReviewAction } from "./reviewSession";

export function BrollReviewView({
  review,
}: {
  review: Extract<ReviewInfo, { kind: "broll" }>;
}) {
  const { common, t } = useI18n();
  const [session] = useState(() => createReviewSession(review));
  const { choices, submitting, error, preview, previewError, loading } =
    useStore(session.store, (state) => state);
  const [index, setIndex] = useState(0);
  const [groundedAsset, setGroundedAsset] = useState("");
  const runError = useStore(runStore, (state) => state.error);
  const stopping = useStore(runStore, (state) => state.status === "stopping");
  const locked = submitting || stopping;
  const { candidates } = review.event;
  const candidate = candidates[index];
  const id = candidate?.id;
  const descriptionAsset = candidate?.descriptionRequired
    ? candidate.assetId
    : "";
  const choice = id ? choices.get(id) : undefined;
  useEffect(() => {
    if (id) void session.loadPreview(id);
  }, [id, session]);
  useEffect(() => {
    if (!descriptionAsset) return;
    let active = true;
    void window.subtitler
      .getMediaAsset(descriptionAsset)
      .then((asset) => {
        if (
          active &&
          (asset.aiDescription ||
            asset.userDescription ||
            asset.segments.length)
        )
          setGroundedAsset(descriptionAsset);
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, [descriptionAsset]);
  const useLibrary =
    !descriptionAsset ||
    descriptionAsset === groundedAsset ||
    choice?.action === "use_library";
  return (
    <Card title={common("broll.placementTitle")}>
      {candidate ? (
        <>
          <p>
            {common("broll.progress", {
              current: index + 1,
              total: candidates.length,
              decided: [...choices.values()].filter(
                ({ action, description }) =>
                  action !== "describe" || description.trim(),
              ).length,
            })}
          </p>
          <h3>{candidate.title}</h3>
          <p className="mono">
            {candidate.sourceStartSec.toFixed(2)} s –{" "}
            {candidate.sourceEndSec == null
              ? common("broll.videoEnd")
              : `${candidate.sourceEndSec.toFixed(2)} s`}
          </p>
          {candidate.transcriptText && <p>{candidate.transcriptText}</p>}
          {candidate.reason && (
            <p className="small muted">{candidate.reason}</p>
          )}
          {loading && <p role="status">{common("broll.preparingPreview")}</p>}
          {previewError && (
            <Banner
              tone="warn"
              title={previewError}
              actions={
                <Button onClick={() => void session.loadPreview(candidate.id)}>
                  {t("retry")}
                </Button>
              }
            />
          )}
          {preview &&
            !previewError &&
            (preview.mediaKind === "video" ? (
              <video
                key={preview.url}
                src={preview.url}
                controls
                width="100%"
                onError={() =>
                  session.store.set({
                    previewError: common("broll.previewUnavailable", {
                      error: candidate.title,
                    }),
                  })
                }
              />
            ) : (
              <img
                src={preview.url}
                width="100%"
                alt={common("broll.previewAlt", { title: candidate.title })}
                onError={() =>
                  session.store.set({
                    previewError: common("broll.previewUnavailable", {
                      error: candidate.title,
                    }),
                  })
                }
              />
            ))}
          <div className="row">
            <Segmented<ReviewAction | "">
              label={common("broll.placementTitle")}
              value={choice?.action ?? ""}
              disabled={locked}
              onChange={(action) => {
                if (action) session.choose(candidate.id, { action });
              }}
              options={[
                { value: "describe", label: common("broll.useWhole") },
                ...(useLibrary
                  ? [
                      {
                        value: "use_library" as const,
                        label: common(
                          candidate.descriptionRequired
                            ? "broll.useSaved"
                            : "broll.useScene",
                        ),
                      },
                    ]
                  : []),
                { value: "reject", label: common("broll.notMatch") },
              ]}
            />
          </div>
          {choice?.action === "describe" && (
            <Field label={common("broll.wholeDescription")}>
              {(props) => (
                <textarea
                  {...props}
                  className="input"
                  rows={3}
                  maxLength={4000}
                  disabled={locked}
                  value={choice.description}
                  onChange={(event) =>
                    session.choose(candidate.id, {
                      description: event.target.value,
                    })
                  }
                />
              )}
            </Field>
          )}
        </>
      ) : (
        <p>{common("broll.none")}</p>
      )}
      {(error || runError) && (
        <Banner tone="danger" title={error || runError} />
      )}
      <div className="row">
        <Button
          disabled={index === 0 || locked}
          onClick={() => setIndex(index - 1)}
        >
          {common("common.previous")}
        </Button>
        <Button
          disabled={index >= candidates.length - 1 || locked}
          onClick={() => setIndex(index + 1)}
        >
          {common("common.next")}
        </Button>
        <Button
          variant="primary"
          disabled={locked || !session.complete()}
          onClick={() => void session.submit()}
        >
          {common(submitting ? "common.submitting" : "broll.continue")}
        </Button>
        <Button disabled={locked} onClick={() => void run.stop(true)}>
          {common(stopping ? "review.cancelling" : "common.cancel")}
        </Button>
      </div>
    </Card>
  );
}
