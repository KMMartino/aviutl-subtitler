import { useCallback, useLayoutEffect, useRef } from "react";

/** Stable identity for event handlers that need the latest committed state. */
export function useStableEvent<Args extends unknown[], Result>(handler: (...args: Args) => Result) {
  const current = useRef(handler);
  useLayoutEffect(() => { current.current = handler; });
  return useCallback((...args: Args) => current.current(...args), []);
}
