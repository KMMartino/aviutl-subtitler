import {
  ArrowRightLeft,
  Camera,
  Clapperboard,
  FileVideo,
  LoaderCircle,
  X,
} from "lucide-react";
import { useI18n } from "../../i18n";
import {
  durationMismatch,
  speechSlotName,
  type MediaSlot,
  type SlotName,
} from "../../lib/autoEditSources";
import { formatDuration, formatResolution } from "../../lib/format";
import { basename, normalizeSlashes } from "../../lib/paths";
import {
  autoEdit,
  autoEditStore,
  type AutoEditDraft,
} from "../../state/autoEditStore";
import { useStore } from "../../state/createStore";
import { invoke } from "../../ui/actions";
import { Banner } from "../../ui/Banner";
import { Button } from "../../ui/Button";
import { Card } from "../../ui/Card";
import { DropZone } from "../../ui/DropZone";
import { Segmented } from "../../ui/Segmented";

const slotIcons = {
  gameplay: Clapperboard,
  facecam: Camera,
  single: FileVideo,
};

export function sourceProblems({ mode, slots }: AutoEditDraft) {
  const { gameplay, facecam } = slots;
  const used = mode === "paired" ? [gameplay, facecam] : [slots.single];
  const duplicate =
    mode === "paired" &&
    Boolean(gameplay.path) &&
    normalizeSlashes(gameplay.path).toLowerCase() ===
      normalizeSlashes(facecam.path).toLowerCase();
  const missingAudio = used.some(
    (slot) => slot.analysis && !slot.analysis.audioTracks.length,
  );
  const wrongRate = used.some(({ analysis }) => {
    const fps = analysis?.averageFrameRate;
    return fps != null && Math.abs(fps - 60) > 0.001;
  });
  const gameDuration = gameplay.analysis?.durationSeconds;
  const camDuration = facecam.analysis?.durationSeconds;
  const durationBlocked =
    mode === "paired" &&
    gameDuration != null &&
    camDuration != null &&
    Math.abs(Math.round(gameDuration * 1000) - Math.round(camDuration * 1000)) >
      1000;
  return { duplicate, missingAudio, wrongRate, durationBlocked };
}

function SourceSlot({ name, slot }: { name: SlotName; slot: MediaSlot }) {
  const { t, common } = useI18n();
  const Icon = slotIcons[name];
  const label = t(name);
  const { path, analysis, analyzing, error } = slot;
  const fps = analysis?.averageFrameRate ?? analysis?.nominalFrameRate;
  return (
    <div>
      <div className="slot-head">
        <h3>{label}</h3>
        {path && (
          <Button
            iconOnly
            small
            variant="ghost"
            aria-label={t("removeSource", { source: label })}
            onClick={() => autoEdit.clearSlot(name)}
          >
            <X size={15} />
          </Button>
        )}
      </div>
      <DropZone
        icon={
          analyzing ? (
            <LoaderCircle className="spin" size={20} />
          ) : (
            <Icon size={20} />
          )
        }
        title={
          path ? <span title={path}>{basename(path)}</span> : t("dropVideo")
        }
        filled={Boolean(path)}
        browseLabel={`${common("common.browse")} · ${label}`}
        onBrowse={() => void invoke(() => autoEdit.pickFiles(name))}
        onFiles={(files) =>
          void invoke(() =>
            autoEdit.assignFiles(
              name,
              files
                .map((file) => window.subtitler.filePath(file))
                .filter(Boolean),
            ),
          )
        }
        detail={
          analyzing ? (
            <span className="muted small">{t("analyze")}</span>
          ) : error ? (
            <span className="field-error" role="alert">
              {error}
            </span>
          ) : (
            analysis && (
              <div className="media-meta">
                <span>{formatDuration(analysis.durationSeconds)}</span>
                <span>{formatResolution(analysis.width, analysis.height)}</span>
                {fps != null && (
                  <span>{fps.toFixed(2).replace(/\.?0+$/, "")} fps</span>
                )}
              </div>
            )
          )
        }
      />
    </div>
  );
}

export function SourceCard() {
  const { t } = useI18n();
  const draft = useStore(autoEditStore, (state) => state);
  const { mode, slots } = draft;
  const paired = mode === "paired";
  const mismatch = paired
    ? durationMismatch(slots.gameplay, slots.facecam)
    : null;
  const { duplicate, missingAudio, wrongRate, durationBlocked } =
    sourceProblems(draft);
  const speech = slots[speechSlotName(mode)].analysis?.audioTracks[0];
  const trackLabel = speech
    ? speech.title || t("track", { number: speech.audioIndex + 1 })
    : "";
  return (
    <Card
      title={t("source")}
      icon={<FileVideo size={16} aria-hidden="true" />}
      actions={
        paired && (
          <Button
            small
            disabled={
              (!slots.gameplay.path && !slots.facecam.path) ||
              slots.gameplay.analyzing ||
              slots.facecam.analyzing
            }
            onClick={autoEdit.swapRoles}
          >
            <ArrowRightLeft size={14} aria-hidden="true" />
            {t("swap")}
          </Button>
        )
      }
    >
      <div>
        <Segmented
          label={t("sourceMode")}
          value={mode}
          onChange={autoEdit.setMode}
          options={[
            { value: "paired", label: t("paired") },
            { value: "single", label: t("single") },
          ]}
        />
      </div>
      {paired ? (
        <div className="slot-grid">
          <SourceSlot key="gameplay" name="gameplay" slot={slots.gameplay} />
          <SourceSlot key="facecam" name="facecam" slot={slots.facecam} />
        </div>
      ) : (
        <SourceSlot key="single" name="single" slot={slots.single} />
      )}
      <p className="small muted">
        {t(paired ? "facecamSpeech" : "singleSpeech")}
        {trackLabel && ` · ${t("audioTrack")} · ${trackLabel}`}
      </p>
      {duplicate && <Banner tone="danger" title={t("duplicateSource")} />}
      {missingAudio && <Banner tone="danger" title={t("noAudio")} />}
      {wrongRate && <Banner tone="danger" title={t("wrongRate")} />}
      {mismatch !== null && (
        <Banner
          tone="warn"
          title={t("durationMismatch", { seconds: mismatch.toFixed(1) })}
        />
      )}
      {durationBlocked && <p className="field-error">{t("durationLimit")}</p>}
    </Card>
  );
}
