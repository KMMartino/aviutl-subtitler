import type {
  BrollReviewDecision,
  SilenceCutDecision,
} from "@canon/renderer/lib/types";
import { errorMessage } from "../../lib/format";
import { createStore } from "../../state/createStore";
import type { ReviewInfo } from "../../state/runReducer";
import { run } from "../../state/runStore";

export type ReviewAction = SilenceCutDecision | BrollReviewDecision["decision"];
type Choice = { action: ReviewAction; description: string };

function valid(kind: ReviewInfo["kind"], choice?: Choice) {
  if (!choice) return false;
  if (kind === "silence")
    return ["accept_cut", "reject_cut", "mark_and_reject"].includes(
      choice.action,
    );
  return (
    choice.action === "reject" ||
    choice.action === "use_library" ||
    (choice.action === "describe" &&
      Boolean(choice.description.trim()) &&
      choice.description.trim().length <= 4000)
  );
}

export function createReviewSession(review: ReviewInfo) {
  const store = createStore({
    choices: new Map<string, Choice>(),
    submitting: false,
    error: "",
    preview: null as { url: string; mediaKind: "video" | "image" } | null,
    previewError: "",
    loading: false,
  });
  const {
    kind,
    event: { runId, reviewId, candidates },
  } = review;
  const complete = () =>
    candidates.every(({ id }) => valid(kind, store.get().choices.get(id)));
  let ticket = 0;
  return {
    store,
    complete,
    choose(id: string, patch: Partial<Choice>) {
      if (
        store.get().submitting ||
        !candidates.some((candidate) => candidate.id === id)
      )
        return;
      store.set(({ choices }) => {
        const previous = choices.get(id) ?? {
          action: "describe",
          description: "",
        };
        return { choices: new Map(choices).set(id, { ...previous, ...patch }) };
      });
    },
    async loadPreview(
      id: string,
      variant: "original" | "seam" | "source" = "original",
    ) {
      const version = ++ticket;
      store.set({ preview: null, previewError: "", loading: true });
      try {
        const bridge = window.subtitler;
        const preview =
          kind === "broll"
            ? await bridge.getBrollPreview(runId, id)
            : {
                ...(variant === "source"
                  ? await bridge.getSilenceSource(runId)
                  : await bridge.getSilenceProxy(runId, id, variant)),
                mediaKind: "video" as const,
              };
        if (ticket === version) store.set({ preview, loading: false });
      } catch (error) {
        if (ticket === version)
          store.set({ previewError: errorMessage(error), loading: false });
      }
    },
    async submit() {
      const { choices, submitting } = store.get();
      if (submitting || !complete()) return;
      store.set({ submitting: true, error: "" });
      try {
        if (kind === "silence") {
          await window.subtitler.submitSilenceReview(
            runId,
            reviewId,
            candidates.map(({ id }) => ({
              candidateId: id,
              decision: choices.get(id)!.action as SilenceCutDecision,
            })),
          );
        } else {
          await window.subtitler.submitBrollReview(
            runId,
            reviewId,
            candidates.map(({ id }) => {
              const { action, description } = choices.get(id)!;
              const decision = action as BrollReviewDecision["decision"];
              return {
                candidateId: id,
                decision,
                ...(decision === "describe"
                  ? { description: description.trim() }
                  : {}),
              };
            }),
          );
        }
        run.finishReview(review);
      } catch (error) {
        store.set({ error: errorMessage(error) });
      } finally {
        store.set({ submitting: false });
      }
    },
  };
}
