import { useCallback, useEffect, useRef, useMemo } from "react";
import { DEFAULT_LOG_LIMIT, LogBuffer } from "../lib/logBuffer";

const FLUSH_INTERVAL_MS = 50;

export function useBatchedLog(limit = DEFAULT_LOG_LIMIT) {
  const buffer = useRef(new LogBuffer(limit));
  const timer = useRef<number | null>(null);
  const logs = useMemo(() => {
    let snapshot = "";
    const listeners = new Set<() => void>();
    return {
      getSnapshot: () => snapshot,
      subscribe(listener: () => void) {
        listeners.add(listener);
        return () => { listeners.delete(listener); };
      },
      publish(text: string) {
        snapshot = text;
        for (const listener of listeners) listener();
      },
    };
  }, []);

  const flush = useCallback(() => {
    timer.current = null;
    logs.publish(buffer.current.value());
  }, [logs]);

  const schedule = useCallback(() => {
    if (timer.current === null) timer.current = window.setTimeout(flush, FLUSH_INTERVAL_MS);
  }, [flush]);

  const append = useCallback((text: string) => {
    buffer.current.append(text);
    schedule();
  }, [schedule]);

  const replace = useCallback((text: string) => {
    buffer.current.replace(text);
    if (timer.current !== null) window.clearTimeout(timer.current);
    flush();
  }, [flush]);

  const clear = useCallback(() => replace(""), [replace]);

  useEffect(() => () => {
    if (timer.current !== null) window.clearTimeout(timer.current);
  }, []);

  return { logs, append, replace, clear };
}

export type LogSource = string | ReturnType<typeof useBatchedLog>["logs"];
