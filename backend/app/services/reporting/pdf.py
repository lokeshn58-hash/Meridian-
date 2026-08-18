"""PDF report generation (ReportLab).

Per property, exactly four pages — the format is proven and must not be
simplified:

  1  overall score, four pillar traffic lights, monthly value at risk,
     price-vs-rating quadrant against the local cluster
  2  pillar-by-pillar findings with the working shown for every checkpoint
  3  the money page — every leak, quantified, each labelled MEASURED or
     MODELED, always quoting the conservative end
  4  "Your first 30 days" — three dated actions, then the retainer offer
     and signature line

Plus a one-page cluster intelligence summary per run.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from reportlab.lib.colors import Color, HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as pdfcanvas
from sqlalchemy import select

from ... import config
from ...db import session_scope
from ...models import Property, PropertySnapshot, ReportArtifact, Run, Score
from ...settings_env import get_env_settings
from . import cluster_summary

PAGE_W, PAGE_H = A4
MARGIN = 42.0
CONTENT_W = PAGE_W - 2 * MARGIN

INK = HexColor("#12232E")
MUTED = HexColor("#5C6B73")
LINE = HexColor("#D6DEE1")
PAPER = HexColor("#F5F8F9")
ACCENT = HexColor("#0B6E8F")
GREEN = HexColor("#1E8E5A")
AMBER = HexColor("#D08A16")
RED = HexColor("#C0392B")
FLAG = HexColor("#7B2D8E")

FONT_CANDIDATES = [
    ("DejaVuSans", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
     "DejaVuSans-Bold", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ("LiberationSans", "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
     "LiberationSans-Bold", "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
]

_font_state: dict[str, Any] | None = None


def fonts() -> dict[str, Any]:
    """Register a Unicode TTF if one is available; fall back to Helvetica."""
    global _font_state
    if _font_state is not None:
        return _font_state

    custom = config.get("report.unicode_font_path")
    candidates = list(FONT_CANDIDATES)
    if custom:
        candidates.insert(0, ("AuditFont", custom, "AuditFont", custom))

    for regular_name, regular_path, bold_name, bold_path in candidates:
        if not (Path(regular_path).exists() and Path(bold_path).exists()):
            continue
        try:
            pdfmetrics.registerFont(TTFont(regular_name, regular_path))
            if bold_name != regular_name:
                pdfmetrics.registerFont(TTFont(bold_name, bold_path))
            face = pdfmetrics.getFont(regular_name).face
            _font_state = {
                "regular": regular_name,
                "bold": bold_name,
                "unicode": True,
                "glyphs": set(getattr(face, "charToGlyph", {})),
            }
            return _font_state
        except Exception:  # pragma: no cover - font registration is environmental
            continue

    _font_state = {"regular": "Helvetica", "bold": "Helvetica-Bold", "unicode": False, "glyphs": None}
    return _font_state


ASCII_FALLBACK = {
    "₹": "Rs.", "★": "*", "—": "-", "–": "-", "−": "-", "“": '"', "”": '"',
    "’": "'", "‘": "'", "…": "...", "≥": ">=", "≤": "<=", "×": "x", "·": "-",
}


def safe(text: Any) -> str:
    """Drop glyphs the chosen font cannot draw, flagging that we did.

    Tamil-script review quotes are the usual case: they are stored and shown in
    the app, but no bundled PDF font carries Tamil glyphs, so rather than emit
    tofu boxes the PDF says the quote is non-Latin and points back to the app.
    """
    state = fonts()
    text = "" if text is None else str(text)
    if not state["unicode"]:
        for source, replacement in ASCII_FALLBACK.items():
            text = text.replace(source, replacement)
    glyphs = state["glyphs"]
    if not glyphs:
        return "".join(ch if ord(ch) < 128 else "?" for ch in text)

    out: list[str] = []
    dropped = False
    for ch in text:
        if ch in "\n\t " or ord(ch) in glyphs:
            out.append(ch)
        else:
            dropped = True
    result = "".join(out)
    if dropped:
        result = (result.strip() + " [non-Latin text omitted — view in app]").strip()
    return result


def wrap(canvas: pdfcanvas.Canvas, text: str, font: str, size: float, width: float) -> list[str]:
    words = safe(text).split()
    lines: list[str] = []
    current = ""
    for word in words:
        trial = f"{current} {word}".strip()
        if canvas.stringWidth(trial, font, size) <= width:
            current = trial
        else:
            if current:
                lines.append(current)
            while canvas.stringWidth(word, font, size) > width and len(word) > 1:
                cut = len(word)
                while cut > 1 and canvas.stringWidth(word[:cut], font, size) > width:
                    cut -= 1
                lines.append(word[:cut])
                word = word[cut:]
            current = word
    if current:
        lines.append(current)
    return lines


def draw_text(canvas: pdfcanvas.Canvas, text: str, x: float, y: float, width: float,
              font: str, size: float, colour: Color = INK, leading: float | None = None) -> float:
    leading = leading or size * 1.32
    canvas.setFont(font, size)
    canvas.setFillColor(colour)
    for line in wrap(canvas, text, font, size, width):
        canvas.drawString(x, y, line)
        y -= leading
    return y


# --------------------------------------------------------------------------
# tiny flow layout: measure first, then draw — the report is a fixed 4 pages,
# so content has to be fitted to the page rather than allowed to spill over.
# --------------------------------------------------------------------------

Row = dict[str, Any]


def row_text(text: str, font_key: str = "regular", size: float = 8.0, colour: Color = INK,
             indent: float = 0.0, gap: float = 0.0, max_lines: int | None = None) -> Row:
    return {"kind": "text", "text": text, "font_key": font_key, "size": size,
            "colour": colour, "indent": indent, "gap": gap, "max_lines": max_lines}


def row_chips(chips: list[tuple[str, Color, Color]], indent: float = 0.0, gap: float = 2.0) -> Row:
    return {"kind": "chips", "chips": chips, "indent": indent, "gap": gap}


def row_bar(label: str, value: float, gap: float = 6.0) -> Row:
    return {"kind": "bar", "label": label, "value": value, "gap": gap}


def row_rule(gap: float = 4.0) -> Row:
    return {"kind": "rule", "gap": gap}


def row_space(height: float) -> Row:
    return {"kind": "space", "height": height, "gap": 0.0}


def row_marker(colour: Color, gap: float = 0.0) -> Row:
    """Coloured tick drawn beside the next text row."""
    return {"kind": "marker", "colour": colour, "gap": gap}


def measure(c: pdfcanvas.Canvas, rows: list[Row], width: float) -> float:
    f = fonts()
    total = 0.0
    for row in rows:
        total += row.get("gap", 0.0)
        kind = row["kind"]
        if kind == "text":
            lines = wrap(c, row["text"], f[row["font_key"]], row["size"], width - row["indent"])
            if row.get("max_lines"):
                lines = lines[: row["max_lines"]]
            total += len(lines) * row["size"] * 1.3
        elif kind == "chips":
            total += 13.0
        elif kind == "bar":
            total += 18.0
        elif kind == "rule":
            total += 1.0
        elif kind == "space":
            total += row["height"]
    return total


def render(c: pdfcanvas.Canvas, rows: list[Row], x: float, y: float, width: float) -> float:
    f = fonts()
    pending_marker: Color | None = None
    for row in rows:
        y -= row.get("gap", 0.0)
        kind = row["kind"]
        if kind == "text":
            lines = wrap(c, row["text"], f[row["font_key"]], row["size"], width - row["indent"])
            if row.get("max_lines"):
                lines = lines[: row["max_lines"]]
            leading = row["size"] * 1.3
            if pending_marker is not None and lines:
                c.setFillColor(pending_marker)
                c.rect(x, y - leading + 3, 3, leading - 1, stroke=0, fill=1)
                pending_marker = None
            c.setFont(f[row["font_key"]], row["size"])
            c.setFillColor(row["colour"])
            for line in lines:
                y -= leading
                c.drawString(x + row["indent"], y + 2, line)
        elif kind == "chips":
            cursor = x + row["indent"]
            y -= 13.0
            for label, colour, text_colour in row["chips"]:
                cursor = chip(c, cursor, y + 1, label, colour, text_colour, 6.5)
        elif kind == "bar":
            y -= 18.0
            c.setFillColor(INK)
            c.rect(x, y, width, 17, stroke=0, fill=1)
            c.setFillColor(HexColor("#FFFFFF"))
            c.setFont(f["bold"], 9)
            c.drawString(x + 8, y + 5, safe(row["label"]))
            c.setFillColor(score_colour(row["value"]))
            c.circle(x + width - 58, y + 8.5, 4.5, stroke=0, fill=1)
            c.setFillColor(HexColor("#FFFFFF"))
            c.setFont(f["bold"], 9)
            c.drawRightString(x + width - 8, y + 5, safe(f"{row['value']:.0f}/100"))
        elif kind == "rule":
            y -= 1.0
            c.setStrokeColor(LINE)
            c.setLineWidth(0.5)
            c.line(x, y, x + width, y)
        elif kind == "marker":
            pending_marker = row["colour"]
        elif kind == "space":
            y -= row["height"]
    return y


def score_colour(value: float) -> Color:
    if value >= 70:
        return GREEN
    if value >= 45:
        return AMBER
    return RED


def money(value: float) -> str:
    symbol = config.get("report.currency_symbol", "₹")
    return f"{symbol}{value:,.0f}"


# --------------------------------------------------------------------------
# shared chrome
# --------------------------------------------------------------------------


def page_header(c: pdfcanvas.Canvas, title: str, subtitle: str) -> float:
    f = fonts()
    c.setFillColor(INK)
    c.rect(0, PAGE_H - 74, PAGE_W, 74, stroke=0, fill=1)
    c.setFillColor(HexColor("#FFFFFF"))
    c.setFont(f["bold"], 15)
    c.drawString(MARGIN, PAGE_H - 40, safe(title))
    c.setFont(f["regular"], 9)
    c.setFillColor(HexColor("#B9C6CC"))
    c.drawString(MARGIN, PAGE_H - 56, safe(subtitle))
    operator = config.get("report.operator_name", "PropertyAudit")
    c.setFont(f["regular"], 9)
    c.drawRightString(PAGE_W - MARGIN, PAGE_H - 40, safe(operator))
    c.drawRightString(PAGE_W - MARGIN, PAGE_H - 56, safe(date.today().strftime("%d %b %Y")))
    return PAGE_H - 100


FOOTER_TOP = 66.0

DISCLAIMER = (
    "Scores are computed against the local cluster discovered in this run. Every checkpoint shows "
    "observed value | cluster median | gap. Monetary figures are labelled MEASURED or MODELED and "
    "quoted at the conservative end."
)


def page_footer(c: pdfcanvas.Canvas, page_no: int, total: int, note: str = "") -> None:
    f = fonts()
    c.setStrokeColor(LINE)
    c.setLineWidth(0.6)
    c.line(MARGIN, FOOTER_TOP, PAGE_W - MARGIN, FOOTER_TOP)
    c.setFont(f["regular"], 7.5)
    c.setFillColor(MUTED)
    c.drawString(MARGIN, FOOTER_TOP - 12, safe(note))
    c.drawRightString(PAGE_W - MARGIN, FOOTER_TOP - 12, f"Page {page_no} of {total}")
    draw_text(c, DISCLAIMER, MARGIN, FOOTER_TOP - 24, CONTENT_W, f["regular"], 6.5, MUTED, leading=8)


def chip(c: pdfcanvas.Canvas, x: float, y: float, text: str, colour: Color,
         text_colour: Color = HexColor("#FFFFFF"), size: float = 7.5) -> float:
    f = fonts()
    label = safe(text)
    width = c.stringWidth(label, f["bold"], size) + 12
    c.setFillColor(colour)
    c.roundRect(x, y - 2, width, 13, 3, stroke=0, fill=1)
    c.setFillColor(text_colour)
    c.setFont(f["bold"], size)
    c.drawString(x + 6, y + 2, label)
    return x + width + 6


# --------------------------------------------------------------------------
# data loading
# --------------------------------------------------------------------------


def load_report_data(run_id: int, property_id: int) -> dict[str, Any]:
    with session_scope() as session:
        row = session.execute(
            select(Score, Property, PropertySnapshot)
            .join(Property, Property.id == Score.property_id)
            .join(
                PropertySnapshot,
                (PropertySnapshot.run_id == Score.run_id)
                & (PropertySnapshot.property_id == Score.property_id),
            )
            .where(Score.run_id == run_id, Score.property_id == property_id)
        ).first()
        if row is None:
            raise ValueError(f"no score for property {property_id} in run {run_id}")
        score, prop, snapshot = row
        run = session.get(Run, run_id)
        peers = session.execute(
            select(Score, PropertySnapshot, Property)
            .join(
                PropertySnapshot,
                (PropertySnapshot.run_id == Score.run_id)
                & (PropertySnapshot.property_id == Score.property_id),
            )
            .join(Property, Property.id == Score.property_id)
            .where(Score.run_id == run_id)
        ).all()

        peer_points = [
            {
                "name": peer_prop.name,
                "rating": peer_snap.rating,
                "price_level": peer_snap.price_level,
                "adr": ((peer_score.pillars or {}).get("pricing", {}) or {}).get("adr"),
                "is_subject": peer_prop.id == property_id,
                "quality": peer_score.quality_score,
            }
            for peer_score, peer_snap, peer_prop in peers
        ]
        return {
            "run": {
                "id": run.id,
                "label": run.label,
                "cluster": run.cluster or {},
                "stats": run.stats or {},
                "finished_at": run.finished_at,
                "source": (run.stats or {}).get("source", "google_places_api"),
            },
            "property": {
                "id": prop.id,
                "name": prop.name,
                "address": prop.address,
                "phone": prop.phone,
                "website": prop.website,
                "place_id": prop.place_id,
                "maps": prop.google_maps_uri,
            },
            "snapshot": {
                "rating": snapshot.rating,
                "reviews": snapshot.review_count,
                "photos": snapshot.photo_count,
                "price_level": snapshot.price_level,
                "hero": snapshot.hero_analysis,
                "booking_links": snapshot.booking_links or [],
                "fetched_at": snapshot.fetched_at,
                "snapshot_id": snapshot.id,
            },
            "score": {
                "quality": score.quality_score,
                "priority": score.priority_score,
                "tier": score.tier,
                "pillars": score.pillars or {},
                "pillar_scores": {
                    "pictures": score.pictures,
                    "content": score.content,
                    "communication": score.communication,
                    "pricing": score.pricing,
                },
                "leaks": score.leaks or [],
                "monthly_low": score.monthly_value_lost_low or 0,
                "monthly_high": score.monthly_value_lost_high or 0,
                "coverage": score.coverage or {},
                "flag_risk": score.flag_risk,
                "flag_reasons": score.flag_reasons or [],
                "complaints": score.complaints or {},
                "top_finding": score.top_finding,
            },
            "peers": peer_points,
        }


# --------------------------------------------------------------------------
# page 1
# --------------------------------------------------------------------------


def _quadrant(c: pdfcanvas.Canvas, data: dict[str, Any], x: float, y: float,
              width: float, height: float) -> None:
    f = fonts()
    peers = [p for p in data["peers"] if p["rating"] is not None]
    use_adr = sum(1 for p in peers if p.get("adr")) >= 3
    xs = [(p.get("adr") if use_adr else p.get("price_level")) for p in peers]
    xs = [v for v in xs if v is not None]
    if not xs or not peers:
        c.setFont(f["regular"], 8)
        c.setFillColor(MUTED)
        c.drawString(x, y + height / 2, safe("Not enough cluster data to plot the quadrant."))
        return

    x_min, x_max = min(xs), max(xs)
    if x_max - x_min < 1e-6:
        x_min, x_max = x_min - 0.5, x_max + 0.5
    ratings = [p["rating"] for p in peers]
    y_min, y_max = min(ratings) - 0.15, max(ratings) + 0.15

    c.setFillColor(PAPER)
    c.rect(x, y, width, height, stroke=0, fill=1)
    c.setStrokeColor(LINE)
    c.setLineWidth(0.7)
    c.rect(x, y, width, height, stroke=1, fill=0)

    med_x = sorted(xs)[len(xs) // 2]
    med_y = sorted(ratings)[len(ratings) // 2]

    def px(value: float) -> float:
        return x + width * (value - x_min) / (x_max - x_min)

    def py(value: float) -> float:
        return y + height * (value - y_min) / (y_max - y_min)

    c.setDash(2, 2)
    c.setStrokeColor(HexColor("#9FB3BB"))
    c.line(px(med_x), y, px(med_x), y + height)
    c.line(x, py(med_y), x + width, py(med_y))
    c.setDash()

    c.setFont(f["regular"], 6.5)
    c.setFillColor(MUTED)
    c.drawString(x + 4, y + height - 10, safe("under-priced / well rated"))
    c.drawRightString(x + width - 4, y + height - 10, safe("premium / well rated"))
    c.drawString(x + 4, y + 6, safe("cheap / weak rating"))
    c.drawRightString(x + width - 4, y + 6, safe("over-priced for rating"))

    for index, peer in enumerate(peers):
        value = peer.get("adr") if use_adr else peer.get("price_level")
        if value is None:
            continue
        cx, cy = px(value), py(peer["rating"])
        if not use_adr:
            # Price levels are a coarse 1–4 band, so identical x values stack.
            # A small deterministic jitter keeps every property visible.
            cx += ((index % 5) - 2) * 6.0
        if peer["is_subject"]:
            c.setFillColor(RED)
            c.circle(cx, cy, 5.0, stroke=0, fill=1)
            c.setFont(f["bold"], 7)
            c.drawString(min(cx + 8, x + width - 60), cy - 2, safe("THIS PROPERTY"))
        else:
            c.setFillColor(HexColor("#9FB3BB"))
            c.circle(cx, cy, 3.0, stroke=0, fill=1)

    c.setFont(f["regular"], 7)
    c.setFillColor(MUTED)
    c.drawString(x, y - 11, safe("Captured rate (₹)" if use_adr else "Google price level (1–4)"))
    c.saveState()
    c.translate(x - 9, y)
    c.rotate(90)
    c.drawString(0, 0, safe("Google rating"))
    c.restoreState()


def page_one(c: pdfcanvas.Canvas, data: dict[str, Any]) -> None:
    f = fonts()
    prop, score, snap = data["property"], data["score"], data["snapshot"]
    y = page_header(
        c,
        prop["name"],
        f"{prop.get('address') or ''} · audit cluster: {data['run']['label']}",
    )

    tier = score["tier"]
    tier_colour = {"A": RED, "B": AMBER, "C": GREEN, "D": MUTED, "FLAG": FLAG}.get(tier, MUTED)
    tier_text = "FLAG-RISK" if tier == "FLAG" else f"TIER {tier}"
    chip(c, MARGIN, y, tier_text, tier_colour)
    chip(c, MARGIN + 90, y, f"{snap['rating'] or '—'}★  {snap['reviews'] or 0} reviews", HexColor("#E8EEF0"), INK)

    y -= 34
    # --- score blocks -----------------------------------------------------
    block_w = (CONTENT_W - 14) / 2
    for index, (label, value, sub) in enumerate(
        [
            ("Overall property score", score["quality"], "0–100, higher = running well"),
            ("Acquisition priority", score["priority"], "0–100, higher = audit this first"),
        ]
    ):
        bx = MARGIN + index * (block_w + 14)
        c.setFillColor(PAPER)
        c.roundRect(bx, y - 62, block_w, 62, 5, stroke=0, fill=1)
        c.setFillColor(MUTED)
        c.setFont(f["regular"], 8)
        c.drawString(bx + 12, y - 16, safe(label.upper()))
        c.setFillColor(score_colour(value) if index == 0 else ACCENT)
        c.setFont(f["bold"], 30)
        c.drawString(bx + 12, y - 46, f"{value:.0f}")
        c.setFillColor(MUTED)
        c.setFont(f["regular"], 7.5)
        c.drawString(bx + 70, y - 46, safe(sub))
    y -= 74

    c.setFont(f["regular"], 7.5)
    c.setFillColor(MUTED)
    y = draw_text(c, score["coverage"].get("priority_working", ""), MARGIN, y, CONTENT_W,
                  f["regular"], 7.5, MUTED)
    y -= 6

    # --- traffic lights ---------------------------------------------------
    c.setFont(f["bold"], 10)
    c.setFillColor(INK)
    c.drawString(MARGIN, y, safe("PCCP pillars"))
    y -= 16
    labels = {
        "pictures": "Pictures", "content": "Content",
        "communication": "Communication", "pricing": "Pricing",
    }
    weights = config.get("scoring.weights", {})
    box_w = (CONTENT_W - 3 * 10) / 4
    box_h = 62.0
    for index, (key, label) in enumerate(labels.items()):
        value = score["pillar_scores"].get(key, 0.0)
        pillar = (score["pillars"] or {}).get(key, {})
        bx = MARGIN + index * (box_w + 10)
        c.setFillColor(PAPER)
        c.roundRect(bx, y - box_h, box_w, box_h, 5, stroke=0, fill=1)
        c.setFillColor(score_colour(value))
        c.circle(bx + 17, y - 21, 7, stroke=0, fill=1)
        c.setFillColor(INK)
        c.setFont(f["bold"], 11)
        c.drawString(bx + 30, y - 25, f"{value:.0f}")
        c.setFont(f["regular"], 7.5)
        c.setFillColor(MUTED)
        c.drawString(bx + 10, y - 42, safe(label))
        c.setFont(f["regular"], 6.8)
        c.drawString(bx + 10, y - 52, safe(f"weight {weights.get(key, 0) * 100:.0f}%"))
        coverage = pillar.get("coverage")
        if coverage is not None and coverage < 1:
            c.setFillColor(AMBER)
            c.setFont(f["regular"], 6.5)
            c.drawRightString(bx + box_w - 10, y - 52, safe(f"{coverage:.0%} assessable"))
    y -= box_h + 16

    # --- money panel ------------------------------------------------------
    c.setFillColor(HexColor("#FDF3F1"))
    c.roundRect(MARGIN, y - 76, CONTENT_W, 76, 6, stroke=0, fill=1)
    c.setStrokeColor(HexColor("#F0C7C0"))
    c.roundRect(MARGIN, y - 76, CONTENT_W, 76, 6, stroke=1, fill=0)
    c.setFillColor(MUTED)
    c.setFont(f["regular"], 8)
    c.drawString(MARGIN + 14, y - 18, safe("ESTIMATED MONTHLY VALUE AT RISK (CONSERVATIVE LOW END)"))
    c.setFillColor(RED)
    c.setFont(f["bold"], 32)
    c.drawString(MARGIN + 14, y - 52, safe(money(score["monthly_low"])))
    c.setFillColor(MUTED)
    c.setFont(f["regular"], 8)
    c.drawString(MARGIN + 14 + c.stringWidth(safe(money(score['monthly_low'])), f["bold"], 32) + 10,
                 y - 52, safe(f"to {money(score['monthly_high'])} at the upper end"))
    summary = (score["coverage"] or {}).get("leak_summary", {})
    measured = summary.get("measured_low", 0)
    modeled = summary.get("modeled_low", 0)
    c.setFont(f["regular"], 7.5)
    c.drawString(MARGIN + 14, y - 66, safe(
        f"{money(measured)} measured from observed data · {money(modeled)} modelled from benchmarks"
        + (f" · {summary.get('cap_note')}" if summary.get("cap_note") else "")
    ))
    y -= 92

    # --- quadrant ---------------------------------------------------------
    c.setFillColor(INK)
    c.setFont(f["bold"], 10)
    c.drawString(MARGIN, y, safe("This property vs its local cluster"))
    y -= 12
    chart_h = max(150.0, y - FOOTER_TOP - 24)
    _quadrant(c, data, MARGIN, y - chart_h, CONTENT_W * 0.62, chart_h)

    notes_x = MARGIN + CONTENT_W * 0.66
    notes_w = CONTENT_W - CONTENT_W * 0.66
    ny = y - 12
    c.setFont(f["bold"], 8)
    c.setFillColor(INK)
    c.drawString(notes_x, ny, safe("Headline finding"))
    ny -= 12
    ny = draw_text(c, score.get("top_finding", ""), notes_x, ny, notes_w, f["regular"], 7.5, MUTED)
    ny -= 6
    if score["flag_risk"]:
        c.setFillColor(FLAG)
        c.setFont(f["bold"], 8)
        c.drawString(notes_x, ny, safe("FLAG-RISK"))
        ny -= 11
        for reason in score["flag_reasons"][:3]:
            ny = draw_text(c, f"• {reason}", notes_x, ny, notes_w, f["regular"], 7, FLAG)
    not_assessed = (score["coverage"] or {}).get("not_assessed", [])
    if not_assessed:
        c.setFillColor(INK)
        c.setFont(f["bold"], 8)
        c.drawString(notes_x, ny, safe("Not assessed"))
        ny -= 11
        for item in not_assessed[:4]:
            ny = draw_text(c, f"• {item['label']}", notes_x, ny, notes_w, f["regular"], 7, MUTED)

    page_footer(c, 1, 4, source_note(data))


def source_note(data: dict[str, Any]) -> str:
    source = data["run"].get("source", "google_places_api")
    if source == "fixtures":
        return "DEMO RUN — synthetic fixture data, not real market data."
    fetched = data["snapshot"].get("fetched_at")
    stamp = fetched.strftime("%d %b %Y") if isinstance(fetched, datetime) else "—"
    return f"Evidence: Google Places API snapshot #{data['snapshot'].get('snapshot_id')} captured {stamp}."


# --------------------------------------------------------------------------
# page 2
# --------------------------------------------------------------------------


# (evidence lines, show note, show chips as pills) — richest first. The page-2
# builder walks this list and renders the fullest variant that fits one page.
DETAIL_LEVELS = [(2, True, True), (1, True, True), (1, False, True), (1, False, False), (0, False, False)]


def _findings_rows(c: pdfcanvas.Canvas, data: dict[str, Any], detail: tuple[int, bool, bool]) -> list[Row]:
    """Build page-2 rows at a given detail level."""
    evidence_lines, show_note, show_chips = detail
    score = data["score"]
    rows: list[Row] = []
    for key in ("pictures", "content", "communication", "pricing"):
        pillar = (score["pillars"] or {}).get(key)
        if not pillar:
            continue
        rows.append(row_bar(pillar.get("label", key), pillar.get("score", 0.0), gap=8))
        checkpoints = sorted(
            [cp for cp in pillar.get("checkpoints", []) if cp.get("assessed")],
            key=lambda cp: (cp["points"] / cp["max_points"]) if cp["max_points"] else 1,
        )[:3]
        unassessed = [cp for cp in pillar.get("checkpoints", []) if not cp.get("assessed")]
        if not checkpoints:
            rows.append(row_text(
                "No checkpoint in this pillar could be assessed with the data available.",
                "regular", 7.5, MUTED, indent=10, gap=4,
            ))
        for checkpoint in checkpoints:
            ratio = checkpoint["points"] / checkpoint["max_points"] if checkpoint["max_points"] else 0
            rows.append(row_marker(score_colour(ratio * 100), gap=5))
            suffix = "" if show_chips else (
                f"  ·  {checkpoint['confidence']} confidence  ·  {checkpoint['source']}"
            )
            rows.append(row_text(
                f"{checkpoint['label']}  ·  {checkpoint['points']:.0f}/{checkpoint['max_points']:.0f} pts"
                + suffix,
                "bold", 8.2, INK, indent=10, max_lines=1,
            ))
            rows.append(row_text(checkpoint["working"], "bold", 7.4, ACCENT, indent=10, max_lines=2))
            for item in (checkpoint.get("evidence") or [])[:evidence_lines]:
                rows.append(row_text(f"— {item}", "regular", 6.9, MUTED, indent=10,
                                     max_lines=2 if evidence_lines > 1 else 1))
            if checkpoint.get("note") and show_note:
                rows.append(row_text(checkpoint["note"], "regular", 6.6, MUTED, indent=10, max_lines=2))
            if show_chips:
                rows.append(row_chips(
                    [
                        (f"confidence: {checkpoint['confidence']}", HexColor("#E8EEF0"), INK),
                        (f"source: {checkpoint['source']}", HexColor("#E8EEF0"), INK),
                    ],
                    indent=10, gap=3,
                ))
        for checkpoint in unassessed:
            rows.append(row_text(
                f"Not assessed — {checkpoint['label']}: {checkpoint.get('note', '')}",
                "regular", 7.0, MUTED, indent=10, gap=4, max_lines=2 if evidence_lines else 1,
            ))
        rows.append(row_space(6))
    return rows


def page_two(c: pdfcanvas.Canvas, data: dict[str, Any]) -> None:
    y = page_header(c, "Pillar findings", f"{data['property']['name']} · top 3 findings per pillar")
    available = y - FOOTER_TOP - 8
    rows = _findings_rows(c, data, DETAIL_LEVELS[-1])
    for detail in DETAIL_LEVELS:
        candidate = _findings_rows(c, data, detail)
        if measure(c, candidate, CONTENT_W) <= available:
            rows = candidate
            break
    render(c, rows, MARGIN, y, CONTENT_W)
    page_footer(c, 2, 4, source_note(data))


# --------------------------------------------------------------------------
# page 3 — the money page
# --------------------------------------------------------------------------


def page_three(c: pdfcanvas.Canvas, data: dict[str, Any]) -> None:
    f = fonts()
    score = data["score"]
    summary = (score["coverage"] or {}).get("leak_summary", {})
    y = page_header(c, "Where the money is going", f"{data['property']['name']} · quantified revenue leaks")

    c.setFillColor(PAPER)
    c.roundRect(MARGIN, y - 46, CONTENT_W, 46, 5, stroke=0, fill=1)
    c.setFillColor(MUTED)
    c.setFont(f["regular"], 8)
    c.drawString(MARGIN + 12, y - 16, safe("TOTAL, CONSERVATIVE LOW END"))
    c.setFillColor(RED)
    c.setFont(f["bold"], 20)
    c.drawString(MARGIN + 12, y - 38, safe(money(score["monthly_low"]) + " / month"))
    econ = summary.get("economics", {})
    c.setFillColor(MUTED)
    c.setFont(f["regular"], 7.5)
    c.drawRightString(PAGE_W - MARGIN - 12, y - 20, safe(
        f"basis: {econ.get('rooms', 0):.0f} rooms · ADR {money(econ.get('adr', 0))} · "
        f"occupancy {econ.get('occupancy', 0):.0%}"
    ))
    c.drawRightString(PAGE_W - MARGIN - 12, y - 32, safe(
        f"modelled monthly room revenue {money(econ.get('monthly_room_revenue', 0))}"
    ))
    y -= 60

    leaks = score["leaks"]
    footnote = (
        "MEASURED figures are calculated from data observed for this property. MODELED figures "
        "apply published industry benchmarks to observed gaps and are always quoted at the "
        "conservative end of their range. No modelled figure should be presented to an owner as "
        "a hard fact."
    )

    def leak_rows(detail: int, limit: int) -> list[Row]:
        rows: list[Row] = []
        if not leaks:
            rows.append(row_text(
                "No quantifiable leak was detected against the local cluster on this run. That "
                "usually means the property is at or above the cluster median on every assessable "
                "checkpoint — treat it as an upsell conversation, not an audit.",
                "regular", 9, MUTED,
            ))
        for leak in leaks[:limit]:
            rows.append(row_rule(gap=8))
            rows.append(row_text(
                f"{leak['title']}   {money(leak['headline_monthly'])}/mo "
                f"(range {money(leak['monthly_low'])} – {money(leak['monthly_high'])})",
                "bold", 9.2, INK, gap=5,
            ))
            rows.append(row_chips(
                [
                    (leak["basis"], GREEN if leak["basis"] == "MEASURED" else ACCENT, HexColor("#FFFFFF")),
                    (f"confidence: {leak['confidence']}", HexColor("#E8EEF0"), INK),
                ],
                gap=3,
            ))
            rows.append(row_text(leak["rationale"], "regular", 8, INK, gap=3,
                                 max_lines=4 if detail >= 1 else 3))
            if leak.get("observed_inputs"):
                rows.append(row_text("Observed: " + "; ".join(leak["observed_inputs"]),
                                     "regular", 6.9, MUTED, max_lines=2))
            if leak.get("assumed_inputs") and detail >= 1:
                rows.append(row_text("Assumed: " + "; ".join(leak["assumed_inputs"]),
                                     "regular", 6.9, MUTED, max_lines=2))
        if len(leaks) > limit:
            rows.append(row_text(
                f"+ {len(leaks) - limit} further quantified leak(s) — see the property detail view in the app.",
                "regular", 7.5, MUTED, gap=6,
            ))
        rows.append(row_text(footnote, "regular", 7.2, MUTED, gap=10))
        if summary.get("cap_note"):
            rows.append(row_text(summary["cap_note"], "regular", 7.2, MUTED, gap=2))
        return rows

    available = y - FOOTER_TOP - 8
    rows = leak_rows(1, len(leaks) or 1)
    if measure(c, rows, CONTENT_W) > available:
        for detail, limit in [(1, 6), (0, 6), (0, 5), (0, 4), (0, 3)]:
            rows = leak_rows(detail, limit)
            if measure(c, rows, CONTENT_W) <= available:
                break
    render(c, rows, MARGIN, y, CONTENT_W)
    page_footer(c, 3, 4, source_note(data))


# --------------------------------------------------------------------------
# page 4 — first 30 days
# --------------------------------------------------------------------------


def _actions(data: dict[str, Any]) -> list[dict[str, str]]:
    score = data["score"]
    start = data["run"].get("finished_at") or datetime.now()
    if not isinstance(start, datetime):
        start = datetime.now()
    offsets = [7, 14, 30]
    actions: list[dict[str, str]] = []

    for leak in score["leaks"][:3]:
        actions.append({
            "title": leak["title"],
            "action": leak.get("fix") or "Close this gap against the cluster median.",
            "value": money(leak["headline_monthly"]) + "/mo at stake",
        })
    if len(actions) < 3:
        weakest: list[tuple[float, dict[str, Any]]] = []
        for pillar in (score["pillars"] or {}).values():
            for checkpoint in pillar.get("checkpoints", []):
                if checkpoint.get("assessed") and checkpoint["max_points"]:
                    weakest.append((checkpoint["points"] / checkpoint["max_points"], checkpoint))
        weakest.sort(key=lambda item: item[0])
        for _, checkpoint in weakest:
            if len(actions) >= 3:
                break
            if any(a["title"] == checkpoint["label"] for a in actions):
                continue
            actions.append({
                "title": checkpoint["label"],
                "action": f"Close the gap: {checkpoint['working']}.",
                "value": "no rupee figure — evidence gap, fix and re-measure",
            })
    for index, action in enumerate(actions[:3]):
        action["due"] = (start + timedelta(days=offsets[index])).strftime("%d %b %Y")
    return actions[:3]


def page_four(c: pdfcanvas.Canvas, data: dict[str, Any]) -> None:
    f = fonts()
    y = page_header(c, "Your first 30 days", f"{data['property']['name']} · three dated actions")

    for index, action in enumerate(_actions(data), start=1):
        c.setFillColor(PAPER)
        c.roundRect(MARGIN, y - 76, CONTENT_W, 76, 5, stroke=0, fill=1)
        c.setFillColor(ACCENT)
        c.setFont(f["bold"], 20)
        c.drawString(MARGIN + 14, y - 34, str(index))
        c.setFillColor(INK)
        c.setFont(f["bold"], 10)
        c.drawString(MARGIN + 44, y - 20, safe(action["title"]))
        c.setFont(f["regular"], 8.5)
        c.setFillColor(MUTED)
        draw_text(c, action["action"], MARGIN + 44, y - 36, CONTENT_W - 60, f["regular"], 8.5, INK)
        c.setFont(f["bold"], 8)
        c.setFillColor(RED)
        c.drawString(MARGIN + 44, y - 66, safe(action["value"]))
        c.setFillColor(INK)
        c.setFont(f["bold"], 8)
        c.drawRightString(PAGE_W - MARGIN - 14, y - 20, safe(f"by {action['due']}"))
        y -= 88

    y -= 4
    c.setFillColor(INK)
    c.setFont(f["bold"], 11)
    c.drawString(MARGIN, y, safe("Keep this running: monthly audit retainer"))
    y -= 16
    y = draw_text(c, config.get("report.retainer_offer", ""), MARGIN, y, CONTENT_W, f["regular"], 9, INK)
    y -= 2
    y = draw_text(c, config.get("report.retainer_price_note", ""), MARGIN, y, CONTENT_W,
                  f["regular"], 8.5, MUTED)
    contact = config.get("report.operator_contact", "")
    if contact:
        y = draw_text(c, f"Contact: {contact}", MARGIN, y, CONTENT_W, f["regular"], 8.5, MUTED)

    y -= 26
    c.setStrokeColor(LINE)
    c.setLineWidth(0.8)
    c.line(MARGIN, y, MARGIN + 220, y)
    c.line(PAGE_W - MARGIN - 220, y, PAGE_W - MARGIN, y)
    c.setFillColor(MUTED)
    c.setFont(f["regular"], 8)
    c.drawString(MARGIN, y - 12, safe("Authorised signatory, property"))
    c.drawRightString(PAGE_W - MARGIN, y - 12, safe(
        config.get("report.operator_name", "PropertyAudit") + ", for and on behalf"
    ))
    c.drawString(MARGIN, y - 26, safe("Date:"))
    c.drawRightString(PAGE_W - MARGIN, y - 26, safe("Date:"))

    page_footer(c, 4, 4, source_note(data))


# --------------------------------------------------------------------------
# entry points
# --------------------------------------------------------------------------


def build_property_report(run_id: int, property_id: int) -> Path:
    data = load_report_data(run_id, property_id)
    env = get_env_settings()
    slug = "".join(ch if ch.isalnum() else "-" for ch in data["property"]["name"]).strip("-").lower()
    path = env.reports_dir / f"run-{run_id}-{property_id}-{slug}.pdf"

    c = pdfcanvas.Canvas(str(path), pagesize=A4)
    c.setTitle(f"{data['property']['name']} — revenue & visibility audit")
    c.setAuthor(config.get("report.operator_name", "PropertyAudit"))
    page_one(c, data)
    c.showPage()
    page_two(c, data)
    c.showPage()
    page_three(c, data)
    c.showPage()
    page_four(c, data)
    c.showPage()
    c.save()

    with session_scope() as session:
        existing = session.execute(
            select(ReportArtifact).where(
                ReportArtifact.run_id == run_id,
                ReportArtifact.property_id == property_id,
                ReportArtifact.kind == "property_pdf",
            )
        ).scalar_one_or_none()
        if existing:
            existing.path = str(path)
        else:
            session.add(ReportArtifact(run_id=run_id, property_id=property_id,
                                       kind="property_pdf", path=str(path)))
    return path


def build_cluster_report(run_id: int) -> Path:
    summary = cluster_summary.build(run_id)
    env = get_env_settings()
    label = str(summary.get("label", run_id)).replace("/", "-").replace(" ", "_")
    path = env.reports_dir / f"run-{run_id}-{label}-cluster.pdf"
    f = fonts()

    c = pdfcanvas.Canvas(str(path), pagesize=A4)
    c.setTitle(f"Cluster intelligence — {summary.get('label')}")
    y = page_header(c, "Cluster intelligence", f"{summary.get('label')} · one-page corridor summary")

    if summary.get("empty"):
        draw_text(c, summary.get("note", ""), MARGIN, y, CONTENT_W, f["regular"], 10, MUTED)
        page_footer(c, 1, 1)
        c.save()
        return path

    medians = summary.get("medians", {})
    tiles = [
        ("Properties scored", f"{summary['properties_scored']}"),
        ("Median rating", f"{medians.get('rating', '—')}★"),
        ("Median reviews", f"{medians.get('review_count', '—'):.0f}" if medians.get("review_count") else "—"),
        ("Median photos", f"{medians.get('photo_count', '—'):.0f}" if medians.get("photo_count") else "—"),
        ("Median rate", money(medians["adr"]) if medians.get("adr") else "not captured"),
        ("Total monthly value at risk", money(summary["total_monthly_value_lost_low"])),
    ]
    tile_w = (CONTENT_W - 2 * 10) / 3
    for index, (label_text, value) in enumerate(tiles):
        col, row = index % 3, index // 3
        bx = MARGIN + col * (tile_w + 10)
        by = y - 54 - row * 62
        c.setFillColor(PAPER)
        c.roundRect(bx, by, tile_w, 54, 5, stroke=0, fill=1)
        c.setFillColor(MUTED)
        c.setFont(f["regular"], 7.5)
        c.drawString(bx + 10, by + 38, safe(label_text.upper()))
        c.setFillColor(INK)
        c.setFont(f["bold"], 15)
        c.drawString(bx + 10, by + 14, safe(str(value)))
    y -= 54 + 62 + 10

    c.setFillColor(INK)
    c.setFont(f["bold"], 10)
    c.drawString(MARGIN, y, safe("Tier split"))
    y -= 14
    tier_text = " · ".join(f"Tier {k}: {v}" for k, v in sorted(summary.get("tiers", {}).items()))
    y = draw_text(c, tier_text or "—", MARGIN, y, CONTENT_W, f["regular"], 9, MUTED)
    y -= 8

    c.setFillColor(INK)
    c.setFont(f["bold"], 10)
    c.drawString(MARGIN, y, safe("Common gaps across the corridor (mean pillar score, weakest first)"))
    y -= 14
    for gap in summary.get("common_gaps", []):
        c.setFillColor(score_colour(gap["mean_score"]))
        c.circle(MARGIN + 4, y + 3, 4, stroke=0, fill=1)
        c.setFillColor(INK)
        c.setFont(f["regular"], 9)
        c.drawString(MARGIN + 14, y, safe(f"{gap['pillar']} — mean {gap['mean_score']:.0f}/100"))
        y -= 14
    y -= 6

    benchmark = summary.get("benchmark_property", {})
    c.setFillColor(INK)
    c.setFont(f["bold"], 10)
    c.drawString(MARGIN, y, safe("Local benchmark (best performer)"))
    y -= 14
    y = draw_text(
        c,
        f"{benchmark.get('name')} — score {benchmark.get('quality_score')}/100, "
        f"{benchmark.get('rating')}★ from {benchmark.get('reviews')} reviews, "
        f"{benchmark.get('photos')} photos. Use this property as the reference point in owner "
        "conversations: it is what 'good' looks like on this corridor.",
        MARGIN, y, CONTENT_W, f["regular"], 9, INK,
    )
    y -= 6

    themes = summary.get("complaint_themes", {})
    if themes:
        c.setFillColor(INK)
        c.setFont(f["bold"], 10)
        c.drawString(MARGIN, y, safe("Complaint themes across the cluster"))
        y -= 14
        y = draw_text(c, " · ".join(f"{k}: {v}" for k, v in themes.items()), MARGIN, y,
                      CONTENT_W, f["regular"], 9, MUTED)
        y -= 6

    delta = summary.get("delta", {})
    if delta and not delta.get("first_run"):
        c.setFillColor(INK)
        c.setFont(f["bold"], 10)
        c.drawString(MARGIN, y, safe("Since the previous run"))
        y -= 14
        lines = [
            f"New properties: {len(delta.get('new_properties', []))}",
            f"Tier changes: {len(delta.get('tier_changes', []))}",
            f"Rating moves beyond threshold: {len(delta.get('rating_changes', []))}",
            f"Review-count jumps: {len(delta.get('review_jumps', []))}",
        ]
        y = draw_text(c, " · ".join(lines), MARGIN, y, CONTENT_W, f["regular"], 9, MUTED)

    flagged = summary.get("flag_risk", [])
    if flagged:
        y -= 8
        c.setFillColor(FLAG)
        c.setFont(f["bold"], 10)
        c.drawString(MARGIN, y, safe("FLAG-RISK properties (warning, not targets)"))
        y -= 14
        draw_text(c, ", ".join(flagged), MARGIN, y, CONTENT_W, f["regular"], 9, FLAG)

    page_footer(c, 1, 1, f"Run #{run_id} · source: {summary.get('stats', {}).get('source', '')}")
    c.save()

    with session_scope() as session:
        existing = session.execute(
            select(ReportArtifact).where(
                ReportArtifact.run_id == run_id, ReportArtifact.kind == "cluster_pdf"
            )
        ).scalar_one_or_none()
        if existing:
            existing.path = str(path)
        else:
            session.add(ReportArtifact(run_id=run_id, kind="cluster_pdf", path=str(path)))
    return path
