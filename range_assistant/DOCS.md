# Range Assistant

Document firearms and log range days on the Home Assistant system you already trust. Photos, serial numbers, and license numbers stay in this add-on's `/data` folder. The app does not call the internet.

Open it from the sidebar (target icon). The layout is a phone screen: Home, Firearms, Range, and More, plus the center **+** button for a range day, a photo, or a cleaning.

## Install

Add `https://github.com/jerrit/ha-addon-range-assistant` in **Settings → Add-ons → Add-on store → Repositories**, install **Range Assistant**, and start it. The panel uses Home Assistant ingress. Leave the host port unpublished so the collection is not reachable without logging into Home Assistant.

## What to record

Each firearm has make, model, caliber (free text, with suggestions), type, purchase date, price, and where you bought it, current value, and notes. The **serial number** is its own field on the form and a large line on the firearm page. Add a **serial photo** (a close-up of the stamp) separately from the gallery. If the gun has more than one stamped part, add those under **Other serialized parts** with a label such as Slide or Barrel. Each of those can have its own photo.

Caliber is not a fixed list. Suggestions are there to tap; you can type anything.

**Locations** (More → Locations) are a list you define: Main safe, Bedroom safe, Truck, Loaned to someone, Gunsmith. Each firearm has one location. The firearms list can filter or group by it. Changing the location records a short history (date, from, to). The location is on the firearm page and in the insurance report. It is not published as a per-gun Home Assistant sensor.

**Range days** have a date and time, a range name, optional weather you type yourself, notes, and one or more firearms. Rounds use **+** and **−**. Target photos attach to the day. If you leave a form, the draft is kept in the browser and restored when you come back.

**Cleaning** is logged per firearm. Set a cleaning interval in rounds on the firearm. Rounds since cleaning are every round whose range day is *after* the latest cleaning, including later the same day. New range days and cleanings store a date and time (defaulting to now, and you can change the time when you backdate). Lifetime rounds are every round ever logged for that gun.

Records that only have a date — including ones saved before times existed — do not invent a clock time. On a shared day, those are ordered by when they were logged: the range day's rounds count only if that range day was logged after the cleaning.

**Licenses & documents** (under More) cover carry licenses (LTC, CHL, CCW), C&R, FFL, NFA tax stamps, and Form 4. Each one has type, issuing state, license number, holder, issue date, expiration, notes, and front/back photos. A stamp or Form 4 can be linked to one firearm. You can keep more than one.

**Ammo** (More → Ammo, or the shortcut at the top of the Range tab) is one line per caliber and load: caliber, brand, load, cost per round, where it is stored, and an optional **low-stock alert** level. **Add rounds** when you buy more; **Record a count** when you count what is on the shelf (the app stores the difference, so history adds up). On a range day, each firearm has an optional **Ammo used** picker. Those rounds come off that ammo line. Editing the rounds, switching the ammo, or deleting the range day puts them back automatically, because on-hand is always worked out from the history rather than stored as one number.

**Needs attention** on Home lists what needs action first (cleaning due, licenses expiring or expired, ammo at or under its alert level, optic and light batteries due, and possible recalls), then firearms missing a serial number, a photo, or a receipt (a value is optional and is not flagged). Tap a row to fix it. On a phone or tablet, gun rows are labeled **‹ Swipe** on the right; swipe one left for **Open** (goes to the gun), **Snooze** (hidden for 30 days, whatever comes up) or **Clear** (hidden until it has a new reason; if something it was cleared for is fixed and later comes back, such as cleaning due, it shows again). On a computer with a mouse, the same **Snooze** and **Clear** buttons sit on the right of each gun row instead. **Undo** appears for a few seconds, and **Show again** under the list brings back every cleared or snoozed gun.

## Range Mode

Live round counting at the range, built for one thumb and gloves.

**Keep screen on**, under the session header, stops the phone from dimming and locking while Range Mode is open. The choice is remembered on that phone, and the screen can sleep again as soon as you leave Range Mode. Browsers only allow this when Home Assistant is opened over HTTPS; over plain http the toggle says it isn't available.

1. Tap **Range Mode** on Home or the Range tab (or **+ → Range Mode**). Tick the guns you brought; a bag location chip such as "🎒 Range bag (2)" selects everything in that bag. Picking an ammo lot per gun is optional (**Skip · not tracking** is fine), then tap **Hot range!**
2. Each gun gets a card. Tap a **magazine** button to add a full mag (+15), or the cartridge buttons for **+1 / +5 / +10 / −1**. **Undo** reverses the last tap. The wrench logs a **malfunction** (FTF, FTE, double feed, light strike, other, with an optional note). **✎ note** adds a dated note to that gun.
3. Tap **Cease fire**. The session becomes today's range day (start time, rounds and ammo per gun, malfunctions). Add target photos and notes on the summary screen.

