"""Range Guide: best practices for a range trip, written to point at what the app can do.

The text lives here (not in the browser) so every "Add to plan" button can name its item
by a stable key, and so callouts for a feature that is switched off are left out.
Each item: id, title, text, optional steps and log (drills), plan (can be added to a plan),
kind (tip, drill) and app (callouts: feature id or None, text, href inside the app).
"""

from __future__ import annotations

import copy

from app.features import states

# Packing list that seeds every new plan's checklist: (key, label).
DEFAULT_CHECKLIST: tuple[tuple[str, str], ...] = (
    ("eye", "Eye protection"),
    ("ear", "Ear protection (plugs and muffs)"),
    ("ammo", "Ammo for every gun"),
    ("targets", "Targets"),
    ("stapler", "Stapler and tape"),
    ("puller", "Staple puller"),
    ("firstaid", "First-aid / bleed kit"),
    ("rag", "Rag"),
    ("tools", "Small tool kit"),
    ("rules", "Check range rules, hours, caliber limits, reservations"),
)


def _app(text: str, href: str, feature: str | None = None) -> dict:
    return {"feature": feature, "text": text, "href": href}


def _item(key: str, title: str, text: str, *, kind: str = "tip", plan: bool = True, steps=None, log: str = "", app=None) -> dict:
    return {
        "id": key,
        "title": title,
        "text": text,
        "kind": kind,
        "plan": plan,
        "steps": list(steps or []),
        "log": log,
        "app": list(app or []),
    }


