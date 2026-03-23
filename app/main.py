from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import sqlite3
import sys
import threading
import time
import uuid
import wave
from datetime import datetime, timezone
from datetime import timedelta
from pathlib import Path
from typing import Any

import numpy as np
from scipy import signal
from scipy.io import wavfile as scipy_wavfile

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
    ScheduleCreateInput,
)

UI_DIR = ROOT / "ui"
CONFIG_DIR = ROOT / "config"
CONTRACT_VERSIONS_PATH = CONFIG_DIR / "versions.json"
DATA_ROOT = Path(os.getenv("V4_DATA_ROOT", "/Volumes/DataRmn/sound/v4")).expanduser()
STATE = DATA_ROOT / "state"
DB_PATH = STATE / "catalog" / "v4.sqlite3"
IMPORT_AUDIO_DIR = STATE / "imports" / "audio"
RECORDINGS_DIR = STATE / "recordings"
EVENT_CLIP_DIR = STATE / "events" / "clips"
ANALYSIS_DIR = STATE / "analysis" / "runs"
RECORDER_SESSION_PATH = STATE / "recordings" / ".recorder_session.json"
SCHEDULE_FILE = STATE / "recordings" / "schedules.json"

ALLOWED_AUDIO_SUFFIXES = {".wav"}
EVENT_STATUSES = {"draft", "reviewed", "locked"}
CONTRACT_VERSION_KEYS = (
    "feature_schema_version",
    "extractor_hash",
    "taxonomy_version",
    "model_version",
)
DEFAULT_CONTRACT_VERSIONS = {
    "feature_schema_version": "v1",
    "extractor_hash": "pending",
    "taxonomy_version": "v1",
    "model_version": "v0",
}

app = FastAPI(title="v4-research-tool")
app.mount("/ui-assets", StaticFiles(directory=str(UI_DIR)), name="ui-assets")
RECORDER = RecorderService(RECORDINGS_DIR)
_SCHEDULE_LOCK = threading.Lock()
_SCHEDULE_THREAD_STARTED = False


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:24]}"


def _normalize_contract_versions(raw: Any) -> dict[str, str]:
    versions = dict(DEFAULT_CONTRACT_VERSIONS)
    if not isinstance(raw, dict):
        return versions
    for key in CONTRACT_VERSION_KEYS:
        value = raw.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            versions[key] = text
    return versions


