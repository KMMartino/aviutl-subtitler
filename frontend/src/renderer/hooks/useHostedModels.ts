import { useCallback, useEffect, useRef, useState, type Dispatch, type SetStateAction } from "react";
import { selectConfiguredHostedSettings, isHostedSelectionConfigured, isHostedSelectionVerified, selectVerifiedHostedSettings } from "../lib/hostedSelection";
import type { AppSettings, CoreWorkflowSettings, EnvStatus, HostedModelVerification } from "../lib/types";
import { useI18n } from "../i18n";

const emptyEnv: EnvStatus = {
  exists: false,
  keysPresent: {
    OPENAI_API_KEY: false,
    GEMINI_API_KEY: false,
    DASHSCOPE_API_KEY: false,
    PERPLEXITY_API_KEY: false,
  },
};

type Options = {
  settings: AppSettings | null;
  coreSettings: CoreWorkflowSettings | null;
  setCoreSettings: Dispatch<SetStateAction<CoreWorkflowSettings | null>>;
  setNotice(text: string): void;
};

export function useHostedModels({ settings, coreSettings, setCoreSettings, setNotice }: Options) {
  const { t } = useI18n();
  const requestRevision = useRef(0);
  const [loadedEnvFile, setLoadedEnvFile] = useState<string | null>(null);
  const [envStatus, setEnvStatus] = useState<EnvStatus>(emptyEnv);
  const [hostedVerification, setHostedVerification] = useState<HostedModelVerification | null>(null);
  const [verifyingHosted, setVerifyingHosted] = useState(false);

  const refreshEnvStatus = useCallback(async (envFile = settings?.envFile) => {
    if (!envFile) return;
    const request = ++requestRevision.current;
    const status = await window.subtitler.getEnvStatus(envFile);
    if (request === requestRevision.current) {
      setEnvStatus(status);
      setLoadedEnvFile(envFile);
    }
  }, [settings?.envFile]);

  const applyEnvStatus = useCallback((status: EnvStatus) => {
    setEnvStatus(status);
    setHostedVerification(null);
    if (settings?.envFile) setLoadedEnvFile(settings.envFile);
  }, [settings?.envFile]);

  useEffect(() => {
    if (!settings) return;
    const request = ++requestRevision.current;
    setHostedVerification(null);
    setVerifyingHosted(false);
    void window.subtitler.getEnvStatus(settings.envFile).then((status) => {
      if (request === requestRevision.current) {
        setEnvStatus(status);
        setLoadedEnvFile(settings.envFile);
      }
    });
  }, [settings?.envFile]);

  useEffect(() => {
    if (loadedEnvFile !== settings?.envFile) return;
    setCoreSettings((current) => current ? selectConfiguredHostedSettings(current, envStatus) : current);
  }, [coreSettings?.hosted?.automatic, envStatus, hostedVerification, loadedEnvFile, settings?.envFile, setCoreSettings]);

  async function verifyHosted() {
    if (!settings || !coreSettings?.hosted) return;
    const request = ++requestRevision.current;
    setVerifyingHosted(true);
    try {
      const result = await window.subtitler.verifyHostedModels(settings.envFile);
      if (request !== requestRevision.current) return;
      setHostedVerification(result);
      const selected = selectVerifiedHostedSettings(coreSettings, result);
      setCoreSettings(selected.settings);
      setNotice(selected.transcriptionAvailable && selected.cleanupAvailable ? t("notice.hostedVerified") : t("notice.hostedUnavailable"));
    } finally {
      if (request === requestRevision.current) setVerifyingHosted(false);
    }
  }

  return {
    envStatus,
    envStatusLoaded: loadedEnvFile !== null && loadedEnvFile === settings?.envFile,
    hostedVerification,
    verifyingHosted,
    hostedSelectionReady: isHostedSelectionVerified(coreSettings, hostedVerification) || isHostedSelectionConfigured(coreSettings, envStatus),
    verifyHosted,
    refreshEnvStatus,
    applyEnvStatus,
  };
}
