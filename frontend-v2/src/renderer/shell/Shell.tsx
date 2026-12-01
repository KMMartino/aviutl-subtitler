import type { ReactNode } from "react";
import { useStore } from "../state/createStore";
import { uiStore } from "../state/uiStore";
import { ActivityDrawer } from "./ActivityDrawer";
import { NavRail } from "./NavRail";
import { ProjectBar } from "./ProjectBar";
import { Toasts } from "./Toasts";

export function Shell({
  children,
  projectSwitcher,
}: {
  children: ReactNode;
  projectSwitcher?: ReactNode;
}) {
  const pinned = useStore(uiStore, (state) => state.navPinned);
  return (
    <>
      <div
        className="shell"
        data-pinned={pinned}
        onDragOver={(event) => {
          if (event.dataTransfer.types.includes("Files"))
            event.preventDefault();
        }}
        onDrop={(event) => {
          if (event.dataTransfer.types.includes("Files"))
            event.preventDefault();
        }}
      >
        <NavRail />
        <div className="shell-main">
          <ProjectBar projectSwitcher={projectSwitcher} />
          <main className="workspace">{children}</main>
        </div>
        <ActivityDrawer />
      </div>
      <Toasts />
    </>
  );
}
