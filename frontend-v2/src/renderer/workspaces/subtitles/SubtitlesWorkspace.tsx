import type {
  CutSilenceEncoderPreset,
  CutSilenceMode,
  EncoderProbeResult,
} from "@canon/renderer/lib/types";
import { useEffect, useRef, useState } from "react";
import { useI18n } from "../../i18n";
import { isAbsolutePath } from "../../lib/paths";
import { useStore } from "../../state/createStore";
import { projectStore } from "../../state/projectStore";
import { isRunBusy, runStore } from "../../state/runStore";
import { saveSettings, settingsStore } from "../../state/settingsStore";
import { invoke } from "../../ui/actions";
import { Banner } from "../../ui/Banner";
import { Button } from "../../ui/Button";
import { Card } from "../../ui/Card";
import { Field } from "../../ui/Field";
import { AudioTrackField, MediaInput } from "../../ui/MediaInput";
import { PathField } from "../../ui/PathField";
import { Segmented } from "../../ui/Segmented";
import { WorkflowRun } from "../../ui/WorkflowRun";
import { GlossaryDialog } from "./GlossaryDialog";
import {
  patchSubtitleOptions,
  setSubtitleInput,
  startSubtitles,
  subtitleOptions,
  subtitlesStore,
} from "./subtitlesStore";

