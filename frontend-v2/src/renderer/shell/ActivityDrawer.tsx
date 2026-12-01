import { X } from "lucide-react";
import { useI18n } from "../i18n";
import { useStore } from "../state/createStore";
import { runStore } from "../state/runStore";
import { ui, uiStore } from "../state/uiStore";
import { Button } from "../ui/Button";
import { LogView } from "../ui/LogView";

export function ActivityDrawer() {
  const open = useStore(uiStore, (state) => state.drawerOpen);
  const logs = useStore(runStore, (state) => state.logs);
  const { t } = useI18n();
  return (
    <aside
      className="activity-drawer"
      id="studio-activity"
      data-open={open}
      aria-label={t("activity")}
      aria-hidden={!open}
    >
      {open && (
        <div className="activity-drawer-inner">
          <header className="drawer-head">
            <h2>{t("activity")}</h2>
            <Button
              variant="ghost"
              iconOnly
              small
              aria-label={t("close")}
              onClick={() => ui.setDrawer(false)}
            >
              <X size={16} />
            </Button>
          </header>
          <LogView text={logs} />
        </div>
      )}
    </aside>
  );
}
