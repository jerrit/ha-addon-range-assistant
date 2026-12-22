# Changelog

## Unreleased

- **Shot timer and drills.** A start beep after a random delay, par beeps, shots and splits heard by the microphone (or tapped), and a drill library: Bill Drill, El Presidente, Dot Torture and your own drills. Runs save to the range day and the gun, with personal bests per gun and overall. Works offline in Range Mode. New tables `drills` and `drill_runs` (migration 15, with a backup first), included in export and restore; older backups still restore. New feature switch "Shot timer and drills" (on by default). Nothing is sent to MQTT.

## 1.13.0

- **Range Guide.** More → Range Guide: collapsible best-practices sections (before you go, at the range, after, safety and etiquette, a drill library, first trip with a new gun, bringing a new shooter) with subtle "In the app" callouts. Callouts for features you switched off are hidden.
- **Plan a range day.** Date, range, guns, goals and notes. Each tip and drill has an "Add to plan" button that adds an editable to-do. Plans list shows upcoming and past.
- **Packing checklist.** Every plan starts with the guide's packing list plus a "Pack" and a "Load mags" item for each planned gun. Check, add and remove items; it stays saved.
- **Range Mode.** If a plan exists for today (or tomorrow), the start screen shows its goals and to-dos, links to the checklist, and preselects its guns. The session is linked to the plan, and the plan is marked shot when the session ends.
- New tables for plans, guns, to-dos and checklist items (migration 14, with a backup first). They are part of export and restore; older backups still restore. New feature switch "Range Guide & planning" (on by default). Nothing is sent to MQTT.
- **Plan in live Range Mode.** While a session is running, the linked plan's goals, to-dos and packing checklist sit below the gun tiles, so you scroll down to them. Items can be ticked there and stay in sync with the plan. Ticks are saved on the device first and sent later if there is no signal, the same way taps are. Hidden when the session has no plan or Range Guide is off.
- **Range page.** Two equal tiles side by side replace the old start button: the left tile starts a range day (or goes back to a running session) behind a bullseye with START on it, and the right tile, "Plan your range day", opens the plans. With Range Guide off, the plan tile is hidden and the start tile fills the width.

## 1.12.0

