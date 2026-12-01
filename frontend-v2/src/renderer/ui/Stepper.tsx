import { Check, Circle, LoaderCircle, RotateCcw, X } from "lucide-react";
import { useI18n } from "../i18n";
import type { StageStatus } from "../state/runReducer";
import { Pill } from "./Pill";

const statusIcon = {
  pending: Circle,
  running: LoaderCircle,
  complete: Check,
  reused: RotateCcw,
  blocked: X,
};
const statusTone = {
  pending: "neutral",
  running: "info",
  complete: "ok",
  reused: "info",
  blocked: "danger",
} as const;

export function Stepper({
  steps,
}: {
  steps: ReadonlyArray<{
    id: string;
    label: string;
    status: StageStatus;
    detail?: string;
  }>;
}) {
  const { t } = useI18n();
  return (
    <ol className="stepper">
      {steps.map(({ id, label, status, detail }) => {
        const Icon = statusIcon[status];
        return (
          <li
            key={id}
            className="stepper-item"
            data-status={status}
            aria-current={status === "running" ? "step" : undefined}
          >
            <span className="stepper-dot">
              <Icon
                size={13}
                aria-hidden="true"
                className={status === "running" ? "spin" : undefined}
              />
            </span>
            <div>
              <div className="stepper-label">
                {label}
                <Pill tone={statusTone[status]}>{t(status)}</Pill>
              </div>
              {detail && <div className="stepper-detail">{detail}</div>}
            </div>
          </li>
        );
      })}
    </ol>
  );
}
