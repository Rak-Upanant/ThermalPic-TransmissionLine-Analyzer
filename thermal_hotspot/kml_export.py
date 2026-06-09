"""
kml_export.py — KML export for GIS / Google Earth.

Builds a single .kml file with:
  • One Folder of "Inspection Points" — pins at each image's drone GPS,
    description listing all hotspots in that image.
  • One Folder of "Hotspots" — pins at each hotspot's projected ground
    position (when GPS + altitude + gimbal data are sufficient to backproject).

Severity (A/B/C/D) controls the pin color. No external dependencies — KML
is plain XML and we stay close to the wire format.
"""

from __future__ import annotations

import html
import logging
import os
from typing import Iterable, Optional
from xml.sax.saxutils import escape as xml_escape

from .analyzer import ImageStats
from .geo import hotspot_world_coords_from_stats
from .processor import Hotspot

logger = logging.getLogger(__name__)


# Pin colors per severity. KML uses AABBGGRR (alpha + reverse-byte RGB).
_KML_PIN_COLORS: dict[str, str] = {
    "A":   "ff498418",   # green   (#1e8449 → ff 49 84 1e)
    "B":   "ff0d77b7",   # amber   (#b7770d)
    "C":   "ff0040a0",   # orange  (#a04000)
    "D":   "ff212b92",   # red     (#922b21)
    "N/A": "ff8c8c7f",   # grey
}

# Built-in Google Earth icon URLs we can reuse.
_PUSHPIN_ICON   = "http://maps.google.com/mapfiles/kml/pushpin/wht-pushpin.png"
_PADDLE_ICON    = "http://maps.google.com/mapfiles/kml/paddle/wht-blank.png"


def _classify_delta_t(delta_t: Optional[float]) -> str:
    """Mirror analyzer._classify_delta_t — kept local to avoid a back-import."""
    if delta_t is None:
        return "N/A"
    if delta_t < 10:  return "A"
    if delta_t < 20:  return "B"
    if delta_t < 40:  return "C"
    return "D"


def _styles_block() -> str:
    """Generate <Style> entries for each severity class, used by both folders."""
    parts = []
    for cls, color in _KML_PIN_COLORS.items():
        parts.append(f"""\
    <Style id="cls_{cls}">
      <IconStyle>
        <color>{color}</color>
        <scale>1.1</scale>
        <Icon><href>{_PUSHPIN_ICON}</href></Icon>
      </IconStyle>
      <LabelStyle><scale>0.8</scale></LabelStyle>
    </Style>
    <Style id="hs_{cls}">
      <IconStyle>
        <color>{color}</color>
        <scale>0.9</scale>
        <Icon><href>{_PADDLE_ICON}</href></Icon>
      </IconStyle>
      <LabelStyle><scale>0.7</scale></LabelStyle>
    </Style>""")
    return "\n".join(parts)


def _image_description_html(stats: ImageStats, hotspots: list[Hotspot]) -> str:
    """HTML body shown when the user clicks an image pin in Google Earth."""
    rows = []
    for hs in hotspots:
        delta = hs.max_temp - stats.mean_temp_c
        cls = _classify_delta_t(delta)
        rows.append(
            f"<tr><td>{hs.hotspot_id}</td>"
            f"<td>{hs.max_temp:.1f}&deg;C</td>"
            f"<td>{delta:+.1f}&deg;C</td>"
            f"<td>{hs.area_px}</td>"
            f"<td><b>{cls}</b></td></tr>"
        )
    table = (
        "<table border='1' cellpadding='4' cellspacing='0'>"
        "<tr><th>#</th><th>Max</th><th>&Delta;T</th><th>Area px&sup2;</th><th>Class</th></tr>"
        + "".join(rows) +
        "</table>"
    ) if rows else "<i>No hotspots detected.</i>"

    body = f"""\
<![CDATA[
<b>Filename:</b> {html.escape(stats.filename)}<br/>
<b>Datetime:</b> {html.escape(stats.datetime or "—")}<br/>
<b>Drone:</b> {html.escape(stats.drone_model or "—")}<br/>
<b>Min / Mean / Max:</b> {stats.min_temp_c:.1f} / {stats.mean_temp_c:.1f} / {stats.max_temp_c:.1f} &deg;C<br/>
<b>Hotspots:</b> {stats.hotspot_count} (overall class: {stats.classification})<br/>
<b>Altitude (AGL):</b> {(f"{stats.relative_altitude_m:.1f} m" if stats.relative_altitude_m is not None else "—")}<br/>
<b>Gimbal pitch / yaw:</b> {(f"{stats.gimbal_pitch_deg:.1f}&deg;" if stats.gimbal_pitch_deg is not None else "—")} /
{(f"{stats.gimbal_yaw_deg:.1f}&deg;" if stats.gimbal_yaw_deg is not None else "—")}
<br/><br/>{table}
]]>"""
    return body


