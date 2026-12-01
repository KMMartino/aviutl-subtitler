import type {
  MediaAssetDetail,
  MediaAssetListRequest,
  MediaAssetListResult,
  MediaLibraryRoot,
} from "@canon/renderer/lib/types";
import { Film, Image } from "lucide-react";
import { useEffect, useState } from "react";
import { useI18n } from "../../i18n";
import { errorMessage } from "../../lib/format";
import { Banner } from "../../ui/Banner";
import { Button } from "../../ui/Button";
import { Card } from "../../ui/Card";
import { Field } from "../../ui/Field";
import { Modal } from "../../ui/Modal";
import { bulkPlan, LibraryAnalysis } from "./LibraryAnalysis";
import { LibraryAsset } from "./LibraryAsset";
import { LibraryLocations } from "./LibraryLocations";
import { WebImport } from "./WebImport";

const PAGE_SIZE = 24;
type Filters = Pick<
  MediaAssetListRequest,
  | "query"
  | "rootId"
  | "relativeDirectory"
  | "mediaKind"
  | "availability"
  | "analysisStatus"
>;

export function LibraryWorkspace() {
  const { common, t } = useI18n();
  const [roots, setRoots] = useState<MediaLibraryRoot[]>([]);
  const [filters, setFilters] = useState<Filters>({});
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<MediaAssetListResult>({
    assets: [],
    total: 0,
  });
  const [thumbnails, setThumbnails] = useState<Record<string, string>>({});
  const [version, setVersion] = useState(0);
  const [loading, setLoading] = useState(true);
  const [pending, setPending] = useState(false);
  const [analyzing, setAnalyzing] = useState(false);
  const [error, setError] = useState("");
  const [dialog, setDialog] = useState<"locations" | "web" | null>(null);
  const [asset, setAsset] = useState<MediaAssetDetail | null>(null);
  const [plan, setPlan] = useState<Awaited<ReturnType<typeof bulkPlan>> | null>(
    null,
  );
  const api = window.subtitler;

  function patch(patch: Filters) {
    setFilters((current) => ({ ...current, ...patch }));
    setOffset(0);
  }

  function reloadAssets() {
    setVersion((value) => value + 1);
  }
  async function reloadRoots() {
    const roots = await api.listMediaLibraryRoots();
    setRoots(roots);
    setFilters((current) =>
      current.rootId && !roots.some(({ id }) => id === current.rootId)
        ? { ...current, rootId: undefined, relativeDirectory: undefined }
        : current,
    );
    reloadAssets();
  }

  useEffect(() => {
    let active = true;
    void api
      .listMediaLibraryRoots()
      .then((roots) => {
        if (active) setRoots(roots);
      })
      .catch((reason) => {
        if (active) setError(errorMessage(reason));
      });
    return () => {
      active = false;
    };
  }, [api]);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setThumbnails({});
    void api
      .listMediaAssets({ ...filters, offset, limit: PAGE_SIZE })
      .then(async (result) => {
        if (!active) return;
        if (offset && offset >= result.total) {
          setOffset(
            Math.max(0, Math.floor((result.total - 1) / PAGE_SIZE) * PAGE_SIZE),
          );
          return;
        }
        setPage(result);
        setLoading(false);
        if (result.assets.length) {
          const images = await api.getMediaAssetThumbnails(
            result.assets.map(({ id }) => id),
          );
          if (active) setThumbnails(images);
        }
      })
      .catch((reason) => {
        if (active) {
          setLoading(false);
          setError(errorMessage(reason));
        }
      });
    return () => {
      active = false;
    };
  }, [api, filters, offset, version]);

  async function act(action: () => Promise<void>) {
    setPending(true);
    setError("");
    try {
      await action();
    } catch (reason) {
      setError(errorMessage(reason));
    } finally {
      setPending(false);
    }
  }

  return (
    <div className="workspace-inner workspace-wide">
      <header className="workspace-head">
        <h1>{t("library")}</h1>
      </header>
      <div className="settings-nav">
        <Card
          title={common("media.catalog")}
          actions={
            <div className="row">
              <Button disabled={pending} onClick={() => setDialog("locations")}>
                {common("media.locations")}
              </Button>
              <Button disabled={pending} onClick={() => setDialog("web")}>
                {common("media.addWeb")}
              </Button>
              <Button
                disabled={pending}
                onClick={() =>
                  void act(async () =>
                    setPlan(await bulkPlan(filters.mediaKind ?? "")),
                  )
                }
              >
                {common("media.analyzeUnanalyzed")}
              </Button>
            </div>
          }
        >
          <form
            className="path-field"
            onSubmit={(event) => {
              event.preventDefault();
              patch({ query: query.trim() || undefined });
            }}
          >
            <input
              className="input"
              type="search"
              aria-label={common("media.searchAria")}
              placeholder={common("media.searchPlaceholder")}
              value={query}
              onChange={(event) => {
                setQuery(event.target.value);
                if (!event.target.value) patch({ query: undefined });
              }}
            />
            <Button type="submit">{common("media.searchAria")}</Button>
          </form>
          <div className="row">
            <Field label={common("media.kindAria")}>
              {(props) => (
                <select
                  {...props}
                  className="input"
                  value={filters.mediaKind ?? ""}
                  onChange={(event) =>
                    patch({
                      mediaKind: (event.target.value ||
                        undefined) as Filters["mediaKind"],
                    })
                  }
                >
                  <option value="">{common("media.all")}</option>
                  <option value="video">{common("media.videos")}</option>
                  <option value="image">{common("media.images")}</option>
                </select>
              )}
            </Field>
            <Field label={common("media.availabilityAria")}>
              {(props) => (
                <select
                  {...props}
                  className="input"
                  value={filters.availability ?? ""}
                  onChange={(event) =>
                    patch({
                      availability: (event.target.value ||
                        undefined) as Filters["availability"],
                    })
                  }
                >
                  <option value="">{common("media.anyAvailability")}</option>
                  <option value="active">{common("media.available")}</option>
                  <option value="missing">{common("media.missing")}</option>
                  <option value="incompatible">
                    {common("media.incompatible")}
                  </option>
                </select>
              )}
            </Field>
            <Field label={common("media.analysisFilter")}>
              {(props) => (
                <select
                  {...props}
                  className="input"
                  value={filters.analysisStatus ?? ""}
                  onChange={(event) =>
                    patch({
                      analysisStatus: (event.target.value ||
                        undefined) as Filters["analysisStatus"],
                    })
                  }
                >
                  <option value="">{common("media.all")}</option>
                  <option value="analyzed">{common("media.analyzed")}</option>
                  <option value="unanalyzed">
                    {common("media.unanalyzed")}
                  </option>
                </select>
              )}
            </Field>
            <Field label={common("media.locations")}>
              {(props) => (
                <select
                  {...props}
                  className="input"
                  value={filters.rootId ?? ""}
                  onChange={(event) =>
                    patch({
                      rootId: event.target.value || undefined,
                      relativeDirectory: undefined,
                    })
                  }
                >
                  <option value="">{common("media.all")}</option>
                  {roots.map((root) => (
                    <option key={root.id} value={root.id}>
                      {root.canonicalPath}
                    </option>
                  ))}
                </select>
              )}
            </Field>
          </div>
          {filters.relativeDirectory !== undefined && (
            <div className="row">
              <span>
                {common("media.filesIn", {
                  name: filters.relativeDirectory || common("media.folder"),
                })}
              </span>
              <Button
                small
                onClick={() => patch({ relativeDirectory: undefined })}
              >
                {common("media.clearFilter")}
              </Button>
            </div>
          )}
        </Card>
      </div>
      {error && (
        <Banner
          tone="danger"
          title={error}
          actions={
            <Button onClick={() => void act(reloadRoots)}>{t("retry")}</Button>
          }
        />
      )}
      {(loading || pending) && <p role="status">{common("common.checking")}</p>}
      {!loading && !page.assets.length && (
        <p className="muted">{common("media.noMatches")}</p>
      )}
      {!!page.assets.length && (
        <>
          <div className="form-grid">
            {page.assets.map((item) => {
              const Icon = item.mediaKind === "video" ? Film : Image;
              return (
                <Card
                  key={item.id}
                  title={
                    <span className="truncate" title={item.title}>
                      {item.title}
                    </span>
                  }
                  icon={<Icon size={16} aria-hidden="true" />}
                >
                  {thumbnails[item.id] && (
                    <div>
                      <img src={thumbnails[item.id]} width="160" alt="" />
                    </div>
                  )}
                  <p className="small muted truncate" title={item.relativePath}>
                    {item.relativePath}
                  </p>
                  {item.effectiveDescription && (
                    <p className="truncate" title={item.effectiveDescription}>
                      {item.effectiveDescription}
                    </p>
                  )}
                  <div className="row-between">
                    <span className="small muted">
                      {common(`media.state.${item.analysisState}`)}
                    </span>
                    <Button
                      small
                      disabled={pending || loading}
                      onClick={() =>
                        void act(async () =>
                          setAsset(await api.getMediaAsset(item.id)),
                        )
                      }
                    >
                      {common("media.assetDetails")}
                    </Button>
                  </div>
                </Card>
              );
            })}
          </div>
          <div className="row">
            <Button
              disabled={loading || offset === 0}
              onClick={() => setOffset(offset - PAGE_SIZE)}
            >
              {common("common.previous")}
            </Button>
            <span>
              {common("media.page", {
                start: offset + 1,
                end: offset + page.assets.length,
                total: page.total,
              })}
            </span>
            <Button
              disabled={loading || offset + PAGE_SIZE >= page.total}
              onClick={() => setOffset(offset + PAGE_SIZE)}
            >
              {common("common.next")}
            </Button>
          </div>
        </>
      )}
      {dialog === "locations" && (
        <LibraryLocations
          roots={roots}
          onChange={reloadRoots}
          onClose={() => setDialog(null)}
          onFilter={(rootId, relativeDirectory) =>
            patch({ rootId, relativeDirectory })
          }
        />
      )}
      {dialog === "web" && (
        <WebImport
          onClose={() => setDialog(null)}
          onImport={(asset) => {
            setDialog(null);
            setAsset(asset);
            void act(reloadRoots);
          }}
        />
      )}
      {asset && (
        <LibraryAsset
          key={asset.id}
          asset={asset}
          thumbnail={thumbnails[asset.id]}
          onChange={(asset) => {
            setAsset(asset);
            reloadAssets();
          }}
          onClose={() => setAsset(null)}
        />
      )}
      {plan && (
        <Modal
          title={common("media.bulkAnalyzeTitle", {
            count: plan.ids.length,
            suffix: plan.ids.length === 1 ? "" : "s",
          })}
          onClose={() => {
            if (!analyzing) setPlan(null);
          }}
        >
          <LibraryAnalysis
            plan={plan}
            onAsset={reloadAssets}
            onBusy={setAnalyzing}
          />
          <p className="small muted">{t("bulkKindScope")}</p>
        </Modal>
      )}
    </div>
  );
}
