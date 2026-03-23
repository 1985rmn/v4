const DEFAULT_SURFACE_CAMERA = { eye: { x: 1.45, y: -1.65, z: 0.9 } };

function loadStoredSurfaceCamera() {
  try {
    const raw = window.localStorage.getItem("v4_soundexplorer_surface_camera");
    return raw ? JSON.parse(raw) : null;
  } catch (_err) {
    return null;
  }
}

const state = {
  route: "recorder",
  sources: [],
  selectedSourceId: "",
  sourceWaveform: null,
  sourceSpectrogram: null,
  sourceTimeRange: null,
  sourceViewSyncing: false,
  explorerPanels: {
    library: false,
    editor: false,
  },
  events: [],
  classes: [],
  analysisRuns: [],
  analysisSelectedSourceId: "",
  analysisPcaView: null,
  analysisWaveform: null,
  analysisTimeRange: null,
  analysisScoreSelection: [],
  analysisNotesText: "",
  analysisPlaybackSec: null,
  analysisPlaybackFramePending: false,
  recordings: [],
  devices: [],
  recordingStatus: null,
  selectedRecordingId: "",
  selectedDeviceName: window.localStorage.getItem("v4_selected_device_name") || "",
  schedules: [],
  audioObjectUrls: {},
  surfaceWindow: null,
  analysisScatterWindow: null,
  analysisScatter3dWindow: null,
  analysisNotesWindow: null,
  sourceSurfaceCamera: loadStoredSurfaceCamera(),
  sourceSurfaceInteracting: false,
  sourceSurfaceInteractionTimer: null,
  sourcePlaybackSec: null,
  sourcePlaybackOffsetSec: 0,
  sourcePlaybackFramePending: false,
  flashPinnedUntilMs: 0,
  flashIsError: false,
};

const SURFACE_COLOR_SCALE = [
  [0.0, "#f8f4ec"],
  [0.16, "#e6efe7"],
  [0.36, "#bdd8d1"],
  [0.58, "#87b8b0"],
  [0.8, "#d8aa72"],
  [1.0, "#f4d7a1"],
];

const ANALYSIS_SELECTION_COLOR = "#2f6fd0";
const ANALYSIS_SELECTION_COLOR_DARK = "#1e4b8f";

function routeFromPath() {
  const value = window.location.pathname.replace(/^\/+/, "");
  if (value === "sound-explorer" || value === "analyse" || value === "recorder") {
    return value;
  }
  return "recorder";
}

function setFlash(message, isError = false) {
  const node = document.getElementById("flash");
  node.textContent = message || "";
  node.style.color = isError ? "#b42318" : "#0b6e4f";
  state.flashIsError = Boolean(isError && message);
  if (state.flashIsError) {
    state.flashPinnedUntilMs = Date.now() + 10000;
    return;
  }
  if (message && message !== "Idle") {
    state.flashPinnedUntilMs = Date.now() + 2500;
    return;
  }
  state.flashPinnedUntilMs = 0;
}

function saveCurrentSurfaceCameraAsDefault() {
  const node = document.getElementById("source-surface-3d");
  const camera = node?._fullLayout?.scene?.camera || node?.layout?.scene?.camera || state.sourceSurfaceCamera || null;
  if (!camera) {
    setFlash("No 3D view available to save.", true);
    return;
  }
  state.sourceSurfaceCamera = camera;
  window.localStorage.setItem("v4_soundexplorer_surface_camera", JSON.stringify(camera));
  setFlash("3D default view saved.", false);
}

function resetStoredSurfaceCameraDefault() {
  window.localStorage.removeItem("v4_soundexplorer_surface_camera");
  state.sourceSurfaceCamera = DEFAULT_SURFACE_CAMERA;
  const node = document.getElementById("source-surface-3d");
  if (node && typeof window.Plotly !== "undefined") {
    window.Plotly.relayout(node, { "scene.camera": DEFAULT_SURFACE_CAMERA });
  }
  setFlash("3D default view reset.", false);
}

function renderLiveFlash() {
  if (Date.now() < Number(state.flashPinnedUntilMs || 0)) {
    return;
  }
  const recording = state.recordingStatus || { running: false };
  if (recording.running) {
    setFlash(`Recording... ${Number(recording.elapsed_sec || 0).toFixed(1)}s`, false);
    return;
  }
  setFlash("Idle", false);
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  if (!response.ok) {
    let detail = `${response.status}`;
    try {
      const payload = await response.json();
      detail = payload.detail?.message || payload.message || JSON.stringify(payload);
    } catch (_err) {
      detail = response.statusText || detail;
    }
    throw new Error(detail);
  }
  const textType = response.headers.get("content-type") || "";
  return textType.includes("application/json") ? response.json() : response.text();
}

async function loadAudioBlob(elementId, url) {
  const audio = document.getElementById(elementId);
  if (!audio) return;
  const existingUrl = state.audioObjectUrls[elementId];
  if (existingUrl) {
    URL.revokeObjectURL(existingUrl);
    delete state.audioObjectUrls[elementId];
  }
  audio.pause();
  audio.removeAttribute("src");
  audio.load();
  const response = await fetch(url, { cache: "no-store" });
  if (!response.ok) {
    throw new Error(`audio load failed: ${response.status}`);
  }
  const blob = await response.blob();
  const objectUrl = URL.createObjectURL(blob);
  state.audioObjectUrls[elementId] = objectUrl;
  audio.src = objectUrl;
  audio.load();
  if (elementId === "source-audio") {
    state.sourcePlaybackSec = state.sourcePlaybackOffsetSec || 0;
  }
}

function playbackCursorStyle() {
  return { color: "#c84f2f", width: 2, dash: "solid" };
}

function playbackCursorSec() {
  if (!Number.isFinite(state.sourcePlaybackSec)) {
    return null;
  }
  return Math.max(0, Number(state.sourcePlaybackSec));
}

function waveformCursorShape() {
  const cursor = playbackCursorSec();
  if (cursor === null) return [];
  return [
    {
      type: "line",
      xref: "x",
      yref: "paper",
      x0: cursor,
      x1: cursor,
      y0: 0,
      y1: 1,
      line: playbackCursorStyle(),
    },
  ];
}

function spectrogramCursorShape() {
  const cursor = playbackCursorSec();
  if (cursor === null) return [];
  return [
    {
      type: "line",
      xref: "x",
      yref: "paper",
      x0: cursor,
      x1: cursor,
      y0: 0,
      y1: 1,
      line: playbackCursorStyle(),
    },
  ];
}

function updateSourcePlaybackMarker(force = false) {
  const audio = document.getElementById("source-audio");
  if (!audio) return;
  const nextSec = (state.sourcePlaybackOffsetSec || 0) + (Number.isFinite(audio.currentTime) ? audio.currentTime : 0);
  if (!force && Number.isFinite(state.sourcePlaybackSec) && Math.abs(nextSec - state.sourcePlaybackSec) < 0.05) {
    return;
  }
  state.sourcePlaybackSec = nextSec;
  drawWaveform("source-waveform", state.sourceWaveform?.points || []);
  drawSpectrogram(state.sourceSpectrogram);
  if (force || audio.paused || audio.ended) {
    updateSurface3dMarker(state.sourceSpectrogram);
  }
  if (state.surfaceWindow && !state.surfaceWindow.closed) {
    openSurfaceWindow();
  }
}

function queueSourcePlaybackMarkerUpdate(force = false) {
  if (force) {
    updateSourcePlaybackMarker(true);
    return;
  }
  if (state.sourcePlaybackFramePending) return;
  state.sourcePlaybackFramePending = true;
  window.requestAnimationFrame(() => {
    state.sourcePlaybackFramePending = false;
    updateSourcePlaybackMarker(false);
  });
}

function renderNav() {
  document.querySelectorAll(".nav a").forEach((node) => {
    node.classList.toggle("active", node.dataset.route === state.route);
  });
  const titleMap = {
    recorder: ["Recorder", "Capture and source overview", "Run synthetic or live captures, inspect recording state, and move newly saved files into the same source catalog used by SoundExplorer."],
    "sound-explorer": ["SoundExplorer", "Import, inspect, mark, save", "Bring external WAV material into the workspace, listen closely, mark intervals, and turn them into reusable events."],
    analyse: ["Analyse", "Method runs and persisted outputs", "Save lightweight analytical passes and keep their outputs attached to the same source and event universe."],
  };
  const [title, eyebrow, lead] = titleMap[state.route];
  document.getElementById("page-title").textContent = title;
  document.getElementById("page-eyebrow").textContent = eyebrow;
  document.getElementById("page-lead").textContent = lead;
  document.getElementById("sound-explorer-hero-panel")?.classList.toggle("hidden", state.route !== "sound-explorer");
  document.querySelectorAll(".route-panel").forEach((node) => node.classList.add("hidden"));
  document.getElementById(`route-${state.route}`).classList.remove("hidden");
  renderPageActions();
  renderExplorerPanels();
}

function renderPageActions() {
  const node = document.getElementById("page-actions");
  if (!node) return;
  if (state.route === "sound-explorer") {
    node.innerHTML = `
      <button class="menu-chip ${state.explorerPanels.library ? "active" : ""}" id="toggle-source-library" type="button">Source Library</button>
      <button class="menu-chip ${state.explorerPanels.editor ? "active" : ""}" id="toggle-event-editor" type="button">Event Editor</button>
      <button class="menu-chip" id="preview-segment" type="button">Preview segment</button>
      <button class="menu-chip" id="open-analyse-window" type="button">Open Analyse window</button>
    `;
    document.getElementById("toggle-source-library")?.addEventListener("click", () => {
      state.explorerPanels.library = !state.explorerPanels.library;
      renderPageActions();
      renderExplorerPanels();
    });
    document.getElementById("toggle-event-editor")?.addEventListener("click", () => {
      state.explorerPanels.editor = !state.explorerPanels.editor;
      renderPageActions();
      renderExplorerPanels();
    });
    document.getElementById("preview-segment")?.addEventListener("click", onPreviewSegment);
    document.getElementById("open-analyse-window")?.addEventListener("click", () => {
      const popup = window.open("/analyse", "v4-analyse-window", "popup=yes,width=1500,height=980,resizable=yes,scrollbars=yes");
      if (!popup) {
        setFlash("Popup blocked by browser.", true);
      }
    });
    return;
  }
  if (state.route === "analyse") {
    node.innerHTML = `
      <button class="menu-chip" id="open-sound-explorer-window" type="button">Open SoundExplorer window</button>
      <button class="menu-chip" id="open-analysis-notes-window" type="button">Notes</button>
    `;
    document.getElementById("open-sound-explorer-window")?.addEventListener("click", () => {
      const popup = window.open("/sound-explorer", "v4-sound-explorer-window", "popup=yes,width=1680,height=1040,resizable=yes,scrollbars=yes");
      if (!popup) {
        setFlash("Popup blocked by browser.", true);
      }
    });
    document.getElementById("open-analysis-notes-window")?.addEventListener("click", openAnalysisNotesWindow);
    return;
  }
  node.innerHTML = "";
}

function renderExplorerPanels() {
  const layout = document.getElementById("explorer-secondary-layout");
  const library = document.getElementById("explorer-library-panel");
  const editor = document.getElementById("explorer-editor-panel");
  if (!layout || !library || !editor) return;
  library.classList.toggle("hidden", !state.explorerPanels.library);
  editor.classList.toggle("hidden", !state.explorerPanels.editor);
  layout.classList.toggle("library-open", state.explorerPanels.library);
  layout.classList.toggle("editor-open", state.explorerPanels.editor);
}

function isAuroraDeviceName(name) {
  return String(name || "").toLowerCase().includes("aurora");
}

function applyAuroraRecorderDefaults(deviceName) {
  if (!isAuroraDeviceName(deviceName)) return;
  const source = document.getElementById("record-source")?.value || "synthetic";
  if (source !== "live") return;
  const sampleRate = document.getElementById("record-sample-rate");
  const channels = document.getElementById("record-channels");
  const bitDepth = document.getElementById("record-bit-depth");
  const amplification = document.getElementById("record-amplification");
  if (sampleRate) sampleRate.value = "48000";
  if (channels) channels.value = "2";
  if (bitDepth) bitDepth.value = "32";
  if (amplification) amplification.value = "40";
}

