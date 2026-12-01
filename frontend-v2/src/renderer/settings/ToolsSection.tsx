import type { RuntimeSetupStatus } from "@canon/renderer/lib/types";
import { useEffect, useState } from "react";
import { useI18n } from "../i18n";
import { errorMessage } from "../lib/format";
import { useStore } from "../state/createStore";
import { recheckReadiness } from "../state/readinessStore";
import { isRunBusy, runStore } from "../state/runStore";
import { saveSettings, settingsStore } from "../state/settingsStore";
import { Banner } from "../ui/Banner";
import { Button } from "../ui/Button";
import { Card } from "../ui/Card";
import { Pill } from "../ui/Pill";

export function ToolsSection() {
  const { common, t } = useI18n();
  const [status, setStatus] = useState<RuntimeSetupStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const settings = useStore(settingsStore, (state) => state.settings)!;
  const runBusy = useStore(runStore, isRunBusy);
  const locked = busy || runBusy;
  const api = window.subtitler;
  const refresh = async () => setStatus(await api.getRuntimeSetupStatus());
  useEffect(() => {
    void act(refresh);
  }, []);
  async function act(action: () => Promise<unknown>) {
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
  function change(action: () => Promise<unknown>, confirmation?: string) {
    if (confirmation && !window.confirm(confirmation)) return;
    void act(async () => {
      await action();
      await refresh();
      void recheckReadiness();
    });
  }
  async function syncAlignment(action: () => Promise<unknown>) {
    await action();
    const next = await api.getAppState();
    settingsStore.set(({ settings }) => ({
      settings: settings && {
        ...settings,
        alignmentModel: next.settings.alignmentModel,
        alignmentOfflineModelCache: next.settings.alignmentOfflineModelCache,
      },
      configs: next.configs,
    }));
  }
  const python = status?.python;
  const ffmpeg = status?.ffmpeg;
  const ytDlp = status?.ytDlp;
  const alignment = status?.alignment;

  return (
    <>
      <div className="row">
        <Button disabled={busy} onClick={() => void act(refresh)}>
          {common("settings.runtime.refresh")}
        </Button>
        {busy && <span role="status">{common("common.checking")}</span>}
      </div>
      {error && <Banner tone="danger" title={error} />}
      <Card
        title={common("settings.runtime.python")}
        actions={
          python && (
            <Pill
              tone={
                python.ready && python.requirementsInstalled ? "ok" : "warn"
              }
            >
              {common(
                !python.ready
                  ? "settings.runtime.pythonRequired"
                  : python.requirementsInstalled
                    ? "common.ready"
                    : "settings.runtime.depsMissing",
              )}
            </Pill>
          )
        }
      >
        {python?.resolvedPath && (
          <p className="mono small">
            {python.resolvedPath} · {python.version}
          </p>
        )}
        {python?.error && <p className="small muted">{python.error}</p>}
        <div className="row">
          <Button
            disabled={locked}
            onClick={() =>
              change(async () => {
                const pythonPath = await api.chooseExecutable();
                if (!pythonPath) return;
                if (!(await api.pythonReady(pythonPath)))
                  throw new Error(t("pythonNotReady"));
                await saveSettings({ pythonPath });
              })
            }
          >
            {common("settings.runtime.choosePython")}
          </Button>
          <Button
            disabled={locked || !settings.pythonPath}
            onClick={() => change(() => saveSettings({ pythonPath: "" }))}
          >
            {common("settings.runtime.useAuto")}
          </Button>
          <Button
            disabled={locked || Boolean(python?.managedInstalled)}
            onClick={() => change(api.createManagedPythonEnv)}
          >
            {common("settings.runtime.createVenv")}
          </Button>
          <Button
            disabled={locked || !python?.managedInstalled}
            onClick={() => change(api.installPythonRequirements)}
          >
            {common("settings.runtime.installRequirements")}
          </Button>
          <Button
            variant="danger"
            disabled={locked || !python?.managedInstalled}
            onClick={() =>
              change(
                api.deleteManagedPythonEnv,
                common("notice.deletePythonConfirm"),
              )
            }
          >
            {common("settings.runtime.deleteVenv")}
          </Button>
        </div>
      </Card>
      <Card
        title="FFmpeg"
        actions={
          ffmpeg && (
            <Pill tone={ffmpeg.ready ? "ok" : "warn"}>
              {ffmpeg.ready
                ? ffmpeg.version || common("common.ready")
                : common("settings.runtime.missing")}
            </Pill>
          )
        }
      >
        {ffmpeg?.ffmpegPath && (
          <p className="mono small">{ffmpeg.ffmpegPath}</p>
        )}
        {ffmpeg?.error && <p className="small muted">{ffmpeg.error}</p>}
        <div className="row">
          <Button
            disabled={locked}
            onClick={() => change(api.downloadManagedFfmpeg)}
          >
            {common("settings.runtime.downloadFfmpeg")}
          </Button>
          <Button
            variant="danger"
            disabled={locked || !ffmpeg?.managedInstalled}
            onClick={() =>
              change(
                api.deleteManagedFfmpeg,
                common("notice.deleteFfmpegConfirm"),
              )
            }
          >
            {common("settings.runtime.deleteFfmpeg")}
          </Button>
        </div>
      </Card>
      <Card
        title={common("settings.runtime.webMedia")}
        actions={
          ytDlp && (
            <Pill tone={ytDlp.ready ? "ok" : "warn"}>
              {ytDlp.ready
                ? ytDlp.version || common("common.ready")
                : common("settings.runtime.missing")}
            </Pill>
          )
        }
      >
        {ytDlp?.executablePath && (
          <p className="mono small">{ytDlp.executablePath}</p>
        )}
        {ytDlp?.error && <p className="small muted">{ytDlp.error}</p>}
        <div className="row">
          <Button
            disabled={locked}
            onClick={() => change(api.installOrUpdateYtDlp)}
          >
            {common(
              ytDlp?.managedInstalled
                ? "settings.runtime.updateNightly"
                : "settings.runtime.installYtdlp",
            )}
          </Button>
          <Button
            variant="danger"
            disabled={locked || !ytDlp?.managedInstalled}
            onClick={() =>
              change(
                api.deleteManagedYtDlp,
                common("notice.deleteYtdlpConfirm"),
              )
            }
          >
            {common("settings.runtime.deleteYtdlp")}
          </Button>
        </div>
      </Card>
      <Card
        title={common("settings.runtime.alignment")}
        actions={
          alignment && (
            <Pill tone={alignment.verified ? "ok" : "warn"}>
              {common(
                alignment.installed
                  ? "settings.runtime.downloaded"
                  : "settings.runtime.missing",
              )}
            </Pill>
          )
        }
      >
        {alignment?.modelPath && (
          <p className="mono small">{alignment.modelPath}</p>
        )}
        {alignment?.error && <p className="small muted">{alignment.error}</p>}
        <div className="row">
          <Button
            disabled={locked || !python?.ready}
            onClick={() =>
              change(() => syncAlignment(api.downloadAlignmentModel))
            }
          >
            {common("settings.runtime.downloadAlignment")}
          </Button>
          <Button
            variant="danger"
            disabled={locked || !alignment?.installed}
            onClick={() =>
              change(
                () => syncAlignment(api.deleteAlignmentModel),
                common("notice.deleteAlignmentConfirm"),
              )
            }
          >
            {common("settings.runtime.deleteModel")}
          </Button>
        </div>
      </Card>
    </>
  );
}
