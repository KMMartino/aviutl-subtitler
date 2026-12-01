import type { ReactNode } from "react";
import type { Tone } from "../lib/readiness";
import { cx } from "../lib/format";

export function Pill({
  children,
  tone = "neutral",
  className,
  onClick,
  expanded,
  controls,
}: {
  children: ReactNode;
  tone?: Tone;
  className?: string;
  onClick?: () => void;
  expanded?: boolean;
  controls?: string;
}) {
  const classes = cx("pill", className);
  if (onClick)
    return (
      <button
        type="button"
        className={classes}
        data-tone={tone}
        onClick={onClick}
        aria-expanded={expanded}
        aria-controls={controls}
      >
        {children}
      </button>
    );
  return (
    <span className={classes} data-tone={tone}>
      {children}
    </span>
  );
}