function renderDevices() {
  const select = document.getElementById("record-device");
  const source = document.getElementById("record-source")?.value || "synthetic";
  if (!select) return;
  const previousValue = state.selectedDeviceName || select.value;
  select.innerHTML = "";
  if (source === "synthetic") {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = "Synthetic source does not use device";
    select.appendChild(option);
    select.disabled = true;
    return;
  }
  select.disabled = false;
  state.devices.forEach((item) => {
    const option = document.createElement("option");
    option.value = item.name;
    option.textContent = `${item.name} · in=${item.max_input_channels}`;
    select.appendChild(option);
  });
  if (previousValue && [...select.options].some((option) => option.value === previousValue)) {
    select.value = previousValue;
  } else if (state.devices.length) {
    select.value = state.devices[0].name;
  } else {
    select.value = "";
  }
  state.selectedDeviceName = select.value || "";
  window.localStorage.setItem("v4_selected_device_name", state.selectedDeviceName);
  applyAuroraRecorderDefaults(state.selectedDeviceName);
}

function sourceDisplayName(source) {
  if (!source) return "";
  if (source.source_kind === "recording") {
    const label = String(source.notes || "").trim();
    if (label) return label;
  }
  return String(source.filename || "");
}

function sourceSecondaryName(source) {
  if (!source) return "";
  const filename = String(source.filename || "").trim();
  const label = String(source.notes || "").trim();
  if (source.source_kind === "recording" && label && filename && label !== filename) {
    return filename;
  }
  return "";
}

function renderSources(selectIds = ["source-select", "analysis-source"]) {
  for (const id of selectIds) {
    const select = document.getElementById(id);
    if (!select) continue;
    const current =
      id === "source-select"
        ? state.selectedSourceId || select.value
        : id === "analysis-source"
          ? state.analysisSelectedSourceId || select.value
          : select.value;
    select.innerHTML = "";
    state.sources.forEach((item) => {
      const option = document.createElement("option");
      option.value = item.source_id;
      option.textContent = `${sourceDisplayName(item)} · ${item.duration_sec.toFixed(2)}s`;
      select.appendChild(option);
    });
    const preferred =
      id === "source-select"
        ? state.selectedSourceId || current
        : id === "analysis-source"
          ? state.analysisSelectedSourceId || current
          : current;
    if (preferred && state.sources.some((item) => item.source_id === preferred)) {
      select.value = preferred;
    } else if (state.sources.length) {
      select.value = state.sources[0].source_id;
      if (id === "source-select") {
        state.selectedSourceId = select.value;
      } else if (id === "analysis-source") {
        state.analysisSelectedSourceId = select.value;
      }
    }
    if (id === "source-select" && !state.selectedSourceId && select.value) {
      state.selectedSourceId = select.value;
    }
    if (id === "analysis-source" && !state.analysisSelectedSourceId && select.value) {
      state.analysisSelectedSourceId = select.value;
    }
  }
  renderNoiseReferenceOptions();
  renderAnalysisNoiseReferenceOptions();
  renderExplorerSources();
  renderSourceMeta();
}

function renderNoiseReferenceOptions() {
  const select = document.getElementById("source-noise-reference");
  if (!select) return;
  const current = select.value || "__self__";
  select.innerHTML = "";
  const selfOption = document.createElement("option");
  selfOption.value = "__self__";
  selfOption.textContent = "Selected source";
  select.appendChild(selfOption);
  state.sources.forEach((item) => {
    const option = document.createElement("option");
    option.value = item.source_id;
    option.textContent = sourceDisplayName(item);
    select.appendChild(option);
  });
  if ([...select.options].some((opt) => opt.value === current)) {
    select.value = current;
  } else {
    select.value = "__self__";
  }
}

function renderAnalysisNoiseReferenceOptions() {
  const select = document.getElementById("analysis-noise-reference");
  if (!select) return;
  const current = select.value || "__self__";
  select.innerHTML = "";
  const selfOption = document.createElement("option");
  selfOption.value = "__self__";
  selfOption.textContent = "Selected source";
  select.appendChild(selfOption);
  state.sources.forEach((item) => {
    const option = document.createElement("option");
    option.value = item.source_id;
    option.textContent = sourceDisplayName(item);
    select.appendChild(option);
  });
  if ([...select.options].some((opt) => opt.value === current)) {
    select.value = current;
  } else {
    select.value = "__self__";
  }
}

function renderSourceMeta() {
  const select = document.getElementById("source-select");
  const node = document.getElementById("source-meta");
  if (!select || !node) return;
  if (state.selectedSourceId && select.value !== state.selectedSourceId) {
    select.value = state.selectedSourceId;
  }
  const source = state.sources.find((item) => item.source_id === select.value);
  if (!source) {
    node.textContent = "No source selected.";
    const audio = document.getElementById("source-audio");
    if (audio) {
      audio.pause();
      audio.removeAttribute("src");
      audio.load();
    }
    drawWaveform("source-waveform", []);
    return;
  }
  state.selectedSourceId = source.source_id;
  const metaParts = [
    String(source.source_kind || ""),
    `${source.sample_rate} Hz`,
    `${source.channels} ch`,
    `${source.duration_sec.toFixed(2)} sec`,
  ];
  const rawName = sourceSecondaryName(source);
  if (rawName) {
    metaParts.push(`file: ${rawName}`);
  }
  node.textContent = metaParts.filter(Boolean).join(" · ");
  const visualStatus = document.getElementById("source-visual-status");
  if (visualStatus) {
    const noiseFilter = document.getElementById("source-noise-filter")?.value || "off";
    const axisMode = document.getElementById("source-freq-axis")?.value || "linear";
    visualStatus.textContent = `noise=${noiseFilter} · axis=${axisMode}`;
  }
  renderExplorerSources();
  renderEvents();
}

function setSelectionWindow(startSec, endSec) {
  const startInput = document.getElementById("event-start");
  const endInput = document.getElementById("event-end");
  if (!startInput || !endInput) return;
  const start = Math.max(0, Number(startSec || 0));
  const end = Math.max(start + 0.01, Number(endSec || start + 0.25));
  startInput.value = start.toFixed(2);
  endInput.value = end.toFixed(2);
}

function setSourceTimeRange(startSec, endSec) {
  const start = Number(startSec);
  const end = Number(endSec);
  if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) return;
  state.sourceTimeRange = [start, end];
  setSelectionWindow(start, end);
  renderSourceViews();
  previewSegmentAudio().catch((err) => setFlash(String(err), true));
}

function clearSourceTimeRange() {
  state.sourceTimeRange = null;
  renderSourceViews();
  const sourceId = state.selectedSourceId || document.getElementById("source-select")?.value || "";
  if (sourceId) {
    state.sourcePlaybackOffsetSec = 0;
    loadAudioBlob("source-audio", `/api/v1/sources/${sourceId}/audio?v=${Date.now()}`).catch((err) => setFlash(String(err), true));
  }
}

function renderExplorerSources() {
  const node = document.getElementById("explorer-sources");
  if (!node) return;
  if (!state.sources.length) {
    node.innerHTML = "<div class='muted'>No sources available.</div>";
    return;
  }
  node.innerHTML = state.sources
    .map(
      (item) => `
        <div class="list-item source-item ${item.source_id === state.selectedSourceId ? "active" : ""}" data-source-open="${item.source_id}">
          <div class="list-title">${sourceDisplayName(item)}</div>
          <div class="list-sub">${item.source_kind} | ${item.duration_sec.toFixed(2)}s | ${item.sample_rate} Hz</div>
          ${sourceSecondaryName(item) ? `<div class="list-sub">file: ${sourceSecondaryName(item)}</div>` : ""}
        </div>
      `
    )
    .join("");
  node.querySelectorAll("[data-source-open]").forEach((item) => {
    item.addEventListener("click", () => {
      const sourceId = item.getAttribute("data-source-open") || "";
      state.selectedSourceId = sourceId;
      const select = document.getElementById("source-select");
      if (select) select.value = sourceId;
      renderSourceMeta();
      loadSelectedSourceWaveform();
    });
  });
}

function renderClasses() {
  const select = document.getElementById("event-class");
  if (!select) return;
  const current = select.value;
  select.innerHTML = "";
  if (!state.classes.length) {
    const option = document.createElement("option");
    option.value = "unclassified";
    option.textContent = "unclassified";
    select.appendChild(option);
    return;
  }
  state.classes.forEach((item) => {
    const option = document.createElement("option");
    option.value = item.class_id;
    option.textContent = `${item.class_id} · ${item.name}`;
    select.appendChild(option);
  });
  if (current && state.classes.some((item) => item.class_id === current)) {
    select.value = current;
  }
}

function renderEvents() {
  const node = document.getElementById("events-list");
  const scopeNode = document.getElementById("events-scope");
  if (!node) return;
  const filtered = state.selectedSourceId ? state.events.filter((item) => item.source_id === state.selectedSourceId) : state.events;
  if (scopeNode) {
    const source = state.sources.find((item) => item.source_id === state.selectedSourceId);
    scopeNode.textContent = source ? `Showing ${filtered.length} for ${sourceDisplayName(source)}` : "All sources";
  }
  if (!filtered.length) {
    node.innerHTML = "<div class='muted'>No saved events yet.</div>";
    return;
  }
  node.innerHTML = filtered
    .map(
      (item) => `
        <div class="list-item">
          <div class="list-title">${item.class_id} · ${item.start_sec.toFixed(2)}s - ${item.end_sec.toFixed(2)}s</div>
          <div class="list-sub">${item.description || "(no description)"} | ${item.status} | ${item.event_id}</div>
        </div>
      `
    )
    .join("");
}

function renderAnalysisRuns() {
  const node = document.getElementById("analysis-list");
  if (!node) return;
  if (!state.analysisRuns.length) {
    node.innerHTML = "<div class='muted'>No analysis runs saved yet.</div>";
    return;
  }
  node.innerHTML = state.analysisRuns
    .map(
      (item) => `
        <div class="list-item">
          <div class="list-title">${item.method} · ${item.status}</div>
          <div class="list-sub">${item.analysis_id} | ${item.created_at}</div>
        </div>
      `
    )
    .join("");
}

function renderEmptyPlot(nodeId, message, height = 320) {
  const node = document.getElementById(nodeId);
  if (!node || typeof window.Plotly === "undefined") return;
  window.Plotly.react(
    node,
    [],
    {
      height,
      margin: { l: 44, r: 16, t: 24, b: 40 },
      paper_bgcolor: "#f7f1e6",
      plot_bgcolor: "#f7f1e6",
      annotations: [{ text: message, x: 0.5, y: 0.5, xref: "paper", yref: "paper", showarrow: false }],
    },
    { displayModeBar: false, responsive: true }
  );
}

function analysisPlotConfig(is3d = false) {
  return {
    displayModeBar: true,
    responsive: true,
    scrollZoom: true,
    doubleClick: "reset",
    modeBarButtonsToRemove: is3d
      ? ["hoverClosest3d", "hoverCompareCartesian", "toggleSpikelines"]
      : ["hoverCompareCartesian", "toggleSpikelines"],
  };
}

function analysisCurrentIndex() {
  const payload = state.analysisPcaView;
  const times = payload?.times || [];
  if (!times.length || !Number.isFinite(state.analysisPlaybackSec)) return null;
  let bestIdx = 0;
  let bestDist = Math.abs(times[0] - state.analysisPlaybackSec);
  for (let idx = 1; idx < times.length; idx += 1) {
    const dist = Math.abs(times[idx] - state.analysisPlaybackSec);
    if (dist < bestDist) {
      bestDist = dist;
      bestIdx = idx;
    }
  }
  return bestIdx;
}

function analysisSelectionRange() {
  const range = state.analysisTimeRange;
  if (!Array.isArray(range) || range.length !== 2) return null;
  const start = Number(range[0]);
  const end = Number(range[1]);
  if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) return null;
  return [start, end];
}

function analysisSelectedIndices(times) {
  const range = analysisSelectionRange();
  if (!range || !Array.isArray(times) || !times.length) return [];
  const [start, end] = range;
  const indexes = [];
  for (let idx = 0; idx < times.length; idx += 1) {
    const value = Number(times[idx]);
    if (Number.isFinite(value) && value >= start && value <= end) {
      indexes.push(idx);
    }
  }
  return indexes;
}

function analysisSelectionShapes() {
  const range = analysisSelectionRange();
  if (!range) return [];
  const [start, end] = range;
  return [
    {
      type: "rect",
      xref: "x",
      yref: "paper",
      x0: start,
      x1: end,
      y0: 0,
      y1: 1,
      fillcolor: "rgba(200,79,47,0.12)",
      line: { width: 0 },
      layer: "below",
    },
  ];
}

