import type { MediaAssetAnalysisEstimate, MediaAssetListRequest, MediaAssetListResult, MediaAssetSummary, MediaBulkAnalysisPlan } from "./types";

// Operating cap, not an API quota: request/token limits depend on the account and model.
export const MEDIA_BULK_CONCURRENCY = 32;

export async function runBulkAnalysis<T>(
  assetIds: string[],
  analyze: (assetId: string) => Promise<T>,
  onSettled: (assetId: string, result: PromiseSettledResult<T>) => void,
  shouldStop: () => boolean,
): Promise<void> {
  const ids = [...new Set(assetIds)];
  let next = 0;
  await Promise.all(Array.from({ length: Math.min(MEDIA_BULK_CONCURRENCY, ids.length) }, async () => {
    while (next < ids.length && !shouldStop()) {
      const assetId = ids[next++];
      let result: PromiseSettledResult<T>;
      try {
        result = { status: "fulfilled", value: await analyze(assetId) };
      } catch (reason) {
        result = { status: "rejected", reason };
      }
      onSettled(assetId, result);
    }
  }));
}

export function canAnalyzeAsset(asset: MediaAssetSummary): boolean {
  return asset.availability === "active" && asset.analysisState !== "analyzing";
}

export async function collectSelectableAssets(list: (request: MediaAssetListRequest) => Promise<MediaAssetListResult>, filter: MediaAssetListRequest): Promise<string[]> {
  const ids = new Set<string>();
  for (let offset = 0; ; offset += 200) {
    const page = await list({ ...filter, offset, limit: 200 });
    for (const asset of page.assets) if (canAnalyzeAsset(asset)) ids.add(asset.id);
    if (!page.assets.length || offset + page.assets.length >= page.total) return [...ids];
  }
}

export function combineAnalysisEstimates(groups: MediaAssetAnalysisEstimate[][]): MediaBulkAnalysisPlan["estimates"] {
  const details = [...new Set(groups.flatMap((group) => group.map((estimate) => estimate.detail)))];
  return details.map((detail) => {
    // Image analysis has only a simple estimate, regardless of the chosen video sampling level.
    const estimates = groups.map((group) => group.find((estimate) => estimate.detail === detail) ?? group[0]);
    return { detail, assetCount: groups.length,
      recommendedAssetCount: estimates.filter((estimate) => estimate?.recommended).length,
      sampleCount: estimates.reduce((sum, estimate) => sum + (estimate?.sampleCount ?? 0), 0),
      estimatedCostUsd: estimates.reduce((sum, estimate) => sum + (estimate?.estimatedCostUsd ?? 0), 0) };
  });
}
