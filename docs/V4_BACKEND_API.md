# v4 Backend API

## Purpose

This document defines the first backend API surface for the `v4` research tool.

It is intentionally narrow.
The goal is to support the first usable workflow end to end:
- record or import audio
- browse it in UI
- mark interval
- save event with class and description
- reopen event and run analysis

## API style

- JSON request/response by default
- media endpoints may return WAV or other binary payloads
- ids are opaque strings
- timestamps are UTC ISO 8601 strings

Base prefix:
- `/api/v1`

## Health

### `GET /api/v1/health`

Purpose:
- basic backend readiness

Response:

```json
{
  "ok": true,
  "service": "v4-research-tool",
  "time": "2026-03-11T10:30:00Z",
  "contract_versions": {
    "feature_schema_version": "v1",
    "extractor_hash": "pending",
    "taxonomy_version": "v1",
    "model_version": "v0"
  }
}
```

### `GET /api/v1/contracts/version`

Purpose:
- fetch active backend contract versions

## Recordings

### `GET /api/v1/recordings`

Purpose:
- list recordings

Query params:
- `page`
- `page_size`
- `search`

### `POST /api/v1/recordings/start`

Purpose:
- start a recording session

Request:

```json
{
  "source_label": "AudioMoth",
  "session_label": "desk_test_01"
}
```

### `POST /api/v1/recordings/stop`

Purpose:
- stop the active recording session

Response:
- returns created `Recording` and linked `AudioSource`

### `GET /api/v1/recordings/{recording_id}`

Purpose:
- fetch one recording

## Imports

### `POST /api/v1/imports`

Purpose:
- import one external audio file into backend-managed state

Request:

```json
{
  "path": "/absolute/path/to/example.wav",
  "origin_type": "external_example",
  "origin_label": "manual reference import",
  "notes": "Used for chair-drag method tuning."
}
```

Response:
- returns created `ImportedSource` and linked `AudioSource`

### `GET /api/v1/imports`

Purpose:
- list imported sources

Query params:
- `page`
- `page_size`
- `origin_type`
- `search`

### `GET /api/v1/imports/{import_id}`

Purpose:
- fetch one imported source

## Sources

### `GET /api/v1/sources`

Purpose:
- list all audio sources regardless of origin

Query params:
- `source_kind`
- `page`
- `page_size`
- `search`

### `GET /api/v1/sources/{source_id}`

Purpose:
- fetch one unified audio source object

### `GET /api/v1/sources/{source_id}/audio`

Purpose:
- stream the full audio file

### `GET /api/v1/sources/{source_id}/audio_segment`

Purpose:
- stream a selected interval from a source

Query params:
- `start_sec`
- `end_sec`

## Events

### `GET /api/v1/events`

Purpose:
- list and filter saved events

Query params:
- `source_id`
- `class_id`
- `status`
- `search`
- `page`
- `page_size`

### `POST /api/v1/events`

Purpose:
- create a new event from a source interval

Request:

```json
{
  "source_id": "src_01HZX2J4P1Y0W6D3A9Q7B2F5CM",
  "start_sec": 1.28,
  "end_sec": 1.74,
  "class_id": "chair_drag",
  "description": "Short scrape with abrupt stop.",
  "tags": ["furniture", "friction"],
  "notes": "Created from Sound Explorer selection."
}
```

Behavior:
- validates interval
- creates `Event`
- may create `event_clip` artifact immediately

### `GET /api/v1/events/{event_id}`

Purpose:
- fetch one event with source and artifact context

### `PATCH /api/v1/events/{event_id}`

Purpose:
- update editable event fields

Editable fields:
- `class_id`
- `description`
- `tags`
- `notes`
- `status`

### `DELETE /api/v1/events/{event_id}`

Purpose:
- delete event metadata

Rule:
- clip artifact deletion policy must be explicit in implementation

### `GET /api/v1/events/{event_id}/audio_segment`

Purpose:
- play event segment from source audio

### `GET /api/v1/events/{event_id}/clip`

Purpose:
- play saved derived clip if one exists

## Classes

### `GET /api/v1/classes`

Purpose:
- list available classes

### `POST /api/v1/classes`

Purpose:
- create a class

Request:

```json
{
  "class_id": "chair_drag",
  "name": "Chair Drag",
  "description": "Friction-based furniture movement across floor."
}
```

### `PATCH /api/v1/classes/{class_id}`

Purpose:
- update class metadata

Editable fields:
- `name`
- `description`
- `active`

## Analysis

### `GET /api/v1/analysis/runs`

Purpose:
- list saved analysis runs

Query params:
- `method`
- `status`
- `page`
- `page_size`

### `POST /api/v1/analysis/runs`

Purpose:
- create a new analysis run

Request:

```json
{
  "method": "pca_review",
  "source_ids": ["src_01HZX2J4P1Y0W6D3A9Q7B2F5CM"],
  "event_ids": ["evt_01HZX2T2J6YP0M3M2H2Q5R7M9A"],
  "parameters": {
    "max_freq_hz": 12000,
    "fft_step_ms": 5.333
  },
  "notes": "Inspecting friction event cluster.",
  "feature_schema_version": "v1",
  "extractor_hash": "pending",
  "taxonomy_version": "v1",
  "model_version": "v0"
}
```

Behavior:
- persists `AnalysisRun`
- optionally executes immediately
- validates contract version fields against active backend versions
- returns `409 incompatible_contract` on mismatch

### `GET /api/v1/analysis/runs/{analysis_id}`

Purpose:
- fetch one analysis run and its outputs

### `GET /api/v1/analysis/runs/{analysis_id}/artifacts`

Purpose:
- list derived outputs for one run

## Response envelopes

The API can stay simple.
First version may return plain objects and lists directly.

Where pagination is used, preferred shape is:

```json
{
  "items": [],
  "paging": {
    "page": 1,
    "page_size": 25,
    "total": 0,
    "pages": 1
  }
}
```

## Error model

Preferred first-version error response:

```json
{
  "error": "validation_error",
  "message": "end_sec must be greater than start_sec"
}
```

Suggested error codes:
- `validation_error`
- `not_found`
- `conflict`
- `unsupported_media`
- `io_error`
- `analysis_failed`

## First implementation priority

Implement in this order:

1. `GET /api/v1/health`
2. `POST /api/v1/imports`
3. `GET /api/v1/sources`
4. `GET /api/v1/sources/{source_id}/audio_segment`
5. `POST /api/v1/events`
6. `GET /api/v1/events`
7. `GET /api/v1/events/{event_id}`
8. `PATCH /api/v1/events/{event_id}`
9. `GET /api/v1/classes`
10. `POST /api/v1/classes`

That sequence is enough to make imported-example workflow and Sound Explorer event saving real before recorder integration is finished.