- **Price alerts swipe like the gun alerts:** Open, Store and Dismiss.
- **Range days as photo tiles.** On the Range tab and under Recent range days on Home, each range day is a square tile, three to a row, showing a photo from the day with the date, rounds, guns and place on it. Days without a photo get a target on the app's blue.
- **Light and dark mode setting.** More → Appearance: System (follows your phone, as before), Light or Dark. Saved on each device.
- **Price watch.** Each wish-list link has a **Watch price** switch. The app reads the price from the store page right away and then once a day, keeps a short history and the lowest price, and alerts under **Price alerts** at the top of the Wish list and through Home Assistant when the price drops (and when it's at or under your target) or goes up (on the page only, not sent to your phone), when it goes out of or back in stock, and when the link stops working (page gone, no price, or blocked or unreachable 3 checks in a row). Stores that refuse automated checks show **Blocked**. New option `price_notify`; new sensor `sensor.ra_price_alerts`; a new switch in More → Features. Editing a wish keeps the watch and history of unchanged links.
- **Range Mode says "Count every bullet"** on Home and the Range tab.
- **Open in the swipe.** Swiping a gun in Needs attention now shows **Open** next to Snooze and Clear, to go straight to the gun.

## 1.11.8

- **Faster updates.** Home Assistant now downloads a ready-made image (amd64 and aarch64, built on GitHub for each release) instead of building the add-on on your machine, so an update takes seconds instead of several minutes. Nothing else changes.

## 1.11.7

- **Keep screen on in Range Mode.** A toggle under the session header stops the phone from dimming and locking while Range Mode is open. It's remembered on that phone and released when you leave Range Mode. Browsers only allow this over HTTPS (for example your Nabu Casa or other https address); on plain http the toggle says it isn't available.
- **Clear and Snooze with a mouse.** On a computer, Needs attention gun rows show **Snooze** and **Clear** buttons on the right instead of the "‹ Swipe" label. Phones and tablets keep the swipe and the label.

## 1.11.6

- **MQTT sensors work.** With paho-mqtt 2.2 the first connection to Mosquitto crashed MQTT's background thread, so no sensors were published.
- **Range day rows have a photo** on the left, like gun rows, on Home and the Range tab: the day's first target photo, or else the main photo of a gun shot that day, or a target icon.
- **Military ammo can** icon on the Lifetime rounds tile, and the Home tile icons are centered top to bottom.

## 1.11.5

- **Icons on the Home tiles.** Firearms shows a pistol, Rounds this year a row of cartridges, Lifetime rounds an ammo box, and Since the range a target.
- **Gun rows in Needs attention are labeled "‹ Swipe"** on the right, so it's clear they can be swiped for Clear and Snooze. The swipe itself is unchanged.
- **Cleaning interval shown on the gun page.** Under Rounds since cleaning the page shows the count against the interval ("120 / 500") and a **Cleaning interval** line ("Every 500 rounds or 90 days", with days since cleaning). With none set it says **Not set** with a **Set one** link. It stays visible, and editable, even when Maintenance and wear parts is turned off; that switch now hides only the progress bar, due reminders and wear parts.
- **Tapping a blurred serial photo opens it unblurred again.** In privacy mode the serial close-up stays blurred on the page, and tapping it shows the full photo, as before 1.11.4.

## 1.11.4

- **Only Home Assistant can reach the app.** Other add-ons on the internal network could open the app directly on port 8099 and skip Home Assistant's login (a PIN was the only thing in the way). The app now answers only Home Assistant's ingress proxy, and no longer trusts forwarded-address headers from anyone else.
- **MQTT finds Mosquitto again.** With the MQTT host left empty, the add-on now asks Supervisor for the Mosquitto login (it was missing the `mqtt` service permission, so no sensors appeared). If Mosquitto isn't running yet, it keeps checking every minute instead of giving up until a restart.
- **Deleting a gun no longer refunds its ammo.** A firearm (or loaner) that is on a range day or in the running session can't be deleted, since that would empty those range days and put the rounds it fired back into ammo on hand. Mark it sold or transferred instead.
- **Swipe to clear or snooze in Needs attention.** On Home, swipe a gun left to reveal **Snooze** (hides it for 30 days) and **Clear** (hides it until something new comes up, such as cleaning coming due again). A toast offers **Undo**, and "N cleared or snoozed · Show again" under the list brings them all back. The home-screen MQTT count follows what is shown. Dismissals are kept in backups.
- **Value is no longer a "Needs attention" item.** A firearm without a value isn't listed on the home screen for it. Serial, photo and receipt are still flagged.
- **Removed More → Photo location data.** That page was a one-time cleanup for photos saved before 1.1.0. Location and camera data are still removed from every photo when it is uploaded. If you ran the cleanup, its `/data/backups/location-originals-…` folder still holds the original photos with their location data; delete it once you no longer need it.
- **Privacy mode covers the full-size serial photo.** Tapping a blurred serial close-up opens it blurred, and "Copy serial" no longer shows the serial on screen when the clipboard isn't available.

## 1.11.3

- **Bullet counter on the Edit range day form.** The full "Edit range day" form (and "Log range day") now uses the same brass cartridge counter as the past-day edit mode: the count sits on the cartridge, with a large − on the left and + on the right. Counts can't go below 0, and you can still type a count. It shares one component and the same styles.
- **Gun photos on range days.** Each gun on a saved range day (read-only and edit mode) and in the range day form shows a small rounded photo next to its name. It uses the firearm's primary photo. Guns without a photo, including loaners, show a graphite silhouette placeholder instead.

## 1.11.2

- **Bullet stepper for past range-day counts.** In edit mode each gun's count sits on a cartridge graphic, with a large − button on the left and a + button on the right. The buttons are sized for thumbs, and counts can't go below 0. The read-only view shows the same cartridge with the count, without the buttons. Save and Cancel work as in 1.11.1.

## 1.11.1

- **Past range days show their round counts read-only.** The per-gun counts on a saved range day no longer show − / + buttons and an input straight away, and nothing saves by itself. Press **Edit** next to "Rounds" to change them, then **Save** to keep the changes or **Cancel** to put the original counts back without saving. The live Range Mode session is unchanged: taps there still count instantly.

## 1.11.0

- **Loaner guns.** When picking guns for Range Mode, at the start or with "Add a gun" during a session, a small "+ Loaner · a buddy's gun" opens a tiny sheet: type (pistol, rifle, shotgun), make and model, caliber (with suggestions) and an optional owner. No serial, value, photos or purchase details. One tap adds it to the session.
- Loaners are remembered and listed under a small **Loaners** group in the picker, so next time it is one tap. They also get a quieter **Loaners** section at the bottom of the Firearms list, below your own guns. Tapping one opens a slim page with the rounds you fired, its range history, the owner, Edit, Remove, **I bought it** and **Add to wish list**.
- Loaners carry a small "Not owned" tag in the Firearms list, the loaner page, the Range Mode picker and cards, and range-day details. Range-day details, the summary and share cards label them like "Glock 17 · Loaner (Mike)", or "Loaner" when no owner is given.
- Their rounds count toward range-day totals, range-day history, share cards, "Rounds in 2026" and lifetime rounds. They never appear in the collection list or the Firearms count, the insurance report, recall watch, cleaning-due reminders, location gun counts, or the per-gun MQTT sensors and devices. Ammo you use in a loaner is deducted from your inventory as usual.
- **I bought it** turns a loaner into one of your firearms and opens the normal edit form, keeping its range history. **Remove** is only offered while a loaner has no range history, so logged rounds are never lost.
- **Add to wish list** on the loaner page creates a wish list item prefilled with make/model and caliber, with a note like "Shot it as a loaner (Mike's) on 2026-12-11." It shows "On wish list" once it is there, and is hidden when the Wish list feature is off.
- New **Loaner guns** switch on the Features page, on by default. Off hides the quick add, the Loaners group and section, and the loaner pages. Nothing is deleted, and rounds already logged still count.
- Adding a loaner needs a connection, like adding a gun. Taps for it use the offline queue from 1.10.0 like any other gun.
- Data: migration v11 adds `is_loaner` and `owner_name` to firearms and `loaner_id` to the wish list (a copy is saved first as `pre-migrate-v10-*.db`). All three are in export and restore, and older backups restore with no loaners.

## 1.10.0

- **Range Mode works through bad signal.** Every tap is now saved on your phone first (local storage, one record per tap with its own random id) and the screen updates from that copy, so a mag tap is counted the instant you press it, online or not. A background queue then sends the taps to the add-on in order and retries with backoff (about 1, 2, 4, 8, 15, then every 30 seconds), and again as soon as the phone reports it is online, the app comes back to the foreground, or you unlock the app.
- **A small status line in Range Mode:** "Saved", "Saving…" (only if a save takes longer than a blink), or "Offline: N taps waiting". It is one calm line under the range name, with no banners or pop-ups. If the sign-in has expired it adds a hint to reopen the app.
- **Nothing counts twice.** The add-on remembers the id of every tap, undo and end it has handled, so a retry (for example after a reply was lost) changes nothing, and two phones on the same session cannot double count. This needs a small additive migration (**schema v10**, one new table, `range_session_events`); the add-on copies the database to `pre-migrate-v9-*.db` before it runs, as for every migration. The table is part of export and restore, and backups from earlier versions restore unchanged.
- **Closing or losing the app mid-session is safe.** The unsent taps stay on the phone. Reopening Range Mode restores the local session and delivers the queue, and the queue also runs at app start from any page.
- **Undo works offline.** It takes back the newest tap as you see it (a waiting tap, or one the server already has) and is delivered in order. An undo that reaches the server before its tap cancels it.
- **Cease fire while offline** marks the session as ending. The screen says the range day will save itself when you are back online, and once every tap has been delivered the range day is created exactly once, even if the first reply was lost.
- Adding a gun, changing ammo and discarding a session still need a connection; they say so instead of failing quietly, and discarding never deletes your waiting taps unless it succeeds.
- Fix: the rolling digit in the big round counters had shrunk to label size after the first tap; it now keeps the size of the number.
- No service worker, on purpose (see DOCS, "Range Mode and bad signal").
- Tests: server idempotency, dedupe, pending end, migration and restore; the queue logic in Node; and an end-to-end test in headless Chrome that cuts the connection, taps, reloads the page offline, reconnects and checks the exact counts.

## 1.9.1

- **A stopped add-on always leaves a recent database copy behind.** In 1.9.0 the consistent copy was only written just before a Home Assistant backup, and that step is skipped when the add-on is stopped, so a backup taken then could have had no database. The copy in `/data/ha-backup` is now also written when the add-on starts (after migrations), when it stops cleanly, and every 6 hours while it runs if the database changed. The pre-backup step is unchanged.
- `last-captured.json` records what made the copy (`pre-hook`, `startup`, `shutdown`, `periodic`), and the Backups card shows it in small print.
- The live database files stay excluded from Home Assistant backups, so a backup holds exactly one database, the consistent copy.
- **Keep a copy off this machine:** new DOCS section on sending Home Assistant backups to Google Drive or a NAS with Home Assistant's own backup locations, and a one-line tip on the Backups card that links to it. No separate uploader or second sign-in is added.

## 1.9.0

- **Reliable inclusion in Home Assistant backups.** Home Assistant backs the add-on up while it runs, and the live database is in WAL mode, so it is spread over the database file plus `-wal` and `-shm`, which a backup copies one after another. Before each backup, a pre hook now writes one consistent copy of the database with SQLite's online backup API to `/data/ha-backup/snapshot.sqlite3` and records the time. `backup_exclude` leaves the live database files out, so a backup holds exactly one, consistent database. Photos and attachments, `security.json`, `options.json` and the safety copies in `/data/backups` are all still included. Thumbnails (`thumbs/*`) and `tmp/*` are left out: a missing thumbnail falls back to the original photo and thumbnails are rebuilt when a backup zip is restored.
- On start, if the live database is missing (which is what a restore from a Home Assistant backup looks like, because the live files were left out) or fails its integrity check, the add-on puts the backup copy in its place. A damaged database is kept in `/data/backups/damaged-*.db`. A healthy database is never replaced. The copy is not deleted by the post hook, because the backup may still be reading it.
- New **Backups** status card on More → Backup and restore: "Included in Home Assistant backups. Last captured: …", a tip if it has never run, and the time of the last manual export. New endpoint `GET /api/backups/status`. The export time is stored in the settings table, so no migration was needed.
- Config keys: `backup: hot`, `backup_pre`, `backup_post`, `backup_exclude`.

## 1.8.0

- **Features page** (More → Features). One switch for each optional feature: Wish list, Ammo tracking, Optic and light batteries, AirTag and tracker tags, Maintenance and wear parts, Cleaning guides, Recall watch, Malfunction logging, Weather on range days, Share card, Range nudge sensor, and Privacy mode controls. Each has a one-line description. Everything is **on** by default, so nothing changes until you turn something off.
- **Off means gone from view, not deleted.** A feature that is off disappears from the menus, Home, forms, fields and Range Mode, and its pages and API calls answer "turned off". Your data stays in the database and in backups, and turning the feature back on restores everything as you left it. Hidden form fields keep their stored values, so saving a form never wipes them.
- **Background work stops.** With Recall watch off, nothing is fetched (the daily check reads the switch every hour, so it stops and resumes without a restart), "Check now" is refused, and recall items leave Needs attention. With Weather off, no Home Assistant weather lookup happens and range days are not auto-filled.
- **MQTT follows the switches.** Sensors for a feature that is off are removed from Home Assistant and return when it is turned on: Batteries due, Possible recalls, Ammo on hand and the per-ammo devices, the Range nudge, each gun's Cleaning due and Malfunctions. Counts-only privacy is unchanged.
- Maintenance and wear parts covers wear parts and the cleaning interval with its due reminders (badges, Needs attention, the `cleaning_due` sensor). Logging a cleaning and the rounds-since-cleaning count stay, since they are plain records.
- Privacy mode controls off hides the switch and stops masking; your saved choice is remembered. The app PIN is separate and is not affected.
- Storage: one `feature.<id>` row each in the existing settings table, so no schema change and no migration. The rows are part of export and restore; backups made before 1.8.0 restore with everything on.

## 1.7.0

- **Lock box** location kind for small portable safes (a car or nightstand safe, a Vaultek, a console vault), with its own icon. Like a bag, it can sit inside another location. The Firearms list shows **All lock boxes** when you have more than one. The location icons are now matched line icons (safe, lock box, cabinet, vehicle, bag, holster, pin) instead of emoji, in chips, lists, pickers and group headings.
- **Optic and light batteries.** Accessories get a battery type (CR2032, CR123A, 18650, AA, AAA, other), a last-changed date and a change interval in months (12 by default for red dots and lights). **Changed battery today** records it with a history you can undo. A battery that is due or overdue shows in Needs attention ("Holosun battery due") and as a banner on the firearm it is attached to. MQTT gets a count only (`sensor.ra_batteries_due`).
- **Recall watch** (More → Recall watch). Once a day, and on **Check now**, the add-on reads a curated list of maker recall and safety pages (21 sources, see DOCS) and matches them to the make and model of the guns you own, conservatively. A hit becomes a **Possible recall** in Needs attention with **View notice**, **Dismiss** and **Not my serial**. Best effort: it never knows your serial, and nothing about you, no serials included, is sent anywhere. Timeouts, size limits, failures logged and shown per page, last-checked time, short User-Agent. New options `recall_notify` (a notify service for new hits) and `recall_watch` (on by default; off stops only the daily check). MQTT gets a count only (`sensor.ra_possible_recalls`).
- **Trackers.** Bags, lock boxes and safes, and optionally firearms and wish items, take a tracker name and type (AirTag, Tile, other). A small tag icon marks them and **Open Find My** opens the Find My app (`findmy://`), falling back to iCloud Find. Apple does not give Home Assistant AirTag locations, so only the name and the shortcut are stored.
- Database: migration v9 (a `pre-migrate-v8` backup is written first) adds additive columns (accessory battery fields; tracker name and type on locations, firearms and wish items) and two new tables (`battery_changes`, `recall_hits`). Backups and restore include them; older zips still restore with defaults.

## 1.6.0

- **Wish list** (More → Wish list). Each item has a name, a type (gun, optic, accessory, ammo, other), optional make, model and caliber, one or more links (title + URL), a target price and an optional seen price, a priority (must have, want, someday), notes and an optional photo. Items are grouped by priority, can be nudged up or down within a priority, and filtered by type. A green **At target** badge shows when the seen price is at or under the target. Privacy mode masks the wish-list prices like every other dollar amount. Home shows nothing from the wish list, and no wish-list dollars appear anywhere on Home.
- **Got it!** on a wish item adds a real firearm, accessory (optics and everything else) or ammo entry with the name, make, model, caliber, price (seen price, else target), today's date as the purchase date and the notes filled in, marks the wish as acquired, and lands you on the new entry's edit form to finish the rest (serial, location, photos). Acquired items stay in history, hidden by default (**Show acquired**). **Reopen** puts one back on the list; it never deletes the entry that was created.
- **Cleaning guide per firearm**: a new section on the firearm page with saved links (title + URL, editable, deletable). **Find a guide** has two buttons that open a YouTube search for "<make> <model> field strip cleaning" and a web search for "<make> <model> owner's manual pdf". All outside links are real `<a target="_blank" rel="noopener noreferrer">` anchors, so they open in the external browser from the Home Assistant iOS app instead of inside the panel. Only http(s) links are accepted (javascript:, data: and file: are rejected, also on restore).
- The guide shows up where you need it: a link under the **Cleaning due** badge on the firearm page, and inside **Log cleaning** (saved links for the selected gun, or the find buttons if none are saved).
- **Built-in suggestions**: for a few models (Derya TM22, Mossberg Maverick 88, Ruger LCP and LCP II, S&W M&P Shield Plus, Tisas/SDS 1911 A1) the firearm page offers a manual and field-strip videos to save with one tap. They were opened and checked before release. Nothing is saved unless you tap Save.
- Database: migration v8 adds the `wishlist`, `wishlist_links` and `firearm_guides` tables (new tables only; a `pre-migrate-v7` backup is written first). Backups and restore include them, wish photos included. Older backup zips without them still restore.
- Fix: two restores within the same second no longer collide on the safety-copy folder name.
- MQTT unchanged.

## 1.5.3

- The **Firearms** tab icon is redrawn as a filled modern striker-fired pistol in side profile: a slide with a small step down at the muzzle, a dust cover under the front, a grip angled back with a slight beavertail, and a cut-out rounded trigger guard with a short trigger. It replaces the 1.5.2 outline, which read as a blocky L.
- **No-photo placeholders** use the same pistol shape, plus redrawn revolver, rifle (with scope and magazine) and shotgun (with pump forend) silhouettes. They are larger (about 72% of the tile width) and brighter, while still muted.
- **Top gap in the Home Assistant iOS app**: inside HA's panel the app added the iPhone's top safe-area inset to its header, even though HA's toolbar already clears the status bar, which left an empty band above the header. When the app runs inside HA's iframe it now skips the top inset. The bottom inset for the nav bar is unchanged.

## 1.5.2

- The **Firearms** tab in the bottom bar now shows a clean semi-auto pistol in side profile: slide, trigger guard, angled grip, rear serrations and ejection port. It uses the same outline weight, size and colors as the Home, Range and More icons, and reads clearly at 24px. The old icon looked like a squiggle.
- A firearm with no photo now gets a graphite placeholder: a dark tile with a subtle gradient and a muted silhouette, instead of the first letter of the make. The silhouette follows the firearm type: pistol, revolver, rifle, or shotgun. It appears in the Firearms list, Needs attention on Home, the gun page (where there are no photos yet, still with "Add a photo"), and the Range Mode gun picker, which now shows each gun's photo or placeholder.

## 1.5.1

- The center **+** button in the bottom bar is now a perfect circle. It measured 74 × 64 px because the browser's default button padding (1px 6px) was added on top of `box-sizing: content-box` and the 3px border. The nav's grid was not squashing it. It is now a fixed 60 × 60 px at every width (`aspect-ratio: 1`, `flex-shrink: 0`, no padding, `border-box`).
- It is redesigned as the back of a centerfire cartridge seen straight on: a brass head with a metallic gradient, a rim and extractor-groove shading, a stamped "RANGE ★ ASST" over "9MM LUGER", and a recessed nickel primer with a firing-pin dimple and a bold graphite +. It is drawn as an inline SVG. Tapping it shrinks it slightly, like pressing it in. The aria label is still "Add".

## 1.5.0

- **Privacy mode** (More → Privacy & PIN): serial numbers, license numbers, and dollar amounts show as dots and serial photos are blurred, on every screen. **Show for 10 seconds** on a firearm reveals its serial. Reports, backups, and MQTT are unchanged.
- **Optional app PIN**: 4–8 digits, asked once per device, then unlocked for 12 hours or until **Lock now**. The server enforces it on every data and photo request. Wrong tries slow down after 5. Stored as a salted hash in `/data/security.json`, not in backup zips. Forgot it? Turn on the new `reset_pin` add-on option and restart.
- **Import from a spreadsheet**: CSV of firearms with automatic column matching you can change, and a dry-run preview of every row (add, skip as duplicate serial, or problem) before anything is saved. Imports in one step after a database copy; new locations are created.
- **Configurable insurance report**: pick the firearms and which details go in the PDF (serials, values, purchase, locations, photos, receipts, licenses, and more).
- No database schema change. Older backup zips restore as before.

## 1.4.1

- Fix: on the firearm page, **Add a serial** opened the new wear-part form instead of the serial form. Both buttons now open the right sheet. Added a test that no button action is defined twice.

## 1.4.0

- **Maintenance**: edit or delete cleanings (rounds since cleaning are recounted). Cleaning intervals by days as well as rounds; due when either is reached, with the reason shown.
- **Parts** with round-count replacement intervals (recoil spring every 5,000, and so on), counted on lifetime rounds including rounds before tracking and adjustments. Replacing a part keeps its history and how long each one lasted; history entries can be edited. Parts past their interval show in Needs attention.
- **Weather autofill**: set the new `weather_entity` option to a Home Assistant weather entity. Range days for today, and Range Mode sessions when you end them, get the current conditions if the weather field is empty; the range day form has **Fill from Home Assistant**. Read through the Supervisor's Home Assistant API (the add-on now asks for `homeassistant_api`). If anything fails, the range day saves without weather.
- **Range nudge**: new `sensor.ra_range_nudge` with a ready-to-send message and attributes, plus a documented zone automation in DOCS that offers Range Mode when you arrive at the range. Only counts and make/model are published, never where a gun is stored.
- Database schema 7 adds the days interval and the parts tables (backup first). Backups include parts and their history; older zips still restore.

## 1.3.3

- Share images: the photo now shows through in the Big count style (lighter overlay, darker only at the top and bottom), and every style fills the frame with the photo.
- Long gun and range names are never cut off with "…": text shrinks to fit, then wraps to a second line; the corner block is wider. Notes wrap too.
- Magazine icons in a row now share one scale and the body grows with every round, so a 15, 17, and 33 (or a 6 and 7) are clearly different heights. Tiles stay exactly the same size.

## 1.3.2

- **Share range day**: a Share button on every range day and on the Cease fire summary opens a share editor. Pick a target photo, one of the guns' photos, a new photo (camera or library), or no photo; drag and pinch (or use the slider) to frame it.
- Three styles in the graphite look (bottom bar, corner block, big count) and three sizes: 1:1, 4:5, and 9:16 story. Toggle each line: date, range name, total rounds, rounds per gun, mags and malfunctions, a notes line, and the logo.
- Privacy: serial numbers, values, and license details are never drawn, and only gallery photos are offered (never serial or receipt photos). The range name is off until you turn it on. The image is drawn on your phone, so it carries no EXIF or location data.
- Output: the phone's share sheet when the browser supports sharing files; otherwise **Save image**, and **Open full-screen** to long-press and save (for the Home Assistant app's web view). You can also add the image to the range day's photos.
- Range Mode now records which taps were full-magazine buttons, so a range day can say "7 mags".

