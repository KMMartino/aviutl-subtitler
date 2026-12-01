import type {
  CreatorProject,
  ProjectResult,
} from "@canon/shared/creatorProject";
import { errorMessage } from "../lib/format";
import { runOptions } from "../lib/runRequest";
import {
  projectResumePaths,
  projectStore,
  resumableProjectResults,
} from "./projectStore";
import { readinessStore } from "./readinessStore";
import { isRunBusy, run, runStore } from "./runStore";
import { settingsStore } from "./settingsStore";
import { ui } from "./uiStore";

export async function resumeProjectRun(
  project: CreatorProject,
  result: ProjectResult,
) {
  const { settings, configPaths } = settingsStore.get();
  const configPath = configPaths[result.workflow];
  const autoEdit = result.workflow === "hosted-long-stream";
  const current = projectStore.get().project;
  if (
    !settings ||
    !configPath ||
    !current ||
    current.directory !== project.directory ||
    isRunBusy(runStore.get()) ||
    (autoEdit && readinessStore.get().status !== "ready") ||
    !resumableProjectResults(current).some(({ id }) => id === result.id)
  )
    return;
  const owner = autoEdit ? "autoedit" : "subtitles";
  run.begin(owner);
  ui.navigate(owner);
  try {
    await run.launch({
      ...runOptions(settings, result.workflow, configPath),
      ...projectResumePaths(current, result),
      sidecarsEnabled: true,
    });
  } catch (error) {
    run.failStart(errorMessage(error));
  }
}
