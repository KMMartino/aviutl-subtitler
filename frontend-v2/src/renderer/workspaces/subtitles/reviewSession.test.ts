import { validateIpcArguments } from "@canon/main/ipcSecurity";
import type { BrollCandidate, RunEvent } from "@canon/renderer/lib/types";
import { afterEach, describe, expect, it, vi } from "vitest";
import { reduceRunEvent } from "../../state/runReducer";
import { run, runStore } from "../../state/runStore";
import { createReviewSession } from "./reviewSession";

function reviewFrom(event: RunEvent) {
  run.begin("subtitles");
  runStore.replace(reduceRunEvent(runStore.get(), event));
  expect(runStore.get().status).toBe("needs_review");
  return createReviewSession(runStore.get().review!);
}

afterEach(() => {
  run.reset();
  vi.unstubAllGlobals();
});

describe("in-shell subtitle review", () => {
  it("retains every silence choice across preview failure and retries the same decisions", async () => {
    const getSilenceProxy = vi
      .fn<Window["subtitler"]["getSilenceProxy"]>()
      .mockRejectedValueOnce(new Error("Preview failed"))
      .mockResolvedValueOnce({ url: "subutl-media://cached/seam" });
    const submitSilenceReview = vi
      .fn<Window["subtitler"]["submitSilenceReview"]>()
      .mockRejectedValueOnce(new Error("Try again"))
      .mockImplementation(async (...args) => {
        validateIpcArguments("run:submit-silence-review", args);
      });
    vi.stubGlobal("window", {
      subtitler: { getSilenceProxy, submitSilenceReview },
    });
    const session = reviewFrom({
      type: "silence-review-required",
      runId: "run-1",
      reviewId: "silence-1",
      candidates: ["one", "two", "three"].map((id) => ({
        id,
        silenceStart: 1,
        silenceEnd: 3,
        cutStart: 1.1,
        cutEnd: 2.9,
        cutDuration: 1.8,
      })),
    });
    session.choose("one", { action: "accept_cut" });
    await session.loadPreview("two", "seam");
    expect(session.store.get().previewError).toBe("Preview failed");
    expect(session.store.get().choices.get("one")?.action).toBe("accept_cut");
    await session.submit();
    expect(submitSilenceReview).not.toHaveBeenCalled();
    await session.loadPreview("two", "seam");
    session.choose("two", { action: "reject_cut" });
    session.choose("three", { action: "mark_and_reject" });
    await session.submit();
    expect(session.store.get().error).toBe("Try again");
    expect(runStore.get().status).toBe("needs_review");

    await session.submit();
    const expected = [
      { candidateId: "one", decision: "accept_cut" },
      { candidateId: "two", decision: "reject_cut" },
      { candidateId: "three", decision: "mark_and_reject" },
    ];
    expect(submitSilenceReview).toHaveBeenCalledTimes(2);
    expect(submitSilenceReview).toHaveBeenNthCalledWith(
      1,
      "run-1",
      "silence-1",
      expected,
    );
    expect(submitSilenceReview).toHaveBeenNthCalledWith(
      2,
      "run-1",
      "silence-1",
      expected,
    );
    expect(runStore.get()).toMatchObject({ status: "running", review: null });
  });

  it("requires a description for describe, preserves it on errors, and retries B-roll submission", async () => {
    const getBrollPreview = vi
      .fn<Window["subtitler"]["getBrollPreview"]>()
      .mockRejectedValueOnce(new Error("Preview unavailable"));
    const submitBrollReview = vi
      .fn<Window["subtitler"]["submitBrollReview"]>()
      .mockRejectedValueOnce(new Error("Library save failed"))
      .mockImplementation(async (...args) => {
        validateIpcArguments("run:submit-broll-review", args);
      });
    vi.stubGlobal("window", {
      subtitler: { getBrollPreview, submitBrollReview },
    });
    const candidates: BrollCandidate[] = ["one", "two", "three"].map((id) => ({
      id,
      assetId: id,
      assetPath: "",
      title: id,
      mediaKind: "image",
      startLine: 1,
      endLine: 2,
      sourceStartSec: 0,
      sourceEndSec: null,
      confidence: 1,
      reason: "",
      transcriptText: "",
      descriptionRequired: id === "one",
    }));
    const session = reviewFrom({
      type: "broll-review-required",
      runId: "run-2",
      reviewId: "broll-1",
      candidates,
    });
    session.choose("one", { action: "describe", description: "   " });
    session.choose("two", { action: "use_library" });
    session.choose("three", { action: "reject" });
    await session.submit();
    expect(submitBrollReview).not.toHaveBeenCalled();

    session.choose("one", { description: "  A rainy street  " });
    await session.loadPreview("one");
    expect(session.store.get().previewError).toBe("Preview unavailable");
    await session.submit();
    expect(session.store.get().choices.get("one")?.description).toBe(
      "  A rainy street  ",
    );
    expect(session.store.get().error).toBe("Library save failed");
    expect(runStore.get().status).toBe("needs_review");

    await session.submit();
    const expected = [
      {
        candidateId: "one",
        decision: "describe",
        description: "A rainy street",
      },
      { candidateId: "two", decision: "use_library" },
      { candidateId: "three", decision: "reject" },
    ];
    expect(submitBrollReview).toHaveBeenCalledTimes(2);
    expect(submitBrollReview).toHaveBeenNthCalledWith(
      1,
      "run-2",
      "broll-1",
      expected,
    );
    expect(submitBrollReview).toHaveBeenNthCalledWith(
      2,
      "run-2",
      "broll-1",
      expected,
    );
    expect(runStore.get().status).toBe("running");
  });
});