Every tap is saved on your phone first and then sent to the add-on right away (see **Range Mode and bad signal** below), so locking the phone or reloading never loses the count; Range Mode reopens the running session. Editing or deleting that range day later puts ammo back exactly like any other range day. Ammo is never required: with no lot chosen, rounds still count for the gun. If a lot runs out, it stops at 0 and shows "count may be off" (record a count on the ammo page to fix it).

**Share a range day**: tap **Share range day** on the Cease fire summary or any range day. Pick a photo (a target, a gun photo, or take a new one), choose a style and size (1:1, 4:5, 9:16 story), and toggle what's shown. Serials, values, and license details are never included, and the range name is off by default. If your phone's share sheet isn't available (the Home Assistant app often doesn't offer it), use **Save image**, or **Open full-screen** and long-press the image to save it.

**Magazines** are per gun (firearm page → Magazines): capacity, how many you own, an optional label, and a **style** and **baseplate** for the icon. Leave both on Auto and the icon follows the gun: a Glock gets Glock-style polymer mags, a Shield gets a slim single-stack, rifles get AR or straight mags, shotguns get shells, revolvers a cylinder. A mag bigger than the gun's standard capacity is drawn extended (a +N base pad for +1 to +3, a longer stick beyond that). Pick a style yourself if Auto guesses wrong; the sheet shows a live preview. **Quick buttons** default to +1, +5, +10, −1; change them per gun on the firearm page or for every gun under **More → Range Mode quick buttons**.

**Lifetime rounds** = rounds fired before tracking (an estimate you enter on the firearm page or form, shown with "~") + logged range days + **adjustments**. Use **Adjust count** on the firearm page for a missed range day ("Add rounds") or to correct the total ("Set total to…", which stores the difference). Adjustments are listed on the firearm page and can be edited or deleted. Rounds since cleaning do not include the before-tracking estimate; enter **Rounds since last cleaning (estimate)** if you want a starting point, used only until the first logged cleaning. Adjustments dated after the latest cleaning count toward rounds since cleaning.

**Notes**: every firearm has a Notes card (tap to edit) and a dated **Notes log** with optional photos. The Firearms search also searches notes.

**Locations** have a kind (safe, cabinet/closet, vehicle, bag, holster/on-body, other) with an icon, and can sit inside another location (a bag in the truck). Locations from 1.2 and earlier are set to "other".

**Status** (firearm page → Ownership → Change status): Owned, Sold, Transferred, Lost, or Stolen, with a date, the buyer or recipient (or a police report number), a price, and notes. Every change is kept as history, so you can mark a gun sold and later bought back. Guns that are not Owned are hidden from the Firearms list by default (use the **Sold, lost, stolen** or **All** chip), left out of collection value, Needs attention, the insurance report, and per-gun MQTT sensors. Their range days stay in your history and lifetime rounds. Prefer changing the status over deleting, so the record survives.

**Theft / loss report** (firearm page) downloads a PDF for police or your insurer: the serial number in large type, extra serialized parts, the serial photo, status details, description and notes, purchase date, seller, price, value, attached accessories with their serials, every gallery photo, and receipts. It has blank lines for the agency and case number. For several guns, open `api/theft-report.pdf?ids=1,2` in the panel; it adds a summary page.

**Accessories** (More → Accessories, or the Accessories section on a firearm): optics, lights, magazines, suppressors, and anything else, with kind, make, model, serial, quantity, purchase details, and current value. Attach one to a firearm and its value is added to that firearm's total and to collection value. **Move** it to another gun (or back to storage) and the move is recorded with date and note. Deleting a firearm detaches its accessories and records that.

On a phone, **Take photo** uses the camera (`capture`). **Choose from library** picks an existing picture. Receipts and documents can be a photo or a PDF.

**Photo location data.** From 1.1.0, photos have their GPS location and camera details (EXIF, XMP, IPTC) removed when they are saved. JPEG, PNG, and WebP pictures are not re-encoded, so the picture is unchanged; JPEG keeps only its rotation tag. iPhone HEIC photos are re-saved at high quality without metadata. PDFs are stored exactly as uploaded.

### Range Mode and bad signal

Range Mode is built for an indoor range with one bar of signal. Every tap is written to your phone's local storage first, with its own random id, and the screen is drawn from that copy, so the count moves the moment you tap. A queue then sends the taps to the add-on one at a time and retries with a growing delay (about 1, 2, 4, 8, 15, then every 30 seconds). It also tries again when the phone says it is back online, when the app returns to the foreground, and when you unlock the app.

The line under the range name tells you where things stand:

- **Saved**: everything is on the add-on.
- **Saving…**: a save is taking longer than a moment.
- **Offline: N taps waiting**: the taps are safe on this phone and will be sent when the connection returns. If your Home Assistant sign-in has expired, the line adds a hint; reopen the app and they go out.

What is safe:

