# v4

`v4` is the next research and methods tool after `v3`.

`v4` should be treated as an architectural extension of the existing BB Sound work, not as an unrelated reset. The working direction is to preserve stable core behavior while introducing a modular analysis and experimentation framework.

`v4` is now partly runnable:
- FastAPI backend
- minimal browser UI for `Recorder`, `Sound Explorer`, and `Analyse`
- local metadata/state storage

The purpose of `v4` is to define a single research-oriented application with:
- `Recorder` UI
- `Sound Explorer` UI
- `Analyse` UI
- one backend for recordings, events, labels, descriptions, and imported examples
- a modular analysis framework with reproducible pipelines and experiments

Primary document:
- `docs/V4_ENVIRONMENT_SPEC.md`

Supporting documents:
- `docs/V4_DATA_MODEL.md`
- `docs/V4_BACKEND_API.md`
- `docs/ANALYSIS_FRAMEWORK.md`
- `docs/V4_CONTRACT_VERSIONING.md`

Current rule:
- `v3` remains the active implementation base
- `v4` is where the next research-tool contract is defined before code moves
- strict architectural discipline is the default; exploration belongs inside explicit experiment paths

## Current runnable scope

Working now:
- import external WAV files
- list sources
- create classes
- create and edit events with class, description, notes, and tags
- generate and play saved event clips
- create simple saved analysis runs
- open local UI at:
  - `/recorder`
  - `/sound-explorer`
  - `/analyse`

Not implemented yet:
- live recording
- waveform/spectrogram canvas
- advanced analysis UI

## Start locally

Bootstrap and start:

```bash
cd /Users/rolvmnilsen/Dev/sound/v4
make bootstrap
make start
```

Status check:

```bash
make status
```

Optional environment variables:
- `V4_DATA_ROOT` to override local data root (default from scripts: `./state`)
- `V4_PYTHON_BIN` to choose Python executable for `make start`

Then open:

```text
http://127.0.0.1:7060/recorder
http://127.0.0.1:7060/sound-explorer
http://127.0.0.1:7060/analyse
```

## Data storage

Runtime data is stored outside the repo root.

Current default:

```text
/Volumes/DataRmn/sound/v4/state
```

This includes:
- recordings
- imported audio
- event clips
- analysis outputs
- sqlite metadata database
- schedules and recorder session state

Override if needed with:

```bash
V4_DATA_ROOT=/some/other/path V4_PYTHON_BIN=python3 make start
```
