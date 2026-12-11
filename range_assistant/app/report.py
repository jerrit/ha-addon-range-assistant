"""Printable collection report. Serials, locations, and photos stay in the file."""

from __future__ import annotations

import base64
import html
import os
import tempfile
from datetime import date
from pathlib import Path

from fpdf import FPDF

from app.photos import jpeg_for_report
from app.repository import get_firearm, list_firearms, list_licenses

_REGULAR = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
_BOLD = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")


def lifetime_text(gun: dict) -> str:
    total = f"{gun.get('lifetime_rounds', 0):,}"
    prior = gun.get("prior_rounds") or 0
    if not prior:
        return total
    mark = "~" if gun.get("prior_rounds_estimated", True) else ""
    return f"{mark}{total} (incl. {mark}{prior:,}{' est.' if mark else ''} before tracking)"


def _money(value) -> str:
    if value is None:
        return "—"
    return f"${value:,.2f}"


def _esc(value) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _groups(conn) -> list[tuple[str, list[dict]]]:
    firearms = [get_firearm(conn, item["id"]) for item in list_firearms(conn, status="owned")]
    buckets: dict[str, list[dict]] = {}
    for gun in firearms:
        buckets.setdefault(gun["location_name"] or "Unassigned", []).append(gun)
    names = sorted((name for name in buckets if name != "Unassigned"), key=str.casefold)
    if "Unassigned" in buckets:
        names.append("Unassigned")
    return [(name, buckets[name]) for name in names]


def _photo_jpeg(files_dir: Path, photo: dict | None) -> bytes | None:
    if not photo:
        return None
    if str(photo.get("content_type", "")).startswith("application/pdf"):
        return None
    return jpeg_for_report(files_dir / photo["filename"])


