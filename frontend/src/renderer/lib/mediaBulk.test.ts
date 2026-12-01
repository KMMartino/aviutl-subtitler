import { describe, expect, it, vi } from "vitest";
import type { MediaAssetAnalysisEstimate, MediaAssetSummary } from "./types";
import { collectSelectableAssets, combineAnalysisEstimates, runBulkAnalysis } from "./mediaBulk";

const asset = (id: string, availability = "active", analysisState = "ready") => ({ id, availability, analysisState }) as MediaAssetSummary;
const estimate = (detail: string, sampleCount: number, estimatedCostUsd: number, recommended = false) => ({ detail, sampleCount, estimatedCostUsd, recommended }) as MediaAssetAnalysisEstimate;

describe("selected media bulk analysis", () => {
  it("runs 32 files at once and refills slots even when a file fails", async () => {
    const pending = new Map<string, { resolve: (value: number) => void; reject: (reason: Error) => void }>();
    const analyze = vi.fn((id: string) => new Promise<number>((resolve, reject) => {
      pending.set(id, { resolve, reject });
    }));
    const settled = vi.fn();
    const ids = Array.from({ length: 34 }, (_, index) => String(index));
    const run = runBulkAnalysis([...ids, "0"], analyze, settled, () => false);
    expect(analyze.mock.calls.flat()).toEqual(ids.slice(0, 32));
    pending.get("1")!.resolve(2);
    await Promise.resolve();
    expect(analyze.mock.calls.flat()).toEqual(ids.slice(0, 33));
    const error = new Error("analysis failed");
    pending.get("0")!.reject(error);
    await Promise.resolve();
    expect(analyze.mock.calls.flat()).toEqual(ids);
    expect(settled.mock.calls).toEqual([
      ["1", { status: "fulfilled", value: 2 }],
      ["0", { status: "rejected", reason: error }],
    ]);
    for (const id of ids.slice(2)) pending.get(id)!.resolve(1);
    await run;
    expect(settled).toHaveBeenCalledTimes(34);
  });

  it("stops queued files and waits for every active analysis to finish", async () => {
    const finish: Array<() => void> = [];
    const analyze = vi.fn(() => new Promise<void>((resolve) => finish.push(resolve)));
    const settled = vi.fn();
    let stop = false;
    let complete = false;
    const ids = Array.from({ length: 33 }, (_, index) => String(index));
    const run = runBulkAnalysis(ids, analyze, settled, () => stop)
      .then(() => { complete = true; });
    stop = true;
    finish[0]();
    await Promise.resolve();
    expect(complete).toBe(false);
    expect(settled).toHaveBeenCalledTimes(1);
    expect(analyze).toHaveBeenCalledTimes(32);
    finish.slice(1).forEach((resolve) => resolve());
    await run;
    expect(settled).toHaveBeenCalledTimes(32);
    expect(analyze).toHaveBeenCalledTimes(32);
  });

  it("does not start empty or already stopped batches", async () => {
    const analyze = vi.fn();
    const settled = vi.fn();
    await runBulkAnalysis([], analyze, settled, () => false);
    await runBulkAnalysis(["a"], analyze, settled, () => true);
    expect(analyze).not.toHaveBeenCalled();
    expect(settled).not.toHaveBeenCalled();
  });

  it("selects matching assets across pages, including already analyzed files, excluding unavailable and busy files", async () => {
    const first = Array.from({ length: 200 }, (_, i) => asset(String(i)));
    const list = vi.fn().mockResolvedValueOnce({ assets: first, total: 204 })
      .mockResolvedValueOnce({ assets: [asset("new", "active", "metadata_only"), asset("missing", "missing"), asset("busy", "active", "analyzing"), asset("bad", "incompatible")], total: 204 });
    const ids = await collectSelectableAssets(list, { query: "trailer", rootId: "folder", analysisStatus: "unanalyzed" });
    expect(ids).toHaveLength(201);
    expect(ids).toContain("0");
    expect(ids).toContain("new");
    expect(list).toHaveBeenNthCalledWith(2, { query: "trailer", rootId: "folder", analysisStatus: "unanalyzed", offset: 200, limit: 200 });
  });
  it("totals only the selected files and includes single-level image estimates at each video level", () => {
    expect(combineAnalysisEstimates([
      [estimate("simple", 1, .001, true)],
      [estimate("simple", 5, .005), estimate("detailed", 25, .025, true)],
    ])).toEqual([
      { detail: "simple", assetCount: 2, recommendedAssetCount: 1, sampleCount: 6, estimatedCostUsd: .006 },
      { detail: "detailed", assetCount: 2, recommendedAssetCount: 2, sampleCount: 26, estimatedCostUsd: .026000000000000002 },
    ]);
  });
});