def _hotspot_description_html(stats: ImageStats, hs: Hotspot, cls: str) -> str:
    delta = hs.max_temp - stats.mean_temp_c
    return f"""\
<![CDATA[
<b>From:</b> {html.escape(stats.filename)}<br/>
<b>Hotspot #{hs.hotspot_id}</b><br/>
<b>Max temp:</b> {hs.max_temp:.1f} &deg;C<br/>
<b>&Delta;T vs scene mean:</b> {delta:+.1f} &deg;C<br/>
<b>Area:</b> {hs.area_px} px&sup2;<br/>
<b>Severity:</b> <b>{cls}</b><br/>
<b>Centroid (px):</b> ({hs.centroid_x}, {hs.centroid_y})
]]>"""


def write_kml(
    stats_list: Iterable[ImageStats],
    hotspots_by_file: dict[str, list[Hotspot]],
    output_path: str,
    document_name: str = "Thermal Hotspot Inspection",
) -> str:
    """
    Write a KML file with image-level and hotspot-level placemarks.

    Returns the output path. Hotspots without enough data to backproject are
    only included in the image-level Folder (their ΔT class is still shown
    in the description).
    """
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    stats_list = list(stats_list)

    image_pins: list[str] = []
    hotspot_pins: list[str] = []

    for stats in stats_list:
        hs_list = hotspots_by_file.get(stats.filename, [])

        # --- Image pin (skip if no GPS) ---
        if stats.gps_lat is not None and stats.gps_lon is not None:
            alt = stats.gps_altitude_m if stats.gps_altitude_m is not None else 0.0
            image_pins.append(f"""\
      <Placemark>
        <name>{xml_escape(stats.filename)}</name>
        <description>{_image_description_html(stats, hs_list)}</description>
        <styleUrl>#cls_{stats.classification}</styleUrl>
        <Point>
          <altitudeMode>absolute</altitudeMode>
          <coordinates>{stats.gps_lon:.7f},{stats.gps_lat:.7f},{alt:.1f}</coordinates>
        </Point>
      </Placemark>""")

        # --- Per-hotspot pins (where backprojection succeeds) ---
        for hs in hs_list:
            world = hotspot_world_coords_from_stats(hs, stats)
            if world is None:
                continue
            lat, lon = world
            delta = hs.max_temp - stats.mean_temp_c
            cls = _classify_delta_t(delta)
            label = f"{stats.filename} #{hs.hotspot_id}  {hs.max_temp:.1f}°C [{cls}]"
            hotspot_pins.append(f"""\
      <Placemark>
        <name>{xml_escape(label)}</name>
        <description>{_hotspot_description_html(stats, hs, cls)}</description>
        <styleUrl>#hs_{cls}</styleUrl>
        <Point>
          <coordinates>{lon:.7f},{lat:.7f},0</coordinates>
        </Point>
      </Placemark>""")

    image_folder = (
        f"    <Folder><name>Inspection Points ({len(image_pins)})</name>\n"
        + "\n".join(image_pins) +
        "\n    </Folder>"
    ) if image_pins else ""

    hotspot_folder = (
        f"    <Folder><name>Hotspots ({len(hotspot_pins)})</name>\n"
        + "\n".join(hotspot_pins) +
        "\n    </Folder>"
    ) if hotspot_pins else ""

    kml = f"""<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2">
  <Document>
    <name>{xml_escape(document_name)}</name>
{_styles_block()}
{image_folder}
{hotspot_folder}
  </Document>
</kml>
"""

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(kml)

    logger.info(
        f"KML written: {output_path}  "
        f"({len(image_pins)} image pins, {len(hotspot_pins)} hotspot pins)"
    )
    return output_path
