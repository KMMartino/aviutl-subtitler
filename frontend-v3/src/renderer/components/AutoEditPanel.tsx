import {
  AlertTriangle,
  ArrowLeftRight,
  Check,
  CheckCircle,
  ChevronDown,
  ChevronRight,
  Copy,
  FilePlus2,
  FolderOpen,
  History,
  LoaderCircle,
  PauseCircle,
  Play,
  RefreshCw,
  ShieldCheck,
  Trash2,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from "react";
import { buildEditorialSources, setPairedAudioRole, type EditorialMediaCandidate } from "../lib/editorialPairing";
import { buildCodexLoginCommand, defaultAutoEditExoPath } from "../lib/coreSetup";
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
import { useI18n } from "../i18n";

export type AutoEditStageMap = Record<string, "pending" | "running" | "complete" | "reused" | "blocked">;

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
  onChange(value: EditorialProjectRequest): void;
  onPrimarySource(path: string): void;
  onOutputExoPath(path: string): void;
  onResumeCheckpoint(path: string): void;
  onResumePausedRun(checkpointPath: string): void;
  onPreflightChange(result: AutoEditPreflightResult | null): void;
  onEnvStatusUpdated(status: EnvStatus): void;
  onOpenRuntimeSettings(): void;
};

const PROVIDER_ORDER = [
  { key: "codex", label: "Codex" },
  { key: "qwen", label: "Qwen" },
  { key: "perplexity", label: "Perplexity" },
  { key: "ffmpeg", label: "FFmpeg" },
] as const;

