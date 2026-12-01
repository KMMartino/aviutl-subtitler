import {
  AudioLines,
  Captions,
  Clapperboard,
  FolderOpen,
  PanelLeftClose,
  PanelLeftOpen,
  Scissors,
  Settings,
  type LucideIcon,
} from "lucide-react";
import { useI18n } from "../i18n";
import { useStore } from "../state/createStore";
import { needsAttention, readinessStore } from "../state/readinessStore";
import { ui, uiStore, type Workspace } from "../state/uiStore";

const destinations: { id: Workspace; icon: LucideIcon }[] = [
  { id: "subtitles", icon: Captions },
  { id: "autoedit", icon: Scissors },
  { id: "moments", icon: Clapperboard },
  { id: "library", icon: FolderOpen },
  { id: "settings", icon: Settings },
];

export function NavRail() {
  const { t, common } = useI18n();
  const { workspace, navPinned } = useStore(uiStore, (state) => state);
  const attention = useStore(readinessStore, needsAttention);
  const pinLabel = t(navPinned ? "unpinNav" : "pinNav");
  const PinIcon = navPinned ? PanelLeftClose : PanelLeftOpen;
  return (
    <nav className="nav-rail" aria-label={t("workspaceNav")}>
      <div className="nav-brand" title={t("studio")}>
        <div className="nav-brand-mark">
          <AudioLines size={16} aria-hidden="true" />
        </div>
        <span className="nav-brand-text truncate">{t("studio")}</span>
      </div>
      {destinations.map(({ id, icon: Icon }) => {
        const label = id === "settings" ? common("settings.title") : t(id);
        const warn = id === "settings" && attention;
        return (
          <button
            type="button"
            key={id}
            className="nav-item"
            title={label}
            aria-label={warn ? `${label} · ${t("providersBlocked")}` : label}
            aria-current={workspace === id ? "page" : undefined}
            onClick={() => {
              if (id === "settings") ui.openSettings();
              else ui.navigate(id);
            }}
          >
            <Icon size={18} aria-hidden="true" />
            <span className="nav-label">{label}</span>
            {warn && <span className="nav-dot" aria-hidden="true" />}
          </button>
        );
      })}
      <div className="nav-spacer" />
      <button
        className="nav-item"
        type="button"
        onClick={ui.togglePinned}
        aria-pressed={navPinned}
        aria-label={pinLabel}
        title={pinLabel}
      >
        <PinIcon size={18} aria-hidden="true" />
        <span className="nav-label">{pinLabel}</span>
      </button>
    </nav>
  );
}
