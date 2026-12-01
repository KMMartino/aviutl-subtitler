import { BookOpen, Captions, Film, Library, ScanSearch, Settings, Wand2 } from "lucide-react";
import type { AppLocale } from "../../shared/i18n";
import { useI18n } from "../i18n";

export type SidebarDestination = "subtitles" | "auto-edit" | "moments" | "library" | "settings";

type Props = {
  active: SidebarDestination;
  projectLabel: string;
  projectRoot: string;
  locale: AppLocale;
  setupIncomplete: boolean;
  disabled?: boolean;
  onSelect(destination: SidebarDestination): void;
  onOpenSetupGuide(): void;
  onLocale(locale: AppLocale): void;
};

export default function Sidebar({
  active,
  projectLabel,
  projectRoot,
  locale,
  setupIncomplete,
  disabled = false,
  onSelect,
  onOpenSetupGuide,
  onLocale,
}: Props) {
  const { t } = useI18n();

  const navItems: Array<{ id: SidebarDestination; label: string; icon: typeof Captions }> = [
    { id: "subtitles", label: t("sidebar.subtitles"), icon: Captions },
    { id: "auto-edit", label: t("sidebar.autoEdit"), icon: Wand2 },
    { id: "moments", label: t("sidebar.moments"), icon: ScanSearch },
    { id: "library", label: t("sidebar.library"), icon: Library },
  ];

  return (
    <aside className="app-sidebar" aria-label="SubUtl">
      <div className="sidebar-brand">
        <div className="sidebar-logo">
          <span className="sidebar-logo-mark" aria-hidden="true"><Film size={16} /></span>
          <span className="sidebar-logo-name">SubUtl</span>
        </div>
        <div className="sidebar-workspace" title={projectRoot}>{projectLabel}</div>
      </div>

      <nav className="sidebar-nav" aria-label="Primary">
        {navItems.map((item) => {
          const Icon = item.icon;
          const isActive = active === item.id;
          return (
            <button
              key={item.id}
              type="button"
              className={`sidebar-item${isActive ? " active" : ""}`}
              aria-current={isActive ? "page" : undefined}
              disabled={disabled && item.id !== "library" && item.id !== active}
              onClick={() => onSelect(item.id)}
            >
              <Icon size={16} />
              <span>{item.label}</span>
            </button>
          );
        })}
      </nav>

      <div className="sidebar-footer">
        <button
          type="button"
          className={`sidebar-item${active === "settings" ? " active" : ""}`}
          aria-current={active === "settings" ? "page" : undefined}
          onClick={() => onSelect("settings")}
          title={setupIncomplete ? t("sidebar.setupIncomplete") : undefined}
        >
          <Settings size={16} />
          <span>{t("sidebar.settings")}</span>
          {setupIncomplete && (
            <span
              className="sidebar-attention-dot"
              role="status"
              aria-label={t("sidebar.setupIncomplete")}
              title={t("sidebar.setupIncomplete")}
            />
          )}
        </button>

        <button
          type="button"
          className="sidebar-item sidebar-guide-btn"
          onClick={onOpenSetupGuide}
        >
          <BookOpen size={16} />
          <span>{t("sidebar.setupGuide")}</span>
        </button>

        <div className="sidebar-locale-toggle" role="group" aria-label={t("sidebar.languageAria")}>
          <button
            type="button"
            className={locale === "en" ? "active" : ""}
            aria-pressed={locale === "en"}
            onClick={() => onLocale("en")}
          >
            EN
          </button>
          <button
            type="button"
            className={locale === "ja" ? "active" : ""}
            aria-pressed={locale === "ja"}
            onClick={() => onLocale("ja")}
          >
            JA
          </button>
        </div>
      </div>
    </aside>
  );
}
