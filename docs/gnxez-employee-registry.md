# GNXEZ employee registry panel

Odysseus can expose a mobile-friendly, authenticated, read-only view of the canonical GNXEZ registry at `/employees`.

## Source contract

Point `GNXEZ_REGISTRY_DIR` at a trusted checkout or read-only mount containing:

- `registry.yaml` — schema `3.0.0`, exactly 45 active identities;
- `model-policy.yaml` — dynamic Luna/Terra/Sol/local tiers;
- `runtime-index.json` — runtime resolution index matching the registry.

Optionally set `GNXEZ_REGISTRY_COMMIT` to the lowercase 40-character commit SHA used to create the snapshot. The value is audit metadata; Odysseus does not execute Git.

## Safety model

- source files are read with a 2 MiB limit each;
- no URL or user-supplied path is fetched;
- no credentials are read from the registry;
- invalid previews never replace the last valid in-memory snapshot;
- all page and API routes require an authenticated admin;
- no employee, hierarchy or policy mutation endpoint exists;
- `POST /api/employee-registry/sync-preview` validates only and returns `activated: false`.

## Native setup

```bash
GNXEZ_REGISTRY_DIR=/path/to/gnexz
GNXEZ_REGISTRY_COMMIT=<40-character-sha>
```

Restart Odysseus and open `/employees`.

## Docker setup

Mount the selected checkout read-only and point the environment variable at the container path:

```yaml
services:
  odysseus:
    environment:
      GNXEZ_REGISTRY_DIR: /data/gnxez-registry
      GNXEZ_REGISTRY_COMMIT: <40-character-sha>
    volumes:
      - /host/path/to/gnexz:/data/gnxez-registry:ro
```

Updating the checkout or mount does not silently activate a new snapshot. The current MVP loads at process startup; preview can be used to validate the source before a controlled restart.

## APIs

- `GET /api/employees`
- `GET /api/employees/{id}`
- `GET /api/employees/hierarchy`
- `GET /api/employee-projects`
- `GET /api/model-policy`
- `GET /api/employee-adapters/status`
- `GET /api/employee-registry/status`
- `POST /api/employee-registry/sync-preview`
