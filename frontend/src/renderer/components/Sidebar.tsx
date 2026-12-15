import { memo } from "react";
import { BookOpen, Captions, ChevronsUpDown, Library, ScanSearch, Settings, Wand2 } from "lucide-react";
import { useI18n } from "../i18n";

export type SidebarDestination = "subtitles" | "auto-edit" | "moments" | "library" | "settings";

type Props = {
  active: SidebarDestination;
  /** Active project name; `null` when no project is open. */
  projectName: string | null;
  projectPath?: string;
  projectPanelOpen: boolean;
  taskRunning?: boolean;
  setupIncomplete: boolean;
  disabled?: boolean;
  onSelect(destination: SidebarDestination): void;
  onToggleProjectPanel(): void;
  onOpenSetupGuide(): void;
};

export const PROJECT_DRAWER_ID = "project-drawer";

function Sidebar({
  active,
  projectName,
  projectPath,
  projectPanelOpen,
  taskRunning = false,
  setupIncomplete,
  disabled = false,
  onSelect,
  onToggleProjectPanel,
  onOpenSetupGuide,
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
          <span className="sidebar-logo-mark" aria-hidden="true">
            <svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 64 64" focusable="false">
              <defs>
                <linearGradient id="sb-rail" x2="0.36" y2="1">
                  <stop stopColor="#F60B52" />
                  <stop offset="1" stopColor="#FF93B4" />
                </linearGradient>
                <linearGradient id="sb-field" x2="0.48" y2="1">
                  <stop stopColor="#FF93B4" />
                  <stop offset="1" stopColor="#F60B52" />
                </linearGradient>
                <clipPath id="sb-inner">
                  <rect x="4" y="4" width="56" height="56" />
                </clipPath>
                <clipPath id="sb-film">
                  <path d="M0 0H58L0 58Z" />
                </clipPath>
                <clipPath id="sb-cut">
                  <path d="M64 0V64H0Z" />
                </clipPath>
              </defs>
              <rect width="64" height="64" fill="#000000" />
              <g clipPath="url(#sb-inner)">
                <g transform="translate(4 4) scale(0.875)">
                  <rect width="64" height="64" fill="#000000" />
                  <g clipPath="url(#sb-film)">
                    <path
                      fill="url(#sb-rail)"
                      fillRule="evenodd"
                      d="M4 4H8V60H4Z M12 4H16V60H12Z M16 12H56V16H16Z M16 36H56V40H16Z"
                    />
                    <path
                      fill="#000000"
                      fillRule="evenodd"
                      d="M4 8H8V12H4Z M4 16H8V20H4Z M4 24H8V28H4Z M4 32H8V36H4Z M4 40H8V44H4Z"
                    />
                  </g>
                  <path fill="#FFFFFF" fillRule="evenodd" d="M0 60L60 0H64L0 64Z" />
                  <g clipPath="url(#sb-cut)">
                    <path fill="url(#sb-field)" fillRule="evenodd" d="M0 64L64 0V64Z" />
                    <path fill="#00000033" fillRule="evenodd" d="M0 64L64 0V5L5 64Z" />
                    <path fill="#00000030" fillRule="evenodd" d="M0 64H64V0L60 10V60H12Z" />
                    <g transform="scale(4)">
                      <g transform="translate(0 1)">
                        <path
                          fill="#000000"
                          fillRule="evenodd"
                          d="M7 10h1v1h-1Z M9 9h1v3h-1Z M11 8h1v5h-1Z M13 9h1v3h-1Z M4 14h3v1h-3Z M8 14h4v1h-4Z M13 14h2v1h-2Z"
                        />
                      </g>
                      <path
                        fill="#FFFFFF"
                        fillRule="evenodd"
                        d="M7 10h1v1h-1Z M9 9h1v3h-1Z M11 8h1v5h-1Z M13 9h1v3h-1Z M4 14h3v1h-3Z M8 14h4v1h-4Z M13 14h2v1h-2Z"
                      />
                    </g>
                  </g>
                </g>
              </g>
              <rect x="2" y="2" width="60" height="60" fill="none" stroke="#000000" strokeWidth="4" />
            </svg>
          </span>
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
      </div>
    </aside>
  );
}

export default memo(Sidebar);