function analysisScoreSelectionIndices() {
  return Array.isArray(state.analysisScoreSelection)
    ? state.analysisScoreSelection.filter((value) => Number.isInteger(value) && value >= 0)
    : [];
}

function analysisScoreSelectionIntervals(times) {
  const indexes = analysisScoreSelectionIndices().sort((a, b) => a - b);
  if (!indexes.length || !Array.isArray(times) || !times.length) return [];
  const validTimes = indexes
    .map((idx) => ({ idx, time: Number(times[idx]) }))
    .filter((item) => Number.isFinite(item.time));
  if (!validTimes.length) return [];
  const stepEstimates = [];
  for (let idx = 1; idx < times.length; idx += 1) {
    const delta = Number(times[idx]) - Number(times[idx - 1]);
    if (Number.isFinite(delta) && delta > 0) {
      stepEstimates.push(delta);
    }
  }
  const defaultStep = stepEstimates.length
    ? stepEstimates.reduce((sum, value) => sum + value, 0) / stepEstimates.length
    : 0.05;
  const maxGap = defaultStep * 1.6;
  const intervals = [];
  let currentStart = validTimes[0].time;
  let currentEnd = validTimes[0].time;
  for (let idx = 1; idx < validTimes.length; idx += 1) {
    const next = validTimes[idx].time;
    if (next - currentEnd <= maxGap) {
      currentEnd = next;
      continue;
    }
    intervals.push([currentStart, currentEnd + defaultStep]);
    currentStart = next;
    currentEnd = next;
  }
  intervals.push([currentStart, currentEnd + defaultStep]);
  return intervals;
}

function analysisScoreSelectionShapes(times) {
  return analysisScoreSelectionIntervals(times).flatMap(([start, end]) => {
    const center = (start + end) / 2;
    const visibleWidth = Math.max(end - start, 0.6);
    const x0 = center - visibleWidth / 2;
    const x1 = center + visibleWidth / 2;
    return [
      {
        type: "rect",
        xref: "x",
        yref: "paper",
        x0,
        x1,
        y0: 0,
        y1: 1,
        fillcolor: "rgba(47,111,208,0.22)",
        line: { width: 0 },
        layer: "below",
      },
      {
        type: "line",
        xref: "x",
        yref: "paper",
        x0: center,
        x1: center,
        y0: 0,
        y1: 1,
        line: { color: ANALYSIS_SELECTION_COLOR_DARK, width: 1.5 },
      },
    ];
  });
}

function setAnalysisScoreSelection(indices) {
  state.analysisScoreSelection = [...new Set((indices || []).filter((value) => Number.isInteger(value) && value >= 0))].sort((a, b) => a - b);
  renderAnalysisView();
}

function clearAnalysisScoreSelection() {
  state.analysisScoreSelection = [];
  renderAnalysisView();
}

function setAnalysisTimeRange(startSec, endSec) {
  const start = Number(startSec);
  const end = Number(endSec);
  if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) return;
  state.analysisTimeRange = [start, end];
  syncAnalysisAudioToSelection();
  renderAnalysisView();
}

function clearAnalysisTimeRange() {
  state.analysisTimeRange = null;
  renderAnalysisView();
}

function analysisPlaybackWindow() {
  const range = analysisSelectionRange();
  if (!range) return null;
  const [start, end] = range;
  if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) return null;
  return { start, end };
}

function syncAnalysisAudioToSelection() {
  const audio = document.getElementById("analysis-audio");
  const windowRange = analysisPlaybackWindow();
  if (!audio || !windowRange) return;
  const target = Math.max(0, windowRange.start);
  if (!Number.isFinite(audio.currentTime) || Math.abs(audio.currentTime - target) > 0.05) {
    audio.currentTime = target;
  }
  state.analysisPlaybackSec = target;
}

function enforceAnalysisPlaybackWindow() {
  const audio = document.getElementById("analysis-audio");
  const windowRange = analysisPlaybackWindow();
  if (!audio || !windowRange) return;
  if (Number.isFinite(audio.currentTime) && audio.currentTime > windowRange.end) {
    audio.currentTime = windowRange.end;
    audio.pause();
  }
}

function renderAnalysisMeta() {
  const metaNode = document.getElementById("analysis-meta");
  const summaryNode = document.getElementById("analysis-summary");
  const runSummaryNode = document.getElementById("analysis-run-summary");
  const varianceNode = document.getElementById("analysis-variance-report");
  const source = state.sources.find((item) => item.source_id === state.analysisSelectedSourceId);
  const payload = state.analysisPcaView;
  if (metaNode) {
    metaNode.textContent = source
      ? `${sourceDisplayName(source)} · ${source.source_kind} · ${Number(source.duration_sec || 0).toFixed(2)} sec`
      : "No analysis source selected.";
  }
  if (summaryNode) {
    if (!payload) {
      summaryNode.textContent = "";
    } else {
      const explained = payload.explained || [];
      const pc1 = explained[0] ? explained[0] * 100.0 : 0.0;
      const pc2 = explained[1] ? explained[1] * 100.0 : 0.0;
      const pc3 = explained[2] ? explained[2] * 100.0 : 0.0;
      const range = analysisSelectionRange();
      const intervalSuffix = range
        ? ` · selected=${range[0].toFixed(2)}-${range[1].toFixed(2)}s (${analysisSelectedIndices(payload.times || []).length} frames)`
        : "";
      const scoreSuffix = analysisScoreSelectionIndices().length
        ? ` · score-marks=${analysisScoreSelectionIndices().length} frames`
        : "";
      summaryNode.textContent =
        `frames=${payload.frame_count || 0} · bins=${payload.freq_bins || 0} · ` +
        `PC1=${pc1.toFixed(1)}% · PC2=${pc2.toFixed(1)}% · PC3=${pc3.toFixed(1)}% · ` +
        `95% at ${payload.target_components_95 || 0} components${intervalSuffix}${scoreSuffix}`;
    }
  }
  if (runSummaryNode) {
    runSummaryNode.textContent = payload ? JSON.stringify(payload, null, 2) : "(no analysis view loaded)";
  }
  if (varianceNode) {
    if (!payload || !(payload.explained || []).length) {
      varianceNode.textContent = "(no PCA variance report yet)";
    } else {
      const explained = payload.explained || [];
      let cumulative = 0.0;
      const rows = ["PC\tExplained %\tCumulative %"];
      explained.forEach((value, idx) => {
        const pct = Number(value || 0) * 100.0;
        cumulative += pct;
        rows.push(`PC${idx + 1}\t${pct.toFixed(4)}\t${cumulative.toFixed(4)}`);
      });
      varianceNode.textContent = rows.join("\n");
    }
  }
}

function drawAnalysisScatter() {
  const payload = state.analysisPcaView;
  const node = document.getElementById("analysis-pca-scatter");
  if (!node || typeof window.Plotly === "undefined") return;
  const scores = payload?.scores || [];
  const times = payload?.times || [];
  if (!scores.length || !times.length || !scores[0]?.length) {
    renderEmptyPlot("analysis-pca-scatter", "No PCA scatter available.", 420);
    return;
  }
  const currentIdx = analysisCurrentIndex();
  const selectedIdxs = analysisSelectedIndices(times);
  const scoreSelectionIdxs = analysisScoreSelectionIndices().filter((idx) => idx < times.length);
  const x = scores.map((row) => row[0] || 0);
  const y = scores.map((row) => row[Math.min(1, row.length - 1)] || 0);
  const data = [
    {
      type: "scattergl",
      x,
      y,
      mode: "markers",
      marker: {
        size: 6,
        color: times,
        colorscale: "Turbo",
        showscale: true,
        colorbar: { title: "Time (s)" },
        opacity: 0.55,
      },
      customdata: times.map((t, idx) => [t, idx]),
      hovertemplate: "PC1=%{x:.3f}<br>PC2=%{y:.3f}<br>t=%{customdata[0]:.2f}s<extra></extra>",
    },
  ];
  if (selectedIdxs.length) {
    data.push({
      type: "scattergl",
      x: selectedIdxs.map((idx) => x[idx]),
      y: selectedIdxs.map((idx) => y[idx]),
      mode: "markers",
      marker: {
        size: 7.5,
        color: ANALYSIS_SELECTION_COLOR,
        opacity: 0.95,
        line: { color: ANALYSIS_SELECTION_COLOR_DARK, width: 0.8 },
      },
      customdata: selectedIdxs.map((idx) => [times[idx], idx]),
      hovertemplate: "Selected<br>PC1=%{x:.3f}<br>PC2=%{y:.3f}<br>t=%{customdata[0]:.2f}s<extra></extra>",
      showlegend: false,
    });
    if (selectedIdxs.length > 1) {
      data.push({
        type: "scatter",
        x: selectedIdxs.map((idx) => x[idx]),
        y: selectedIdxs.map((idx) => y[idx]),
        mode: "lines",
        line: { color: "rgba(47,111,208,0.78)", width: 2.5 },
        hoverinfo: "skip",
        showlegend: false,
      });
    }
  }
  if (scoreSelectionIdxs.length) {
    data.push({
      type: "scattergl",
      x: scoreSelectionIdxs.map((idx) => x[idx]),
      y: scoreSelectionIdxs.map((idx) => y[idx]),
      mode: "markers",
      marker: {
        size: 8.5,
        color: ANALYSIS_SELECTION_COLOR,
        opacity: 1,
        line: { color: ANALYSIS_SELECTION_COLOR_DARK, width: 1.1 },
      },
      customdata: scoreSelectionIdxs.map((idx) => [times[idx], idx]),
      hovertemplate: "Score-marked<br>PC1=%{x:.3f}<br>PC2=%{y:.3f}<br>t=%{customdata[0]:.2f}s<extra></extra>",
      showlegend: false,
    });
    if (scoreSelectionIdxs.length > 1) {
      data.push({
        type: "scatter",
        x: scoreSelectionIdxs.map((idx) => x[idx]),
        y: scoreSelectionIdxs.map((idx) => y[idx]),
        mode: "lines",
        line: { color: "rgba(47,111,208,0.9)", width: 3 },
        hoverinfo: "skip",
        showlegend: false,
      });
    }
  }
  if (currentIdx !== null) {
    const start = Math.max(0, currentIdx - 39);
    data.push({
      type: "scatter",
      x: x.slice(start, currentIdx + 1),
      y: y.slice(start, currentIdx + 1),
      mode: "lines",
      line: { color: "rgba(200,79,47,0.35)", width: 2 },
      hoverinfo: "skip",
      showlegend: false,
    });
    data.push({
      type: "scatter",
      x: [x[currentIdx]],
      y: [y[currentIdx]],
      mode: "markers",
      marker: { size: 11, color: "#c84f2f" },
      hoverinfo: "skip",
      showlegend: false,
    });
  }
  window.Plotly.react(
    node,
    data,
    {
      height: 420,
      margin: { l: 44, r: 16, t: 24, b: 40 },
      paper_bgcolor: "#f7f1e6",
      plot_bgcolor: "#f7f1e6",
      dragmode: "zoom",
      xaxis: { title: "PC1", gridcolor: "#e0d5c2" },
      yaxis: { title: "PC2", gridcolor: "#e0d5c2" },
      annotations: (selectedIdxs.length || scoreSelectionIdxs.length)
        ? [{
            text: scoreSelectionIdxs.length
              ? `${scoreSelectionIdxs.length} score-marked frames`
              : `${selectedIdxs.length} selected frames`,
            x: 0.99,
            y: 1.08,
            xref: "paper",
            yref: "paper",
            xanchor: "right",
            showarrow: false,
            font: { size: 11, color: ANALYSIS_SELECTION_COLOR_DARK },
          }]
        : [],
    },
    analysisPlotConfig(false)
  );
  if (typeof node.removeAllListeners === "function") {
    node.removeAllListeners("plotly_selected");
    node.removeAllListeners("plotly_doubleclick");
  }
  node.on("plotly_selected", (eventData) => {
    const indices = (eventData?.points || [])
      .map((point) => Number(point?.customdata?.[1]))
      .filter((value) => Number.isInteger(value) && value >= 0);
    setAnalysisScoreSelection(indices);
  });
  node.on("plotly_doubleclick", () => {
    clearAnalysisScoreSelection();
  });
}

