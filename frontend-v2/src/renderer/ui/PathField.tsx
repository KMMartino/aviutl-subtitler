import type { InputHTMLAttributes } from "react";
import { useI18n } from "../i18n";
import { Button } from "./Button";

type Props = InputHTMLAttributes<HTMLInputElement> & {
  onBrowse: () => void;
  browseLabel?: string;
};

export function PathField({
  onBrowse,
  browseLabel,
  disabled,
  ...input
}: Props) {
  const { common } = useI18n();
  return (
    <div className="path-field">
      <input
        {...input}
        type="text"
        className="input input-mono"
        spellCheck={false}
        disabled={disabled}
      />
      <Button onClick={onBrowse} disabled={disabled} aria-label={browseLabel}>
        {common("common.browse")}
      </Button>
    </div>
  );
}
