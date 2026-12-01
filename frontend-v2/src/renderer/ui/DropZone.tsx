import { useState, type ReactNode } from "react";
import { useI18n } from "../i18n";
import { Button } from "./Button";

export function DropZone({
  icon,
  title,
  detail,
  filled,
  disabled,
  onBrowse,
  onFiles,
  browseLabel,
}: {
  icon: ReactNode;
  title: ReactNode;
  detail?: ReactNode;
  filled: boolean;
  disabled?: boolean;
  onBrowse: () => void;
  onFiles: (files: File[]) => void;
  browseLabel?: string;
}) {
  const [over, setOver] = useState(false);
  const { common } = useI18n();
  return (
    <div
      className="dropzone"
      data-over={over && !disabled}
      data-filled={filled}
      onDragOver={(event) => {
        if (!event.dataTransfer.types.includes("Files")) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = disabled ? "none" : "copy";
        if (!disabled) setOver(true);
      }}
      onDragLeave={(event) => {
        if (
          !(event.relatedTarget instanceof Node) ||
          !event.currentTarget.contains(event.relatedTarget)
        )
          setOver(false);
      }}
      onDrop={(event) => {
        event.preventDefault();
        setOver(false);
        if (!disabled && event.dataTransfer.files.length)
          onFiles(Array.from(event.dataTransfer.files));
      }}
    >
      <div className="dropzone-icon" aria-hidden="true">
        {icon}
      </div>
      <div className="dropzone-main">
        <div className="truncate">{title}</div>
        {detail}
      </div>
      <Button
        small
        disabled={disabled}
        onClick={onBrowse}
        aria-label={browseLabel}
      >
        {common("common.browse")}
      </Button>
    </div>
  );
}
