import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { I18nProvider } from "../i18n";
import type { CreatorProject } from "../../shared/creatorProject";
import CreatorWorkspace from "./CreatorWorkspace";

const source = (visualPath: string, audioPath = visualPath) => ({
  path: visualPath, durationSeconds: 60, mode: visualPath === audioPath ? "single" as const : "paired" as const, audioPath, visualPath,
  audioDurationSeconds: 60, visualDurationSeconds: 60, width: 1920, height: 1080, audioWidth: 1920, audioHeight: 1080,
  frameRate: 60, audioFrameRate: 60, pairingBasis: "single" as const, roleConfirmed: true,
});

const project: CreatorProject = {
  schemaVersion: 1, id: "p", name: "Phantom Blade Zero", directory: "D:\\Projects\\Phantom Blade Zero", revision: 3, updatedAt: "2026-12-08T10:00:00Z",
  recordings: [
    { id: "r1", source: source("H:\\Game\\1.mkv") },
    { id: "r2", source: source("H:\\Game\\2-gameplay.mkv", "H:\\Game\\2-facecam.mp4") },
  ],
  editorial: { titleOrGame: "Phantom Blade Zero", objective: "", targetDurationMinSeconds: 60, targetDurationMaxSeconds: 60, outputLocale: "en" },
  results: [{ id: "x", workflow: "hosted-long-stream", recordingId: "r1", sourceRevision: "", createdAt: "2026-12-08T13:14:00Z", status: "interrupted", outputPath: "D:\\out\\run.json", sidecarDir: "" }],
};

const render = (props: Partial<Parameters<typeof CreatorWorkspace>[0]> = {}) => renderToStaticMarkup(
  <I18nProvider>
    <CreatorWorkspace open project={project} disabled={false} selectedRecording="r2" onClose={vi.fn()} onResume={vi.fn()} onBusyChange={vi.fn()} onProject={vi.fn()} onSelect={vi.fn()} {...props} />
  </I18nProvider>,
);

describe("project drawer", () => {
  it("keeps creation and opening first, followed by location actions", () => {
    expect(render({ project: null })).toMatch(/New project.*Open project.*Create at location….*Default location/s);
    expect(render()).toMatch(/New project.*Open project.*Open project folder/s);
    expect(render()).not.toContain("Create at location…");
  });

  it("orders the current project, its recordings, recent projects, then run history", () => {
    const html = render();
    const positions = ['class="drawer-head"', 'aria-label="Recordings"', 'aria-label="Recent projects"', 'aria-label="Run history"'].map((marker) => html.indexOf(marker));
    expect(positions.every((position) => position >= 0)).toBe(true);
    expect([...positions].sort((a, b) => a - b)).toEqual(positions);
  });

  it("keeps close and delete behind the overflow menu and shows project controls", () => {
    const html = render();
    expect(html).toContain('aria-label="More project actions"');
    expect(html).not.toContain("Delete project");
    expect(html).toContain('value="Phantom Blade Zero"');
    expect(html).toContain("Open project folder");
    expect(html).toContain("Output folder");
  });

  it("marks the selected recording and offers paired speech controls", () => {
    const html = render();
    expect(html).toMatch(/class="drawer-recording selected"[\s\S]*2-gameplay\.mkv/);
    expect(html).toContain("Swap face / game");
    expect(html).toContain("Speech audio");
  });

  it("renders run history as quiet rows with a muted status dot and resume action", () => {
    const html = render();
    expect(html).toContain('class="drawer-run-dot run-interrupted"');
    expect(html).toContain("Resume task");
    expect(html).toContain("Interrupted");
  });

  it("hides the drawer from assistive technology while closed", () => {
    const html = render({ open: false });
    expect(html).toContain('id="project-drawer"');
    expect(html).toContain('aria-hidden="true"');
    expect(html).not.toContain("drawer-recording");
    expect(html).not.toMatch(/class="project-drawer open"/);
  });

  it("offers project creation when no project is open", () => {
    const html = render({ project: null });
    expect(html).toContain("No project open");
    expect(html).toContain("New project");
    expect(html).not.toContain('aria-label="Run history"');
  });
});
