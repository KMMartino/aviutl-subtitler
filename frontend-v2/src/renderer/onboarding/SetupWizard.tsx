import { useState } from "react";
import { useI18n } from "../i18n";
import {
  ApiProviders,
  CodexCard,
  FfmpegCard,
  ReadinessSummary,
} from "../settings/ProvidersSection";
import { ui } from "../state/uiStore";
import { Button } from "../ui/Button";
import { Modal } from "../ui/Modal";

const lastStep = 4;

export function SetupWizard() {
  const { t, common } = useI18n();
  const [step, setStep] = useState(0);
  const pages = [
    <div className="stack" key="welcome">
      <h3>{t("setupWelcome")}</h3>
      <p>{t("setupIntro")}</p>
    </div>,
    <CodexCard key="codex" />,
    <ApiProviders key="api" />,
    <FfmpegCard key="ffmpeg" />,
    <div className="stack" key="readiness">
      <h3>{t("setupReview")}</h3>
      <p>{t("setupReviewHelp")}</p>
      <ReadinessSummary />
    </div>,
  ];
  return (
    <Modal
      title={t("setupGuide")}
      onClose={ui.closeWizard}
      footer={
        <>
          <Button variant="ghost" onClick={ui.closeWizard}>
            {t("skipSetup")}
          </Button>
          {step > 0 && (
            <Button onClick={() => setStep(step - 1)}>
              {common("common.back")}
            </Button>
          )}
          <Button
            variant="primary"
            onClick={
              step === lastStep ? ui.closeWizard : () => setStep(step + 1)
            }
          >
            {t(step === lastStep ? "done" : "next")}
          </Button>
        </>
      }
    >
      <div className="row-between">
        <p className="small muted" aria-live="polite">
          {t("setupStep", { step: step + 1 })}
        </p>
        <div className="wizard-dots" aria-hidden="true">
          {pages.map((_, index) => (
            <span
              className="wizard-dot"
              data-active={step === index}
              key={index}
            />
          ))}
        </div>
      </div>
      {pages[step]}
    </Modal>
  );
}
