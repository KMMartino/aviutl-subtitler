import { AlertCircle, AlertTriangle, CheckCircle2, Info } from "lucide-react";
import type { ReactNode } from "react";
import type { Tone } from "../lib/readiness";

const icons = {
  ok: CheckCircle2,
  warn: AlertTriangle,
  danger: AlertCircle,
  info: Info,
  neutral: Info,
};

export function Banner({
  title,
  children,
  actions,
  tone = "info",
}: {
  title: ReactNode;
  children?: ReactNode;
  actions?: ReactNode;
  tone?: Tone;
}) {
  const Icon = icons[tone];
  return (
    <div className="banner" data-tone={tone}>
      <Icon className="banner-icon" size={18} aria-hidden="true" />
      <div className="banner-body">
        <strong>{title}</strong>
        {children}
      </div>
      {actions && <div className="banner-actions">{actions}</div>}
    </div>
  );
}