## 1.3.1

- **Equal mag tiles**: every magazine tile and quick button in a row is exactly the same size, with the icon in a fixed, bottom-aligned area and the label on a fixed baseline. Labels like "Extended" or "+2" sit in a small corner tag instead of changing the tile height. Measured in a headless browser: identical top and height, widths within 0.02 px.
- **Realistic magazine icons**, drawn to one shared scale so 6, 7, 15, 17, and 33 rounds are obviously different at a glance: a Glock-style polymer double-stack with a forward taper, rounded back, faint seam, numbered witness holes, flared baseplate, feed lips, and the top round; a slim steel single-stack (optional pinky extension); +N extension baseplates; long sticks scaled to fit; curved AR (PMAG-style ribbing and window), straight rifle box, drum, shotgun shells, and revolver cylinder.
- Each magazine has a **style** and a **baseplate** (both default to Auto). Auto works from the gun's type, make/model (for example, a Glock 19 is a 15-round Glock-style mag), and capacity; anything over the gun's standard capacity is drawn extended. The add/edit sheet shows a live preview.
- Database schema 6 adds the two magazine fields (backup first; existing mags become Auto). Backups include them, and older zips still restore.
- The Cease fire summary now matches Range Mode: a dark graphite layout with the session total, time on the line, malfunctions per gun, each gun's new lifetime count, target photo tiles, notes, and Done / Edit counts buttons.
- Gun photo thumbnails stay visible in dark mode: a lighter placeholder behind photos while they load and a thin outline so dark photos don't disappear into dark cards.
- Range days started from Range Mode now carry their session start and end times.

