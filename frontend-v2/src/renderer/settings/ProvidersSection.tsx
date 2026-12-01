import { Copy, FolderOpen, RefreshCw, ShieldCheck } from "lucide-react";
import type { FfmpegStatus } from "@canon/renderer/lib/types";
import { useEffect, useState } from "react";
import { useI18n } from "../i18n";
import { errorMessage } from "../lib/format";
import { isAbsolutePath } from "../lib/paths";
import {
  providerView,
  summarizeReadiness,
  type ProviderKey,
} from "../lib/readiness";
import { useStore } from "../state/createStore";
import { readinessStore, recheckReadiness } from "../state/readinessStore";
import { isRunBusy, runStore } from "../state/runStore";
import {
  refreshEnv,
  saveSettings,
  settingsStore,
} from "../state/settingsStore";
import { copyText, invoke, openPath } from "../ui/actions";
import { Banner } from "../ui/Banner";
import { Button } from "../ui/Button";
import { Card } from "../ui/Card";
import { Field } from "../ui/Field";
import { PathField } from "../ui/PathField";
import { Pill } from "../ui/Pill";

export function ReadinessSummary() {
  const { t, common, statusLabel } = useI18n();
  const { status, result, error } = useStore(readinessStore, (state) => state);
  const checking = status === "checking";
  const { blocking } = summarizeReadiness(result);

  return (
    <Banner
      title={
        checking
          ? common("common.checking")
          : t(status === "ready" ? "providersReady" : "providersBlocked")
      }
      tone={checking ? "info" : status === "ready" ? "ok" : "warn"}
      actions={
        <Button
          small
          onClick={() => void recheckReadiness()}
          disabled={checking}
        >
          <RefreshCw
            className={checking ? "spin" : undefined}
            size={14}
            aria-hidden="true"
          />
          {t("recheck")}
        </Button>
      }
    >
      {error && <p className="small">{error}</p>}
      {status === "attention" && blocking.length > 0 && (
        <p className="small">
          {blocking
            .map(
              ({ key, status: providerStatus }) =>
                `${statusLabel(key)} · ${statusLabel(providerStatus)}`,
            )
            .join(" / ")}
        </p>
      )}
      {status === "attention" &&
        blocking
          .filter(
            ({ key }) => key === "configuration" || key === "transcription",
          )
          .map(
            ({ key, remediation }) =>
              remediation && (
                <p className="small muted" key={key}>
                  {remediation}
                </p>
              ),
          )}
    </Banner>
  );
}

function ProviderStatus({ provider }: { provider: ProviderKey }) {
  const { common, t, statusLabel } = useI18n();
  const { status, result } = useStore(readinessStore, (state) => state);
  const view = providerView(result, provider);
  if (status === "checking") return <Pill>{common("common.checking")}</Pill>;
  return (
    <Pill tone={status === "error" ? "neutral" : view?.tone}>
      {view && status !== "error"
        ? statusLabel(view.status)
        : t("pendingCheck")}
    </Pill>
  );
}

function ProviderDetail({ provider }: { provider: ProviderKey }) {
  const view = useStore(readinessStore, (state) =>
    state.status === "error" ? null : state.result,
  );
  const detail = providerView(view, provider);
  if (!detail) return null;
  return (
    <div className="small muted stack">
      {detail.detail && <p>{detail.detail}</p>}
      {detail.remediation && <p>{detail.remediation}</p>}
    </div>
  );
}

