import type {
  MediaLibraryDirectory,
  MediaLibraryRoot,
} from "@canon/renderer/lib/types";
import { useEffect, useState } from "react";
import { useI18n } from "../../i18n";
import { errorMessage } from "../../lib/format";
import { Banner } from "../../ui/Banner";
import { Button } from "../../ui/Button";
import { Field } from "../../ui/Field";
import { Modal } from "../../ui/Modal";

export function LibraryLocations({
  roots,
  onChange,
  onFilter,
  onClose,
}: {
  roots: MediaLibraryRoot[];
  onChange: () => Promise<void>;
  onFilter: (rootId: string, directory: string) => void;
  onClose: () => void;
}) {
  const { common, t } = useI18n();
  const [rootId, setRootId] = useState(roots[0]?.id ?? "");
  const [directories, setDirectories] = useState<MediaLibraryDirectory[]>([]);
  const [showHidden, setShowHidden] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const root = roots.find(({ id }) => id === rootId);
  useEffect(() => {
    let active = true;
    setDirectories([]);
    if (rootId)
      void window.subtitler
        .listMediaLibraryDirectories(rootId)
        .then((items) => {
          if (active) setDirectories(items);
        })
        .catch((reason) => {
          if (active) setError(errorMessage(reason));
        });
    return () => {
      active = false;
    };
  }, [rootId]);

  async function mutate(action: () => Promise<void>, refreshId = rootId) {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await action();
      await onChange();
      if (refreshId)
        setDirectories(
          await window.subtitler.listMediaLibraryDirectories(refreshId),
        );
    } catch (reason) {
      setError(errorMessage(reason));
    } finally {
      setBusy(false);
    }
  }
  const api = window.subtitler;

  function remove(directory: MediaLibraryDirectory, deleteFiles: boolean) {
    const explanation = common(
      deleteFiles ? "media.deleteWarning" : "media.untrackHelp",
    );
    if (
      !window.confirm(
        `${directory.relativePath || root?.canonicalPath}\n\n${explanation}`,
      )
    )
      return;
    void mutate(async () => {
      const result = await api.removeMediaLibraryDirectoryAssets(
        directory.rootId,
        directory.relativePath,
        deleteFiles,
      );
      setMessage(
        deleteFiles
          ? common("media.untrackedDeleted", {
              records: result.removedAssets,
              files: result.deletedFiles,
              failures: "",
            })
          : common("media.untracked", { records: result.removedAssets }),
      );
      if (result.errors.length) setError(result.errors.join("\n"));
    });
  }

  return (
    <Modal
      title={common("media.locations")}
      onClose={() => {
        if (!busy) onClose();
      }}
    >
      <div className="row">
        <Button
          disabled={busy}
          onClick={() =>
            void mutate(async () => {
              const path = await api.chooseDirectory();
              if (path) setRootId((await api.addMediaLibraryRoot(path)).id);
            }, "")
          }
        >
          {t("addLocation")}
        </Button>
      </div>
      {!!roots.length && (
        <Field label={common("media.folder")}>
          {(props) => (
            <select
              {...props}
              className="input"
              value={rootId}
              disabled={busy}
              onChange={(event) => {
                setRootId(event.target.value);
                setMessage("");
                setError("");
              }}
            >
              {!root && <option value="">{common("media.all")}</option>}
              {roots.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.canonicalPath}
                </option>
              ))}
            </select>
          )}
        </Field>
      )}
      {root && (
        <>
          <div className="row">
            <label className="row">
              <input
                type="checkbox"
                checked={root.enabled}
                disabled={busy}
                onChange={(event) => {
                  const enabled = event.target.checked;
                  void mutate(async () => {
                    await api.setMediaLibraryRootEnabled(root.id, enabled);
                  });
                }}
              />
              {t("rootEnabled")}
            </label>
            <Button
              disabled={busy}
              onClick={() =>
                void mutate(async () => {
                  const scan = await api.scanMediaLibraryRoot(root.id);
                  setMessage(
                    common("media.indexed", {
                      indexed: scan.indexed,
                      discovered: scan.discovered,
                      missing: scan.missing
                        ? common("media.missingSuffix", { count: scan.missing })
                        : "",
                    }),
                  );
                  if (scan.errors.length) setError(scan.errors.join("\n"));
                })
              }
            >
              {common("media.rescanTracked")}
            </Button>
            {root.kind === "referenced" && (
              <Button
                variant="danger"
                disabled={busy}
                onClick={() => {
                  if (
                    !window.confirm(
                      `${common("media.removeLocationQuestion")}\n${root.canonicalPath}\n${common("media.folderNotDeleted")}`,
                    )
                  )
                    return;
                  void mutate(async () => {
                    await api.removeMediaLibraryRoot(root.id);
                    setRootId("");
                    setDirectories([]);
                  }, "");
                }}
              >
                {common("media.removeLocationAction")}
              </Button>
            )}
          </div>
          <label className="row">
            <input
              type="checkbox"
              checked={showHidden}
              onChange={(event) => setShowHidden(event.target.checked)}
            />
            {common("media.showHidden", { count: "" })}
          </label>
          {directories
            .filter((directory) => showHidden || !directory.hidden)
            .map((directory) => {
              const relative = directory.relativePath;
              return (
                <details className="past-run" key={relative}>
                  <summary>
                    {relative || root.canonicalPath} ·{" "}
                    {directory.trackedFileCount}/{directory.directFileCount}
                  </summary>
                  <div className="stack">
                    <label className="row">
                      <input
                        type="checkbox"
                        checked={directory.included}
                        disabled={busy || directory.managed}
                        onChange={(event) => {
                          const included = event.target.checked;
                          void mutate(() =>
                            api.setMediaLibraryDirectoryIncluded(
                              root.id,
                              relative,
                              included,
                            ),
                          );
                        }}
                      />
                      {common("media.addCatalog")}
                    </label>
                    <label className="row">
                      <input
                        type="checkbox"
                        checked={directory.subtreeEnabled}
                        disabled={busy}
                        onChange={(event) => {
                          const visible = event.target.checked;
                          void mutate(() =>
                            api.setMediaLibraryDirectoryVisible(
                              root.id,
                              relative,
                              "subtree",
                              visible,
                            ),
                          );
                        }}
                      />
                      {t("showSubtree")}
                    </label>
                    <label className="row">
                      <input
                        type="checkbox"
                        checked={directory.directEnabled}
                        disabled={busy}
                        onChange={(event) => {
                          const visible = event.target.checked;
                          void mutate(() =>
                            api.setMediaLibraryDirectoryVisible(
                              root.id,
                              relative,
                              "direct",
                              visible,
                            ),
                          );
                        }}
                      />
                      {t("showDirectFiles")}
                    </label>
                    <div className="row">
                      <Button
                        small
                        disabled={busy}
                        onClick={() => {
                          onFilter(root.id, relative);
                          onClose();
                        }}
                      >
                        {common("media.showOnlyCatalog")}
                      </Button>
                      <Button
                        small
                        disabled={busy || !relative}
                        onClick={() =>
                          void mutate(() =>
                            api.setMediaLibraryDirectoryHidden(
                              root.id,
                              relative,
                              !directory.hidden,
                            ),
                          )
                        }
                      >
                        {common(
                          directory.hidden
                            ? "media.unhideDirectory"
                            : "media.hideDirectory",
                        )}
                      </Button>
                      <Button
                        small
                        variant="danger"
                        disabled={busy || !directory.trackedFileCount}
                        onClick={() => remove(directory, false)}
                      >
                        {common("media.untrackFiles")}
                      </Button>
                      {root.kind === "managed" && (
                        <Button
                          small
                          variant="danger"
                          disabled={busy || !directory.trackedFileCount}
                          onClick={() => remove(directory, true)}
                        >
                          {common("media.deleteFiles")}
                        </Button>
                      )}
                    </div>
                  </div>
                </details>
              );
            })}
        </>
      )}
      {busy && <p role="status">{common("common.checking")}</p>}
      {message && <Banner tone="ok" title={message} />}
      {error && <Banner tone="danger" title={error} />}
    </Modal>
  );
}
