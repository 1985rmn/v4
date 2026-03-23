# v4 Contract Versioning

## Purpose

v4 keeps explicit contract versions for analysis inputs and outputs so method runs are reproducible and comparable.

Active version keys:
- `feature_schema_version`
- `extractor_hash`
- `taxonomy_version`
- `model_version`

## Source of truth

The active contract versions are stored in:

- `config/versions.json`

Default values:

```json
{
  "feature_schema_version": "v1",
  "extractor_hash": "pending",
  "taxonomy_version": "v1",
  "model_version": "v0"
}
```

## Validation rule for analysis runs

When creating an analysis run (`POST /api/v1/analysis/runs`):

- If contract fields are omitted, backend applies active values from `config/versions.json`.
- If contract fields are provided, all provided values must match active values.
- On mismatch, backend returns `409 incompatible_contract` with per-field details.

This prevents accidental mixing of incompatible method outputs in the same v4 catalog.

## Runtime visibility

Current active contract versions are available from:

- `GET /api/v1/health`
- `GET /api/v1/contracts/version`

## Update workflow

1. Decide if change is backward-compatible.
2. If not, bump relevant key(s) in `config/versions.json`.
3. Document reason and migration impact in method notes.
4. Run new analyses under the updated contract versions.
