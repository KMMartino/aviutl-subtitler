import type { LogSource } from "../hooks/useBatchedLog";
import { Copy, Trash2 } from "lucide-react";
import { memo, useSyncExternalStore, useMemo, useEffect, useRef, useState } from "react";
import { useI18n } from "../i18n";

type Props = {
  logs: LogSource;
  onClear(): void;
  /** `console` renders a compact, borderless log for the Auto-Edit pipeline rail. */
  variant?: "panel" | "console";
};

const noSubscription = () => () => {};

function LogViewer({ logs: source, onClear, variant = "panel" }: Props) {
  const snapshot = typeof source === "string" ? () => source : source.getSnapshot;
  const logs = useSyncExternalStore(typeof source === "string" ? noSubscription : source.subscribe, snapshot, snapshot);
  const { t } = useI18n();
  const [autoScroll, setAutoScroll] = useState(true);
  // Wrap visible lines without reflowing the entire history on width changes.
  const content = useMemo(() => {
    if (variant !== "console" || logs.length < 8192) return logs;
    const chunks = [];
    let start = 0;
    let lines = 0;
    for (let i = 0; i < logs.length; i++) {
      if (logs[i] === "\n" && ++lines === 32) {
        chunks.push(<span className="log-chunk" key={start}>{logs.slice(start, i + 1)}</span>);
        start = i + 1;
        lines = 0;
      }
    }
    return <>{chunks}{logs.slice(start)}</>;
  }, [logs, variant]);
  const ref = useRef<HTMLPreElement>(null);
  useEffect(() => {
    if (autoScroll && ref.current) ref.current.scrollTop = ref.current.scrollHeight;
  }, [logs, autoScroll]);

  if (variant === "console") {
    return (
      <section className="log-console" aria-label={t("logs.title")}>
        <div className="log-console-head">
          <span className="ae-kicker">{t("logs.title")}</span>
          <span className="log-console-actions">
            <label className="check compact"><input type="checkbox" checked={autoScroll} onChange={(event) => setAutoScroll(event.target.checked)} /> {t("logs.autoScroll")}</label>
            <button type="button" className="ghost-icon sm" aria-label={t("common.copy")} title={t("common.copy")} onClick={() => navigator.clipboard.writeText(logs)}><Copy size={13} /></button>
            <button type="button" className="ghost-icon sm" aria-label={t("common.clear")} title={t("common.clear")} onClick={onClear}><Trash2 size={13} /></button>
          </span>
        </div>
        <pre ref={ref}>{content}</pre>
      </section>
    );
  }

  return (
    <section className="panel log-panel">
      <div className="panel-title">
        {t("logs.title")}
        <span className="panel-actions">
          <label className="check compact"><input type="checkbox" checked={autoScroll} onChange={(event) => setAutoScroll(event.target.checked)} /> {t("logs.autoScroll")}</label>
          <button onClick={() => navigator.clipboard.writeText(logs)}><Copy size={15} /> {t("common.copy")}</button>
          <button onClick={onClear}><Trash2 size={15} /> {t("common.clear")}</button>
        </span>
      </div>
      <pre ref={ref}>{logs}</pre>
    </section>
  );
}

export default memo(LogViewer);
