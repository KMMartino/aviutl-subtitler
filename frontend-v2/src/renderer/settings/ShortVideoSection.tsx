import type {
  CurrentLlamaServerState,
  HostedModelVerification,
  HuggingFaceDownloaderStatus,
  LlamaBackendId,
  LlamaBackendOption,
  LlamaReleaseCheck,
  LocalModelProfile,
  LocalModelStatus,
  ManagedLlamaStatus,
} from "@canon/renderer/lib/types";
import { useEffect, useState, type ReactNode } from "react";
import { useI18n } from "../i18n";
import { errorMessage } from "../lib/format";
import { useStore } from "../state/createStore";
import { isRunBusy, runStore } from "../state/runStore";
import {
  saveSettings,
  saveWorkflowConfig,
  settingsStore,
} from "../state/settingsStore";
import { Banner } from "../ui/Banner";
import { Button } from "../ui/Button";
import { Card } from "../ui/Card";
import { Field } from "../ui/Field";
import { Pill } from "../ui/Pill";

function useAction() {
  const running = useStore(runStore, isRunBusy);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  return {
    busy,
    error,
    locked: busy || running,
    act: async (action: () => Promise<void>) => {
      setBusy(true);
      setError("");
      try {
        await action();
      } catch (reason) {
        setError(errorMessage(reason));
      } finally {
        setBusy(false);
      }
    },
  };
}

function SetupStatus({
  ready,
  children,
}: {
  ready: boolean;
  children: ReactNode;
}) {
  return <Pill tone={ready ? "ok" : "neutral"}>{children}</Pill>;
}