export function CodexCard() {
  const { t, common } = useI18n();
  const savedHome = useStore(
    settingsStore,
    (state) => state.settings?.codexHome ?? "",
  );
  const activeHome = useStore(
    readinessStore,
    (state) => state.result?.codex_home ?? "",
  );
  const [draft, setDraft] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const input = draft ?? savedHome;
  const home = savedHome.trim() || activeHome;
  const choice = input.trim();
  const invalid = Boolean(choice && !isAbsolutePath(choice));
  const commandHome = home
    ? "'" + home.replaceAll("'", "''") + "'"
    : "(Join-Path $HOME '.codex-subutl')";
  const command = "$env:CODEX_HOME = " + commandHome + "\ncodex login";

  async function saveHome(path: string) {
    setSaving(true);
    try {
      await saveSettings({ codexHome: path });
      setDraft(null);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card
      title={t("codexTitle")}
      actions={<ProviderStatus provider="codex_cli" />}
    >
      <div>
        <Pill className="no-billing" tone="info">
          <ShieldCheck size={14} aria-hidden="true" />
          {t("billing")}
        </Pill>
      </div>
      <ProviderDetail provider="codex_cli" />
      <p className="small muted">{t("codexHelp")}</p>
      <div className="command-line">
        <code style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
          {command}
        </code>
        <Button small onClick={() => void copyText(command, t("copied"))}>
          <Copy size={14} aria-hidden="true" />
          {common("common.copy")}
        </Button>
      </div>
      <form
        className="stack"
        onSubmit={(event) => {
          event.preventDefault();
          if (!invalid && !saving && choice !== savedHome)
            void invoke(() => saveHome(choice));
        }}
      >
        <Field
          label={t("codexHome")}
          hint={t("codexHomeHint")}
          error={invalid ? t("absolutePath") : undefined}
        >
          {(props) => (
            <PathField
              {...props}
              placeholder={activeHome}
              value={input}
              onChange={(event) => setDraft(event.target.value)}
              disabled={saving}
              onBrowse={() =>
                void invoke(async () => {
                  const path = await window.subtitler.chooseDirectory();
                  if (path) setDraft(path);
                })
              }
            />
          )}
        </Field>
        <div className="row">
          <Button
            small
            type="submit"
            disabled={invalid || saving || choice === savedHome}
          >
            {common("common.save")}
          </Button>
          {activeHome && (
            <span className="small muted truncate" title={activeHome}>
              {t("codexEffectiveHome")} · {activeHome}
            </span>
          )}
        </div>
      </form>
    </Card>
  );
}

export function ApiProviders() {
  const { t } = useI18n();
  const envFile = useStore(
    settingsStore,
    (state) => state.settings?.envFile ?? "",
  );
  const envExists = useStore(settingsStore, (state) => state.env?.exists);
  const checking = useStore(
    readinessStore,
    (state) => state.status === "checking",
  );
  return (
    <>
      <div className="form-grid">
        <Card title={t("qwen")} actions={<ProviderStatus provider="qwen" />}>
          <p className="small muted">{t("qwenHelp")}</p>
          <ProviderDetail provider="qwen" />
        </Card>
        <Card
          title={t("perplexity")}
          actions={<ProviderStatus provider="perplexity" />}
        >
          <p className="small muted">{t("perplexityHelp")}</p>
          <ProviderDetail provider="perplexity" />
        </Card>
      </div>
      <Card title={t("providerEnv")}>
        <Field label={t("envPath")} hint={t("envHelp")}>
          {(props) => (
            <PathField
              {...props}
              value={envFile}
              readOnly
              onBrowse={() =>
                void invoke(async () => {
                  const path = await window.subtitler.chooseFile();
                  if (path) await saveSettings({ envFile: path });
                })
              }
            />
          )}
        </Field>
        <div className="row">
          <Button
            small
            disabled={!envFile || envExists === false}
            onClick={() => void openPath(envFile)}
          >
            <FolderOpen size={14} aria-hidden="true" />
            {t("openFile")}
          </Button>
          <Button
            small
            disabled={checking}
            onClick={() => {
              void refreshEnv();
              void recheckReadiness();
            }}
          >
            {t("recheck")}
          </Button>
        </div>
      </Card>
    </>
  );
}

let pendingFfmpegDownload: Promise<FfmpegStatus> | undefined;

function installManagedFfmpeg() {
  pendingFfmpegDownload ??= window.subtitler
    .downloadManagedFfmpeg()
    .finally(() => {
      pendingFfmpegDownload = undefined;
      void recheckReadiness();
    });
  return pendingFfmpegDownload;
}

export function FfmpegCard() {
  const { t, common } = useI18n();
  const checkedAt = useStore(readinessStore, (state) => state.checkedAt);
  const busy = useStore(runStore, isRunBusy);
  const [ffmpeg, setFfmpeg] = useState<FfmpegStatus | null>(null);
  const [error, setError] = useState("");
  const [installing, setInstalling] = useState(false);

  useEffect(() => {
    let active = true;
    void window.subtitler
      .getRuntimeSetupStatus()
      .then((status) => {
        if (active) {
          setFfmpeg(status.ffmpeg);
          setError("");
        }
      })
      .catch((failure) => {
        if (active) setError(errorMessage(failure));
      });
    return () => {
      active = false;
    };
  }, [checkedAt]);

  async function install() {
    setInstalling(true);
    setError("");
    try {
      setFfmpeg(await installManagedFfmpeg());
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setInstalling(false);
    }
  }

  return (
    <Card title={t("ffmpeg")} actions={<ProviderStatus provider="ffmpeg" />}>
      <p className="small muted">{t("ffmpegHelp")}</p>
      {ffmpeg?.ready && (
        <div className="provider-row">
          <div className="stack">
            <strong>
              {t(ffmpeg.source === "managed" ? "managed" : "systemPath")}
            </strong>
            <p className="small muted">{ffmpeg.version}</p>
          </div>
        </div>
      )}
      <ProviderDetail provider="ffmpeg" />
      {error && (
        <p className="field-error" role="alert">
          {error}
        </p>
      )}
      {ffmpeg && !ffmpeg.ready && (
        <div>
          <Button
            small
            disabled={installing || busy}
            onClick={() => void install()}
          >
            {common(
              installing
                ? "settings.runtime.downloading"
                : "settings.runtime.downloadFfmpeg",
            )}
          </Button>
        </div>
      )}
    </Card>
  );
}

export function ProvidersSection() {
  return (
    <>
      <ReadinessSummary />
      <CodexCard />
      <ApiProviders />
      <FfmpegCard />
    </>
  );
}
