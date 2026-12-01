import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  Info,
  X,
} from "lucide-react";
import { useI18n } from "../i18n";
import { useStore } from "../state/createStore";
import { ui, uiStore } from "../state/uiStore";
import { Button } from "../ui/Button";

const icons = {
  ok: CheckCircle2,
  warn: AlertTriangle,
  danger: AlertCircle,
  info: Info,
};

export function Toasts() {
  const { t } = useI18n();
  const toasts = useStore(uiStore, (state) => state.toasts);
  return (
    <div className="toasts" aria-live="polite">
      {toasts.map(({ id, tone, message }) => {
        const Icon = icons[tone];
        return (
          <div className="toast" data-tone={tone} key={id}>
            <Icon className="toast-icon" size={18} aria-hidden="true" />
            <div className="banner-body">{message}</div>
            <Button
              iconOnly
              small
              variant="ghost"
              aria-label={t("close")}
              onClick={() => ui.dismissToast(id)}
            >
              <X size={16} />
            </Button>
          </div>
        );
      })}
    </div>
  );
}