## 1.3.0

- **Range Mode**: start a live session from Home or the Range tab ("Hot range!"), pick the guns you brought and, optionally, an ammo lot for each. Big per-gun cards with one-tap magazine buttons (+15), cartridge quick buttons (+1/+5/+10/−1, configurable per gun or globally), a malfunction counter with type and note, a running count, and Undo. Every tap is saved right away, and the session resumes after a reload. **Cease fire** turns it into today's range day with rounds, ammo, and malfunctions, then shows a summary for target photos and notes.
- Works without ammo inventory: lots are optional, nothing nags, and a lot that runs out stops at 0 with "count may be off".
- **Magazines** per gun (capacity, count, label) on the firearm page.
- **Rounds before tracking**: an estimated baseline per gun, shown with "~". Lifetime rounds include it everywhere (gun page, list, Home, MQTT, insurance report); rounds since cleaning don't, unless you enter a "since last cleaning" estimate.
- **Adjust count** on the gun page: add rounds for a missed range day or set a new total. Stored as dated adjustments you can edit or delete; adjustments after the latest cleaning count toward rounds since cleaning.
- **Notes**: an always-visible, tap-to-edit Notes card, plus a dated notes log with photos. Firearms search includes notes. Range Mode has a quick "note" per gun.
- **Location kinds** (safe, cabinet, vehicle, bag, holster, other) with icons and optional nesting; filter by kind; bag chips select a whole bag in Range Mode.
- Home no longer shows dollar amounts: the value card is replaced by rounds this year. Collection value moved to the More page.
- MQTT: `binary_sensor.ra_range_session_active`, `sensor.ra_session_rounds`, and `sensor.ra_firearm_<id>_malfunctions`. Notes and location kinds are not published.
- Refined look: flatter surfaces, smaller corners, and a dark Range Mode.
- Database schema 5. The database is copied to `/data/backups` first. Backups include magazines, sessions, malfunctions, notes, adjustments, and the new firearm and location fields; older zips still restore.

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
