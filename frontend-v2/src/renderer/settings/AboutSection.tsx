import { Copy } from "lucide-react";
import { useI18n } from "../i18n";
import { buildDiagnostics } from "../lib/diagnostics";
import { useStore } from "../state/createStore";
import { readinessStore } from "../state/readinessStore";
import { settingsStore } from "../state/settingsStore";
import { copyText } from "../ui/actions";
import { Button } from "../ui/Button";
import { Card } from "../ui/Card";
import { version } from "../../../package.json";

export function AboutSection() {
  const { t } = useI18n();
  const settings = useStore(settingsStore, (state) => state.settings);
  const readiness = useStore(readinessStore, (state) => state.result);
  const hide = (value: string | undefined) => (value ? "[redacted]" : "");
  const diagnostics = buildDiagnostics({
    appVersion: version,
    settings: settings && {
      ...settings,
      envFile: hide(settings.envFile),
      codexHome: hide(settings.codexHome),
      pythonPath: hide(settings.pythonPath),
    },
    readiness: readiness && {
      ...readiness,
      codex_home: hide(readiness.codex_home),
      providers: Object.fromEntries(
        Object.entries(readiness.providers).map(([key, value]) => [
          key,
          { status: value.status, detail: "", remediation: "" },
        ]),
      ),
    },
    userAgent: navigator.userAgent,
    runtime: null,
  });

  return (
    <>
      <Card title={t("studio")}>
        <p className="mono">{version}</p>
      </Card>
      <Card
        title={t("diagnostics")}
        actions={
          <Button small onClick={() => void copyText(diagnostics, t("copied"))}>
            <Copy size={14} aria-hidden="true" />
            {t("copyDiagnostics")}
          </Button>
        }
      >
        <p className="small muted">{t("diagnosticsHelp")}</p>
        <pre className="diagnostics" tabIndex={0}>
          {diagnostics}
        </pre>
      </Card>
    </>
  );
}