function drawAnalysisScatter3d() {
  const payload = state.analysisPcaView;
  const node = document.getElementById("analysis-pca-scatter-3d");
  if (!node || typeof window.Plotly === "undefined") return;
  const scores = payload?.scores || [];
  const times = payload?.times || [];
  if (!scores.length || !times.length || !scores[0]?.length) {
    renderEmptyPlot("analysis-pca-scatter-3d", "No PCA 3D view available.", 420);
    return;
  }
  const x = scores.map((row) => row[0] || 0);
  const y = scores.map((row) => row[Math.min(1, row.length - 1)] || 0);
  const z = scores.map((row) => row[Math.min(2, row.length - 1)] || 0);
  const currentIdx = analysisCurrentIndex();
  const selectedIdxs = analysisSelectedIndices(times);
  const scoreSelectionIdxs = analysisScoreSelectionIndices().filter((idx) => idx < times.length);
  const data = [
    {
      type: "scatter3d",
      x,
      y,
      z,
      mode: "markers",
      marker: { size: 2.8, color: times, colorscale: "Turbo", showscale: true, colorbar: { title: "Time (s)" }, opacity: 0.5 },
      customdata: times.map((t, idx) => [t, idx]),
      hovertemplate: "PC1=%{x:.3f}<br>PC2=%{y:.3f}<br>PC3=%{z:.3f}<br>t=%{customdata[0]:.2f}s<extra></extra>",
      showlegend: false,
    },
  ];
  if (selectedIdxs.length) {
    data.push({
      type: "scatter3d",
      x: selectedIdxs.map((idx) => x[idx]),
      y: selectedIdxs.map((idx) => y[idx]),
      z: selectedIdxs.map((idx) => z[idx]),
      mode: "markers",
      marker: { size: 4.8, color: ANALYSIS_SELECTION_COLOR, opacity: 0.95 },
      customdata: selectedIdxs.map((idx) => [times[idx], idx]),
      hovertemplate: "Selected<br>PC1=%{x:.3f}<br>PC2=%{y:.3f}<br>PC3=%{z:.3f}<br>t=%{customdata[0]:.2f}s<extra></extra>",
      showlegend: false,
    });
    if (selectedIdxs.length > 1) {
      data.push({
        type: "scatter3d",
        x: selectedIdxs.map((idx) => x[idx]),
        y: selectedIdxs.map((idx) => y[idx]),
        z: selectedIdxs.map((idx) => z[idx]),
        mode: "lines",
        line: { color: "rgba(47,111,208,0.82)", width: 5 },
        hoverinfo: "skip",
        showlegend: false,
      });
    }
  }
  if (scoreSelectionIdxs.length) {
    data.push({
      type: "scatter3d",
      x: scoreSelectionIdxs.map((idx) => x[idx]),
      y: scoreSelectionIdxs.map((idx) => y[idx]),
      z: scoreSelectionIdxs.map((idx) => z[idx]),
      mode: "markers",
      marker: { size: 5.6, color: ANALYSIS_SELECTION_COLOR, opacity: 1 },
      customdata: scoreSelectionIdxs.map((idx) => [times[idx], idx]),
      hovertemplate: "Score-marked<br>PC1=%{x:.3f}<br>PC2=%{y:.3f}<br>PC3=%{z:.3f}<br>t=%{customdata[0]:.2f}s<extra></extra>",
      showlegend: false,
    });
    if (scoreSelectionIdxs.length > 1) {
      data.push({
        type: "scatter3d",
        x: scoreSelectionIdxs.map((idx) => x[idx]),
        y: scoreSelectionIdxs.map((idx) => y[idx]),
        z: scoreSelectionIdxs.map((idx) => z[idx]),
        mode: "lines",
        line: { color: "rgba(47,111,208,0.9)", width: 6 },
        hoverinfo: "skip",
        showlegend: false,
      });
    }
  }
  if (currentIdx !== null) {
    const start = Math.max(0, currentIdx - 39);
    data.push({
      type: "scatter3d",
      x: x.slice(start, currentIdx + 1),
      y: y.slice(start, currentIdx + 1),
      z: z.slice(start, currentIdx + 1),
      mode: "lines",
      line: { color: "rgba(200,79,47,0.4)", width: 4 },
      hoverinfo: "skip",
      showlegend: false,
    });
    data.push({
      type: "scatter3d",
      x: [x[currentIdx]],
      y: [y[currentIdx]],
      z: [z[currentIdx]],
      mode: "markers",
      marker: { size: 7, color: "#c84f2f", symbol: "diamond" },
      hoverinfo: "skip",
      showlegend: false,
    });
  }
  window.Plotly.react(
    node,
    data,
    {
      height: 420,
      margin: { l: 0, r: 0, t: 24, b: 0 },
      paper_bgcolor: "#f7f1e6",
      uirevision: "analysis-pca-3d",
      scene: {
        uirevision: "analysis-pca-3d-scene",
        dragmode: "turntable",
        xaxis: { title: "PC1", backgroundcolor: "#f7f1e6", gridcolor: "#dccfb9" },
        yaxis: { title: "PC2", backgroundcolor: "#f7f1e6", gridcolor: "#dccfb9" },
        zaxis: { title: "PC3", backgroundcolor: "#f7f1e6", gridcolor: "#dccfb9" },
      },
    },
    analysisPlotConfig(true)
  );
  if (typeof node.removeAllListeners === "function") {
    node.removeAllListeners("plotly_selected");
    node.removeAllListeners("plotly_doubleclick");
  }
  node.on("plotly_selected", (eventData) => {
    const indices = (eventData?.points || [])
      .map((point) => Number(point?.customdata?.[1]))
      .filter((value) => Number.isInteger(value) && value >= 0);
    if (indices.length) {
      setAnalysisScoreSelection(indices);
    }
  });
  node.on("plotly_doubleclick", () => {
    clearAnalysisScoreSelection();
  });
}

function drawAnalysisLeverage() {
  const payload = state.analysisPcaView;
  const node = document.getElementById("analysis-pca-leverage");
  if (!node || typeof window.Plotly === "undefined") return;
  const scores = payload?.scores || [];
  const times = payload?.times || [];
  if (!scores.length || !times.length || !scores[0]?.length) {
    renderEmptyPlot("analysis-pca-leverage", "No leverage plot available.", 320);
    return;
  }
  const componentCount = Math.min(8, scores[0].length);
  const energyRows = scores.map((row) => row.map((value) => value * value));
  const totals = energyRows.map((row) => row.reduce((sum, value) => sum + value, 0) || 1);
  const data = [];
  for (let dim = 0; dim < componentCount; dim += 1) {
    data.push({
      type: "scattergl",
      x: times,
      y: energyRows.map((row, idx) => ((row[dim] || 0) / totals[idx]) * 100.0),
      mode: "lines",
      line: { width: 1.5 },
      name: `PC${dim + 1}`,
      hovertemplate: `PC${dim + 1}<br>t=%{x:.2f}s<br>contrib=%{y:.2f}%<extra></extra>`,
    });
  }
  const shapes = [];
  if (Number.isFinite(state.analysisPlaybackSec)) {
    shapes.push({ type: "line", xref: "x", yref: "paper", x0: state.analysisPlaybackSec, x1: state.analysisPlaybackSec, y0: 0, y1: 1, line: playbackCursorStyle() });
  }
  shapes.push(...analysisSelectionShapes());
  shapes.push(...analysisScoreSelectionShapes(payload?.times || []));
  window.Plotly.react(
    node,
    data,
    {
      height: 320,
      margin: { l: 44, r: 16, t: 24, b: 40 },
      paper_bgcolor: "#f7f1e6",
      plot_bgcolor: "#f7f1e6",
      shapes,
      dragmode: "zoom",
      xaxis: { title: "Time (s)", gridcolor: "#e0d5c2" },
      yaxis: { title: "Contribution (%)", gridcolor: "#e0d5c2", range: [0, 100] },
      legend: { orientation: "h", y: 1.02, x: 0 },
    },
    analysisPlotConfig(false)
  );
}

function drawAnalysisHeatmap() {
  const payload = state.analysisPcaView;
  const node = document.getElementById("analysis-pca-heatmap");
  if (!node || typeof window.Plotly === "undefined") return;
  const scores = payload?.scores || [];
  const times = payload?.times || [];
  if (!scores.length || !times.length || !scores[0]?.length) {
    renderEmptyPlot("analysis-pca-heatmap", "No PC heatmap available.", 320);
    return;
  }
  const componentCount = scores[0].length;
  const transposed = Array.from({ length: componentCount }, (_, dim) => scores.map((row) => row[dim] || 0));
  const normalized = transposed.map((row) => {
    const mean = row.reduce((sum, value) => sum + value, 0) / Math.max(1, row.length);
    const variance = row.reduce((sum, value) => sum + (value - mean) ** 2, 0) / Math.max(1, row.length);
    const std = Math.max(1e-6, Math.sqrt(variance));
    return row.map((value) => (value - mean) / std);
  });
  const shapes = [];
  if (Number.isFinite(state.analysisPlaybackSec)) {
    shapes.push({ type: "line", xref: "x", yref: "paper", x0: state.analysisPlaybackSec, x1: state.analysisPlaybackSec, y0: 0, y1: 1, line: playbackCursorStyle() });
  }
  shapes.push(...analysisSelectionShapes());
  shapes.push(...analysisScoreSelectionShapes(times));
  window.Plotly.react(
    node,
    [
      {
        type: "heatmap",
        x: times,
        y: Array.from({ length: componentCount }, (_, idx) => idx + 1),
        z: normalized,
        colorscale: "RdBu",
        zmid: 0,
        hovertemplate: "t=%{x:.2f}s<br>PC%{y}<br>norm=%{z:.2f}<extra></extra>",
      },
    ],
    {
      height: 320,
      margin: { l: 44, r: 16, t: 24, b: 40 },
      paper_bgcolor: "#f7f1e6",
      plot_bgcolor: "#f7f1e6",
      shapes,
      dragmode: "zoom",
      xaxis: { title: "Time (s)", gridcolor: "#e0d5c2" },
      yaxis: { title: "PC index", gridcolor: "#e0d5c2" },
    },
    analysisPlotConfig(false)
  );
}

function drawAnalysisWaveform() {
  const payload = state.analysisWaveform;
  const pcaTimes = state.analysisPcaView?.times || [];
  const node = document.getElementById("analysis-waveform");
  if (!node || typeof window.Plotly === "undefined") return;
  const points = payload?.points || [];
  if (!points.length) {
    renderEmptyPlot("analysis-waveform", "No waveform available.", 300);
    return;
  }
  const xs = points.map((point) => point.t);
  const yMax = points.map((point) => point.max);
  const yMin = points.map((point) => point.min);
  const shapes = [];
  if (Number.isFinite(state.analysisPlaybackSec)) {
    shapes.push({ type: "line", xref: "x", yref: "paper", x0: state.analysisPlaybackSec, x1: state.analysisPlaybackSec, y0: 0, y1: 1, line: playbackCursorStyle() });
  }
  shapes.push(...analysisSelectionShapes());
  shapes.push(...analysisScoreSelectionShapes(pcaTimes));
  window.Plotly.react(
    node,
    [
      {
        x: xs,
        y: yMax,
        mode: "lines",
        line: { color: "#1f6159", width: 1 },
        hovertemplate: "t=%{x:.2f}s<br>max=%{y:.3f}<extra></extra>",
        showlegend: false,
      },
      {
        x: xs,
        y: yMin,
        mode: "lines",
        line: { color: "#1f6159", width: 1 },
        fill: "tonexty",
        fillcolor: "rgba(31, 97, 89, 0.24)",
        hovertemplate: "t=%{x:.2f}s<br>min=%{y:.3f}<extra></extra>",
        showlegend: false,
      },
    ],
    {
      height: 220,
      margin: { l: 44, r: 16, t: 24, b: 40 },
      paper_bgcolor: "#f7f1e6",
      plot_bgcolor: "#f7f1e6",
      shapes,
      dragmode: "zoom",
      xaxis: {
        title: "Time (s)",
        gridcolor: "#e0d5c2",
        range: analysisSelectionRange() || undefined,
        autorange: analysisSelectionRange() ? false : true,
      },
      yaxis: { title: "Amplitude", gridcolor: "#e0d5c2", range: [-1.05, 1.05], fixedrange: true },
    },
    analysisPlotConfig(false)
  );
  if (typeof node.removeAllListeners === "function") {
    node.removeAllListeners("plotly_relayout");
  }
  node.on("plotly_relayout", (eventData) => {
    const start = Number(eventData["xaxis.range[0]"]);
    const end = Number(eventData["xaxis.range[1]"]);
    if (Number.isFinite(start) && Number.isFinite(end) && end > start) {
      setAnalysisTimeRange(start, end);
      return;
    }
    if (eventData["xaxis.autorange"]) {
      clearAnalysisTimeRange();
    }
  });
}

