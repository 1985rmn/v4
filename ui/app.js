const state = {
  route: "recorder",
  sources: [],
  events: [],
  classes: [],
  analysisRuns: [],
  recordings: [],
  devices: [],
  recordingStatus: null,
  selectedRecordingId: "",
  selectedDeviceName: window.localStorage.getItem("v4_selected_device_name") || "",
};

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
}

function renderLiveFlash() {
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
  document.querySelectorAll(".route-panel").forEach((node) => node.classList.add("hidden"));
  document.getElementById(`route-${state.route}`).classList.remove("hidden");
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
}

function renderSources(selectIds = ["source-select", "analysis-source"]) {
  for (const id of selectIds) {
    const select = document.getElementById(id);
    if (!select) continue;
    const current = select.value;
    select.innerHTML = "";
    state.sources.forEach((item) => {
      const option = document.createElement("option");
      option.value = item.source_id;
      option.textContent = `${item.filename} · ${item.duration_sec.toFixed(2)}s`;
      select.appendChild(option);
    });
    if (current && state.sources.some((item) => item.source_id === current)) {
      select.value = current;
    }
  }
  renderSourceMeta();
}

function renderSourceMeta() {
  const select = document.getElementById("source-select");
  const node = document.getElementById("source-meta");
  if (!select || !node) return;
  const source = state.sources.find((item) => item.source_id === select.value);
  if (!source) {
    node.textContent = "No source selected.";
    return;
  }
  node.textContent = `${source.source_kind} · ${source.sample_rate} Hz · ${source.channels} ch · ${source.duration_sec.toFixed(2)} sec`;
  document.getElementById("source-audio").src = `/api/v1/sources/${source.source_id}/audio`;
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
  if (!node) return;
  if (!state.events.length) {
    node.innerHTML = "<div class='muted'>No saved events yet.</div>";
    return;
  }
  node.innerHTML = state.events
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

async function selectRecording(recordingId) {
  state.selectedRecordingId = recordingId;
  renderRecorderSummary();
  if (!recordingId) {
    document.getElementById("recording-preview-meta").textContent = "Choose a recording from the list to preview it here.";
    document.getElementById("recording-audio").removeAttribute("src");
    drawWaveform([]);
    return;
  }
  try {
    const detail = await api(`/api/v1/recordings/${recordingId}`);
    const waveform = await api(`/api/v1/recordings/${recordingId}/waveform`);
    document.getElementById("recording-preview-meta").textContent =
      `${detail.recording.source_label} · ${detail.recording.duration_sec.toFixed(2)}s · ${detail.recording.sample_rate} Hz`;
    document.getElementById("recording-audio").src = `/api/v1/recordings/${recordingId}/audio`;
    drawWaveform(waveform.points || []);
  } catch (err) {
    setFlash(String(err), true);
  }
}

function drawWaveform(points) {
  const canvas = document.getElementById("recording-waveform");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  const width = canvas.width;
  const height = canvas.height;
  ctx.clearRect(0, 0, width, height);
  ctx.fillStyle = "#f6efe2";
  ctx.fillRect(0, 0, width, height);
  ctx.strokeStyle = "rgba(93,103,99,0.25)";
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(0, height / 2);
  ctx.lineTo(width, height / 2);
  ctx.stroke();
  if (!points.length) {
    ctx.fillStyle = "#5d6763";
    ctx.font = "12px Georgia";
    ctx.fillText("No waveform data yet.", 16, 28);
    return;
  }
  const maxT = points[points.length - 1].t || 1;
  ctx.strokeStyle = "#184d47";
  ctx.lineWidth = 1;
  ctx.beginPath();
  points.forEach((point, idx) => {
    const x = (point.t / maxT) * width;
    const y1 = height * (0.5 - point.max * 0.42);
    const y2 = height * (0.5 - point.min * 0.42);
    if (idx === 0) {
      ctx.moveTo(x, y1);
    }
    ctx.moveTo(x, y1);
    ctx.lineTo(x, y2);
  });
  ctx.stroke();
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
            <div class="list-title">${item.filename}</div>
            <div class="list-sub">${item.source_kind} | ${item.duration_sec.toFixed(2)}s | ${item.source_id}</div>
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
    recordingsNode.querySelectorAll("[data-recording-open]").forEach((node) => {
      node.addEventListener("click", () => {
        selectRecording(node.getAttribute("data-recording-open"));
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
  renderSources();
  renderRecorderSummary();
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
  const previousFirstId = state.recordings.length ? state.recordings[0].recording_id : "";
  state.recordings = payload.items || [];
  const nextFirstId = state.recordings.length ? state.recordings[0].recording_id : "";
  if (!state.selectedRecordingId && state.recordings.length) {
    state.selectedRecordingId = state.recordings[0].recording_id;
  }
  if (nextFirstId && nextFirstId !== previousFirstId) {
    state.selectedRecordingId = nextFirstId;
  }
  if (state.selectedRecordingId && !state.recordings.some((item) => item.recording_id === state.selectedRecordingId)) {
    state.selectedRecordingId = state.recordings.length ? state.recordings[0].recording_id : "";
  }
  renderRecorderSummary();
  await selectRecording(state.selectedRecordingId);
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

async function refreshAnalysisRuns() {
  const payload = await api("/api/v1/analysis/runs");
  state.analysisRuns = payload.items || [];
  renderAnalysisRuns();
}

async function refreshAll() {
  await refreshHealth();
  await refreshDevices();
  await refreshRecordingStatus();
  await refreshRecordings();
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
  const sourceId = document.getElementById("source-select").value;
  const startSec = Number(document.getElementById("event-start").value);
  const endSec = Number(document.getElementById("event-end").value);
  document.getElementById("segment-audio").src = `/api/v1/sources/${sourceId}/audio_segment?start_sec=${startSec}&end_sec=${endSec}`;
  setFlash("Segment preview loaded.");
}

async function onCreateEvent() {
  try {
    const sourceId = document.getElementById("source-select").value;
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
    await api("/api/v1/analysis/runs", {
      method: "POST",
      body: JSON.stringify({
        method: document.getElementById("analysis-method").value.trim(),
        source_ids: sourceId ? [sourceId] : [],
        event_ids: eventId ? [eventId] : [],
        parameters: JSON.parse(document.getElementById("analysis-parameters").value || "{}"),
        notes: document.getElementById("analysis-notes").value.trim(),
      }),
    });
    setFlash("Analysis run saved.");
    await refreshAnalysisRuns();
  } catch (err) {
    setFlash(String(err), true);
  }
}

function bindEvents() {
  document.getElementById("refresh-recorder").addEventListener("click", refreshAll);
  document.getElementById("record-start").addEventListener("click", onStartRecording);
  document.getElementById("record-stop").addEventListener("click", onStopRecording);
  document.getElementById("record-source").addEventListener("change", renderDevices);
  document.getElementById("record-device").addEventListener("change", (event) => {
    const value = event.target.value || "";
    state.selectedDeviceName = value;
    window.localStorage.setItem("v4_selected_device_name", value);
  });
  document.getElementById("import-submit").addEventListener("click", onImport);
  document.getElementById("class-submit").addEventListener("click", onCreateClass);
  document.getElementById("preview-segment").addEventListener("click", onPreviewSegment);
  document.getElementById("event-submit").addEventListener("click", onCreateEvent);
  document.getElementById("analysis-submit").addEventListener("click", onCreateAnalysis);
  document.getElementById("source-select").addEventListener("change", renderSourceMeta);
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
