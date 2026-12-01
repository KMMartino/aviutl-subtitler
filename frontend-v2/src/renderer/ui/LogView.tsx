import { useLayoutEffect, useRef } from "react";
import { useI18n } from "../i18n";
import { cx } from "../lib/format";

export function LogView({ text }: { text: string }) {
  const { t } = useI18n();
  const log = useRef<HTMLPreElement>(null);
  const follow = useRef(true);
  useLayoutEffect(() => {
    const view = log.current;
    if (view && follow.current) view.scrollTop = view.scrollHeight;
  }, [text]);

  return (
    <pre
      ref={log}
      className={cx("logview", !text && "logview-empty")}
      tabIndex={0}
      aria-label={t("activity")}
      onScroll={(event) => {
        const view = event.currentTarget;
        follow.current =
          view.scrollHeight - view.scrollTop - view.clientHeight < 24;
      }}
    >
      {text || t("logEmpty")}
    </pre>
  );
}