function LocalProfiles() {
  const { common } = useI18n();
  const settings = useStore(settingsStore, (state) => state.settings)!;
  const {
    modelsDirectory,
    localModelProfile,
    modelDownloadMode = "direct",
  } = settings;
  const [profiles, setProfiles] = useState<LocalModelProfile[]>([]);
  const [model, setModel] = useState<LocalModelStatus | null>(null);
  const [hf, setHf] = useState<HuggingFaceDownloaderStatus | null>(null);
  const { busy, error, locked, act } = useAction();
  const api = window.subtitler;
  const profile = profiles.find(({ id }) => id === localModelProfile);

  useEffect(() => {
    void act(async () => {
      const [profiles, downloader] = await Promise.allSettled([
        api.listLocalProfiles(),
        api.getHuggingFaceDownloaderStatus(),
      ]);
      if (profiles.status === "fulfilled") setProfiles(profiles.value);
      if (downloader.status === "fulfilled") setHf(downloader.value);
      if (profiles.status === "rejected") throw profiles.reason;
      if (downloader.status === "rejected") throw downloader.reason;
    });
  }, []);

  useEffect(() => {
    let active = true;
    setModel(null);
    if (modelsDirectory && localModelProfile) {
      void api
        .getLocalModelStatus(modelsDirectory, localModelProfile)
        .then((status) => {
          if (active) setModel(status);
        })
        .catch((reason) => {
          if (active)
            void act(async () => {
              throw reason;
            });
        });
    }
    return () => {
      active = false;
    };
  }, [api, modelsDirectory, localModelProfile]);

  async function applyProfile(status: LocalModelStatus, id: string) {
    const policy = profiles.find((item) => item.id === id)?.cleanupGroupPolicy;
    await saveWorkflowConfig("local", {
      backend: {
        model: status.files.transcription.path,
        mmproj: status.files.projector.path,
        spec_draft_model: status.files.transcriptionDraft?.path ?? "",
      },
      cleanup: {
        model: status.files.cleanup.path,
        spec_draft_model: status.files.cleanupDraft?.path ?? "",
        ...(policy
          ? {
              group_min_sec: policy.minSec,
              group_duration_divisor: policy.durationDivisor,
              group_max_sec: policy.maxSec,
            }
          : {}),
      },
    });
  }

  async function selectProfile(directory: string, id: string) {
    const status = await api.getLocalModelStatus(directory, id);
    await applyProfile(status, id);
    await saveSettings({ modelsDirectory: directory, localModelProfile: id });
    setModel(status);
  }

  return (
    <Card
      title={common("settings.local.profile")}
      actions={
        model && (
          <SetupStatus ready={model.installed}>
            {common(
              model.installed
                ? "settings.local.modelsInstalled"
                : model.needsVerification
                  ? "settings.local.verifyFiles"
                  : "settings.local.fileMissing",
            )}
          </SetupStatus>
        )
      }
    >
      <Field
        label={common("settings.local.profile")}
        hint={profile?.summary ?? common("settings.local.profileHelp")}
      >
        {(props) => (
          <select
            {...props}
            className="input"
            value={localModelProfile}
            disabled={locked || !profiles.length}
            onChange={(event) => {
              const id = event.target.value;
              void act(() => selectProfile(modelsDirectory, id));
            }}
          >
            {!profile && (
              <option value={localModelProfile}>
                {localModelProfile || common("settings.local.loadingProfile")}
              </option>
            )}
            {profiles.map((item) => (
              <option key={item.id} value={item.id}>
                {item.label} · {item.vramGb} GB
              </option>
            ))}
          </select>
        )}
      </Field>
      <div className="row">
        <span className="mono small" title={modelsDirectory}>
          {modelsDirectory}
        </span>
        <Button
          disabled={locked || !localModelProfile}
          onClick={() =>
            void act(async () => {
              const directory = await api.chooseDirectory();
              if (directory) await selectProfile(directory, localModelProfile);
            })
          }
        >
          {common("settings.local.chooseModelsDirectory")}
        </Button>
      </div>
      <Field label={common("settings.local.downloadMethod")}>
        {(props) => (
          <select
            {...props}
            className="input"
            value={modelDownloadMode}
            disabled={locked}
            onChange={(event) => {
              const modelDownloadMode =
                event.target.value === "huggingface" ? "huggingface" : "direct";
              void act(() => saveSettings({ modelDownloadMode }));
            }}
          >
            <option value="direct">{common("settings.local.basicHttp")}</option>
            <option value="huggingface" disabled={!hf?.ready}>
              {common("settings.local.pythonHf")}
            </option>
          </select>
        )}
      </Field>
      {!hf?.ready && (
        <div className="row">
          <Button
            disabled={locked || !hf?.pythonReady}
            onClick={() => {
              if (
                hf?.pythonSource !== "managed" &&
                !window.confirm(
                  common("notice.hfInstallConfirm", {
                    target: hf?.pythonPath || common("notice.activePython"),
                  }),
                )
              )
                return;
              void act(async () =>
                setHf(await api.installHuggingFaceDownloader()),
              );
            }}
          >
            {common("settings.local.installPackages")}
          </Button>
          <span className="small muted">
            {hf?.error ||
              common(
                hf?.pythonReady
                  ? "settings.local.installFast"
                  : "settings.local.needsPython",
              )}
          </span>
        </div>
      )}
      <div className="row">
        <Button
          variant="primary"
          disabled={
            locked ||
            !model ||
            model.downloading ||
            (model.installed && !model.needsVerification) ||
            (modelDownloadMode === "huggingface" &&
              !hf?.ready &&
              !model.needsVerification)
          }
          onClick={() =>
            void act(async () => {
              const status = await api.downloadLocalProfile(
                modelsDirectory,
                localModelProfile,
                modelDownloadMode,
              );
              setModel(status);
              await applyProfile(status, localModelProfile);
            })
          }
        >
          {common(
            model?.needsVerification
              ? "settings.local.verifyFiles"
              : "settings.local.downloadProfile",
          )}
        </Button>
        <Button
          variant="danger"
          disabled={
            locked ||
            !model?.managed ||
            (!model.installed && !model.needsVerification)
          }
          onClick={() => {
            if (window.confirm(common("notice.deleteProfileConfirm")))
              void act(async () =>
                setModel(
                  await api.deleteManagedLocalProfile(
                    modelsDirectory,
                    localModelProfile,
                  ),
                ),
              );
          }}
        >
          {common("settings.local.deleteFiles")}
        </Button>
      </div>
      {busy && <p role="status">{common("common.checking")}</p>}
      {error && <Banner tone="danger" title={error} />}
    </Card>
  );
}

