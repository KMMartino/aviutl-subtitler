import { speechPath } from "@canon/shared/creatorProject";
import { FolderOpen } from "lucide-react";
import { useEffect, useState } from "react";
import { useI18n } from "../i18n";
import { buildSourceSelection, emptySlot } from "../lib/autoEditSources";
import { basename } from "../lib/paths";
import { autoEdit } from "../state/autoEditStore";
import { useStore } from "../state/createStore";
import { resumeProjectRun } from "../state/projectRuns";
import {
  projectStore,
  refreshCatalog,
  resumableProjectResults,
  selectProject,
  updateProject,
} from "../state/projectStore";
import { readinessStore } from "../state/readinessStore";
import { isRunBusy, runStore } from "../state/runStore";
import { settingsStore } from "../state/settingsStore";
import { ui, uiStore } from "../state/uiStore";
import { invoke } from "../ui/actions";
import { Button } from "../ui/Button";
import { Field } from "../ui/Field";
import { Modal } from "../ui/Modal";
import { setSubtitleInput } from "../workspaces/subtitles/subtitlesStore";

export function ProjectSwitcher() {
  const { t, common } = useI18n();
  const { project, recordingId, catalog, busy } = useStore(
    projectStore,
    (state) => state,
  );
  const running = useStore(runStore, isRunBusy);
  const loaded = useStore(settingsStore, (state) => state.status === "ready");
  const workspace = useStore(uiStore, (state) => state.workspace);
  const ready = useStore(readinessStore, (state) => state.status === "ready");
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const locked = busy || running;
  const recording = project?.recordings.find(({ id }) => id === recordingId);
  useEffect(() => {
    if (loaded) void invoke(refreshCatalog);
  }, [loaded]);

  async function act(action: () => Promise<unknown>) {
    if (projectStore.get().busy || isRunBusy(runStore.get())) return;
    projectStore.set({ busy: true });
    try {
      await invoke(action);
    } finally {
      projectStore.set({ busy: false });
    }
  }

  async function browse(action: (directory: string) => Promise<void>) {
    const directory = await window.subtitler.chooseDirectory();
    if (directory) await action(directory);
  }

  async function openProject(directory: string) {
    const opened = await window.subtitler.openProject(directory);
    selectProject(opened);
    setName(opened.name);
    await refreshCatalog();
  }

  async function addRecording(paired: boolean) {
    const gameplay = await window.subtitler.chooseInputFile();
    if (!gameplay) return;
    const facecam = paired ? await window.subtitler.chooseInputFile() : null;
    if (paired && !facecam) return;
    const api = window.subtitler;
    const [game, face] = await Promise.all([
      api.analyzeMedia(gameplay),
      facecam ? api.analyzeMedia(facecam) : null,
    ]);
    const source = buildSourceSelection(paired ? "paired" : "single", {
      single: { ...emptySlot(), path: gameplay, analysis: game },
      gameplay: { ...emptySlot(), path: gameplay, analysis: game },
      facecam: { ...emptySlot(), path: facecam ?? "", analysis: face },
    });
    if (!source || !project) throw new Error(t("duplicateSource"));
    const id = crypto.randomUUID();
    await updateProject({
      recordings: [...project.recordings, { id, source }],
    });
    projectStore.set({ recordingId: id });
  }

  async function useRecording() {
    if (!project || !recording) return;
    const { source } = recording;
    setOpen(false);
    if (workspace === "autoedit") {
      autoEdit.setMode(source.mode);
      autoEdit.setGameTitle(project.editorial.titleOrGame || project.name);
      if (source.mode === "single")
        await autoEdit.setSlot("single", source.visualPath);
      else
        await autoEdit.assignFiles("gameplay", [
          source.visualPath,
          source.audioPath,
        ]);
    } else {
      ui.navigate("subtitles");
      await setSubtitleInput(speechPath(source));
    }
  }

  return (
    <>
      <Button
        disabled={!loaded}
        title={project?.directory}
        aria-haspopup="dialog"
        onClick={() => {
          setName(project?.name ?? "");
          setOpen(true);
        }}
      >
        <FolderOpen size={16} aria-hidden="true" />
        <span className="truncate">
          {project?.name ?? t("standaloneProject")}
        </span>
      </Button>
      {recording && (
        <Button
          small
          disabled={locked}
          title={recording.source.visualPath}
          onClick={() => {
            setName(project?.name ?? "");
            setOpen(true);
          }}
        >
          <span className="truncate">
            {basename(recording.source.visualPath)}
          </span>
        </Button>
      )}
      {open && (
        <Modal
          title={common("project.workspace")}
          onClose={() => {
            if (!busy) setOpen(false);
          }}
        >
          <Field label={common("project.name")}>
            {(props) => (
              <input
                {...props}
                className="input"
                value={name}
                disabled={locked}
                maxLength={100}
                onChange={(event) => setName(event.target.value)}
              />
            )}
          </Field>
          <div className="row">
            {project ? (
              <>
                <Button
                  disabled={
                    locked || !name.trim() || name.trim() === project.name
                  }
                  onClick={() =>
                    void act(async () => {
                      await updateProject({ name: name.trim() });
                      await refreshCatalog();
                    })
                  }
                >
                  {common("common.save")}
                </Button>
                <Button
                  disabled={locked}
                  onClick={() =>
                    void act(() =>
                      browse(async (outputDirectory) => {
                        await updateProject({ outputDirectory });
                      }),
                    )
                  }
                >
                  {common("project.changeOutput")}
                </Button>
                <Button
                  disabled={locked}
                  onClick={() => {
                    selectProject(null);
                    setName("");
                  }}
                >
                  {common("project.close")}
                </Button>
                <Button
                  variant="danger"
                  disabled={locked}
                  onClick={() => {
                    if (
                      !window.confirm(
                        t("deleteProjectConfirm", { name: project.name }),
                      )
                    )
                      return;
                    void act(async () => {
                      if (
                        await window.subtitler.deleteProject(project.directory)
                      ) {
                        selectProject(null);
                        setName("");
                        await refreshCatalog();
                      }
                    });
                  }}
                >
                  {common("project.delete")}
                </Button>
              </>
            ) : (
              <Button
                variant="primary"
                disabled={locked}
                onClick={() =>
                  void act(async () => {
                    const created = await window.subtitler.createProject(
                      name.trim() || common("project.untitled"),
                    );
                    selectProject(created);
                    setName(created.name);
                    await refreshCatalog();
                  })
                }
              >
                {common("project.new")}
              </Button>
            )}
            <Button
              disabled={locked}
              onClick={() => void act(() => browse(openProject))}
            >
              {common("project.open")}
            </Button>
            <Button
              disabled={locked}
              onClick={() =>
                void act(() =>
                  browse(async (directory) => {
                    projectStore.set({
                      catalog:
                        await window.subtitler.setProjectDirectory(directory),
                    });
                  }),
                )
              }
            >
              {common("project.defaultLocation")}
            </Button>
          </div>
          {catalog?.defaultDirectory && (
            <p className="mono small muted">{catalog.defaultDirectory}</p>
          )}
          {!!catalog?.recent.length && (
            <Field label={t("recentProjects")}>
              {(props) => (
                <select
                  {...props}
                  className="input"
                  disabled={locked}
                  value={project?.directory ?? ""}
                  onChange={(event) => {
                    const directory = event.target.value;
                    if (directory) void act(() => openProject(directory));
                  }}
                >
                  <option value="">{t("standaloneProject")}</option>
                  {catalog.recent.map(({ directory, name }) => (
                    <option key={directory} value={directory}>
                      {name}
                    </option>
                  ))}
                </select>
              )}
            </Field>
          )}
          {project && (
            <>
              <Field label={common("project.recordings")}>
                {(props) => (
                  <select
                    {...props}
                    className="input"
                    disabled={locked}
                    value={recordingId}
                    onChange={(event) =>
                      projectStore.set({ recordingId: event.target.value })
                    }
                  >
                    {!project.recordings.length && (
                      <option value="">{common("project.addHint")}</option>
                    )}
                    {project.recordings.map(({ id, source }) => (
                      <option key={id} value={id}>
                        {basename(source.visualPath)}
                      </option>
                    ))}
                  </select>
                )}
              </Field>
              <div className="row">
                <Button
                  disabled={locked || !recording}
                  onClick={() => void act(useRecording)}
                >
                  {t("useRecording")}
                </Button>
                <Button
                  disabled={locked}
                  onClick={() => void act(() => addRecording(false))}
                >
                  {common("project.addRecordings")}
                </Button>
                <Button
                  disabled={locked}
                  onClick={() => void act(() => addRecording(true))}
                >
                  {common("project.addPair")}
                </Button>
              </div>
              {!!resumableProjectResults(project).length && (
                <div className="stack">
                  <h3>{common("project.results")}</h3>
                  {resumableProjectResults(project)
                    .slice()
                    .reverse()
                    .map((result) => (
                      <div key={result.id} className="row-between">
                        <span>
                          {t(
                            result.workflow === "hosted-long-stream"
                              ? "autoedit"
                              : "subtitles",
                          )}{" "}
                          · {new Date(result.createdAt).toLocaleString()}
                        </span>
                        <Button
                          disabled={
                            locked ||
                            (result.workflow === "hosted-long-stream" && !ready)
                          }
                          onClick={() => {
                            setOpen(false);
                            void resumeProjectRun(project, result);
                          }}
                        >
                          {common("project.resume")}
                        </Button>
                      </div>
                    ))}
                </div>
              )}
            </>
          )}
        </Modal>
      )}
    </>
  );
}
