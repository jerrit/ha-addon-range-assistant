# Changelog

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