function LlamaServer() {
  const { common } = useI18n();
  const backend = useStore(
    settingsStore,
    (state) => state.settings!.llamaBackend,
  );
  const configured = useStore(settingsStore, (state) =>
    String(state.configs.local?.backend?.llama_server ?? ""),
  );
  const [backends, setBackends] = useState<LlamaBackendOption[]>([]);
  const [release, setRelease] = useState<LlamaReleaseCheck | null>(null);
  const [managed, setManaged] = useState<ManagedLlamaStatus | null>(null);
  const [current, setCurrent] = useState<CurrentLlamaServerState | null>(null);
  const { busy, error, locked, act } = useAction();
  const api = window.subtitler;
  useEffect(() => {
    void act(async () => setBackends(await api.listLlamaBackends()));
  }, []);
  useEffect(() => {
    let active = true;
    setManaged(null);
    setCurrent(null);
    void Promise.allSettled([
      api.getManagedLlamaStatus(backend),
      configured
        ? api.getCurrentLlamaServerState(configured)
        : Promise.resolve(null),
    ]).then(([managed, current]) => {
      if (!active) return;
      if (managed.status === "fulfilled") setManaged(managed.value);
      if (current.status === "fulfilled") setCurrent(current.value);
      const failure = [managed, current].find(
        (result) => result.status === "rejected",
      );
      if (failure?.status === "rejected")
        void act(async () => {
          throw failure.reason;
        });
    });
    return () => {
      active = false;
    };
  }, [api, backend, configured]);

  const useServer = (server: string) =>
    saveWorkflowConfig("local", {
      backend: { llama_server: server },
      cleanup: { llama_server: server },
    });

  return (
    <Card title={common("settings.local.managedInstall")}>
      <Field
        label={common("settings.local.backend")}
        hint={backends.find(({ id }) => id === backend)?.description}
      >
        {(props) => (
          <select
            {...props}
            className="input"
            value={backend}
            disabled={locked || !backends.length}
            onChange={(event) => {
              const llamaBackend = event.target.value as LlamaBackendId;
              void act(() => saveSettings({ llamaBackend }));
            }}
          >
            {!backends.length && <option value={backend}>{backend}</option>}
            {backends.map((item) => (
              <option key={item.id} value={item.id}>
                {item.label}
              </option>
            ))}
          </select>
        )}
      </Field>
      <p className="mono small">
        {configured || common("settings.local.noValidServer")}
      </p>
      <div className="row">
        <SetupStatus ready={Boolean(current?.valid)}>
          {current?.valid
            ? current.version || common("common.ready")
            : common("settings.local.noValidServer")}
        </SetupStatus>
        {release && (
          <Pill>
            {common("settings.local.latestRelease")} · {release.releaseTag}
          </Pill>
        )}
        {managed?.installed && (
          <Pill>
            {common("settings.runtime.managed")} · {managed.releaseTag}
          </Pill>
        )}
      </div>
      <div className="row">
        <Button
          disabled={locked}
          onClick={() =>
            void act(async () => {
              const path = await api.chooseExecutable();
              if (path) await useServer(path);
            })
          }
        >
          {common("settings.local.chooseServer")}
        </Button>
        <Button
          disabled={locked}
          onClick={() =>
            void act(async () => {
              setRelease(await api.checkLatestLlamaRelease());
              setManaged(await api.getManagedLlamaStatus(backend));
            })
          }
        >
          {common("settings.local.checkLatest")}
        </Button>
        <Button
          disabled={locked}
          onClick={() =>
            void act(async () => {
              const status = await api.downloadManagedLlamaServer(backend);
              setManaged(status);
              await useServer(status.serverPath);
            })
          }
        >
          {common("settings.local.downloadServer")}
        </Button>
        <Button
          disabled={
            locked || !managed?.installed || managed.serverPath === configured
          }
          onClick={() => {
            if (managed) void act(() => useServer(managed.serverPath));
          }}
        >
          {common("settings.local.useServer")}
        </Button>
        {current?.previous && (
          <Button
            disabled={locked}
            onClick={() => {
              if (current.previous)
                void act(() => useServer(current.previous!.serverPath));
            }}
          >
            {common("settings.local.revertServer")}
          </Button>
        )}
        <Button
          variant="danger"
          disabled={locked || !managed?.installed}
          onClick={() => {
            if (window.confirm(common("notice.deleteLlamaConfirm")))
              void act(async () => {
                setManaged(await api.deleteManagedLlamaServer(backend));
                if (configured)
                  setCurrent(await api.getCurrentLlamaServerState(configured));
              });
          }}
        >
          {common("settings.local.deleteServer")}
        </Button>
      </div>
      {busy && <p role="status">{common("common.checking")}</p>}
      {error && <Banner tone="danger" title={error} />}
    </Card>
  );
}

