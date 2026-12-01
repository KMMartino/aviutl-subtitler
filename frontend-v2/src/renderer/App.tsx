import { useEffect } from "react";
import { useI18n } from "./i18n";
import { applyAppearance } from "./lib/appearance";
import { SetupWizard } from "./onboarding/SetupWizard";
import { SettingsPage } from "./settings/SettingsPage";
import { Shell } from "./shell/Shell";
import { useStore } from "./state/createStore";
import { startReadiness } from "./state/readinessStore";
import { initRunSubscription, runStore } from "./state/runStore";
import {
  currentAppearance,
  loadSettings,
  settingsStore,
} from "./state/settingsStore";
import { readFlag, SETUP_DISMISSED_KEY, ui, uiStore } from "./state/uiStore";
import { Banner } from "./ui/Banner";
import { Button } from "./ui/Button";
import { AutoEditWorkspace } from "./workspaces/autoedit/AutoEditWorkspace";
import { LibraryWorkspace } from "./workspaces/library/LibraryWorkspace";
import { MomentsWorkspace } from "./workspaces/moments/MomentsWorkspace";
import { SubtitlesWorkspace } from "./workspaces/subtitles/SubtitlesWorkspace";
import { BrollReviewView } from "./workspaces/subtitles/BrollReviewView";
import { SilenceReviewView } from "./workspaces/subtitles/SilenceReviewView";

const workspaces = {
  autoedit: AutoEditWorkspace,
  subtitles: SubtitlesWorkspace,
  moments: MomentsWorkspace,
  library: LibraryWorkspace,
  settings: SettingsPage,
};

export function App() {
  const { t, common, locale } = useI18n();
  const { settings, status, error } = useStore(settingsStore, (state) => state);
  const { workspace, wizardOpen } = useStore(uiStore, (state) => state);
  const review = useStore(runStore, (state) =>
    state.status === "needs_review" || state.status === "stopping"
      ? state.review
      : null,
  );
  const bridge = Boolean(window.subtitler);
  const Workspace = workspaces[workspace];

  useEffect(() => {
    if (!bridge) return;
    const dispose = initRunSubscription();
    void loadSettings();
    return dispose;
  }, [bridge]);

  useEffect(() => {
    if (status !== "ready") return;
    if (!readFlag(SETUP_DISMISSED_KEY)) ui.openWizard();
    return startReadiness();
  }, [status]);

  useEffect(() => {
    applyAppearance(currentAppearance(settings));
  }, [settings]);
  useEffect(() => {
    document.documentElement.lang = locale;
  }, [locale]);

  return (
    <>
      <Shell>
        {!bridge ? (
          <Banner title={t("bridgeMissing")} />
        ) : status === "error" ? (
          <Banner
            title={t("settingsError")}
            tone="danger"
            actions={
              <Button onClick={() => void loadSettings()}>{t("retry")}</Button>
            }
          >
            <p className="small">{error}</p>
          </Banner>
        ) : status === "ready" ? (
          review ? (
            <div className="workspace-inner">
              {review.kind === "silence" ? (
                <SilenceReviewView
                  key={review.event.reviewId}
                  review={review}
                />
              ) : (
                <BrollReviewView key={review.event.reviewId} review={review} />
              )}
            </div>
          ) : (
            <Workspace />
          )
        ) : (
          <p className="muted" role="status">
            {common("common.checking")}
          </p>
        )}
      </Shell>
      {status === "ready" && wizardOpen && !review && <SetupWizard />}
    </>
  );
}
