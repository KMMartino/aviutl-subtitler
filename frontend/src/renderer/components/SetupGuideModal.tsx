import { AlertTriangle, CheckCircle, Cpu, Download, KeyRound, LoaderCircle, Sliders, X } from "lucide-react";
import { useEffect, useState } from "react";
import type { EnvStatus, LocalModelStatus, RuntimeSetupStatus } from "../lib/types";
import { MaskedKeyRow } from "./settings/ApiKeysSection";
import { useI18n } from "../i18n";

type Props = {
  open: boolean;
  runtimeStatus: RuntimeSetupStatus | null;
  runtimeAction: string;
  envFile: string;
  envStatus: EnvStatus;
  localModelStatus: LocalModelStatus | null;
  llamaServerExists: boolean;
  onCreateManagedPython(): void;
  onInstallPythonRequirements(): void;
  onDownloadFfmpeg(): void;
  onDownloadAlignment(): void;
  onEnvStatusUpdated(status: EnvStatus): void;
  onOpenLocalSettings(): void;
  onClose(): void;
};

export default function SetupGuideModal({
  open,
  runtimeStatus,
  runtimeAction,
  envFile,
  envStatus,
  localModelStatus,
  llamaServerExists,
  onCreateManagedPython,
  onInstallPythonRequirements,
  onDownloadFfmpeg,
  onDownloadAlignment,
  onEnvStatusUpdated,
  onOpenLocalSettings,
  onClose,
}: Props) {
  const { t } = useI18n();
  const [step, setStep] = useState<1 | 2>(1);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  const pythonBinReady = Boolean(runtimeStatus?.python.ready);
  const pythonPkgsReady = Boolean(runtimeStatus?.python.requirementsInstalled);
  const pythonReady = pythonBinReady && pythonPkgsReady;
  const ffmpegReady = Boolean(runtimeStatus?.ffmpeg.ready);
  const alignmentReady = Boolean(runtimeStatus?.alignment.installed);
  const localReady = Boolean(localModelStatus?.installed && llamaServerExists);
  const busy = Boolean(runtimeAction);

  return (
    <div className="setup-modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="setup-guide-title">
      <div className="setup-modal">
        <div className="setup-modal-header">
          <div>
            <h2 id="setup-guide-title">{t("setupGuide.title")}</h2>
            <p className="field-help">{t("setupGuide.subtitle")}</p>
          </div>
          <button type="button" className="icon-button" aria-label={t("common.close")} onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <div className="setup-stepper" role="tablist" aria-label={t("sidebar.setupGuide")}>
          <button
            type="button"
            role="tab"
            aria-selected={step === 1}
            className={`setup-step-tab${step === 1 ? " active" : ""}`}
            onClick={() => setStep(1)}
          >
            <Cpu size={15} />
            <span>{t("setupGuide.step1")}</span>
            {pythonReady && ffmpegReady && alignmentReady && <CheckCircle size={14} className="setup-step-done" />}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={step === 2}
            className={`setup-step-tab${step === 2 ? " active" : ""}`}
            onClick={() => setStep(2)}
          >
            <KeyRound size={15} />
            <span>{t("setupGuide.step2")}</span>
            {(envStatus.keysPresent.OPENAI_API_KEY || envStatus.keysPresent.GEMINI_API_KEY || localReady) && (
              <CheckCircle size={14} className="setup-step-done" />
            )}
          </button>
        </div>

        <div className="setup-modal-body" key={step}>
          {step === 1 ? (
            <div className="setup-checklist">
              <div className="setup-check-row">
                <div className="setup-check-info">
                  {pythonReady ? <CheckCircle size={16} className="setup-ready" /> : <AlertTriangle size={16} className="setup-warning" />}
                  <div>
                    <strong>{t("setupGuide.python")}</strong>
                    <small>
                      {pythonReady
                        ? runtimeStatus?.python.version || t("setupGuide.ready")
                        : runtimeStatus?.python.error || t("setupGuide.missing")}
                    </small>
                  </div>
                </div>
                <div className="setup-check-action">
                  {pythonReady ? (
                    <span className="env-ok">{t("setupGuide.ready")}</span>
                  ) : !pythonBinReady ? (
                    <button type="button" className="primary-inline" disabled={busy} onClick={onCreateManagedPython}>
                      {busy ? <LoaderCircle size={14} className="spin" /> : <Download size={14} />}
                      {busy ? t("setupGuide.installing") : t("setupGuide.installPython")}
                    </button>
                  ) : (
                    <button type="button" className="primary-inline" disabled={busy} onClick={onInstallPythonRequirements}>
                      {busy ? <LoaderCircle size={14} className="spin" /> : <Download size={14} />}
                      {busy ? t("setupGuide.installing") : t("setupGuide.installPackages")}
                    </button>
                  )}
                </div>
              </div>

              <div className="setup-check-row">
                <div className="setup-check-info">
                  {ffmpegReady ? <CheckCircle size={16} className="setup-ready" /> : <AlertTriangle size={16} className="setup-warning" />}
                  <div>
                    <strong>{t("setupGuide.ffmpeg")}</strong>
                    <small title={runtimeStatus?.ffmpeg.version}>
                      {ffmpegReady
                        ? runtimeStatus?.ffmpeg.version?.split(/\s+copyright\b/i)[0] || t("setupGuide.ready")
                        : runtimeStatus?.ffmpeg.error || t("setupGuide.missing")}
                    </small>
                  </div>
                </div>
                <div className="setup-check-action">
                  {ffmpegReady ? (
                    <span className="env-ok">{t("setupGuide.ready")}</span>
                  ) : (
                    <button type="button" className="primary-inline" disabled={busy} onClick={onDownloadFfmpeg}>
                      {busy ? <LoaderCircle size={14} className="spin" /> : <Download size={14} />}
                      {busy ? t("setupGuide.installing") : t("setupGuide.installFfmpeg")}
                    </button>
                  )}
                </div>
              </div>

              <div className="setup-check-row">
                <div className="setup-check-info">
                  {alignmentReady ? <CheckCircle size={16} className="setup-ready" /> : <AlertTriangle size={16} className="setup-warning" />}
                  <div>
                    <strong>{t("setupGuide.alignment")}</strong>
                    <small>
                      {alignmentReady
                        ? t("setupGuide.alignmentHelp")
                        : runtimeStatus?.alignment.error || t("setupGuide.missing")}
                    </small>
                  </div>
                </div>
                <div className="setup-check-action">
                  {alignmentReady ? (
                    <span className="env-ok">{t("setupGuide.ready")}</span>
                  ) : (
                    <button type="button" className="primary-inline" disabled={busy} onClick={onDownloadAlignment}>
                      {busy ? <LoaderCircle size={14} className="spin" /> : <Download size={14} />}
                      {busy ? t("setupGuide.installing") : t("setupGuide.installAlignment")}
                    </button>
                  )}
                </div>
              </div>
            </div>
          ) : (
            <div className="setup-step2">
              <div className="settings-group">
                <h3>{t("setupGuide.hostedTitle")}</h3>
                <p className="field-help">{t("setupGuide.hostedHelp")}</p>
                <div className="api-key-list">
                  <MaskedKeyRow
                    envKey="OPENAI_API_KEY"
                    description={t("settings.apiKeys.openaiDesc")}
                    envFile={envFile}
                    present={Boolean(envStatus.keysPresent.OPENAI_API_KEY)}
                    onEnvStatusUpdated={onEnvStatusUpdated}
                    onError={setError}
                  />
                  <MaskedKeyRow
                    envKey="GEMINI_API_KEY"
                    description={t("settings.apiKeys.geminiDesc")}
                    envFile={envFile}
                    present={Boolean(envStatus.keysPresent.GEMINI_API_KEY)}
                    onEnvStatusUpdated={onEnvStatusUpdated}
                    onError={setError}
                  />
                </div>
                {error && <div className="field-error" role="alert">{error}</div>}
              </div>

              <div className="setup-local-row">
                <div>
                  <strong>{t("setupGuide.localTitle")}</strong>
                  <p className="field-help">
                    {localReady ? t("setupGuide.localReady") : t("setupGuide.localHelp")}
                  </p>
                </div>
                <button type="button" onClick={onOpenLocalSettings}>
                  <Sliders size={14} /> {t("setupGuide.openLocalSettings")}
                </button>
              </div>

              <p className="setup-codex-note">{t("setupGuide.codexNote")}</p>
            </div>
          )}
        </div>

        <div className="setup-modal-footer">
          <button type="button" onClick={onClose}>{t("setupGuide.skip")}</button>
          <div className="button-row">
            {step === 2 && (
              <button type="button" onClick={() => setStep(1)}>{t("setupGuide.back")}</button>
            )}
            {step === 1 ? (
              <button type="button" className="primary" onClick={() => setStep(2)}>{t("setupGuide.next")}</button>
            ) : (
              <button type="button" className="primary" onClick={onClose}>{t("setupGuide.done")}</button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
