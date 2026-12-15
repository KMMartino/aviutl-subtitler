import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { I18nProvider } from "../i18n";
import Sidebar from "./Sidebar";

const render = (projectName: string | null, open = false) => renderToStaticMarkup(
  <I18nProvider>
    <Sidebar
      active="auto-edit"
      projectName={projectName}
      projectPath="D:\\SubUtl Projects\\Phantom Blade Zero"
      projectPanelOpen={open}
      setupIncomplete={false}
      onSelect={vi.fn()}
      onToggleProjectPanel={vi.fn()}
      onOpenSetupGuide={vi.fn()}
    />
  </I18nProvider>,
);

describe("sidebar project switcher", () => {
  it("shows the active project on one line without an initials badge", () => {
    const html = render("Phantom Blade Zero — Chapter 4 boss retries and full exploration");
    const button = html.match(/<button[^>]*class="sidebar-project[^"]*"[^>]*>([\s\S]*?)<\/button>/);
    expect(button).not.toBeNull();
    expect(button![1]).toContain('<span class="sidebar-project-name">Phantom Blade Zero — Chapter 4 boss retries and full exploration</span>');
    expect(button![1]).not.toMatch(/>PB</);
    expect(html).not.toContain("sidebar-workspace");
  });

  it("falls back to a no-project label and toggles the project drawer", () => {
    const closed = render(null);
    expect(closed).toContain("No project open");
    expect(closed).not.toMatch(/>\s*(EN|JA)\s*</);
    expect(closed).toContain('aria-controls="project-drawer"');
    expect(closed).toContain('aria-expanded="false"');
    expect(render("Demo", true)).toContain('aria-expanded="true"');
  });
});
