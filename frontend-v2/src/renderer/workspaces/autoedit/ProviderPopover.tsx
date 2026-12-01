import { useI18n } from "../../i18n";
import { providerView, type ProviderKey } from "../../lib/readiness";
import { useStore } from "../../state/createStore";
import { readinessStore } from "../../state/readinessStore";
import { ui } from "../../state/uiStore";
import { Button } from "../../ui/Button";
import { Pill } from "../../ui/Pill";
import { Popover } from "../../ui/Popover";

export function ProviderPopover({ provider }: { provider: ProviderKey }) {
  const { t, common, statusLabel } = useI18n();
  const { result, status, error } = useStore(readinessStore, (state) => state);
  const view = providerView(status === "error" ? null : result, provider);
  const checking = status === "checking";
  const label = checking
    ? common("common.checking")
    : view
      ? statusLabel(view.status)
      : t("pendingCheck");

  return (
    <Popover
      trigger={(props) => (
        <Pill {...props} tone={checking ? "neutral" : view?.tone}>
          {t(provider)} · {label}
        </Pill>
      )}
    >
      {(close) => (
        <>
          <h3>{t(provider)}</h3>
          <p className="small">{error || view?.detail || label}</p>
          {!error && view?.remediation && (
            <p className="small muted">{view.remediation}</p>
          )}
          <div className="row">
            <Button
              small
              onClick={() => {
                close();
                ui.openSettings();
              }}
            >
              {common("run.openSettings")}
            </Button>
          </div>
        </>
      )}
    </Popover>
  );
}
