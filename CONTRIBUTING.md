# Contributing

Thanks for helping with Range Assistant. It stores serial numbers, values and photos, so changes must not put that data at risk.

## Run the tests

From `range_assistant/` with Python 3.12 (install `poppler-utils` for `pdftotext`, which one PDF test uses):

```bash
python -m venv .venv
. .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest
```

The tests use temporary directories, need no network and no Home Assistant, and never touch a real `/data`. GitHub Actions runs the same suite plus an amd64 image build on every push and pull request to `main`.

## Release checklist

1. Add a new migration in `app/db.py` for any schema change (see the data-safety rules below).
2. Bump the version in all four places, or run the bump script if you have it:
   - `range_assistant/config.yaml` (`version:`)
   - `range_assistant/Dockerfile` (`ARG BUILD_VERSION=`)
   - `range_assistant/app/settings.py` (`APP_VERSION`)
   - `range_assistant/tests/test_packaging.py` (the asserted version)
3. Add a `range_assistant/CHANGELOG.md` entry and update `range_assistant/DOCS.md` if the feature or options changed.
4. Run the full test suite, and build the image: `docker build -t range-assistant range_assistant`.
5. Keep the pinned base `FROM python:3.12-slim-bookworm`. Do not reintroduce `ARG BUILD_FROM`; Supervisor may pass an Alpine base, which this add-on ignores on purpose.
6. Keep static URLs relative, so the UI works behind Home Assistant ingress.
7. Push the release to a `release/<version>` branch first, wait for **Publish image** to go green, then push it to `main`. The version change in `config.yaml` starts **Publish image** (`.github/workflows/publish.yml`), which pushes `ghcr.io/jerrit/{arch}-addon-range_assistant:<version>` for amd64 and aarch64. Wait until it is green before updating in Home Assistant; until then the update can't download its image.

## Data-safety rules

- **Migrations back up first.** Every migration runs after the automatic `pre-migrate-v{N}` backup, and changes are additive and idempotent. Never drop or rewrite a column that holds user data.
- **Export and restore cover new data.** A new table or column must be added to the export (`TABLES`, `ADDED_TABLES`, `ADDED_COLUMNS`, `IMPORT_ORDER` in `app/repository.py`) and validated on import (`app/exporting.py`). Backups made by older versions must still restore, with sensible defaults for anything new.
- **MQTT never publishes** serial numbers, values, storage locations of a specific firearm, or notes. Counts and non-identifying summaries only.
- No real serial numbers or personal data in tests, fixtures, screenshots or seed data.
