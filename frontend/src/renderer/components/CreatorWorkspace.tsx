import { ArrowUp, ArrowLeftRight, ChevronRight, FilePlus2, Film, FolderOpen, FolderOutput, Link2, MoreHorizontal, Plus, Trash2, X } from "lucide-react";
import { useI18n } from "../i18n";
import { memo, useEffect, useRef, useState } from "react";
import type { CreatorProject, ProjectCatalog, ProjectResult, TranscriptPreview } from "../../shared/creatorProject";
import { projectSourceRevision } from "../../shared/creatorProject";
import { buildEditorialSources, pairEditorialRecording, setPairedAudioRole } from "../lib/editorialPairing";
import type { EditorialSourceSelection } from "../lib/types";
import { basenameWithoutExt, dirname, joinPath } from "../lib/paths";
import { PROJECT_DRAWER_ID } from "./Sidebar";

export type ProjectDrawerSection = "recordings" | "history";

type Props = {
  open: boolean;
  /** Section to bring into view when the drawer opens. */
  focusSection?: ProjectDrawerSection | null;
  project: CreatorProject | null;
  suggestedName?: string;
  disabled: boolean;
  selectedRecording: string;
  onClose(): void;
  onResume(result: ProjectResult): Promise<void>;
  onBusyChange(busy: boolean): void;
  onProject(project: CreatorProject | null): void;
  onSelect(id: string, source: EditorialSourceSelection): void;
};

const fileName = (path: string) => path.split(/[\\/]/).pop() ?? path;

