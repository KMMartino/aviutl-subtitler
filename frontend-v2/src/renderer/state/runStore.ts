import { createStore } from "./createStore";
import type { RunRequest } from "@canon/renderer/lib/types";
import {
  beginRunState,
  initialRunState,
  reduceRunEvent,
  type RunOwner,
  type RunState,
} from "./runReducer";
import { projectStore, selectProject } from "./projectStore";

export const runStore = createStore<RunState>(initialRunState());

let unsubscribe: (() => void) | null = null;
let generation = 0;

/** Single onRunEvent subscription for the whole app. Idempotent; returns a disposer. */
export function initRunSubscription(): () => void {
  if (!unsubscribe) {
    unsubscribe = window.subtitler.onRunEvent((event) => {
      const previous = runStore.get();
      const next = reduceRunEvent(previous, event);
      runStore.replace(next);
      const project = projectStore.get().project;
      if (
        event.type === "exit" &&
        next !== previous &&
        project &&
        next.projectDirectory === project.directory
      ) {
        projectStore.set({ busy: true });
        void window.subtitler
          .openProject(project.directory)
          .then((updated) => {
            if (projectStore.get().project === project) selectProject(updated);
          })
          .catch(() => undefined)
          .finally(() => projectStore.set({ busy: false }));
      }
    });
  }
  return () => {
    unsubscribe?.();
    unsubscribe = null;
  };
}

export const run = {
  begin(owner: RunOwner = "autoedit") {
    ++generation;
    runStore.replace(beginRunState(owner));
  },
  attach(runId: string) {
    const state = runStore.get();
    if (!state.runId) runStore.set({ runId });
  },
  async launch(request: RunRequest) {
    const startedGeneration = generation;
    runStore.set({ projectDirectory: request.creatorProjectDirectory ?? "" });
    const started = await window.subtitler.startRun(request);
    if (startedGeneration !== generation) return;
    if (
      started.project &&
      projectStore.get().project?.directory === started.project.directory &&
      isRunBusy(runStore.get())
    )
      selectProject(started.project);
    run.attach(started.runId);
    runStore.set({
      outputPath: started.outputPath ?? request.outputPath,
      sidecarDir: started.sidecarDir ?? request.sidecarDir ?? "",
    });
  },
  finishReview(review: NonNullable<RunState["review"]>) {
    const current = runStore.get();
    if (current.review === review && current.status === "needs_review")
      runStore.set({ status: "running", review: null, error: "" });
  },
  failStart(message: string) {
    runStore.set({
      status: "failed",
      error: message,
      logs: runStore.get().logs + `${message}\n`,
    });
  },
  async stop(immediate = false) {
    const { runId, status } = runStore.get();
    if (
      !runId ||
      (status !== "running" &&
        status !== "needs_review" &&
        status !== "starting")
    )
      return;
    runStore.set({ status: "stopping" });
    try {
      await window.subtitler.cancelRun(runId, immediate);
    } catch (error) {
      const latest = runStore.get();
      if (latest.runId === runId && latest.status === "stopping") {
        runStore.set({
          status,
          error: error instanceof Error ? error.message : String(error),
        });
      }
    }
  },
  reset() {
    ++generation;
    runStore.replace(initialRunState());
  },
};

export const isRunBusy = (state: RunState): boolean =>
  state.status === "starting" ||
  state.status === "running" ||
  state.status === "needs_review" ||
  state.status === "stopping";