export default function AutoEditPanel({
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
  onChange,
  onPrimarySource,
  onOutputExoPath,
  onResumeCheckpoint,
  onResumePausedRun,
  onPreflightChange,
  onEnvStatusUpdated,
  onOpenRuntimeSettings,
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
    void window.subtitler.listEditorialCheckpoints().then((items) => {
      if (active) setCheckpoints(items);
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
      const candidates: EditorialMediaCandidate[] = [];
      const unique = Array.from(new Set(paths.filter(Boolean)));
      for (const filePath of unique) {
        const analysis = await window.subtitler.analyzeMedia(filePath);
        if (!analysis.videoCodec || analysis.durationSeconds === null || analysis.durationSeconds <= 0) {
          throw new Error(t("editorial.badVideo", { path: filePath }));
        }
        candidates.push({ path: filePath, analysis });
      }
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

      try {
        const found = await window.subtitler.findEditorialCheckpoint(sources);
        if (found) {
          setMatchedCheckpoint(found);
          const list = await window.subtitler.listEditorialCheckpoints();
          setCheckpoints(list);
        }
      } catch {
        // Non-fatal: checkpoint matching is optional.
      }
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
    onChange({ ...value, titleOrGame: normalized });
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

  return (
    <section className="panel auto-edit-panel" onDragOver={(event) => event.preventDefault()} onDrop={handleDrop}>
      {/* Header + Billing reassurance */}
      <div className="auto-edit-head">
        <div>
          <div className="panel-title">{t("autoEdit.title")}</div>
          <p className="field-help">{t("autoEdit.subtitle")}</p>
        </div>
        <span className="auto-edit-billing-badge">
          <ShieldCheck size={14} />
          <span>{t("autoEdit.noOpenAiBilling")}</span>
        </span>
      </div>

      {/* Compact 4-provider readiness strip */}
      <div className="auto-edit-readiness">
        <div className="auto-edit-readiness-bar">
          <div className="auto-edit-provider-pills">
            {providerEntries.map((provider) => (
              <button
                key={provider.key}
                type="button"
                className={`provider-pill ${preflight ? (provider.ready ? "ready" : "issue") : "pending"}`}
                title={provider.detail || provider.remediation || provider.label}
                onClick={() => setFixOpen((open) => !open)}
              >
                {checkingPreflight ? (
                  <LoaderCircle size={13} className="spin" />
                ) : preflight && provider.ready ? (
                  <CheckCircle size={13} />
                ) : (
                  <AlertTriangle size={13} />
                )}
                <span>{provider.label}</span>
              </button>
            ))}
          </div>
          <div className="auto-edit-readiness-actions">
            <button type="button" onClick={() => setFixOpen((open) => !open)}>
              {fixOpen ? t("autoEdit.hideFix") : t("autoEdit.fixSetup")}
            </button>
            <button type="button" disabled={checkingPreflight} onClick={() => void runPreflight()}>
              <RefreshCw size={14} className={checkingPreflight ? "spin" : ""} />
              {checkingPreflight ? t("autoEdit.checking") : t("autoEdit.recheck")}
            </button>
          </div>
        </div>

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
      </div>

      {/* Paused banner (exit code 2 -> paused, not error) */}
      {runState === "paused" && (
        <div className="auto-edit-paused-banner" role="status">
          <div className="auto-edit-paused-copy">
            <PauseCircle size={18} />
            <div>
              <strong>{t("autoEdit.pausedTitle")}</strong>
              <p>{t("autoEdit.pausedDetail")}</p>
            </div>
          </div>
          {pausedCheckpoint && (
            <button
              type="button"
              className="primary"
              onClick={() => onResumePausedRun(pausedCheckpoint)}
            >
              <Play size={15} /> {t("autoEdit.resumePaused")}
            </button>
          )}
        </div>
      )}

      {/* Completed outputs */}
      {completedOutputs?.exo_path && runState === "succeeded" && (
        <div className="auto-edit-complete-banner" role="status">
          <div>
            <strong>{t("autoEdit.completeTitle")}</strong>
            <small>{completedOutputs.exo_path}</small>
            {completedOutputs.narration_exo_paths && completedOutputs.narration_exo_paths.length > 0 && (
              <small>{t("autoEdit.narrationFiles", { count: completedOutputs.narration_exo_paths.length })}</small>
            )}
          </div>
          <button type="button" onClick={() => void window.subtitler.showItemInFolder(completedOutputs.exo_path!)}>
            <FolderOpen size={15} /> {t("autoEdit.showExo")}
          </button>
        </div>
      )}

      <hr className="section-divider" />

      {/* Recording Source (Single-Pair or Single Video) */}
      <div className="auto-edit-section">
        <div className="auto-edit-section-head">
          <strong>{t("autoEdit.sourceSection")}</strong>
          <div className="segmented auto-edit-mode-toggle" role="group" aria-label={t("autoEdit.sourceSection")}>
            <button
              type="button"
              className={sourceMode === "paired" ? "active" : ""}
              disabled={locked}
              onClick={() => setSourceMode("paired")}
            >
              {t("autoEdit.modePair")}
            </button>
            <button
              type="button"
              className={sourceMode === "single" ? "active" : ""}
              disabled={locked}
              onClick={() => setSourceMode("single")}
            >
              {t("autoEdit.modeSingle")}
            </button>
          </div>
        </div>

        {!source ? (
          <div className="editorial-drop-zone">
            <FilePlus2 size={24} />
            <span>{t("autoEdit.dropHint")}</span>
            <button type="button" disabled={locked} onClick={() => void chooseVideos()}>
              {busy ? <LoaderCircle className="spin" size={15} /> : <FilePlus2 size={15} />}
              {sourceMode === "paired" ? t("autoEdit.pickPair") : t("autoEdit.pickSingle")}
            </button>
          </div>
        ) : (
          <div className="auto-edit-source-summary">
            <div className="auto-edit-source-files">
              <div className="auto-edit-role-line">
                <span className="auto-edit-role-tag">{t("autoEdit.gameplayLabel")}</span>
                <strong title={source.visualPath}>{basename(source.visualPath)}</strong>
                <small>{formatMinutes(source.visualDurationSeconds || source.durationSeconds)}</small>
              </div>
              {source.mode === "paired" && (
                <div className="auto-edit-role-line">
                  <span className="auto-edit-role-tag">{t("autoEdit.facecamLabel")}</span>
                  <strong title={source.audioPath}>{basename(source.audioPath)}</strong>
                  <small>{formatMinutes(source.audioDurationSeconds || source.durationSeconds)}</small>
                </div>
              )}
            </div>

            {source.mode === "paired" && !source.roleConfirmed && (
              <div className="editorial-role-prompt">
                <span>{t("autoEdit.confirmRoles")}</span>
                <select
                  aria-label={t("autoEdit.confirmRoles")}
                  disabled={locked}
                  value=""
                  onChange={(event) => confirmFacecamPath(event.target.value)}
                >
                  <option value="" disabled>{t("editorial.selectFacecam")}</option>
                  {[source.audioPath, source.visualPath].map((filePath) => (
                    <option key={filePath} value={filePath}>{basename(filePath)}</option>
                  ))}
                </select>
              </div>
            )}

            <div className="button-row">
              {source.mode === "paired" && (
                <button type="button" disabled={locked} onClick={swapPairedRoles}>
                  <ArrowLeftRight size={14} /> {t("autoEdit.swapRoles")}
                </button>
              )}
              <button type="button" disabled={locked} onClick={() => void chooseVideos()}>
                <FilePlus2 size={14} /> {sourceMode === "paired" ? t("autoEdit.pickPair") : t("autoEdit.pickSingle")}
              </button>
              <button type="button" disabled={locked} onClick={() => updateSource(null)}>
                <X size={14} /> {t("autoEdit.clearSource")}
              </button>
            </div>
          </div>
        )}
      </div>

      <hr className="section-divider" />

      {/* Game Title Combobox & Output .exo path */}
      <div className="auto-edit-grid">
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
                onChange({ ...value, titleOrGame: event.target.value });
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
          <div className="row">
            <input
              id="auto-edit-output-input"
              value={outputExoPath}
              disabled={locked || Boolean(resumeCheckpoint)}
              placeholder={t("autoEdit.outputPlaceholder")}
              onChange={(event) => onOutputExoPath(event.target.value)}
            />
            <button
              type="button"
              className="icon-button"
              disabled={locked || Boolean(resumeCheckpoint)}
              title={t("autoEdit.browseOutput")}
              onClick={() => void browseOutputExo()}
            >
              <FolderOpen size={16} />
            </button>
          </div>
        </div>
      </div>

      {/* Live Stage Progress */}
      {mergedStages.length > 0 && (
        <>
          <hr className="section-divider" />
          <div className="auto-edit-section">
            <strong>{t("autoEdit.progressSection")}</strong>
            <div className="auto-edit-stages">
              {mergedStages.map(([stage, status]) => (
                <span key={stage} className={`stage-pill stage-${status}`}>
                  {status === "running" && <LoaderCircle size={12} className="spin" />}
                  {(status === "complete" || status === "reused") && <CheckCircle size={12} />}
                  {status === "blocked" && <AlertTriangle size={12} />}
                  <span>{stage.replaceAll("_", " ")}</span>
                </span>
              ))}
            </div>
          </div>
        </>
      )}

      <hr className="section-divider" />

      {/* Inline Checkpoint Resume & Past Runs */}
      <div className="auto-edit-section">
        {resumeCheckpoint && (
          <div className="editorial-resume-row">
            <span>
              <strong>{t("autoEdit.resumeActive")}</strong>
              <small title={resumeCheckpoint}>{resumeCheckpoint}</small>
            </span>
            <button type="button" disabled={locked} onClick={() => onResumeCheckpoint("")}>
              {t("autoEdit.startFresh")}
            </button>
          </div>
        )}

        {!resumeCheckpoint && matchedCheckpoint && (
          <div className="editorial-reuse-offer">
            <div>
              <strong>{t("autoEdit.resumeMatch")}</strong>
              <small title={matchedCheckpoint.path}>{matchedCheckpoint.path}</small>
            </div>
            <div className="button-row">
              <button type="button" className="primary-inline" disabled={locked} onClick={() => void loadCheckpoint(matchedCheckpoint.path)}>
                {t("autoEdit.resumeButton")}
              </button>
              <button type="button" disabled={locked} onClick={() => setMatchedCheckpoint(null)}>
                {t("autoEdit.startFresh")}
              </button>
            </div>
          </div>
        )}

        <div className="auto-edit-past-runs-head">
          <button
            type="button"
            className="auto-edit-disclosure"
            aria-expanded={pastRunsOpen}
            onClick={() => setPastRunsOpen((open) => !open)}
          >
            {pastRunsOpen ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
            <History size={15} />
            <span>{t("autoEdit.pastRuns", { count: checkpoints.length })}</span>
          </button>
          <button type="button" disabled={locked} onClick={() => void browseCheckpoint()}>
            <FolderOpen size={14} /> {t("autoEdit.browseCheckpoint")}
          </button>
        </div>

        {pastRunsOpen && (
          <div className="auto-edit-past-runs">
            {checkpoints.length === 0 ? (
              <p className="field-help">{t("autoEdit.noPastRuns")}</p>
            ) : (
              checkpoints.map((item) => (
                <div key={item.path} className={`auto-edit-checkpoint-item${resumeCheckpoint === item.path ? " active" : ""}`}>
                  <div className="auto-edit-checkpoint-meta">
                    <strong>{item.title || basename(item.path)}</strong>
                    <small title={item.path}>{item.status} · {item.updatedAtUtc.slice(0, 16).replace("T", " ")}</small>
                  </div>
                  <div className="button-row">
                    <button type="button" disabled={locked} onClick={() => void loadCheckpoint(item.path)}>
                      {t("autoEdit.resumeButton")}
                    </button>
                    <button
                      type="button"
                      className="icon-button"
                      disabled={locked}
                      title={t("autoEdit.removeCheckpoint")}
                      aria-label={t("autoEdit.removeCheckpoint")}
                      onClick={() => void removeCheckpoint(item.path)}
                    >
                      <Trash2 size={14} />
                    </button>
                  </div>
                </div>
              ))
            )}
          </div>
        )}
      </div>

      {error && <div className="field-error" role="alert">{error}</div>}
    </section>
  );
}

function basename(filePath: string): string {
  return filePath.split(/[\\/]/).pop() ?? filePath;
}

function formatMinutes(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return "";
  const mins = Math.round(seconds / 60);
  return mins >= 60 ? `${Math.floor(mins / 60)}h ${mins % 60}m` : `${mins} min`;
}
