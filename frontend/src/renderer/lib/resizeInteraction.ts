export function clampResize(value: number, minimum: number, maximum: number): number {
  return Math.min(maximum, Math.max(minimum, value));
}

export function resizeFromKey(
  value: number,
  key: string,
  orientation: "vertical" | "horizontal",
  minimum: number,
  maximum: number,
  largeStep = false,
): number | null {
  const step = largeStep ? 5 : 1;
  if (key === "Home") return minimum;
  if (key === "End") return maximum;
  if (orientation === "vertical") {
    if (key === "ArrowLeft") return clampResize(value - step, minimum, maximum);
    if (key === "ArrowRight") return clampResize(value + step, minimum, maximum);
  } else {
    if (key === "ArrowUp") return clampResize(value + step, minimum, maximum);
    if (key === "ArrowDown") return clampResize(value - step, minimum, maximum);
  }
  return null;
}

/** Keep live sizing out of React. Pointer capture routes moves back to the handle. */
export function startResize(
  event: React.PointerEvent<HTMLDivElement>,
  property: "--input-width" | "--logs-height" | "--library-left-width" | "--library-right-width",
  edge: "left" | "right" | "bottom",
  minimum: number,
  maximum: number,
  commit: (value: number) => void,
) {
  const handle = event.currentTarget;
  const pane = handle.parentElement;
  if (!pane || event.button !== 0 || !event.isPrimary) return;
  const bounds = pane.getBoundingClientRect();
  const { pointerId } = event;
  handle.setPointerCapture(pointerId);
  pane.classList.add("is-resizing");
  let frame = 0;
  let value: number | undefined;
  const paint = () => {
    frame = 0;
    if (value !== undefined) pane.style.setProperty(property, value + "%");
  };
  const move = (pointer: PointerEvent) => {
    if (pointer.pointerId !== pointerId) return;
    const fraction = edge === "bottom" ? (bounds.bottom - pointer.clientY) / bounds.height
      : edge === "right" ? (bounds.right - pointer.clientX) / bounds.width
      : (pointer.clientX - bounds.left) / bounds.width;
    value = clampResize(fraction * 100, minimum, maximum);
    if (!frame) frame = requestAnimationFrame(paint);
  };
  const finish = (pointer: PointerEvent) => {
    if (pointer.pointerId !== pointerId) return;
    handle.removeEventListener("pointermove", move);
    handle.removeEventListener("pointerup", finish);
    handle.removeEventListener("pointercancel", finish);
    handle.removeEventListener("lostpointercapture", finish);
    if (frame) {
      cancelAnimationFrame(frame);
      paint();
    }
    pane.classList.remove("is-resizing");
    if (value !== undefined) commit(value);
  };
  handle.addEventListener("pointermove", move);
  handle.addEventListener("pointerup", finish);
  handle.addEventListener("pointercancel", finish);
  handle.addEventListener("lostpointercapture", finish);
}
