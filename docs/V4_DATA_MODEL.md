# v4 Data Model

## Purpose

This document defines the first concrete backend data contract for `v4`.

The goal is to make these workflows implementable without redesign during coding:
- create recordings
- import external example audio
- mark and save events
- classify and describe events
- run and persist analysis outputs

## Design rules

- every persisted entity has a stable id
- every event points to exactly one source audio item
- source audio may be recorded internally or imported externally
- event intervals are inclusive of context but stored as explicit `start_sec` and `end_sec`
- free-text description is first-class, not an afterthought
- provenance is required for imported material

## Entity overview

Core entities:
- `AudioSource`
- `Recording`
- `ImportedSource`
- `Event`
- `ClassDefinition`
- `AnalysisRun`
- `DerivedArtifact`

Relationship summary:
- `Recording` and `ImportedSource` are concrete source types
- both map into one shared `AudioSource` identity space
- `Event` references one `AudioSource`
- `AnalysisRun` references one or more `AudioSource` ids and optionally `Event` ids
- `DerivedArtifact` references an `AnalysisRun`, an `Event`, or an `AudioSource`

## Common field conventions

### Ids

Suggested id prefixes:
- `src_...` for audio sources
- `rec_...` for recordings
- `imp_...` for imported sources
- `evt_...` for events
- `cls_...` for classes
- `ana_...` for analysis runs
- `art_...` for derived artifacts

Ids must be opaque strings from the API perspective.

### Timestamps

All stored timestamps should use UTC ISO 8601 strings.

Examples:
- `2026-03-11T10:15:32Z`
- `2026-03-11T10:15:32.118Z`

### Paths

Stored paths should be backend-managed local paths.
The UI should never assume raw filesystem paths as its contract.

## AudioSource

Purpose:
- provide one shared identity for any audio that can be explored or analyzed

Required fields:
- `source_id`
- `source_kind`
- `filename`
- `storage_path`
- `created_at`
- `duration_sec`
- `sample_rate`
- `channels`
- `format`

Allowed `source_kind` values:
- `recording`
- `imported`

Recommended fields:
- `sha256`
- `file_size_bytes`
- `notes`

Example:

```json
{
  "source_id": "src_01HZX2J4P1Y0W6D3A9Q7B2F5CM",
  "source_kind": "imported",
  "filename": "chair_drag_01.wav",
  "storage_path": "state/imports/audio/chair_drag_01.wav",
  "created_at": "2026-03-11T10:15:32Z",
  "duration_sec": 3.42,
  "sample_rate": 48000,
  "channels": 1,
  "format": "wav"
}
```

## Recording

Purpose:
- capture metadata specific to internally recorded audio

Required fields:
- `recording_id`
- `source_id`
- `started_at`
- `ended_at`
- `source_type`
- `source_label`

Allowed `source_type` values:
- `live_input`
- `device_capture`
- `simulated_capture`

Recommended fields:
- `device_id`
- `device_name`
- `session_label`

## ImportedSource

Purpose:
- store metadata specific to externally imported audio

Required fields:
- `import_id`
- `source_id`
- `imported_at`
- `origin_type`
- `origin_label`

Allowed `origin_type` values:
- `external_example`
- `reference_dataset`
- `manual_upload`
- `field_copy`

Recommended fields:
- `source_original_path`
- `copyright_notes`
- `import_notes`
- `import_batch_id`

## Event

Purpose:
- represent a labeled or unlabeled time interval on one source audio item

Required fields:
- `event_id`
- `source_id`
- `start_sec`
- `end_sec`
- `duration_sec`
- `created_at`
- `updated_at`

Required annotation fields:
- `class_id`
- `description`

Required collection fields:
- `tags`

Recommended fields:
- `title`
- `notes`
- `annotator`
- `confidence`
- `clip_artifact_id`
- `analysis_refs`
- `status`

Rules:
- `end_sec` must be greater than `start_sec`
- `duration_sec` must equal `end_sec - start_sec` within rounding tolerance
- `description` may be empty in an initial draft only if `status=draft`
- `class_id` may be `unclassified` for early save flow

Suggested `status` values:
- `draft`
- `reviewed`
- `locked`

Example:

```json
{
  "event_id": "evt_01HZX2T2J6YP0M3M2H2Q5R7M9A",
  "source_id": "src_01HZX2J4P1Y0W6D3A9Q7B2F5CM",
  "start_sec": 1.28,
  "end_sec": 1.74,
  "duration_sec": 0.46,
  "class_id": "chair_drag",
  "description": "Short scrape with rising friction tone and abrupt stop.",
  "tags": ["furniture", "indoor", "friction"],
  "created_at": "2026-03-11T10:20:45Z",
  "updated_at": "2026-03-11T10:20:45Z",
  "status": "reviewed"
}
```

## ClassDefinition

Purpose:
- define available classification targets for event annotation

Required fields:
- `class_id`
- `name`
- `description`
- `created_at`
- `active`

Recommended fields:
- `parent_class_id`
- `synonyms`
- `example_event_ids`
- `color`

Rules:
- `class_id` must be stable and machine-safe
- `name` is the human-readable label
- inactive classes remain valid for historical records

## AnalysisRun

Purpose:
- persist a method-oriented analytical pass

Required fields:
- `analysis_id`
- `method`
- `source_ids`
- `created_at`
- `parameters`
- `status`

Recommended fields:
- `event_ids`
- `summary`
- `output_artifact_ids`
- `notes`
- `completed_at`

Allowed `status` values:
- `queued`
- `running`
- `completed`
- `failed`
- `cancelled`

Examples of `method`:
- `pca_review`
- `spectrogram_scan`
- `event_comparison`
- `feature_export`

## DerivedArtifact

Purpose:
- represent any saved output file produced by event creation or analysis

Required fields:
- `artifact_id`
- `artifact_kind`
- `storage_path`
- `created_at`

Recommended fields:
- `source_id`
- `event_id`
- `analysis_id`
- `mime_type`
- `metadata`

Allowed `artifact_kind` values:
- `event_clip`
- `analysis_plot`
- `analysis_table`
- `analysis_audio_render`
- `dataset_export`

## First persistence recommendation

For the first runnable `v4` slice, this is the pragmatic baseline:

- one lightweight database for metadata and queryable entities
- filesystem storage for WAV files and derived artifacts

Suggested split:
- database:
  - `audio_sources`
  - `recordings`
  - `imports`
  - `events`
  - `class_definitions`
  - `analysis_runs`
  - `derived_artifacts`
- filesystem:
  - recorded WAV files
  - imported WAV files
  - extracted clips
  - saved analysis outputs

This is materially better than pure JSONL once event editing, filtering, and imported-example lookup become normal workflow.

## First vertical slice constraints

The first thin implementation slice only needs to support:

1. register or create an `AudioSource`
2. open it in `Sound Explorer`
3. select interval
4. save `Event` with `class_id`, `description`, and optional tags
5. generate one `DerivedArtifact` clip for that event
6. reopen and edit the event later