function CreatorWorkspace({ open, focusSection = null, project, suggestedName, disabled, selectedRecording, onClose, onProject, onSelect, onBusyChange, onResume }: Props) {
  const { t, locale } = useI18n();
  const [catalog, setCatalog] = useState<ProjectCatalog | null>(null);
  const transcriptDialog = useRef<HTMLDialogElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const recordingsRef = useRef<HTMLElement>(null);
  const historyRef = useRef<HTMLElement>(null);
  const [transcript, setTranscript] = useState<TranscriptPreview | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState(project?.name ?? "");
  const [menuOpen, setMenuOpen] = useState(false);
  const [flash, setFlash] = useState<ProjectDrawerSection | null>(null);
  const [pairGameplay, setPairGameplay] = useState("");
  useEffect(() => { if (!open) return; void window.subtitler.projectCatalog().then(setCatalog).catch((error: unknown) => setError(String(error))); }, [open, project?.directory]);
  useEffect(() => { if (transcript && !transcriptDialog.current?.open) transcriptDialog.current?.showModal(); }, [transcript]);
  useEffect(() => { onBusyChange(busy); return () => onBusyChange(false); }, [busy, onBusyChange]);
  useEffect(() => { setName(project?.name ?? ""); }, [project?.name]);
  useEffect(() => { if (!open) setMenuOpen(false); }, [open]);

  // Focus and bring the requested section into view whenever the drawer opens.
  useEffect(() => {
    if (!open) return;
    closeButton.current?.focus({ preventScroll: true });
    const target = focusSection === "history" ? historyRef.current : focusSection === "recordings" ? recordingsRef.current : null;
    if (!target || !focusSection) return;
    target.scrollIntoView?.({ block: "start", behavior: "smooth" });
    setFlash(focusSection);
    const timer = window.setTimeout(() => setFlash(null), 900);
    return () => window.clearTimeout(timer);
  }, [open, focusSection]);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || transcriptDialog.current?.open) return;
      if (menuOpen) { setMenuOpen(false); return; }
      onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open, menuOpen, onClose]);

  useEffect(() => {
    if (!menuOpen) return;
    const close = (event: MouseEvent) => { if (!menuRef.current?.contains(event.target as Node)) setMenuOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [menuOpen]);

  async function act(action: () => Promise<void>) {
    setBusy(true); setError("");
    try { await action(); } catch (error) { setError(error instanceof Error ? error.message : String(error)); }
    finally { setBusy(false); }
  }
  async function saveSources(sources: EditorialSourceSelection[]) {
    if (!project) return;
    const recordings = sources.map((source) => ({ id: project.recordings.find((recording) => recording.source.visualPath === source.visualPath)?.id ?? crypto.randomUUID(), source }));
    const updated = await window.subtitler.updateProject({ ...project, recordings });
    onProject(updated);
  }
  async function addSources() {
    const paths = await window.subtitler.chooseInputFiles();
    if (!paths?.length) return;
    const candidates = await Promise.all(paths.map(async (path, index) => ({ path, analysis: await window.subtitler.analyzeMedia(path, "drawer-" + index) })));
    const sources = buildEditorialSources(candidates);
    if (sources.some((source) => !source.roleConfirmed)) throw new Error(t("project.ambiguous"));
    await saveSources([...(project?.recordings.map((recording) => recording.source) ?? []), ...sources]);
  }
  const openExisting = () => act(async () => { const directory = await window.subtitler.chooseDirectory(); if (directory) onProject(await window.subtitler.openProject(directory)); });
  const locked = disabled || busy;
  if (!open && !busy) return <aside id={PROJECT_DRAWER_ID} className="project-drawer" aria-hidden="true" />;
  const recent = (catalog?.recent ?? []).filter((item) => item.directory !== project?.directory);
  const outputFolder = project
    ? project.outputDirectory || (project.recordings[0] ? joinPath(dirname(project.recordings[0].source.visualPath), basenameWithoutExt(project.recordings[0].source.visualPath)) : t("project.besideMedia"))
    : "";

  function resultRow(result: NonNullable<typeof project>["results"][number]) {
    const output = result.deliverablePath ?? result.outputPath;
    const stale = project && (result.sourceRevision !== projectSourceRevision(project, result.recordingId) || (result.workflow === "hosted-long-stream" && result.editorialRevision !== JSON.stringify(project.editorial)));
    return <div className="drawer-run" key={result.id}>
      <span className={`drawer-run-dot run-${result.status}`} aria-hidden="true" />
      <div className="drawer-run-body">
        <div className="drawer-run-line">
          <span className="drawer-run-title">{result.workflow === "hosted-long-stream" ? t("mode.long") : t("mode.short")} · <span className="drawer-run-status">{t(`project.${result.status}`)}</span>{stale ? <span className="drawer-run-stale"> · {t("project.stale")}</span> : null}</span>
          <time className="drawer-run-when" dateTime={result.createdAt}>{new Date(result.createdAt).toLocaleString(locale, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })}</time>
        </div>
        <div className="drawer-run-actions">
          {!result.kind && ["failed", "cancelled", "interrupted"].includes(result.status) && <button type="button" className="ghost-link" disabled={locked || Boolean(stale)} onClick={() => void act(async () => onResume(result))}>{t("project.resume")}</button>}
          <button type="button" className="ghost-link" disabled={result.status !== "complete"} onClick={() => void act(async () => {
            const file = result.workflow === "hosted-long-stream" ? output.replace(/\.json$/, ".exo") : output;
            const message = await window.subtitler.openPath(file); if (message) throw new Error(message);
          })}>{t("project.openResult")}</button>
          <button type="button" className="ghost-link" onClick={() => void window.subtitler.showItemInFolder(output)}>{t("project.files")}</button>
          {project && result.status === "complete" && <button type="button" className="ghost-link" disabled={locked} onClick={() => void act(async () => window.subtitler.showItemInFolder(await window.subtitler.exportProjectExo(project.directory, result.id)))}>{t("project.export")}</button>}
          {project && result.transcripts?.map((file, index) => <button type="button" className="ghost-link" key={file} onClick={() => void act(async () => setTranscript(await window.subtitler.projectTranscript(project.directory, result.id, file)))}>{t("project.transcript")}{result.transcripts!.length > 1 ? ` ${index + 1}` : ""}</button>)}
        </div>
      </div>
    </div>;
  }

  return <>
    <div className={`project-drawer-scrim${open ? " open" : ""}`} aria-hidden="true" onClick={onClose} />
    <aside
      id={PROJECT_DRAWER_ID}
      className={`project-drawer${open ? " open" : ""}`}
      role="dialog"
      aria-modal="false"
      aria-label={t("project.panel")}
      aria-hidden={!open}
    >
      <section className="creator-workspace" aria-label={t("project.workspace")}>
        {/* 1 · Current project header */}
        <header className="drawer-head">
          <div className="drawer-title-row">
            <div className="drawer-title">
              {project ? (
                <input
                  className="drawer-name-input"
                  aria-label={t("project.name")}
                  value={name}
                  disabled={locked}
                  onChange={(event) => setName(event.target.value)}
                  onKeyDown={(event) => { if (event.key === "Enter") event.currentTarget.blur(); }}
                  onBlur={() => { if (name.trim() && name !== project.name) void act(async () => onProject(await window.subtitler.updateProject({ ...project, name }))); }}
                />
              ) : (
                <strong className="drawer-name-empty">{t("sidebar.noProject")}</strong>
              )}
              <small className="drawer-path" title={project?.directory ?? catalog?.defaultDirectory}>{project?.directory ?? `${t("project.location")}: ${catalog?.defaultDirectory ?? "…"}`}</small>
            </div>
            {project && (
              <div className="drawer-menu-wrap" ref={menuRef}>
                <button type="button" className="ghost-icon" aria-label={t("project.moreActions")} aria-haspopup="menu" aria-expanded={menuOpen} onClick={() => setMenuOpen((value) => !value)}>
                  <MoreHorizontal size={15} />
                </button>
                {menuOpen && (
                  <div className="drawer-menu" role="menu">
                    <button type="button" role="menuitem" disabled={locked} onClick={() => { setMenuOpen(false); onProject(null); }}><X size={13} />{t("project.close")}</button>
                    <button type="button" role="menuitem" className="danger" disabled={locked} onClick={() => { setMenuOpen(false); void act(async () => { if (await window.subtitler.deleteProject(project.directory)) onProject(null); }); }}><Trash2 size={13} />{t("project.delete")}</button>
                  </div>
                )}
              </div>
            )}
            <button ref={closeButton} type="button" className="ghost-icon" aria-label={t("project.closePanel")} onClick={onClose}><X size={15} /></button>
          </div>

          {project ? (
            <div className="drawer-actions">
              <button type="button" className="drawer-btn" disabled={locked} onClick={() => void act(async () => onProject(await window.subtitler.createProject(t("project.untitled"))))}><Plus size={13} />{t("project.new")}</button>
              <button type="button" className="drawer-btn" disabled={locked} onClick={() => void openExisting()}><FolderOpen size={13} />{t("project.open")}</button>
              <button type="button" className="drawer-btn drawer-folder" onClick={() => void window.subtitler.openPath(project.directory)}><Film size={13} />{t("project.folder")}</button>
            </div>
          ) : (
            <div className="drawer-start">
              <p>{t("project.emptyStart")}</p>
              <input aria-label={t("project.name")} placeholder={suggestedName || t("project.newName")} value={name} onChange={(event) => setName(event.target.value)} />
              <div className="drawer-actions">
                <button type="button" className="drawer-btn primary-soft" disabled={locked} onClick={() => void act(async () => onProject(await window.subtitler.createProject(name || suggestedName || t("project.untitled"))))}><Plus size={13} />{t("project.new")}</button>
                <button type="button" className="drawer-btn" disabled={locked} onClick={() => void openExisting()}><FolderOpen size={13} />{t("project.open")}</button>
                <button type="button" className="drawer-btn drawer-secondary" disabled={locked} onClick={() => void act(async () => { const directory = await window.subtitler.chooseDirectory(); if (directory) onProject(await window.subtitler.createProject(name || suggestedName || t("project.untitled"), directory)); })}>{t("project.newLocation")}</button>
                <button type="button" className="drawer-btn drawer-secondary" disabled={locked} onClick={() => void act(async () => { const directory = await window.subtitler.chooseDirectory(); if (directory) setCatalog(await window.subtitler.setProjectDirectory(directory)); })}>{t("project.defaultLocation")}</button>
              </div>
            </div>
          )}
          {disabled && <p className="drawer-lock-note" role="status">{t("project.lockedWhileRunning")}</p>}
        </header>

        <div className="drawer-scroll">
          {/* 2 · Recordings attached to the current project */}
          {project && (
            <section ref={recordingsRef} className={`drawer-section${flash === "recordings" ? " flash" : ""}`} aria-label={t("project.recordingsTitle")} key={project.directory}>
              <div className="drawer-section-head">
                <span className="drawer-kicker">{t("project.recordingsTitle")} <span className="drawer-count">{project.recordings.length}</span></span>
                <div className="drawer-section-actions">
                  <button type="button" className="ghost-link" disabled={locked} onClick={() => void act(addSources)}><FilePlus2 size={13} />{t("project.addRecordings")}</button>
                  <button type="button" className="ghost-link" disabled={locked} onClick={() => void act(async () => { const selected = await window.subtitler.chooseInputFile(); if (selected) setPairGameplay(selected); })}><Link2 size={13} />{t("project.addPair")}</button>
                </div>
              </div>
              {pairGameplay && <div className="drawer-pairing">
                <small>{t("project.gameplay")}: <b>{fileName(pairGameplay)}</b></small>
                <button type="button" className="ghost-link" disabled={locked} onClick={() => void act(async () => {
                  const facecam = await window.subtitler.chooseInputFile(); if (!facecam) return;
                  const [gameAnalysis, faceAnalysis] = await Promise.all([window.subtitler.analyzeMedia(pairGameplay, "drawer-game"), window.subtitler.analyzeMedia(facecam, "drawer-face")]);
                  await saveSources([...project.recordings.map((recording) => recording.source), pairEditorialRecording({ path: pairGameplay, analysis: gameAnalysis }, { path: facecam, analysis: faceAnalysis })]); setPairGameplay("");
                })}>{t("project.chooseFace")}</button>
                <button type="button" className="ghost-link muted" onClick={() => setPairGameplay("")}>{t("project.cancelPair")}</button>
              </div>}
              {project.recordings.length > 0 && <small className="drawer-hint">{t("project.sessionOrder")}</small>}
              <div className="drawer-recordings">
                {project.recordings.map((recording, index) => {
                  const selected = selectedRecording === recording.id;
                  const paired = recording.source.mode === "paired";
                  const missing = Boolean(recording.mediaIdentity && Object.values(recording.mediaIdentity).some((identity) => identity === null));
                  return <div className={`drawer-recording${selected ? " selected" : ""}`} key={recording.id}>
                    <button type="button" className={`drawer-recording-main${selected ? " active" : ""}`} aria-pressed={selected} title={recording.source.visualPath} disabled={locked} onClick={() => onSelect(recording.id, recording.source)}>
                      <span className="drawer-recording-index">{index + 1}</span>
                      <span className="drawer-recording-info">
                        <span className="drawer-recording-name">{fileName(recording.source.visualPath)}</span>
                        <small>{paired ? t("project.paired", { name: fileName(recording.source.audioPath) }) : t("project.single")}</small>
                      </span>
                    </button>
                    <div className="drawer-recording-actions">
                      <button type="button" className="ghost-icon sm" disabled={locked || index === 0} aria-label={t("editorial.moveEarlier")} title={t("editorial.moveEarlier")} onClick={() => void act(async () => { const sources = project.recordings.map((item) => item.source); [sources[index - 1], sources[index]] = [sources[index], sources[index - 1]]; await saveSources(sources); })}><ArrowUp size={13} /></button>
                      <button type="button" className="ghost-icon sm" disabled={locked} aria-label={t("project.remove")} title={t("project.remove")} onClick={() => void act(async () => saveSources(project.recordings.filter((item) => item.id !== recording.id).map((item) => item.source)))}><Trash2 size={13} /></button>
                    </div>
                    {missing && <small className="drawer-recording-missing" role="alert">{t("project.missing")}</small>}
                    {paired && <div className="drawer-recording-speech">
                      <label>{t("project.speech")}
                        <select disabled={locked} value={recording.source.speechSource ?? "facecam"} onChange={(event) => { const speechSource = event.target.value as "facecam" | "gameplay"; void act(async () => saveSources(project.recordings.map((item) => item.id === recording.id ? { ...item.source, speechSource } : item.source))); }}>
                          <option value="facecam">{t("project.faceDefault")}</option>
                          <option value="gameplay">{t("project.gameplay")}</option>
                        </select>
                      </label>
                      <button type="button" className="ghost-link" disabled={locked} onClick={() => void act(async () => saveSources(project.recordings.map((item) => item.id === recording.id ? setPairedAudioRole(item.source, item.source.visualPath) : item.source)))}><ArrowLeftRight size={12} />{t("project.swap")}</button>
                    </div>}
                  </div>;
                })}
              </div>
              {!project.recordings.length && <p className="drawer-empty">{t("project.addHint")}</p>}

              <div className="drawer-output">
                <FolderOutput size={14} aria-hidden="true" />
                <div className="drawer-output-text">
                  <small>{t("project.outputFolder")}</small>
                  <span title={outputFolder}>{outputFolder}</span>
                </div>
                <div className="drawer-output-actions">
                  <button type="button" className="ghost-link" disabled={locked} onClick={() => void act(async () => { const outputDirectory = await window.subtitler.chooseDirectory(); if (outputDirectory) onProject(await window.subtitler.updateProject({ ...project, outputDirectory })); })}>{t("project.changeOutput")}</button>
                  {project.outputDirectory && <button type="button" className="ghost-link" disabled={locked} onClick={() => void act(async () => onProject(await window.subtitler.updateProject({ ...project, outputDirectory: "" })))}>{t("project.mediaFolder")}</button>}
                </div>
              </div>
            </section>
          )}

          {/* 3 · Recent projects */}
          <section className="drawer-section" aria-label={t("project.recent")}>
            <div className="drawer-section-head"><span className="drawer-kicker">{t("project.recent")}</span></div>
            {recent.length ? <div className="drawer-recent">
              {recent.map((item) => <button type="button" className="drawer-recent-row" disabled={locked} key={item.directory} title={item.directory} onClick={() => void act(async () => onProject(await window.subtitler.openProject(item.directory)))}>
                <span className="drawer-recent-name">{item.name}</span>
                <small>{new Date(item.updatedAt).toLocaleDateString(locale, { month: "short", day: "numeric" })}</small>
                <ChevronRight size={13} aria-hidden="true" />
              </button>)}
            </div> : <p className="drawer-empty">{t("project.noRecent")}</p>}
          </section>

          {/* 4 · Run history */}
          {project && (
            <section ref={historyRef} className={`drawer-section drawer-history${flash === "history" ? " flash" : ""}`} aria-label={t("project.runHistory")}>
              <div className="drawer-section-head"><span className="drawer-kicker">{t("project.runHistory")} <span className="drawer-count">{project.results.length}</span></span></div>
              {project.results.slice().reverse().map(resultRow)}
              {!project.results.length && <p className="drawer-empty">{t("project.emptyResults")}</p>}
            </section>
          )}
        </div>
        {error && <p className="drawer-error" role="alert">{error}</p>}
      </section>
    </aside>
    {transcript && <dialog ref={transcriptDialog} onCancel={() => setTranscript(null)} className="creator-transcript" aria-label={t("project.transcript")}><div className="creator-toolbar"><strong>{t("project.transcript")}</strong><button autoFocus onClick={() => setTranscript(null)}>{t("project.closeTranscript")}</button></div><p>{transcript.source}</p>{transcript.segments.map((segment, index) => <p key={index}><small>{segment.start.toFixed(2)}–{segment.end.toFixed(2)}</small><br />{segment.text}</p>)}</dialog>}
  </>;
}

export default memo(CreatorWorkspace);
