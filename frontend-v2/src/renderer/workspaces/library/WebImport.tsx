import type {
  WebAssetProbe,
  MediaAssetDetail,
} from "@canon/renderer/lib/types";
import { useState } from "react";
import { useI18n } from "../../i18n";
import { errorMessage } from "../../lib/format";
import { Banner } from "../../ui/Banner";
import { Button } from "../../ui/Button";
import { Field } from "../../ui/Field";
import { Modal } from "../../ui/Modal";

export function WebImport({
  onClose,
  onImport,
}: {
  onClose: () => void;
  onImport: (asset: MediaAssetDetail) => void;
}) {
  const { common } = useI18n();
  const [url, setUrl] = useState("");
  const [probe, setProbe] = useState<WebAssetProbe | null>(null);
  const [fields, setFields] = useState({
    description: "",
    creator: "",
    licenseText: "",
    window: "0",
  });
  const [rightsConfirmed, setRights] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const long = (probe?.durationSec ?? 0) > 1200;
  const windowStartSec = Number(fields.window);
  const validWindow =
    !long ||
    (Number.isFinite(windowStartSec) &&
      windowStartSec >= 0 &&
      windowStartSec < (probe?.durationSec ?? 0));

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

  return (
    <Modal
      title={common("media.addWeb")}
      onClose={() => {
        if (!busy) onClose();
      }}
    >
      <Field label={common("media.sourceUrl")} hint={common("media.webHelp")}>
        {(props) => (
          <input
            {...props}
            type="url"
            value={url}
            className="input"
            disabled={busy}
            onChange={(event) => {
              setProbe(null);
              setUrl(event.target.value);
            }}
          />
        )}
      </Field>
      <div className="row">
        <Button
          disabled={busy || !url.trim()}
          onClick={() =>
            void act(async () => {
              const result = await window.subtitler.probeWebAsset(url.trim());
              setFields({
                description: result.title,
                creator: result.creator,
                licenseText: result.licenseText,
                window: "0",
              });
              setRights(false);
              setProbe(result);
            })
          }
        >
          {common("media.inspectSource")}
        </Button>
      </div>
      {probe && (
        <>
          <h3>{probe.title}</h3>
          {(
            [
              ["description", "media.finalDescription"],
              ["creator", "media.creator"],
              ["licenseText", "media.licenseNote"],
            ] as const
          ).map(([name, label]) => (
            <Field key={name} label={common(label)}>
              {(props) => (
                <input
                  {...props}
                  className="input"
                  disabled={busy}
                  value={fields[name]}
                  onChange={(event) =>
                    setFields({ ...fields, [name]: event.target.value })
                  }
                />
              )}
            </Field>
          ))}
          {long && (
            <Field
              label={common("media.windowStart")}
              hint={common("media.webDownloadHelp")}
            >
              {(props) => (
                <input
                  {...props}
                  className="input"
                  type="number"
                  min={0}
                  step="any"
                  disabled={busy}
                  value={fields.window}
                  onChange={(event) =>
                    setFields({ ...fields, window: event.target.value })
                  }
                />
              )}
            </Field>
          )}
          <label className="row">
            <input
              type="checkbox"
              checked={rightsConfirmed}
              disabled={busy}
              onChange={(event) => setRights(event.target.checked)}
            />
            {common("media.rightsConfirm")}
          </label>
          <div className="row">
            <Button
              variant="primary"
              disabled={
                busy ||
                !rightsConfirmed ||
                !fields.description.trim() ||
                !validWindow
              }
              onClick={() =>
                void act(async () => {
                  const asset = await window.subtitler.acquireWebAsset({
                    sourceUrl: probe.sourceUrl,
                    description: fields.description.trim(),
                    creator: fields.creator.trim(),
                    licenseText: fields.licenseText.trim(),
                    rightsConfirmed,
                    ...(long ? { windowStartSec } : {}),
                  });
                  onImport(asset);
                })
              }
            >
              {common("media.approveDownload")}
            </Button>
          </div>
        </>
      )}
      {busy && <p role="status">{common("common.checking")}</p>}
      {error && <Banner tone="danger" title={error} />}
    </Modal>
  );
}