function renderAnalysisView() {
  renderAnalysisMeta();
  drawAnalysisScatter();
  drawAnalysisScatter3d();
  drawAnalysisLeverage();
  drawAnalysisHeatmap();
  drawAnalysisWaveform();
  if (state.analysisScatterWindow && !state.analysisScatterWindow.closed) {
    openAnalysisScatterWindow();
  }
  if (state.analysisScatter3dWindow && !state.analysisScatter3dWindow.closed) {
    openAnalysisScatter3dWindow();
  }
}

function updateAnalysisPlaybackMarker(force = false) {
  const audio = document.getElementById("analysis-audio");
  if (!audio) return;
  enforceAnalysisPlaybackWindow();
  const nextSec = Number.isFinite(audio.currentTime) ? audio.currentTime : 0;
  if (!force && Number.isFinite(state.analysisPlaybackSec) && Math.abs(nextSec - state.analysisPlaybackSec) < 0.05) {
    return;
  }
  state.analysisPlaybackSec = nextSec;
  drawAnalysisScatter();
  drawAnalysisLeverage();
  drawAnalysisHeatmap();
  drawAnalysisWaveform();
  if (force || audio.paused || audio.ended) {
    drawAnalysisScatter3d();
  }
}

function queueAnalysisPlaybackMarkerUpdate(force = false) {
  if (force) {
    updateAnalysisPlaybackMarker(true);
    return;
  }
  if (state.analysisPlaybackFramePending) return;
  state.analysisPlaybackFramePending = true;
  window.requestAnimationFrame(() => {
    state.analysisPlaybackFramePending = false;
    updateAnalysisPlaybackMarker(false);
  });
}

function localInputToUtc(value) {
  if (!value) return "";
  const dt = new Date(value);
  if (Number.isNaN(dt.getTime())) return "";
  return dt.toISOString().replace(".000Z", "Z");
}

function renderSchedules() {
  const node = document.getElementById("schedule-list");
  if (!node) return;
  if (!state.schedules.length) {
    node.innerHTML = "<div class='muted'>No scheduled recordings.</div>";
    return;
  }
  node.innerHTML = state.schedules
    .map(
      (item) => `
      <div class="list-item">
        <div class="recording-row">
          <div class="recording-main">
            <div class="list-title">${item.label || item.name}</div>
            <div class="list-sub">${item.id} | ${item.repeat} | ${item.duration_sec}s | enabled=${item.enabled ? "yes" : "no"}</div>
            <div class="list-sub">next: ${item.next_run_utc || "-"} | last: ${item.last_run_utc || "-"}</div>
            ${item.last_error ? `<div class="list-sub">error: ${item.last_error}</div>` : ""}
          </div>
          <div class="recording-actions">
            <button class="mini-button" data-schedule-enable="${item.id}">Enable</button>
            <button class="mini-button" data-schedule-disable="${item.id}">Disable</button>
            <button class="mini-button button-secondary" data-schedule-delete="${item.id}">Delete</button>
          </div>
        </div>
      </div>
    `
    )
    .join("");
  node.querySelectorAll("[data-schedule-enable]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await api(`/api/v1/schedules/${btn.getAttribute("data-schedule-enable")}/enable`, { method: "POST", body: JSON.stringify({}) });
        await refreshSchedules();
      } catch (err) {
        setFlash(String(err), true);
      }
    });
  });
  node.querySelectorAll("[data-schedule-disable]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await api(`/api/v1/schedules/${btn.getAttribute("data-schedule-disable")}/disable`, { method: "POST", body: JSON.stringify({}) });
        await refreshSchedules();
      } catch (err) {
        setFlash(String(err), true);
      }
    });
  });
  node.querySelectorAll("[data-schedule-delete]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const scheduleId = btn.getAttribute("data-schedule-delete");
      if (!window.confirm(`Delete schedule '${scheduleId}'?`)) return;
      try {
        await api(`/api/v1/schedules/${scheduleId}`, { method: "DELETE" });
        await refreshSchedules();
      } catch (err) {
        setFlash(String(err), true);
      }
    });
  });
}

async function selectRecording(recordingId) {
  const normalizedRecordingId = String(recordingId || "");
  state.selectedRecordingId = normalizedRecordingId;
  renderRecorderSummary();
  if (!normalizedRecordingId) {
    document.getElementById("recording-preview-meta").textContent = "Choose a recording from the list to preview it here.";
    const audio = document.getElementById("recording-audio");
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
    drawWaveform("recording-waveform", []);
    return;
  }
  try {
    const detail = await api(`/api/v1/recordings/${normalizedRecordingId}`);
    const waveform = await api(`/api/v1/recordings/${normalizedRecordingId}/waveform`);
    document.getElementById("recording-preview-meta").textContent =
      `${detail.recording.source_label} · ${detail.recording.duration_sec.toFixed(2)}s · ${detail.recording.sample_rate} Hz`;
    await loadAudioBlob("recording-audio", `/api/v1/recordings/${normalizedRecordingId}/audio?v=${Date.now()}`);
    drawWaveform("recording-waveform", waveform.points || []);
  } catch (err) {
    setFlash(String(err), true);
  }
}

function drawWaveform(canvasId, points) {
  const node = document.getElementById(canvasId);
  if (!node || typeof window.Plotly === "undefined") return;
  const syncWithSourceViews = canvasId === "source-waveform";
  if (!points.length) {
    window.Plotly.react(
      node,
      [],
      {
        margin: { l: 48, r: 20, t: 24, b: 40 },
        paper_bgcolor: "#f7f1e6",
        plot_bgcolor: "#f7f1e6",
        annotations: [{ text: "No waveform data yet.", x: 0.5, y: 0.5, xref: "paper", yref: "paper", showarrow: false }],
      },
      { displayModeBar: false, responsive: true }
    );
    return;
  }
  const xs = points.map((point) => point.t);
  const yMax = points.map((point) => point.max);
  const yMin = points.map((point) => point.min);
  window.Plotly.react(
    node,
    [
      {
        x: xs,
        y: yMax,
        mode: "lines",
        line: { color: "#1f6159", width: 1 },
        hovertemplate: "t=%{x:.2f}s<br>max=%{y:.3f}<extra></extra>",
      },
      {
        x: xs,
        y: yMin,
        mode: "lines",
        line: { color: "#1f6159", width: 1 },
        fill: "tonexty",
        fillcolor: "rgba(31, 97, 89, 0.24)",
        hovertemplate: "t=%{x:.2f}s<br>min=%{y:.3f}<extra></extra>",
      },
    ],
    {
      margin: { l: 48, r: 20, t: 24, b: 40 },
      paper_bgcolor: "#f7f1e6",
      plot_bgcolor: "#f7f1e6",
      dragmode: "zoom",
      showlegend: false,
      shapes: syncWithSourceViews ? waveformCursorShape() : [],
      xaxis: {
        title: "Time (s)",
        gridcolor: "#e0d5c2",
        range: syncWithSourceViews ? state.sourceTimeRange || undefined : undefined,
        autorange: syncWithSourceViews ? !state.sourceTimeRange : true,
      },
      yaxis: { title: "Amplitude", range: [-1.05, 1.05], gridcolor: "#e0d5c2", fixedrange: true },
    },
    { displayModeBar: false, responsive: true }
  );
  if (typeof node.removeAllListeners === "function") {
    node.removeAllListeners("plotly_relayout");
  }
  if (!syncWithSourceViews) {
    return;
  }
  node.on("plotly_relayout", (eventData) => {
    if (state.sourceViewSyncing) return;
    const start = Number(eventData["xaxis.range[0]"]);
    const end = Number(eventData["xaxis.range[1]"]);
    if (Number.isFinite(start) && Number.isFinite(end) && end > start) {
      setSourceTimeRange(start, end);
      return;
    }
    if (eventData["xaxis.autorange"]) {
      clearSourceTimeRange();
    }
  });
}

function drawSpectrogram(payload) {
  const node = document.getElementById("source-spectrogram");
  if (!node || typeof window.Plotly === "undefined") return;
  const times = payload?.times || [];
  const freqs = payload?.freqs || [];
  const z = payload?.z || [];
  if (!times.length || !freqs.length || !z.length) {
    window.Plotly.react(
      node,
      [],
      {
        margin: { l: 56, r: 20, t: 24, b: 40 },
        paper_bgcolor: "#f7f1e6",
        plot_bgcolor: "#f7f1e6",
        annotations: [{ text: "No spectrogram data yet.", x: 0.5, y: 0.5, xref: "paper", yref: "paper", showarrow: false }],
      },
      { displayModeBar: false, responsive: true }
    );
    return;
  }
  const axisMode = payload?.freq_axis_mode === "log" ? "log" : "linear";
  window.Plotly.react(
    node,
    [
      {
        type: "heatmap",
        x: times,
        y: freqs,
        z,
        colorscale: [
          [0.0, "#f8f4ec"],
          [0.16, "#e6efe7"],
          [0.36, "#bdd8d1"],
          [0.58, "#87b8b0"],
          [0.8, "#d8aa72"],
          [1.0, "#f4d7a1"],
        ],
        zmin: -110,
        zmax: 0,
        hovertemplate: "t=%{x:.2f}s<br>f=%{y:.0f}Hz<br>dB=%{z:.1f}<extra></extra>",
        colorbar: { title: "dB" },
      },
    ],
    {
      margin: { l: 56, r: 20, t: 24, b: 40 },
      paper_bgcolor: "#f7f1e6",
      plot_bgcolor: "#f7f1e6",
      dragmode: "zoom",
      shapes: spectrogramCursorShape(),
      xaxis: {
        title: "Time (s)",
        gridcolor: "#e0d5c2",
        range: state.sourceTimeRange || undefined,
        autorange: state.sourceTimeRange ? false : true,
      },
      yaxis: { title: "Frequency (Hz)", gridcolor: "#e0d5c2", type: axisMode },
    },
    { displayModeBar: false, responsive: true }
  );
  if (typeof node.removeAllListeners === "function") {
    node.removeAllListeners("plotly_relayout");
  }
  node.on("plotly_relayout", (eventData) => {
    if (state.sourceViewSyncing) return;
    const start = Number(eventData["xaxis.range[0]"]);
    const end = Number(eventData["xaxis.range[1]"]);
    if (Number.isFinite(start) && Number.isFinite(end) && end > start) {
      setSourceTimeRange(start, end);
      return;
    }
    if (eventData["xaxis.autorange"]) {
      clearSourceTimeRange();
    }
  });
}

function buildSurface3dGrid(payload) {
  const times = payload?.times || [];
  const freqs = payload?.freqs || [];
  let z = payload?.z || [];
  if (!times.length || !freqs.length || !z.length) {
    return null;
  }
  let xs = times;
  let ys = freqs;
  const axisMode = payload?.freq_axis_mode === "log" ? "log" : "linear";
  if (state.sourceTimeRange) {
    const [t0, t1] = state.sourceTimeRange;
    const timeIndexes = [];
    for (let idx = 0; idx < xs.length; idx += 1) {
      const t = xs[idx];
      if (t >= t0 && t <= t1) timeIndexes.push(idx);
    }
    if (timeIndexes.length >= 2) {
      xs = timeIndexes.map((idx) => xs[idx]);
      z = z.map((row) => timeIndexes.map((idx) => row[idx]));
    }
  }
  if (xs.length > 180) {
    const stepT = Math.max(1, Math.floor(xs.length / 180));
    xs = xs.filter((_, idx) => idx % stepT === 0);
    z = z.map((row) => row.filter((_, idx) => idx % stepT === 0));
  }
  if (ys.length > 96) {
    const stepF = Math.max(1, Math.floor(ys.length / 96));
    ys = ys.filter((_, idx) => idx % stepF === 0);
    z = z.filter((_, idx) => idx % stepF === 0);
  }
  const plotYs = axisMode === "log" ? ys.map((value) => Math.log10(Math.max(1, value))) : ys;
  return { xs, plotYs, z, axisMode };
}

