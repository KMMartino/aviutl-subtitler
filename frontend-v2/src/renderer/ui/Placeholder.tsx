import type { LucideIcon } from "lucide-react";
import { useI18n } from "../i18n";

export function Placeholder({
  title,
  description,
  icon: Icon,
}: {
  title: string;
  description: string;
  icon: LucideIcon;
}) {
  const { t } = useI18n();
  return (
    <section className="card placeholder">
      <div className="stack">
        <div className="placeholder-icon">
          <Icon size={24} aria-hidden="true" />
        </div>
        <h1>{title}</h1>
        <p className="muted">{description}</p>
        <p className="small muted">{t("comingSoon")}</p>
      </div>
    </section>
  );
}
