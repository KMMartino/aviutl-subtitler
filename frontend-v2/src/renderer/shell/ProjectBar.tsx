import { PanelRight } from "lucide-react";
import type { ReactNode } from "react";
import { useI18n } from "../i18n";
import { useStore } from "../state/createStore";
import type { RunStatus } from "../state/runReducer";
import { runStore } from "../state/runStore";
import { saveSettings, settingsStore } from "../state/settingsStore";
import { ui, uiStore } from "../state/uiStore";
import { invoke } from "../ui/actions";
import { Button } from "../ui/Button";
import { Pill } from "../ui/Pill";
import { Segmented } from "../ui/Segmented";
import { ProjectSwitcher } from "./ProjectSwitcher";

const statusTones = {
  idle: "neutral",
  starting: "info",
  running: "info",
  needs_review: "warn",
  stopping: "info",
  interrupted: "warn",
  failed: "danger",
  complete: "ok",
} as const satisfies Record<RunStatus, string>;

export function LocaleToggle() {
  const { locale, common } = useI18n();
  const loaded = useStore(settingsStore, (state) => state.status === "ready");
  return (
    <Segmented
      label={common("settings.language.label")}
      value={locale}
      disabled={!loaded}
      options={[
        {
          value: "en",
          label: (
            <span lang="en" aria-label="English">
              EN
            </span>
          ),
        },
        {
          value: "ja",
          label: (
            <span lang="ja" aria-label="日本語">
              JA
            </span>
          ),
        },
      ]}
      onChange={(appLocale) => void invoke(() => saveSettings({ appLocale }))}
    />
  );
}

export function ProjectBar({
  projectSwitcher,
}: {
  projectSwitcher?: ReactNode;
}) {
  const { t } = useI18n();
  const open = useStore(uiStore, (state) => state.drawerOpen);
  const status = useStore(runStore, (state) => state.status);
  return (
    <header className="project-bar">
      {projectSwitcher ?? <ProjectSwitcher />}
      <div className="project-bar-spacer" />
      <Pill tone={statusTones[status]}>{t(status)}</Pill>
      <LocaleToggle />
      <Button
        iconOnly
        variant="ghost"
        title={t("activity")}
        aria-label={t("activity")}
        aria-expanded={open}
        aria-controls="studio-activity"
        onClick={() => ui.setDrawer(!open)}
      >
        <PanelRight size={18} aria-hidden="true" />
      </Button>
    </header>
  );
}
