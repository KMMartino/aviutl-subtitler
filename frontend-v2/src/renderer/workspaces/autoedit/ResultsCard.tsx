import type { AutoEditOutputs } from "@canon/renderer/lib/types";
import { Copy, FileOutput, FolderOpen } from "lucide-react";
import { useI18n } from "../../i18n";
import { basename } from "../../lib/paths";
import { copyText, invoke } from "../../ui/actions";
import { Button } from "../../ui/Button";
import { Card } from "../../ui/Card";

export function ResultsCard({
  outputs,
}: {
  outputs: Partial<AutoEditOutputs>;
}) {
  const { t } = useI18n();
  const rows = [
    ...(outputs.exo_path
      ? [{ path: outputs.exo_path, label: t("mainEdit") }]
      : []),
    ...(outputs.narration_exo_paths ?? [])
      .filter(Boolean)
      .map((path, index) => ({
        path,
        label: t("narrationEdit", { number: index + 1 }),
      })),
  ];
  if (!rows.length) return null;
  return (
    <Card
      title={t("results")}
      icon={<FileOutput size={16} aria-hidden="true" />}
    >
      <div>
        {rows.map(({ path, label }, index) => (
          <div className="result-row" key={`${path}-${index}`}>
            <div className="result-path">
              <h3>{label}</h3>
              <div className="truncate mono muted" title={path}>
                {basename(path)}
              </div>
            </div>
            <Button
              small
              aria-label={`${t("copyPath")} · ${label}`}
              onClick={() => void copyText(path, t("copied"))}
            >
              <Copy size={14} aria-hidden="true" />
              {t("copyPath")}
            </Button>
            <Button
              small
              aria-label={`${t("openFolder")} · ${label}`}
              onClick={() =>
                void invoke(() => window.subtitler.showItemInFolder(path))
              }
            >
              <FolderOpen size={14} aria-hidden="true" />
              {t("openFolder")}
            </Button>
          </div>
        ))}
      </div>
    </Card>
  );
}
