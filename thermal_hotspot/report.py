"""
report.py — PDF Report Generation (White Theme)
Professional thermal inspection report with:
  - White background, clean corporate layout
  - Side-by-side Thermal image + Zoom (_Z.JPG) image per inspection point
  - Infraspection Institute A/B/C/D classification
  - Summary statistics table, cover page, per-image detail pages
"""

import logging
import os
import re
from datetime import datetime
from typing import Optional

import cv2
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patheffects as pe

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm, cm
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle,
    PageBreak, Image as RLImage, HRFlowable, NextPageTemplate, PageTemplate,
    Frame, BaseDocTemplate,
)

from .analyzer import ImageStats
from .processor import Hotspot

logger = logging.getLogger(__name__)

# ─── Color Palette (white theme) ─────────────────────────────────────────────
C_WHITE       = colors.white
C_BLACK       = colors.HexColor("#1a1a1a")
C_NAVY        = colors.HexColor("#1e3a5f")
C_BLUE        = colors.HexColor("#2980b9")
C_ROW_ALT     = colors.HexColor("#f0f4f8")
C_BORDER      = colors.HexColor("#c8d6e5")
C_TEXT        = colors.HexColor("#2c3e50")
C_TEXT_LIGHT  = colors.HexColor("#7f8c8d")
C_GOLD        = colors.HexColor("#f39c12")

CLASS_BG = {
    "A":   colors.HexColor("#d5f5e3"),
    "B":   colors.HexColor("#fef9e7"),
    "C":   colors.HexColor("#fdebd0"),
    "D":   colors.HexColor("#fadbd8"),
    "N/A": colors.HexColor("#f2f3f4"),
}
CLASS_FG = {
    "A":   colors.HexColor("#1e8449"),
    "B":   colors.HexColor("#b7770d"),
    "C":   colors.HexColor("#a04000"),
    "D":   colors.HexColor("#922b21"),
    "N/A": colors.HexColor("#7f8c8d"),
}
CLASS_LABELS = {
    "A": "Continue monitoring",
    "B": "Repair within 6 months (ΔT 10–20°C)",
    "C": "Repair within 1 month (ΔT 20–40°C)",
    "D": "Repair IMMEDIATELY (ΔT >40°C)",
    "N/A": "No hotspot detected",
}


# ─── Paragraph Styles ────────────────────────────────────────────────────────
def _styles() -> dict:
    def S(name, **kw):
        return ParagraphStyle(name, **kw)
    return {
        "cover_title": S("cover_title", fontName="Helvetica-Bold", fontSize=22,
                          textColor=C_WHITE, alignment=TA_CENTER, spaceAfter=4),
        "cover_sub":   S("cover_sub",   fontName="Helvetica", fontSize=12,
                          textColor=colors.HexColor("#bdc6d4"), alignment=TA_CENTER),
        "section":     S("section",     fontName="Helvetica-Bold", fontSize=11,
                          textColor=C_WHITE, alignment=TA_LEFT),
        "subsection":  S("subsection",  fontName="Helvetica-Bold", fontSize=10,
                          textColor=C_NAVY, spaceBefore=4, spaceAfter=3),
        "body":        S("body",        fontName="Helvetica", fontSize=9,
                          textColor=C_TEXT, leading=14),
        "small":       S("small",       fontName="Helvetica", fontSize=7.5,
                          textColor=C_TEXT_LIGHT, leading=10),
        "th":          S("th",          fontName="Helvetica-Bold", fontSize=8.5,
                          textColor=C_WHITE, alignment=TA_CENTER),
        "td":          S("td",          fontName="Helvetica", fontSize=8.5,
                          textColor=C_TEXT, alignment=TA_CENTER),
        "td_l":        S("td_l",        fontName="Helvetica", fontSize=8.5,
                          textColor=C_TEXT, alignment=TA_LEFT),
        "label":       S("label",       fontName="Helvetica-Bold", fontSize=8.5,
                          textColor=C_TEXT_LIGHT),
        "caption":     S("caption",     fontName="Helvetica-Oblique", fontSize=7.5,
                          textColor=C_TEXT_LIGHT, alignment=TA_CENTER, spaceAfter=3),
    }


# ─── Page Decoration ─────────────────────────────────────────────────────────
def _page_deco_sized(canvas, doc, W, H):
    """Draw header/footer for given page dimensions."""
    canvas.saveState()

    # White bg
    canvas.setFillColor(C_WHITE)
    canvas.rect(0, 0, W, H, fill=1, stroke=0)

    # Navy top bar
    canvas.setFillColor(C_NAVY)
    canvas.rect(0, H - 10*mm, W, 10*mm, fill=1, stroke=0)
    canvas.setFont("Helvetica-Bold", 7.5)
    canvas.setFillColor(C_WHITE)
    canvas.drawString(15*mm, H - 6.5*mm, "THERMAL DRONE INSPECTION REPORT")

    # Blue accent line
    canvas.setStrokeColor(C_BLUE)
    canvas.setLineWidth(2)
    canvas.line(0, H - 10*mm, W, H - 10*mm)

    # Footer
    canvas.setStrokeColor(C_BORDER)
    canvas.setLineWidth(0.5)
    canvas.line(15*mm, 18*mm, W - 15*mm, 18*mm)
    canvas.setFont("Helvetica", 7)
    canvas.setFillColor(C_TEXT_LIGHT)
    canvas.drawRightString(W - 15*mm, 12*mm, f"Page {doc.page}")
    canvas.restoreState()