- **Retries never double count.** The add-on remembers each tap, undo and end by its id, so a resend, or two phones on the same session, cannot add a tap twice.
- **Close the app, or let iOS kill it, mid-session.** The waiting taps are still on the phone. Reopen the app and Range Mode shows your local count again and sends the queue; the queue also runs at app start from any page.
- **Undo while offline** takes back the newest tap you can see. Taps and undos are sent in order.
- **Cease fire while offline** marks the session as ending. When the taps have been delivered the range day is created, once. Until then the screen says it is waiting for signal and the buttons are paused.

Limits:

- Starting a session, adding a gun, changing a gun's ammo and discarding a session need a connection. They tell you so, and your waiting taps are never deleted by a failed attempt.
- If the page cannot load at all (the app is closed and Home Assistant itself is unreachable), there is nothing to show until Home Assistant answers; the saved taps wait on the phone and go out on the next successful open. This is the one thing a service worker could soften, see below.
- The waiting taps live in the browser storage of the app on that phone. Clearing the app's data, or reinstalling the Home Assistant app before they have been sent, loses them. Taps for a session that was ended or discarded on another device are refused by the add-on, and the app says so.
- Two phones on one session never double count, but the screen on each phone shows the other phone's taps only after its next sync.

**Why no service worker?** A service worker could keep the app itself loadable with no signal, but it is not practical here. The Home Assistant iOS app shows add-ons in a WKWebView, which has no service workers (Apple supports them only for registered "app-bound domains", which the Home Assistant app does not use), and the add-on is served under an ingress address that carries a session token, which makes a cached copy of the app awkward to keep valid. Local storage plus a queue works in that webview and in any other browser, so that is what Range Mode uses.

## Loaner guns

A loaner is a buddy's gun you shoot at the range. In the Range Mode gun picker, at the start or under **Add a gun** during a session, tap **+ Loaner · a buddy's gun**. Pick the type (pistol, rifle or shotgun), type the make and model, optionally the caliber and the owner's name, then **Add to session**. No serial or other details are asked for.

Loaners are remembered. They show under a small **Loaners** group in the picker, so next time it is one tap, and in a quieter **Loaners** section at the bottom of the Firearms list. Tap one there to open its page: rounds you fired, range history, owner, **Edit**, **Remove**, **I bought it** and **Add to wish list**. A loaner with range history cannot be removed, so no logged rounds are lost.

- A small **Not owned** tag marks loaners in the Firearms list, the loaner page, the picker, Range Mode and range-day details. Range-day details and share cards label them "Glock 17 · Loaner (Mike)", or "Loaner" with no owner.
- Their rounds count toward range-day totals, history, share cards, "Rounds in 2026" and lifetime rounds.
- They are not part of your collection: not in the Firearms count, the insurance report, recall watch, cleaning-due reminders, location counts, or the per-gun MQTT sensors. If you use your own ammo in a loaner, it is deducted from your inventory as usual.
- **I bought it** makes the loaner one of your firearms and opens the normal edit form. Its range history stays.
- **Add to wish list** creates a wish list item with the make/model and caliber and a note like "Shot it as a loaner (Mike's) on 2026-12-11." It changes to "On wish list" afterwards, and is hidden when the Wish list feature is off.
- The **Loaner guns** switch on the Features page is on by default. Off hides all of this without deleting anything.
- Adding a loaner needs a connection, like adding a gun. Taps for a loaner are saved on the phone first and synced like any other gun.

On a saved range day the round counts are read-only. Press **Edit** next to **Rounds** to change them, then **Save** or **Cancel** (Cancel restores the original counts). In edit mode each count sits on a cartridge with a big − on the left and + on the right; counts can't go below 0. The full **Edit range day** form uses the same cartridge counter. Each gun on these pages shows a small photo of the gun next to its name (or a silhouette placeholder if it has no photo).

## Features

**More → Features** has one switch for each optional part of the app, so you can keep it as small as you like: Wish list, Ammo tracking, Optic and light batteries, AirTag and tracker tags, Maintenance and wear parts, Cleaning guides, Recall watch, Malfunction logging, Weather on range days, Share card, Range nudge sensor, and Privacy mode controls. All are on by default.

Turning a feature **off** hides it everywhere (menus, Home and Needs attention, forms and fields, Range Mode) and stops any background work it does. It **never deletes data**: turn it back on and everything returns. The switches are saved with your data, so they are in backups and come back on restore; a backup from before 1.8.0 restores with everything on.