export function SubtitlesWorkspace() {
  const { t, common } = useI18n();
  const draft = useStore(subtitlesStore, (state) => state);
  const state = useStore(settingsStore, (state) => state);
  const busy = useStore(runStore, isRunBusy);
  const project = useStore(projectStore, (value) => value.project);
  const projectBusy = useStore(projectStore, (value) => value.busy);
  const [glossary, setGlossary] = useState(false);
  const [encoders, setEncoders] = useState<EncoderProbeResult[]>([]);
  const [probing, setProbing] = useState(false);
  const probeTicket = useRef(0);
  const { source, audioTrack } = draft;
  const { mode, cutSilenceMode, renderCutVideo, broll, output, sidecars } =
    subtitleOptions(draft, state);
  const { settings } = state;
  const hasSilenceCut = cutSilenceMode !== "off";
  const encoderNeeded = hasSilenceCut && renderCutVideo;
  const encoder = encoders.find(
    ({ preset }) => preset === settings?.cutSilenceEncoderPreset,
  );
  const needsVideo = hasSilenceCut && !source.analysis?.videoCodec;
  const invalidOutput = !project && Boolean(output) && !isAbsolutePath(output);
  const invalidSidecars =
    !project &&
    settings?.sidecarsEnabled &&
    Boolean(sidecars) &&
    !isAbsolutePath(sidecars);

  async function probe() {
    const ticket = ++probeTicket.current;
    setProbing(true);
    try {
      const results = await window.subtitler.probeCutSilenceEncoders();
      if (ticket === probeTicket.current) setEncoders(results);
    } finally {
      if (ticket === probeTicket.current) setProbing(false);
    }
  }
  useEffect(() => {
    if (encoderNeeded) void invoke(probe);
    return () => {
      ++probeTicket.current;
    };
  }, [encoderNeeded]);

  return (
    <div className="workspace-inner">
      <header className="workspace-head">
        <h1>{t("subtitles")}</h1>
      </header>
      <Card title={common("input.title")}>
        <MediaInput
          slot={source}
          label={common("input.file")}
          disabled={busy}
          onChange={setSubtitleInput}
        />
        {source.analysis?.audioTracks.length ? (
          <AudioTrackField
            label={common("input.audioTrack")}
            tracks={source.analysis.audioTracks}
            value={audioTrack ?? 0}
            onChange={(track) => subtitlesStore.set({ audioTrack: track })}
          />
        ) : (
          source.analysis && <Banner title={t("noAudio")} tone="warn" />
        )}
      </Card>
      <Card
        title={common("mode.processingLocation")}
        actions={
          <Button disabled={busy} onClick={() => setGlossary(true)}>
            {common("glossary.title")}
          </Button>
        }
      >
        <div className="row">
          <Segmented
            label={common("mode.processingLocation")}
            value={mode}
            disabled={busy}
            onChange={(mode) => subtitlesStore.set({ mode })}
            options={[
              { value: "local", label: common("mode.local") },
              { value: "hosted", label: common("mode.hosted") },
            ]}
          />
        </div>
        <div className="stack">
          <h3>{common("additional.cutSilence")}</h3>
          <div className="row">
            <Segmented<CutSilenceMode>
              label={common("additional.cutSilence")}
              value={cutSilenceMode}
              disabled={busy}
              onChange={(cutSilenceMode) =>
                patchSubtitleOptions(mode, { cutSilenceMode })
              }
              options={[
                { value: "off", label: common("common.off") },
                { value: "automatic", label: t("silenceAutomatic") },
                { value: "review", label: common("additional.reviewCuts") },
              ]}
            />
          </div>
          {needsVideo && (
            <Banner tone="warn" title={common("additional.videoRequired")} />
          )}
          {hasSilenceCut && (
            <label className="row">
              <input
                type="checkbox"
                checked={renderCutVideo}
                disabled={busy}
                onChange={(event) =>
                  patchSubtitleOptions(mode, {
                    renderCutVideo: event.target.checked,
                  })
                }
              />
              {common("additional.reencode")}
            </label>
          )}
          {encoderNeeded && (
            <>
              <Field
                label={common("additional.chooseEncoder")}
                error={
                  encoder && !encoder.available ? encoder.error : undefined
                }
              >
                {(props) => (
                  <select
                    {...props}
                    className="input"
                    disabled={busy || probing}
                    value={settings?.cutSilenceEncoderPreset ?? "unconfigured"}
                    onChange={(event) => {
                      const cutSilenceEncoderPreset = event.target
                        .value as CutSilenceEncoderPreset;
                      void invoke(() =>
                        saveSettings({ cutSilenceEncoderPreset }),
                      );
                    }}
                  >
                    <option value="unconfigured">
                      {common("additional.chooseEncoder")}
                    </option>
                    {encoders.map((item) => (
                      <option
                        key={item.preset}
                        disabled={!item.available}
                        value={item.preset}
                      >
                        {item.label}
                      </option>
                    ))}
                  </select>
                )}
              </Field>
              <div className="row">
                <Button
                  disabled={busy || probing}
                  onClick={() => void invoke(probe)}
                >
                  {t("probeEncoders")}
                </Button>
              </div>
            </>
          )}
        </div>
        {mode === "hosted" && (
          <label className="row">
            <input
              type="checkbox"
              disabled={busy}
              checked={broll}
              onChange={(event) =>
                patchSubtitleOptions(mode, { broll: event.target.checked })
              }
            />
            {common("additional.broll")}
          </label>
        )}
      </Card>
      <Card title={common("output.title")}>
        {project && <p className="muted small">{t("projectManagedOutput")}</p>}
        <Field
          label={common("output.exo")}
          error={invalidOutput ? t("absolutePathRequired") : undefined}
        >
          {(props) => (
            <PathField
              {...props}
              disabled={busy || Boolean(project)}
              value={output}
              onChange={(event) =>
                subtitlesStore.set({ output: event.target.value })
              }
              onBrowse={() =>
                void invoke(async () => {
                  const path = await window.subtitler.chooseOutputFile(
                    output || undefined,
                  );
                  if (path) subtitlesStore.set({ output: path });
                })
              }
            />
          )}
        </Field>
        <label className="row">
          <input
            type="checkbox"
            disabled={busy || Boolean(project)}
            checked={Boolean(project || settings?.sidecarsEnabled)}
            onChange={(event) => {
              const sidecarsEnabled = event.target.checked;
              void invoke(() => saveSettings({ sidecarsEnabled }));
            }}
          />
          {t("sidecars")}
        </label>
        {(project || settings?.sidecarsEnabled) && (
          <Field
            label={t("sidecarFolder")}
            error={invalidSidecars ? t("absolutePathRequired") : undefined}
          >
            {(props) => (
              <PathField
                {...props}
                disabled={busy || Boolean(project)}
                value={sidecars}
                onChange={(event) =>
                  subtitlesStore.set({ sidecars: event.target.value })
                }
                onBrowse={() =>
                  void invoke(async () => {
                    const path = await window.subtitler.chooseDirectory();
                    if (path) subtitlesStore.set({ sidecars: path });
                  })
                }
              />
            )}
          </Field>
        )}
      </Card>
      <div className="row">
        <Button
          variant="primary"
          disabled={
            busy ||
            projectBusy ||
            !source.analysis?.audioTracks.length ||
            (!project && !output) ||
            invalidOutput ||
            invalidSidecars ||
            needsVideo ||
            (encoderNeeded && (probing || !encoder?.available))
          }
          onClick={() => void startSubtitles()}
        >
          {t("start")}
        </Button>
      </div>
      <WorkflowRun
        owner="subtitles"
        results={(output, sidecars, cut) => [
          [common("output.exo"), output],
          [t("sidecarFolder"), sidecars],
          [common("additional.reencode"), cut],
        ]}
      />
      {glossary && <GlossaryDialog onClose={() => setGlossary(false)} />}
    </div>
  );
}
