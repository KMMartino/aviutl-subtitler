import { AlertTriangle, Check, CheckCircle, Copy, Eye, EyeOff, FolderOpen, KeyRound, RefreshCw, Terminal, Trash2 } from "lucide-react";
import { useState } from "react";
import type { EnvStatus, HostedModelVerification } from "../../lib/types";
import { buildCodexLoginCommand } from "../../lib/coreSetup";
import TooltipLabel from "../TooltipLabel";
import { useI18n } from "../../i18n";

export type ManagedEnvKey = "OPENAI_API_KEY" | "GEMINI_API_KEY" | "DASHSCOPE_API_KEY" | "PERPLEXITY_API_KEY";

type MaskedKeyRowProps = {
  envKey: ManagedEnvKey;
  description: string;
  envFile: string;
  present: boolean;
  disabled?: boolean;
  onEnvStatusUpdated(status: EnvStatus): void;
  onError?(message: string): void;
};

export function MaskedKeyRow({
  envKey,
  description,
  envFile,
  present,
  disabled = false,
  onEnvStatusUpdated,
  onError,
}: MaskedKeyRowProps) {
  const { t } = useI18n();
  const [draft, setDraft] = useState("");
  const [visible, setVisible] = useState(false);
  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState("");

  async function saveKey() {
    const trimmed = draft.trim();
    if (!trimmed || !envFile.trim()) return;
    setSaving(true);
    setFeedback("");
    try {
      const updated = await window.subtitler.saveEnvKeys(envFile, { [envKey]: trimmed });
      onEnvStatusUpdated(updated);
      setDraft("");
      setVisible(false);
      setFeedback(t("settings.apiKeys.saved"));
    } catch (error) {
      onError?.(error instanceof Error ? error.message : String(error));
    } finally {
      setSaving(false);
    }
  }

  async function clearKey() {
    if (!envFile.trim()) return;
    setSaving(true);
    setFeedback("");
    try {
      const updated = await window.subtitler.saveEnvKeys(envFile, { [envKey]: "" });
      onEnvStatusUpdated(updated);
      setDraft("");
      setFeedback(t("settings.apiKeys.cleared"));
    } catch (error) {
      onError?.(error instanceof Error ? error.message : String(error));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="api-key-row">
      <div className="api-key-meta">
        <div className="api-key-heading">
          <code>{envKey}</code>
          <span className={present ? "env-ok" : "env-missing"}>
            {present ? <CheckCircle size={13} /> : <AlertTriangle size={13} />}
            {present ? t("settings.apiKeys.configured") : t("settings.apiKeys.missing")}
          </span>
          {feedback && <span className="api-key-feedback">{feedback}</span>}
        </div>
        <small>{description}</small>
      </div>
      <div className="api-key-controls">
        <div className="api-key-input-wrap">
          <input
            type={visible ? "text" : "password"}
            autoComplete="off"
            spellCheck={false}
            disabled={disabled || saving}
            value={draft}
            placeholder={present ? t("settings.apiKeys.replacePlaceholder") : t("settings.apiKeys.placeholder")}
            aria-label={envKey}
            onChange={(event) => {
              setDraft(event.target.value);
              if (feedback) setFeedback("");
            }}
            onKeyDown={(event) => {
              if (event.key === "Enter" && draft.trim()) {
                event.preventDefault();
                void saveKey();
              }
            }}
          />
          <button
            type="button"
            className="icon-button"
            disabled={disabled || saving}
            aria-label={visible ? t("settings.apiKeys.hideSecret") : t("settings.apiKeys.showSecret")}
            title={visible ? t("settings.apiKeys.hideSecret") : t("settings.apiKeys.showSecret")}
            onClick={() => setVisible((current) => !current)}
          >
            {visible ? <EyeOff size={15} /> : <Eye size={15} />}
          </button>
        </div>
        <button
          type="button"
          className="primary-inline"
          disabled={disabled || saving || !draft.trim() || !envFile.trim()}
          onClick={() => void saveKey()}
        >
          {t("settings.apiKeys.save")}
        </button>
        <button
          type="button"
          disabled={disabled || saving || !present || !envFile.trim()}
          title={t("settings.apiKeys.clear")}
          onClick={() => void clearKey()}
        >
          <Trash2 size={14} /> {t("settings.apiKeys.clear")}
        </button>
      </div>
    </div>
  );
}

type Props = {
  envFile: string;
  envStatus: EnvStatus;
  codexHome: string;
  verification: HostedModelVerification | null;
  verifying: boolean;
  disabled?: boolean;
  onEnvFile(path: string): void;
  onEnvStatusUpdated(status: EnvStatus): void;
  onCodexHome(path: string): void;
  onVerify(): void;
};

export default function ApiKeysSection({
  envFile,
  envStatus,
  codexHome,
  verification,
  verifying,
  disabled = false,
  onEnvFile,
  onEnvStatusUpdated,
  onCodexHome,
  onVerify,
}: Props) {
  const { t } = useI18n();
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);

  const loginCommand = buildCodexLoginCommand(codexHome);

  async function pickEnvFile() {
    const picked = await window.subtitler.chooseFile();
    if (picked) onEnvFile(picked);
  }

  async function pickCodexHome() {
    const picked = await window.subtitler.chooseDirectory();
    if (picked) onCodexHome(picked);
  }

  async function copyLoginCommand() {
    try {
      await navigator.clipboard.writeText(loginCommand);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    }
  }

  return (
    <div className="settings-tab-content">
      <section className="settings-group">
        <div className="settings-group-header">
          <div>
            <h3><KeyRound size={16} /> {t("settings.apiKeys.title")}</h3>
            <p className="field-help">{t("settings.hosted.envHelp")}</p>
          </div>
          <div className="button-row">
            <button
              type="button"
              disabled={!envFile.trim()}
              onClick={() => void window.subtitler.showItemInFolder(envFile)}
            >
              <FolderOpen size={15} /> {t("settings.apiKeys.showInExplorer")}
            </button>
            <button
              type="button"
              disabled={disabled || verifying || !envStatus.exists}
              onClick={onVerify}
            >
              <RefreshCw size={15} className={verifying ? "spin" : ""} />
              {verifying ? t("settings.hosted.checkingApis") : t("settings.hosted.verify")}
            </button>
          </div>
        </div>

        <label>
          <TooltipLabel text={t("settings.hosted.envHelp")}>{t("settings.hosted.envFile")}</TooltipLabel>
          <div className="row">
            <input value={envFile} disabled={disabled} onChange={(event) => onEnvFile(event.target.value)} />
            <button
              type="button"
              className="icon-button"
              disabled={disabled}
              title={t("settings.hosted.chooseEnvAria")}
              onClick={() => void pickEnvFile()}
            >
              <FolderOpen size={17} />
            </button>
          </div>
        </label>

        <div className="api-key-list">
          <MaskedKeyRow
            envKey="OPENAI_API_KEY"
            description={t("settings.apiKeys.openaiDesc")}
            envFile={envFile}
            present={Boolean(envStatus.keysPresent.OPENAI_API_KEY)}
            disabled={disabled}
            onEnvStatusUpdated={onEnvStatusUpdated}
            onError={setError}
          />
          <MaskedKeyRow
            envKey="GEMINI_API_KEY"
            description={t("settings.apiKeys.geminiDesc")}
            envFile={envFile}
            present={Boolean(envStatus.keysPresent.GEMINI_API_KEY)}
            disabled={disabled}
            onEnvStatusUpdated={onEnvStatusUpdated}
            onError={setError}
          />
          <MaskedKeyRow
            envKey="DASHSCOPE_API_KEY"
            description={t("settings.apiKeys.dashscopeDesc")}
            envFile={envFile}
            present={Boolean(envStatus.keysPresent.DASHSCOPE_API_KEY)}
            disabled={disabled}
            onEnvStatusUpdated={onEnvStatusUpdated}
            onError={setError}
          />
          <MaskedKeyRow
            envKey="PERPLEXITY_API_KEY"
            description={t("settings.apiKeys.perplexityDesc")}
            envFile={envFile}
            present={Boolean(envStatus.keysPresent.PERPLEXITY_API_KEY)}
            disabled={disabled}
            onEnvStatusUpdated={onEnvStatusUpdated}
            onError={setError}
          />
        </div>

        {error && <div className="field-error" role="alert">{error}</div>}
        {verification && <VerificationSummary result={verification} />}
      </section>

      <hr className="section-divider" />

      <section className="settings-group">
        <div className="settings-group-header">
          <div>
            <h3><Terminal size={16} /> {t("settings.codex.title")}</h3>
            <p className="field-help">{t("settings.codex.help")}</p>
          </div>
        </div>

        <label>
          <span>{t("settings.codex.homeLabel")}</span>
          <div className="row">
            <input
              value={codexHome}
              disabled={disabled}
              placeholder={t("settings.codex.homePlaceholder")}
              onChange={(event) => onCodexHome(event.target.value)}
            />
            <div className="button-row">
              <button type="button" className="icon-button" disabled={disabled} onClick={() => void pickCodexHome()} title={t("common.browse")}>
                <FolderOpen size={17} />
              </button>
              {codexHome.trim() && (
                <button type="button" disabled={disabled} onClick={() => onCodexHome("")}>
                  {t("settings.apiKeys.clear")}
                </button>
              )}
            </div>
          </div>
        </label>

        <div className="codex-command-block">
          <div className="codex-command-header">
            <span>{t("settings.codex.loginLabel")}</span>
            <button type="button" onClick={() => void copyLoginCommand()}>
              {copied ? <Check size={14} /> : <Copy size={14} />}
              {copied ? t("settings.codex.copied") : t("settings.codex.copy")}
            </button>
          </div>
          <pre className="codex-command-code"><code>{loginCommand}</code></pre>
        </div>
      </section>
    </div>
  );
}

