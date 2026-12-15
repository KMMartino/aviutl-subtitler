import { memo, useEffect, useState } from "react";

export const ElapsedTime = memo(function ElapsedTime({ startedAt, elapsedMs }: { startedAt: number | null; elapsedMs: number }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (!startedAt) return;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [startedAt]);
  return <>{formatElapsed(startedAt ? now - startedAt : elapsedMs)}</>;
});

function formatElapsed(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  const minutes = Math.floor(total / 60);
  const seconds = total % 60;
  return `${minutes}m ${seconds.toString().padStart(2, "0")}s`;
}
