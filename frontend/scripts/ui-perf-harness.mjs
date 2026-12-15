import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import electron from "electron";

if (!process.versions.electron) {
  const env = { ...process.env, PERF_NODE_PATH: process.execPath };
  delete env.ELECTRON_RUN_AS_NODE;
  const result = spawnSync(electron, [fileURLToPath(import.meta.url)], {
    stdio: "inherit",
    env,
    timeout: 120000,
  });
  if (result.error) throw result.error;
  process.exit(result.status ?? 1);
}

// Installed before the production bundle, in the page's world. Only log traffic uses the test preload.
function installFixture(count, configs) {
  let project;
  window.titleWrites = [];
  window.enumerations = 0;
  window.commits = 0;
  window.__REACT_DEVTOOLS_GLOBAL_HOOK__ = {
    supportsFiber: true,
    inject: () => 1,
    onCommitFiberRoot: () => window.commits++,
    onCommitFiberUnmount: () => {},
  };
  const settings = {
    appLocale: "en",
    selectedWorkflow: "hosted",
    theme: "graphite",
    lastInputPath: "D:/fixture.mp4",
    envFile: "fixture.env",
    pythonPath: "python",
    modelsDirectory: "models",
  };
  const assets = Array.from({ length: 50 }, (_, i) => ({
    id: String(i),
    canonicalPath: "D:/media/footage-" + i + ".mp4",
    mediaKind: "video",
    availability: "active",
    width: 1920,
    height: 1080,
    durationMs: 45000,
    quickFingerprint: String(i),
  }));
  const empty = async () => [];
  const noop = () => () => {};
  window.subtitler = {
    getAppState: async () => ({ settings, configs, configPaths: {} }),
    saveAppSettings: async () => {},
    saveWorkflowConfig: async () => {},
    projectCatalog: async () => ({
      defaultDirectory: "D:/Projects",
      recent: [],
    }),
    getEnvStatus: async () => ({
      exists: true,
      keysPresent: { OPENAI_API_KEY: true, GEMINI_API_KEY: true },
    }),
    getRuntimeSetupStatus: async () => ({
      python: {
        ready: true,
        requirementsInstalled: true,
        version: "Python 3.12",
      },
      ffmpeg: {
        ready: true,
        version:
          "ffmpeg version 8.0 Copyright (c) 2000-2025 the FFmpeg developers",
      },
      alignment: { installed: true },
      ytDlp: { ready: true },
    }),
    getHuggingFaceDownloaderStatus: async () => ({ installed: true }),
    listLocalProfiles: empty,
    listLlamaBackends: empty,
    probeCutSilenceEncoders: empty,
    readGlossary: async () =>
      Array.from(
        { length: count },
        (_, i) => "Term " + i + " | Example pronunciation | Group " + (i % 8),
      ).join("\n"),
    analyzeMedia: async () => ({
      videoCodec: "h264",
      audioTracks: [
        { title: "", language: "", audioIndex: 0, channels: 2, codec: "aac" },
      ],
      durationSeconds: 60,
    }),
    createProject: async (name) => ({
      name,
      directory: "D:/fixture",
      recordings: [],
      results: [],
    }),
    updateProject: async (update) => {
      if ("titleOrGame" in update) {
        await window.validateTitle(update);
        window.titleWrites.push(update);
        project.editorial.titleOrGame = update.titleOrGame;
      } else {
        project = {
          ...update,
          editorial: update.editorial ?? { titleOrGame: "Fixture" },
        };
      }
      project.revision = (project.revision ?? 0) + 1;
      return structuredClone(project);
    },
    openProject: async () => structuredClone(project),
    preflightAutoEdit: async () => ({ ready: true }),
    listEditorialGames: empty,
    listEditorialCheckpoints: async () => {
      window.enumerations++;
      return [];
    },
    findEditorialCheckpoint: async () => ({
      path: "fixture.json",
      inspection: {},
    }),
    saveGlossary: async (text) => {
      window.savedGlossary = text;
    },
    startRun: async () => {
      window.runEvent({
        type: "started",
        runId: "fixture",
        startedAt: new Date().toISOString(),
        commandPreview: "fixture",
      });
      return { runId: "fixture" };
    },
    onRunEvent(callback) {
      window.runEvent = callback;
      callback({
        type: "stdout",
        text: "[transcription] Processing audio segment with speaker labels and timing\n".repeat(
          1500,
        ),
      });
      return () => {};
    },
    onSourceProgress: noop,
    onYtDlpOutdated: noop,
    probeWebAsset: async (sourcePageUrl) => ({
      title: "Fixture recording",
      sourcePageUrl,
      creator: "Creator",
      durationSec: 1500,
      licenseText: "Fixture",
    }),
    listMediaLibraryRoots: empty,
    listMediaAssets: async () => ({ assets, total: assets.length }),
    getMediaAssetThumbnails: async () => ({}),
  };
  window.frame = () => new Promise((resolve) => requestAnimationFrame(resolve));
  // Sample consecutive frames independently of DevTools command acknowledgements.
  window.beginSamples = () => {
    window.times = [];
    function tick(time) {
      window.times.push(time);
      window.pendingFrame = requestAnimationFrame(tick);
    }
    window.pendingFrame = requestAnimationFrame(tick);
    return window.frame();
  };
  window.endSamples = () => {
    cancelAnimationFrame(window.pendingFrame);
    return window.times;
  };
  window.box = (selector) => {
    const node = document.querySelector(selector);
    if (!node)
      throw Error(
        "Missing " + selector + " " + document.body.innerText.slice(0, 180),
      );
    const { x, y, width, height } = node.getBoundingClientRect();
    return [x, y, width, height];
  };
}

