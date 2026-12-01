import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";

export function Popover({
  trigger,
  children,
}: {
  trigger: (props: {
    onClick: () => void;
    expanded: boolean;
    controls: string;
  }) => ReactNode;
  children: (close: () => void) => ReactNode;
}) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const anchor = useRef<HTMLDivElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const close = () => setOpen(false);
  useEffect(() => {
    if (!open) return;
    function outside(event: PointerEvent) {
      if (
        event.target instanceof Node &&
        !anchor.current?.contains(event.target)
      )
        close();
    }
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, [open]);
  useLayoutEffect(() => {
    const button = anchor.current;
    const popup = panel.current;
    const workspace = button?.closest(".workspace");
    if (!open || !button || !popup || !workspace) return;
    const position = () => {
      const bounds = workspace.getBoundingClientRect();
      const origin = button.getBoundingClientRect().left;
      const left = Math.max(
        bounds.left + 8,
        Math.min(origin, bounds.right - popup.offsetWidth - 8),
      );
      popup.style.left = `${left - origin}px`;
    };
    position();
    const observer = new ResizeObserver(position);
    observer.observe(workspace);
    return () => observer.disconnect();
  }, [open]);

  return (
    <div
      ref={anchor}
      className="popover-anchor"
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) close();
      }}
      onKeyDown={(event) => {
        if (!open || event.key !== "Escape") return;
        event.stopPropagation();
        anchor.current?.querySelector("button")?.focus();
        close();
      }}
    >
      {trigger({
        onClick: () => setOpen((value) => !value),
        expanded: open,
        controls: id,
      })}
      {open && (
        <div className="popover" id={id} ref={panel}>
          {children(close)}
        </div>
      )}
    </div>
  );
}
