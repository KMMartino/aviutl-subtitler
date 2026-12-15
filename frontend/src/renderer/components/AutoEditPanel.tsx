import type { LogSource } from "../hooks/useBatchedLog";
import {
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  FolderOpen,
  History,
  LoaderCircle,
  Pause,
  Play,
  RefreshCw,
  ShieldCheck,
  Trash2,
} from "lucide-react";
import { memo, useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from "react";
import { buildEditorialSources, setPairedAudioRole, type EditorialMediaCandidate } from "../lib/editorialPairing";
import { buildCodexLoginCommand, defaultAutoEditExoPath } from "../lib/coreSetup";
import { basename, sourceKey } from "../lib/autoEditDisplay";
import type {
  AutoEditOutputs,
  AutoEditPreflightResult,
  EditorialCheckpointInspection,
  EditorialCheckpointSummary,
  EditorialGameSummary,
  EditorialProjectRequest,
  EditorialSourceSelection,
  EnvStatus,
  RunState,
} from "../lib/types";
import { MaskedKeyRow } from "./settings/ApiKeysSection";
import AutoEditSourceCard from "./AutoEditSourceCard";
import AutoEditPipelineRail, { type AutoEditStageStatus } from "./AutoEditPipelineRail";
import type { ProjectDrawerSection } from "./CreatorWorkspace";
import StatusBadge from "./StatusBadge";
import { useI18n } from "../i18n";

export type AutoEditStageMap = Record<string, AutoEditStageStatus>;

type Props = {
  value: EditorialProjectRequest;
  outputExoPath: string;
  resumeCheckpoint: string;
  activeCheckpoint: string;
  runState: RunState;
  stageProgress: AutoEditStageMap;
  completedOutputs: Partial<AutoEditOutputs> | null;
  envFile: string;
  envStatus: EnvStatus;
  codexHome: string;
  disabled?: boolean;
  // Workspace chrome
  projectName: string | null;
  recordingIndex: number;
  recordingCount: number;
  historyCount: number;
  logs: LogSource;
  elapsed: React.ReactNode;
  canRun: boolean;
  blockedReason?: string;
  onChange(value: EditorialProjectRequest): void;
  onTitle(title: string): void;
  onPrimarySource(path: string): void;
  onOutputExoPath(path: string): void;
  onResumeCheckpoint(path: string): void;
  onResumePausedRun(checkpointPath: string): void;
  onPreflightChange(result: AutoEditPreflightResult | null): void;
  onEnvStatusUpdated(status: EnvStatus): void;
  onOpenRuntimeSettings(): void;
  onPreviousRecording(): void;
  onNextRecording(): void;
  onOpenProject(section: ProjectDrawerSection): void;
  onClearLogs(): void;
  onConfigure?(): void;
  onRun(): void;
  onCancel(): void;
};

const PROVIDER_ORDER = [
  { key: "codex", label: "Codex" },
  { key: "qwen", label: "Qwen" },
  { key: "perplexity", label: "Perplexity" },
  { key: "ffmpeg", label: "FFmpeg" },
] as const;

function AutoEditPanel({
  value,
  outputExoPath,
  resumeCheckpoint,
  activeCheckpoint,
  runState,
  stageProgress,
  completedOutputs,
  envFile,
  envStatus,
  codexHome,
  disabled = false,
  projectName,
  recordingIndex,
  recordingCount,
  historyCount,
  logs,
  elapsed,
  canRun,
  blockedReason,
  onChange,
  onTitle,
  onPrimarySource,
  onOutputExoPath,
  onResumeCheckpoint,
  onResumePausedRun,
  onPreflightChange,
  onEnvStatusUpdated,
  onOpenRuntimeSettings,
  onPreviousRecording,
  onNextRecording,
  onOpenProject,
  onClearLogs,
  onConfigure,
  onRun,
  onCancel,
}: Props) {
  const { t } = useI18n();
  const [preflight, setPreflight] = useState<AutoEditPreflightResult | null>(null);
  const [checkingPreflight, setCheckingPreflight] = useState(false);
  const [preflightError, setPreflightError] = useState("");
  const [fixOpen, setFixOpen] = useState(false);
  const [copiedCodex, setCopiedCodex] = useState(false);

  const [sourceMode, setSourceMode] = useState<"paired" | "single">(
    value.sources[0]?.mode === "single" ? "single" : "paired",
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const [games, setGames] = useState<EditorialGameSummary[]>([]);
  const [gameMenuOpen, setGameMenuOpen] = useState(false);
  const gameBoxRef = useRef<HTMLDivElement>(null);

  const [checkpoints, setCheckpoints] = useState<EditorialCheckpointSummary[]>([]);
  const [pastRunsOpen, setPastRunsOpen] = useState(false);
  const [matchedCheckpoint, setMatchedCheckpoint] = useState<{ path: string; inspection: EditorialCheckpointInspection } | null>(null);
  const [resumeStages, setResumeStages] = useState<AutoEditStageMap>({});

  const locked = disabled || busy;
  const source = value.sources[0] ?? null;
  const currentSourceKey = sourceKey(source);

  const runPreflight = useCallback(async () => {
    setCheckingPreflight(true);
    setPreflightError("");
    try {
      const result = await window.subtitler.preflightAutoEdit(codexHome.trim() ? { codexHome: codexHome.trim() } : undefined);
      setPreflight(result);
      onPreflightChange(result);
      if (!result.ready) setFixOpen(true);
    } catch (caught) {
      setPreflight(null);
      onPreflightChange(null);
      setPreflightError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setCheckingPreflight(false);
    }
  }, [codexHome, onPreflightChange]);

  useEffect(() => {
    void runPreflight();
  }, [runPreflight]);

  useEffect(() => {
    let active = true;
    void window.subtitler.listEditorialGames().then((items) => {
      if (active) setGames(items);
    }).catch(() => undefined);

    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (!gameMenuOpen) return;
    const close = (event: MouseEvent) => {
      if (!gameBoxRef.current?.contains(event.target as Node)) setGameMenuOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [gameMenuOpen]);

  useEffect(() => {
    const target = resumeCheckpoint || activeCheckpoint;
    if (!target) {
      setResumeStages({});
      return;
    }
    let active = true;
    void window.subtitler.getEditorialCheckpointStatus(target).then((status) => {
      if (!active) return;
      const stages = status.auto_edit?.stages;
      if (stages) setResumeStages(stages);
      if (status.auto_edit?.output && !outputExoPath) {
        onOutputExoPath(status.auto_edit.output);
      }
    }).catch(() => undefined);
    return () => { active = false; };
  }, [resumeCheckpoint, activeCheckpoint]);

  // Whenever the selected recording changes (picked, dropped, swapped, or switched
  // in the project), follow its layout and look for a matching checkpoint.
  useEffect(() => {
    let active = true;
    setMatchedCheckpoint(null);
    if (source) setSourceMode(source.mode);
    // Matching registers newly discovered checkpoints. Enumerate once afterwards.
    void (async () => {
      if (source && !resumeCheckpoint) {
        const found = await window.subtitler.findEditorialCheckpoint([source]).catch(() => null);
        if (!active) return;
        setMatchedCheckpoint(found);
      }
      const list = await window.subtitler.listEditorialCheckpoints();
      if (active) setCheckpoints(list);
    })().catch(() => undefined);
    return () => { active = false; };
  }, [currentSourceKey]);

  const effectiveCodexHome = preflight?.codex_home || codexHome.trim();
  const codexCommand = buildCodexLoginCommand(effectiveCodexHome);

  async function copyCodexCommand() {
    try {
      await navigator.clipboard.writeText(codexCommand);
      setCopiedCodex(true);
      window.setTimeout(() => setCopiedCodex(false), 1800);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    }
  }

  async function selectFiles(paths: string[]) {
    if (locked || !paths.length) return;
    setBusy(true);
    setError("");
    try {
      const unique = Array.from(new Set(paths.filter(Boolean)));
      const candidates: EditorialMediaCandidate[] = await Promise.all(unique.map(async (filePath, index) => {
        const analysis = await window.subtitler.analyzeMedia(filePath, "auto-edit-" + index);
        if (!analysis.videoCodec || analysis.durationSeconds === null || analysis.durationSeconds <= 0) {
          throw new Error(t("editorial.badVideo", { path: filePath }));
        }
        return { path: filePath, analysis };
      }));
      if (!candidates.length) return;

      let sources: EditorialSourceSelection[];
      if (candidates.length === 1) {
        sources = buildEditorialSources(candidates);
        setSourceMode("single");
      } else if (candidates.length === 2) {
        const built = buildEditorialSources(candidates);
        if (built.length === 1) {
          sources = built;
        } else {
          // User explicitly picked 2 videos for Gameplay + Facecam: pair them manually if heuristics didn't auto-pair
          const [first, second] = candidates;
          const firstPixels = (first.analysis.width ?? 0) * (first.analysis.height ?? 0);
          const secondPixels = (second.analysis.width ?? 0) * (second.analysis.height ?? 0);
          const visual = secondPixels > firstPixels ? second : first;
          const audio = visual === first ? second : first;
          sources = [{
            path: visual.path,
            durationSeconds: Math.max(visual.analysis.durationSeconds ?? 0, audio.analysis.durationSeconds ?? 0),
            mode: "paired",
            visualPath: visual.path,
            audioPath: audio.path,
            visualDurationSeconds: visual.analysis.durationSeconds ?? 0,
            audioDurationSeconds: audio.analysis.durationSeconds ?? 0,
            width: visual.analysis.width,
            height: visual.analysis.height,
            audioWidth: audio.analysis.width,
            audioHeight: audio.analysis.height,
            frameRate: visual.analysis.averageFrameRate ?? visual.analysis.nominalFrameRate,
            audioFrameRate: audio.analysis.averageFrameRate ?? audio.analysis.nominalFrameRate,
            pairingBasis: "manual",
            roleConfirmed: false,
          }];
        }
        setSourceMode("paired");
      } else {
        throw new Error(t("autoEdit.singleSourceOnly"));
      }

      onChange({ ...value, sources });
      onPrimarySource(sources[0].visualPath);
      if (!outputExoPath || !resumeCheckpoint) {
        onOutputExoPath(defaultAutoEditExoPath(sources[0].visualPath));
      }
      onResumeCheckpoint("");
      setMatchedCheckpoint(null);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setBusy(false);
    }
  }

  async function chooseVideos() {
    if (locked) return;
    if (sourceMode === "single") {
      const file = await window.subtitler.chooseInputFile(source?.visualPath);
      if (file) await selectFiles([file]);
    } else {
      const files = await window.subtitler.chooseInputFiles(source?.visualPath);
      if (files?.length) await selectFiles(files);
    }
  }

  function handleDrop(event: DragEvent<HTMLElement>) {
    event.preventDefault();
    if (locked) return;
    const dropped = Array.from(event.dataTransfer.files)
      .map((file) => window.subtitler.filePath(file))
      .filter(Boolean);
    if (dropped.length) void selectFiles(dropped);
  }

  function updateSource(next: EditorialSourceSelection | null) {
    const sources = next ? [next] : [];
    onChange({ ...value, sources });
    onPrimarySource(next?.visualPath ?? "");
    if (!next) {
      onResumeCheckpoint("");
      setMatchedCheckpoint(null);
    }
  }

  function swapPairedRoles() {
    if (!source || source.mode !== "paired") return;
    const swapped = setPairedAudioRole(source, source.visualPath);
    updateSource(swapped);
    onOutputExoPath(defaultAutoEditExoPath(swapped.visualPath));
  }

  function confirmFacecamPath(facecamPath: string) {
    if (!source || source.mode !== "paired") return;
    const updated = setPairedAudioRole(source, facecamPath);
    updateSource(updated);
    onOutputExoPath(defaultAutoEditExoPath(updated.visualPath));
  }

  async function pickGame(title: string) {
    const normalized = title.trim();
    if (!normalized) return;
    onTitle(normalized);
    setGameMenuOpen(false);
    try {
      const remembered = await window.subtitler.rememberEditorialGame(normalized);
      setGames((items) => [remembered, ...items.filter((item) => item.title.toLowerCase() !== remembered.title.toLowerCase())]);
    } catch {
      // Remember list is best-effort.
    }
  }

  async function browseOutputExo() {
    if (locked) return;
    const picked = await window.subtitler.chooseOutputFile(outputExoPath || (source ? defaultAutoEditExoPath(source.visualPath) : undefined));
    if (picked) onOutputExoPath(picked);
  }

  async function loadCheckpoint(checkpointPath: string) {
    if (locked) return;
    setBusy(true);
    setError("");
    try {
      const inspection = await window.subtitler.inspectEditorialCheckpoint(
        checkpointPath,
        value.sources.length ? value.sources : undefined,
      );
      if (inspection.project_request) {
        onChange(inspection.project_request);
        if (inspection.project_request.sources[0]) {
          onPrimarySource(inspection.project_request.sources[0].visualPath);
          setSourceMode(inspection.project_request.sources[0].mode);
        }
      }
      if (inspection.auto_edit?.output) {
        onOutputExoPath(inspection.auto_edit.output);
      }
      if (inspection.auto_edit?.stages) {
        setResumeStages(inspection.auto_edit.stages);
      }
      onResumeCheckpoint(checkpointPath);
      setMatchedCheckpoint(null);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setBusy(false);
    }
  }

  async function browseCheckpoint() {
    if (locked) return;
    const picked = await window.subtitler.chooseFile();
    if (!picked) return;
    await loadCheckpoint(picked);
    const list = await window.subtitler.listEditorialCheckpoints().catch(() => checkpoints);
    setCheckpoints(list);
  }

  async function removeCheckpoint(checkpointPath: string) {
    await window.subtitler.removeEditorialCheckpoint(checkpointPath);
    setCheckpoints((items) => items.filter((item) => item.path !== checkpointPath));
    if (resumeCheckpoint === checkpointPath) onResumeCheckpoint("");
  }

  const filteredGames = useMemo(() => {
    const q = value.titleOrGame.trim().toLowerCase();
    if (!q) return games;
    return games.filter((item) => item.title.toLowerCase().includes(q));
  }, [games, value.titleOrGame]);

  const exactGameMatch = games.some((item) => item.title.toLowerCase() === value.titleOrGame.trim().toLowerCase());

  const mergedStages = useMemo(() => {
    const combined: AutoEditStageMap = { ...resumeStages, ...stageProgress };
    return Object.entries(combined);
  }, [resumeStages, stageProgress]);

  const pausedCheckpoint = activeCheckpoint || resumeCheckpoint;
  const providerEntries = PROVIDER_ORDER.map(({ key, label }) => {
    const info = preflight?.providers?.[key];
    const ready = info?.status === "ready" || info?.status === "ok";
    return { key, label, ready, detail: info?.detail ?? "", remediation: info?.remediation ?? "" };
  });
  const readyCount = providerEntries.filter((provider) => provider.ready).length;
  const running = runState === "running";
  const canResumePaused = runState === "paused" && Boolean(pausedCheckpoint);

  let footMessage: { tone: "muted" | "warn" | "ok"; text: string } | null = null;
  if (running) footMessage = null;
  else if (runState === "paused") footMessage = { tone: "warn", text: t("autoEdit.pausedDetail") };
  else if (!canRun && blockedReason) footMessage = { tone: "warn", text: blockedReason };
  else if (canRun) footMessage = { tone: "ok", text: t("autoEdit.ready") };

  return (
    <section className="ae-shell" data-state={runState} aria-label={t("autoEdit.title")} onDragOver={(event) => event.preventDefault()} onDrop={handleDrop}>
      <header className="ae-head">
        <div className="ae-head-l">
          <h1 className="ae-title">{t("autoEdit.title")}</h1>
          <button type="button" className="ae-crumb" onClick={() => onOpenProject("recordings")} title={t("autoEdit.projectRecordings")}>
            <span className="ae-crumb-project">{projectName || t("autoEdit.noProject")}</span>
            <span className="ae-crumb-sep" aria-hidden="true">/</span>
            <b className="ae-crumb-recording">{source ? basename(source.visualPath) : t("autoEdit.noSource")}</b>
          </button>
        </div>
        <button type="button" className="ae-btn subtle" onClick={() => onOpenProject("history")}>
          <History size={13} /> {t("autoEdit.history")} <span className="ae-count">{historyCount}</span>
        </button>
        <span className={`ae-progress-line${running ? " running" : runState === "succeeded" ? " done" : ""}`} aria-hidden="true" />
      </header>

      <div className="ae-body">
        <div className="ae-setup">
          <div className="ae-lockable">
            <AutoEditSourceCard
              source={source}
              sourceMode={sourceMode}
              locked={locked}
              busy={busy}
              recordingIndex={recordingIndex}
              recordingCount={recordingCount}
              onSourceMode={setSourceMode}
              onChoose={() => void chooseVideos()}
              onClear={() => updateSource(null)}
              onSwap={swapPairedRoles}
              onConfirmFacecam={confirmFacecamPath}
              onPreviousRecording={onPreviousRecording}
              onNextRecording={onNextRecording}
              onOpenRecordings={() => onOpenProject("recordings")}
            />

            {/* Session: game combobox & output .exo */}
            <section className="ae-section" aria-label={t("autoEdit.sessionSection")}>
              <div className="ae-section-head"><span className="ae-kicker">{t("autoEdit.sessionSection")}</span></div>
              <div className="ae-fields">
                <div className="field-group" ref={gameBoxRef}>
                  <label htmlFor="auto-edit-game-input">{t("autoEdit.gameLabel")}</label>
                  <div className="editorial-game-picker">
                    <input
                      id="auto-edit-game-input"
                      value={value.titleOrGame}
                      disabled={locked}
                      placeholder={t("autoEdit.gamePlaceholder")}
                      onFocus={() => setGameMenuOpen(true)}
                      onChange={(event) => {
                        onTitle(event.target.value);
                        setGameMenuOpen(true);
                      }}
                      onKeyDown={(event) => {
                        if (event.key === "Enter" && value.titleOrGame.trim()) {
                          event.preventDefault();
                          void pickGame(value.titleOrGame);
                        } else if (event.key === "Escape") {
                          setGameMenuOpen(false);
                        }
                      }}
                    />
                    {gameMenuOpen && (filteredGames.length > 0 || (value.titleOrGame.trim() && !exactGameMatch)) && (
                      <div className="editorial-game-menu" role="listbox">
                        <div className="editorial-game-options">
                          {filteredGames.map((game) => (
                            <button key={game.title} type="button" onClick={() => void pickGame(game.title)}>
                              <span>{game.title}</span>
                              <small>{game.revision > 0 ? `rev ${game.revision}` : ""}</small>
                            </button>
                          ))}
                          {value.titleOrGame.trim() && !exactGameMatch && (
                            <button type="button" onClick={() => void pickGame(value.titleOrGame)}>
                              <span>{t("autoEdit.addGame", { title: value.titleOrGame.trim() })}</span>
                            </button>
                          )}
                        </div>
                      </div>
                    )}
                  </div>
                </div>

                <div className="field-group">
                  <label htmlFor="auto-edit-output-input">{t("autoEdit.outputLabel")}</label>
                  <div className="ae-input-row">
                    <input
                      id="auto-edit-output-input"
                      value={outputExoPath}
                      disabled={locked || Boolean(resumeCheckpoint)}
                      placeholder={t("autoEdit.outputPlaceholder")}
                      onChange={(event) => onOutputExoPath(event.target.value)}
                    />
                    <button
                      type="button"
                      className="ae-btn subtle"
                      disabled={locked || Boolean(resumeCheckpoint)}
                      title={t("autoEdit.browseOutput")}
                      onClick={() => void browseOutputExo()}
                    >
                      <FolderOpen size={13} /> {t("autoEdit.browseOutput")}
                    </button>
                  </div>
                </div>
              </div>
            </section>

            {/* Checkpoint resume & past runs */}
            <section className="ae-section" aria-label={t("autoEdit.checkpointSection")}>
              {resumeCheckpoint && (
                <div className="ae-callout accent">
                  <span className="ae-callout-text">
                    <strong>{t("autoEdit.resumeActive")}</strong>
                    <small title={resumeCheckpoint}>{resumeCheckpoint}</small>
                  </span>
                  <button type="button" className="ae-btn subtle" disabled={locked} onClick={() => onResumeCheckpoint("")}>
                    {t("autoEdit.startFresh")}
                  </button>
                </div>
              )}

              {!resumeCheckpoint && matchedCheckpoint && (
                <div className="ae-callout">
                  <span className="ae-callout-text">
                    <strong>{t("autoEdit.resumeMatch")}</strong>
                    <small title={matchedCheckpoint.path}>{matchedCheckpoint.path}</small>
                  </span>
                  <div className="ae-callout-actions">
                    <button type="button" className="ae-btn accent" disabled={locked} onClick={() => void loadCheckpoint(matchedCheckpoint.path)}>
                      {t("autoEdit.resumeButton")}
                    </button>
                    <button type="button" className="ae-btn subtle" disabled={locked} onClick={() => setMatchedCheckpoint(null)}>
                      {t("autoEdit.startFresh")}
                    </button>
                  </div>
                </div>
              )}

              <div className="ae-section-head">
                <button
                  type="button"
                  className="ae-disclosure"
                  aria-expanded={pastRunsOpen}
                  onClick={() => setPastRunsOpen((open) => !open)}
                >
                  {pastRunsOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                  <span className="ae-kicker">{t("autoEdit.pastRuns", { count: checkpoints.length })}</span>
                </button>
                <button type="button" className="ghost-link" disabled={locked} onClick={() => void browseCheckpoint()}>
                  <FolderOpen size={13} /> {t("autoEdit.browseCheckpoint")}
                </button>
              </div>

              {pastRunsOpen && (
                <div className="ae-past-runs">
                  {checkpoints.length === 0 ? (
                    <p className="ae-muted-note">{t("autoEdit.noPastRuns")}</p>
                  ) : (
                    checkpoints.map((item) => (
                      <div key={item.path} className={`ae-past-run${resumeCheckpoint === item.path ? " active" : ""}`}>
                        <div className="ae-past-run-meta">
                          <strong>{item.title || basename(item.path)}</strong>
                          <small title={item.path}>{item.status} · {item.updatedAtUtc.slice(0, 16).replace("T", " ")}</small>
                        </div>
                        <button type="button" className="ghost-link" disabled={locked} onClick={() => void loadCheckpoint(item.path)}>
                          {t("autoEdit.resumeButton")}
                        </button>
                        <button
                          type="button"
                          className="ghost-icon sm"
                          disabled={locked}
                          title={t("autoEdit.removeCheckpoint")}
                          aria-label={t("autoEdit.removeCheckpoint")}
                          onClick={() => void removeCheckpoint(item.path)}
                        >
                          <Trash2 size={13} />
                        </button>
                      </div>
                    ))
                  )}
                </div>
              )}
            </section>
          </div>

          {/* Preflight: provider readiness + inline Fix setup drawer */}
          <section className="ae-section ae-preflight" aria-label={t("autoEdit.preflightSection")}>
            <div className="ae-section-head">
              <span className="ae-kicker">{t("autoEdit.preflightSection")}</span>
              <span className={`ae-tag ${preflight ? (preflight.ready ? "ok" : "warn") : ""}`}>
                {checkingPreflight ? t("autoEdit.checking") : t("autoEdit.preflightCount", { ready: readyCount, total: providerEntries.length })}
              </span>
            </div>
            <div className="ae-preflight-row">
              <div className="ae-providers">
                {providerEntries.map((provider) => (
                  <button
                    key={provider.key}
                    type="button"
                    className={`ae-provider ${checkingPreflight || !preflight ? "pending" : provider.ready ? "ready" : "issue"}`}
                    title={provider.detail || provider.remediation || provider.label}
                    onClick={() => setFixOpen((open) => !open)}
                  >
                    {checkingPreflight ? <LoaderCircle size={11} className="spin" /> : <i aria-hidden="true" />}
                    <span>{provider.label}</span>
                  </button>
                ))}
              </div>
              <div className="ae-preflight-actions">
                <button type="button" className="ghost-link" onClick={() => setFixOpen((open) => !open)}>
                  {fixOpen ? t("autoEdit.hideFix") : t("autoEdit.fixSetup")}
                </button>
                <button type="button" className="ghost-link" disabled={checkingPreflight} onClick={() => void runPreflight()}>
                  <RefreshCw size={12} className={checkingPreflight ? "spin" : ""} />
                  {checkingPreflight ? t("autoEdit.checking") : t("autoEdit.recheck")}
                </button>
              </div>
            </div>
            <p className="ae-billing"><ShieldCheck size={12} aria-hidden="true" /> {t("autoEdit.noOpenAiBilling")}</p>

            {preflightError && <div className="field-error" role="alert">{preflightError}</div>}

            {fixOpen && (
              <div className="auto-edit-fix-panel">
                <div className="auto-edit-fix-block">
                  <div className="codex-command-header">
                    <strong>{t("autoEdit.codexFixTitle")}</strong>
                    <button type="button" onClick={() => void copyCodexCommand()}>
                      {copiedCodex ? <Check size={13} /> : <Copy size={13} />}
                      {copiedCodex ? t("settings.codex.copied") : t("settings.codex.copy")}
                    </button>
                  </div>
                  <pre className="codex-command-code"><code>{codexCommand}</code></pre>
                </div>

                <div className="auto-edit-fix-block">
                  <strong>{t("autoEdit.keysFixTitle")}</strong>
                  <div className="api-key-list">
                    <MaskedKeyRow
                      envKey="DASHSCOPE_API_KEY"
                      description={t("settings.apiKeys.dashscopeDesc")}
                      envFile={envFile}
                      present={Boolean(envStatus.keysPresent.DASHSCOPE_API_KEY)}
                      disabled={disabled}
                      onEnvStatusUpdated={(status) => {
                        onEnvStatusUpdated(status);
                        void runPreflight();
                      }}
                      onError={setError}
                    />
                    <MaskedKeyRow
                      envKey="PERPLEXITY_API_KEY"
                      description={t("settings.apiKeys.perplexityDesc")}
                      envFile={envFile}
                      present={Boolean(envStatus.keysPresent.PERPLEXITY_API_KEY)}
                      disabled={disabled}
                      onEnvStatusUpdated={(status) => {
                        onEnvStatusUpdated(status);
                        void runPreflight();
                      }}
                      onError={setError}
                    />
                  </div>
                </div>

                {preflight && !providerEntries.find((p) => p.key === "ffmpeg")?.ready && (
                  <div className="auto-edit-fix-row">
                    <span>
                      <strong>{t("autoEdit.ffmpegFixTitle")}:</strong>{" "}
                      {providerEntries.find((p) => p.key === "ffmpeg")?.detail || t("setupGuide.missing")}
                    </span>
                    <button type="button" onClick={onOpenRuntimeSettings}>
                      {t("autoEdit.openRuntimeSettings")}
                    </button>
                  </div>
                )}
              </div>
            )}
          </section>

          {error && <div className="field-error ae-error" role="alert">{error}</div>}
        </div>

        <AutoEditPipelineRail
          stages={mergedStages}
          runState={runState}
          completedOutputs={completedOutputs}
          logs={logs}
          onClearLogs={onClearLogs}
        />
      </div>

      <footer className="ae-foot">
        <div className="ae-foot-status">
          <StatusBadge state={runState} />
          <span className="ae-elapsed">{elapsed}</span>
          {footMessage && <span className={`ae-foot-message tone-${footMessage.tone}`} title={footMessage.text}>{footMessage.text}</span>}
          {!running && !canRun && blockedReason && runState !== "paused" && onConfigure && (
            <button type="button" className="ghost-link" onClick={onConfigure}>{t("run.openSettings")}</button>
          )}
        </div>
        <div className="ae-foot-actions">
          {running ? (
            <button type="button" className="ae-btn subtle ae-cta" title={t("autoEdit.pauseHint")} onClick={onCancel}>
              <Pause size={14} /> {t("autoEdit.pause")}
            </button>
          ) : canResumePaused ? (
            <button type="button" className="primary ae-cta" onClick={() => onResumePausedRun(pausedCheckpoint)}>
              <Play size={14} /> {t("autoEdit.resumePaused")}
            </button>
          ) : (
            <button type="button" className="primary ae-cta" disabled={!canRun} onClick={onRun}>
              <Play size={14} /> {resumeCheckpoint ? t("autoEdit.runFromCheckpoint") : t("run.start")}
            </button>
          )}
        </div>
      </footer>
    </section>
  );
}

export default memo(AutoEditPanel);
