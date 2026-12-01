import { useEffect, useState } from "react";
import { useI18n } from "../../i18n";
import { useStore } from "../../state/createStore";
import type { ReviewInfo } from "../../state/runReducer";
import { run, runStore } from "../../state/runStore";
import { Banner } from "../../ui/Banner";
import { Button } from "../../ui/Button";
import { Card } from "../../ui/Card";
import { Segmented } from "../../ui/Segmented";
import { createReviewSession, type ReviewAction } from "./reviewSession";

type Variant = "original" | "seam" | "source";

export function SilenceReviewView({
  review,
}: {
  review: Extract<ReviewInfo, { kind: "silence" }>;
}) {
  const { common, t } = useI18n();
  const [session] = useState(() => createReviewSession(review));
  const { choices, submitting, error, preview, previewError, loading } =
    useStore(session.store, (state) => state);
  const [index, setIndex] = useState(0);
  const [variant, setVariant] = useState<Variant>("original");
  const runError = useStore(runStore, (state) => state.error);
  const stopping = useStore(runStore, (state) => state.status === "stopping");
  const locked = submitting || stopping;
  const { candidates, runId } = review.event;
  const candidate = candidates[index];
  const nextId = candidates[index + 1]?.id;
  const candidateId = candidate?.id;
  useEffect(() => {
    if (candidateId) void session.loadPreview(candidateId, variant);
  }, [candidateId, session, variant]);
  useEffect(() => {
    if (nextId)
      void window.subtitler
        .prefetchSilenceProxies(runId, [nextId])
        .catch(() => undefined);
  }, [nextId, runId]);
  return (
    <Card title={common("silence.title")}>
      {candidate ? (
        <>
          <p>
            {common("silence.progress", {
              current: index + 1,
              total: candidates.length,
              decided: choices.size,
              remaining: candidates.length - choices.size,
            })}
          </p>
          <p className="mono">
            {candidate.cutStart.toFixed(2)} s – {candidate.cutEnd.toFixed(2)} s
            ·{" "}
            {common("silence.proposedRemoval", {
              seconds: candidate.cutDuration.toFixed(2),
            })}
          </p>
          <div className="row">
            <Segmented<Variant>
              label={common("input.file")}
              value={variant}
              onChange={setVariant}
              options={[
                { value: "original", label: common("silence.original") },
                { value: "seam", label: common("silence.after") },
                { value: "source", label: common("input.file") },
              ]}
            />
            <Button
              disabled={loading}
              onClick={() => void session.loadPreview(candidate.id, variant)}
            >
              {t("retry")}
            </Button>
          </div>
          {loading && <p role="status">{common("silence.preparingPreview")}</p>}
          {previewError && <Banner tone="warn" title={previewError} />}
          {preview && !previewError && (
            <video
              key={preview.url}
              src={preview.url}
              controls
              width="100%"
              onLoadedMetadata={(event) => {
                if (variant === "source")
                  event.currentTarget.currentTime = Math.max(
                    0,
                    candidate.cutStart - 2,
                  );
              }}
              onError={() =>
                session.store.set({
                  previewError: common(
                    variant === "seam"
                      ? "silence.seamPreviewError"
                      : "silence.originalPreviewError",
                  ),
                })
              }
            />
          )}
          <div className="row">
            <Segmented<ReviewAction | "">
              label={common("silence.title")}
              value={choices.get(candidate.id)?.action ?? ""}
              disabled={locked}
              onChange={(action) => {
                if (action) session.choose(candidate.id, { action });
              }}
              options={[
                { value: "accept_cut", label: common("silence.accept") },
                { value: "reject_cut", label: common("silence.reject") },
                {
                  value: "mark_and_reject",
                  label: common("silence.markReject"),
                },
              ]}
            />
          </div>
        </>
      ) : (
        <p>{common("silence.none")}</p>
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
          {common(submitting ? "common.submitting" : "silence.submit")}
        </Button>
        <Button disabled={locked} onClick={() => void run.stop(true)}>
          {common(stopping ? "review.cancelling" : "common.cancel")}
        </Button>
      </div>
    </Card>
  );
}
