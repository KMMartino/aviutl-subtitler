import { BookOpen, Cpu, KeyRound, Palette, Settings, Sliders } from "lucide-react";
import type { CoreWorkflowSettings, CurrentLlamaServerState, CutSilenceEncoderPreset, EncoderProbeResult, EnvStatus, HostedModelVerification, HuggingFaceDownloaderStatus, LlamaBackendId, LlamaBackendOption, LlamaReleaseCheck, LocalModelProfile, LocalModelStatus, ManagedLlamaStatus, PathStatus, RuntimeSetupStatus, ThemeName, WorkflowName } from "../lib/types";
import type { SettingsExpansion } from "../lib/settingsExpansion";
import { isLocalWorkflow } from "../../shared/workflowCatalog";
import OutputSettingsSection from "./settings/OutputSettingsSection";
import HostedSettingsSection from "./settings/HostedSettingsSection";
import LocalSettingsSection from "./settings/LocalSettingsSection";
import RuntimeSettingsSection from "./settings/RuntimeSettingsSection";
import CutSilenceSettingsSection from "./settings/CutSilenceSettingsSection";
import LanguageSettingsSection from "./settings/LanguageSettingsSection";
import ApiKeysSection from "./settings/ApiKeysSection";
import ThemeSelector from "./ThemeSelector";
import type { AppLocale } from "../../shared/i18n";
import { useI18n } from "../i18n";

export type SettingsTab = "runtime" | "apiKeys" | "models" | "appearance";

type Props = {
  activeTab: SettingsTab;
  onTabChange(tab: SettingsTab): void;
  momentAnalysisModel?: string;
  workflow: WorkflowName;
  appLocale: AppLocale;
  theme: ThemeName;
  settings: CoreWorkflowSettings;
  envFile: string;
  envStatus: EnvStatus;
  codexHome: string;
  hostedVerification: HostedModelVerification | null;
  verifyingHosted: boolean;
  pathStatus: Record<string, PathStatus>;
  modelsDirectory: string;
  localModelStatus: LocalModelStatus | null;
  localProfiles: LocalModelProfile[];
  localProfileStatuses: Record<string, LocalModelStatus>;
  selectedLocalProfile: string;
  downloadingModels: boolean;
  deletingManaged: string;
  modelDownloadMode: "direct" | "huggingface";
  hfDownloaderStatus: HuggingFaceDownloaderStatus | null;
  installingHfDownloader: boolean;
  llamaBackends: LlamaBackendOption[];
  selectedLlamaBackend: LlamaBackendId;
  llamaRelease: LlamaReleaseCheck | null;
  managedLlamaStatus: ManagedLlamaStatus | null;
  currentLlamaState: CurrentLlamaServerState | null;
  downloadingLlama: boolean;
  pythonPath: string;
  pythonReady: boolean;
  runtimeStatus: RuntimeSetupStatus | null;
  runtimeAction: string;
  runtimeFeedback: { section: "python" | "ffmpeg" | "ytDlp" | "alignment"; text: string; ok: boolean } | null;
  ytDlpDenoPath: string;
  ytDlpCookiesBrowser: "" | "brave" | "chrome" | "chromium" | "edge" | "firefox" | "opera" | "safari" | "vivaldi" | "whale";
  ytDlpCookiesProfile: string;
  sidecarsEnabled: boolean;
  sidecarDir: string;
  outputPath: string;
  runActive?: boolean;
  expansion: SettingsExpansion;
  onToggleExpansion(section: keyof SettingsExpansion): void;
  onAppLocale(locale: AppLocale): void;
  onTheme(theme: ThemeName): void;
  onOpenSetupGuide(): void;
  onChange(settings: CoreWorkflowSettings): void;
  onPythonPath(path: string): void;
  onEnvFile(path: string): void;
  onEnvStatusUpdated(status: EnvStatus): void;
  onCodexHome(path: string): void;
  onSidecar(path: string): void;
  onSidecarsEnabled(value: boolean): void;
  onVerifyHosted(): void;
  onModelsDirectory(path: string): void;
  onDownloadLocalModels(): void;
  onDeleteLocalModels(): void;
  onModelDownloadMode(mode: "direct" | "huggingface"): void;
  onInstallHfDownloader(): void;
  onLocalProfile(profile: string): void;
  onLlamaBackend(value: LlamaBackendId): void;
  onCheckLlamaRelease(): void;
  onDownloadLlama(): void;
  onDeleteLlama(): void;
  onUseManagedLlama(path: string): void;
  onRevertManagedLlama(path: string): void;
  onRefreshRuntime(action?: string, feedbackSection?: "python" | "ffmpeg" | "ytDlp" | "alignment"): void;
  onCreateManagedPython(): void;
  onInstallPythonRequirements(): void;
  onDeleteManagedPython(): void;
  onDownloadFfmpeg(): void;
  onDeleteFfmpeg(): void;
  onInstallOrUpdateYtDlp(): void;
  onDeleteYtDlp(): void;
  onYtDlpDenoPath(value: string): void;
  onYtDlpCookiesBrowser(value: Props["ytDlpCookiesBrowser"]): void;
  onYtDlpCookiesProfile(value: string): void;
  onDownloadAlignment(): void;
  onDeleteAlignment(): void;
  cutSilenceEncoderPreset: CutSilenceEncoderPreset;
  silencePreviewHeight: 240 | 360 | 480 | 720;
  silencePreviewFps: 4 | 8 | 12 | 24;
  encoderProbes: EncoderProbeResult[];
  probingEncoders: boolean;
  onCutSilenceEncoder(value: CutSilenceEncoderPreset): void;
  onSilencePreviewHeight(value: 240 | 360 | 480 | 720): void;
  onSilencePreviewFps(value: 4 | 8 | 12 | 24): void;
  onProbeEncoders(): void;
};