function buildSurface3dMarkerTrace(grid) {
  if (!grid) {
    return {
      type: "scatter3d",
      mode: "lines",
      x: [],
      y: [],
      z: [],
      line: { color: "#c84f2f", width: 4 },
      hoverinfo: "skip",
      showlegend: false,
    };
  }
  const { xs, plotYs, z } = grid;
  const cursor = playbackCursorSec();
  if (cursor === null || !xs.length || !plotYs.length || !z.length) {
    return {
      type: "scatter3d",
      mode: "lines",
      x: [],
      y: [],
      z: [],
      line: { color: "#c84f2f", width: 4 },
      hoverinfo: "skip",
      showlegend: false,
    };
  }
  let markerIndex = 0;
  let bestDistance = Math.abs(xs[0] - cursor);
  for (let idx = 1; idx < xs.length; idx += 1) {
    const distance = Math.abs(xs[idx] - cursor);
    if (distance < bestDistance) {
      bestDistance = distance;
      markerIndex = idx;
    }
  }
  const markerTime = xs[markerIndex];
  const markerZs = z.map((row) => {
    const value = row[markerIndex];
    return Number.isFinite(value) ? value + 4 : 4;
  });
  return {
    type: "scatter3d",
    mode: "lines",
    x: plotYs.map(() => markerTime),
    y: plotYs,
    z: markerZs,
    line: { color: "#c84f2f", width: 4 },
    hoverinfo: "skip",
    showlegend: false,
  };
}

function buildSurface3dFigure(payload) {
  const grid = buildSurface3dGrid(payload);
  if (!grid) {
    return {
      data: [],
      layout: {
        margin: { l: 0, r: 0, t: 24, b: 0 },
        paper_bgcolor: "#f7f1e6",
        plot_bgcolor: "#f7f1e6",
        annotations: [{ text: "No 3D data yet.", x: 0.5, y: 0.5, xref: "paper", yref: "paper", showarrow: false }],
      },
    };
  }
  const { xs, plotYs, z, axisMode } = grid;
  return {
    data: [
      {
        type: "surface",
        x: xs,
        y: plotYs,
        z,
        colorscale: SURFACE_COLOR_SCALE,
        cmin: -110,
        cmax: 0,
        showscale: false,
        hovertemplate: "t=%{x:.2f}s<br>f=%{y:.0f}Hz<br>dB=%{z:.1f}<extra></extra>",
      },
      buildSurface3dMarkerTrace(grid),
    ],
    layout: {
      margin: { l: 0, r: 0, t: 24, b: 0 },
      paper_bgcolor: "#f7f1e6",
      uirevision: "source-surface-3d",
      scene: {
        uirevision: "source-surface-3d-scene",
        dragmode: "orbit",
        xaxis: { title: "Time (s)", backgroundcolor: "#f7f1e6", gridcolor: "#dccfb9" },
        yaxis: {
          title: axisMode === "log" ? "log10 Freq (Hz)" : "Freq (Hz)",
          backgroundcolor: "#f7f1e6",
          gridcolor: "#dccfb9",
        },
        zaxis: { title: "dB", backgroundcolor: "#f7f1e6", gridcolor: "#dccfb9" },
        camera: state.sourceSurfaceCamera || DEFAULT_SURFACE_CAMERA,
      },
    },
  };
}

function drawSurface3d(payload) {
  const node = document.getElementById("source-surface-3d");
  if (!node || typeof window.Plotly === "undefined") return;
  const liveCamera = node?._fullLayout?.scene?.camera || node?.layout?.scene?.camera || null;
  if (liveCamera) {
    state.sourceSurfaceCamera = liveCamera;
  }
  const figure = buildSurface3dFigure(payload);
  window.Plotly.react(node, figure.data, figure.layout, { displayModeBar: false, responsive: true });
  if (typeof node.removeAllListeners === "function") {
    node.removeAllListeners("plotly_relayouting");
    node.removeAllListeners("plotly_relayout");
  }
  node.on("plotly_relayouting", (eventData) => {
    state.sourceSurfaceInteracting = true;
    const camera = eventData["scene.camera"];
    if (camera) {
      state.sourceSurfaceCamera = camera;
    }
    if (state.sourceSurfaceInteractionTimer) {
      window.clearTimeout(state.sourceSurfaceInteractionTimer);
    }
    state.sourceSurfaceInteractionTimer = window.setTimeout(() => {
      state.sourceSurfaceInteracting = false;
      state.sourceSurfaceInteractionTimer = null;
    }, 180);
  });
  node.on("plotly_relayout", (eventData) => {
    const camera = eventData["scene.camera"];
    if (camera) {
      state.sourceSurfaceCamera = camera;
    }
    state.sourceSurfaceInteracting = false;
    if (state.sourceSurfaceInteractionTimer) {
      window.clearTimeout(state.sourceSurfaceInteractionTimer);
      state.sourceSurfaceInteractionTimer = null;
    }
  });
}

function updateSurface3dMarker(payload) {
  const node = document.getElementById("source-surface-3d");
  if (!node || typeof window.Plotly === "undefined") return;
  if (state.sourceSurfaceInteracting) return;
  if (!node.data || node.data.length < 2) {
    drawSurface3d(payload);
    return;
  }
  const liveCamera = node?._fullLayout?.scene?.camera || node?.layout?.scene?.camera || state.sourceSurfaceCamera || null;
  if (liveCamera) {
    state.sourceSurfaceCamera = liveCamera;
  }
  const markerTrace = buildSurface3dMarkerTrace(buildSurface3dGrid(payload));
  window.Plotly.restyle(
    node,
    {
      x: [markerTrace.x],
      y: [markerTrace.y],
      z: [markerTrace.z],
    },
    [1]
  );
}

function renderSourceViews() {
  state.sourceViewSyncing = true;
  try {
    drawWaveform("source-waveform", state.sourceWaveform?.points || []);
    drawSpectrogram(state.sourceSpectrogram);
    drawSurface3d(state.sourceSpectrogram);
    if (state.surfaceWindow && !state.surfaceWindow.closed) {
      openSurfaceWindow();
    }
  } finally {
    state.sourceViewSyncing = false;
  }
}

function openSurfaceWindow() {
  const source = state.sources.find((item) => item.source_id === state.selectedSourceId);
  const title = source ? `SoundExplorer 3D: ${sourceDisplayName(source)}` : "SoundExplorer 3D";
  const popup = state.surfaceWindow && !state.surfaceWindow.closed ? state.surfaceWindow : window.open("", "soundexplorer3d", "width=1200,height=900,resizable=yes,scrollbars=yes");
  if (!popup) {
    setFlash("Popup blocked by browser.", true);
    return;
  }
  state.surfaceWindow = popup;
  popup.document.open();
  popup.document.write(`<!DOCTYPE html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <title>${title}</title>
    <script src="https://cdn.plot.ly/plotly-2.35.2.min.js"></script>
    <style>
      body { margin: 0; font-family: Georgia, serif; background: #f7f1e6; color: #1e2b2d; }
      .shell { padding: 16px; }
      .title { font-size: 20px; font-weight: 600; margin-bottom: 6px; }
      .meta { font-size: 12px; color: #5d6763; margin-bottom: 12px; }
      #surface3d { width: 100%; height: calc(100vh - 72px); }
    </style>
  </head>
  <body>
    <div class="shell">
      <div class="title">${title}</div>
      <div class="meta">This window shows the current 3D surface snapshot from SoundExplorer.</div>
      <div id="surface3d"></div>
    </div>
  </body>
</html>`);
  popup.document.close();
  const render = () => {
    const plotly = popup.Plotly;
    const node = popup.document.getElementById("surface3d");
    if (!plotly || !node) return;
    const figure = buildSurface3dFigure(state.sourceSpectrogram);
    plotly.react(node, figure.data, figure.layout, { displayModeBar: true, responsive: true });
  };
  const tryRender = () => {
    if (popup.Plotly && popup.document.getElementById("surface3d")) {
      render();
    } else {
      popup.setTimeout(tryRender, 100);
    }
  };
  tryRender();
}

function openAnalysisScatterWindow() {
  const source = state.sources.find((item) => item.source_id === state.analysisSelectedSourceId);
  const title = source ? `Analyse 2D: ${sourceDisplayName(source)}` : "Analyse 2D";
  const popup =
    state.analysisScatterWindow && !state.analysisScatterWindow.closed
      ? state.analysisScatterWindow
      : window.open("", "analysisScatter2d", "width=1200,height=860,resizable=yes,scrollbars=yes");
  if (!popup) {
    setFlash("Popup blocked by browser.", true);
    return;
  }
  state.analysisScatterWindow = popup;
  popup.document.open();
  popup.document.write(`<!DOCTYPE html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <title>${title}</title>
    <script src="https://cdn.plot.ly/plotly-2.35.2.min.js"></script>
    <style>
      body { margin: 0; font-family: Georgia, serif; background: #f7f1e6; color: #1e2b2d; }
      .shell { padding: 16px; }
      .title { font-size: 20px; font-weight: 600; margin-bottom: 6px; }
      .meta { font-size: 12px; color: #5d6763; margin-bottom: 12px; }
      #analysisScatter2dPlot { width: 100%; height: calc(100vh - 72px); }
    </style>
  </head>
  <body>
    <div class="shell">
      <div class="title">${title}</div>
      <div class="meta">PCA scatter for the selected source and current waveform interval.</div>
      <div id="analysisScatter2dPlot"></div>
    </div>
  </body>
</html>`);
  popup.document.close();
  const render = () => {
    const plotly = popup.Plotly;
    const node = popup.document.getElementById("analysisScatter2dPlot");
    const figureNode = document.getElementById("analysis-pca-scatter");
    const data = figureNode?.data;
    const layout = figureNode?.layout;
    if (!plotly || !node || !data || !layout) return;
    plotly.react(
      node,
      data,
      {
        ...layout,
        height: null,
        margin: { l: 54, r: 18, t: 32, b: 44 },
      },
      { displayModeBar: true, responsive: true }
    );
  };
  const tryRender = () => {
    if (popup.Plotly && popup.document.getElementById("analysisScatter2dPlot")) {
      render();
    } else {
      popup.setTimeout(tryRender, 100);
    }
  };
  tryRender();
}

function openAnalysisScatter3dWindow() {
  const source = state.sources.find((item) => item.source_id === state.analysisSelectedSourceId);
  const title = source ? `Analyse 3D: ${sourceDisplayName(source)}` : "Analyse 3D";
  const popup =
    state.analysisScatter3dWindow && !state.analysisScatter3dWindow.closed
      ? state.analysisScatter3dWindow
      : window.open("", "analysisScatter3d", "width=1300,height=920,resizable=yes,scrollbars=yes");
  if (!popup) {
    setFlash("Popup blocked by browser.", true);
    return;
  }
  state.analysisScatter3dWindow = popup;
  popup.document.open();
  popup.document.write(`<!DOCTYPE html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <title>${title}</title>
    <script src="https://cdn.plot.ly/plotly-2.35.2.min.js"></script>
    <style>
      body { margin: 0; font-family: Georgia, serif; background: #f7f1e6; color: #1e2b2d; }
      .shell { padding: 16px; }
      .title { font-size: 20px; font-weight: 600; margin-bottom: 6px; }
      .meta { font-size: 12px; color: #5d6763; margin-bottom: 12px; }
      #analysisScatter3dPlot { width: 100%; height: calc(100vh - 72px); }
    </style>
  </head>
  <body>
    <div class="shell">
      <div class="title">${title}</div>
      <div class="meta">PCA 3D scores for the selected source and current waveform interval.</div>
      <div id="analysisScatter3dPlot"></div>
    </div>
  </body>
</html>`);
  popup.document.close();
  const render = () => {
    const plotly = popup.Plotly;
    const node = popup.document.getElementById("analysisScatter3dPlot");
    const figureNode = document.getElementById("analysis-pca-scatter-3d");
    const data = figureNode?.data;
    const layout = figureNode?.layout;
    if (!plotly || !node || !data || !layout) return;
    plotly.react(
      node,
      data,
      {
        ...layout,
        height: null,
      },
      { displayModeBar: true, responsive: true }
    );
  };
  const tryRender = () => {
    if (popup.Plotly && popup.document.getElementById("analysisScatter3dPlot")) {
      render();
    } else {
      popup.setTimeout(tryRender, 100);
    }
  };
  tryRender();
}