SECTIONS: tuple[dict, ...] = (
    {
        "id": "before",
        "title": "Before you go",
        "summary": "Most bad range days are packing and planning problems. Ten minutes at home fixes them.",
        "items": [
            _item("before.pack", "Pack the bag", "Eye and ear protection (plugs under muffs for indoor ranges), targets, a stapler and tape, a staple puller, a first-aid or bleed kit, a rag, and a small tool kit.",
                  app=[_app("Every plan gets this packing list as a checklist you can tick off.", "#/more/guide/plans")]),
            _item("before.mags", "Load mags at home", "Loading magazines on the bench is faster and calmer than doing it at the line, and your range time goes to shooting.",
                  app=[_app("Each gun you plan adds a \"Load mags\" item to the checklist.", "#/more/guide/plans")]),
            _item("before.rules", "Check the range", "Look up the rules, hours, caliber and ammo limits (steel core, rifle rounds on pistol bays), and whether you need a reservation. Rules change, so check again before a new range.",
                  app=[_app("Past range names come back as quick picks when you plan or start Range Mode.", "#/session/start")]),
            _item("before.goals", "Set one or two goals", "Pick one or two things to work on: a drill, a new gun, a grip fix. A goal turns a pile of rounds into practice.",
                  app=[_app("Write goals on the plan and see them again when you start Range Mode.", "#/more/guide/plans")]),
            _item("before.ammo", "Know what ammo you have", "Count your ammo before you leave so you do not run short or bring the wrong caliber.",
                  app=[_app("Ammo tracking shows what is on hand and takes rounds off after the range day.", "#/more/ammo", "ammo")]),
        ],
    },
    {
        "id": "at",
        "title": "At the range",
        "summary": "Slow is smooth, smooth is fast. Keep sets short and pay attention to what the target says.",
        "items": [
            _item("at.warmup", "Warm up slowly", "Start with slow, deliberate fire. Accuracy comes before speed. Add speed only when your groups stay tight."),
            _item("at.sets", "Short, focused sets", "Shoot a small set, look at the target, change one thing, repeat. Reviewing targets teaches more than dumping a mag."),
            _item("at.rotate", "Rotate guns to manage fatigue", "Swap guns every so often. It keeps you fresh and shows you which gun you shoot best.",
                  app=[_app("Range Mode counts each gun separately with one-tap round buttons.", "#/session/start")]),
            _item("at.standard", "Shoot one standard drill every trip", "Pick one drill (see the drill library) and shoot it every time. The scores over many trips show real progress."),
            _item("at.malf", "Note every malfunction", "When a gun jams, write down which gun, which magazine and which ammo. A pattern points at the real cause.",
                  app=[_app("Log a malfunction in Range Mode with a tap. It shows up on the range day.", "#/session/start", "malfunctions"),
                       _app("Pick the ammo lot per gun so a bad box shows up.", "#/session/start", "ammo")]),
        ],
    },
    {
        "id": "after",
        "title": "After the range",
        "summary": "The trip is not over when you leave the lane.",
        "items": [
            _item("after.clean", "Clean within a day or two", "Clean and lightly lube while the session is fresh, and check the gun over while it is in pieces.",
                  app=[_app("Maintenance reminders count rounds since the last cleaning.", "#/firearms", "maintenance")]),
            _item("after.notes", "Jot down what worked and what to fix", "Two lines is enough: what went well and the one thing to fix next time.",
                  app=[_app("Add notes and target photos on the range day page.", "#/range")]),
            _item("after.restock", "Restock", "Refill ammo, targets, tape, staples and anything you used from the first-aid kit.",
                  app=[_app("Low-stock alerts tell you when an ammo lot runs low.", "#/more/ammo", "ammo")]),
        ],
    },
    {
        "id": "safety",
        "title": "Safety and etiquette",
        "summary": "Know these cold. They matter more than any drill.",
        "items": [
            _item("safety.rules", "The four rules", "1. Treat every gun as loaded. 2. Never point at anything you are not willing to destroy. 3. Keep your finger off the trigger until your sights are on target and you decided to shoot. 4. Know your target, what is in front of it and what is behind it.", plan=False),
            _item("safety.commands", "Range commands", "Listen to the range officer. \"Cold range\" means guns down, unloaded, away from the line, and nobody goes forward. \"Hot range\" means you may load and shoot. Follow every command, even if you think you know better.", plan=False),
            _item("safety.cease", "Cease fire", "When anyone calls cease fire, stop, finger off the trigger, gun pointed downrange, and wait. Do not touch the gun until the range is declared safe.", plan=False),
            _item("safety.brass", "Brass etiquette", "Do not kick brass into the next lane. Ask before taking someone else's brass. Sweep your own brass out of the walkway.", plan=False),
            _item("safety.squib", "Squib and hang-fire", "A weak pop, a push without the usual recoil, or a click and a delay: stop, keep the gun pointed downrange, and wait at least 30 seconds before opening it. If you suspect a squib, unload the gun and check that the barrel is clear before you shoot again. Never fire a second round behind a stuck bullet.", plan=False),
        ],
    },
    {
        "id": "drills",
        "title": "Drill library",
        "summary": "Pick one, shoot it every trip, and write down the score.",
        "items": [
            _item("drill.dot", "Dot Torture", "A well-known 50-round pistol drill: ten dots on one target, each with its own number of shots from a set distance.",
                  kind="drill",
                  steps=["Use a Dot Torture target (search for one, or draw ten dots about the size of a quarter).",
                         "Shoot from 3 to 5 yards, one hand or two hands as the target says for each dot.",
                         "Score one point per hit (50 possible) and keep it slow and clean. Many shooters restart after a miss to build focus."],
                  log="Score out of 50, distance, gun and ammo. Note the dot that gave you trouble.",
                  app=[_app("Save the score with the shot timer and keep your best for each gun.", "#/timer?drill=drill.dot", "shot_timer"),
                       _app("Log the score in the range day notes and add a target photo.", "#/range")]),
            _item("drill.bill", "Bill Drill", "Six shots, one target, as fast as you can keep them in the zone. It measures how fast you can shoot accurately.",
                  kind="drill",
                  steps=["Start at 7 yards, gun ready.",
                         "On the beep or your own start, fire six rounds as fast as you can keep them in the A-zone.",
                         "Reload and repeat a few times, and slow down if the hits spread."],
                  log="Total time for six rounds, how many hits in the zone, distance, gun.",
                  app=[_app("Run it with the shot timer: a random start beep, your splits and your best time.", "#/timer?drill=drill.bill", "shot_timer"),
                       _app("Round buttons in Range Mode count the mags without slowing you down.", "#/session/start")]),
            _item("drill.elpres", "El Presidente", "A classic 12-round drill on three targets with a reload. It tests the turn, transitions between targets and a fast reload.",
                  kind="drill",
                  steps=["Set three targets side by side about a yard apart, 10 yards away. Load two mags with six rounds each.",
                         "Start facing away from the targets, hands up or at your sides, gun holstered. Only do the turn and the draw if your range allows it.",
                         "On the beep, turn, draw, and fire two rounds on each target. Reload, then two more on each target.",
                         "Score each hit (A zone 5, C 3, D 1, 60 possible) and divide the points by the time. That is your hit factor."],
                  log="Time, points out of 60, hit factor, distance, gun.",
                  app=[_app("The shot timer works out the hit factor and keeps your best.", "#/timer?drill=drill.elpres", "shot_timer")]),
            _item("drill.5x5", "5x5", "Five shots at five targets (or five groups) with a time limit. It trains a steady rhythm and shows your control.",
                  kind="drill",
                  steps=["Set up five targets or five aiming points, about 5 to 7 yards.",
                         "Fire five shots on each target in a fixed time (for example 5 seconds per target).",
                         "Total your hits. Shorten the time as your score goes up."],
                  log="Hits out of 25, time per target, distance, gun.",
                  app=[_app("Note the score on the range day page next to the rounds.", "#/range")]),
            _item("drill.group", "Simple group test", "Five slow shots from a rest, measured. It tells you what the gun and ammo can do when you do your part.",
                  kind="drill",
                  steps=["Set a target at 10 yards (25 for a rifle) and use a rest.",
                         "Fire five slow shots at the same aiming point.",
                         "Measure the widest spread between the centers of the two farthest holes."],
                  log="Group size, distance, gun, ammo lot and optic or sights. Compare different ammo with the same gun.",
                  app=[_app("Pick the ammo lot for each gun in Range Mode to compare loads.", "#/session/start", "ammo")]),
        ],
    },
    {
        "id": "newgun",
        "title": "First trip with a new gun",
        "summary": "Trust is earned in rounds, not on day one.",
        "items": [
            _item("newgun.check", "Function check at home", "Before the range, field strip the gun, look it over, clean and lube it, and run the safe function check from the manual with an empty gun."),
            _item("newgun.zero", "Zero the sights or optic", "Shoot a slow group at a short distance and adjust until the group sits where you want. Check it again at your normal distance.",
                  app=[_app("Log optic and light batteries so a dead dot does not ruin the trip.", "#/more/accessories", "batteries")]),
            _item("newgun.trust", "Earn trust before carry", "Many instructors suggest a few hundred rounds with no malfunctions, with the ammo you plan to carry, before you trust a gun. Count the rounds and note every stoppage.",
                  app=[_app("Lifetime and since-cleaning round counts are on each firearm's page.", "#/firearms"),
                       _app("Malfunction notes show whether the gun is clean so far.", "#/session/start", "malfunctions")]),
            _item("newgun.breakin", "Break-in cleaning", "Clean the gun after the first trip and again after the break-in rounds your manual suggests, and look for wear or loose parts.",
                  app=[_app("Set a cleaning interval and get a reminder by rounds.", "#/firearms", "maintenance")]),
        ],
    },
    {
        "id": "newshooter",
        "title": "Bringing a new shooter",
        "summary": "The goal is a safe, fun first trip they want to repeat.",
        "items": [
            _item("newshooter.rent", "Rent first", "Let them try a few rented guns at the range before anyone buys. A small .22 or a mild 9mm is a friendly place to start."),
            _item("newshooter.coach", "Coach lightly", "Cover the four rules and range commands, show one thing at a time, keep sessions short, and stop while it is still fun."),
            _item("newshooter.loaner", "Log their gun as a loaner", "If they bring or borrow a gun, add it as a loaner so the rounds count without cluttering your collection.",
                  app=[_app("Use the Loaner button in Range Mode to add a buddy's gun in seconds.", "#/session/start", "loaners")]),
        ],
    },
)


def _flat() -> dict[str, dict]:
    return {item["id"]: item for section in SECTIONS for item in section["items"]}


def find_item(key: str) -> dict | None:
    return _flat().get(key)


def guide(conn) -> dict:
    """The guide with callouts for switched-off features removed."""
    on = states(conn)
    sections = copy.deepcopy(list(SECTIONS))
    for section in sections:
        for item in section["items"]:
            item["app"] = [call for call in item["app"] if call["feature"] is None or on.get(call["feature"], True)]
    return {"sections": sections, "checklist": [{"key": key, "label": label} for key, label in DEFAULT_CHECKLIST]}