# ─── Section Heading Helper ───────────────────────────────────────────────────
def _heading(title: str, st: dict, W: float) -> Table:
    tbl = Table([[Paragraph(f"    {title}", st["section"])]], colWidths=[W])
    tbl.setStyle(TableStyle([
        ("BACKGROUND",    (0,0),(-1,-1), C_NAVY),
        ("TOPPADDING",    (0,0),(-1,-1), 8),
        ("BOTTOMPADDING", (0,0),(-1,-1), 8),
        ("LEFTPADDING",   (0,0),(-1,-1), 4),
        ("RIGHTPADDING",  (0,0),(-1,-1), 8),
    ]))
    return tbl


# ─── Paired Image Finder ─────────────────────────────────────────────────────
def _parse_dji_ts(fname: str):
    """Parse DJI filename → (timestamp_int, seq_int, type_str) or None."""
    m = re.match(r'DJI_(\d{14})_(\d{4})_([A-Z])\.jpe?g$',
                  os.path.basename(fname), re.IGNORECASE)
    return (int(m.group(1)), int(m.group(2)), m.group(3).upper()) if m else None


def _ts_to_seconds(ts: int) -> int:
    """Convert 14-digit DJI timestamp int to seconds within the day."""
    s = str(ts)
    return int(s[-6:-4]) * 3600 + int(s[-4:-2]) * 60 + int(s[-2:])


def _find_paired(thermal_filepath: str, folder: str, suffix: str) -> Optional[str]:
    """
    Match a _T.JPG to its paired _W.JPG or _Z.JPG.

    Matching strategy (handles merged multi-flight folders):
      1. Parse the thermal filename: timestamp, sequence number.
      2. Collect all candidates in folder with the same sequence number
         and matching suffix.
      3. Among candidates, pick the one whose timestamp is closest to the
         thermal timestamp AND within 30 seconds.
      4. Fall back to sequence-only match if no close-timestamp match exists.
    """
    if not folder or not os.path.isdir(folder):
        return None

    parsed_t = _parse_dji_ts(thermal_filepath)

    if parsed_t:
        ts_t, seq_t, _ = parsed_t
        secs_t = _ts_to_seconds(ts_t)

        candidates = []
        for fname in os.listdir(folder):
            parsed_c = _parse_dji_ts(fname)
            if not parsed_c:
                continue
            ts_c, seq_c, type_c = parsed_c
            if seq_c == seq_t and type_c == suffix.upper():
                diff = abs(_ts_to_seconds(ts_c) - secs_t)
                candidates.append((diff, os.path.join(folder, fname)))

        if candidates:
            candidates.sort(key=lambda x: x[0])
            best_diff, best_path = candidates[0]
            # Accept if within 30 seconds (same burst / same flight)
            if best_diff <= 30:
                return best_path
            # No close match — still return closest rather than wrong one
            return best_path
    else:
        # Non-DJI filename: fall back to sequence-number-only matching
        m = re.search(r'_(\d{4})_T\.jpe?g$',
                       os.path.basename(thermal_filepath), re.IGNORECASE)
        if not m:
            return None
        seq = m.group(1)
        for fname in sorted(os.listdir(folder)):
            if re.search(rf'_{seq}_{suffix}\.jpe?g$', fname, re.IGNORECASE):
                return os.path.join(folder, fname)
    return None


# Backward-compatible alias
def _find_zoom(thermal_filepath: str, zoom_folder: str) -> Optional[str]:
    return _find_paired(thermal_filepath, zoom_folder, "Z")


