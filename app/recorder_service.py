from __future__ import annotations

import math
import random
import socket
import struct
import threading
import time
import wave
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    import sounddevice as sd
except Exception:  # pragma: no cover
    sd = None  # type: ignore[assignment]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _safe_token(value: str) -> str:
    s = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in str(value or ""))
    s = s.strip("_")
    return s or "unknown"


def _format_sample_rate_token(sample_rate: int) -> str:
    sr = float(max(1, int(sample_rate)))
    khz = sr / 1000.0
    if abs(khz - round(khz)) < 1e-9:
        return f"{int(round(khz))}kHz"
    return f"{khz:.1f}kHz"


class RecorderService:
    def __init__(self, recordings_dir: Path) -> None:
        self._recordings_dir = recordings_dir
        self._recordings_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop_event: threading.Event | None = None
        self._running = False
        self._state: dict[str, Any] = {
            "running": False,
            "started_at_utc": "",
            "stopped_at_utc": "",
            "file_path": "",
            "source": "synthetic",
            "device": "",
            "sample_rate": 48000,
            "channels": 1,
            "freq_hz": 440.0,
            "duration_sec": 0.0,
            "elapsed_sec": 0.0,
            "label": "",
            "frames_written": 0,
            "error": "",
        }

    def list_input_devices(self) -> list[dict[str, Any]]:
        if sd is None:
            return []
        out: list[dict[str, Any]] = []
        for idx, dev in enumerate(sd.query_devices()):
            max_in = int(dev.get("max_input_channels", 0))
            if max_in <= 0:
                continue
            out.append(
                {
                    "index": idx,
                    "name": str(dev.get("name", "")),
                    "max_input_channels": max_in,
                    "default_samplerate": float(dev.get("default_samplerate", 0.0)),
                }
            )
        return out

    def status(self) -> dict[str, Any]:
        with self._lock:
            st = dict(self._state)
            running = bool(st.get("running"))
            started = st.get("_started_monotonic")
        if running and isinstance(started, (int, float)):
            st["elapsed_sec"] = max(0.0, time.monotonic() - float(started))
        st.pop("_started_monotonic", None)
        return st

    def start(
        self,
        duration_sec: float = 0.0,
        label: str = "",
        sample_rate: int = 48000,
        channels: int = 1,
        freq_hz: float = 440.0,
        source: str = "synthetic",
        device: str = "",
    ) -> dict[str, Any]:
        with self._lock:
            if self._running:
                raise RuntimeError("recording already running")
            src = str(source or "synthetic").strip().lower()
            if src not in {"synthetic", "live"}:
                raise RuntimeError(f"unsupported source: {source}")
            if src == "live" and sd is None:
                raise RuntimeError("sounddevice is not installed in this environment")
            ts = datetime.now(timezone.utc)
            host = _safe_token(socket.gethostname())
            wav_name = (
                f"{host}_{ts.strftime('%Y%m%d')}_{ts.strftime('%H%M%S')}_"
                f"{_format_sample_rate_token(int(sample_rate))}_{int(round(max(0.0, float(duration_sec))))}s.wav"
            )
            wav_path = self._recordings_dir / wav_name
            stop_event = threading.Event()
            self._stop_event = stop_event
            self._state = {
                "running": True,
                "started_at_utc": _now_iso(),
                "stopped_at_utc": "",
                "_started_monotonic": time.monotonic(),
                "file_path": str(wav_path),
                "source": src,
                "device": str(device or ""),
                "sample_rate": int(sample_rate),
                "channels": int(channels),
                "freq_hz": float(freq_hz),
                "duration_sec": float(max(0.0, duration_sec)),
                "elapsed_sec": 0.0,
                "label": label or "record",
                "frames_written": 0,
                "error": "",
            }
            self._running = True
            t = threading.Thread(
                target=self._worker,
                args=(
                    wav_path,
                    stop_event,
                    int(sample_rate),
                    int(channels),
                    float(freq_hz),
                    float(max(0.0, duration_sec)),
                    src,
                    str(device or ""),
                ),
                daemon=True,
            )
            self._thread = t
            t.start()
        return self.status()

    def stop(self) -> dict[str, Any]:
        with self._lock:
            running = self._running
            stop_event = self._stop_event
            t = self._thread
        if not running:
            return self.status()
        if stop_event is not None:
            stop_event.set()
        if t is not None:
            t.join(timeout=5.0)
        return self.status()

    def _worker(
        self,
        wav_path: Path,
        stop_event: threading.Event,
        sample_rate: int,
        channels: int,
        freq_hz: float,
        duration_sec: float,
        source: str,
        device: str,
    ) -> None:
        if source == "live":
            self._worker_live(wav_path, stop_event, sample_rate, channels, duration_sec, device)
            return
        self._worker_synthetic(wav_path, stop_event, sample_rate, channels, freq_hz, duration_sec)

    def _worker_live(
        self,
        wav_path: Path,
        stop_event: threading.Event,
        sample_rate: int,
        channels: int,
        duration_sec: float,
        device: str,
    ) -> None:
        if sd is None:
            raise RuntimeError("sounddevice is not installed")
        chunk = 1024
        start_monotonic = time.monotonic()
        frames_written = 0
        try:
            with wave.open(str(wav_path), "wb") as wf:
                wf.setnchannels(channels)
                wf.setsampwidth(2)
                wf.setframerate(sample_rate)
                stream_kwargs: dict[str, Any] = {
                    "samplerate": sample_rate,
                    "blocksize": chunk,
                    "channels": channels,
                    "dtype": "int16",
                }
                if device:
                    stream_kwargs["device"] = device
                with sd.RawInputStream(**stream_kwargs) as stream:
                    while not stop_event.is_set():
                        if duration_sec > 0 and (time.monotonic() - start_monotonic) >= duration_sec:
                            break
                        data, _overflowed = stream.read(chunk)
                        wf.writeframesraw(bytes(data))
                        frames_written += chunk
                wf.writeframes(b"")
        except Exception as exc:
            with self._lock:
                self._state["error"] = str(exc)
        finally:
            self._finalize(stop_event, start_monotonic, frames_written)

    def _worker_synthetic(
        self,
        wav_path: Path,
        stop_event: threading.Event,
        sample_rate: int,
        channels: int,
        freq_hz: float,
        duration_sec: float,
    ) -> None:
        chunk = 1024
        amp = 0.22
        start_monotonic = time.monotonic()
        phase = 0.0
        phase_step = (2.0 * math.pi * float(freq_hz)) / float(sample_rate)
        frames_written = 0
        try:
            with wave.open(str(wav_path), "wb") as wf:
                wf.setnchannels(channels)
                wf.setsampwidth(2)
                wf.setframerate(sample_rate)
                while not stop_event.is_set():
                    if duration_sec > 0 and (time.monotonic() - start_monotonic) >= duration_sec:
                        break
                    buf = bytearray()
                    for _ in range(chunk):
                        y = amp * math.sin(phase) + (random.random() - 0.5) * 0.02
                        phase += phase_step
                        if phase > (2.0 * math.pi):
                            phase -= 2.0 * math.pi
                        s = max(-32767, min(32767, int(y * 32767)))
                        for _ch in range(channels):
                            buf += struct.pack("<h", s)
                    wf.writeframesraw(bytes(buf))
                    frames_written += chunk
                    time.sleep(chunk / float(sample_rate))
                wf.writeframes(b"")
        finally:
            self._finalize(stop_event, start_monotonic, frames_written)

    def _finalize(self, _stop_event: threading.Event, start_monotonic: float, frames_written: int) -> None:
        elapsed = max(0.0, time.monotonic() - start_monotonic)
        with self._lock:
            self._running = False
            self._state["running"] = False
            self._state["elapsed_sec"] = elapsed
            self._state["frames_written"] = int(frames_written)
            self._state["stopped_at_utc"] = _now_iso()
            self._state.pop("_started_monotonic", None)
            self._thread = None
            self._stop_event = None