const { app, BrowserWindow } = electron;
const configs = Object.fromEntries(
  ["hosted", "local", "hosted-long-stream"].map((name) => [
    name,
    JSON.parse(
      readFileSync(
        new URL("../../configs/" + name + ".json", import.meta.url),
        "utf8",
      ),
    ),
  ]),
);
const wide = [1480, 900];
const samples = 60;
function report(label, times) {
  const intervals = times
    .slice(1)
    .map((v, i) => v - times[i])
    .sort((a, b) => a - b);
  assert.ok(
    intervals.length >= samples && intervals[0] > 0,
    "Missing rAF samples",
  );
  const percentile = (q) =>
    intervals[Math.ceil(q * intervals.length) - 1].toFixed(2);
  assert.ok(
    Number(percentile(0.95)) <= 34 && Number(percentile(0.99)) <= 67,
    label + " frame budget exceeded",
  );
  const slow = intervals.filter((ms) => ms > 33).length;
  console.log(
    label,
    "p50/p95/p99 ms",
    ...[0.5, 0.95, 0.99].map(percentile),
    ">33ms",
    ((100 * slow) / intervals.length).toFixed(2) + "%",
    "n=" + intervals.length,
  );
}

async function run(count) {
  const win = new BrowserWindow({
    show: false,
    useContentSize: true,
    width: wide[0],
    height: wide[1],
    webPreferences: {
      preload: fileURLToPath(new URL("./perf-preload.cjs", import.meta.url)),
      offscreen: true,
      backgroundThrottling: false,
      partition: "perf-" + count,
    },
  });
  const web = win.webContents;
  web.setFrameRate(60);
  web.on("paint", () => {});
  const evaluate = (code) => web.executeJavaScript(code);
  const frame = () => evaluate("frame()");
  const click = async (selector) => {
    await evaluate(
      "document.querySelector(" + JSON.stringify(selector) + ").click()",
    );
    await frame();
    await frame();
  };
  const box = (selector) => evaluate("box(" + JSON.stringify(selector) + ")");
  const errors = [];
  web.on("console-message", (details) => {
    if (details.level === "error") {
      errors.push(details.message);
      console.error(details.message);
    }
  });
  await win.loadURL("about:blank");
  web.debugger.attach();
  await web.debugger.sendCommand("Page.enable");
  await web.debugger.sendCommand("Page.addScriptToEvaluateOnNewDocument", {
    source:
      "(" +
      installFixture.toString() +
      ")(" +
      count +
      "," +
      JSON.stringify(configs) +
      ")",
  });
  await win.loadFile(
    fileURLToPath(new URL("../dist/index.html", import.meta.url)),
  );
  await evaluate("new Promise(resolve=>setTimeout(resolve,800))");
  assert.equal(
    await evaluate("document.querySelectorAll('.glossary-row').length"),
    count,
  );
  assert.ok(
    (await evaluate(
      "document.querySelector('.log-console pre').textContent.length",
    )) > 30000,
  );
  const logGap = await evaluate(
    "((log) => log.scrollHeight - log.clientHeight - log.scrollTop)(document.querySelector('.log-console pre'))",
  );
  assert.ok(logGap <= 2, "Auto-scroll missed the end of the log by " + logGap);
  assert.ok((await evaluate("commits")) > 0, "React commit hook inactive");

  async function sweep(label) {
    await evaluate("beginSamples()");
    for (let i = 1; i <= samples; i++) {
      const fraction = Math.sin((Math.PI * i) / samples);
      win.setContentSize(
        wide[0] - Math.round(430 * fraction),
        wide[1] - Math.round(220 * fraction),
      );
      await frame();
      if (i === samples / 2) {
        assert.ok((await evaluate("innerWidth")) < 1180);
        if (label === "library window") {
          assert.equal((await box(".library-divider-right"))[2], 0);
          assert.ok(
            (await box(".library-detail"))[1] >
              (await box(".library-roots"))[1],
          );
        }
      }
    }
    report(label, await evaluate("endSamples()"));
    await frame();
    await frame();
  }
  async function drag(selector, dx, dy, streaming = false) {
    const [left, top, width, height] = await box(selector);
    assert.ok(width > 0 && height > 0, selector);
    const mouse = (type, f = 0) =>
      web.debugger.sendCommand("Input.dispatchMouseEvent", {
        type,
        x: Math.round(left + width / 2 + dx * f),
        y: Math.round(top + height / 2 + dy * f),
        button: "left",
        buttons: type === "mouseReleased" ? 0 : 1,
        clickCount: 1,
      });
    const before = await evaluate("commits");
    await mouse("mousePressed");
    await evaluate("beginSamples()");
    assert.ok(
      await evaluate("!!document.querySelector('.is-resizing')"),
      selector + " did not capture pointer",
    );
    const moves = [];
    for (let i = 1; i <= samples; i++) {
      moves.push(mouse("mouseMoved", i / samples));
      await frame();
    }
    await Promise.all(moves);
    await frame();
    const live = await box(selector);
    assert.ok(
      Math.hypot(live[0] - left, live[1] - top) > 30,
      "Divider did not move " + selector,
    );
    const commits = (await evaluate("commits")) - before;
    report(
      count +
        (streaming ? " streaming " : " ") +
        selector +
        " commits=" +
        commits,
      await evaluate("endSamples()"),
    );
    await mouse("mouseReleased", 1);
    await frame();
    await frame();
    if (streaming) {
      assert.ok(commits > 0);
      return;
    }
    assert.equal(commits, 0);
    assert.equal(
      (await evaluate("commits")) - before,
      1,
      "Expected one final React commit",
    );
    assert.equal(
      await evaluate("!!document.querySelector('.is-resizing')"),
      false,
    );
    assert.deepEqual(await box(selector), live);
  }
  await sweep(count + " window");
  await drag(".ws-col-divider", 110, 0);
  await drag(".ws-log-divider", 0, -85);
  if (count === 500) {
    const latency = await evaluate(`(async () => {
      const rows = document.querySelectorAll(".glossary-row");
      if (rows.length !== 500) throw Error("Expected 500 rows");
      const input = rows[0].querySelector(":scope > input");
      input.focus();
      const times = [];
      for (let i=0;i<30;i++) {
        await frame();
        const start = performance.now();
        const next = input.value + "x";
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value").set.call(input,next);
        input.dispatchEvent(new Event("input",{bubbles:true}));
        await frame();
        if (input.value !== next) throw Error("Lost edit");
        times.push(performance.now()-start);
      }
      return times.sort((a,b)=>a-b);
    })()`);
    console.log(
      "Glossary input to next frame p50/p95/max ms",
      latency[14],
      latency[28],
      latency[29],
    );
    assert.ok(latency[28] <= 34, "Glossary p95 exceeded two frames");
    await click(".glossary-actions .primary-inline");
    assert.ok(
      await evaluate(
        'savedGlossary.includes("Term 0"+"x".repeat(30)+" | Example pronunciation | Group 0")',
      ),
    );
    await click(".ws-foot .primary");
    await evaluate(
      `window.received=0; window.listenLogs(text=>{received++;runEvent({type:"stdout",runId:"fixture",text})})`,
    );
    const elapsed = () =>
      evaluate("document.querySelector('.ae-elapsed').textContent");
    const start = await elapsed();
    let last = performance.now(),
      worst = 0,
      sent = 0;
    const { executableVersion } =
      await import("../dist-electron/main/executableVersion.js");
    const probe = () =>
      executableVersion(process.env.PERF_NODE_PATH, "--version");
    const probes = Array.from({ length: 32 }, probe);
    assert.equal(new Set(probes).size, 1);
    const stream = setInterval(() => {
      const now = performance.now();
      worst = Math.max(worst, now - last - 40);
      last = now;
      web.send("perf:log", ("stream " + ++sent + "\n").repeat(50));
    }, 40);
    try {
      await sweep("streaming window");
      assert.match(await probes[0], /^v\d+/);
      assert.equal(probe(), probes[0]);
      await drag(".ws-col-divider", -80, 0, true);
      await drag(".ws-log-divider", 0, 55, true);
    } finally {
      clearInterval(stream);
    }
    await frame();
    await frame();
    console.log(
      "IPC batches sent/received, max main timer delay ms",
      sent,
      await evaluate("received"),
      worst,
      start,
      await elapsed(),
    );
    assert.ok(worst < 75 && sent >= 40, "Main event loop stalled");
    assert.equal(await evaluate("received"), sent);
    assert.notEqual(
      await elapsed(),
      start,
      await evaluate("document.body.innerText.slice(-500)"),
    );
    await evaluate(
      'runEvent({type:"exit",code:0,runId:"fixture",elapsedMs:3000})',
    );
    await frame();
    const { batchLogs, logStream } =
      await import("../dist-electron/main/logStream.js");
    const batches = [];
    const batch = batchLogs((_, text) => {
      batches.push(text);
      web.send("perf:log", text);
    });
    const decoder = logStream((line) => batch.write("stdout", line));
    const burst = "進捗\r100%\n".repeat(1000);
    decoder.write(Buffer.from(burst));
    decoder.end();
    batch.flush();
    await frame();
    assert.deepEqual(batches, [burst]);
    assert.equal(await evaluate("received"), sent + 1);
    console.log("1,000 log lines delivered over one IPC message");
    await click(".sidebar-guide-btn");
    const selectors = [
      ".setup-modal-header",
      ".setup-stepper",
      ".setup-step-tab:first-child",
      ".setup-step-tab:last-child",
      ".setup-modal-footer",
      ".setup-modal-footer .primary",
    ];
    const initial = await Promise.all(selectors.map(box));
    await click(".setup-step-tab:last-child");
    await box(".setup-step2");
    const next = await Promise.all(selectors.map(box));
    const deltas = initial.map((rect, i) =>
      Math.max(...rect.map((v, j) => Math.abs(v - next[i][j]))),
    );
    console.log(
      "Setup max deltas px",
      deltas,
      "body overflow px",
      await evaluate(
        "document.querySelector('.setup-modal-body').scrollHeight-box('.setup-modal-body')[3]",
      ),
    );
    assert.ok(Math.max(...deltas) <= 1);
    await click(".setup-modal-footer .primary");
    await click(".ws-model-summary");
    const dropdown = await box(".model-dropdown-trigger");
    await click(".hosted-verification + label input");
    assert.deepEqual(await box(".model-dropdown-trigger"), dropdown);
    const header = await box(".settings-header"),
      workspace = await box(".app-content");
    console.log("Settings header/workspace px", header, workspace);
    assert.ok(
      Math.abs(header[2] - workspace[2]) <= 1 &&
        Math.abs(header[0] - workspace[0]) <= 1 &&
        workspace[2] > 980,
    );
    await click(".sidebar-nav button:last-child");
    assert.equal(
      await evaluate("document.querySelectorAll('.library-asset-row').length"),
      50,
    );
    const first = ".library-asset-row";
    const y = (await box(first))[1];
    await click(first + " > input");
    assert.ok(
      await evaluate(
        "document.querySelector('.library-asset-row > input').checked",
      ),
    );
    assert.equal((await box(first))[1], y, "Selection shifted the catalog");
    await sweep("library window");
    await drag(".library-divider-left", 70, 0);
    await drag(".library-divider-right", -70, 0);
    await evaluate(`{
      const input = document.querySelector(".library-download input");
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(input, "https://example.org/fixture");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    }`);
    await click(".library-download button");
    await box(".library-web-summary");
    const webSelectors = [
      ".library-web-modal",
      ".library-web-modal .panel-title",
      ".library-web-modal footer",
    ];
    const confirm = await Promise.all(webSelectors.map(box));
    await click(".library-web-modal footer button:first-child");
    await box("#web-source-form");
    assert.deepEqual(await Promise.all(webSelectors.map(box)), confirm);
    console.log("Web import and catalog selection deltas 0 px");
    await click(".sidebar-nav button:nth-child(2)");
    await box("#auto-edit-game-input");
    await evaluate(`{
      const input = document.querySelector("#auto-edit-game-input");
      const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value").set;
      for (let i=1;i<=20;i++) {
        set.call(input,"x".repeat(i));
        input.dispatchEvent(new Event("input",{bubbles:true}));
      }
    }`);
    assert.equal(await evaluate("titleWrites.length"), 0);
    await click(".sidebar-project");
    await evaluate("new Promise(resolve => setTimeout(resolve,450))");
    assert.equal(await evaluate("enumerations"), 1);
    assert.equal(await evaluate("titleWrites.length"), 1);
    assert.equal(await evaluate("titleWrites[0].titleOrGame"), "x".repeat(20));
    assert.equal(await evaluate("'recordings' in titleWrites[0]"), false);
    console.log("20 title edits, one metadata save, one checkpoint listing");
  }
  assert.deepEqual(errors, []);
  win.destroy();
}
app.whenReady().then(async () => {
  app.on("window-all-closed", () => {});
  try {
    const { validateIpcArguments } =
      await import("../dist-electron/main/ipcSecurity.js");
    electron.ipcMain.handle("perf:title", (_, update) =>
      validateIpcArguments("project:update", [update]),
    );
    for (const count of [70, 500]) await run(count);
    app.exit(0);
  } catch (error) {
    console.error(error);
    app.exit(1);
  }
});
