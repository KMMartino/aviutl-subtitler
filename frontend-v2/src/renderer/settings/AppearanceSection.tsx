import { Moon, Sun } from "lucide-react";
import { useI18n } from "../i18n";
import { accentHues, accentSwatch } from "../lib/appearance";
import { LocaleToggle } from "../shell/ProjectBar";
import { useStore } from "../state/createStore";
import {
  currentAppearance,
  saveAppearance,
  settingsStore,
} from "../state/settingsStore";
import { invoke } from "../ui/actions";
import { Card } from "../ui/Card";
import { Segmented } from "../ui/Segmented";

export function AppearanceSection() {
  const { t, common } = useI18n();
  const settings = useStore(settingsStore, (state) => state.settings);
  const appearance = currentAppearance(settings);
  const { mode, accent } = appearance;
  return (
    <>
      <Card title={t("theme")}>
        <div>
          <Segmented
            label={t("theme")}
            value={mode}
            options={[
              {
                value: "dark",
                label: (
                  <>
                    <Moon size={14} aria-hidden="true" />
                    {t("dark")}
                  </>
                ),
              },
              {
                value: "light",
                label: (
                  <>
                    <Sun size={14} aria-hidden="true" />
                    {t("light")}
                  </>
                ),
              },
            ]}
            onChange={(mode) => void invoke(() => saveAppearance({ mode }))}
          />
        </div>
        <div className="field">
          <p className="field-label">{t("accent")}</p>
          <Segmented
            swatches
            label={t("accent")}
            value={accent}
            options={accentHues.map((hue) => ({
              value: hue,
              label: (
                <>
                  <span
                    className="swatch-dot"
                    style={{ backgroundColor: accentSwatch[hue] }}
                    aria-hidden="true"
                  />
                  {t(hue)}
                </>
              ),
            }))}
            onChange={(accent) => void invoke(() => saveAppearance({ accent }))}
          />
        </div>
      </Card>
      <Card title={common("settings.language.label")}>
        <div>
          <LocaleToggle />
        </div>
      </Card>
    </>
  );
}
