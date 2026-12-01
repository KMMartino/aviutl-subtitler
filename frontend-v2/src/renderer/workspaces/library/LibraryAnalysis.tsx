import type {
  MediaAnalysisDetail,
  MediaAnalysisScope,
  MediaAssetAnalysisResult,
  MediaAssetKind,
} from "@canon/renderer/lib/types";
import { useEffect, useRef, useState } from "react";
import { useI18n } from "../../i18n";
import { errorMessage } from "../../lib/format";
import { Banner } from "../../ui/Banner";
import { Button } from "../../ui/Button";
import { Field } from "../../ui/Field";

type Plan = {
  ids: string[];
  privacy: string;
  estimates: Array<{
    detail: MediaAnalysisDetail;
    cost: number;
    samples: number;
    recommended: boolean;
  }>;
};

export async function assetPlan(
  id: string,
  scope?: MediaAnalysisScope,
): Promise<Plan> {
  const estimates = await window.subtitler.estimateMediaAssetAnalysis(
    id,
    scope,
  );
  return {
    ids: [id],
    privacy: estimates[0]?.privacyNotice ?? "",
    estimates: estimates.map((item) => ({
      detail: item.detail,
      cost: item.estimatedCostUsd,
      samples: item.sampleCount,
      recommended: item.recommended,
    })),
  };
}

export async function bulkPlan(kind: MediaAssetKind | ""): Promise<Plan> {
  const plan = await window.subtitler.planBulkMediaAnalysis(kind);
  return {
    ids: plan.assetIds,
    privacy: plan.privacyNotice,
    estimates: plan.estimates.map((item) => ({
      detail: item.detail,
      cost: item.estimatedCostUsd,
      samples: item.sampleCount,
      recommended:
        item.recommendedAssetCount > 0 &&
        item.recommendedAssetCount === item.assetCount,
    })),
  };
}

export function LibraryAnalysis({
  plan,
  scope,
  onAsset,
  onBusy,
}: {
  plan: Plan;
  scope?: MediaAnalysisScope;
  onAsset: (result: MediaAssetAnalysisResult) => void;
  onBusy: (busy: boolean) => void;
}) {
  const { common } = useI18n();
  const [detail, setDetail] = useState(
    plan.estimates.find(({ recommended }) => recommended)?.detail ??
      plan.estimates[0]?.detail ??
      "simple",
  );
  const [active, setActive] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [progress, setProgress] = useState({
    done: 0,
    succeeded: 0,
    cost: 0,
    error: "",
    finished: false,
    stopped: false,
  });
  const current = useRef({ id: "", stop: false });
  useEffect(
    () => () => {
      current.current.stop = true;
      if (current.current.id)
        void window.subtitler
          .cancelMediaAssetAnalysis(current.current.id)
          .catch(() => undefined);
    },
    [],
  );

  async function start() {
    if (active) return;
    current.current.stop = false;
    setActive(true);
    onBusy(true);
    let done = 0,
      succeeded = 0,
      cost = 0;
    const failures: string[] = [];
    setProgress({
      done,
      succeeded,
      cost,
      error: "",
      finished: false,
      stopped: false,
    });
    try {
      for (const id of plan.ids) {
        if (current.current.stop) break;
        current.current.id = id;
        try {
          const result = await window.subtitler.analyzeMediaAsset(
            id,
            detail,
            scope,
          );
          succeeded++;
          cost += result.costUsd;
          onAsset(result);
        } catch (reason) {
          if (!current.current.stop) failures.push(errorMessage(reason));
        }
        done++;
        setProgress({
          done,
          succeeded,
          cost,
          error: failures.join("\n"),
          finished: false,
          stopped: false,
        });
      }
      setProgress({
        done,
        succeeded,
        cost,
        error: failures.join("\n"),
        finished: true,
        stopped: current.current.stop,
      });
    } finally {
      current.current.id = "";
      setActive(false);
      setCancelling(false);
      onBusy(false);
    }
  }

  async function stop() {
    current.current.stop = true;
    setCancelling(true);
    try {
      if (current.current.id)
        await window.subtitler.cancelMediaAssetAnalysis(current.current.id);
    } catch (reason) {
      setProgress((state) => ({ ...state, error: errorMessage(reason) }));
    }
  }

  if (!plan.ids.length) return <p>{common("media.noAnalysisAssets")}</p>;
  return (
    <div className="stack">
      {plan.privacy && <p className="small muted">{plan.privacy}</p>}
      <Field label={common("media.estimatedCost")}>
        {(props) => (
          <select
            {...props}
            className="input"
            disabled={active}
            value={detail}
            onChange={(event) =>
              setDetail(event.target.value as MediaAnalysisDetail)
            }
          >
            {plan.estimates.map((item) => (
              <option key={item.detail} value={item.detail}>
                {common(`media.detail.${item.detail}`)} · {item.samples} · $
                {item.cost.toFixed(3)}
                {item.recommended ? ` · ${common("media.recommended")}` : ""}
              </option>
            ))}
          </select>
        )}
      </Field>
      {(active || progress.finished) && (
        <p role="status">
          {common("media.processed", {
            processed: progress.done,
            total: plan.ids.length,
          })}{" "}
          ·{" "}
          {common("media.progress", {
            succeeded: progress.succeeded,
            cost: progress.cost.toFixed(3),
            failures: "",
          })}
          {progress.stopped ? ` · ${common("media.analysisStopped")}` : ""}
        </p>
      )}
      {progress.error && <Banner tone="danger" title={progress.error} />}
      <div className="row">
        <Button
          variant="primary"
          disabled={
            active ||
            !plan.estimates.length ||
            (progress.finished && progress.succeeded > 0)
          }
          onClick={() => void start()}
        >
          {common(plan.ids.length > 1 ? "media.startBulk" : "media.analyze")}
        </Button>
        {active && (
          <Button disabled={cancelling} onClick={() => void stop()}>
            {common("broll.cancelAnalysis")}
          </Button>
        )}
      </div>
    </div>
  );
}