function openAnalysisNotesWindow() {
  const popup =
    state.analysisNotesWindow && !state.analysisNotesWindow.closed
      ? state.analysisNotesWindow
      : window.open("", "analysisNotesWindow", "width=760,height=680,resizable=yes,scrollbars=yes");
  if (!popup) {
    setFlash("Popup blocked by browser.", true);
    return;
  }
  state.analysisNotesWindow = popup;
  popup.document.open();
  popup.document.write(`<!DOCTYPE html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <title>Analyse Notes</title>
    <style>
      body { margin: 0; font-family: Georgia, serif; background: #f7f1e6; color: #1e2b2d; }
      .shell { padding: 18px; }
      .title { font-size: 20px; font-weight: 600; margin-bottom: 6px; }
      .meta { font-size: 12px; color: #5d6763; margin-bottom: 12px; }
      textarea {
        width: 100%;
        height: calc(100vh - 118px);
        border: 1px solid #cfc2af;
        border-radius: 12px;
        padding: 12px;
        box-sizing: border-box;
        background: #fffdf9;
        color: #1e2b2d;
        resize: none;
        font: 14px/1.4 Georgia, serif;
      }
    </style>
  </head>
  <body>
    <div class="shell">
      <div class="title">Analysis Notes</div>
      <div class="meta">Notes saved here are used when you save the current analysis run.</div>
      <textarea id="analysisNotesArea" placeholder="Write notes for this analysis run..."></textarea>
    </div>
  </body>
</html>`);
  popup.document.close();
  const attach = () => {
    const textarea = popup.document.getElementById("analysisNotesArea");
    if (!textarea) {
      popup.setTimeout(attach, 100);
      return;
    }
    textarea.value = state.analysisNotesText || "";
    textarea.focus();
    textarea.selectionStart = textarea.value.length;
    textarea.selectionEnd = textarea.value.length;
    textarea.oninput = () => {
      state.analysisNotesText = textarea.value;
    };
  };
  attach();
}

function renderRecorderSummary() {
  const statusNode = document.getElementById("recorder-status");
  const listNode = document.getElementById("recorder-sources");
  const recordingsNode = document.getElementById("recordings-list");
  const summaryNode = document.getElementById("record-status-summary");
  if (!statusNode || !listNode) return;
  const recording = state.recordingStatus || { running: false };
  statusNode.textContent = JSON.stringify(recording, null, 2);
  if (summaryNode) {
    summaryNode.textContent = recording.running
      ? `Running · ${Number(recording.elapsed_sec || 0).toFixed(1)}s · ${recording.source || "unknown"}`
      : `Idle · ${state.recordings.length} recordings saved · ${state.devices.length} input devices visible`;
  }
  listNode.innerHTML = state.sources.length
    ? state.sources
        .map(
          (item) => `
          <div class="list-item">
            <div class="list-title">${sourceDisplayName(item)}</div>
            <div class="list-sub">${item.source_kind} | ${item.duration_sec.toFixed(2)}s | ${item.source_id}</div>
            ${sourceSecondaryName(item) ? `<div class="list-sub">file: ${sourceSecondaryName(item)}</div>` : ""}
          </div>
        `
        )
        .join("")
    : "<div class='muted'>No sources available.</div>";
  if (recordingsNode) {
    recordingsNode.innerHTML = state.recordings.length
      ? state.recordings
          .map(
            (item) => `
            <div class="list-item recording-item ${item.recording_id === state.selectedRecordingId ? "active" : ""}" data-recording-id="${item.recording_id}">
              <div class="recording-row">
                <div class="recording-main" data-recording-open="${item.recording_id}">
                  <div class="list-title">${item.source_label} · ${item.duration_sec.toFixed(2)}s</div>
                  <div class="list-sub">${item.source_type} | ${item.sample_rate} Hz | ${item.recording_id}</div>
                </div>
                <div class="recording-actions">
                  <button class="mini-button" data-recording-rename="${item.recording_id}">Rename</button>
                  <button class="mini-button button-secondary" data-recording-delete="${item.recording_id}">Delete</button>
                </div>
              </div>
            </div>
          `
          )
          .join("")
      : "<div class='muted'>No recordings saved yet.</div>";
    recordingsNode.querySelectorAll("[data-recording-id]").forEach((node) => {
      node.addEventListener("click", (event) => {
        const target = event.target;
        if (target instanceof Element && target.closest("[data-recording-rename], [data-recording-delete]")) {
          return;
        }
        selectRecording(node.getAttribute("data-recording-id"));
      });
    });
    recordingsNode.querySelectorAll("[data-recording-rename]").forEach((node) => {
      node.addEventListener("click", async (event) => {
        event.stopPropagation();
        const recordingId = node.getAttribute("data-recording-rename");
        const recording = state.recordings.find((item) => item.recording_id === recordingId);
        const nextName = window.prompt("Rename recording", recording?.source_label || "");
        if (!nextName || !nextName.trim()) return;
        try {
          await api(`/api/v1/recordings/${recordingId}`, {
            method: "PATCH",
            body: JSON.stringify({ name: nextName.trim() }),
          });
          setFlash("Recording renamed.", false);
          await refreshRecordings();
          await refreshSources();
        } catch (err) {
          setFlash(String(err), true);
        }
      });
    });
    recordingsNode.querySelectorAll("[data-recording-delete]").forEach((node) => {
      node.addEventListener("click", async (event) => {
        event.stopPropagation();
        const recordingId = node.getAttribute("data-recording-delete");
        const recording = state.recordings.find((item) => item.recording_id === recordingId);
        if (!window.confirm(`Delete recording '${recording?.source_label || recordingId}'?`)) return;
        try {
          await api(`/api/v1/recordings/${recordingId}`, { method: "DELETE" });
          if (state.selectedRecordingId === recordingId) {
            state.selectedRecordingId = "";
          }
          setFlash("Recording deleted.", false);
          await refreshRecordings();
          await refreshSources();
        } catch (err) {
          setFlash(String(err), true);
        }
      });
    });
  }
}

async function refreshHealth() {
  try {
    const payload = await api("/api/v1/health");
    document.getElementById("health-pill").textContent = `OK · ${payload.time}`;
  } catch (err) {
    document.getElementById("health-pill").textContent = "Backend unavailable";
    setFlash(String(err), true);
  }
}

async function refreshSources() {
  const payload = await api("/api/v1/sources");
  state.sources = payload.items || [];
  if (!state.selectedSourceId && state.sources.length) {
    state.selectedSourceId = state.sources[0].source_id;
  }
  if (state.selectedSourceId && !state.sources.some((item) => item.source_id === state.selectedSourceId)) {
    state.selectedSourceId = state.sources.length ? state.sources[0].source_id : "";
  }
  if (!state.analysisSelectedSourceId && state.sources.length) {
    state.analysisSelectedSourceId = state.sources[0].source_id;
  }
  if (state.analysisSelectedSourceId && !state.sources.some((item) => item.source_id === state.analysisSelectedSourceId)) {
    state.analysisSelectedSourceId = state.sources.length ? state.sources[0].source_id : "";
  }
  renderSources();
  renderRecorderSummary();
  if (state.selectedSourceId && !state.sourceTimeRange) {
    state.sourcePlaybackOffsetSec = 0;
    await loadAudioBlob("source-audio", `/api/v1/sources/${state.selectedSourceId}/audio?v=${Date.now()}`);
  }
  await loadSelectedSourceWaveform();
  await refreshAnalysisView(state.route === "analyse");
}

async function refreshDevices() {
  const payload = await api("/api/v1/recordings/devices");
  state.devices = payload.items || [];
  renderDevices();
  renderRecorderSummary();
}

async function refreshRecordingStatus() {
  const previous = state.recordingStatus || null;
  const payload = await api("/api/v1/recordings/status");
  state.recordingStatus = payload.recording || null;
  renderRecorderSummary();
  renderLiveFlash();
  const prevRunning = Boolean(previous && previous.running);
  const nextRunning = Boolean(state.recordingStatus && state.recordingStatus.running);
  const finishedNow = prevRunning && !nextRunning;
  const newFileReady =
    !nextRunning &&
    state.recordingStatus &&
    state.recordingStatus.file_path &&
    (!previous || previous.file_path !== state.recordingStatus.file_path);
  if (finishedNow || newFileReady) {
    await refreshRecordings();
    await refreshSources();
  }
}

async function refreshRecordings() {
  const payload = await api("/api/v1/recordings");
  state.recordings = payload.items || [];
  if (!state.selectedRecordingId && state.recordings.length) {
    state.selectedRecordingId = state.recordings[0].recording_id;
  }
  if (state.selectedRecordingId && !state.recordings.some((item) => item.recording_id === state.selectedRecordingId)) {
    state.selectedRecordingId = state.recordings.length ? state.recordings[0].recording_id : "";
  }
  renderRecorderSummary();
  await selectRecording(state.selectedRecordingId);
}

async function refreshSchedules() {
  const payload = await api("/api/v1/schedules");
  state.schedules = payload.items || [];
  renderSchedules();
}

async function refreshClasses() {
  const payload = await api("/api/v1/classes");
  state.classes = payload.items || [];
  renderClasses();
}

async function refreshEvents() {
  const payload = await api("/api/v1/events");
  state.events = payload.items || [];
  renderEvents();
  renderRecorderSummary();
}

async function loadSelectedSourceWaveform() {
  const sourceId = state.selectedSourceId || document.getElementById("source-select")?.value || "";
  if (!sourceId) {
    drawWaveform("source-waveform", []);
    drawSpectrogram(null);
    drawSurface3d(null);
    return;
  }
  try {
    const maxFreqHz = Number(document.getElementById("source-max-freq")?.value || 20000);
    const fftStepMs = Number(document.getElementById("source-fft-step")?.value || 1);
    const noiseFilter = document.getElementById("source-noise-filter")?.value || "off";
    const noiseSourceId = document.getElementById("source-noise-reference")?.value || "__self__";
    const freqAxisMode = document.getElementById("source-freq-axis")?.value || "linear";
    const [waveform, spectrogram] = await Promise.all([
      api(`/api/v1/sources/${sourceId}/waveform`),
      api(
        `/api/v1/sources/${sourceId}/spectrogram?max_freq_hz=${encodeURIComponent(maxFreqHz)}&fft_step_ms=${encodeURIComponent(fftStepMs)}&noise_filter=${encodeURIComponent(noiseFilter)}&noise_source_id=${encodeURIComponent(noiseSourceId)}&freq_axis_mode=${encodeURIComponent(freqAxisMode)}`
      ),
    ]);
    state.sourceWaveform = waveform;
    state.sourceSpectrogram = spectrogram;
    renderSourceViews();
  } catch (err) {
    state.sourceWaveform = null;
    state.sourceSpectrogram = null;
    renderSourceViews();
    setFlash(String(err), true);
  }
}

async function refreshAnalysisRuns() {
  const payload = await api("/api/v1/analysis/runs");
  state.analysisRuns = payload.items || [];
  renderAnalysisRuns();
}

async function refreshAnalysisView(loadAudio = false) {
  const sourceId = state.analysisSelectedSourceId || document.getElementById("analysis-source")?.value || "";
  if (!sourceId) {
    state.analysisPcaView = null;
    state.analysisWaveform = null;
    renderAnalysisView();
    return;
  }
  try {
    const maxFreqHz = Number(document.getElementById("analysis-max-freq")?.value || 12000);
    const fftStepMs = Number(document.getElementById("analysis-fft-step")?.value || 5.333);
    const matrixMode = document.getElementById("analysis-matrix-mode")?.value || "linear";
    const noiseFilter = document.getElementById("analysis-noise-filter")?.value || "off";
    const noiseSourceId = document.getElementById("analysis-noise-reference")?.value || "__self__";
    const [waveform, pcaView] = await Promise.all([
      api(`/api/v1/sources/${sourceId}/waveform?max_points=1800`),
      api(
        `/api/v1/analysis/pca_view?source_id=${encodeURIComponent(sourceId)}&max_freq_hz=${encodeURIComponent(maxFreqHz)}&fft_step_ms=${encodeURIComponent(fftStepMs)}&matrix_mode=${encodeURIComponent(matrixMode)}&noise_filter=${encodeURIComponent(noiseFilter)}&noise_source_id=${encodeURIComponent(noiseSourceId)}`
      ),
    ]);
    state.analysisWaveform = waveform;
    state.analysisPcaView = pcaView;
    const range = analysisSelectionRange();
    const payloadTimes = pcaView?.times || [];
    if (range && payloadTimes.length) {
      const minTime = Number(payloadTimes[0]);
      const maxTime = Number(payloadTimes[payloadTimes.length - 1]);
      if (range[1] < minTime || range[0] > maxTime) {
        state.analysisTimeRange = null;
      }
    }
    if (state.analysisScoreSelection.length && payloadTimes.length) {
      state.analysisScoreSelection = state.analysisScoreSelection.filter((idx) => idx < payloadTimes.length);
    }
    if (loadAudio) {
      state.analysisPlaybackSec = 0;
      await loadAudioBlob("analysis-audio", `/api/v1/sources/${sourceId}/audio?v=${Date.now()}`);
      syncAnalysisAudioToSelection();
    }
    renderAnalysisView();
  } catch (err) {
    state.analysisPcaView = null;
    state.analysisWaveform = null;
    renderAnalysisView();
    setFlash(String(err), true);
  }
}

