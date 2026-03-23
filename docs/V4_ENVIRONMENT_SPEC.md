# v4 Environment Specification

## Purpose

`v4` defines the runtime model for a research and methods tool for sound work.

`v4` is not a distributed edge/hub architecture.
It is a single application intended for:
- recording
- exploratory sound inspection
- analysis
- manual event curation
- import of external example material

The goal is to support method development, labeling, and iterative research work
without introducing a separate edge variant at this stage.

## Primary goals

`v4` must:
- provide three first-class UI surfaces:
  - `Recorder`
  - `Sound Explorer`
  - `Analyse`
- provide one backend with durable storage for sound events and annotations
- allow imported external examples to live alongside internally recorded material
- support classification, free-text description, and later method iteration
- stay local-first and simple enough for rapid research workflow changes

## Non-goals

`v4` is not:
- a split edge/hub deployment model
- a cloud-first system
- a replacement for careful method work with rigid automation
- a promise to finalize model-training architecture yet

## Audio Hardware Requirements

### Supported Audio Input Devices

`v4` supports any audio input device compatible with PortAudio via `sounddevice`.

#### Sensibel Aurora Development Kit

The primary supported device for this instance:

- **Device**: Sensibel Aurora dev board with dual microphone array
- **Sample Rate**: 48 kHz
- **Bit Depth**: 32-bit floating point
- **Channels**: 2 (stereo dual-microphone input)
- **Audio Format**: WAV files with 32-bit float samples

#### Recording Capabilities

- **Default Sample Rate**: 48 kHz (configurable via API)
- **Supported Bit Depths**: 
  - 16-bit signed integer (legacy)
  - 32-bit floating point (recommended for Aurora)
- **Multi-channel Support**: Configurable 1-N channels (dual microphones recommended)
- **Scheduled Recording**: Optional periodic background recording with defined duration

#### Audio Data Pipeline

- Live capture via `sounddevice` (PortAudio)
- Direct WAV file encoding with proper headers
- Metadata preservation: sample rate, channels, bit depth, timestamps
- Support for mono downmixing in analysis workflows

## Environment invariants

These rules apply to the whole `v4` application.

### Runtime invariants

- one backend owns the canonical state
- the three UI surfaces are clients of that backend
- local files may be imported, but backend state remains the source of truth
- recordings, event clips, and imported examples must be addressable by stable ids

### State invariants

- runtime state must be outside source directories
- test/reference data must be separate from durable research state
- every saved event must be traceable to its source audio and time interval
- every imported example must keep provenance metadata
- no environment may rely on hidden manual state edits as part of normal operation

### UI invariants

- `Recorder` owns capture control and recording inventory
- `Sound Explorer` owns detailed waveform/spectrogram exploration and event marking
- `Analyse` owns deeper analytical views, comparison, and method outputs
- event editing must not be trapped inside only one surface if the workflow needs reuse

## Required top-level layout

`v4` should converge on this separation:

- `app/`
  - backend application
  - API routes
  - services
- `ui/`
  - recorder UI
  - sound explorer UI
  - analyse UI
- `shared/`
  - schemas
  - type definitions
  - shared validation rules
- `config/`
  - taxonomy
  - defaults
  - feature/method presets
- `state/`
  - durable local application state
- `artifacts/`
  - exported reports
  - derived models
  - generated datasets
- `testdata/`
  - reference WAVs
  - fixture examples
  - import test cases
- `docs/`
  - architecture
  - method notes
  - migration notes

## Product surfaces

### 1. Recorder

Purpose:
- start and stop recordings
- show recording status
- list saved recordings
- open recordings in `Sound Explorer` or `Analyse`

Required capabilities:
- manual recording
- optional scheduled recording later, but not required for first `v4` slice
- recording metadata capture:
  - recording id
  - filename
  - created time
  - duration
  - sample rate
  - channels
  - source/device info if known

### 2. Sound Explorer

Purpose:
- inspect sound files visually and aurally
- mark intervals
- create events
- assign classification and description
- attach clips and notes

Required capabilities:
- load internal recordings
- load imported external audio files
- waveform/spectrogram navigation
- interval selection
- playback of full file and selected segment
- save event from selected interval
- edit event class and description
- attach tags or notes

### 3. Analyse

Purpose:
- run deeper method-oriented inspection on one or more audio sources
- compare events, clips, and analytical outputs
- support iterative research workflows

Required capabilities:
- show derived analytical views such as PCA/spectrogram-oriented inspection
- compare selected events or files
- expose method parameters
- persist analysis outputs that matter for later review

## Backend specification

