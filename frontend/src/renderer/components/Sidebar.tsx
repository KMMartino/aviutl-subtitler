import { BookOpen, Captions, ChevronsUpDown, Film, Library, ScanSearch, Settings, Wand2 } from "lucide-react";
import type { AppLocale } from "../../shared/i18n";
import { useI18n } from "../i18n";

export type SidebarDestination = "subtitles" | "auto-edit" | "moments" | "library" | "settings";

type Props = {
  active: SidebarDestination;
  /** Active project name; `null` when no project is open. */
  projectName: string | null;
  projectPath?: string;
  projectPanelOpen: boolean;
  taskRunning?: boolean;
  locale: AppLocale;
  setupIncomplete: boolean;
  disabled?: boolean;
  onSelect(destination: SidebarDestination): void;
  onToggleProjectPanel(): void;
  onOpenSetupGuide(): void;
  onLocale(locale: AppLocale): void;
};

export const PROJECT_DRAWER_ID = "project-drawer";

export default function Sidebar({
  active,
  projectName,
  projectPath,
  projectPanelOpen,
  taskRunning = false,
  locale,
  setupIncomplete,
  disabled = false,
  onSelect,
  onToggleProjectPanel,
  onOpenSetupGuide,
  onLocale,
}: Props) {
  const { t } = useI18n();
  const projectLabel = projectName?.trim() || t("sidebar.noProject");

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
          <span className="sidebar-logo-mark" aria-hidden="true"><Film size={14} /></span>
          <span className="sidebar-logo-name">SubUtl</span>
        </div>
      </div>

      <div className="sidebar-project-block">
        <span className="sidebar-section-label">{t("sidebar.project")}</span>
        <button
          type="button"
          className={`sidebar-project${projectPanelOpen ? " open" : ""}${projectName ? "" : " empty"}`}
          aria-haspopup="dialog"
          aria-expanded={projectPanelOpen}
          aria-controls={PROJECT_DRAWER_ID}
          aria-label={`${t("sidebar.openProjectPanel")}: ${projectLabel}`}
          title={projectPath ? `${projectLabel}\n${projectPath}` : projectLabel}
          onClick={onToggleProjectPanel}
        >
          <span className="sidebar-project-name">{projectLabel}</span>
          {taskRunning && <span className="sidebar-project-live" title={t("sidebar.taskRunning")} aria-hidden="true" />}
          <ChevronsUpDown size={13} aria-hidden="true" />
        </button>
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
              <Icon size={15} />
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
          <Settings size={15} />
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
          <BookOpen size={15} />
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