def build_html(conn, files_dir: Path, today: date) -> str:
    groups = _groups(conn)
    guns = [gun for _, items in groups for gun in items]
    values = [gun["current_value"] for gun in guns if gun["current_value"] is not None]
    total = round(sum(values), 2) if values else 0
    licenses = list_licenses(conn, today, 90)

    def figure(photo: dict | None, caption: str) -> str:
        if photo is None:
            return ""
        blob = _photo_jpeg(files_dir, photo)
        label = _esc(caption)
        if blob is None:
            name = _esc(photo.get("original_name") or photo["filename"])
            return f"<p class='doc'>{label}: {name}</p>"
        encoded = base64.b64encode(blob).decode("ascii")
        return (
            f"<figure><img src='data:image/jpeg;base64,{encoded}' alt='{label}'>"
            f"<figcaption>{label}</figcaption></figure>"
        )

    sections = []
    for location, items in groups:
        blocks = [f"<h2>{_esc(location)}</h2>"]
        for gun in items:
            title = " ".join(part for part in (gun["make"], gun["model"]) if part) or "Firearm"
            extras = "".join(
                f"<li><span>{_esc(item['label'])}</span> {_esc(item['serial'])}</li>"
                for item in gun["serials"]
            )
            photos = figure(gun["photos"]["serial"], "Serial photo")
            photos += "".join(figure(photo, "Photo") for photo in gun["photos"]["gallery"])
            photos += "".join(figure(photo, "Receipt") for photo in gun["photos"]["receipts"])
            photos += "".join(
                (
                    figure(photo, "Document")
                    if "pdf" not in str(photo["content_type"])
                    else f"<p class='doc'>Document: {_esc(photo['original_name'] or 'PDF')}</p>"
                )
                for photo in gun["photos"]["documents"]
            )
            for item in gun["serials"]:
                photos += figure(item["photo"], f"{item['label']} serial photo")
            blocks.append(
                f"""
                <article>
                  <h3>{_esc(title)}</h3>
                  <p class="meta">{_esc(gun['firearm_type'])} · {_esc(gun['caliber'])}</p>
                  <p class="serial-label">Serial number</p>
                  <p class="serial">{_esc(gun['serial']) or "Not recorded"}</p>
                  {"<ul class='parts'>" + extras + "</ul>" if extras else ""}
                  <p><strong>Location:</strong> {_esc(gun['location_name'] or "Unassigned")}</p>
                  <p><strong>Purchased:</strong> {_esc(gun['purchase_date'] or "—")}
                     from {_esc(gun['purchased_from'] or "—")} for {_money(gun['purchase_price'])}</p>
                  <p><strong>Current value:</strong> {_money(gun['current_value'])}</p>
                  <p><strong>Lifetime rounds:</strong> {html.escape(lifetime_text(gun))}</p>
                  {"<p class='notes'>" + _esc(gun['notes']) + "</p>" if gun["notes"] else ""}
                  <div class="photos">{photos}</div>
                </article>
                """
            )
        sections.append("\n".join(blocks))

    license_blocks = []
    for item in licenses:
        front = figure(item["photos"]["front"], "Front")
        back = figure(item["photos"]["back"], "Back")
        linked = (
            f"<p><strong>Linked firearm:</strong> {_esc(item['firearm_label'])}</p>"
            if item["firearm_label"]
            else ""
        )
        license_blocks.append(
            f"""
            <article>
              <h3>{_esc(item['doc_type'])} {_esc(item['issuing_state'])}</h3>
              <p class="serial-label">License number</p>
              <p class="serial">{_esc(item['license_number']) or "Not recorded"}</p>
              <p><strong>Holder:</strong> {_esc(item['holder_name'] or "—")}</p>
              <p><strong>Issued:</strong> {_esc(item['issue_date'] or "—")}
                 · <strong>Expires:</strong> {_esc(item['expiration_date'] or "—")}</p>
              {linked}
              {"<p class='notes'>" + _esc(item['notes']) + "</p>" if item["notes"] else ""}
              <div class="photos">{front}{back}</div>
            </article>
            """
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Range Assistant collection report</title>
<style>
  body {{ font-family: sans-serif; color: #1a1c1e; margin: 24px; }}
  h1 {{ margin-bottom: 0; }}
  .warn {{ color: #6b3a00; }}
  table {{ border-collapse: collapse; width: 100%; margin: 16px 0 28px; }}
  th, td {{ text-align: left; border-bottom: 1px solid #ddd; padding: 6px 8px; vertical-align: top; }}
  .serial {{ font-family: ui-monospace, monospace; font-size: 1.35rem; font-weight: 700; margin: 0 0 8px; }}
  .serial-label {{ text-transform: uppercase; letter-spacing: .08em; font-size: .75rem; margin: 12px 0 0; color: #444; }}
  article {{ break-inside: avoid; border-top: 2px solid #0b3f86; padding: 12px 0 20px; }}
  .photos {{ display: flex; flex-wrap: wrap; gap: 12px; }}
  figure {{ margin: 0; }}
  img {{ width: 220px; height: 160px; object-fit: contain; background: #111; }}
  figcaption, .doc {{ font-size: .8rem; color: #444; }}
  .notes {{ white-space: pre-wrap; }}
  .no-print {{ margin: 12px 0; }}
  @media print {{ .no-print {{ display: none; }} body {{ margin: 0; }} }}
</style>
</head>
<body>
<button class="no-print" onclick="window.print()">Print or save as PDF</button>
<h1>Range Assistant</h1>
<p>Firearm collection report · {_esc(today.isoformat())}</p>
<p class="warn">This report contains serial numbers and license numbers. Keep it private.</p>
<p>{len(guns)} firearms · total current value {_money(total)}</p>
<table>
  <thead><tr><th>Firearm</th><th>Serial</th><th>Location</th><th>Value</th></tr></thead>
  <tbody>
    {"".join(
        "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
            _esc(" ".join(part for part in (gun["make"], gun["model"]) if part)),
            _esc(gun["serial"] or "—"),
            _esc(gun["location_name"] or "Unassigned"),
            _money(gun["current_value"]),
        )
        for gun in guns
    ) or "<tr><td colspan='4'>No firearms recorded.</td></tr>"}
  </tbody>
</table>
{"".join(sections)}
{"<h2>Licenses and documents</h2>" + "".join(license_blocks) if license_blocks else ""}
</body>
</html>
"""


class _Report(FPDF):
    family_name = "Helvetica"
    private = True

    def footer(self):
        self.set_y(-12)
        self.set_font(self.family_name, size=8)
        self.set_text_color(90, 90, 90)
        label = f"Private — contains serial numbers    page {self.page_no()}" if self.private else f"Range Assistant    page {self.page_no()}"
        if self.family_name == "Helvetica":
            label = label.encode("latin-1", "replace").decode("latin-1")
        self.cell(0, 8, label, align="C")


def _latin(value: str, family: str) -> str:
    value = "" if value is None else str(value)
    if family == "Helvetica":
        return value.encode("latin-1", "replace").decode("latin-1")
    return value


REPORT_FIELDS: dict[str, str] = {
    "serials": "Serial numbers",
    "serial_photos": "Serial photos",
    "values": "Current values",
    "purchase": "Purchase date, seller and price",
    "locations": "Storage locations",
    "rounds": "Round counts",
    "notes": "Notes",
    "photos": "Firearm photos",
    "receipts": "Receipts",
    "licenses": "Licenses and documents",
}


def parse_fields(raw: str | None) -> set[str]:
    if raw is None or raw.strip() == "":
        return set(REPORT_FIELDS)
    chosen = {part.strip() for part in raw.split(",") if part.strip()}
    unknown = chosen - set(REPORT_FIELDS) - {"none"}
    if unknown:
        from app.errors import BadInput

        raise BadInput("Unknown report field: " + ", ".join(sorted(unknown)))
    return chosen & set(REPORT_FIELDS)


def build_pdf(conn, files_dir: Path, today: date, ids: list[int] | None = None, fields: set[str] | None = None) -> bytes:
    show = set(REPORT_FIELDS) if fields is None else set(fields)
    groups = _groups(conn)
    if ids is not None:
        wanted = set(ids)
        groups = [(name, [gun for gun in items if gun["id"] in wanted]) for name, items in groups]
        groups = [(name, items) for name, items in groups if items]
        if not groups:
            from app.errors import BadInput

            raise BadInput("Pick at least one owned firearm")
    guns = [gun for _, items in groups for gun in items]
    values = [gun["current_value"] for gun in guns if gun["current_value"] is not None]
    total = round(sum(values), 2) if values else 0.0
    licenses = list_licenses(conn, today, 90) if "licenses" in show else []
    private = bool({"serials", "serial_photos", "licenses"} & show)

    pdf = _Report(format="letter")
    pdf.private = private
    pdf.set_auto_page_break(auto=True, margin=16)
    pdf.set_margins(14, 14, 14)
    family = "Helvetica"
    if _REGULAR.is_file():
        pdf.add_font("DejaVu", "", str(_REGULAR))
        pdf.add_font("DejaVu", "B", str(_BOLD if _BOLD.is_file() else _REGULAR))
        family = "DejaVu"
    pdf.family_name = family

    def say(value, size=11, style="", height=6):
        pdf.set_font(family, style, size)
        pdf.set_text_color(20, 24, 28)
        pdf.multi_cell(0, height, _latin(value, family), new_x="LMARGIN", new_y="NEXT")

    def image_block(blob: bytes | None, caption: str) -> None:
        if not blob:
            return
        if pdf.get_y() > 220:
            pdf.add_page()
        say(caption, size=9, height=5)
        with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as handle:
            try:
                handle.write(blob)
                handle.close()
                pdf.image(handle.name, w=78)
                pdf.ln(2)
            finally:
                os.unlink(handle.name)

    pdf.add_page()
    say("Range Assistant", size=20, style="B", height=10)
    say(f"Firearm collection report · {today.isoformat()}", size=11)
    if private:
        say("This report contains serial numbers or license numbers. Keep it private.", size=10)
    summary = f"{len(guns)} firearm{'s' if len(guns) != 1 else ''}"
    if "values" in show:
        summary += f" · total current value {_money(total)}"
    say(summary, size=12, style="B")
    pdf.ln(2)
    for gun in guns:
        title = " ".join(part for part in (gun["make"], gun["model"]) if part) or "Firearm"
        bits = [title]
        if "serials" in show:
            bits.append(gun["serial"] or "no serial")
        if "locations" in show:
            bits.append(gun["location_name"] or "Unassigned")
        if "values" in show:
            bits.append(_money(gun["current_value"]))
        say("    ".join(bits), size=10, height=5)

    for _location, items in groups:
        for gun in items:
            pdf.add_page()
            title = " ".join(part for part in (gun["make"], gun["model"]) if part) or "Firearm"
            say(title, size=18, style="B", height=9)
            say(f"{gun['firearm_type'] or 'Type not set'} · {gun['caliber'] or 'Caliber not set'}")
            if "serials" in show:
                say("SERIAL NUMBER", size=9, height=5)
                say(gun["serial"] or "Not recorded", size=16, style="B", height=8)
                for item in gun["serials"]:
                    say(f"{item['label']}: {item['serial']}", size=12, style="B")
            if "locations" in show:
                say(f"Location: {gun['location_name'] or 'Unassigned'}")
            if "purchase" in show:
                say(
                    f"Purchased: {gun['purchase_date'] or '—'} from {gun['purchased_from'] or '—'} for {_money(gun['purchase_price'])}"
                )
            if "values" in show:
                say(f"Current value: {_money(gun['current_value'])}")
            if "rounds" in show:
                say(f"Lifetime rounds: {lifetime_text(gun)}")
            if "notes" in show and gun["notes"]:
                say(gun["notes"], size=10)
            if "serial_photos" in show:
                image_block(_photo_jpeg(files_dir, gun["photos"]["serial"]), "Serial photo")
            if "photos" in show:
                for photo in gun["photos"]["gallery"]:
                    image_block(_photo_jpeg(files_dir, photo), photo["caption"] or "Photo")
            if "receipts" in show:
                for photo in gun["photos"]["receipts"]:
                    image_block(_photo_jpeg(files_dir, photo), "Receipt")
            if "serial_photos" in show:
                for item in gun["serials"]:
                    image_block(_photo_jpeg(files_dir, item["photo"]), f"{item['label']} serial photo")

    if licenses:
        pdf.add_page()
        say("Licenses and documents", size=18, style="B", height=10)
        for item in licenses:
            say(f"{item['doc_type']} {item['issuing_state']}".strip(), size=14, style="B", height=8)
            say("LICENSE NUMBER", size=9, height=5)
            say(item["license_number"] or "Not recorded", size=14, style="B", height=7)
            say(f"Holder: {item['holder_name'] or '—'}")
            say(f"Issued: {item['issue_date'] or '—'}    Expires: {item['expiration_date'] or '—'}")
            if item["firearm_label"]:
                say(f"Linked firearm: {item['firearm_label']}")
            if item["notes"]:
                say(item["notes"], size=10)
            image_block(_photo_jpeg(files_dir, item["photos"]["front"]), "Front")
            image_block(_photo_jpeg(files_dir, item["photos"]["back"]), "Back")
            pdf.ln(2)

    output = pdf.output()
    return bytes(output)


_STATUS_WORDS = {
    "owned": "Owned",
    "sold": "Sold",
    "transferred": "Transferred",
    "lost": "Lost",
    "stolen": "Stolen",
}


def _pdf_tools():
    pdf = _Report(format="letter")
    pdf.set_auto_page_break(auto=True, margin=16)
    pdf.set_margins(14, 14, 14)
    family = "Helvetica"
    if _REGULAR.is_file():
        pdf.add_font("DejaVu", "", str(_REGULAR))
        pdf.add_font("DejaVu", "B", str(_BOLD if _BOLD.is_file() else _REGULAR))
        family = "DejaVu"
    pdf.family_name = family

    def say(value, size=11, style="", height=6, color=(20, 24, 28)):
        pdf.set_font(family, style, size)
        pdf.set_text_color(*color)
        pdf.multi_cell(0, height, _latin(value, family), new_x="LMARGIN", new_y="NEXT")

    def image_block(blob: bytes | None, caption: str, width: int = 86) -> None:
        if not blob:
            return
        if pdf.get_y() > 200:
            pdf.add_page()
        say(caption, size=9, height=5, color=(80, 80, 80))
        with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as handle:
            try:
                handle.write(blob)
                handle.close()
                pdf.image(handle.name, w=width)
                pdf.ln(2)
            finally:
                os.unlink(handle.name)

    return pdf, family, say, image_block


def build_theft_pdf(conn, files_dir: Path, today: date, firearm_ids: list[int]) -> bytes:
    """A report to hand to police or an insurer after a loss or theft.

    One page per firearm: identification first (serials and the serial
    photo), then description, purchase proof, attached accessories, and photos.
    """
    guns = [get_firearm(conn, firearm_id) for firearm_id in dict.fromkeys(firearm_ids)]
    pdf, _family, say, image_block = _pdf_tools()

    def rule():
        pdf.set_draw_color(11, 63, 134)
        pdf.set_line_width(0.6)
        y = pdf.get_y() + 1
        pdf.line(14, y, 202, y)
        pdf.ln(3)

    if len(guns) > 1:
        pdf.add_page()
        say("Theft / loss report", size=20, style="B", height=10)
        say(f"Prepared {today.isoformat()} · {len(guns)} firearms", size=11)
        say("Contains serial numbers. Give it only to law enforcement or your insurer.", size=10, color=(107, 58, 0))
        pdf.ln(2)
        rule()
        for gun in guns:
            title = " ".join(part for part in (gun["make"], gun["model"]) if part) or "Firearm"
            say(f"{title} · {gun['caliber'] or 'caliber not set'}", size=12, style="B")
            say(f"Serial {gun['serial'] or 'not recorded'}    Value {_money(gun['total_value'])}", size=11, height=6)
            pdf.ln(1)

    for gun in guns:
        pdf.add_page()
        title = " ".join(part for part in (gun["make"], gun["model"]) if part) or "Firearm"
        detail = gun.get("status_detail") or {}
        status = _STATUS_WORDS.get(gun.get("status") or "owned", "Owned")
        say("Theft / loss report", size=10, style="B", height=5, color=(11, 63, 134))
        say(title, size=20, style="B", height=10)
        say(f"{gun['firearm_type'] or 'Type not set'} · {gun['caliber'] or 'Caliber not set'}", size=12)
        rule()
        say("SERIAL NUMBER", size=9, height=5, color=(80, 80, 80))
        say(gun["serial"] or "Not recorded", size=22, style="B", height=11)
        for item in gun["serials"]:
            say(f"{item['label']} serial: {item['serial']}", size=13, style="B", height=7)
        image_block(_photo_jpeg(files_dir, gun["photos"]["serial"]), "Serial number photo", width=110)
        pdf.ln(1)
        say("STATUS", size=9, height=5, color=(80, 80, 80))
        line = status
        if detail.get("changed_on") and gun.get("status") != "owned":
            line += f" on {detail['changed_on']}"
        say(line, size=13, style="B", height=7)
        if detail.get("counterparty") and gun.get("status") != "owned":
            say(f"Details: {detail['counterparty']}")
        if detail.get("notes") and gun.get("status") != "owned":
            say(detail["notes"], size=10)
        pdf.ln(1)
        say("DESCRIPTION", size=9, height=5, color=(80, 80, 80))
        say(f"Make: {gun['make'] or '—'}    Model: {gun['model'] or '—'}")
        say(f"Type: {gun['firearm_type'] or '—'}    Caliber: {gun['caliber'] or '—'}")
        if gun["notes"]:
            say(f"Distinguishing details / notes: {gun['notes']}", size=10)
        pdf.ln(1)
        say("PURCHASE", size=9, height=5, color=(80, 80, 80))
        say(f"Purchased {gun['purchase_date'] or '—'} from {gun['purchased_from'] or '—'} for {_money(gun['purchase_price'])}")
        say(f"Current value: {_money(gun['current_value'])}" + (f"  (with accessories {_money(gun['total_value'])})" if gun.get("accessory_value") else ""))
        if gun.get("accessories"):
            pdf.ln(1)
            say("ATTACHED ACCESSORIES", size=9, height=5, color=(80, 80, 80))
            for item in gun["accessories"]:
                bits = [item["kind"], item["label"]]
                if item["serial"]:
                    bits.append(f"serial {item['serial']}")
                if item["quantity"] and item["quantity"] > 1:
                    bits.append(f"x{item['quantity']}")
                bits.append(_money(item["current_value"]))
                say(" · ".join(bit for bit in bits if bit), size=10)
        pdf.ln(2)
        say("Reported to: ____________________________    Case / claim number: ____________________", size=10)
        pdf.ln(2)
        for item in gun["serials"]:
            image_block(_photo_jpeg(files_dir, item["photo"]), f"{item['label']} serial photo")
        for photo in gun["photos"]["gallery"]:
            image_block(_photo_jpeg(files_dir, photo), photo["caption"] or "Photo")
        for photo in gun["photos"]["receipts"]:
            image_block(_photo_jpeg(files_dir, photo), "Receipt")
        for photo in gun["photos"]["documents"]:
            image_block(_photo_jpeg(files_dir, photo), photo["caption"] or "Document")
    return bytes(pdf.output())
