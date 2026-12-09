import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { I18nProvider } from "../i18n";
import type { EditorialSourceSelection } from "../lib/types";
import AutoEditSourceCard from "./AutoEditSourceCard";

const single: EditorialSourceSelection = {
  path: "H:\\Game\\1.mkv", durationSeconds: 12746, mode: "single", audioPath: "H:\\Game\\1.mkv", visualPath: "H:\\Game\\1.mkv",
  audioDurationSeconds: 12746, visualDurationSeconds: 12746, width: 3360, height: 1440, audioWidth: 3360, audioHeight: 1440,
  frameRate: 60, audioFrameRate: 60, pairingBasis: "single", roleConfirmed: true,
};
const paired: EditorialSourceSelection = {
  ...single, mode: "paired", visualPath: "H:\\Game\\2-gameplay.mkv", audioPath: "H:\\Game\\2-facecam.mp4", path: "H:\\Game\\2-gameplay.mkv",
  width: 2560, height: 1440, audioWidth: 1280, audioHeight: 720, pairingBasis: "filename",
};

const render = (source: EditorialSourceSelection | null) => renderToStaticMarkup(
  <I18nProvider>
    <AutoEditSourceCard
      source={source}
      sourceMode={source?.mode ?? "paired"}
      locked={false}
      busy={false}
      recordingIndex={source ? 1 : -1}
      recordingCount={source ? 3 : 0}
      onSourceMode={vi.fn()}
      onChoose={vi.fn()}
      onClear={vi.fn()}
      onSwap={vi.fn()}
      onConfirmFacecam={vi.fn()}
      onPreviousRecording={vi.fn()}
      onNextRecording={vi.fn()}
      onOpenRecordings={vi.fn()}
    />
  </I18nProvider>,
);

/** The sequence of structural blocks and footer controls, ignoring their contents. */
function layoutSkeleton(html: string) {
  const blocks = [...html.matchAll(/class="(ae-source-stage|ae-source-footer|ae-recording-switch|ae-source-actions)"/g)].map((match) => match[1]);
  const footer = html.slice(html.indexOf('class="ae-source-footer"'));
  const footerButtons = (footer.match(/<button/g) ?? []).length;
  return { blocks, footerButtons };
}

describe("auto-edit source card", () => {
  it("keeps the same reserved layout for single and paired recordings", () => {
    const singleHtml = render(single);
    const pairedHtml = render(paired);
    expect(layoutSkeleton(singleHtml)).toEqual(layoutSkeleton(pairedHtml));
    expect(singleHtml).toContain('data-layout="single"');
    expect(pairedHtml).toContain('data-layout="paired"');
    // Swap roles is reserved (hidden, not removed) for single recordings.
    expect(singleHtml).toMatch(/class="ae-btn subtle reserved"[^>]*aria-hidden="true"/);
    expect(pairedHtml).not.toContain("reserved");
  });

  it("describes the selected recording from its metadata", () => {
    const html = render(single);
    expect(html).toContain("1.mkv");
    expect(html).toContain("3360×1440 · 60 fps · 3:32:26");
    expect(html).toContain("21:9");
    expect(html).toContain("Recording 2 of 3");
    const pairedHtml = render(paired);
    expect(pairedHtml).toContain("+ 2-facecam.mp4");
    expect(pairedHtml).toContain("Facecam / voice");
  });

  it("asks for facecam confirmation inside the reserved tag row", () => {
    const html = render({ ...paired, roleConfirmed: false });
    const tags = html.slice(html.indexOf('class="ae-source-tags"'), html.indexOf('class="ae-source-footer"'));
    expect(tags).toContain('aria-label="Confirm which file is Facecam / voice"');
  });

  it("offers a drop zone when no recording is selected", () => {
    const html = render(null);
    expect(html).toContain('data-layout="empty"');
    expect(html).toContain("No recording selected");
    expect(layoutSkeleton(html).footerButtons).toBe(layoutSkeleton(render(single)).footerButtons - 2);
  });
});