The backend is the canonical owner of:
- recordings
- imported sources
- events
- classes
- descriptions
- derived clips
- analysis runs
- saved analysis outputs

The backend must support both UI-driven actions and batch-oriented import.

## Core domain objects

### Recording

Represents audio created inside the tool.

Required fields:
- `recording_id`
- `path`
- `filename`
- `created_at`
- `duration_sec`
- `sample_rate`
- `channels`
- `source_type`
- `source_label`

### Imported source

Represents external audio brought into the tool.

Required fields:
- `source_id`
- `path`
- `filename`
- `imported_at`
- `origin_type`
- `origin_label`
- `notes`

Examples of `origin_type`:
- `external_example`
- `reference_dataset`
- `manual_upload`

### Event

Represents a time-bounded sound event derived from a recording or imported source.

Required fields:
- `event_id`
- `source_id`
- `source_kind`
- `start_sec`
- `end_sec`
- `duration_sec`
- `class_id`
- `description`
- `tags`
- `created_at`
- `updated_at`

Recommended fields:
- `confidence`
- `annotator`
- `notes`
- `clip_path`
- `analysis_refs`

### Class definition

Represents a usable classification label.

Required fields:
- `class_id`
- `name`
- `description`
- `created_at`
- `active`

### Analysis run

Represents a saved analytical pass or exploratory method run.

Required fields:
- `analysis_id`
- `source_ids`
- `method`
- `parameters`
- `created_at`
- `outputs`

## Required backend capabilities

### Recording API/service

Must support:
- start recording
- stop recording
- list recordings
- fetch recording metadata
- open audio segment for playback

### Import API/service

Must support:
- import one external audio file
- import a folder or batch later
- register provenance for imported material
- reject unsupported or unreadable files cleanly

### Event API/service

Must support:
- create event from interval
- update class
- update description
- update tags/notes
- delete event
- list/filter events
- fetch event detail

### Class API/service

Must support:
- list classes
- create class
- update class description
- deactivate class

### Analysis API/service

Must support:
- start analysis run against one or more sources
- save parameter set used
- persist meaningful outputs
- reload prior analysis runs

## Storage model

`v4` should use a simple local-first storage model first.

Suggested state layout:

- `state/recordings/`
  - recorded WAV files
- `state/imports/`
  - imported audio and import manifests
- `state/events/`
  - event records
  - derived clips
- `state/analysis/`
  - saved analysis runs
  - plots
  - exported summaries
- `state/catalog/`
  - class definitions
  - indexes

The exact persistence technology is still open:
- file-state can be acceptable for first slice
- a lightweight database is acceptable if it simplifies event/query workflows

The important rule is that the persistence layer must make event editing and
querying reliable.

## Local development specification

`v4` currently only needs one active environment profile: local research use.

Requirements:
- one documented bootstrap command
- one documented start command for backend + UIs
- one documented reset-state command
- reference WAV playback and analysis without external hardware

## Configuration model

`v4` should keep config small and explicit.

Required config categories:
- storage roots
- default audio settings
- class/taxonomy source
- method presets
- UI defaults
- analysis defaults

## Observability

The backend must define:
- health endpoints
- log locations
- a basic process ownership model
- counters or summaries useful for research workflow

Minimum required counters:
- recordings created
- imported sources created
- events created/edited/deleted
- analysis runs started/completed/failed
- derived clips generated

## Security and trust boundaries

`v4` is local-first, but still needs basic boundaries.

Required rules:
- imported files must be validated before registration
- destructive actions should be explicit in the UI
- saved event metadata must remain internally consistent after edits

## Migration from `v3`

`v3` remains the implementation base until `v4` has enough definition to absorb code safely.

Migration should happen in this order:

1. freeze the `v4` product scope as a single research tool
2. define canonical backend entities for recordings, imports, events, classes, and analyses
3. map existing `v3` Recorder, Sound Explorer, and Analysis code into those entities
4. remove edge/hub assumptions from the `v4` design
5. define first runnable `v4` local state model
6. only then begin code migration into a runnable `v4`

## Immediate decisions to make next

The next concrete `v4` decisions should be:

1. choose persistence approach for events and imported examples
2. define exact event schema and validation rules
3. define how imported external examples are copied, referenced, or normalized
4. define UI navigation between `Recorder`, `Sound Explorer`, and `Analyse`
5. define first thin vertical slice: record or import audio, mark interval, save classified event

## Exit criteria for the specification phase

`v4` is ready to move from specification to implementation when these are true:

- the three UI surfaces are scoped
- backend entities are explicit
- event save/edit/import workflows are explicit
- `v3` migration assumptions are clear
- at least one thin slice can be implemented without redesigning the data model during coding
