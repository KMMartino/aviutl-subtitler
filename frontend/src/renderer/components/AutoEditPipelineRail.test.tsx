import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { I18nProvider } from "../i18n";
import AutoEditPipelineRail, { type AutoEditStageStatus } from "./AutoEditPipelineRail";

const stages: Array<[string, AutoEditStageStatus]> = [
  ["source_probe", "reused"],
  ["transcription", "complete"],
  ["visual_learning", "running"],
  ["action_planning", "pending"],
  ["export", "blocked"],
];

describe("auto-edit pipeline rail", () => {
  it("lists stages with status dots and text instead of per-stage icons", () => {
    const html = renderToStaticMarkup(<I18nProvider><AutoEditPipelineRail stages={stages} runState="running" completedOutputs={null} logs="probe ok" onClearLogs={vi.fn()} /></I18nProvider>);
    const list = html.slice(html.indexOf('class="ae-stages"'), html.indexOf("</ol>"));
    expect(list).not.toContain("<svg");
    expect((list.match(/class="ae-stage-dot"/g) ?? []).length).toBe(stages.length);
    expect(list).toMatch(/class="ae-stage stage-running" aria-current="step"/);
    expect(list).toContain("visual learning");
    for (const label of ["Reused", "Done", "Running", "Pending", "Blocked"]) expect(list).toContain(label);
    expect(html).toContain("2 / 5");
    expect(html).toContain("probe ok");
    expect(html).not.toContain("ae-outputs");
  });

  it("shows completed outputs with open actions", () => {
    const html = renderToStaticMarkup(<I18nProvider><AutoEditPipelineRail stages={[]} runState="succeeded" completedOutputs={{ exo_path: "D:\\out\\run.exo", narration_exo_paths: ["D:\\out\\run.narration.exo"] }} logs="" onClearLogs={vi.fn()} /></I18nProvider>);
    expect(html).toContain("Stages appear here");
    expect(html).toContain("Auto-Edit complete");
    expect(html).toContain("run.exo");
    expect(html).toContain("run.narration.exo");
    expect(html).toContain("Open folder");
    expect((html.match(/class="ae-output-row/g) ?? []).length).toBe(2);
  });
});
