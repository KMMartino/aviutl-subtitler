import { FileVideo, LoaderCircle } from "lucide-react";
import type { AudioTrackInfo } from "@canon/renderer/lib/types";
import { useI18n } from "../i18n";
import type { MediaSlot } from "../lib/autoEditSources";
import { formatDuration } from "../lib/format";
import { basename } from "../lib/paths";
import { invoke } from "./actions";
import { DropZone } from "./DropZone";
import { Field } from "./Field";

export function MediaInput({
  slot,
  label,
  disabled,
  onChange,
}: {
  slot: MediaSlot;
  label: string;
  disabled?: boolean;
  onChange: (path: string) => Promise<void>;
}) {
  const { common, t } = useI18n();
  return (
    <DropZone
      icon={
        slot.analyzing ? (
          <LoaderCircle className="spin" size={20} />
        ) : (
          <FileVideo size={20} />
        )
      }
      title={
        slot.path ? (
          <span title={slot.path}>{basename(slot.path)}</span>
        ) : (
          t("dropVideo")
        )
      }
      detail={
        slot.error ? (
          <span className="field-error" role="alert">
            {slot.error}
          </span>
        ) : (
          slot.analysis && (
            <span className="media-meta">
              {formatDuration(slot.analysis.durationSeconds)}
            </span>
          )
        )
      }
      filled={Boolean(slot.path)}
      disabled={disabled}
      browseLabel={`${common("common.browse")} · ${label}`}
      onBrowse={() =>
        void invoke(async () => {
          const path = await window.subtitler.chooseInputFile(
            slot.path || undefined,
          );
          if (path) await onChange(path);
        })
      }
      onFiles={([file]) => {
        const path = window.subtitler.filePath(file);
        if (path) void invoke(() => onChange(path));
      }}
    />
  );
}

export function AudioTrackField({
  label,
  tracks,
  value,
  onChange,
}: {
  label: string;
  tracks: AudioTrackInfo[];
  value: number;
  onChange: (track: number) => void;
}) {
  const { common } = useI18n();
  return (
    <Field label={label}>
      {(props) => (
        <select
          {...props}
          className="input"
          value={value}
          onChange={(event) => onChange(Number(event.target.value))}
        >
          {tracks.map((track) => (
            <option key={track.audioIndex} value={track.audioIndex}>
              {[
                common("additional.trackNumber", {
                  number: track.audioIndex + 1,
                }),
                track.title,
                track.language,
                track.codec,
              ]
                .filter(Boolean)
                .join(" · ")}
            </option>
          ))}
        </select>
      )}
    </Field>
  );
}