def _load_contract_versions() -> dict[str, str]:
    if not CONTRACT_VERSIONS_PATH.exists():
        return dict(DEFAULT_CONTRACT_VERSIONS)
    try:
        raw = json.loads(CONTRACT_VERSIONS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return dict(DEFAULT_CONTRACT_VERSIONS)
    return _normalize_contract_versions(raw)


def _ensure_contract_versions_file() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    current = _load_contract_versions()
    CONTRACT_VERSIONS_PATH.write_text(json.dumps(current, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")


def _validate_analysis_contract_versions(payload: AnalysisRunCreateInput) -> dict[str, str]:
    active = _load_contract_versions()
    requested: dict[str, str] = {}
    mismatch: dict[str, dict[str, str]] = {}
    for key in CONTRACT_VERSION_KEYS:
        raw = str(getattr(payload, key, "") or "").strip()
        value = raw if raw else active[key]
        requested[key] = value
        if value != active[key]:
            mismatch[key] = {"expected": active[key], "got": value}
    if mismatch:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "incompatible_contract",
                "message": "analysis run contract versions are incompatible with active versions",
                "details": mismatch,
            },
        )
    return requested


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


def _recording_quality_score(recording: dict[str, Any] | None, source: dict[str, Any] | None) -> tuple[int, int, int, int]:
    recording = recording or {}
    source = source or {}
    source_type = str(recording.get("source_type") or "")
    source_label = str(recording.get("source_label") or "").strip()
    filename_stem = Path(str(recording.get("file_path") or source.get("filename") or "")).stem
    note_label = str(source.get("notes") or "").strip()
    label_score = 1 if source_label and source_label != filename_stem else 0
    note_score = 1 if note_label and note_label != filename_stem else 0
    type_score = 0 if source_type == "auto_registered" else 1
    device_score = 1 if str(recording.get("device_name") or "").strip() else 0
    return (label_score, note_score, type_score, device_score)


def _pick_canonical_source_id(conn: sqlite3.Connection, source_ids: list[str]) -> str:
    ranked: list[tuple[tuple[int, int, int, int], str, str]] = []
    for source_id in source_ids:
        source = _decode_source_row(conn.execute("SELECT * FROM audio_sources WHERE source_id = ?", (source_id,)).fetchone())
        recording = _decode_recording_row(conn.execute("SELECT * FROM recordings WHERE source_id = ?", (source_id,)).fetchone())
        created_at = str((recording or {}).get("started_at") or (source or {}).get("created_at") or "")
        ranked.append((_recording_quality_score(recording, source), created_at, source_id))
    ranked.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    return ranked[0][2]


def _dedupe_recording_rows(conn: sqlite3.Connection) -> int:
    changed = 0
    duplicate_paths = [
        str(row[0])
        for row in conn.execute(
            "SELECT file_path FROM recordings GROUP BY file_path HAVING COUNT(*) > 1 ORDER BY file_path"
        ).fetchall()
    ]
    for file_path in duplicate_paths:
        rows = conn.execute(
            "SELECT source_id FROM recordings WHERE file_path = ? ORDER BY started_at DESC, recording_id DESC",
            (file_path,),
        ).fetchall()
        source_ids = [str(row[0]) for row in rows]
        if len(source_ids) < 2:
            continue
        canonical_source_id = _pick_canonical_source_id(conn, source_ids)
        duplicate_source_ids = [source_id for source_id in source_ids if source_id != canonical_source_id]
        canonical_recording = _decode_recording_row(
            conn.execute("SELECT * FROM recordings WHERE source_id = ?", (canonical_source_id,)).fetchone()
        )
        canonical_source = _decode_source_row(
            conn.execute("SELECT * FROM audio_sources WHERE source_id = ?", (canonical_source_id,)).fetchone()
        )
        for source_id in duplicate_source_ids:
            duplicate_recording = _decode_recording_row(
                conn.execute("SELECT * FROM recordings WHERE source_id = ?", (source_id,)).fetchone()
            )
            duplicate_source = _decode_source_row(
                conn.execute("SELECT * FROM audio_sources WHERE source_id = ?", (source_id,)).fetchone()
            )
            if canonical_recording and duplicate_recording:
                if str(canonical_recording.get("source_type") or "") == "auto_registered" and str(
                    duplicate_recording.get("source_type") or ""
                ) != "auto_registered":
                    conn.execute(
                        """
                        UPDATE recordings
                        SET started_at = ?, ended_at = ?, source_type = ?, source_label = ?, device_name = ?, sample_rate = ?,
                            channels = ?, duration_sec = ?, notes = ?
                        WHERE source_id = ?
                        """,
                        (
                            duplicate_recording["started_at"],
                            duplicate_recording["ended_at"],
                            duplicate_recording["source_type"],
                            duplicate_recording["source_label"],
                            duplicate_recording["device_name"],
                            duplicate_recording["sample_rate"],
                            duplicate_recording["channels"],
                            duplicate_recording["duration_sec"],
                            duplicate_recording["notes"],
                            canonical_source_id,
                        ),
                    )
                    canonical_recording = _decode_recording_row(
                        conn.execute("SELECT * FROM recordings WHERE source_id = ?", (canonical_source_id,)).fetchone()
                    )
                elif canonical_recording.get("source_label") == Path(str(canonical_recording.get("file_path") or "")).stem:
                    better_label = str(duplicate_recording.get("source_label") or "").strip()
                    if better_label and better_label != Path(str(duplicate_recording.get("file_path") or "")).stem:
                        conn.execute(
                            "UPDATE recordings SET source_label = ?, device_name = COALESCE(NULLIF(device_name, ''), ?) WHERE source_id = ?",
                            (better_label, str(duplicate_recording.get("device_name") or ""), canonical_source_id),
                        )
                        canonical_recording = _decode_recording_row(
                            conn.execute("SELECT * FROM recordings WHERE source_id = ?", (canonical_source_id,)).fetchone()
                        )
            if canonical_source and duplicate_source:
                canonical_note = str(canonical_source.get("notes") or "").strip()
                duplicate_note = str(duplicate_source.get("notes") or "").strip()
                canonical_filename = str(canonical_source.get("filename") or "")
                duplicate_filename = str(duplicate_source.get("filename") or "")
                if (not canonical_note or canonical_note == Path(canonical_filename).stem) and duplicate_note and duplicate_note != Path(duplicate_filename).stem:
                    conn.execute(
                        "UPDATE audio_sources SET notes = ?, filename = ?, created_at = ? WHERE source_id = ?",
                        (
                            duplicate_note,
                            duplicate_filename or canonical_filename,
                            str((duplicate_source.get("created_at") or canonical_source.get("created_at") or "")),
                            canonical_source_id,
                        ),
                    )
                    canonical_source = _decode_source_row(
                        conn.execute("SELECT * FROM audio_sources WHERE source_id = ?", (canonical_source_id,)).fetchone()
                    )
            conn.execute("UPDATE events SET source_id = ? WHERE source_id = ?", (canonical_source_id, source_id))
            conn.execute("UPDATE imports SET source_id = ? WHERE source_id = ?", (canonical_source_id, source_id))
            conn.execute("UPDATE derived_artifacts SET source_id = ? WHERE source_id = ?", (canonical_source_id, source_id))
            conn.execute("DELETE FROM recordings WHERE source_id = ?", (source_id,))
            conn.execute("DELETE FROM audio_sources WHERE source_id = ?", (source_id,))
            changed += 1
    return changed


def _ensure_db_constraints(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_audio_sources_storage_path ON audio_sources(storage_path)")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_recordings_file_path ON recordings(file_path)")


def _dedupe_and_harden_catalog() -> int:
    with _connect() as conn:
        changed = _dedupe_recording_rows(conn)
        _ensure_db_constraints(conn)
    return changed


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
    sample_rate, data = scipy_wavfile.read(str(path))
    frames = int(data.shape[0]) if getattr(data, "ndim", 1) >= 1 else 0
    channels = int(data.shape[1]) if getattr(data, "ndim", 1) > 1 else 1
    sample_rate = int(sample_rate)
    duration_sec = 0.0 if sample_rate <= 0 else frames / float(sample_rate)
    return duration_sec, sample_rate, channels


def _read_wav_mono(path: Path) -> tuple[np.ndarray, int]:
    try:
        sample_rate, data = scipy_wavfile.read(str(path))
    except Exception as exc:
        raise HTTPException(status_code=422, detail={"error": "validation_error", "message": f"unsupported WAV format: {exc}"}) from exc

    sample_rate = int(sample_rate)
    samples = np.asarray(data)
    if samples.ndim > 1:
        samples = samples.astype(np.float32, copy=False).mean(axis=1)

    if samples.dtype == np.uint8:
        out = (samples.astype(np.float32) - 128.0) / 128.0
    elif samples.dtype == np.int16:
        out = samples.astype(np.float32) / 32768.0
    elif samples.dtype == np.int32:
        out = samples.astype(np.float32) / 2147483648.0
    elif np.issubdtype(samples.dtype, np.floating):
        out = samples.astype(np.float32, copy=False)
        peak = float(np.max(np.abs(out))) if out.size > 0 else 0.0
        if peak > 1.0:
            out = out / peak
    else:
        raise HTTPException(
            status_code=422,
            detail={"error": "validation_error", "message": f"unsupported WAV dtype: {samples.dtype}"},
        )

    out = np.clip(out, -1.0, 1.0)
    return out.astype(np.float32, copy=False), sample_rate


def _estimate_noise_profile_from_samples(samples: np.ndarray, sample_rate: int, n_fft: int) -> np.ndarray:
    if samples.size <= 0:
        return np.zeros((n_fft // 2) + 1, dtype=np.float32)
    usable = samples.astype(np.float32, copy=False)
    if usable.size < n_fft:
        usable = np.pad(usable, (0, n_fft - usable.size))
    freqs, times, spec = signal.spectrogram(
        usable,
        fs=sample_rate,
        window="hann",
        nperseg=n_fft,
        noverlap=max(0, n_fft // 2),
        detrend=False,
        scaling="spectrum",
        mode="magnitude",
    )
    if spec.size == 0:
        return np.zeros(freqs.shape, dtype=np.float32)
    return np.median(spec.astype(np.float32, copy=False), axis=1)


def _estimate_noise_profile_from_path(path: Path, n_fft: int) -> tuple[np.ndarray, int]:
    samples, sample_rate = _read_wav_mono(path)
    profile = _estimate_noise_profile_from_samples(samples, sample_rate, n_fft)
    return profile, sample_rate


def _apply_noise_reduction(samples: np.ndarray, sample_rate: int, noise_profile: np.ndarray, n_fft: int, hop_length: int) -> np.ndarray:
    if samples.size == 0:
        return samples.astype(np.float32, copy=False)
    freqs, times, stft = signal.stft(
        samples.astype(np.float32, copy=False),
        fs=sample_rate,
        window="hann",
        nperseg=n_fft,
        noverlap=max(0, n_fft - hop_length),
        boundary=None,
        padded=False,
    )
    if stft.size == 0:
        return samples.astype(np.float32, copy=False)
    mag = np.abs(stft)
    phase = np.angle(stft)
    profile = noise_profile.astype(np.float32, copy=False)
    if profile.shape[0] != mag.shape[0]:
        if profile.shape[0] < mag.shape[0]:
            profile = np.pad(profile, (0, mag.shape[0] - profile.shape[0]))
        else:
            profile = profile[: mag.shape[0]]
    cleaned_mag = np.maximum(mag - profile[:, None], 0.0)
    cleaned = cleaned_mag * np.exp(1j * phase)
    _, restored = signal.istft(
        cleaned,
        fs=sample_rate,
        window="hann",
        nperseg=n_fft,
        noverlap=max(0, n_fft - hop_length),
        input_onesided=True,
        boundary=None,
    )
    if restored.size == 0:
        return samples.astype(np.float32, copy=False)
    restored = restored[: samples.size]
    if restored.size < samples.size:
        restored = np.pad(restored, (0, samples.size - restored.size))
    peak = float(np.max(np.abs(restored))) if restored.size else 0.0
    if peak > 1e-6:
        restored = restored / max(1.0, peak / 0.98)
    return np.clip(restored.astype(np.float32, copy=False), -1.0, 1.0)


def _wav_bytes_from_samples(samples: np.ndarray, sample_rate: int) -> io.BytesIO:
    clipped = np.clip(samples.astype(np.float32, copy=False), -1.0, 1.0)
    pcm16 = (clipped * 32767.0).astype(np.int16)
    out = io.BytesIO()
    with wave.open(out, "wb") as dst:
        dst.setnchannels(1)
        dst.setsampwidth(2)
        dst.setframerate(sample_rate)
        dst.writeframes(pcm16.tobytes())
    out.seek(0)
    return out


def _clip_range(values: np.ndarray, start: float, end: float) -> tuple[float, float]:
    if values.size == 0:
        return 0.0, 0.0
    lo = float(np.min(values))
    hi = float(np.max(values))
    start_clipped = max(lo, min(hi, float(start)))
    end_clipped = max(start_clipped, min(hi, float(end)))
    return start_clipped, end_clipped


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
    samples, sample_rate = _read_wav_mono(path)
    samples_f = samples.tolist()
    if not samples_f:
        return {"duration_sec": 0.0, "sample_rate": sample_rate, "points": []}
    normalized = samples_f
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


def _read_spectrogram_data(
    path: Path,
    max_freq_hz: float = 12000.0,
    fft_step_ms: float = 5.333,
    max_time_bins: int = 900,
    max_freq_bins: int = 256,
    noise_reference_path: Path | None = None,
) -> dict[str, Any]:
    samples, sample_rate = _read_wav_mono(path)
    if samples.size == 0:
        return {"sample_rate": sample_rate, "times": [], "freqs": [], "z": []}
    nperseg = max(256, min(4096, int(sample_rate * max(0.008, float(fft_step_ms) / 1000.0 * 8.0))))
    hop_length = max(1, int(sample_rate * max(0.001, float(fft_step_ms) / 1000.0)))
    noverlap = max(0, min(nperseg - 1, nperseg - hop_length))
    if noise_reference_path is not None:
        noise_profile, noise_rate = _estimate_noise_profile_from_path(noise_reference_path, nperseg)
        if noise_rate == sample_rate:
            samples = _apply_noise_reduction(samples, sample_rate, noise_profile, nperseg, hop_length)
    freqs, times, spec = signal.spectrogram(
        samples,
        fs=sample_rate,
        window="hann",
        nperseg=nperseg,
        noverlap=noverlap,
        detrend=False,
        scaling="spectrum",
        mode="magnitude",
    )
    if max_freq_hz > 0:
        mask = freqs <= float(max_freq_hz)
        freqs = freqs[mask]
        spec = spec[mask, :]
    spec_db = 20.0 * np.log10(np.maximum(spec, 1e-8))
    if spec_db.shape[1] > max_time_bins:
        step_t = max(1, spec_db.shape[1] // max_time_bins)
        spec_db = spec_db[:, ::step_t]
        times = times[::step_t]
    if spec_db.shape[0] > max_freq_bins:
        step_f = max(1, spec_db.shape[0] // max_freq_bins)
        spec_db = spec_db[::step_f, :]
        freqs = freqs[::step_f]
    z = np.clip(spec_db, -110.0, 0.0).astype(np.float32, copy=False)
    return {
        "sample_rate": sample_rate,
        "times": np.round(times.astype(np.float32, copy=False), 4).tolist(),
        "freqs": np.round(freqs.astype(np.float32, copy=False), 1).tolist(),
        "z": np.round(z, 2).tolist(),
        "max_freq_hz": float(max_freq_hz),
        "fft_step_ms": float(fft_step_ms),
    }


def _pca_scores_from_spec(spec: np.ndarray, matrix_mode: str) -> tuple[np.ndarray, np.ndarray]:
    x = spec.T.astype(np.float32, copy=False)
    if x.size == 0:
        return np.zeros((0, 1), dtype=np.float32), np.zeros(1, dtype=np.float32)
    if str(matrix_mode or "linear") == "log":
        x = np.log10(np.maximum(x, 1e-9))
    else:
        x = np.maximum(x, 0.0)
    mean = np.mean(x, axis=0, keepdims=True)
    x = x - mean
    std = np.std(x, axis=0, keepdims=True)
    std[std < 1e-7] = 1.0
    x = x / std
    n_comp = min(x.shape[0], x.shape[1])
    if n_comp <= 0:
        return np.zeros((0, 1), dtype=np.float32), np.zeros(1, dtype=np.float32)
    u, s, _vh = np.linalg.svd(x, full_matrices=False)
    scores = (u[:, :n_comp] * s[:n_comp]).astype(np.float32, copy=False)
    var = (s * s) / max(1, (x.shape[0] - 1))
    total_var = float(np.sum(var))
    if total_var <= 1e-12:
        explained = np.zeros(n_comp, dtype=np.float32)
    else:
        explained = (var[:n_comp] / total_var).astype(np.float32, copy=False)
    return scores, explained


def _read_analysis_pca_view(
    path: Path,
    max_freq_hz: float = 12000.0,
    fft_step_ms: float = 5.333,
    matrix_mode: str = "linear",
    max_time_bins: int = 4000,
    max_components: int = 8,
    start_sec: float | None = None,
    end_sec: float | None = None,
    noise_reference_path: Path | None = None,
) -> dict[str, Any]:
    samples, sample_rate = _read_wav_mono(path)
    if samples.size == 0:
        return {
            "sample_rate": sample_rate,
            "times": [],
            "scores": [],
            "explained": [],
            "visible_components": 0,
            "component_count": 0,
            "matrix_mode": "log" if str(matrix_mode or "linear") == "log" else "linear",
        }
    nperseg = max(256, min(4096, int(sample_rate * max(0.008, float(fft_step_ms) / 1000.0 * 8.0))))
    hop_length = max(1, int(sample_rate * max(0.001, float(fft_step_ms) / 1000.0)))
    noverlap = max(0, min(nperseg - 1, nperseg - hop_length))
    if noise_reference_path is not None:
        noise_profile, noise_rate = _estimate_noise_profile_from_path(noise_reference_path, nperseg)
        if noise_rate == sample_rate:
            samples = _apply_noise_reduction(samples, sample_rate, noise_profile, nperseg, hop_length)
    freqs, times, spec = signal.spectrogram(
        samples,
        fs=sample_rate,
        window="hann",
        nperseg=nperseg,
        noverlap=noverlap,
        detrend=False,
        scaling="spectrum",
        mode="magnitude",
    )
    if max_freq_hz > 0:
        mask = freqs <= float(max_freq_hz)
        freqs = freqs[mask]
        spec = spec[mask, :]
    if start_sec is not None and end_sec is not None and times.size:
        t0, t1 = _clip_range(times.astype(np.float32, copy=False), float(start_sec), float(end_sec))
        mask_t = (times >= t0) & (times <= t1)
        if np.any(mask_t):
            times = times[mask_t]
            spec = spec[:, mask_t]
    if spec.shape[1] > max_time_bins:
        step_t = max(1, int(np.ceil(float(spec.shape[1]) / float(max_time_bins))))
        spec = spec[:, ::step_t]
        times = times[::step_t]
    scores, explained = _pca_scores_from_spec(spec.astype(np.float32, copy=False), matrix_mode)
    visible_components = int(max(1, min(int(max_components), scores.shape[1] if scores.ndim == 2 else 0)))
    scores_view = scores[:, :visible_components] if scores.ndim == 2 and visible_components > 0 else np.zeros((0, 1), dtype=np.float32)
    cumulative = np.cumsum(explained) if explained.size else np.zeros(1, dtype=np.float32)
    n_target_95 = int(np.searchsorted(cumulative, 0.95, side="left") + 1) if explained.size else 0
    return {
        "sample_rate": sample_rate,
        "times": np.round(times.astype(np.float32, copy=False), 4).tolist(),
        "scores": np.round(scores_view.astype(np.float32, copy=False), 5).tolist(),
        "explained": np.round(explained.astype(np.float32, copy=False), 6).tolist(),
        "visible_components": visible_components,
        "component_count": int(scores.shape[1] if scores.ndim == 2 else 0),
        "matrix_mode": "log" if str(matrix_mode or "linear") == "log" else "linear",
        "max_freq_hz": float(max_freq_hz),
        "fft_step_ms": float(fft_step_ms),
        "target_components_95": n_target_95,
        "frame_count": int(scores.shape[0] if scores.ndim == 2 else 0),
        "freq_bins": int(spec.shape[0] if spec.ndim == 2 else 0),
    }


def _extract_wav_noise_filtered_segment_with_reference(
    path: Path,
    start_sec: float,
    end_sec: float,
    noise_reference_path: Path,
) -> io.BytesIO:
    samples, sample_rate = _read_wav_mono(path)
    if samples.size == 0:
        raise FileNotFoundError(f"WAV not found or empty: {path}")
    t_axis = np.arange(samples.size, dtype=np.float32) / float(sample_rate)
    start, end = _clip_range(t_axis, start_sec, end_sec)
    start_idx = max(0, int(start * sample_rate))
    end_idx = min(samples.size, max(start_idx + 1, int(end * sample_rate)))
    segment = samples[start_idx:end_idx].astype(np.float32, copy=False)
    n_fft = max(256, min(4096, int(sample_rate * 0.008)))
    hop_length = max(1, int(sample_rate * 0.001))
    noise_profile, noise_rate = _estimate_noise_profile_from_path(noise_reference_path, n_fft)
    if noise_rate != sample_rate:
        return _wav_bytes_from_samples(segment, sample_rate)
    filtered = _apply_noise_reduction(segment, sample_rate, noise_profile, n_fft, hop_length)
    return _wav_bytes_from_samples(filtered, sample_rate)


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
    row = conn.execute(
        "SELECT * FROM audio_sources WHERE storage_path = ? ORDER BY created_at DESC, source_id DESC LIMIT 1",
        (normalized,),
    ).fetchone()
    return _decode_source_row(row)


def _recording_by_file_path(conn: sqlite3.Connection, file_path: Path) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM recordings WHERE file_path = ? ORDER BY started_at DESC, recording_id DESC LIMIT 1",
        (str(file_path),),
    ).fetchone()
    return _decode_recording_row(row)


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
        "bit_depth": int(status.get("bit_depth") or 16),
        "amplification": float(status.get("amplification") or 1.0),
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


def _parse_utc(ts: str) -> datetime:
    s = str(ts or "").strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _load_schedules() -> list[dict[str, Any]]:
    if not SCHEDULE_FILE.exists():
        return []
    try:
        payload = json.loads(SCHEDULE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []
    return payload if isinstance(payload, list) else []


def _save_schedules(items: list[dict[str, Any]]) -> None:
    SCHEDULE_FILE.parent.mkdir(parents=True, exist_ok=True)
    SCHEDULE_FILE.write_text(json.dumps(items, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")


def _next_after(run_dt: datetime, repeat: str) -> datetime | None:
    if repeat == "hourly":
        return run_dt + timedelta(hours=1)
    if repeat == "daily":
        return run_dt + timedelta(days=1)
    return None


def _scheduler_loop() -> None:
    while True:
        try:
            now = datetime.now(timezone.utc)
            with _SCHEDULE_LOCK:
                items = _load_schedules()
                changed = False
                for item in items:
                    if not bool(item.get("enabled", False)):
                        continue
                    next_run = str(item.get("next_run_utc") or "").strip()
                    if not next_run:
                        continue
                    try:
                        next_dt = _parse_utc(next_run)
                    except Exception:
                        item["enabled"] = False
                        item["last_error"] = "invalid next_run_utc"
                        changed = True
                        continue
                    end_at_raw = str(item.get("end_at_utc") or "").strip()
                    if end_at_raw:
                        try:
                            end_dt = _parse_utc(end_at_raw)
                            if now > end_dt:
                                item["enabled"] = False
                                item["next_run_utc"] = ""
                                changed = True
                                continue
                        except Exception:
                            item["enabled"] = False
                            item["next_run_utc"] = ""
                            item["last_error"] = "invalid end_at_utc"
                            changed = True
                            continue
                    if now < next_dt:
                        continue
                    if RECORDER.status().get("running"):
                        item["last_error"] = "recorder busy"
                        item["last_run_utc"] = _now_iso()
                        next_after = _next_after(next_dt, str(item.get("repeat") or "once"))
                        if next_after is None:
                            item["enabled"] = False
                            item["next_run_utc"] = ""
                        else:
                            item["next_run_utc"] = next_after.isoformat(timespec="seconds").replace("+00:00", "Z")
                        changed = True
                        continue
                    try:
                        started = RECORDER.start(
                            duration_sec=float(item.get("duration_sec") or 10.0),
                            label=str(item.get("label") or item.get("name") or "scheduled-recording"),
                            source=str(item.get("source") or "live"),
                            device=str(item.get("device") or ""),
                            sample_rate=int(item.get("sample_rate") or 48000),
                            channels=int(item.get("channels") or 1),
                            freq_hz=float(item.get("freq_hz") or 440.0),
                            bit_depth=int(item.get("bit_depth") or 16),
                            amplification=float(item.get("amplification") or 1.0),
                        )
                        _save_recorder_session(started)
                        item["last_run_utc"] = _now_iso()
                        item["last_error"] = ""
                        next_after = _next_after(next_dt, str(item.get("repeat") or "once"))
                        if next_after is None:
                            item["enabled"] = False
                            item["next_run_utc"] = ""
                        else:
                            item["next_run_utc"] = next_after.isoformat(timespec="seconds").replace("+00:00", "Z")
                        changed = True
                    except Exception as exc:
                        item["last_error"] = str(exc)
                        item["last_run_utc"] = _now_iso()
                        next_after = _next_after(next_dt, str(item.get("repeat") or "once"))
                        if next_after is None:
                            item["enabled"] = False
                            item["next_run_utc"] = ""
                        else:
                            item["next_run_utc"] = next_after.isoformat(timespec="seconds").replace("+00:00", "Z")
                        changed = True
                if changed:
                    _save_schedules(items)
        except Exception:
            pass
        time.sleep(1.0)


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
    existing_recording = _recording_by_file_path(conn, file_path)
    if existing_recording is not None:
        return existing_recording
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
            if path.name.startswith("._"):
                continue
            if _source_by_storage_path(conn, path) is not None:
                continue
            try:
                duration_sec, sample_rate, channels = _read_wav_info(path)
            except wave.Error:
                continue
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
    global _SCHEDULE_THREAD_STARTED
    _ensure_contract_versions_file()
    _init_db()
    _dedupe_and_harden_catalog()
    _sync_recordings_from_filesystem()
    _dedupe_and_harden_catalog()
    if not _SCHEDULE_THREAD_STARTED:
        thread = threading.Thread(target=_scheduler_loop, daemon=True)
        thread.start()
        _SCHEDULE_THREAD_STARTED = True


@app.get("/api/v1/health")
def health() -> dict[str, Any]:
    return {
        "ok": True,
        "service": "v4-research-tool",
        "time": _now_iso(),
        "contract_versions": _load_contract_versions(),
    }


@app.get("/api/v1/contracts/version")
def get_contract_versions() -> dict[str, Any]:
    return {"contract_versions": _load_contract_versions()}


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
    resolved_device: str | int = device
    if source not in {"synthetic", "live"}:
        raise HTTPException(status_code=422, detail={"error": "validation_error", "message": f"invalid source: {payload.source}"})
    if source == "live":
        try:
            resolved_device = RECORDER.resolve_input_device(device)
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail={"error": "conflict", "message": str(exc)}) from exc
    try:
        recording = RECORDER.start(
            duration_sec=payload.duration_sec,
            label=payload.label,
            source=source,
            device=resolved_device,
            sample_rate=payload.sample_rate,
            channels=payload.channels,
            freq_hz=payload.freq_hz,
            bit_depth=payload.bit_depth,
            amplification=payload.amplification,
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


@app.get("/api/v1/schedules")
def list_schedules() -> dict[str, Any]:
    with _SCHEDULE_LOCK:
        items = _load_schedules()
    return {"items": items, "count": len(items)}


@app.post("/api/v1/schedules")
def create_schedule(payload: ScheduleCreateInput) -> dict[str, Any]:
    repeat = str(payload.repeat or "once").strip().lower()
    if repeat not in {"once", "hourly", "daily"}:
        raise HTTPException(status_code=422, detail={"error": "validation_error", "message": f"invalid repeat: {payload.repeat}"})
    try:
        start_dt = _parse_utc(payload.start_at_utc) if payload.start_at_utc else datetime.now(timezone.utc)
    except Exception:
        raise HTTPException(status_code=422, detail={"error": "validation_error", "message": "invalid start_at_utc"})
    end_dt = None
    if str(payload.end_at_utc or "").strip():
        try:
            end_dt = _parse_utc(payload.end_at_utc)
        except Exception:
            raise HTTPException(status_code=422, detail={"error": "validation_error", "message": "invalid end_at_utc"})
        if end_dt <= start_dt:
            raise HTTPException(status_code=422, detail={"error": "validation_error", "message": "end_at_utc must be later than start_at_utc"})
    item = {
        "id": f"sch-{uuid.uuid4().hex[:10]}",
        "name": payload.name,
        "label": payload.label or payload.name,
        "start_at_utc": start_dt.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "end_at_utc": end_dt.isoformat(timespec="seconds").replace("+00:00", "Z") if end_dt else "",
        "next_run_utc": start_dt.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "repeat": repeat,
        "duration_sec": float(payload.duration_sec),
        "source": str(payload.source or "live"),
        "device": str(payload.device or ""),
        "sample_rate": int(payload.sample_rate or 48000),
        "channels": int(payload.channels or 1),
        "freq_hz": float(payload.freq_hz or 440.0),
        "enabled": bool(payload.enabled),
        "created_at_utc": _now_iso(),
        "last_run_utc": "",
        "last_error": "",
    }
    with _SCHEDULE_LOCK:
        items = _load_schedules()
        items.append(item)
        _save_schedules(items)
    return {"item": item}


@app.post("/api/v1/schedules/{schedule_id}/enable")
def enable_schedule(schedule_id: str) -> dict[str, Any]:
    with _SCHEDULE_LOCK:
        items = _load_schedules()
        updated = 0
        for item in items:
            if str(item.get("id")) == schedule_id:
                item["enabled"] = True
                if not str(item.get("next_run_utc") or "").strip():
                    item["next_run_utc"] = str(item.get("start_at_utc") or "")
                updated += 1
        _save_schedules(items)
    return {"updated": updated}


@app.post("/api/v1/schedules/{schedule_id}/disable")
def disable_schedule(schedule_id: str) -> dict[str, Any]:
    with _SCHEDULE_LOCK:
        items = _load_schedules()
        updated = 0
        for item in items:
            if str(item.get("id")) == schedule_id:
                item["enabled"] = False
                updated += 1
        _save_schedules(items)
    return {"updated": updated}


@app.delete("/api/v1/schedules/{schedule_id}")
def delete_schedule(schedule_id: str) -> dict[str, Any]:
    with _SCHEDULE_LOCK:
        items = _load_schedules()
        kept = [item for item in items if str(item.get("id")) != schedule_id]
        deleted = len(items) - len(kept)
        _save_schedules(kept)
    return {"deleted": deleted}


@app.get("/api/v1/recordings/{recording_id}/audio")
def get_recording_audio(recording_id: str):
    with _connect() as conn:
        recording = _decode_recording_row(conn.execute("SELECT * FROM recordings WHERE recording_id = ?", (recording_id,)).fetchone())
    if recording is None:
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": f"recording not found: {recording_id}"})
    path = _resolve_storage_path(str(recording["file_path"]))
    if not path.exists():
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": "recording file missing from storage"})
    return FileResponse(path=str(path), media_type="audio/wav", headers={"Content-Disposition": f'inline; filename="{path.name}"'})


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
    return FileResponse(path=str(path), media_type="audio/wav", headers={"Content-Disposition": f'inline; filename="{path.name}"'})


@app.get("/api/v1/sources/{source_id}/waveform")
def get_source_waveform(source_id: str, max_points: int = Query(1200, ge=100, le=4000)) -> dict[str, Any]:
    with _connect() as conn:
        source = _load_source_or_404(conn, source_id)
    path = _resolve_storage_path(str(source["storage_path"]))
    if not path.exists():
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": "audio file missing from storage"})
    payload = _read_waveform_points(path, max_points=max_points)
    payload["source_id"] = source_id
    payload["storage_path"] = str(path)
    return payload


@app.get("/api/v1/sources/{source_id}/spectrogram")
def get_source_spectrogram(
    source_id: str,
    max_freq_hz: float = Query(12000.0, ge=500.0, le=24000.0),
    fft_step_ms: float = Query(5.333, ge=1.0, le=50.0),
    noise_filter: str = Query("off"),
    noise_source_id: str = Query("__self__"),
    freq_axis_mode: str = Query("linear"),
) -> dict[str, Any]:
    with _connect() as conn:
        source = _load_source_or_404(conn, source_id)
        noise_reference_path = None
        if str(noise_filter or "off") == "on":
            if str(noise_source_id or "__self__") == "__self__":
                noise_reference_path = _resolve_storage_path(str(source["storage_path"]))
            else:
                noise_source = _load_source_or_404(conn, str(noise_source_id))
                noise_reference_path = _resolve_storage_path(str(noise_source["storage_path"]))
    path = _resolve_storage_path(str(source["storage_path"]))
    if not path.exists():
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": "audio file missing from storage"})
    payload = _read_spectrogram_data(
        path,
        max_freq_hz=max_freq_hz,
        fft_step_ms=fft_step_ms,
        noise_reference_path=noise_reference_path,
    )
    payload["source_id"] = source_id
    payload["storage_path"] = str(path)
    payload["freq_axis_mode"] = "log" if str(freq_axis_mode or "linear") == "log" else "linear"
    payload["noise_filter"] = "on" if str(noise_filter or "off") == "on" else "off"
    payload["noise_source_id"] = str(noise_source_id or "__self__")
    return payload


@app.get("/api/v1/analysis/pca_view")
def get_analysis_pca_view(
    source_id: str = Query(...),
    max_freq_hz: float = Query(12000.0, ge=500.0, le=24000.0),
    fft_step_ms: float = Query(5.333, ge=1.0, le=50.0),
    matrix_mode: str = Query("linear"),
    noise_filter: str = Query("off"),
    noise_source_id: str = Query("__self__"),
    start_sec: float | None = Query(None),
    end_sec: float | None = Query(None),
    max_time_bins: int = Query(4000, ge=200, le=12000),
    max_components: int = Query(8, ge=3, le=16),
) -> dict[str, Any]:
    if str(matrix_mode or "linear") not in {"linear", "log"}:
        raise HTTPException(status_code=422, detail={"error": "validation_error", "message": f"invalid matrix_mode: {matrix_mode}"})
    if (start_sec is None) ^ (end_sec is None):
        raise HTTPException(status_code=422, detail={"error": "validation_error", "message": "start_sec and end_sec must be provided together"})
    if start_sec is not None and end_sec is not None and float(end_sec) <= float(start_sec):
        raise HTTPException(status_code=422, detail={"error": "validation_error", "message": "end_sec must be greater than start_sec"})
    with _connect() as conn:
        source = _load_source_or_404(conn, source_id)
        noise_reference_path = None
        if str(noise_filter or "off") == "on":
            if str(noise_source_id or "__self__") == "__self__":
                noise_reference_path = _resolve_storage_path(str(source["storage_path"]))
            else:
                noise_source = _load_source_or_404(conn, str(noise_source_id))
                noise_reference_path = _resolve_storage_path(str(noise_source["storage_path"]))
    path = _resolve_storage_path(str(source["storage_path"]))
    if not path.exists():
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": "audio file missing from storage"})
    payload = _read_analysis_pca_view(
        path,
        max_freq_hz=max_freq_hz,
        fft_step_ms=fft_step_ms,
        matrix_mode=matrix_mode,
        max_time_bins=max_time_bins,
        max_components=max_components,
        start_sec=start_sec,
        end_sec=end_sec,
        noise_reference_path=noise_reference_path,
    )
    payload["source_id"] = source_id
    payload["storage_path"] = str(path)
    payload["noise_filter"] = "on" if str(noise_filter or "off") == "on" else "off"
    payload["noise_source_id"] = str(noise_source_id or "__self__")
    payload["source_filename"] = str(source.get("filename") or path.name)
    payload["source_kind"] = str(source.get("source_kind") or "")
    return payload


@app.get("/api/v1/sources/{source_id}/audio_segment")
def get_source_audio_segment(
    source_id: str,
    start_sec: float = Query(...),
    end_sec: float = Query(...),
    mode: str = Query("raw"),
    noise_source_id: str = Query("__self__"),
):
    if end_sec <= start_sec:
        raise HTTPException(status_code=422, detail={"error": "validation_error", "message": "end_sec must be greater than start_sec"})
    with _connect() as conn:
        source = _load_source_or_404(conn, source_id)
        noise_reference_path = None
        if str(mode or "raw") == "noise_filtered":
            if str(noise_source_id or "__self__") == "__self__":
                noise_reference_path = _resolve_storage_path(str(source["storage_path"]))
            else:
                noise_source = _load_source_or_404(conn, str(noise_source_id))
                noise_reference_path = _resolve_storage_path(str(noise_source["storage_path"]))
    path = _resolve_storage_path(str(source["storage_path"]))
    if not path.exists():
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": "audio file missing from storage"})
    try:
        if str(mode or "raw") == "noise_filtered" and noise_reference_path is not None and noise_reference_path.exists():
            segment = _extract_wav_noise_filtered_segment_with_reference(path, start_sec, end_sec, noise_reference_path)
        else:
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
    contract_versions = _validate_analysis_contract_versions(payload)
    analysis_id = _new_id("ana")
    created_at = _now_iso()
    ANALYSIS_DIR.mkdir(parents=True, exist_ok=True)
    output_dir = ANALYSIS_DIR / analysis_id
    output_dir.mkdir(parents=True, exist_ok=True)
    summary = {
        "analysis_id": analysis_id,
        "method": payload.method,
        "created_at": created_at,
        "contract_versions": contract_versions,
    }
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
