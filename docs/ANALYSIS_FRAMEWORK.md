# v4 Analysis Framework

## Position

`v4` is an architectural extension of the existing BB Sound codebase.

It should not be treated as a reset or as a loose collection of one-off research scripts.

Short form:

`BB Sound Analysis Framework = stable core + modular pipeline and experimentation layer`

## Objectives

- Build a library of independent analysis modules
- Support multiple parallel analysis pipelines
- Enable statistical and ML-based methods side-by-side
- Allow flexible recombination of modules
- Support parameter experimentation and sweeps
- Maintain compatibility with future real-time and gateway deployment

## Planned Structure

- `core/`
  - stable functionality and production-aligned contracts
- `modules/`
  - preprocessing
  - feature extraction
  - event detection
  - ML models
  - fusion modules
- `pipelines/`
  - YAML-configured pipeline definitions
- `sandbox/`
  - CLI-first experiment runner
- `experiments/`
  - reproducible runs with stored configs, parameters, outputs, and metadata

## Design Principles

- Deterministic module interfaces
- Config-driven pipeline composition
- CLI-first, not notebook-first
- Reproducible experiments
- Clear separation between research and production paths
- Future real-time compatibility as a standing constraint

## Analysis Strategy

The framework is expected to support:

- Multiple parallel analysis paths
- Statistical methods such as FFT, MFCC, and spectral statistics
- Event detection modules
- ML-based classifiers and anomaly detectors
- Fusion of independent signals later in the pipeline

The sandbox should support:

- Rapid experimentation
- Module reordering
- Parameter variation
- Logging of pipeline definitions and outputs

## Codex Working Contract

When changing `v4`, follow these premises:

1. Treat the repository as architecture-first.
2. Preserve a strict separation between stable code and experimental code.
3. Introduce new analysis functionality as modules, not ad hoc scripts.
4. Prefer deterministic and explicit module interfaces.
5. Prefer config-driven pipeline composition over hardcoded orchestration.
6. Keep `sandbox/` exploratory, but require it to use official module and pipeline interfaces.
7. Keep experiments reproducible by logging config, parameters, outputs, and metadata.
8. Reject convenience shortcuts if they weaken architectural clarity in stable paths.
9. Favor extensibility, traceability, and future gateway compatibility.
10. Default to strict architectural discipline, with bounded exploration inside experimental areas.
