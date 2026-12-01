import type {
  MediaAssetDetail,
  MediaAnalysisScope,
} from "@canon/renderer/lib/types";
import { useState } from "react";
import { useI18n } from "../../i18n";
import { errorMessage, formatDuration } from "../../lib/format";
import { invoke, openPath } from "../../ui/actions";
import { Banner } from "../../ui/Banner";
import { Button } from "../../ui/Button";
import { Field } from "../../ui/Field";
import { Modal } from "../../ui/Modal";
import { timeSeconds } from "../moments/momentsStore";
import { assetPlan, LibraryAnalysis } from "./LibraryAnalysis";

export function LibraryAsset({
  asset,
  thumbnail,
  onChange,
  onClose,
}: {
  asset: MediaAssetDetail;
  thumbnail?: string;
  onChange: (asset: MediaAssetDetail) => void;
  onClose: () => void;
}) {
  const { common } = useI18n();
  const [description, setDescription] = useState(asset.userDescription);
  const [scopeId, setScopeId] = useState("");
  const [tagDrafts, setTagDrafts] = useState<Record<string, string>>({});
  const [range, setRange] = useState({ start: "", end: "", description: "" });
  const [busy, setBusy] = useState(false);
  const [analyzing, setAnalyzing] = useState(false);
  const [error, setError] = useState("");
  const [analysis, setAnalysis] = useState<{
    plan: Awaited<ReturnType<typeof assetPlan>>;
    scope?: MediaAnalysisScope;
  } | null>(null);
  const locked = busy || analyzing;
  const tagText =
    tagDrafts[scopeId] ??
    (scopeId
      ? (asset.segments.find(({ id }) => id === scopeId)?.tags.join("\n") ?? "")
      : (
          asset.structuredTags
            ?.filter(({ origin }) => origin === "manual")
            .map(({ category, value }) => `${category}:${value}`) ?? asset.tags
        ).join("\n"));
  const tags = tagText
    .split(/\r?\n/)
    .map((tag) => tag.trim())
    .filter(Boolean);
  const startMs = range.start.trim()
    ? Math.round(timeSeconds(range.start) * 1000)
    : 0;
  const endMs = range.end.trim()
    ? Math.round(timeSeconds(range.end) * 1000)
    : (asset.durationMs ?? 0);
  const scope =
    Number.isFinite(startMs) &&
    Number.isFinite(endMs) &&
    endMs > startMs &&
    (asset.durationMs == null || endMs <= asset.durationMs)
      ? { startMs, endMs }
      : undefined;
  const api = window.subtitler;
  async function act(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (reason) {
      setError(errorMessage(reason));
    } finally {
      setBusy(false);
    }
  }
  const setPlan = (scope?: MediaAnalysisScope) =>
    act(async () =>
      setAnalysis({ plan: await assetPlan(asset.id, scope), scope }),
    );
  return (
    <Modal
      title={asset.title}
      onClose={() => {
        if (!locked) onClose();
      }}
    >
      {thumbnail && <img src={thumbnail} width="240" alt="" />}
      <p className="mono small">{asset.canonicalPath}</p>
      <div className="row">
        <Button small onClick={() => void openPath(asset.canonicalPath)}>
          {common("project.openResult")}
        </Button>
        <Button
          small
          onClick={() =>
            void invoke(() => api.showItemInFolder(asset.canonicalPath))
          }
        >
          {common("project.files")}
        </Button>
      </div>
      <Field label={common("media.yourDescription")}>
        {(props) => (
          <textarea
            {...props}
            className="input"
            rows={3}
            disabled={locked}
            value={description}
            onChange={(event) => setDescription(event.target.value)}
          />
        )}
      </Field>
      {asset.aiDescription && (
        <p className="small muted">
          {common("media.aiDescription")} · {asset.aiDescription}
        </p>
      )}
      <div className="row">
        <Button
          disabled={locked || description.trim() === asset.userDescription}
          onClick={() =>
            void act(async () => {
              const updated = await api.updateMediaAssetDescription(
                asset.id,
                description.trim(),
              );
              setDescription(updated.userDescription);
              onChange(updated);
            })
          }
        >
          {common("media.saveDescription")}
        </Button>
      </div>
      <Field label={common("media.tagScope")}>
        {(props) => (
          <select
            {...props}
            className="input"
            disabled={locked}
            value={scopeId}
            onChange={(event) => setScopeId(event.target.value)}
          >
            <option value="">{common("media.wholeFileTags")}</option>
            {asset.segments.map((segment) => (
              <option key={segment.id} value={segment.id}>
                {formatDuration(segment.startMs / 1000)} –{" "}
                {formatDuration(segment.endMs / 1000)} · {segment.description}
              </option>
            ))}
          </select>
        )}
      </Field>
      <Field label={common("media.manualTags")} hint={common("media.tagHelp")}>
        {(props) => (
          <textarea
            {...props}
            className="input"
            rows={3}
            disabled={locked}
            value={tagText}
            onChange={(event) =>
              setTagDrafts({ ...tagDrafts, [scopeId]: event.target.value })
            }
          />
        )}
      </Field>
      <div className="row">
        <Button
          disabled={
            locked || tags.length > 50 || tags.some((tag) => tag.length > 300)
          }
          onClick={() =>
            void act(async () => {
              onChange(
                await api.updateMediaAssetTags(asset.id, scopeId, [
                  ...new Set(tags),
                ]),
              );
            })
          }
        >
          {common("media.saveTags")}
        </Button>
      </div>
      {asset.mediaKind === "video" && (
        <>
          <h3>{common("broll.addRange")}</h3>
          <div className="form-grid">
            {(["start", "end"] as const).map((name) => (
              <Field
                key={name}
                label={common(
                  name === "start"
                    ? "broll.startTimecode"
                    : "broll.endTimecode",
                )}
              >
                {(props) => (
                  <input
                    {...props}
                    className="input input-mono"
                    disabled={locked}
                    value={range[name]}
                    placeholder={
                      name === "start" ? "0:00" : common("broll.videoEnd")
                    }
                    onChange={(event) => {
                      setRange({ ...range, [name]: event.target.value });
                      setAnalysis(null);
                    }}
                  />
                )}
              </Field>
            ))}
          </div>
          <Field label={common("broll.rangeShows")}>
            {(props) => (
              <textarea
                {...props}
                className="input"
                rows={2}
                value={range.description}
                disabled={locked}
                onChange={(event) =>
                  setRange({ ...range, description: event.target.value })
                }
              />
            )}
          </Field>
          <div className="row">
            <Button
              disabled={locked || !scope || !range.description.trim()}
              onClick={() => {
                if (scope)
                  void act(async () => {
                    onChange(
                      await api.addMediaAssetSegment(
                        asset.id,
                        scope,
                        range.description.trim(),
                      ),
                    );
                    setRange({ ...range, description: "" });
                  });
              }}
            >
              {common("broll.saveMyDescription")}
            </Button>
            <Button
              disabled={locked || !scope}
              onClick={() => {
                if (scope) void setPlan(scope);
              }}
            >
              {common("broll.analyzeSelected")}
            </Button>
          </div>
        </>
      )}
      <div className="row">
        <Button disabled={locked} onClick={() => void setPlan()}>
          {common(
            asset.mediaKind === "image"
              ? "media.describeImageAi"
              : "broll.analyzeEntireAi",
            { kind: common("media.video") },
          )}
        </Button>
      </div>
      {analysis && (
        <LibraryAnalysis
          key={
            analysis.scope
              ? `${analysis.scope.startMs}-${analysis.scope.endMs}`
              : "whole"
          }
          {...analysis}
          onBusy={setAnalyzing}
          onAsset={({ asset }) => onChange(asset)}
        />
      )}
      {busy && <p role="status">{common("common.checking")}</p>}
      {error && <Banner tone="danger" title={error} />}
    </Modal>
  );
}