function VerificationSummary({ result }: { result: HostedModelVerification }) {
  return (
    <div className="verification-grid">
      <ProviderVerification label="OpenAI" result={result.openai} />
      <ProviderVerification label="Gemini" result={result.gemini} />
      {result.dashscope && <ProviderVerification label="Alibaba" result={result.dashscope} />}
    </div>
  );
}

function ProviderVerification({ label, result }: { label: string; result: HostedModelVerification["openai"] | HostedModelVerification["gemini"] | NonNullable<HostedModelVerification["dashscope"]> }) {
  const { t } = useI18n();
  const cleanupCount = Number("cleanup6Luna" in result && result.cleanup6Luna) + Number(result.cleanup) + Number("cleanup37" in result && result.cleanup37) + Number("cleanup56Luna" in result && result.cleanup56Luna);
  const transcriptionCount = Number("transcription" in result && result.transcription) + Number("transcription38" in result && result.transcription38) + Number("transcription37" in result && result.transcription37) + Number("transcriptionGpt" in result && result.transcriptionGpt) + Number("transcription31Pro" in result && result.transcription31Pro) + Number("transcription31FlashLite" in result && result.transcription31FlashLite);
  const ok = transcriptionCount > 0 || cleanupCount > 0;
  const detail = !result.keyPresent ? t("settings.hosted.noKey") : result.error || t("settings.hosted.verificationDetail", { transcription: transcriptionCount, cleanup: cleanupCount, suffix: cleanupCount === 1 ? "" : "s" });
  return (
    <div className={ok ? "verification-ok" : "verification-failed"} role={ok ? undefined : "alert"} title={detail}>
      {ok ? <CheckCircle size={15} /> : <AlertTriangle size={15} />}
      <span><strong>{label}</strong><small>{detail}</small></span>
    </div>
  );
}
