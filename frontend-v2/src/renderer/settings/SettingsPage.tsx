import {
  CircleHelp,
  Clapperboard,
  Info,
  Palette,
  Plug,
  Wrench,
} from "lucide-react";
import { useI18n } from "../i18n";
import { useStore } from "../state/createStore";
import { ui, uiStore } from "../state/uiStore";
import { Button } from "../ui/Button";
import { AboutSection } from "./AboutSection";
import { AppearanceSection } from "./AppearanceSection";
import { ProvidersSection } from "./ProvidersSection";
import { ShortVideoSection } from "./ShortVideoSection";
import { ToolsSection } from "./ToolsSection";

const sections = {
  providers: { icon: Plug, Component: ProvidersSection },
  shortvideo: { icon: Clapperboard, Component: ShortVideoSection },
  tools: { icon: Wrench, Component: ToolsSection },
  appearance: { icon: Palette, Component: AppearanceSection },
  about: { icon: Info, Component: AboutSection },
} as const;
const sectionIds = Object.keys(sections) as Array<keyof typeof sections>;

export function SettingsPage() {
  const { t, common } = useI18n();
  const section = useStore(uiStore, (state) => state.settingsSection);
  const { Component } = sections[section];
  return (
    <div className="settings-layout">
      <nav className="settings-nav" aria-label={t("settingsNav")}>
        {sectionIds.map((id) => {
          const { icon: Icon } = sections[id];
          return (
            <button
              className="nav-item"
              type="button"
              key={id}
              aria-current={id === section ? "page" : undefined}
              onClick={() => ui.setSettingsSection(id)}
            >
              <Icon size={17} aria-hidden="true" />
              {t(id)}
            </button>
          );
        })}
      </nav>
      <div className="settings-section">
        <header className="workspace-head">
          <h1>{common("settings.title")}</h1>
          <Button small onClick={ui.openWizard}>
            <CircleHelp size={14} aria-hidden="true" />
            {t("setupGuide")}
          </Button>
        </header>
        <Component />
      </div>
    </div>
  );
}
