# v4

`v4` is the next research and methods tool after `v3`.

`v4` is now partly runnable:
- FastAPI backend
- minimal browser UI for `Recorder`, `Sound Explorer`, and `Analyse`
- local metadata/state storage

The purpose of `v4` is to define a single research-oriented application with:
- `Recorder` UI
- `Sound Explorer` UI
- `Analyse` UI
- one backend for recordings, events, labels, descriptions, and imported examples

Primary document:
- `docs/V4_ENVIRONMENT_SPEC.md`

Supporting documents:
- `docs/V4_DATA_MODEL.md`
- `docs/V4_BACKEND_API.md`

Current rule:
- `v3` remains the active implementation base
- `v4` is where the next research-tool contract is defined before code moves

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

Current pragmatic command using the existing `v3` virtualenv:

```bash
cd /Users/rolvmnilsen/Dev/sound/v4
../Sound_rec_rpi/v3/.venv/bin/python -m app.main
```

Then open:

```text
http://127.0.0.1:7060/recorder
http://127.0.0.1:7060/sound-explorer
http://127.0.0.1:7060/analyse
```
