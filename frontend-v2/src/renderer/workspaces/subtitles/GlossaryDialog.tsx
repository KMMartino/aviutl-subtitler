import { useEffect, useState } from "react";
import { useI18n } from "../../i18n";
import { errorMessage } from "../../lib/format";
import { Banner } from "../../ui/Banner";
import { Button } from "../../ui/Button";
import { Field } from "../../ui/Field";
import { Modal } from "../../ui/Modal";

export function GlossaryDialog({ onClose }: { onClose: () => void }) {
  const { common, t } = useI18n();
  const [draft, setDraft] = useState<string | null>(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");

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
  const load = () =>
    act(async () => setDraft(await window.subtitler.readGlossary()));
  useEffect(() => {
    void load();
  }, []);

  return (
    <Modal
      title={common("glossary.title")}
      onClose={() => {
        if (!busy) onClose();
      }}
      footer={
        <>
          <Button
            disabled={busy}
            onClick={() =>
              void act(async () => {
                const imported = await window.subtitler.importGlossary();
                if (imported !== null) setDraft(imported);
              })
            }
          >
            {common("glossary.import")}
          </Button>
          <Button
            variant="primary"
            disabled={busy || draft === null}
            onClick={() =>
              void act(async () => {
                await window.subtitler.saveGlossary(draft ?? "");
                onClose();
              })
            }
          >
            {common("common.save")}
          </Button>
        </>
      }
    >
      {error && (
        <Banner
          title={error}
          tone="danger"
          actions={
            draft === null ? (
              <Button onClick={() => void load()}>{t("retry")}</Button>
            ) : undefined
          }
        />
      )}
      {draft === null ? (
        busy && <p role="status">{common("common.checking")}</p>
      ) : (
        <Field label={common("glossary.title")}>
          {(props) => (
            <textarea
              {...props}
              className="input input-mono"
              rows={12}
              disabled={busy}
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
            />
          )}
        </Field>
      )}
    </Modal>
  );
}
