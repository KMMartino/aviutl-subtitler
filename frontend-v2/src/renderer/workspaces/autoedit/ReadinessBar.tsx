import { RefreshCw, ShieldCheck } from "lucide-react";
import { useI18n } from "../../i18n";
import { providerKeys } from "../../lib/readiness";
import { useStore } from "../../state/createStore";
import { readinessStore, recheckReadiness } from "../../state/readinessStore";
import { Button } from "../../ui/Button";
import { Pill } from "../../ui/Pill";
import { ProviderPopover } from "./ProviderPopover";

export function ReadinessBar() {
  const { t } = useI18n();
  const checking = useStore(
    readinessStore,
    (state) => state.status === "checking",
  );
  return (
    <section className="card readiness-bar" aria-label={t("readiness")}>
      {providerKeys.map((key) => (
        <ProviderPopover key={key} provider={key} />
      ))}
      <span className="spacer" />
      <Button small onClick={() => void recheckReadiness()} disabled={checking}>
        <RefreshCw
          size={14}
          className={checking ? "spin" : undefined}
          aria-hidden="true"
        />
        {t("recheck")}
      </Button>
      <Pill tone="info" className="no-billing">
        <ShieldCheck size={14} aria-hidden="true" />
        {t("billing")}
      </Pill>
    </section>
  );
}