# ─── Thermal Render (matplotlib, white bg) ───────────────────────────────────
def render_thermal_page(temp, valid, stats, out_path: str) -> str:
    """
    Render the report's thermal image — white bg, inferno colormap, single
    hottest-point marker. Takes raw arrays so the caller can free the parent
    ThermalImage immediately after.
    """
    valid_temps = temp[valid] if valid.any() else temp.ravel()
    vmin = float(np.percentile(valid_temps, 1))
    vmax = float(np.percentile(valid_temps, 99))

    fig, ax = plt.subplots(figsize=(7, 5.5), facecolor="white")
    ax.set_facecolor("white")

    im = ax.imshow(temp, cmap="inferno", vmin=vmin, vmax=vmax, origin="upper")
    cbar = fig.colorbar(im, ax=ax, fraction=0.03, pad=0.02)
    cbar.set_label("Temperature (°C)", fontsize=9)
    cbar.ax.tick_params(labelsize=8)

    # No title, no axis labels, no grid - clean thermal image
    ax.set_title("")
    ax.set_xlabel("")
    ax.set_ylabel("")
    ax.tick_params(left=False, bottom=False, labelleft=False, labelbottom=False)
    ax.axis("off")

    stroke = [pe.withStroke(linewidth=2.5, foreground="black")]

    # ── Show ONLY the single hottest pixel in the whole image ──
    flat_idx = int(np.nanargmax(temp))
    hot_y, hot_x = divmod(flat_idx, temp.shape[1])

    # Small circle only at hottest point — no crosshair, no plus symbol
    circle = plt.Circle((hot_x, hot_y), radius=12,
                         fill=False, edgecolor="cyan", linewidth=2, zorder=5)
    ax.add_patch(circle)

    # Temperature label
    ax.text(hot_x + 16, hot_y,
            f"HOT: {stats.max_temp_c:.1f}°C",
            color="white", fontsize=9, fontweight="bold",
            path_effects=stroke, zorder=7)

    plt.tight_layout()
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    plt.savefig(out_path, dpi=90, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return out_path


# ─── Zoom Thumbnail ───────────────────────────────────────────────────────────
def _zoom_thumb(zoom_path: str, out_path: str, target_h: int = 480) -> str:
    img = cv2.imread(zoom_path)
    if img is None:
        return zoom_path
    h, w = img.shape[:2]
    # Only downscale — never upscale
    if h > target_h:
        scale = target_h / h
        img = cv2.resize(img, (int(w*scale), int(h*scale)), interpolation=cv2.INTER_AREA)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    cv2.imwrite(out_path, img, [cv2.IMWRITE_JPEG_QUALITY, 72])
    return out_path


# ─── Table Builders ───────────────────────────────────────────────────────────
_BASE_TBL = TableStyle([
    ("BACKGROUND",    (0,0),(-1, 0), C_NAVY),
    ("TEXTCOLOR",     (0,0),(-1, 0), C_WHITE),
    ("FONTNAME",      (0,0),(-1, 0), "Helvetica-Bold"),
    ("FONTSIZE",      (0,0),(-1,-1), 8.5),
    ("GRID",          (0,0),(-1,-1), 0.4, C_BORDER),
    ("ROWBACKGROUNDS",(0,1),(-1,-1), [C_WHITE, C_ROW_ALT]),
    ("TOPPADDING",    (0,0),(-1,-1), 5),
    ("BOTTOMPADDING", (0,0),(-1,-1), 5),
    ("LEFTPADDING",   (0,0),(-1,-1), 6),
    ("RIGHTPADDING",  (0,0),(-1,-1), 6),
    ("VALIGN",        (0,0),(-1,-1), "MIDDLE"),
])


def _summary_table(stats_list, st, W) -> Table:
    hdrs = ["#", "File", "Min°C", "Max°C", "Mean°C", "GPS (Lat / Lon)"]
    rows = [[Paragraph(h, st["th"]) for h in hdrs]]
    for i, s in enumerate(stats_list):
        gps = (f"{s.gps_lat:.5f} / {s.gps_lon:.5f}"
               if s.gps_lat and s.gps_lon else "—")
        rows.append([
            Paragraph(str(i+1), st["td"]),
            Paragraph(s.filename[:36], st["td_l"]),
            Paragraph(f"{s.min_temp_c:.1f}", st["td"]),
            Paragraph(f"{s.max_temp_c:.1f}", st["td"]),
            Paragraph(f"{s.mean_temp_c:.1f}", st["td"]),
            Paragraph(gps, st["small"]),
        ])
    cw = [13*mm, 65*mm, 18*mm, 18*mm, 18*mm, W-132*mm]
    tbl = Table(rows, colWidths=cw, repeatRows=1)
    tbl.setStyle(_BASE_TBL)
    return tbl


def _legend_table(st) -> Table:
    dt = {"A":"0–10°C","B":"10–20°C","C":"20–40°C","D":">40°C"}
    rows = [[Paragraph(h, st["th"]) for h in ["Class","ΔT Range","Action Required"]]]
    for cls in ["A","B","C","D"]:
        cls_st = ParagraphStyle(f"l{cls}", fontName="Helvetica-Bold", fontSize=9,
                                 textColor=CLASS_FG[cls], alignment=TA_CENTER)
        rows.append([Paragraph(cls, cls_st),
                     Paragraph(dt[cls], st["td"]),
                     Paragraph(CLASS_LABELS[cls], st["td_l"])])
    tbl = Table(rows, colWidths=[18*mm, 28*mm, 135*mm])
    tbl.setStyle(_BASE_TBL)
    return tbl


def _params_table(stats, st, W) -> Table:
    """
    Object Parameters table — 6 fields only:
    Emissivity / Humidity / Object Distance / Reflected Temp /
    Max Temperature / GPS (clickable Google Maps hyperlink)
    """
    lbl_st = ParagraphStyle("lbl", fontName="Helvetica-Bold", fontSize=8.5,
                             textColor=C_TEXT)
    val_st = st["td"]

    # GPS hyperlink — opens Google Maps at exact coordinates
    if stats.gps_lat and stats.gps_lon:
        maps_url = (f"https://www.google.com/maps/search/?api=1"
                    f"&query={stats.gps_lat:.6f},{stats.gps_lon:.6f}")
        gps_para = Paragraph(
            f'<link href="{maps_url}" color="#2980b9">'
            f'<u>{stats.gps_lat:.6f}, {stats.gps_lon:.6f}</u>'
            f'</link>',
            ParagraphStyle("gps_link", fontName="Helvetica", fontSize=8.5,
                           textColor=C_BLUE, alignment=TA_CENTER),
        )
    else:
        gps_para = Paragraph("—", val_st)

    # 3 rows × 2 columns (label | value)
    rows_data = [
        (Paragraph("Emissivity",      lbl_st), Paragraph(f"{stats.emissivity:.2f}",              val_st)),
        (Paragraph("Humidity",        lbl_st), Paragraph(f"{stats.humidity_pct:.0f} %",           val_st)),
        (Paragraph("Object Distance", lbl_st), Paragraph(f"{stats.object_distance_m:.0f} m",      val_st)),
        (Paragraph("Reflected Temp",  lbl_st), Paragraph(f"{stats.reflected_temp_c:.1f} °C",      val_st)),
        (Paragraph("Max Temperature", lbl_st), Paragraph(f"{stats.max_temp_c:.1f} °C",            val_st)),
        (Paragraph("GPS Location",    lbl_st), gps_para),
    ]

    hdr = [Paragraph("Object Parameter", st["th"]),
           Paragraph("Value",            st["th"])]
    rows = [hdr] + [[lbl, val] for lbl, val in rows_data]

    col_w = [55*mm, W - 55*mm]
    tbl = Table(rows, colWidths=col_w)
    tbl.setStyle(TableStyle([
        ("BACKGROUND",    (0, 0), (-1,  0), C_NAVY),
        ("TEXTCOLOR",     (0, 0), (-1,  0), C_WHITE),
        ("FONTNAME",      (0, 0), (-1,  0), "Helvetica-Bold"),
        ("BACKGROUND",    (0, 1), ( 0, -1), C_ROW_ALT),   # label column shading
        ("FONTSIZE",      (0, 0), (-1, -1), 8.5),
        ("GRID",          (0, 0), (-1, -1), 0.4, C_BORDER),
        ("ROWBACKGROUNDS",(0, 1), (-1, -1), [C_WHITE, C_ROW_ALT]),
        ("TOPPADDING",    (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING",   (0, 0), (-1, -1), 10),
        ("RIGHTPADDING",  (0, 0), (-1, -1), 10),
        ("VALIGN",        (0, 0), (-1, -1), "MIDDLE"),
    ]))
    return tbl


def _hotspot_table(hotspots, stats, st) -> Optional[Table]:
    if not hotspots:
        return None
    hdrs = ["#","Max°C","Mean°C","ΔT°C","Area px²",
            "Centroid (X,Y)","Bbox (X,Y,W,H)","Class"]
    rows = [[Paragraph(h, st["th"]) for h in hdrs]]
    for hs in hotspots:
        d = hs.max_temp - stats.mean_temp_c
        cls = "A" if d<10 else "B" if d<20 else "C" if d<40 else "D"
        cls_st = ParagraphStyle(f"hc{hs.hotspot_id}", fontName="Helvetica-Bold",
                                 fontSize=8.5, textColor=CLASS_FG[cls], alignment=TA_CENTER)
        rows.append([
            Paragraph(str(hs.hotspot_id), st["td"]),
            Paragraph(f"{hs.max_temp:.1f}", st["td"]),
            Paragraph(f"{hs.mean_temp:.1f}", st["td"]),
            Paragraph(f"{d:.1f}", st["td"]),
            Paragraph(f"{hs.area_px:,}", st["td"]),
            Paragraph(f"({hs.centroid_x},{hs.centroid_y})", st["td"]),
            Paragraph(f"({hs.bbox_x},{hs.bbox_y},{hs.bbox_w},{hs.bbox_h})", st["small"]),
            Paragraph(cls, cls_st),
        ])
    cw = [10*mm,16*mm,16*mm,14*mm,20*mm,28*mm,44*mm,14*mm]
    tbl = Table(rows, colWidths=cw, repeatRows=1)
    tbl.setStyle(_BASE_TBL)
    return tbl


# ─── All-Params Summary Table (page 2) ───────────────────────────────────────
def _all_params_table(stats_list: list, st: dict, W: float) -> Table:
    """
    One table showing Object Parameters for every inspection point.
    Columns: Point # | Thermal File | Emiss | Humid | Dist | Refl°C | Max°C | GPS
    """
    hdrs = ["Pt", "Thermal File", "Emiss", "Humid%", "Dist m",
            "Refl°C", "Max°C", "GPS (Lat / Lon)"]
    rows = [[Paragraph(h, st["th"]) for h in hdrs]]
    for i, s in enumerate(stats_list):
        gps = (f"{s.gps_lat:.5f} / {s.gps_lon:.5f}" if s.gps_lat and s.gps_lon else "—")
        # GPS hyperlink
        if s.gps_lat and s.gps_lon:
            url = (f"https://www.google.com/maps/search/?api=1"
                   f"&query={s.gps_lat:.6f},{s.gps_lon:.6f}")
            gps_p = Paragraph(
                f'<link href="{url}" color="#2980b9">'
                f'<u>{s.gps_lat:.5f}<br/>{s.gps_lon:.5f}</u></link>',
                ParagraphStyle("gp", fontName="Helvetica", fontSize=7.5,
                               textColor=C_BLUE, alignment=TA_CENTER, leading=11))
        else:
            gps_p = Paragraph("—", st["small"])
        rows.append([
            Paragraph(str(i+1), st["td"]),
            Paragraph(s.filename[:30], st["td_l"]),
            Paragraph(f"{s.emissivity:.2f}",       st["td"]),
            Paragraph(f"{s.humidity_pct:.0f}",      st["td"]),
            Paragraph(f"{s.object_distance_m:.0f}", st["td"]),
            Paragraph(f"{s.reflected_temp_c:.1f}",  st["td"]),
            Paragraph(f"{s.max_temp_c:.1f}",        st["td"]),
            gps_p,
        ])
    cw = [10*mm, 60*mm, 16*mm, 16*mm, 16*mm, 16*mm, 16*mm, W-150*mm]
    tbl = Table(rows, colWidths=cw, repeatRows=1)
    tbl.setStyle(_BASE_TBL)
    return tbl


# ─── Combined Summary Table (replaces separate summary + params) ──────────────
def _combined_summary_table(stats_list: list, st: dict, W: float) -> Table:
    """
    Summary: # | Thermal File | Max°C | Mean°C | GPS
    Min°C, Emiss, Humid%, Dist m, Refl°C removed per user request.
    """
    hdrs = ["#", "Thermal File", "Max°C", "Mean°C", "GPS (Lat / Lon)"]
    rows = [[Paragraph(h, st["th"]) for h in hdrs]]
    for i, s in enumerate(stats_list):
        # GPS hyperlink
        if s.gps_lat and s.gps_lon:
            url = (f"https://www.google.com/maps/search/?api=1"
                   f"&query={s.gps_lat:.6f},{s.gps_lon:.6f}")
            gps_p = Paragraph(
                f'<link href="{url}" color="#2980b9">'
                f'<u>{s.gps_lat:.5f}, {s.gps_lon:.5f}</u></link>',
                ParagraphStyle("gpc", fontName="Helvetica", fontSize=7.5,
                               textColor=C_BLUE, alignment=TA_CENTER))
        else:
            gps_p = Paragraph("—", st["small"])

        rows.append([
            Paragraph(str(i+1),               st["td"]),
            Paragraph(s.filename[:38],         st["td_l"]),
            Paragraph(f"{s.max_temp_c:.1f}",   st["td"]),
            Paragraph(f"{s.mean_temp_c:.1f}",  st["td"]),
            gps_p,
        ])
    # #=11 | file=62 | max=16 | mean=16 | GPS fits on one line with wider col
    num_w  = 11*mm
    file_w = 62*mm
    tmp_w  = 16*mm
    gps_w  = W - num_w - file_w - 2*tmp_w   # ~56mm — enough for "13.89751, 101.55754"
    cw = [num_w, file_w, tmp_w, tmp_w, gps_w]
    tbl = Table(rows, colWidths=cw, repeatRows=1)
    tbl.setStyle(_BASE_TBL)
    return tbl


# ─── Main Entry Point ─────────────────────────────────────────────────────────
def generate_report(
    stats_list: list,
    hotspots_by_file: dict,
    annotated_image_paths: dict,
    histogram_paths: dict,
    output_path: str,
    report_title: str = "Thermal Drone Inspection Report",
    site_name: str = "",
    inspector: str = "",
    company: str = "NPS Industrial Service",
    threshold_c: float = 60.0,
    zoom_folder: str = "",
    wide_folder: str = "",
    thermal_render_paths: dict = None,
    thermal_filepaths: dict = None,
    work_dir: str = None,
    cover_image_path: str = "",
    inspection_date: str = "",
) -> str:
    """
    Args:
        thermal_render_paths: filename -> path of pre-rendered thermal PNG
            (generated by visualizer.render_thermal_page during the batch).
        thermal_filepaths:    filename -> original DJI _T.JPG path, used to
            look up paired _W/_Z images.
    """
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    if not work_dir:
        work_dir = os.path.join(os.path.dirname(output_path), "_render_tmp")
    os.makedirs(work_dir, exist_ok=True)

    st = _styles()

    # Portrait dimensions
    A4_W  = A4[0]; A4_H  = A4[1]
    LND_W = A4[1]; LND_H = A4[0]   # landscape = A4 rotated
    PORT_W = A4_W - 30*mm           # usable portrait width
    LND_UW = LND_W - 20*mm         # usable landscape width (10mm margins each side)
    LND_UH = LND_H - 24*mm - 16*mm # usable landscape height (top bar + bottom footer)

    # ── BaseDocTemplate with two page templates ──────────────────────────────
    #   "portrait"  — A4 portrait  (cover, summary, all-params pages)
    #   "landscape" — A4 landscape (inspection point pages)

    def _portrait_frame():
        return Frame(15*mm, 24*mm, PORT_W, A4_H - 18*mm - 24*mm,
                     leftPadding=0, rightPadding=0,
                     topPadding=0, bottomPadding=0)

    def _landscape_frame():
        return Frame(10*mm, 16*mm, LND_UW, LND_UH,
                     leftPadding=0, rightPadding=0,
                     topPadding=0, bottomPadding=0)

    def _make_portrait_deco(canvas, doc):
        _page_deco_sized(canvas, doc, A4_W, A4_H)

    def _make_landscape_deco(canvas, doc):
        _page_deco_sized(canvas, doc, LND_W, LND_H)

    port_tmpl = PageTemplate(id="portrait",
                              frames=[_portrait_frame()],
                              onPage=_make_portrait_deco)
    lnd_tmpl  = PageTemplate(id="landscape",
                              frames=[_landscape_frame()],
                              onPage=_make_landscape_deco,
                              pagesize=landscape(A4))

    doc = BaseDocTemplate(
        output_path,
        pageTemplates=[port_tmpl, lnd_tmpl],
        pagesize=A4,
        title=report_title, author=inspector or company,
    )

    W = PORT_W   # default usable width = portrait
    story = [NextPageTemplate("portrait")]

    # ── COVER ─────────────────────────────────────────────────────────────
    # Large centered navy title block
    cov_hdr = Table(
        [[Paragraph("THERMAL IMAGING REPORT",
                    ParagraphStyle("ct_big", fontName="Helvetica-Bold", fontSize=26,
                                   textColor=C_WHITE, alignment=TA_CENTER))]],
        colWidths=[W])
    cov_hdr.setStyle(TableStyle([
        ("BACKGROUND",    (0,0),(-1,-1), C_NAVY),
        ("TOPPADDING",    (0,0),(-1,-1), 28),
        ("BOTTOMPADDING", (0,0),(-1,-1), 24),
        ("LEFTPADDING",   (0,0),(-1,-1), 10),
        ("RIGHTPADDING",  (0,0),(-1,-1), 10),
    ]))
    story.append(Spacer(1, 14*mm))
    story.append(cov_hdr)
    story.append(Spacer(1, 8*mm))

    # Subtitle (report title) — centered below header
    if report_title:
        story.append(Paragraph(report_title, ParagraphStyle(
            "rt", fontName="Helvetica-Bold", fontSize=16,
            textColor=C_NAVY, alignment=TA_CENTER, spaceAfter=4)))

    story.append(Spacer(1, 6*mm))
    story.append(HRFlowable(width=W, thickness=1.5, color=C_BLUE, spaceAfter=10))

    # ── Unified cover table: left=details, right=images-count card ──────────
    display_date = inspection_date if inspection_date else datetime.now().strftime("%d %B %Y")

    lbl_s = ParagraphStyle("il", fontName="Helvetica-Bold", fontSize=9,
                            textColor=C_TEXT_LIGHT)
    val_s = ParagraphStyle("iv", fontName="Helvetica", fontSize=10,
                            textColor=C_TEXT)
    val_s_big = ParagraphStyle("ivb", fontName="Helvetica-Bold", fontSize=11,
                                textColor=C_TEXT)

    # ── Cover table: 4-row info left, count card right ───────────────────────
    # Style matches reference: label col shaded, full grid, outer border
    LBL_W   = 38*mm
    VAL_W   = 78*mm
    RIGHT_W = W - LBL_W - VAL_W  # remaining width for count card

    row_h_pt = 10.5*mm   # explicit row height keeps left & right identical

    # Build flat 4-row × 3-col table: [label | value | (count cell spans rows)]
    # ReportLab spanRows trick: build as a 2-column left table + separate right table
    # then join them — cleaner than SPAN which ReportLab handles poorly.
    info_rows = [
        [Paragraph("Inspection Date", lbl_s), Paragraph(display_date,    val_s_big)],
        [Paragraph("Inspector",       lbl_s), Paragraph(inspector or "—", val_s)],
        [Paragraph("Company",         lbl_s), Paragraph(company or "—",   val_s)],
        [Paragraph("Site",            lbl_s), Paragraph(site_name or "—", val_s_big)],
    ]
    n_rows = len(info_rows)

    left_tbl = Table(info_rows,
                     colWidths=[LBL_W, VAL_W],
                     rowHeights=[row_h_pt] * n_rows)
    left_tbl.setStyle(TableStyle([
        ("BACKGROUND",    (0, 0), (0, -1), C_ROW_ALT),   # label column shaded
        ("GRID",          (0, 0), (-1, -1), 0.5, C_BORDER),
        ("TOPPADDING",    (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING",   (0, 0), (-1, -1), 10),
        ("RIGHTPADDING",  (0, 0), (-1, -1), 8),
        ("VALIGN",        (0, 0), (-1, -1), "MIDDLE"),
    ]))

    # Right card: count centered vertically across full height
    count_st = ParagraphStyle("cnt", fontName="Helvetica-Bold", fontSize=48,
                               textColor=C_BLUE, alignment=TA_CENTER, leading=56)
    sub_st   = ParagraphStyle("sub", fontName="Helvetica", fontSize=9,
                               textColor=C_TEXT_LIGHT, alignment=TA_CENTER)
    right_tbl = Table(
        [[Paragraph(f"<b>{len(stats_list)}</b>", count_st)],
         [Paragraph("Images Analyzed", sub_st)]],
        colWidths=[RIGHT_W],
        rowHeights=[row_h_pt * n_rows * 0.72, row_h_pt * n_rows * 0.28],
    )
    right_tbl.setStyle(TableStyle([
        ("BACKGROUND",    (0, 0), (-1, -1), C_ROW_ALT),
        ("BOX",           (0, 0), (-1, -1), 0.5, C_BORDER),
        ("VALIGN",        (0, 0), (0,  0),  "BOTTOM"),
        ("VALIGN",        (0, 1), (0, -1),  "TOP"),
        ("ALIGN",         (0, 0), (-1, -1), "CENTER"),
        ("TOPPADDING",    (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))

    # Outer wrapper: left info + right count card, with outer border box
    cover_tbl = Table(
        [[left_tbl, right_tbl]],
        colWidths=[LBL_W + VAL_W, RIGHT_W],
    )
    cover_tbl.setStyle(TableStyle([
        ("VALIGN",        (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING",   (0, 0), (-1, -1), 0),
        ("RIGHTPADDING",  (0, 0), (-1, -1), 0),
        ("TOPPADDING",    (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ("BOX",           (0, 0), (-1, -1), 1.0, C_BORDER),
    ]))
    story.append(cover_tbl)

    # ── Optional cover image ───────────────────────────────────────────────
    if cover_image_path and os.path.exists(cover_image_path):
        story.append(Spacer(1, 10*mm))   # generous spacing above
        from PIL import Image as PILImage
        with PILImage.open(cover_image_path) as pil_img:
            iw, ih = pil_img.size
        # Fill full usable width, allow up to 110mm tall
        max_w = W
        max_h = 110*mm
        scale = min(max_w / iw, max_h / ih)
        disp_w, disp_h = iw * scale, ih * scale
        story.append(RLImage(cover_image_path, width=disp_w, height=disp_h))

    story.append(PageBreak())

    # ── PAGE 2+: COMBINED SUMMARY TABLE (stats + object params) ─────────────
    story.append(Spacer(1, 6*mm))
    story.append(_heading("Inspection Summary — All Images", st, W))
    story.append(Spacer(1, 4*mm))
    story.append(_combined_summary_table(stats_list, st, W))
    # Switch to landscape BEFORE the PageBreak so no blank page is inserted
    story.append(NextPageTemplate("landscape"))
    story.append(PageBreak())

    # ── LANDSCAPE INSPECTION POINT PAGES ──────────────────────────────────────

    for idx, stats in enumerate(stats_list):
        hs_list = hotspots_by_file.get(stats.filename, [])
        pt = idx + 1

        # Landscape usable area
        lw = LND_UW   # ~277mm
        lh = LND_UH   # ~181mm

        # --- Heading bar (full width) ---
        heading_bar = Table(
            [[Paragraph(f"    Inspection Point {pt}  —  {stats.filename}",
                        st["section"])]],
            colWidths=[lw])
        heading_bar.setStyle(TableStyle([
            ("BACKGROUND",    (0,0),(-1,-1), C_NAVY),
            ("TOPPADDING",    (0,0),(-1,-1), 6),
            ("BOTTOMPADDING", (0,0),(-1,-1), 6),
            ("LEFTPADDING",   (0,0),(-1,-1), 4),
            ("RIGHTPADDING",  (0,0),(-1,-1), 8),
        ]))
        story.append(heading_bar)
        story.append(Spacer(1, 3*mm))

        # --- Pre-rendered thermal PNG (from the batch loop) ---
        base = os.path.splitext(stats.filename)[0]
        thermal_png = (thermal_render_paths or {}).get(stats.filename)
        if not thermal_png or not os.path.exists(thermal_png):
            # Fall back to the side-by-side annotated jpg if no clean render.
            thermal_png = annotated_image_paths.get(stats.filename)

        # --- Find paired image (uses original DJI filepath for filename match) ---
        tf_path = (thermal_filepaths or {}).get(stats.filename, stats.filename)
        zoom_src = (_find_paired(tf_path, zoom_folder, "Z") or
                    _find_paired(tf_path, wide_folder, "W"))
        zoom_thumb = None
        if zoom_src and os.path.exists(zoom_src):
            zoom_out = os.path.join(work_dir, f"{base}_zoom.jpg")
            _zoom_thumb(zoom_src, zoom_out)
            zoom_thumb = zoom_out

        # --- Landscape layout: left=thermal | right=wide | bottom=mini params ---
        # Available height after heading (~3mm spacer + 6mm heading = 9mm used)
        img_area_h = lh - 9*mm - 32*mm   # total height available for images
        img_w = (lw - 4*mm) / 2             # max width per image

        def _img_cell_lnd(path, label, max_iw, max_ih):
            if path and os.path.exists(path):
                # Preserve aspect ratio — never stretch
                from PIL import Image as PILImg
                try:
                    with PILImg.open(path) as pi:
                        pw, ph = pi.size
                    scale = min(max_iw / pw, max_ih / ph)
                    widget = RLImage(path, width=pw*scale, height=ph*scale)
                except Exception:
                    widget = RLImage(path, width=max_iw, height=max_ih)
            else:
                widget = Table([[Paragraph(f"[{label}]", st["small"])]],
                               colWidths=[max_iw], rowHeights=[max_ih])
                widget.setStyle(TableStyle([
                    ("BACKGROUND",(0,0),(-1,-1),C_ROW_ALT),
                    ("VALIGN",    (0,0),(-1,-1),"MIDDLE"),
                    ("ALIGN",     (0,0),(-1,-1),"CENTER"),
                    ("BOX",       (0,0),(-1,-1),0.4,C_BORDER),
                ]))
            cap = Paragraph(label, st["caption"])
            cell = Table([[widget],[cap]], colWidths=[max_iw])
            cell.setStyle(TableStyle([
                ("LEFTPADDING",  (0,0),(-1,-1),0),("RIGHTPADDING",  (0,0),(-1,-1),0),
                ("TOPPADDING",   (0,0),(-1,-1),0),("BOTTOMPADDING", (0,0),(-1,-1),0),
            ]))
            return cell

        thermal_lbl = base
        zoom_lbl = (os.path.splitext(os.path.basename(zoom_src))[0]
                    if zoom_src else "RGB Image — Not Available")

        img_row = Table(
            [[_img_cell_lnd(thermal_png, thermal_lbl, img_w, img_area_h),
              _img_cell_lnd(zoom_thumb,  zoom_lbl,    img_w, img_area_h)]],
            colWidths=[img_w, img_w + 4*mm],
        )
        img_row.setStyle(TableStyle([
            ("VALIGN",       (0,0),(-1,-1),"TOP"),
            ("LEFTPADDING",  (0,0),(-1,-1),0),("RIGHTPADDING",  (0,0),(-1,-1),0),
            ("TOPPADDING",   (0,0),(-1,-1),0),("BOTTOMPADDING", (0,0),(-1,-1),0),
            ("LINEAFTER",    (0,0),(0,-1), 0.5, C_BORDER),
        ]))
        story.append(img_row)
        story.append(Spacer(1, 3*mm))

        # --- Compact params strip at bottom (horizontal, single row) ---
        lbl_st = ParagraphStyle("lp", fontName="Helvetica-Bold", fontSize=8,
                                 textColor=C_WHITE)
        val_st = ParagraphStyle("vp", fontName="Helvetica-Bold", fontSize=9,
                                 textColor=C_TEXT, alignment=TA_CENTER)

        # GPS hyperlink
        if stats.gps_lat and stats.gps_lon:
            url = (f"https://www.google.com/maps/search/?api=1"
                   f"&query={stats.gps_lat:.6f},{stats.gps_lon:.6f}")
            gps_cell = Paragraph(
                f'<link href="{url}" color="#2980b9">'
                f'<u>{stats.gps_lat:.5f}, {stats.gps_lon:.5f}</u></link>',
                ParagraphStyle("gpl", fontName="Helvetica", fontSize=8,
                               textColor=C_BLUE, alignment=TA_CENTER))
        else:
            gps_cell = Paragraph("—", val_st)

        param_fields = [
            ("Emissivity",     f"{stats.emissivity:.2f}"),
            ("Humidity",       f"{stats.humidity_pct:.0f} %"),
            ("Distance",       f"{stats.object_distance_m:.0f} m"),
            ("Reflected",      f"{stats.reflected_temp_c:.1f} °C"),
            ("Max Temp",       f"{stats.max_temp_c:.1f} °C"),
            ("Min Temp",       f"{stats.min_temp_c:.1f} °C"),
            ("Mean Temp",      f"{stats.mean_temp_c:.1f} °C"),
        ]
        n = len(param_fields) + 1  # +1 for GPS
        col_w_p = lw / n

        hdr_row = [Paragraph(k, lbl_st) for k, _ in param_fields]
        hdr_row.append(Paragraph("GPS Location", lbl_st))
        val_row = [Paragraph(v, val_st) for _, v in param_fields]
        val_row.append(gps_cell)

        params_strip = Table(
            [hdr_row, val_row],
            colWidths=[col_w_p] * n,
        )
        params_strip.setStyle(TableStyle([
            ("BACKGROUND",    (0,0),(-1, 0), C_NAVY),
            ("TEXTCOLOR",     (0,0),(-1, 0), C_WHITE),
            ("FONTNAME",      (0,0),(-1, 0), "Helvetica-Bold"),
            ("BACKGROUND",    (0,1),(-1,-1), C_ROW_ALT),
            ("FONTSIZE",      (0,0),(-1,-1), 8),
            ("GRID",          (0,0),(-1,-1), 0.4, C_BORDER),
            ("TOPPADDING",    (0,0),(-1,-1), 4),
            ("BOTTOMPADDING", (0,0),(-1,-1), 4),
            ("LEFTPADDING",   (0,0),(-1,-1), 4),
            ("VALIGN",        (0,0),(-1,-1), "MIDDLE"),
            ("ALIGN",         (0,0),(-1,-1), "CENTER"),
        ]))
        story.append(params_strip)

        if idx < len(stats_list) - 1:
            story.append(PageBreak())

    doc.build(story)
    logger.info(f"PDF report generated: {output_path}")
    return output_path
