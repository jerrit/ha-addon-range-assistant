# Range Assistant

Home Assistant add-on for documenting firearms and logging range days, with photos. The database, serial numbers, and photo files stay on the Home Assistant host under the add-on's `/data` directory. Nothing in the app calls out to the internet.

![Range Assistant](range_assistant/logo.png)

## Add this repository in Home Assistant

The add-on store only installs repositories that are public. After this repo is public on GitHub:

1. Copy the repository URL, for example `https://github.com/jerrit-pruyn/range-assistant`. Use the real public URL if the name is different.
2. In Home Assistant, open **Settings → Add-ons → Add-on store**.
3. Open the menu (⋮) in the top corner and choose **Repositories**.
4. Paste the GitHub URL and add it.
5. Refresh the store, find **Range Assistant**, and install it.
6. Start the add-on. It shows up in the sidebar with a target icon. Open that panel — that is the app. It is built for a phone in the Home Assistant companion app.

The add-on does not publish a host port. The sidebar panel is served through Home Assistant ingress, so it uses the same login as the rest of Home Assistant. Do not map port 8099 onto the host; that would expose serial numbers without Home Assistant's login.

amd64 (Home Assistant OS on generic x86-64) and aarch64 are both built.

## What is stored, and how backups work

Everything the app writes lives in `/data` on the add-on:

| Path | Contents |
| --- | --- |
| `/data/range_assistant.db` | SQLite database (firearms, serials, range days, licenses, locations) |
| `/data/files/` | Original photos and PDFs, unchanged |
| `/data/thumbs/` | Generated previews |
| `/data/backups/` | Automatic copies taken before a migration or a restore |
| `/data/options.json` | Add-on options, written by the Supervisor |

Home Assistant backups include an add-on's `/data` directory. A normal full backup or an add-on backup is enough to get the collection back, including photos and serials.

The app also makes its own safety copies:

- Before applying a database migration, it copies the current database into `/data/backups`.
- Before a zip restore, it copies the current database and photo files there too.

Those copies are inside `/data`, so they ride along with Home Assistant backups. Old copies are pruned to the most recent 30 so the disk does not fill up. The live database is never pruned.

Use **More → Download full backup** when you want a zip you can keep somewhere else. The zip contains `manifest.json`, `data.json`, and a `files/` folder with every photo. **Restore** replaces the collection currently in the add-on. A safety copy is written first. A zip that fails validation does not change the live data.

The insurance / theft report (PDF or printable HTML) includes photos, serial numbers, storage locations, and license numbers. Treat that file like the physical records.

## MQTT

MQTT is optional and on by default. Leave the host empty to use the Mosquitto add-on through the Supervisor services API when it is installed. Set a host if the broker lives somewhere else on the network.

Serial numbers, license numbers, holder names, notes, and per-gun storage locations are not published. A per-location gun count is published, and that sensor's name is the location name. See [range_assistant/DOCS.md](range_assistant/DOCS.md) for the entity list and a cleaning-due automation.

## Run it locally

From `range_assistant/`, with Python 3.12:

```bash
python -m venv .venv
. .venv/bin/activate
pip install -r requirements-dev.txt
DATA_DIR=./data MQTT_ENABLED=false python -m uvicorn app.main:app --host 0.0.0.0 --port 8099
```

Open `http://127.0.0.1:8099/`. Tests:

```bash
pytest
```

Build the add-on image (the Dockerfile defaults to `python:3.12-slim-bookworm`, so no build-arg is required):

```bash
docker build -t range-assistant range_assistant
docker run --rm -p 8099:8099 -v "$PWD/data:/data" -e MQTT_ENABLED=false range-assistant
```

Home Assistant's builder still passes `BUILD_FROM` from `build.yaml` for amd64 and aarch64.

## Layout

```
repository.yaml          add-on repository index
range_assistant/         the add-on
  config.yaml            Supervisor config, ingress, options
  Dockerfile
  build.yaml
  DOCS.md                shown in the add-on store
  app/                   FastAPI app and the phone UI
  tests/
```
