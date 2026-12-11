# Changelog

## 1.2.0

- **Ownership status** on every firearm: Owned, Sold, Transferred, Lost, or Stolen, with date, buyer or recipient, price, and notes. Status history is kept.
- Sold, transferred, lost, and stolen guns are hidden from the Firearms list by default (new filter chips), and left out of collection value, Needs attention, the insurance report, and per-gun MQTT sensors. Home shows how many are not counted.
- **Theft / loss report** PDF per firearm: serials and serial photos, status, description, purchase proof, attached accessories, all photos, and lines for the agency and case number. `api/theft-report.pdf?ids=…` bundles several.
- **Accessories** (More → Accessories): optics, lights, magazines and more, with serial, quantity, purchase details, and value. Attach to a firearm, move between firearms with history, and their value rolls into the firearm and collection totals.
- The app's CSS and JavaScript now reload after each update instead of using a cached copy.
- Database schema 4 (adds status, status history, accessories, and accessory moves). The database is copied to `/data/backups` before the upgrade. Backups include the new data; older backup zips still restore (every gun comes back as Owned).

## 1.1.0

- **Ammo inventory** (More → Ammo, also linked from the Range tab): caliber, brand, load, cost per round, storage location, and a low-stock alert. Add rounds, record a count, and see the full history.
- Range days can say which ammo each firearm used. Those rounds come off the inventory, and go back automatically when you edit or delete the range day.
- **Needs attention** on Home: cleaning due, licenses expiring, low ammo, then firearms missing a serial, photo, value, or receipt.
- New photos have GPS location and camera metadata removed when saved, without re-encoding JPEG, PNG, or WebP.
- More → Photo location data: a one-time, opt-in cleanup for photos saved by 1.0.x. Originals are copied to `/data/backups/location-originals-…` and verified first.
- MQTT: `sensor.ra_ammo_<id>_quantity`, `binary_sensor.ra_ammo_<id>_low_stock`, `sensor.ra_needs_attention`, `sensor.ra_ammo_on_hand`. No cost or storage location is published.
- Database schema 3 (adds ammo tables and an optional ammo link on range-day rows). The database is copied to `/data/backups` before the upgrade. Backups now include ammo; 1.0.x backup zips still restore.

## 1.0.2

- Show the Range Assistant logo in the app header, and use it as the favicon and home-screen icon.
- Accent colors taken from the logo: blue gradient buttons and + button, highlighted active tab, tinted stat cards, accent bars on section titles, and stronger focus rings. Works in light and dark mode.
- The version shown on the More page now matches the add-on version (it still said 1.0.0).

## 1.0.1

- Fix install failing on Home Assistant with "apt-get: not found" by pinning the Debian Python base image.

## 1.0.0

- Firearms with make, model, caliber, type, purchase details, value, and notes
- Prominent serial number, a dedicated serial photo, and extra serialized parts
- Multiple photos, receipts, and documents per firearm
- Storage locations, filtering, and location history
- Range days with per-gun round steppers and target photos
- Cleaning log and a per-gun round interval. Rounds after a cleaning count, including later the same day. Range days and cleanings store a time; older date-only rows keep their date and use log order on that day.
- Carry licenses and similar documents, with expiration sensors
- Full zip export and restore, plus a printable collection report
- Optional MQTT discovery. Serials and license numbers stay off the broker