function HostedModels() {
  const { common } = useI18n();
  const envFile = useStore(settingsStore, (state) => state.settings!.envFile);
  const [verification, setVerification] = useState<{
    envFile: string;
    result: HostedModelVerification;
  } | null>(null);
  const { busy, error, locked, act } = useAction();
  const result = verification?.envFile === envFile ? verification.result : null;
  const providers = result
    ? [
        {
          label: "OpenAI",
          status: result.openai,
          transcription: Number(result.openai.transcriptionGpt),
          cleanup: [
            result.openai.cleanup,
            result.openai.cleanup56Luna,
            result.openai.cleanup6Luna,
          ].filter(Boolean).length,
        },
        {
          label: "Gemini",
          status: result.gemini,
          transcription: [
            result.gemini.transcription,
            result.gemini.transcription38,
            result.gemini.transcription37,
            result.gemini.transcription31Pro,
            result.gemini.transcription31FlashLite,
          ].filter(Boolean).length,
          cleanup: [result.gemini.cleanup, result.gemini.cleanup37].filter(
            Boolean,
          ).length,
        },
        ...(result.dashscope
          ? [
              {
                label: "DashScope",
                status: result.dashscope,
                transcription: Number(result.dashscope.transcription),
                cleanup: Number(result.dashscope.cleanup),
              },
            ]
          : []),
      ]
    : [];
  return (
    <Card
      title={common("settings.hosted.verify")}
      actions={
        <Button
          disabled={locked || !envFile}
          onClick={() =>
            void act(async () => {
              setVerification({
                envFile,
                result: await window.subtitler.verifyHostedModels(envFile),
              });
            })
          }
        >
          {common(
            busy ? "settings.hosted.checkingApis" : "settings.hosted.verify",
          )}
        </Button>
      }
    >
      <p className="mono small">
        {envFile || common("settings.hosted.chooseEnv")}
      </p>
      {providers.map(({ label, status, transcription, cleanup }) => (
        <div className="row-between" key={label}>
          <strong>{label}</strong>
          <span>
            {status.keyPresent
              ? status.error ||
                common("settings.hosted.verificationDetail", {
                  transcription,
                  cleanup,
                  suffix: cleanup === 1 ? "" : "s",
                })
              : common("settings.hosted.noKey")}
          </span>
        </div>
      ))}
      {error && <Banner title={error} tone="danger" />}
    </Card>
  );
}

export function ShortVideoSection() {
  return (
    <>
      <LocalProfiles />
      <LlamaServer />
      <HostedModels />
    </>
  );
}
