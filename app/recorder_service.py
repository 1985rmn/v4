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

import numpy as np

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


class _Float32WavWriter:
    def __init__(self, path: Path, channels: int, sample_rate: int) -> None:
        self._path = path
        self._channels = int(channels)
        self._sample_rate = int(sample_rate)
        self._fp: Any | None = None
        self._data_bytes = 0

    def __enter__(self) -> "_Float32WavWriter":
        fp = open(self._path, "wb")
        self._fp = fp
        byte_rate = self._sample_rate * self._channels * 4
        block_align = self._channels * 4
        # WAV header for IEEE float32 (format tag 3), with placeholder sizes.
        fp.write(b"RIFF")
        fp.write(struct.pack("<I", 0))
        fp.write(b"WAVE")
        fp.write(b"fmt ")
        fp.write(struct.pack("<IHHIIHH", 16, 3, self._channels, self._sample_rate, byte_rate, block_align, 32))
        fp.write(b"data")
        fp.write(struct.pack("<I", 0))
        return self

    def writeframesraw(self, data: bytes) -> None:
        fp = self._fp
        if fp is None:
            raise RuntimeError("writer is not open")
        fp.write(data)
        self._data_bytes += len(data)

    def writeframes(self, data: bytes) -> None:
        if data:
            self.writeframesraw(data)

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        fp = self._fp
        if fp is None:
            return
        riff_size = 36 + self._data_bytes
        fp.seek(4)
        fp.write(struct.pack("<I", int(riff_size)))
        fp.seek(40)
        fp.write(struct.pack("<I", int(self._data_bytes)))
        fp.close()
        self._fp = None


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
            "bit_depth": 16,
            "amplification": 1.0,
            "duration_sec": 0.0,
            "elapsed_sec": 0.0,
            "label": "",
            "frames_written": 0,
            "error": "",
        }

    def _apply_amplification(self, raw_data: bytes, bit_depth: int, amplification: float) -> bytes:
        amp = float(amplification)
        if abs(amp - 1.0) < 1e-12:
            return raw_data
        if int(bit_depth) == 32:
            samples = np.frombuffer(raw_data, dtype="<f4").astype(np.float32, copy=False)
            # Keep float32 dynamics to reduce harsh clipping artifacts at higher gain.
            boosted = np.clip(samples * amp, -8.0, 8.0).astype("<f4", copy=False)
            return boosted.tobytes()
        samples_i16 = np.frombuffer(raw_data, dtype="<i2").astype(np.float32, copy=False)
        boosted_i16 = np.clip(samples_i16 * amp, -32768.0, 32767.0).astype("<i2", copy=False)
        return boosted_i16.tobytes()

    def _refresh_audio_backend(self) -> None:
        if sd is None:
            return
        try:
            terminate = getattr(sd, "_terminate", None)
            initialize = getattr(sd, "_initialize", None)
            if callable(terminate) and callable(initialize):
                terminate()
                initialize()
        except Exception:
            # Best-effort refresh; continue with current PortAudio state on failure.
            pass

    def list_input_devices(self) -> list[dict[str, Any]]:
        if sd is None:
            return []
        self._refresh_audio_backend()
        hostapi_names: dict[int, str] = {}
        try:
            for idx, item in enumerate(sd.query_hostapis()):
                hostapi_names[idx] = str(item.get("name", ""))
        except Exception:
            hostapi_names = {}
        default_input_index = -1
        try:
            default_input_index = int((sd.default.device or (-1, -1))[0])
        except Exception:
            default_input_index = -1
        out: list[dict[str, Any]] = []
        for idx, dev in enumerate(sd.query_devices()):
            max_in = int(dev.get("max_input_channels", 0))
            if max_in <= 0:
                continue
            hostapi_index = int(dev.get("hostapi", -1))
            out.append(
                {
                    "index": idx,
                    "name": str(dev.get("name", "")),
                    "max_input_channels": max_in,
                    "max_output_channels": int(dev.get("max_output_channels", 0)),
                    "default_samplerate": float(dev.get("default_samplerate", 0.0)),
                    "hostapi": hostapi_names.get(hostapi_index, ""),
                    "is_default_input": idx == default_input_index,
                }
            )
        return out

    def resolve_input_device(self, device: str = "") -> int:
        devices = self.list_input_devices()
        if not devices:
            raise RuntimeError("no input devices available")
        selector = str(device or "").strip()
        if not selector:
            for item in devices:
                if bool(item.get("is_default_input")):
                    return int(item["index"])
            return int(devices[0]["index"])
        if selector.isdigit():
            wanted = int(selector)
            if any(int(item.get("index", -1)) == wanted for item in devices):
                return wanted
            raise RuntimeError(f"input device index not found: {wanted}")
        selector_cf = selector.casefold()
        for item in devices:
            name = str(item.get("name") or "")
            if name.casefold() == selector_cf:
                return int(item["index"])
        for item in devices:
            name = str(item.get("name") or "")
            if selector_cf in name.casefold():
                return int(item["index"])
        raise RuntimeError(f"input device not found: {selector}")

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
        device: str | int = "",
        bit_depth: int = 16,
        amplification: float = 1.0,
    ) -> dict[str, Any]:
        with self._lock:
            if self._running:
                raise RuntimeError("recording already running")
            src = str(source or "synthetic").strip().lower()
            if src not in {"synthetic", "live"}:
                raise RuntimeError(f"unsupported source: {source}")
            if src == "live" and sd is None:
                raise RuntimeError("sounddevice is not installed in this environment")
            if float(amplification) <= 0.0:
                raise RuntimeError("amplification must be greater than 0")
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
                "device": str(device),
                "sample_rate": int(sample_rate),
                "channels": int(channels),
                "freq_hz": float(freq_hz),
                "bit_depth": int(bit_depth),
                "amplification": float(amplification),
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
                    device,
                    int(bit_depth),
                    float(amplification),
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
        device: str | int,
        bit_depth: int,
        amplification: float,
    ) -> None:
        if source == "live":
            self._worker_live(wav_path, stop_event, sample_rate, channels, duration_sec, device, bit_depth, amplification)
            return
        self._worker_synthetic(wav_path, stop_event, sample_rate, channels, freq_hz, duration_sec, bit_depth, amplification)

    def _worker_live(
        self,
        wav_path: Path,
        stop_event: threading.Event,
        sample_rate: int,
        channels: int,
        duration_sec: float,
        device: str | int,
        bit_depth: int,
        amplification: float,
    ) -> None:
        if sd is None:
            raise RuntimeError("sounddevice is not installed")
        chunk = 1024
        start_monotonic = time.monotonic()
        frames_written = 0
        sample_width = 4 if int(bit_depth) == 32 else 2
        is_float32 = int(bit_depth) == 32
        amp = float(amplification)
        try:
            writer: Any
            if is_float32:
                writer = _Float32WavWriter(wav_path, channels, sample_rate)
            else:
                writer = wave.open(str(wav_path), "wb")
            with writer as wf:
                if not is_float32:
                    wf.setnchannels(channels)
                    wf.setsampwidth(sample_width)
                    wf.setframerate(sample_rate)
                # Always capture as float32 numpy arrays — more reliable across
                # USB audio devices on macOS than RawInputStream with dtype conversion.
                stream_kwargs: dict[str, Any] = {
                    "samplerate": sample_rate,
                    "blocksize": chunk,
                    "channels": channels,
                    "dtype": "float32",
                }
                if device:
                    stream_kwargs["device"] = device
                with sd.InputStream(**stream_kwargs) as stream:
                    while not stop_event.is_set():
                        if duration_sec > 0 and (time.monotonic() - start_monotonic) >= duration_sec:
                            break
                        # data: numpy float32 array, shape (chunk, channels), range [-1.0, 1.0]
                        data, _overflowed = stream.read(chunk)
                        boosted = (data * amp).astype(np.float32)
                        if is_float32:
                            # Float32 WAV supports values outside ±1.0 — do NOT clip.
                            # Players normalise on playback; clipping here causes severe distortion.
                            frame_bytes = boosted.astype("<f4").tobytes()
                        else:
                            frame_bytes = (np.clip(boosted, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
                        wf.writeframesraw(frame_bytes)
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
        bit_depth: int,
        amplification: float,
    ) -> None:
        chunk = 1024
        amp = 0.22
        start_monotonic = time.monotonic()
        phase = 0.0
        phase_step = (2.0 * math.pi * float(freq_hz)) / float(sample_rate)
        frames_written = 0
        sample_width = 4 if int(bit_depth) == 32 else 2
        is_float32 = int(bit_depth) == 32
        try:
            writer: Any
            if is_float32:
                writer = _Float32WavWriter(wav_path, channels, sample_rate)
            else:
                writer = wave.open(str(wav_path), "wb")
            with writer as wf:
                if not is_float32:
                    wf.setnchannels(channels)
                    wf.setsampwidth(sample_width)
                    wf.setframerate(sample_rate)
                while not stop_event.is_set():
                    if duration_sec > 0 and (time.monotonic() - start_monotonic) >= duration_sec:
                        break
                    buf = bytearray()
                    for _ in range(chunk):
                        y = (amp * math.sin(phase) + (random.random() - 0.5) * 0.02) * float(amplification)
                        phase += phase_step
                        if phase > (2.0 * math.pi):
                            phase -= 2.0 * math.pi
                        if is_float32:
                            # 32-bit float format
                            f = float(y)
                            for _ch in range(channels):
                                buf += struct.pack("<f", f)
                        else:
                            # 16-bit integer format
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
