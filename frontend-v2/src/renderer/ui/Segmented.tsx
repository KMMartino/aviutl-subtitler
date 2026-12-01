import type { KeyboardEvent, ReactNode } from "react";
import { cx } from "../lib/format";

export function Segmented<T extends string>({
  label,
  options,
  value,
  onChange,
  disabled,
  swatches = false,
}: {
  label: string;
  options: ReadonlyArray<{ value: T; label: ReactNode }>;
  value: T;
  onChange: (value: T) => void;
  disabled?: boolean;
  swatches?: boolean;
}) {
  function move(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    const direction = {
      ArrowLeft: -1,
      ArrowUp: -1,
      ArrowRight: 1,
      ArrowDown: 1,
    }[event.key];
    if (!direction) return;
    event.preventDefault();
    const next = (index + direction + options.length) % options.length;
    onChange(options[next].value);
    const buttons =
      event.currentTarget.parentElement?.querySelectorAll("button");
    buttons?.[next]?.focus();
  }
  return (
    <div
      className={swatches ? "swatches" : "segmented"}
      role="radiogroup"
      aria-label={label}
    >
      {options.map((option, index) => (
        <button
          key={option.value}
          type="button"
          className={cx(swatches && "swatch")}
          role="radio"
          aria-checked={value === option.value}
          tabIndex={
            value === option.value ||
            (index === 0 && !options.some((item) => item.value === value))
              ? 0
              : -1
          }
          disabled={disabled}
          onClick={() => onChange(option.value)}
          onKeyDown={(event) => move(event, index)}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}