async function refreshAll() {
  await refreshHealth();
  await refreshDevices();
  await refreshRecordingStatus();
  await refreshRecordings();
  await refreshSchedules();
  await refreshSources();
  await refreshClasses();
  await refreshEvents();
  await refreshAnalysisRuns();
}

async function onStartRecording() {
  try {
    const source = document.getElementById("record-source").value;
    let deviceValue = document.getElementById("record-device").value;
    if (source === "live" && !deviceValue && state.devices.length) {
      deviceValue = state.selectedDeviceName || state.devices[0].name || "";
      document.getElementById("record-device").value = deviceValue;
    }
    state.selectedDeviceName = deviceValue;
    window.localStorage.setItem("v4_selected_device_name", deviceValue);
    await api("/api/v1/recordings/start", {
      method: "POST",
      body: JSON.stringify({
        source,
        device: deviceValue,
        label: document.getElementById("record-label").value.trim(),
        duration_sec: Number(document.getElementById("record-duration").value),
        sample_rate: Number(document.getElementById("record-sample-rate").value),
        channels: Number(document.getElementById("record-channels").value),
        freq_hz: Number(document.getElementById("record-freq-hz").value),
        bit_depth: Number(document.getElementById("record-bit-depth").value),
        amplification: Number(document.getElementById("record-amplification").value),
      }),
    });
    await refreshRecordingStatus();
  } catch (err) {
    setFlash(String(err), true);
  }
}

async function onStopRecording() {
  try {
    await api("/api/v1/recordings/stop", { method: "POST", body: JSON.stringify({}) });
    await refreshRecordingStatus();
    await refreshRecordings();
    await refreshSources();
  } catch (err) {
    setFlash(String(err), true);
  }
}

async function onImport() {
  try {
    await api("/api/v1/imports", {
      method: "POST",
      body: JSON.stringify({
        path: document.getElementById("import-path").value.trim(),
        origin_type: document.getElementById("import-origin-type").value.trim(),
        origin_label: document.getElementById("import-origin-label").value.trim(),
        notes: document.getElementById("import-notes").value.trim(),
      }),
    });
    setFlash("Audio imported.");
    await refreshSources();
  } catch (err) {
    setFlash(String(err), true);
  }
}

async function onCreateClass() {
  try {
    await api("/api/v1/classes", {
      method: "POST",
      body: JSON.stringify({
        class_id: document.getElementById("class-id").value.trim(),
        name: document.getElementById("class-name").value.trim(),
        description: document.getElementById("class-description").value.trim(),
      }),
    });
    setFlash("Class created.");
    await refreshClasses();
  } catch (err) {
    setFlash(String(err), true);
  }
}

function onPreviewSegment() {
  previewSegmentAudio().catch((err) => setFlash(String(err), true));
}

async function previewSegmentAudio() {
  const sourceId = state.selectedSourceId || document.getElementById("source-select").value;
  const startSec = Number(document.getElementById("event-start").value);
  const endSec = Number(document.getElementById("event-end").value);
  const mode = document.getElementById("source-audio-mode")?.value || "raw";
  const noiseSourceId = document.getElementById("source-noise-reference")?.value || "__self__";
  state.sourcePlaybackOffsetSec = startSec;
  await loadAudioBlob(
    "source-audio",
    `/api/v1/sources/${sourceId}/audio_segment?start_sec=${startSec}&end_sec=${endSec}&mode=${encodeURIComponent(mode)}&noise_source_id=${encodeURIComponent(noiseSourceId)}&v=${Date.now()}`
  );
  setFlash(`Segment loaded: ${startSec.toFixed(2)}s - ${endSec.toFixed(2)}s`);
}

async function onCreateEvent() {
  try {
    const sourceId = state.selectedSourceId || document.getElementById("source-select").value;
    await api("/api/v1/events", {
      method: "POST",
      body: JSON.stringify({
        source_id: sourceId,
        start_sec: Number(document.getElementById("event-start").value),
        end_sec: Number(document.getElementById("event-end").value),
        class_id: document.getElementById("event-class").value || "unclassified",
        description: document.getElementById("event-description").value.trim(),
        tags: document
          .getElementById("event-tags")
          .value
          .split(",")
          .map((item) => item.trim())
          .filter(Boolean),
        notes: document.getElementById("event-notes").value.trim(),
        status: document.getElementById("event-status").value,
      }),
    });
    setFlash("Event saved.");
    await refreshEvents();
  } catch (err) {
    setFlash(String(err), true);
  }
}

async function onCreateAnalysis() {
  try {
    const sourceId = document.getElementById("analysis-source").value;
    const eventId = document.getElementById("analysis-event-id").value.trim();
    const parameters = {
      max_freq_hz: Number(document.getElementById("analysis-max-freq").value || 12000),
      fft_step_ms: Number(document.getElementById("analysis-fft-step").value || 5.333),
      matrix_mode: document.getElementById("analysis-matrix-mode").value || "linear",
      noise_filter: document.getElementById("analysis-noise-filter").value || "off",
      noise_source_id: document.getElementById("analysis-noise-reference").value || "__self__",
    };
    await api("/api/v1/analysis/runs", {
      method: "POST",
      body: JSON.stringify({
        method: document.getElementById("analysis-method").value.trim(),
        source_ids: sourceId ? [sourceId] : [],
        event_ids: eventId ? [eventId] : [],
        parameters,
        notes: (state.analysisNotesText || "").trim(),
      }),
    });
    setFlash("Analysis run saved.");
    await refreshAnalysisRuns();
  } catch (err) {
    setFlash(String(err), true);
  }
}

async function onCreateSchedule() {
  try {
    await api("/api/v1/schedules", {
      method: "POST",
      body: JSON.stringify({
        name: document.getElementById("schedule-name").value.trim(),
        label: document.getElementById("schedule-label").value.trim(),
        start_at_utc: localInputToUtc(document.getElementById("schedule-start-local").value),
        end_at_utc: localInputToUtc(document.getElementById("schedule-end-local").value),
        repeat: document.getElementById("schedule-repeat").value,
        duration_sec: Number(document.getElementById("schedule-duration").value),
        source: document.getElementById("record-source").value,
        device: document.getElementById("record-device").value,
        sample_rate: Number(document.getElementById("record-sample-rate").value),
        channels: Number(document.getElementById("record-channels").value),
        freq_hz: Number(document.getElementById("record-freq-hz").value),
        bit_depth: Number(document.getElementById("record-bit-depth").value),
        amplification: Number(document.getElementById("record-amplification").value),
        enabled: true,
      }),
    });
    setFlash("Schedule created.", false);
    await refreshSchedules();
  } catch (err) {
    setFlash(String(err), true);
  }
}

function bindEvents() {
  document.getElementById("popout-3d")?.addEventListener("click", openSurfaceWindow);
  document.getElementById("analysis-popout-2d")?.addEventListener("click", openAnalysisScatterWindow);
  document.getElementById("analysis-popout-3d")?.addEventListener("click", openAnalysisScatter3dWindow);
  document.getElementById("save-3d-default")?.addEventListener("click", saveCurrentSurfaceCameraAsDefault);
  document.getElementById("reset-3d-default")?.addEventListener("click", resetStoredSurfaceCameraDefault);
  document.getElementById("analysis-refresh-view")?.addEventListener("click", () => refreshAnalysisView(false));
  document.getElementById("refresh-recorder").addEventListener("click", refreshAll);
  document.getElementById("refresh-sources-explorer").addEventListener("click", refreshSources);
  document.getElementById("refresh-sources").addEventListener("click", refreshSources);
  document.getElementById("record-start").addEventListener("click", onStartRecording);
  document.getElementById("record-stop").addEventListener("click", onStopRecording);
  document.getElementById("record-source").addEventListener("change", renderDevices);
  document.getElementById("record-device").addEventListener("change", (event) => {
    const value = event.target.value || "";
    state.selectedDeviceName = value;
    window.localStorage.setItem("v4_selected_device_name", value);
    applyAuroraRecorderDefaults(value);
  });
  document.getElementById("schedule-create").addEventListener("click", onCreateSchedule);
  document.getElementById("schedule-refresh").addEventListener("click", refreshSchedules);
  document.getElementById("import-submit").addEventListener("click", onImport);
  document.getElementById("class-submit").addEventListener("click", onCreateClass);
  document.getElementById("source-max-freq").addEventListener("change", loadSelectedSourceWaveform);
  document.getElementById("source-fft-step").addEventListener("change", loadSelectedSourceWaveform);
  document.getElementById("source-noise-filter").addEventListener("change", loadSelectedSourceWaveform);
  document.getElementById("source-freq-axis").addEventListener("change", loadSelectedSourceWaveform);
  document.getElementById("source-noise-reference").addEventListener("change", loadSelectedSourceWaveform);
  document.getElementById("event-submit").addEventListener("click", onCreateEvent);
  document.getElementById("analysis-submit").addEventListener("click", onCreateAnalysis);
  const sourceAudio = document.getElementById("source-audio");
  sourceAudio?.addEventListener("timeupdate", () => queueSourcePlaybackMarkerUpdate(false));
  sourceAudio?.addEventListener("seeked", () => queueSourcePlaybackMarkerUpdate(true));
  sourceAudio?.addEventListener("loadedmetadata", () => queueSourcePlaybackMarkerUpdate(true));
  sourceAudio?.addEventListener("play", () => queueSourcePlaybackMarkerUpdate(true));
  sourceAudio?.addEventListener("pause", () => queueSourcePlaybackMarkerUpdate(true));
  sourceAudio?.addEventListener("ended", () => queueSourcePlaybackMarkerUpdate(true));
  const analysisAudio = document.getElementById("analysis-audio");
  analysisAudio?.addEventListener("timeupdate", () => queueAnalysisPlaybackMarkerUpdate(false));
  analysisAudio?.addEventListener("seeked", () => queueAnalysisPlaybackMarkerUpdate(true));
  analysisAudio?.addEventListener("loadedmetadata", () => {
    syncAnalysisAudioToSelection();
    queueAnalysisPlaybackMarkerUpdate(true);
  });
  analysisAudio?.addEventListener("play", () => queueAnalysisPlaybackMarkerUpdate(true));
  analysisAudio?.addEventListener("pause", () => queueAnalysisPlaybackMarkerUpdate(true));
  analysisAudio?.addEventListener("ended", () => queueAnalysisPlaybackMarkerUpdate(true));
  document.getElementById("analysis-source")?.addEventListener("change", async (event) => {
    state.analysisSelectedSourceId = event.target.value || "";
    state.analysisTimeRange = null;
    state.analysisScoreSelection = [];
    state.analysisPlaybackSec = 0;
    await refreshAnalysisView(true);
  });
  ["analysis-max-freq", "analysis-fft-step", "analysis-matrix-mode", "analysis-noise-filter", "analysis-noise-reference"].forEach((id) => {
    document.getElementById(id)?.addEventListener("change", () => refreshAnalysisView(false));
  });
  document.getElementById("source-select").addEventListener("change", async (event) => {
    state.selectedSourceId = event.target.value || "";
    state.sourceTimeRange = null;
    state.sourcePlaybackOffsetSec = 0;
    renderSourceMeta();
    if (state.selectedSourceId) {
      await loadAudioBlob("source-audio", `/api/v1/sources/${state.selectedSourceId}/audio?v=${Date.now()}`);
    }
    await loadSelectedSourceWaveform();
  });
}

async function init() {
  state.route = routeFromPath();
  renderNav();
  bindEvents();
  await refreshAll();
  renderLiveFlash();
  window.setInterval(refreshRecordingStatus, 1500);
}

init();