export default function SettingsPanel({
  activeTab,
  onTabChange,
  momentAnalysisModel,
  workflow,
  appLocale,
  theme,
  settings,
  envFile,
  envStatus,
  codexHome,
  hostedVerification,
  verifyingHosted,
  pathStatus,
  modelsDirectory,
  localModelStatus,
  localProfiles,
  localProfileStatuses,
  selectedLocalProfile,
  downloadingModels,
  deletingManaged,
  modelDownloadMode,
  hfDownloaderStatus,
  installingHfDownloader,
  llamaBackends,
  selectedLlamaBackend,
  llamaRelease,
  managedLlamaStatus,
  currentLlamaState,
  downloadingLlama,
  pythonPath,
  pythonReady,
  runtimeStatus,
  runtimeAction,
  runtimeFeedback,
  ytDlpDenoPath,
  ytDlpCookiesBrowser,
  ytDlpCookiesProfile,
  sidecarsEnabled,
  sidecarDir,
  outputPath,
  runActive = false,
  expansion,
  onToggleExpansion,
  onAppLocale,
  onTheme,
  onOpenSetupGuide,
  onChange,
  onPythonPath,
  onEnvFile,
  onEnvStatusUpdated,
  onCodexHome,
  onSidecar,
  onSidecarsEnabled,
  onVerifyHosted,
  onModelsDirectory,
  onDownloadLocalModels,
  onDeleteLocalModels,
  onModelDownloadMode,
  onInstallHfDownloader,
  onLocalProfile,
  onLlamaBackend,
  onCheckLlamaRelease,
  onDownloadLlama,
  onDeleteLlama,
  onUseManagedLlama,
  onRevertManagedLlama,
  onRefreshRuntime,
  onCreateManagedPython,
  onInstallPythonRequirements,
  onDeleteManagedPython,
  onDownloadFfmpeg,
  onDeleteFfmpeg,
  onInstallOrUpdateYtDlp,
  onDeleteYtDlp,
  onYtDlpDenoPath,
  onYtDlpCookiesBrowser,
  onYtDlpCookiesProfile,
  onDownloadAlignment,
  onDeleteAlignment,
  cutSilenceEncoderPreset,
  silencePreviewHeight,
  silencePreviewFps,
  encoderProbes,
  probingEncoders,
  onCutSilenceEncoder,
  onSilencePreviewHeight,
  onSilencePreviewFps,
  onProbeEncoders,
}: Props) {
  const { t } = useI18n();

  const tabs: Array<{ id: SettingsTab; label: string; icon: typeof Cpu }> = [
    { id: "runtime", label: t("settings.tab.runtime"), icon: Cpu },
    { id: "apiKeys", label: t("settings.tab.apiKeys"), icon: KeyRound },
    { id: "models", label: t("settings.tab.models"), icon: Sliders },
    { id: "appearance", label: t("settings.tab.appearance"), icon: Palette },
  ];

  return (
    <section className="settings-shell">
      <div className="settings-header">
        <div className="panel-title">
          <span><Settings size={18} /> {t("settings.title")}</span>
        </div>
        <div className="settings-tabs" role="tablist" aria-label={t("settings.title")}>
          {tabs.map((tab) => {
            const Icon = tab.icon;
            const selected = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={selected}
                className={`settings-tab${selected ? " active" : ""}`}
                onClick={() => onTabChange(tab.id)}
              >
                <Icon size={15} />
                <span>{tab.label}</span>
              </button>
            );
          })}
        </div>
      </div>

      <div className="settings-body" key={activeTab} role="tabpanel">
        <fieldset className="settings-lock" disabled={runActive}>
          {activeTab === "runtime" && (
            <div className="settings-tab-content">
              <RuntimeSettingsSection
                settings={settings}
                pythonPath={pythonPath}
                pythonReady={pythonReady}
                runtimeStatus={runtimeStatus}
                runtimeAction={runtimeAction}
                runtimeFeedback={runtimeFeedback}
                expansion={expansion}
                onToggle={onToggleExpansion}
                onPythonPath={onPythonPath}
                onRefresh={onRefreshRuntime}
                onCreatePython={onCreateManagedPython}
                onInstallPythonRequirements={onInstallPythonRequirements}
                onDeletePython={onDeleteManagedPython}
                onDownloadFfmpeg={onDownloadFfmpeg}
                onDeleteFfmpeg={onDeleteFfmpeg}
                ytDlpDenoPath={ytDlpDenoPath}
                ytDlpCookiesBrowser={ytDlpCookiesBrowser}
                ytDlpCookiesProfile={ytDlpCookiesProfile}
                onInstallOrUpdateYtDlp={onInstallOrUpdateYtDlp}
                onDeleteYtDlp={onDeleteYtDlp}
                onYtDlpDenoPath={onYtDlpDenoPath}
                onYtDlpCookiesBrowser={onYtDlpCookiesBrowser}
                onYtDlpCookiesProfile={onYtDlpCookiesProfile}
                onDownloadAlignment={onDownloadAlignment}
                onDeleteAlignment={onDeleteAlignment}
              />
              <hr className="section-divider" />
              <OutputSettingsSection
                settings={settings}
                enabled={sidecarsEnabled}
                directory={sidecarDir}
                outputPath={outputPath}
                onChange={onChange}
                onDirectory={onSidecar}
                onEnabled={onSidecarsEnabled}
              />
              {(workflow === "local" || workflow === "hosted") && (
                <>
                  <hr className="section-divider" />
                  <CutSilenceSettingsSection
                    encoder={cutSilenceEncoderPreset}
                    previewHeight={silencePreviewHeight}
                    previewFps={silencePreviewFps}
                    probes={encoderProbes}
                    probing={probingEncoders}
                    renderEnabled={Boolean(settings.additionalSettings?.renderCutVideo)}
                    expanded={expansion.cutSilence}
                    onToggle={() => onToggleExpansion("cutSilence")}
                    onEncoder={onCutSilenceEncoder}
                    onPreviewHeight={onSilencePreviewHeight}
                    onPreviewFps={onSilencePreviewFps}
                    onProbe={onProbeEncoders}
                  />
                </>
              )}
            </div>
          )}

          {activeTab === "apiKeys" && (
            <ApiKeysSection
              envFile={envFile}
              envStatus={envStatus}
              codexHome={codexHome}
              verification={hostedVerification}
              verifying={verifyingHosted}
              disabled={runActive}
              onEnvFile={onEnvFile}
              onEnvStatusUpdated={onEnvStatusUpdated}
              onCodexHome={onCodexHome}
              onVerify={onVerifyHosted}
            />
          )}

          {activeTab === "models" && (
            <div className="settings-tab-content">
              {isLocalWorkflow(workflow) ? (
                <section className="settings-group">
                  <h3>{t("settings.models.localTitle")}</h3>
                  <LocalSettingsSection
                    settings={settings}
                    pathStatus={pathStatus}
                    modelsDirectory={modelsDirectory}
                    localModelStatus={localModelStatus}
                    localProfiles={localProfiles}
                    localProfileStatuses={localProfileStatuses}
                    selectedLocalProfile={selectedLocalProfile}
                    downloadingModels={downloadingModels}
                    deletingManaged={deletingManaged}
                    modelDownloadMode={modelDownloadMode}
                    hfDownloaderStatus={hfDownloaderStatus}
                    installingHfDownloader={installingHfDownloader}
                    llamaBackends={llamaBackends}
                    selectedLlamaBackend={selectedLlamaBackend}
                    llamaRelease={llamaRelease}
                    managedLlamaStatus={managedLlamaStatus}
                    currentLlamaState={currentLlamaState}
                    downloadingLlama={downloadingLlama}
                    expansion={expansion}
                    onToggleExpansion={onToggleExpansion}
                    onChange={onChange}
                    onModelsDirectory={onModelsDirectory}
                    onDownloadLocalModels={onDownloadLocalModels}
                    onDeleteLocalModels={onDeleteLocalModels}
                    onModelDownloadMode={onModelDownloadMode}
                    onInstallHfDownloader={onInstallHfDownloader}
                    onLocalProfile={onLocalProfile}
                    onLlamaBackend={onLlamaBackend}
                    onCheckLlamaRelease={onCheckLlamaRelease}
                    onDownloadLlama={onDownloadLlama}
                    onDeleteLlama={onDeleteLlama}
                    onUseManagedLlama={onUseManagedLlama}
                    onRevertManagedLlama={onRevertManagedLlama}
                  />
                </section>
              ) : (
                <section className="settings-group">
                  <h3>{t("settings.models.hostedTitle")}</h3>
                  <HostedSettingsSection
                    analysisModel={momentAnalysisModel}
                    settings={settings}
                    envFile={envFile}
                    envStatus={envStatus}
                    verification={hostedVerification}
                    verifying={verifyingHosted}
                    expanded={expansion.env}
                    onOpenKeys={() => onTabChange("apiKeys")}
                    hideEnvSetup
                    onToggle={() => onToggleExpansion("env")}
                    onChange={onChange}
                    onEnvFile={onEnvFile}
                    onVerify={onVerifyHosted}
                  />
                </section>
              )}
            </div>
          )}

          {activeTab === "appearance" && (
            <div className="settings-tab-content">
              <section className="settings-group">
                <h3>{t("settings.appearance.title")}</h3>
                <div className="appearance-row">
                  <span>{t("theme.aria")}</span>
                  <ThemeSelector value={theme} onChange={onTheme} />
                </div>
                <LanguageSettingsSection value={appLocale} onChange={onAppLocale} />
              </section>
              <section className="settings-group">
                <div className="appearance-row">
                  <div>
                    <strong>{t("sidebar.setupGuide")}</strong>
                    <p className="field-help">{t("settings.appearance.setupGuideHelp")}</p>
                  </div>
                  <button type="button" onClick={onOpenSetupGuide}>
                    <BookOpen size={15} /> {t("sidebar.setupGuide")}
                  </button>
                </div>
              </section>
            </div>
          )}
        </fieldset>
      </div>
    </section>
  );
}
