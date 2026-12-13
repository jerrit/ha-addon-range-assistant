<p align="center">
  <img src="range_assistant/icon.png" alt="Range Assistant logo" width="112" height="112">
</p>

# Range Assistant

[![CI](https://github.com/jerrit/ha-addon-range-assistant/actions/workflows/ci.yml/badge.svg)](https://github.com/jerrit/ha-addon-range-assistant/actions/workflows/ci.yml)

Home Assistant add-on for documenting firearms and logging range days, with photos. The database, serial numbers, and photo files stay on the Home Assistant host under the add-on's `/data` directory. Nothing in the app calls out to the internet.

## Screenshots

Built for a phone in the Home Assistant companion app. These use demo data, not a real collection.

<table>
  <tr>
    <td align="center"><img src="docs/screenshots/range-mode.png" alt="Range Mode live session with equal magazine tiles and cartridge tap buttons" width="240"><br><sub>Range Mode (live count)</sub></td>
    <td align="center"><img src="docs/screenshots/session-start.png" alt="Starting a Range Mode session: pick guns and optional ammo" width="240"><br><sub>Start a session</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/screenshots/range-summary.png" alt="Dark Cease fire summary with rounds per gun, malfunctions and target photos" width="240"><br><sub>Cease fire summary</sub></td>
    <td align="center"><img src="docs/screenshots/home-light.png" alt="Home screen with round stats and a Needs attention list" width="240"><br><sub>Home with Needs attention</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/screenshots/share-editor.png" alt="Share editor with photo picker, styles, sizes and stat toggles" width="240"><br><sub>Share a range day</sub></td>
    <td align="center"><img src="docs/screenshots/share-card.png" alt="Generated share image: rounds per gun over a target photo" width="240"><br><sub>Share image (4:5)</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/screenshots/privacy-mode.png" alt="Privacy mode: serial shown as dots and the serial photo blurred" width="240"><br><sub>Privacy mode</sub></td>
    <td align="center"><img src="docs/screenshots/pin-lock.png" alt="Optional PIN lock screen with a keypad" width="240"><br><sub>Optional app PIN</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/screenshots/csv-import.png" alt="Spreadsheet import preview with add, skip, and problem rows" width="240"><br><sub>Import from a spreadsheet (preview)</sub></td>
    <td align="center"><img src="docs/screenshots/insurance-report.png" alt="Insurance report builder: pick guns and details" width="240"><br><sub>Insurance report builder</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/screenshots/maintenance.png" alt="Firearm cleanings and wear parts with round-count replacement meters" width="240"><br><sub>Cleanings and parts</sub></td>
    <td align="center"><img src="docs/screenshots/range-day-weather.png" alt="Range day form with weather filled from Home Assistant" width="240"><br><sub>Weather from Home Assistant</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/screenshots/home-dark.png" alt="Home screen, dark mode" width="240"><br><sub>Home (dark mode)</sub></td>
    <td align="center"><img src="docs/screenshots/firearm-detail.png" alt="Firearm detail with lifetime rounds, Adjust count, serials and magazines" width="240"><br><sub>Firearm detail</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/screenshots/firearm-accessories.png" alt="Firearm details with accessories rolled into the total value" width="240"><br><sub>Accessories and total value</sub></td>
    <td align="center"><img src="docs/screenshots/firearm-sold.png" alt="A firearm marked sold, with buyer and price" width="240"><br><sub>Sold firearm with status details</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/screenshots/accessories-dark.png" alt="Accessories grouped by kind with values" width="240"><br><sub>Accessories (dark mode)</sub></td>
    <td align="center"><img src="docs/screenshots/ammo-list.png" alt="Ammo inventory with rounds on hand and low-stock badges" width="240"><br><sub>Ammo inventory</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/screenshots/ammo-detail-dark.png" alt="Ammo line with on-hand count and history, dark mode" width="240"><br><sub>Ammo detail (dark mode)</sub></td>
    <td align="center"><img src="docs/screenshots/range-day-ammo.png" alt="Range day form with an ammo picker per firearm" width="240"><br><sub>Range day with ammo used</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/screenshots/firearms-dark.png" alt="Firearms list, dark mode" width="240"><br><sub>Firearms list (dark mode)</sub></td>
  </tr>
</table>

## Add this repository in Home Assistant

The add-on store only installs public repositories. This one is https://github.com/jerrit/ha-addon-range-assistant.

1. Copy `https://github.com/jerrit/ha-addon-range-assistant`.
2. In Home Assistant, open **Settings → Add-ons → Add-on store**.
3. Open the menu (⋮) in the top corner and choose **Repositories**.
4. Paste that GitHub URL and add it.
5. Refresh the store, find **Range Assistant**, and install it.
6. Start the add-on. It shows up in the sidebar with a target icon. Open that panel — that is the app. It is built for a phone in the Home Assistant companion app.

The add-on does not publish a host port. The sidebar panel is served through Home Assistant ingress, so it uses the same login as the rest of Home Assistant. Do not map port 8099 onto the host; that would expose serial numbers without Home Assistant's login. The app also refuses any connection that does not come from the ingress proxy (172.30.32.2), so other add-ons on the internal network cannot read it directly. Set `INGRESS_ONLY=0` to turn that off for local development.

amd64 (Home Assistant OS on generic x86-64) and aarch64 are both built.

## What is stored, and how backups work

Everything the app writes lives in `/data` on the add-on:

| Path | Contents |
| --- | --- |
| `/data/range_assistant.db` | SQLite database (firearms, serials, range days, licenses, locations) |
| `/data/files/` | Photos (location metadata removed on save) and PDFs |
| `/data/thumbs/` | Generated previews |
| `/data/backups/` | Automatic copies taken before a migration or a restore |
| `/data/options.json` | Add-on options, written by the Supervisor |

Home Assistant backups include an add-on's `/data` directory. A normal full backup or an add-on backup is enough to get the collection back, including photos and serials.

The app also makes its own safety copies:

- Before applying a database migration, it copies the current database into `/data/backups`.
- Before a zip restore, it copies the current database and photo files there too.

Those copies are inside `/data`, so they ride along with Home Assistant backups. Old copies are pruned to the most recent 30 so the disk does not fill up. The live database is never pruned.

Use **More → Download full backup** when you want a zip you can keep somewhere else. The zip contains `manifest.json`, `data.json`, and a `files/` folder with every photo. **Restore** replaces the collection currently in the add-on. A safety copy is written first. A zip that fails validation does not change the live data.

The insurance / theft report (PDF or printable HTML) includes photos, serial numbers, storage locations, and license numbers unless you leave them out in **More → Insurance report**. Treat that file like the physical records.

The optional app PIN lives in `/data/security.json`. It is part of Home Assistant backups of `/data` but not of the in-app zip.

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
docker run --rm -p 8099:8099 -v "$PWD/data:/data" -e MQTT_ENABLED=false -e INGRESS_ONLY=0 range-assistant
```

Home Assistant does not build the image itself. When the version in `range_assistant/config.yaml` changes on `main`, `.github/workflows/publish.yml` builds amd64 and aarch64 images and pushes them to `ghcr.io/jerrit/{arch}-addon-range_assistant:<version>`; `config.yaml` names that image, so an update is a download. Wait for that workflow to finish before updating in Home Assistant.

## Development and tests

CI runs the test suite on Python 3.12 and builds the add-on image for amd64 on every push and pull request to `main`.

From `range_assistant/`, with Python 3.12 and `pdftotext` (from `poppler-utils`) installed for the PDF tests:

```bash
python -m venv .venv
. .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest
```

The tests use a temporary data directory and need no network, no Home Assistant, and no broker. `requirements-dev.txt` adds pytest, httpx and pypdf to the add-on's own requirements. See [CONTRIBUTING.md](CONTRIBUTING.md) for the release checklist and the data-safety rules.

## Layout

```
repository.yaml          add-on repository index
range_assistant/         the add-on
  config.yaml            Supervisor config, ingress, options
  Dockerfile
  DOCS.md                shown in the add-on store
  app/                   FastAPI app and the phone UI
  tests/
```
