import {
  projectSourceRevision,
  speechPath,
  type CreatorProject,
  type ProjectCatalog,
  type ProjectResult,
  type ProjectUpdate,
} from "@canon/shared/creatorProject";
import type {
  EditorialSourceSelection,
  RunRequest,
} from "@canon/renderer/lib/types";
import { normalizeSlashes } from "../lib/paths";
import { createStore } from "./createStore";

export const projectStore = createStore({
  catalog: null as ProjectCatalog | null,
  project: null as CreatorProject | null,
  recordingId: "",
  busy: false,
});

let catalogTicket = 0;
export async function refreshCatalog() {
  const ticket = ++catalogTicket;
  const catalog = await window.subtitler.projectCatalog();
  if (ticket === catalogTicket) projectStore.set({ catalog });
}

export function selectProject(project: CreatorProject | null) {
  const previous = projectStore.get();
  const sameProject = previous.project?.directory === project?.directory;
  const recordingId =
    sameProject &&
    project?.recordings.some(({ id }) => id === previous.recordingId)
      ? previous.recordingId
      : (project?.recordings[0]?.id ?? "");
  projectStore.set({ project, recordingId });
}

export async function updateProject(patch: Partial<ProjectUpdate>) {
  const project = projectStore.get().project;
  if (!project) return;
  const { directory, revision, name, recordings, editorial, outputDirectory } =
    project;
  selectProject(
    await window.subtitler.updateProject({
      directory,
      revision,
      name,
      recordings,
      editorial,
      outputDirectory,
      ...patch,
    }),
  );
}

export function sameMediaPath(left: string, right: string) {
  if (/^[a-z]:|^\\\\/i.test(left))
    return (
      normalizeSlashes(left).toLowerCase() ===
      normalizeSlashes(right).toLowerCase()
    );
  return left === right;
}

export async function bindProjectSource(
  source: EditorialSourceSelection,
  workflow: RunRequest["workflow"],
) {
  const { project, recordingId } = projectStore.get();
  if (!project) return {};
  const matches = ({ source: saved }: CreatorProject["recordings"][number]) =>
    workflow === "hosted-long-stream"
      ? saved.mode === source.mode &&
        sameMediaPath(speechPath(saved), speechPath(source)) &&
        sameMediaPath(saved.audioPath, source.audioPath) &&
        sameMediaPath(saved.visualPath, source.visualPath)
      : sameMediaPath(speechPath(saved), speechPath(source));
  const recording =
    project.recordings.find(
      (item) => item.id === recordingId && matches(item),
    ) ?? project.recordings.find(matches);
  const id = recording?.id ?? crypto.randomUUID();
  if (!recording)
    await updateProject({
      recordings: [...project.recordings, { id, source }],
    });
  projectStore.set({ recordingId: id });
  return { creatorProjectDirectory: project.directory, creatorRecordingId: id };
}

export function resumableProjectResults(project: CreatorProject) {
  return project.results.filter(
    (result) =>
      (result.status === "interrupted" ||
        result.status === "cancelled" ||
        result.status === "failed") &&
      result.kind !== "reviewed-exo" &&
      result.sourceRevision ===
        projectSourceRevision(project, result.recordingId) &&
      (result.workflow !== "hosted-long-stream" ||
        result.editorialRevision === JSON.stringify(project.editorial)),
  );
}

export function projectResumePaths(
  project: CreatorProject,
  result: ProjectResult,
) {
  return {
    creatorProjectDirectory: project.directory,
    creatorRecordingId: result.recordingId ?? undefined,
    creatorResumeResultId: result.id,
    inputPath: result.outputPath,
    outputPath: result.outputPath,
  };
}
