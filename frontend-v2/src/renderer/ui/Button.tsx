import type { ButtonHTMLAttributes } from "react";
import { cx } from "../lib/format";

type Props = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "default" | "primary" | "ghost" | "danger";
  small?: boolean;
  iconOnly?: boolean;
};

export function Button({
  variant = "default",
  small,
  iconOnly,
  className,
  type = "button",
  ...props
}: Props) {
  return (
    <button
      {...props}
      type={type}
      className={cx(
        "btn",
        variant !== "default" && "btn-" + variant,
        small && "btn-sm",
        iconOnly && "btn-icon",
        className,
      )}
    />
  );
}
