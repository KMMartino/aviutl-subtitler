import { ArrowLeftRight, ChevronLeft, ChevronRight, FilePlus2, Film, List, LoaderCircle, UserRound, X } from "lucide-react";
import type { EditorialSourceSelection } from "../lib/types";
import { aspectLabel, basename, formatClock, formatFrameRate, previewAspect } from "../lib/autoEditDisplay";
import { useI18n } from "../i18n";

type Props = {
  source: EditorialSourceSelection | null;
  sourceMode: "paired" | "single";
  locked: boolean;
  busy: boolean;
  /** Zero-based position of the selected recording in the project, or -1. */
  recordingIndex: number;
  recordingCount: number;
  onSourceMode(mode: "paired" | "single"): void;
  onChoose(): void;
  onClear(): void;
  onSwap(): void;
  onConfirmFacecam(path: string): void;
  onPreviousRecording(): void;
  onNextRecording(): void;
  onOpenRecordings(): void;
};

/**
 * Source section with a reserved, fixed-height media stage. Single and paired
 * recordings render inside the same slot, and the switcher/action footer keeps
 * the same controls (hidden, not removed), so nothing below it moves.
 */
export default function AutoEditSourceCard({
  source,
  sourceMode,
  locked,
  busy,
  recordingIndex,
  recordingCount,
  onSourceMode,
  onChoose,
  onClear,
  onSwap,
  onConfirmFacecam,
  onPreviousRecording,
  onNextRecording,
  onOpenRecordings,
}: Props) {
  const { t } = useI18n();
  const paired = source?.mode === "paired";
  const chooseLabel = sourceMode === "paired" ? t("autoEdit.pickPair") : t("autoEdit.pickSingle");
  const speechRole = source?.speechSource === "gameplay" ? t("project.gameplay") : t("autoEdit.facecamLabel");

  return (
    <section className="ae-section ae-source" aria-label={t("autoEdit.sourceSection")}>
      <div className="ae-section-head">
        <span className="ae-kicker">{t("autoEdit.sourceSection")}</span>
        <div className="ae-seg" role="group" aria-label={t("autoEdit.sourceSection")}>
          <button type="button" className={sourceMode === "single" ? "active" : ""} aria-pressed={sourceMode === "single"} disabled={locked} onClick={() => onSourceMode("single")}>
            {t("autoEdit.modeSingle")}
          </button>
          <button type="button" className={sourceMode === "paired" ? "active" : ""} aria-pressed={sourceMode === "paired"} disabled={locked} onClick={() => onSourceMode("paired")}>
            {t("autoEdit.modePair")}
          </button>
        </div>
      </div>

      <div className="ae-source-stage" data-layout={source ? (paired ? "paired" : "single") : "empty"}>
        {!source ? (
          <div className="ae-dropzone">
            <FilePlus2 size={20} aria-hidden="true" />
            <span>{t("autoEdit.dropHint")}</span>
            <button type="button" className="ae-btn" disabled={locked} onClick={onChoose}>
              {busy ? <LoaderCircle className="spin" size={14} /> : <FilePlus2 size={14} />}
              {chooseLabel}
            </button>
          </div>
        ) : (
          <div className="ae-source-main">
            <div className="ae-media" aria-hidden="true">
              <MediaFrame
                role={t("autoEdit.gameplayLabel")}
                width={source.width}
                height={source.height}
                duration={source.visualDurationSeconds || source.durationSeconds}
                compact={paired}
              />
              {paired && (
                <div className="ae-frame ae-frame-cam">
                  <span className="ae-frame-role">{t("autoEdit.facecamLabel")}</span>
                  <UserRound size={18} />
                  {formatClock(source.audioDurationSeconds) && <span className="ae-frame-dur">{formatClock(source.audioDurationSeconds)}</span>}
                </div>
              )}
            </div>
            <div className="ae-source-info">
              <strong className="ae-source-name" title={source.visualPath}>{basename(source.visualPath)}</strong>
              <span className="ae-source-meta">
                {[source.width && source.height ? `${source.width}×${source.height}` : "", formatFrameRate(source.frameRate), formatClock(source.visualDurationSeconds || source.durationSeconds)].filter(Boolean).join(" · ") || "\u00a0"}
              </span>
              <span className="ae-source-meta" title={paired ? source.audioPath : undefined}>
                {paired ? `+ ${basename(source.audioPath)}` : t("autoEdit.layoutSingle")}
              </span>
              <div className="ae-source-tags">
                {paired && !source.roleConfirmed ? (
                  <select
                    className="ae-role-select"
                    aria-label={t("autoEdit.confirmRoles")}
                    disabled={locked}
                    value=""
                    onChange={(event) => onConfirmFacecam(event.target.value)}
                  >
                    <option value="" disabled>{t("autoEdit.confirmRoles")}</option>
                    {[source.audioPath, source.visualPath].map((filePath) => (
                      <option key={filePath} value={filePath}>{basename(filePath)}</option>
                    ))}
                  </select>
                ) : (
                  <>
                    <span className="ae-tag">{paired ? t("autoEdit.layoutPaired") : aspectLabel(source.width, source.height) || t("autoEdit.layoutSingle")}</span>
                    {paired && <span className="ae-tag accent">{t("autoEdit.speechFrom", { role: speechRole })}</span>}
                  </>
                )}
              </div>
            </div>
          </div>
        )}
      </div>

      <div className="ae-source-footer">
        <div className="ae-recording-switch">
          {recordingCount > 0 && recordingIndex >= 0 ? (
            <>
              <span className="ae-recording-pos">{t("autoEdit.recordingPosition", { index: recordingIndex + 1, count: recordingCount })}</span>
              <button type="button" className="ghost-icon sm bordered" aria-label={t("autoEdit.previousRecording")} disabled={locked || recordingIndex <= 0} onClick={onPreviousRecording}><ChevronLeft size={13} /></button>
              <button type="button" className="ghost-icon sm bordered" aria-label={t("autoEdit.nextRecording")} disabled={locked || recordingIndex >= recordingCount - 1} onClick={onNextRecording}><ChevronRight size={13} /></button>
            </>
          ) : (
            <span className="ae-recording-pos muted">{source ? basename(source.visualPath) : t("autoEdit.noSource")}</span>
          )}
          <button type="button" className="ghost-link" onClick={onOpenRecordings}><List size={13} />{t("autoEdit.projectRecordings")}</button>
        </div>
        <div className="ae-source-actions">
          <button
            type="button"
            className={`ae-btn subtle${paired ? "" : " reserved"}`}
            disabled={locked || !paired}
            aria-hidden={!paired}
            tabIndex={paired ? undefined : -1}
            onClick={onSwap}
          >
            <ArrowLeftRight size={13} /> {t("autoEdit.swapRoles")}
          </button>
          <button type="button" className="ae-btn subtle" disabled={locked} onClick={onChoose} title={chooseLabel}>
            {busy ? <LoaderCircle className="spin" size={13} /> : <FilePlus2 size={13} />} {t("autoEdit.chooseShort")}
          </button>
          <button type="button" className="ae-btn subtle" disabled={locked || !source} onClick={onClear}>
            <X size={13} /> {t("autoEdit.clearSource")}
          </button>
        </div>
      </div>
    </section>
  );
}

function MediaFrame({ role, width, height, duration, compact }: { role: string; width: number | null; height: number | null; duration: number; compact: boolean }) {
  const ratio = previewAspect(width, height);
  const label = aspectLabel(width, height);
  const clock = formatClock(duration);
  return (
    <div className={`ae-frame${compact ? " compact" : ""}`} style={{ aspectRatio: String(ratio) }}>
      <span className="ae-frame-role">{role}</span>
      <Film size={18} className="ae-frame-icon" />
      {label && <span className="ae-frame-ratio">{label}</span>}
      {clock && <span className="ae-frame-dur">{clock}</span>}
    </div>
  );
}
