from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ImportAudioInput(BaseModel):
    path: str
    origin_type: str = "external_example"
    origin_label: str = "manual import"
    notes: str = ""


class EventCreateInput(BaseModel):
    source_id: str
    start_sec: float
    end_sec: float
    class_id: str = "unclassified"
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    notes: str = ""
    status: str = "draft"


class EventUpdateInput(BaseModel):
    class_id: str | None = None
    description: str | None = None
    tags: list[str] | None = None
    notes: str | None = None
    status: str | None = None


class ClassCreateInput(BaseModel):
    class_id: str
    name: str
    description: str = ""


class ClassUpdateInput(BaseModel):
    name: str | None = None
    description: str | None = None
    active: bool | None = None


class AnalysisRunCreateInput(BaseModel):
    method: str
    source_ids: list[str] = Field(default_factory=list)
    event_ids: list[str] = Field(default_factory=list)
    parameters: dict[str, Any] = Field(default_factory=dict)
    notes: str = ""
    feature_schema_version: str = ""
    extractor_hash: str = ""
    taxonomy_version: str = ""
    model_version: str = ""


class RecordStartInput(BaseModel):
    duration_sec: float = 10.0
    label: str = "record"
    source: str = "live"
    device: str = ""
    sample_rate: int = 48000
    channels: int = 1
    freq_hz: float = 440.0
    bit_depth: int = 16
    amplification: float = 1.0


class RecordingRenameInput(BaseModel):
    name: str


class ScheduleCreateInput(BaseModel):
    name: str = "scheduled-recording"
    label: str = "scheduled-recording"
    start_at_utc: str = ""
    end_at_utc: str = ""
    repeat: str = "once"
    duration_sec: float = 10.0
    source: str = "live"
    device: str = ""
    sample_rate: int = 48000
    channels: int = 1
    freq_hz: float = 440.0
    bit_depth: int = 16
    amplification: float = 1.0
    enabled: bool = True
