from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import sqlite3
import sys
import uuid
import wave
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app.recorder_service import RecorderService
from shared.schemas import (
    AnalysisRunCreateInput,
    ClassCreateInput,
    ClassUpdateInput,
    EventCreateInput,
    EventUpdateInput,
    ImportAudioInput,
    RecordStartInput,
    RecordingRenameInput,
)

STATE = ROOT / "state"
DB_PATH = STATE / "catalog" / "v4.sqlite3"
IMPORT_AUDIO_DIR = STATE / "imports" / "audio"
RECORDINGS_DIR = STATE / "recordings"
EVENT_CLIP_DIR = STATE / "events" / "clips"
ANALYSIS_DIR = STATE / "analysis" / "runs"
UI_DIR = ROOT / "ui"
RECORDER_SESSION_PATH = STATE / "recordings" / ".recorder_session.json"

ALLOWED_AUDIO_SUFFIXES = {".wav"}
EVENT_STATUSES = {"draft", "reviewed", "locked"}

app = FastAPI(title="v4-research-tool")
app.mount("/ui-assets", StaticFiles(directory=str(UI_DIR)), name="ui-assets")
RECORDER = RecorderService(RECORDINGS_DIR)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:24]}"


def _connect() -> sqlite3.Connection:
    STATE.mkdir(parents=True, exist_ok=True)
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _init_db() -> None:
    with _connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS audio_sources (
                source_id TEXT PRIMARY KEY,
                source_kind TEXT NOT NULL,
                filename TEXT NOT NULL,
                storage_path TEXT NOT NULL,
                created_at TEXT NOT NULL,
                duration_sec REAL NOT NULL,
                sample_rate INTEGER NOT NULL,
                channels INTEGER NOT NULL,
                format TEXT NOT NULL,
                sha256 TEXT NOT NULL,
                file_size_bytes INTEGER NOT NULL,
                notes TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS imports (
                import_id TEXT PRIMARY KEY,
                source_id TEXT NOT NULL UNIQUE,
                imported_at TEXT NOT NULL,
                origin_type TEXT NOT NULL,
                origin_label TEXT NOT NULL,
                source_original_path TEXT NOT NULL,
                notes TEXT NOT NULL DEFAULT '',
                FOREIGN KEY(source_id) REFERENCES audio_sources(source_id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS class_definitions (
                class_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS recordings (
                recording_id TEXT PRIMARY KEY,
                source_id TEXT NOT NULL UNIQUE,
                started_at TEXT NOT NULL,
                ended_at TEXT NOT NULL,
                source_type TEXT NOT NULL,
                source_label TEXT NOT NULL,
                device_name TEXT NOT NULL DEFAULT '',
                sample_rate INTEGER NOT NULL,
                channels INTEGER NOT NULL,
                duration_sec REAL NOT NULL,
                file_path TEXT NOT NULL,
                notes TEXT NOT NULL DEFAULT '',
                FOREIGN KEY(source_id) REFERENCES audio_sources(source_id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS events (
                event_id TEXT PRIMARY KEY,
                source_id TEXT NOT NULL,
                start_sec REAL NOT NULL,
                end_sec REAL NOT NULL,
                duration_sec REAL NOT NULL,
                class_id TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                tags_json TEXT NOT NULL DEFAULT '[]',
                notes TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'draft',
                clip_artifact_id TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(source_id) REFERENCES audio_sources(source_id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS derived_artifacts (
                artifact_id TEXT PRIMARY KEY,
                artifact_kind TEXT NOT NULL,
                source_id TEXT NOT NULL DEFAULT '',
                event_id TEXT NOT NULL DEFAULT '',
                analysis_id TEXT NOT NULL DEFAULT '',
                storage_path TEXT NOT NULL,
                mime_type TEXT NOT NULL DEFAULT '',
                metadata_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS analysis_runs (
                analysis_id TEXT PRIMARY KEY,
                method TEXT NOT NULL,
                source_ids_json TEXT NOT NULL DEFAULT '[]',
                event_ids_json TEXT NOT NULL DEFAULT '[]',
                parameters_json TEXT NOT NULL DEFAULT '{}',
                notes TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                completed_at TEXT NOT NULL DEFAULT '',
                summary TEXT NOT NULL DEFAULT ''
            );
            """
        )


def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {k: row[k] for k in row.keys()}


def _decode_event_row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    item = _row_to_dict(row)
    if item is None:
        return None
    item["tags"] = json.loads(item.pop("tags_json", "[]") or "[]")
    return item


def _decode_source_row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    item = _row_to_dict(row)
    if item is None:
        return None
    item["storage_path"] = str(_resolve_storage_path(str(item.get("storage_path") or "")))
    return item


def _decode_class_row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    item = _row_to_dict(row)
    if item is None:
        return None
    item["active"] = bool(item.get("active"))
    return item


def _decode_analysis_row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    item = _row_to_dict(row)
    if item is None:
        return None
    item["source_ids"] = json.loads(item.pop("source_ids_json", "[]") or "[]")
    item["event_ids"] = json.loads(item.pop("event_ids_json", "[]") or "[]")
    item["parameters"] = json.loads(item.pop("parameters_json", "{}") or "{}")
    return item


def _decode_recording_row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    item = _row_to_dict(row)
    if item is None:
        return None
    item["file_path"] = str(_resolve_storage_path(str(item.get("file_path") or "")))
    return item


def _read_wav_info(path: Path) -> tuple[float, int, int]:
    with wave.open(str(path), "rb") as src:
        frames = int(src.getnframes())
        sample_rate = int(src.getframerate())
        channels = int(src.getnchannels())
    duration_sec = 0.0 if sample_rate <= 0 else frames / float(sample_rate)
    return duration_sec, sample_rate, channels


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _ensure_audio_file(path: Path) -> None:
    if not path.exists() or not path.is_file():
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": f"audio not found: {path}"})
    if path.suffix.lower() not in ALLOWED_AUDIO_SUFFIXES:
        raise HTTPException(status_code=415, detail={"error": "unsupported_media", "message": f"unsupported audio type: {path.suffix}"})
    try:
        _read_wav_info(path)
    except wave.Error as exc:
        raise HTTPException(status_code=422, detail={"error": "validation_error", "message": f"invalid WAV file: {exc}"}) from exc


def _source_storage_path(source_id: str, filename: str) -> Path:
    safe_name = Path(filename).name
    return IMPORT_AUDIO_DIR / f"{source_id}_{safe_name}"


def _recordings_storage_path(filename: str) -> Path:
    return RECORDINGS_DIR / Path(filename).name


def _safe_filename_stem(value: str) -> str:
    cleaned = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in str(value or ""))
    cleaned = cleaned.strip("._")
    return cleaned or "recording"


def _load_source_or_404(conn: sqlite3.Connection, source_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM audio_sources WHERE source_id = ?", (source_id,)).fetchone()
    item = _decode_source_row(row)
    if item is None:
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": f"source not found: {source_id}"})
    return item


def _load_event_or_404(conn: sqlite3.Connection, event_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM events WHERE event_id = ?", (event_id,)).fetchone()
    item = _decode_event_row(row)
    if item is None:
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": f"event not found: {event_id}"})
    return item


def _clip_wav_segment(path: Path, start_sec: float, end_sec: float) -> io.BytesIO:
    with wave.open(str(path), "rb") as src:
        frame_rate = int(src.getframerate())
        total_frames = int(src.getnframes())
        start_frame = max(0, min(total_frames, int(start_sec * frame_rate)))
        end_frame = max(start_frame + 1, min(total_frames, int(end_sec * frame_rate)))
        src.setpos(start_frame)
        frames = src.readframes(end_frame - start_frame)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as dst:
            dst.setnchannels(src.getnchannels())
            dst.setsampwidth(src.getsampwidth())
            dst.setframerate(frame_rate)
            dst.writeframes(frames)
    buf.seek(0)
    return buf


def _read_waveform_points(path: Path, max_points: int = 1200) -> dict[str, Any]:
    with wave.open(str(path), "rb") as src:
        channels = max(1, int(src.getnchannels()))
        sample_width = int(src.getsampwidth())
        sample_rate = max(1, int(src.getframerate()))
        frame_count = int(src.getnframes())
        raw = src.readframes(frame_count)
    if sample_width == 2:
        import array

        arr = array.array("h")
        arr.frombytes(raw)
        samples = list(arr)
    elif sample_width == 1:
        samples = [int(b) - 128 for b in raw]
    else:
        raise HTTPException(status_code=422, detail={"error": "validation_error", "message": f"unsupported WAV sample width: {sample_width}"})
    if channels > 1:
        mono: list[float] = []
        usable = (len(samples) // channels) * channels
        for i in range(0, usable, channels):
            mono.append(sum(samples[i : i + channels]) / float(channels))
        samples_f = mono
    else:
        samples_f = [float(x) for x in samples]
    if not samples_f:
        return {"duration_sec": 0.0, "sample_rate": sample_rate, "points": []}
    denom = 32768.0 if sample_width == 2 else 128.0
    normalized = [max(-1.0, min(1.0, s / denom)) for s in samples_f]
    step = max(1, len(normalized) // max(1, int(max_points)))
    points = []
    for idx in range(0, len(normalized), step):
        chunk = normalized[idx : idx + step]
        if not chunk:
            continue
        t = idx / float(sample_rate)
        points.append({"t": round(t, 5), "min": min(chunk), "max": max(chunk)})
    duration_sec = len(normalized) / float(sample_rate)
    return {"duration_sec": duration_sec, "sample_rate": sample_rate, "points": points}


def _materialize_event_clip(source_path: Path, event_id: str, start_sec: float, end_sec: float) -> dict[str, Any]:
    EVENT_CLIP_DIR.mkdir(parents=True, exist_ok=True)
    artifact_id = _new_id("art")
    clip_path = EVENT_CLIP_DIR / f"{event_id}.wav"
    segment = _clip_wav_segment(source_path, start_sec, end_sec)
    clip_path.write_bytes(segment.getvalue())
    return {
        "artifact_id": artifact_id,
        "artifact_kind": "event_clip",
        "storage_path": str(clip_path),
        "mime_type": "audio/wav",
        "metadata_json": json.dumps({"event_id": event_id, "start_sec": start_sec, "end_sec": end_sec}, ensure_ascii=True),
        "created_at": _now_iso(),
    }


def _event_response(conn: sqlite3.Connection, event_id: str) -> dict[str, Any]:
    event = _load_event_or_404(conn, event_id)
    source = _load_source_or_404(conn, str(event["source_id"]))
    artifact = None
    clip_artifact_id = str(event.get("clip_artifact_id") or "")
    if clip_artifact_id:
        artifact = _row_to_dict(
            conn.execute("SELECT * FROM derived_artifacts WHERE artifact_id = ?", (clip_artifact_id,)).fetchone()
        )
        if artifact is not None:
            artifact["storage_path"] = str(_resolve_storage_path(str(artifact.get("storage_path") or "")))
    return {"event": event, "source": source, "clip_artifact": artifact}


def _source_by_storage_path(conn: sqlite3.Connection, storage_path: Path) -> dict[str, Any] | None:
    normalized = str(storage_path)
    row = conn.execute("SELECT * FROM audio_sources WHERE storage_path = ?", (normalized,)).fetchone()
    return _decode_source_row(row)


def _save_recorder_session(status: dict[str, Any]) -> None:
    RECORDER_SESSION_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "started_at_utc": str(status.get("started_at_utc") or ""),
        "stopped_at_utc": str(status.get("stopped_at_utc") or ""),
        "file_path": str(status.get("file_path") or ""),
        "source": str(status.get("source") or ""),
        "device": str(status.get("device") or ""),
        "sample_rate": int(status.get("sample_rate") or 0),
        "channels": int(status.get("channels") or 0),
        "duration_sec": float(status.get("duration_sec") or 0.0),
        "label": str(status.get("label") or ""),
        "error": str(status.get("error") or ""),
        "running": bool(status.get("running")),
        "saved_at_utc": _now_iso(),
    }
    RECORDER_SESSION_PATH.write_text(json.dumps(payload, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")


def _load_recorder_session() -> dict[str, Any]:
    if not RECORDER_SESSION_PATH.exists():
        return {}
    try:
        payload = json.loads(RECORDER_SESSION_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def _read_index_html() -> str:
    index_path = UI_DIR / "index.html"
    if not index_path.exists():
        return "<h1>v4 UI missing</h1>"
    return index_path.read_text(encoding="utf-8")


def _resolve_storage_path(raw_path: str) -> Path:
    path = Path(str(raw_path or "")).expanduser()
    if path.exists():
        return path
    if path.is_absolute():
        parts = path.parts
        for marker in ("state", "artifacts", "ui"):
            if marker in parts:
                idx = parts.index(marker)
                candidate = ROOT / Path(*parts[idx:])
                if candidate.exists():
                    return candidate
    return path


def _register_recording_from_status(status: dict[str, Any]) -> dict[str, Any] | None:
    file_path_raw = str(status.get("file_path") or "")
    if not file_path_raw:
        return None
    file_path = _resolve_storage_path(file_path_raw)
    if not file_path.exists() or not file_path.is_file():
        return None
    duration_sec, sample_rate, channels = _read_wav_info(file_path)
    sha256 = _sha256_file(file_path)
    file_size_bytes = file_path.stat().st_size
    session = _load_recorder_session()
    session_file = _resolve_storage_path(str(session.get("file_path") or ""))
    if session and session_file == file_path:
        merged = dict(session)
        merged.update({k: v for k, v in status.items() if v not in ("", None)})
        status = merged
    with _connect() as conn:
        existing_source = _source_by_storage_path(conn, file_path)
        if existing_source is not None:
            existing_row = conn.execute("SELECT * FROM recordings WHERE source_id = ?", (existing_source["source_id"],)).fetchone()
            existing_recording = _decode_recording_row(existing_row)
            if existing_recording is not None:
                started_at = str(status.get("started_at_utc") or existing_recording.get("started_at") or _now_iso())
                ended_at = str(status.get("stopped_at_utc") or existing_recording.get("ended_at") or _now_iso())
                source_label = str(status.get("label") or existing_recording.get("source_label") or "record")
                source_type = "simulated_capture" if str(status.get("source") or "") == "synthetic" else "live_input"
                conn.execute(
                    """
                    UPDATE recordings
                    SET started_at = ?, ended_at = ?, source_type = ?, source_label = ?, device_name = ?, notes = ?
                    WHERE source_id = ?
                    """,
                    (
                        started_at,
                        ended_at,
                        source_type,
                        source_label,
                        str(status.get("device") or existing_recording.get("device_name") or ""),
                        str(status.get("error") or existing_recording.get("notes") or ""),
                        existing_source["source_id"],
                    ),
                )
                conn.execute(
                    "UPDATE audio_sources SET created_at = ?, notes = ? WHERE source_id = ?",
                    (started_at, source_label, existing_source["source_id"]),
                )
                existing_source = _load_source_or_404(conn, str(existing_source["source_id"]))
                existing_recording = _decode_recording_row(
                    conn.execute("SELECT * FROM recordings WHERE source_id = ?", (existing_source["source_id"],)).fetchone()
                )
            return {"recording": existing_recording, "source": existing_source}
        started_at = str(status.get("started_at_utc") or _now_iso())
        ended_at = str(status.get("stopped_at_utc") or _now_iso())
        source_label = str(status.get("label") or "record")
        source_type = "simulated_capture" if str(status.get("source") or "") == "synthetic" else "live_input"
        recording = _insert_recording_rows(
            conn=conn,
            file_path=file_path,
            started_at=started_at,
            ended_at=ended_at,
            source_type=source_type,
            source_label=source_label,
            device_name=str(status.get("device") or ""),
            duration_sec=duration_sec,
            sample_rate=sample_rate,
            channels=channels,
            sha256=sha256,
            file_size_bytes=file_size_bytes,
            notes=str(status.get("error") or ""),
        )
        if recording is None:
            return None
        source = _load_source_or_404(conn, str(recording["source_id"]))
    return {"recording": recording, "source": source}


def _insert_recording_rows(
    conn: sqlite3.Connection,
    file_path: Path,
    started_at: str,
    ended_at: str,
    source_type: str,
    source_label: str,
    device_name: str,
    duration_sec: float,
    sample_rate: int,
    channels: int,
    sha256: str,
    file_size_bytes: int,
    notes: str,
) -> dict[str, Any] | None:
    existing_source = _source_by_storage_path(conn, file_path)
    if existing_source is not None:
        return _decode_recording_row(conn.execute("SELECT * FROM recordings WHERE source_id = ?", (existing_source["source_id"],)).fetchone())
    source_id = _new_id("src")
    recording_id = _new_id("rec")
    conn.execute(
        """
        INSERT INTO audio_sources (
            source_id, source_kind, filename, storage_path, created_at, duration_sec,
            sample_rate, channels, format, sha256, file_size_bytes, notes
        ) VALUES (?, 'recording', ?, ?, ?, ?, ?, ?, 'wav', ?, ?, ?)
        """,
        (
            source_id,
            file_path.name,
            str(file_path),
            started_at,
            duration_sec,
            sample_rate,
            channels,
            sha256,
            file_size_bytes,
            source_label,
        ),
    )
    conn.execute(
        """
        INSERT INTO recordings (
            recording_id, source_id, started_at, ended_at, source_type, source_label, device_name,
            sample_rate, channels, duration_sec, file_path, notes
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            recording_id,
            source_id,
            started_at,
            ended_at,
            source_type,
            source_label,
            device_name,
            sample_rate,
            channels,
            duration_sec,
            str(file_path),
            notes,
        ),
    )
    return _decode_recording_row(conn.execute("SELECT * FROM recordings WHERE recording_id = ?", (recording_id,)).fetchone())


def _sync_recordings_from_filesystem() -> int:
    RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
    added = 0
    session = _load_recorder_session()
    session_file = _resolve_storage_path(str(session.get("file_path") or "")) if session else Path("")
    with _connect() as conn:
        for path in sorted(RECORDINGS_DIR.glob("*.wav"), key=lambda p: p.stat().st_mtime, reverse=True):
            if _source_by_storage_path(conn, path) is not None:
                continue
            duration_sec, sample_rate, channels = _read_wav_info(path)
            sha256 = _sha256_file(path)
            file_size_bytes = path.stat().st_size
            if session and session_file == path:
                ts = str(session.get("started_at_utc") or session.get("saved_at_utc") or _now_iso())
                ended_at = str(session.get("stopped_at_utc") or session.get("saved_at_utc") or ts)
                label = str(session.get("label") or path.stem)
                source_type = "simulated_capture" if str(session.get("source") or "") == "synthetic" else "live_input"
                device_name = str(session.get("device") or "")
                notes = str(session.get("error") or "")
            else:
                ts = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
                ended_at = ts
                label = path.stem
                source_type = "auto_registered"
                device_name = ""
                notes = "Auto-registered from recordings directory"
            recording = _insert_recording_rows(
                conn=conn,
                file_path=path,
                started_at=ts,
                ended_at=ended_at,
                source_type=source_type,
                source_label=label,
                device_name=device_name,
                duration_sec=duration_sec,
                sample_rate=sample_rate,
                channels=channels,
                sha256=sha256,
                file_size_bytes=file_size_bytes,
                notes=notes,
            )
            if recording is not None:
                added += 1
    return added


@app.on_event("startup")
def on_startup() -> None:
    _init_db()
    _sync_recordings_from_filesystem()


@app.get("/api/v1/health")
def health() -> dict[str, Any]:
    return {"ok": True, "service": "v4-research-tool", "time": _now_iso()}


@app.get("/", response_class=HTMLResponse)
@app.get("/recorder", response_class=HTMLResponse)
@app.get("/sound-explorer", response_class=HTMLResponse)
@app.get("/analyse", response_class=HTMLResponse)
def ui_shell() -> HTMLResponse:
    return HTMLResponse(_read_index_html())


@app.get("/api/v1/recordings")
def list_recordings(
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=200),
    search: str = Query(""),
) -> dict[str, Any]:
    _sync_recordings_from_filesystem()
    where: list[str] = []
    params: list[Any] = []
    if search:
        where.append("(source_label LIKE ? OR device_name LIKE ? OR file_path LIKE ?)")
        q = f"%{search}%"
        params.extend([q, q, q])
    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    with _connect() as conn:
        total = int(conn.execute(f"SELECT COUNT(*) FROM recordings {where_sql}", params).fetchone()[0])
        offset = (page - 1) * page_size
        rows = conn.execute(
            f"SELECT * FROM recordings {where_sql} ORDER BY started_at DESC LIMIT ? OFFSET ?",
            [*params, page_size, offset],
        ).fetchall()
    return {"items": [_decode_recording_row(row) for row in rows], "paging": {"page": page, "page_size": page_size, "total": total, "pages": max(1, (total + page_size - 1) // page_size)}}


@app.get("/api/v1/recordings/status")
def recording_status() -> dict[str, Any]:
    return {"recording": RECORDER.status()}


@app.get("/api/v1/recordings/devices")
def recording_devices() -> dict[str, Any]:
    devices = RECORDER.list_input_devices()
    return {"items": devices, "count": len(devices)}


@app.post("/api/v1/recordings/start")
def start_recording(payload: RecordStartInput) -> dict[str, Any]:
    source = str(payload.source or "synthetic").strip().lower()
    device = str(payload.device or "").strip()
    if source not in {"synthetic", "live"}:
        raise HTTPException(status_code=422, detail={"error": "validation_error", "message": f"invalid source: {payload.source}"})
    if source == "live":
        devices = RECORDER.list_input_devices()
        if not devices:
            raise HTTPException(status_code=409, detail={"error": "conflict", "message": "no input devices available"})
        if not device:
            device = str(devices[0].get("name") or "")
        elif not any(device.lower() in str(item.get("name") or "").lower() for item in devices):
            raise HTTPException(status_code=409, detail={"error": "conflict", "message": f"input device not found: {device}"})
    try:
        recording = RECORDER.start(
            duration_sec=payload.duration_sec,
            label=payload.label,
            source=source,
            device=device,
            sample_rate=payload.sample_rate,
            channels=payload.channels,
            freq_hz=payload.freq_hz,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail={"error": "conflict", "message": str(exc)}) from exc
    _save_recorder_session(recording)
    return {"recording": recording}


@app.post("/api/v1/recordings/stop")
def stop_recording() -> dict[str, Any]:
    pre = RECORDER.status()
    post = RECORDER.stop()
    _save_recorder_session(post)
    saved = None
    if pre.get("running") or post.get("file_path"):
        saved = _register_recording_from_status(post)
    return {"recording": post, "saved": saved}


@app.get("/api/v1/recordings/{recording_id}")
def get_recording(recording_id: str) -> dict[str, Any]:
    with _connect() as conn:
        recording = _decode_recording_row(conn.execute("SELECT * FROM recordings WHERE recording_id = ?", (recording_id,)).fetchone())
        if recording is None:
            raise HTTPException(status_code=404, detail={"error": "not_found", "message": f"recording not found: {recording_id}"})
        source = _load_source_or_404(conn, str(recording["source_id"]))
    return {"recording": recording, "source": source}


@app.patch("/api/v1/recordings/{recording_id}")
def rename_recording(recording_id: str, payload: RecordingRenameInput) -> dict[str, Any]:
    requested_name = str(payload.name or "").strip()
    if not requested_name:
        raise HTTPException(status_code=422, detail={"error": "validation_error", "message": "name is required"})
    new_stem = _safe_filename_stem(requested_name)
    with _connect() as conn:
        recording = _decode_recording_row(conn.execute("SELECT * FROM recordings WHERE recording_id = ?", (recording_id,)).fetchone())
        if recording is None:
            raise HTTPException(status_code=404, detail={"error": "not_found", "message": f"recording not found: {recording_id}"})
        source = _load_source_or_404(conn, str(recording["source_id"]))
        old_path = _resolve_storage_path(str(recording["file_path"]))
        if not old_path.exists():
            raise HTTPException(status_code=404, detail={"error": "not_found", "message": "recording file missing from storage"})
        new_filename = f"{new_stem}{old_path.suffix.lower() or '.wav'}"
        new_path = old_path.with_name(new_filename)
        if new_path != old_path and new_path.exists():
            raise HTTPException(status_code=409, detail={"error": "conflict", "message": f"target file already exists: {new_filename}"})
        if new_path != old_path:
            old_path.rename(new_path)
        conn.execute(
            "UPDATE recordings SET source_label = ?, file_path = ? WHERE recording_id = ?",
            (requested_name, str(new_path), recording_id),
        )
        conn.execute(
            "UPDATE audio_sources SET filename = ?, storage_path = ?, notes = ? WHERE source_id = ?",
            (new_filename, str(new_path), requested_name, source["source_id"]),
        )
        updated_recording = _decode_recording_row(conn.execute("SELECT * FROM recordings WHERE recording_id = ?", (recording_id,)).fetchone())
        updated_source = _load_source_or_404(conn, str(source["source_id"]))
    return {"recording": updated_recording, "source": updated_source}


@app.delete("/api/v1/recordings/{recording_id}")
def delete_recording(recording_id: str) -> dict[str, Any]:
    with _connect() as conn:
        recording = _decode_recording_row(conn.execute("SELECT * FROM recordings WHERE recording_id = ?", (recording_id,)).fetchone())
        if recording is None:
            raise HTTPException(status_code=404, detail={"error": "not_found", "message": f"recording not found: {recording_id}"})
        source_id = str(recording["source_id"])
        event_count = int(conn.execute("SELECT COUNT(*) FROM events WHERE source_id = ?", (source_id,)).fetchone()[0])
        if event_count > 0:
            raise HTTPException(
                status_code=409,
                detail={"error": "conflict", "message": f"recording is referenced by {event_count} saved event(s); delete those first"},
            )
        file_path = _resolve_storage_path(str(recording["file_path"]))
        conn.execute("DELETE FROM recordings WHERE recording_id = ?", (recording_id,))
        conn.execute("DELETE FROM audio_sources WHERE source_id = ?", (source_id,))
    if file_path.exists():
        file_path.unlink()
    return {"ok": True, "deleted": recording_id}


@app.get("/api/v1/recordings/{recording_id}/audio")
def get_recording_audio(recording_id: str):
    with _connect() as conn:
        recording = _decode_recording_row(conn.execute("SELECT * FROM recordings WHERE recording_id = ?", (recording_id,)).fetchone())
    if recording is None:
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": f"recording not found: {recording_id}"})
    path = _resolve_storage_path(str(recording["file_path"]))
    if not path.exists():
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": "recording file missing from storage"})
    return FileResponse(path=str(path), filename=path.name, media_type="audio/wav")


@app.get("/api/v1/recordings/{recording_id}/waveform")
def get_recording_waveform(recording_id: str, max_points: int = Query(1200, ge=100, le=4000)) -> dict[str, Any]:
    with _connect() as conn:
        recording = _decode_recording_row(conn.execute("SELECT * FROM recordings WHERE recording_id = ?", (recording_id,)).fetchone())
    if recording is None:
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": f"recording not found: {recording_id}"})
    path = _resolve_storage_path(str(recording["file_path"]))
    if not path.exists():
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": "recording file missing from storage"})
    payload = _read_waveform_points(path, max_points=max_points)
    payload["recording_id"] = recording_id
    payload["file_path"] = str(path)
    return payload


@app.post("/api/v1/imports")
def create_import(payload: ImportAudioInput) -> dict[str, Any]:
    src_path = Path(payload.path).expanduser()
    _ensure_audio_file(src_path)
    source_id = _new_id("src")
    import_id = _new_id("imp")
    created_at = _now_iso()
    target_path = _source_storage_path(source_id, src_path.name)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_path, target_path)
    duration_sec, sample_rate, channels = _read_wav_info(target_path)
    sha256 = _sha256_file(target_path)
    file_size_bytes = target_path.stat().st_size

    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO audio_sources (
                source_id, source_kind, filename, storage_path, created_at, duration_sec,
                sample_rate, channels, format, sha256, file_size_bytes, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                source_id,
                "imported",
                target_path.name,
                str(target_path),
                created_at,
                duration_sec,
                sample_rate,
                channels,
                target_path.suffix.lower().lstrip("."),
                sha256,
                file_size_bytes,
                payload.notes,
            ),
        )
        conn.execute(
            """
            INSERT INTO imports (
                import_id, source_id, imported_at, origin_type, origin_label, source_original_path, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                import_id,
                source_id,
                created_at,
                payload.origin_type,
                payload.origin_label,
                str(src_path),
                payload.notes,
            ),
        )
        source = _load_source_or_404(conn, source_id)
        imp = _row_to_dict(conn.execute("SELECT * FROM imports WHERE import_id = ?", (import_id,)).fetchone())
    return {"import": imp, "source": source}


@app.get("/api/v1/imports")
def list_imports(
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=200),
    origin_type: str = Query(""),
    search: str = Query(""),
) -> dict[str, Any]:
    where: list[str] = []
    params: list[Any] = []
    if origin_type:
        where.append("i.origin_type = ?")
        params.append(origin_type)
    if search:
        where.append("(s.filename LIKE ? OR i.origin_label LIKE ? OR i.notes LIKE ?)")
        q = f"%{search}%"
        params.extend([q, q, q])
    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    with _connect() as conn:
        total = int(conn.execute(f"SELECT COUNT(*) FROM imports i JOIN audio_sources s ON s.source_id = i.source_id {where_sql}", params).fetchone()[0])
        offset = (page - 1) * page_size
        rows = conn.execute(
            f"""
            SELECT i.*, s.filename, s.storage_path, s.duration_sec, s.sample_rate, s.channels
            FROM imports i
            JOIN audio_sources s ON s.source_id = i.source_id
            {where_sql}
            ORDER BY i.imported_at DESC
            LIMIT ? OFFSET ?
            """,
            [*params, page_size, offset],
        ).fetchall()
    return {"items": [_row_to_dict(row) for row in rows], "paging": {"page": page, "page_size": page_size, "total": total, "pages": max(1, (total + page_size - 1) // page_size)}}


@app.get("/api/v1/imports/{import_id}")
def get_import(import_id: str) -> dict[str, Any]:
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT i.*, s.filename, s.storage_path, s.duration_sec, s.sample_rate, s.channels
            FROM imports i
            JOIN audio_sources s ON s.source_id = i.source_id
            WHERE i.import_id = ?
            """,
            (import_id,),
        ).fetchone()
    item = _row_to_dict(row)
    if item is None:
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": f"import not found: {import_id}"})
    return item


@app.get("/api/v1/sources")
def list_sources(
    source_kind: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=200),
    search: str = Query(""),
) -> dict[str, Any]:
    where: list[str] = []
    params: list[Any] = []
    if source_kind:
        where.append("source_kind = ?")
        params.append(source_kind)
    if search:
        where.append("(filename LIKE ? OR notes LIKE ?)")
        q = f"%{search}%"
        params.extend([q, q])
    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    with _connect() as conn:
        total = int(conn.execute(f"SELECT COUNT(*) FROM audio_sources {where_sql}", params).fetchone()[0])
        offset = (page - 1) * page_size
        rows = conn.execute(
            f"""
            SELECT * FROM audio_sources
            {where_sql}
            ORDER BY created_at DESC
            LIMIT ? OFFSET ?
            """,
            [*params, page_size, offset],
        ).fetchall()
    return {"items": [_decode_source_row(row) for row in rows], "paging": {"page": page, "page_size": page_size, "total": total, "pages": max(1, (total + page_size - 1) // page_size)}}


@app.get("/api/v1/sources/{source_id}")
def get_source(source_id: str) -> dict[str, Any]:
    with _connect() as conn:
        return _load_source_or_404(conn, source_id)


@app.get("/api/v1/sources/{source_id}/audio")
def get_source_audio(source_id: str):
    with _connect() as conn:
        source = _load_source_or_404(conn, source_id)
    path = _resolve_storage_path(str(source["storage_path"]))
    if not path.exists():
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": "audio file missing from storage"})
    return FileResponse(path=str(path), filename=path.name, media_type="audio/wav")


@app.get("/api/v1/sources/{source_id}/audio_segment")
def get_source_audio_segment(source_id: str, start_sec: float = Query(...), end_sec: float = Query(...)):
    if end_sec <= start_sec:
        raise HTTPException(status_code=422, detail={"error": "validation_error", "message": "end_sec must be greater than start_sec"})
    with _connect() as conn:
        source = _load_source_or_404(conn, source_id)
    path = _resolve_storage_path(str(source["storage_path"]))
    if not path.exists():
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": "audio file missing from storage"})
    try:
        segment = _clip_wav_segment(path, start_sec, end_sec)
    except wave.Error as exc:
        raise HTTPException(status_code=422, detail={"error": "validation_error", "message": f"invalid WAV file: {exc}"}) from exc
    filename = f"{source_id}_{start_sec:.2f}_{end_sec:.2f}.wav"
    return StreamingResponse(segment, media_type="audio/wav", headers={"Content-Disposition": f'inline; filename="{filename}"'})


@app.get("/api/v1/classes")
def list_classes() -> dict[str, Any]:
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM class_definitions ORDER BY class_id ASC").fetchall()
    return {"items": [_decode_class_row(row) for row in rows]}


@app.post("/api/v1/classes")
def create_class(payload: ClassCreateInput) -> dict[str, Any]:
    created_at = _now_iso()
    with _connect() as conn:
        existing = conn.execute("SELECT class_id FROM class_definitions WHERE class_id = ?", (payload.class_id,)).fetchone()
        if existing is not None:
            raise HTTPException(status_code=409, detail={"error": "conflict", "message": f"class already exists: {payload.class_id}"})
        conn.execute(
            "INSERT INTO class_definitions (class_id, name, description, created_at, active) VALUES (?, ?, ?, ?, 1)",
            (payload.class_id, payload.name, payload.description, created_at),
        )
        row = conn.execute("SELECT * FROM class_definitions WHERE class_id = ?", (payload.class_id,)).fetchone()
    return _decode_class_row(row)


@app.patch("/api/v1/classes/{class_id}")
def update_class(class_id: str, payload: ClassUpdateInput) -> dict[str, Any]:
    updates: list[str] = []
    params: list[Any] = []
    if payload.name is not None:
        updates.append("name = ?")
        params.append(payload.name)
    if payload.description is not None:
        updates.append("description = ?")
        params.append(payload.description)
    if payload.active is not None:
        updates.append("active = ?")
        params.append(1 if payload.active else 0)
    if not updates:
        raise HTTPException(status_code=422, detail={"error": "validation_error", "message": "no fields to update"})
    with _connect() as conn:
        existing = conn.execute("SELECT class_id FROM class_definitions WHERE class_id = ?", (class_id,)).fetchone()
        if existing is None:
            raise HTTPException(status_code=404, detail={"error": "not_found", "message": f"class not found: {class_id}"})
        conn.execute(f"UPDATE class_definitions SET {', '.join(updates)} WHERE class_id = ?", [*params, class_id])
        row = conn.execute("SELECT * FROM class_definitions WHERE class_id = ?", (class_id,)).fetchone()
    return _decode_class_row(row)


@app.post("/api/v1/events")
def create_event(payload: EventCreateInput) -> dict[str, Any]:
    if payload.end_sec <= payload.start_sec:
        raise HTTPException(status_code=422, detail={"error": "validation_error", "message": "end_sec must be greater than start_sec"})
    if payload.status not in EVENT_STATUSES:
        raise HTTPException(status_code=422, detail={"error": "validation_error", "message": f"invalid status: {payload.status}"})
    if payload.status != "draft" and not payload.description.strip():
        raise HTTPException(status_code=422, detail={"error": "validation_error", "message": "description is required unless status=draft"})
    created_at = _now_iso()
    event_id = _new_id("evt")
    duration_sec = float(payload.end_sec - payload.start_sec)
    with _connect() as conn:
        source = _load_source_or_404(conn, payload.source_id)
        source_path = _resolve_storage_path(str(source["storage_path"]))
        if not source_path.exists():
            raise HTTPException(status_code=404, detail={"error": "not_found", "message": "audio file missing from storage"})
        clip = _materialize_event_clip(source_path, event_id, payload.start_sec, payload.end_sec)
        conn.execute(
            """
            INSERT INTO derived_artifacts (
                artifact_id, artifact_kind, source_id, event_id, analysis_id, storage_path, mime_type, metadata_json, created_at
            ) VALUES (?, ?, ?, ?, '', ?, ?, ?, ?)
            """,
            (
                clip["artifact_id"],
                clip["artifact_kind"],
                payload.source_id,
                event_id,
                clip["storage_path"],
                clip["mime_type"],
                clip["metadata_json"],
                clip["created_at"],
            ),
        )
        conn.execute(
            """
            INSERT INTO events (
                event_id, source_id, start_sec, end_sec, duration_sec, class_id, description,
                tags_json, notes, status, clip_artifact_id, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_id,
                payload.source_id,
                payload.start_sec,
                payload.end_sec,
                duration_sec,
                payload.class_id,
                payload.description,
                json.dumps(payload.tags, ensure_ascii=True),
                payload.notes,
                payload.status,
                clip["artifact_id"],
                created_at,
                created_at,
            ),
        )
        return _event_response(conn, event_id)


@app.get("/api/v1/events")
def list_events(
    source_id: str = Query(""),
    class_id: str = Query(""),
    status: str = Query(""),
    search: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=200),
) -> dict[str, Any]:
    where: list[str] = []
    params: list[Any] = []
    if source_id:
        where.append("e.source_id = ?")
        params.append(source_id)
    if class_id:
        where.append("e.class_id = ?")
        params.append(class_id)
    if status:
        where.append("e.status = ?")
        params.append(status)
    if search:
        where.append("(e.description LIKE ? OR e.notes LIKE ?)")
        q = f"%{search}%"
        params.extend([q, q])
    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    with _connect() as conn:
        total = int(conn.execute(f"SELECT COUNT(*) FROM events e {where_sql}", params).fetchone()[0])
        offset = (page - 1) * page_size
        rows = conn.execute(
            f"""
            SELECT e.*
            FROM events e
            {where_sql}
            ORDER BY e.created_at DESC
            LIMIT ? OFFSET ?
            """,
            [*params, page_size, offset],
        ).fetchall()
    return {"items": [_decode_event_row(row) for row in rows], "paging": {"page": page, "page_size": page_size, "total": total, "pages": max(1, (total + page_size - 1) // page_size)}}


@app.get("/api/v1/events/{event_id}")
def get_event(event_id: str) -> dict[str, Any]:
    with _connect() as conn:
        return _event_response(conn, event_id)


@app.patch("/api/v1/events/{event_id}")
def update_event(event_id: str, payload: EventUpdateInput) -> dict[str, Any]:
    updates: list[str] = []
    params: list[Any] = []
    if payload.class_id is not None:
        updates.append("class_id = ?")
        params.append(payload.class_id)
    if payload.description is not None:
        updates.append("description = ?")
        params.append(payload.description)
    if payload.tags is not None:
        updates.append("tags_json = ?")
        params.append(json.dumps(payload.tags, ensure_ascii=True))
    if payload.notes is not None:
        updates.append("notes = ?")
        params.append(payload.notes)
    if payload.status is not None:
        if payload.status not in EVENT_STATUSES:
            raise HTTPException(status_code=422, detail={"error": "validation_error", "message": f"invalid status: {payload.status}"})
        updates.append("status = ?")
        params.append(payload.status)
    if not updates:
        raise HTTPException(status_code=422, detail={"error": "validation_error", "message": "no fields to update"})
    with _connect() as conn:
        event = _load_event_or_404(conn, event_id)
        next_status = payload.status if payload.status is not None else str(event["status"])
        next_description = payload.description if payload.description is not None else str(event["description"])
        if next_status != "draft" and not str(next_description).strip():
            raise HTTPException(status_code=422, detail={"error": "validation_error", "message": "description is required unless status=draft"})
        updates.append("updated_at = ?")
        params.append(_now_iso())
        conn.execute(f"UPDATE events SET {', '.join(updates)} WHERE event_id = ?", [*params, event_id])
        return _event_response(conn, event_id)


@app.delete("/api/v1/events/{event_id}")
def delete_event(event_id: str) -> dict[str, Any]:
    with _connect() as conn:
        event = _load_event_or_404(conn, event_id)
        clip_artifact_id = str(event.get("clip_artifact_id") or "")
        if clip_artifact_id:
            art = conn.execute("SELECT * FROM derived_artifacts WHERE artifact_id = ?", (clip_artifact_id,)).fetchone()
            art_row = _row_to_dict(art)
            if art_row is not None:
                path = Path(str(art_row["storage_path"]))
                if path.exists():
                    path.unlink()
                conn.execute("DELETE FROM derived_artifacts WHERE artifact_id = ?", (clip_artifact_id,))
        conn.execute("DELETE FROM events WHERE event_id = ?", (event_id,))
    return {"ok": True, "deleted": event_id}


@app.get("/api/v1/events/{event_id}/audio_segment")
def get_event_audio_segment(event_id: str):
    with _connect() as conn:
        event = _load_event_or_404(conn, event_id)
        source = _load_source_or_404(conn, str(event["source_id"]))
    path = _resolve_storage_path(str(source["storage_path"]))
    if not path.exists():
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": "audio file missing from storage"})
    segment = _clip_wav_segment(path, float(event["start_sec"]), float(event["end_sec"]))
    filename = f"{event_id}.wav"
    return StreamingResponse(segment, media_type="audio/wav", headers={"Content-Disposition": f'inline; filename="{filename}"'})


@app.get("/api/v1/events/{event_id}/clip")
def get_event_clip(event_id: str):
    with _connect() as conn:
        event = _load_event_or_404(conn, event_id)
        clip_artifact_id = str(event.get("clip_artifact_id") or "")
        if not clip_artifact_id:
            raise HTTPException(status_code=404, detail={"error": "not_found", "message": "event has no clip artifact"})
        art = _row_to_dict(conn.execute("SELECT * FROM derived_artifacts WHERE artifact_id = ?", (clip_artifact_id,)).fetchone())
    if art is None:
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": "clip artifact not found"})
    path = _resolve_storage_path(str(art["storage_path"]))
    if not path.exists():
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": "clip file missing from storage"})
    return FileResponse(path=str(path), filename=path.name, media_type="audio/wav")


@app.get("/api/v1/analysis/runs")
def list_analysis_runs(
    method: str = Query(""),
    status: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=200),
) -> dict[str, Any]:
    where: list[str] = []
    params: list[Any] = []
    if method:
        where.append("method = ?")
        params.append(method)
    if status:
        where.append("status = ?")
        params.append(status)
    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    with _connect() as conn:
        total = int(conn.execute(f"SELECT COUNT(*) FROM analysis_runs {where_sql}", params).fetchone()[0])
        offset = (page - 1) * page_size
        rows = conn.execute(
            f"SELECT * FROM analysis_runs {where_sql} ORDER BY created_at DESC LIMIT ? OFFSET ?",
            [*params, page_size, offset],
        ).fetchall()
    return {"items": [_decode_analysis_row(row) for row in rows], "paging": {"page": page, "page_size": page_size, "total": total, "pages": max(1, (total + page_size - 1) // page_size)}}


@app.post("/api/v1/analysis/runs")
def create_analysis_run(payload: AnalysisRunCreateInput) -> dict[str, Any]:
    if not payload.method.strip():
        raise HTTPException(status_code=422, detail={"error": "validation_error", "message": "method is required"})
    analysis_id = _new_id("ana")
    created_at = _now_iso()
    ANALYSIS_DIR.mkdir(parents=True, exist_ok=True)
    output_dir = ANALYSIS_DIR / analysis_id
    output_dir.mkdir(parents=True, exist_ok=True)
    summary = {"analysis_id": analysis_id, "method": payload.method, "created_at": created_at}
    (output_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO analysis_runs (
                analysis_id, method, source_ids_json, event_ids_json, parameters_json, notes, status, created_at, completed_at, summary
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                analysis_id,
                payload.method,
                json.dumps(payload.source_ids, ensure_ascii=True),
                json.dumps(payload.event_ids, ensure_ascii=True),
                json.dumps(payload.parameters, ensure_ascii=True),
                payload.notes,
                "completed",
                created_at,
                created_at,
                json.dumps(summary, ensure_ascii=True),
            ),
        )
        row = conn.execute("SELECT * FROM analysis_runs WHERE analysis_id = ?", (analysis_id,)).fetchone()
    return _decode_analysis_row(row)


@app.get("/api/v1/analysis/runs/{analysis_id}")
def get_analysis_run(analysis_id: str) -> dict[str, Any]:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM analysis_runs WHERE analysis_id = ?", (analysis_id,)).fetchone()
    item = _decode_analysis_row(row)
    if item is None:
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": f"analysis run not found: {analysis_id}"})
    return item


def main() -> None:
    import uvicorn

    host = os.getenv("V4_HOST", "127.0.0.1")
    port = int(os.getenv("V4_PORT", "7060"))
    uvicorn.run(app, host=host, port=port, log_level="info", access_log=False)


if __name__ == "__main__":
    main()