- **Recall watch** off: no pages are fetched, the daily check stays quiet, **Check now** is refused and recall items leave Needs attention. The `recall_watch` add-on option still controls whether the daily check runs at all; the switch is the one you change day to day.
- **Weather** off: no Home Assistant weather lookup, and range days are not auto-filled.
- **Maintenance and wear parts** off hides wear parts, the cleaning progress bar, and the cleaning-due reminders. The cleaning interval, the cleaning log, and the rounds-since-cleaning count stay visible.
- **Privacy mode controls** off hides the switch and stops masking (the saved choice is remembered for when you turn it back on). The PIN is not affected.
- **MQTT:** a sensor belonging to a feature that is off is removed from Home Assistant and comes back when you turn the feature on (Batteries due, Possible recalls, Ammo on hand and the ammo devices, Range nudge, and each gun's Cleaning due and Malfunctions).

## Lock boxes, bags and trackers

**Locations** have a kind: safe, lock box, cabinet, vehicle, bag, holster, or other. A **lock box** is a small portable safe, such as a Vaultek or a console vault. Like a bag, it can sit inside another location ("Inside: Truck"). The Firearms list gets an **All lock boxes** chip once you have more than one.

A **Tracker** is optional on bags, lock boxes and safes, and on a firearm or wish-list item. Give the tag a name (for example "Range bag") and pick AirTag, Tile or other. Tagged items show a small tag icon. **Open Find My** uses the `findmy://` link, which opens the Find My app on an iPhone or Mac. If nothing opens after a moment, the app opens https://www.icloud.com/find instead. **Apple does not give Home Assistant AirTag locations**, so Range Assistant only stores the tag's name and the shortcut; it cannot show where the tag is. Tile has no equivalent link, so Tile and other trackers only show the name.

## Optic and light batteries

On an accessory, set a **battery type** (CR2032, CR123A, 18650, AA, AAA, other), when it was **last changed**, and a **change interval in months** (red dots and lights default to 12). **Changed battery today** records the date and keeps a history; use **Changed on another date** to backdate, and the ✕ next to a history line undoes it. A battery that is due or overdue appears in **Needs attention** ("Holosun battery due"; it is "soon" within 30 days, shown on the accessory only). When the accessory is attached to a firearm, the firearm page shows a banner for it. MQTT only gets the count (`sensor.ra_batteries_due`).

## Recall watch

**More → Recall watch.** Firearms have no central recall database, so once a day (and when you tap **Check now**) Range Assistant reads a list of manufacturer recall and safety-notice pages and looks for the make and model of each firearm you own. A match is stored with the notice's address, its title and the date it was first seen, and appears in Needs attention as **Possible recall**, with **View notice**, **Dismiss** and **Not my serial**. Dismissed items can be restored.

**This is best effort.** A match only means your model is named on a page; it does not know your serial, and the notice may only cover some serial ranges. Pages change, move or block automated requests, and some makers publish nothing. A model name that is a bare number can be missed, and a generic page can be misread. Always read the notice. Keep checking the maker's own site and the CPSC and ATF sites for anything critical.

- **Privacy:** only public pages are requested, with a short `RangeAssistant/1.7` User-Agent. Nothing about your collection, and never a serial number, is sent to any site. Matching happens inside the add-on.
- **Robustness:** each page has a timeout and a size limit. A page that fails is logged, shown with its reason on the Recall watch page, and never stops the others or the app. The page shows when it last checked.
- **Pages read:** Smith & Wesson, Ruger, Mossberg (recalls and news), Sig Sauer, Springfield Armory, Taurus (GX4 notice), Remington (ammunition warnings and product recalls), Savage, Henry, Tisas 1911 (reprint of the 2024 notice), Kimber, CZ-USA (two notices), Walther, Colt, Canik, and the roundups at smokinggun.org, ShootingWire and Sportsman's Guide. Some sites (currently Mossberg's support page and Sig's safety center) answer automated requests with a 403, so they may show as unreadable; Mossberg's news page is also read.
- **No public recall page found:** Glock, Beretta, Derya and Remington firearms (RemArms). Guns from those makers are only matched where a roundup lists them.
- **Notifications:** set the `recall_notify` option to a notify service, for example `notify.mobile_app_your_phone`, to get a Home Assistant notification for each new hit. The message has the make, model and notice title only, never a serial. Set `recall_watch` to off to stop the daily check; **Check now** still works when you tap it.
- **MQTT:** `sensor.ra_possible_recalls` is the number of open hits.

## Maintenance

On the firearm page:

- **Cleaning interval** by rounds, days, or both ("clean every 500 rounds or 90 days"). Cleaning is due when either is reached. The interval is shown on the firearm page under **Rounds since cleaning** (for example "120 / 500" and "Every 500 rounds or 90 days"); set or change it with **Edit**. With no cleaning logged yet, days count from the first logged range day.
- **Cleanings** are listed newest first. Tap one to change its date, time, or notes, or delete it; rounds since cleaning are recounted.
- **Parts**: recoil springs, extractors, and other wear parts, each with an optional "replace every N rounds". Counts use **lifetime rounds**, including rounds before tracking and adjustments. Adding a part that's already in the gun? Enter the rounds already on it. **Replaced it today** starts the count over and keeps the old part in the history, with how many rounds it lasted. A part past its interval shows **Replace** and appears in Needs attention.

## Wish list

**More → Wish list.** Keep the things you want: name, type, make/model/caliber, links, target and seen price, priority, notes, a photo. Filter by type; the order inside a priority is yours (Move up / Move down). **Got it!** creates the real firearm, accessory or ammo entry with the details copied over and opens it so you can finish it; the wish moves to **Show acquired** and can be reopened. Privacy mode hides the prices. Backups include the wish list.

## Price watch

On a wish-list item, each link has a **Watch price** switch. Turn it on and the app opens the page right away and shows what it found, for example **$199.99 · In stock**, so you can check it read the right price. After that it checks once a day, a few seconds apart per store, and keeps the last 60 prices; the link shows the latest price, the lowest seen and the recent history. **Check now** checks it again on the spot.

The price is read from the product data that stores publish for search engines (and price meta tags as a fallback), with a plain request. Some stores refuse automated requests (for example GrabAGun and Bass Pro answer with a bot check or "Access Denied"); those links show **Blocked**, and the app does not try to get around it. Only public store pages can be watched, never an address on your own network.

Alerts appear under **Price alerts** at the top of the Wish list. Swipe one left for **Open**, **Store** and **Dismiss**, like the gun rows in Needs attention (with a mouse, **Store page** and **Dismiss** sit on the row); tap it to open the item and as a Home Assistant notification; like the rest of the wish list, they never show on Home. Each one is sent once:

- **Price drop:** cheaper than the last check. If the item has a target price, the alert says when it is at or under it.
- **Price up:** more expensive than the last check. This one shows on the page only; it isn't sent to your phone.
- **Out of stock** and **Back in stock**.
- **Link gone:** the page answers "not found", or now sends you to the store's home or search page.
- **No price:** the page loads but no longer shows a price (often out of stock, or "add to cart to see price").
- **Link blocked** or **Store not reachable:** only after 3 checks in a row fail, since stores have bad days.
- **Link working again** when a link that had a problem reads a price again.

Turning **Watch price** off stops the checks and clears that link's open alerts; its history stays. Editing the item keeps the watch and history of any link whose address you didn't change. Price watch has its own switch in **More → Features**. Notifications go to the `price_notify` option, or to `recall_notify` when that is empty. MQTT: `sensor.ra_price_alerts` counts open alerts. Privacy mode hides the dollar amounts.

## Cleaning guides

On each firearm page, **Cleaning guide** holds links you save (a manual PDF, a field-strip video). **Find a guide** opens a YouTube search ("field strip cleaning") or a web search for the owner's manual PDF in your browser. The guide is also linked from **Cleaning due** and from **Log cleaning**. For a few common models the app suggests links you can save with one tap.

## Appearance

**More → Appearance** sets the colors on this device: **System** follows your phone's light or dark setting (the default), **Light** and **Dark** always use that look.

## Privacy mode and PIN

**More → Privacy & PIN.**

- **Privacy mode** hides serial numbers, license numbers, and dollar amounts on screen (they show as dots) and blurs serial photos on the page (tap a serial photo to open it unblurred). Use it for screenshots or when showing the app to someone. On a firearm page, **Show for 10 seconds** reveals the serial. Edit forms, reports, backups, and MQTT are not affected. The setting is saved in the add-on, so it applies on every phone.
- **App PIN** (optional, 4–8 digits) is a second lock inside Home Assistant, which still needs its own login. Each device asks for it once, then stays unlocked for 12 hours or until **Lock now**. After 5 wrong tries the app waits 30 seconds, doubling up to 15 minutes. The PIN is stored as a salted hash in `/data/security.json`. It is not in backup zips, and restoring a zip does not change it.
- **Forgot the PIN?** In Home Assistant, open this add-on's **Configuration**, turn on **Reset app PIN** (`reset_pin`), save, and restart the add-on. The PIN is removed; nothing else changes. Then turn `reset_pin` off again. While it is on, the app won't let you set a new PIN.

## Import from a spreadsheet

**More → Import from a spreadsheet** adds firearms from a CSV file (export one from Excel, Numbers, or Google Sheets). The first row must be column names.

1. Choose the file. Columns are matched to fields by name ("Manufacturer" → Make, "Serial #" → Serial number, "Insured Value" → Current value, and so on). Change any match, or set it to "not imported".
2. The preview shows every row: **Add**, **Skip** (the serial is already in your collection, or repeats an earlier row), or **Problem** (for example a date it can't read). Nothing is saved yet.
3. **Import** adds the "Add" rows in one step. Rows with problems are left out; fix them in the file and import again (rows already added are skipped by serial). Locations that don't exist yet are created. A copy of the database is saved to `/data/backups/pre-csv-import-….db` first.

Dates can be `2023-04-12`, `4/12/2023`, or `Apr 12, 2023`. Prices can include `$` and commas. Up to 2,000 rows and 2 MB per file.

## Insurance report

**More → Insurance report** builds a PDF for the firearms you pick, with the details you choose: serial numbers, serial photos, current values, purchase details, storage locations, round counts, notes, firearm photos, receipts, and licenses. Your last choice of details is remembered on that device. When serials and licenses are both left out, the PDF no longer says it contains them. **Backup and restore** still has the full PDF and the printable HTML.

## Backups and export

**Home Assistant backups** include the add-on's `/data`: a consistent copy of the database, every photo and attachment, the PIN file and the safety copies. The add-on keeps running during the backup (`backup: hot`). It keeps a consistent copy of the database in `/data/ha-backup`, written when the add-on starts, when it stops, every 6 hours if the database changed, and just before each backup. The live database files are left out of the backup, because a running database in WAL mode is several files that could be copied at different moments. Because the copy is refreshed when the add-on stops, a backup taken while the add-on is stopped still has the database. Thumbnails and temporary files are left out; they can be rebuilt.

More → Backup and restore shows a **Backups** card: "Included in Home Assistant backups. Last captured: …" and the time of your last manual export.

**To restore from a Home Assistant backup:** restore the backup (or just this add-on) from Settings → System → Backups, then start the add-on. The live database is not in the backup, so the add-on puts the consistent copy in place when it starts. Nothing else is needed.

### Keep a copy off this machine

Backups stored only on the Home Assistant machine are lost with it. Home Assistant can send its backups to other places:

1. If you want Google Drive, add the **Google Drive** integration (Settings → Devices & services → Add integration → Google Drive) and follow its instructions. It creates a `Home Assistant` folder in your Drive.
2. If you want a NAS such as a Synology, add the network storage with the **Backup** usage (Settings → System → Storage).
3. Go to **Settings → System → Backups**. On the **Automatic backup** card, select **Configure backup settings**. Under **Locations**, turn on Google Drive, your network storage, or both. On the **Backup data** step, make sure **Range Assistant** is included under apps.
4. Save. Home Assistant then copies each automatic backup to those locations.

Backups are encrypted by default, so keep the backup encryption key somewhere safe. The in-app export zip is another copy you can keep elsewhere.

**Export zip:** More → Backup and restore → **Download full backup** makes a zip of the database and every photo that you can keep somewhere else, and restore from the same page. Use it for a copy outside Home Assistant, or to move to another system.

Home Assistant backups include this add-on's `/data` directory:

- `ha-backup/snapshot.sqlite3` — a consistent copy of the database, refreshed at startup, shutdown, every few hours and just before the backup (the live `range_assistant.db`, `-wal` and `-shm` are left out)
- `files/` — original photos and PDFs
- `backups/` — safety copies (and `location-originals-…` if you ran the photo location cleanup before 1.11.4; delete that folder once you no longer need it, since it still holds location data)
- `options.json` — these add-on options

Do not exclude `/data` from backups. That folder is the collection.

The app copies the database into `/data/backups` before it migrates to a new schema, and again before a restore. Updates do not wipe the database. If a restore file is invalid, the live data is left as it was.

**More → Download full backup** saves a zip of `manifest.json`, `data.json`, and every file under `files/`. Keep that zip somewhere other than the Home Assistant box if you want a second copy. **Restore** on the backup page replaces the current collection with the zip. Read the confirmation; a safety copy is written first.

**Insurance report** downloads a PDF or a printable HTML file. It lists every owned firearm with photos, the serial number, extra serialized parts, storage location, purchase details, and current value. Licenses are included with their numbers. That file is for you. It is not uploaded anywhere.

## MQTT entities

Turn MQTT off in the add-on options if you do not want sensors. When it is on:

- Leave **MQTT host** empty to use the Mosquitto add-on via the Supervisor services API (`http://supervisor/services/mqtt`), if that add-on is installed.
- Or set host, port, username, and password for another broker on your network.

Discovery uses the prefix in the options (default `homeassistant`). States are retained. If the add-on stops, entities go unavailable.

**These values are never published:** serial numbers, serial photos, license numbers, holder names, notes and the notes log, malfunction notes, location kinds, purchase details, and the storage location of a specific firearm.

Each owned firearm is a device named from make, model, and caliber (not the serial). Object ids use the firearm's internal id, which does not change if you rename it:

| Entity | Meaning |
| --- | --- |
| `sensor.ra_firearm_<id>_lifetime_rounds` | Lifetime rounds, including the before-tracking estimate and adjustments |
| `sensor.ra_firearm_<id>_rounds_since_cleaning` | Rounds since the last cleaning |
| `sensor.ra_firearm_<id>_last_fired` | Timestamp of the last range day, once one exists |
| `binary_sensor.ra_firearm_<id>_cleaning_due` | On when rounds since cleaning reach the rounds interval, or days since cleaning reach the days interval |
| `sensor.ra_firearm_<id>_malfunctions` | Malfunctions logged in Range Mode (saved range days plus the running session) |

The binary sensor stays off when no interval is set. Set the interval on the firearm page.

Collection device **Range Assistant**:

| Entity | Meaning |
| --- | --- |
| `sensor.ra_gun_count` | Number of owned firearms |
| `sensor.ra_total_value` | Current value of owned firearms plus their attached and loose accessories, USD |
| `sensor.ra_total_rounds` | All logged rounds, `total_increasing` |
| `sensor.ra_days_since_range` | Days since the latest range day |
| `sensor.ra_range_days_this_year` | Range days in the current year |
| `sensor.ra_location_<id>_gun_count` | Guns in that storage location. The friendly name is the location name. |
| `sensor.ra_needs_attention` | Number of rows in Needs attention on Home |
| `sensor.ra_ammo_on_hand` | All ammo on hand, in rounds |
| `sensor.ra_batteries_due` | Optic and light batteries due or overdue (a count; no names) |
| `sensor.ra_possible_recalls` | Open Possible recall items (a count; no names or serials) |
| `sensor.ra_price_alerts` | Open Price watch alerts (a count) |
| `binary_sensor.ra_range_session_active` | On while a Range Mode session is running |
| `sensor.ra_session_rounds` | Rounds counted so far in the running session |
| `sensor.ra_range_nudge` | A ready-made notification line: "Range Mode is ready · 2 guns in your range bag · Needs maintenance: Glock 19". Attributes: `session_active`, `bag_gun_count`, `maintenance_due` (make and model only). Which gun is in which location is never published. |

Each ammo line is a device named from caliber, brand, and load. Cost, notes, and where it is stored are not published:

| Entity | Meaning |
| --- | --- |
| `sensor.ra_ammo_<id>_quantity` | Rounds on hand |
| `binary_sensor.ra_ammo_<id>_low_stock` | On when on-hand is at or under the low-stock alert |

Each license that has an expiration date:

| Entity | Meaning |
| --- | --- |
| `sensor.ra_license_<id>_days_until_expiration` | Days until expiration, named by type and state only |
| `binary_sensor.ra_license_<id>_expiring_soon` | On from the warning window through after expiration |

The window is **License expiration warning** in the options. The default is 90 days. A license with no expiration (many tax stamps) does not get these sensors.

### Example automation

Replace `1` with the firearm id shown in the app's URL (`#/firearms/1`). The friendly name is the make and model, so the notification does not need a serial number.

```yaml
alias: Firearm cleaning due
description: Range Assistant turns on binary_sensor.ra_firearm_1_cleaning_due
triggers:
  - trigger: state
    entity_id: binary_sensor.ra_firearm_1_cleaning_due
    to: "on"
actions:
  - action: notify.notify
    data:
      title: Cleaning due
      message: >-
        {{ trigger.to_state.name }} has reached its cleaning interval.
```

A license reminder, again by type and state, never by number:

```yaml
alias: License expiring soon
triggers:
  - trigger: state
    entity_id: binary_sensor.ra_license_1_expiring_soon
    to: "on"
actions:
  - action: notify.notify
    data:
      title: License expiring
      message: >-
        {{ trigger.to_state.name }} —
        {{ states('sensor.ra_license_1_days_until_expiration') }} days.
```

Low ammo, added to a to-do list:

```yaml
alias: Ammo low
triggers:
  - trigger: state
    entity_id: binary_sensor.ra_ammo_1_low_stock
    to: "on"
actions:
  - action: todo.add_item
    target:
      entity_id: todo.shopping_list
    data:
      item: "Ammo: {{ device_attr(device_id(trigger.entity_id), 'name') }}"
```

A nudge when you arrive at the range. Make a zone for your range first (Settings → Areas, labels & zones → Zones). Replace `zone.gun_club`, `person.you`, and the notify service with yours. To get the link, open Range Assistant from the sidebar and copy the path from the address bar; it looks like `/hassio/ingress/abcd1234_range_assistant`. The add-on does not create this automation for you.

```yaml
alias: Range Assistant nudge at the range
description: Offer Range Mode when I get to the range and no session is running
triggers:
  - trigger: zone
    entity_id: person.you
    zone: zone.gun_club
    event: enter
conditions:
  - condition: state
    entity_id: binary_sensor.ra_range_session_active
    state: "off"
actions:
  - action: notify.mobile_app_your_phone
    data:
      title: At the range? 🎯
      message: "{{ states('sensor.ra_range_nudge') }}"
      data:
        clickAction: /hassio/ingress/abcd1234_range_assistant
        url: /hassio/ingress/abcd1234_range_assistant
        actions:
          - action: URI
            title: Open Range Mode
            uri: /hassio/ingress/abcd1234_range_assistant
```

`clickAction` is for Android and `url` is for iOS. The notification opens the add-on; tap **Range Mode** on Home to start.

`notify.notify` has to be a notify service you actually have, such as the companion app. The sensors only change state; Home Assistant sends the notification.

## Options

| Option | Default | Purpose |
| --- | --- | --- |
| Enable MQTT | on | Publish the sensors above |
| MQTT host | empty | Empty uses the Mosquitto add-on when Supervisor can see it |
| MQTT port | 1883 | Broker port |
| MQTT username / password | empty | Used when a host is set, or filled from Supervisor |
| MQTT discovery prefix | homeassistant | Discovery topic prefix |
| License expiration warning | 90 | Days before expiration for the binary sensor |
| Reset app PIN | off | Turn on and restart to remove a forgotten app PIN. Turn it back off afterwards. |
| Recall watch | on | Check the maker recall pages once a day. Turn off to stop the daily check; **Check now** on the Recall watch page still works. |
| Recall notification service | empty | A notify service, such as `notify.mobile_app_your_phone`, called once for each new Possible recall. Empty sends nothing. |
| Price watch notification service | empty | A notify service for price drops, stock changes and links that stop working. Empty uses the recall notification service. |
| Weather entity | empty | A Home Assistant weather entity, for example `weather.forecast_home`. When set, a range day logged for today (or ended in Range Mode) gets the current weather filled in if you left it blank, and the range day form shows **Fill from Home Assistant**. If Home Assistant can't be reached, the range day saves without weather. |

## If something looks wrong

- The sidebar panel is blank after an update: pull to refresh. The page itself is not cached.
- Rounds since cleaning did not drop: only rounds timestamped after the cleaning are cleared. Same-day rounds later than the cleaning still count. If an older entry has no time, it counts only when that range day was logged after the cleaning.
- MQTT entities never appear: confirm the broker, or install the Mosquitto add-on and leave the host empty. Check the add-on log. The app keeps working when the broker is down.
- A restore was refused: the zip has to be a Range Assistant backup (`format` 1) with every photo file present. The current collection is unchanged.


## Range Guide and planning

Open **More → Range Guide** (also shortcuts on Home and Range days). The guide has collapsible sections with tips, a drill library (Dot Torture, Bill Drill, 5x5, simple group test) and "In the app" callouts that jump to the matching feature.

- **Plan a range day:** pick a date, range, guns, goals and notes. Tap **Add to plan** on any tip or drill to add it as a to-do; you can edit, tick or delete it.
- **Checklist:** each plan has a packing checklist (eye and ear protection, targets, stapler and tape, staple puller, first-aid kit, rag, tool kit, check the range rules) plus a "Pack" and "Load mags" item per gun. Add or remove items; ticks are saved.
- **Range Mode:** when a plan exists for today (or tomorrow), the start screen shows its goals and to-dos, links to the checklist, and preselects its guns. Tap **Skip plan** to ignore it.
- Turn it off under **More → Features → Range Guide & planning**. Your plans stay saved.

## Shot timer and drills

Open **Shot timer** from Range Mode, from **More**, or from a drill in the Range Guide.

- **Start beep after a random delay.** Tap **Start**, get ready, and the timer beeps once somewhere between the two delays you set (2 to 5 seconds to start with). The screen stays on while the timer is open.
- **Par times.** Enter one or more par times in seconds, for example `2.5` or `2, 4`. Each gets a shorter beep.
- **Shots and splits.** With **Hear shots with the microphone** on, the phone listens for each shot and shows your first-shot time and the splits between shots. Use **Test the microphone** and the sensitivity slider to tune it. The microphone also hears the guns next to you, so check the list before you save: tap a shot to remove it. With the microphone off (or blocked), tap **Mark a shot** or **Stop** yourself.
- **Drills.** Bill Drill, El Presidente and Dot Torture are built in, plus a free timer. Add your own under **Drills**: a shot count, a par time, a top score and how a best is judged (fastest clean time, highest score, or highest hit factor).
- **Saving a run.** Enter your score, pick the gun and save. A run saved during Range Mode joins that range day when you cease fire. **Log a score without the timer** saves a score (and a time, if you have one) from a paper timer or a target. With no signal, the run is kept on the phone and sent later.
- **Personal bests.** You see a note when a run beats your best with that gun or on any gun. Each drill shows your best, a range day lists its drill runs, and each gun's page lists its drill bests.
- **iPhone:** the beep follows the ring/silent switch, so turn silent mode off.
- **Microphone access:** browsers only share the microphone over a secure (HTTPS) connection to Home Assistant. If the phone won't share it, the timer still works: tap **Mark a shot** or **Stop**.
- Turn it off under **More → Features → Shot timer and drills**. Saved runs stay. Drills and runs are part of backups; nothing is sent to MQTT.
