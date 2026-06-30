"""Unit tests for thermal_hotspot.kml_export."""

from xml.dom import minidom

import numpy as np

from thermal_hotspot.analyzer import ImageStats
from thermal_hotspot.processor import Hotspot
from thermal_hotspot.kml_export import write_kml


# ─── builders ────────────────────────────────────────────────────────────────
def _stats(filename="DJI_0001_T.JPG", gps=(13.75, 100.50), **over) -> ImageStats:
    lat, lon = (gps if gps else (None, None))
    base = dict(
        filename=filename, datetime="2026:04:23 09:45:22", drone_model="ZH20T",
        gps_lat=lat, gps_lon=lon, gps_altitude_m=120.0,
        relative_altitude_m=50.0, gimbal_pitch_deg=-90.0, gimbal_yaw_deg=0.0,
        image_width=640, image_height=512,
        min_temp_c=20.0, max_temp_c=85.0, mean_temp_c=30.0, std_temp_c=5.0,
        valid_pixels=327680, total_pixels=327680,
        emissivity=0.95, reflected_temp_c=23.0, ambient_temp_c=30.0,
        humidity_pct=70.0, object_distance_m=25.0,
        hotspot_count=0, hotspot_max_temp_c=85.0,
        threshold_c=60.0, classification="D",
    )
    base.update(over)
    return ImageStats(**base)


def _hotspot(hid=1, cx=320, cy=256, max_temp=85.0) -> Hotspot:
    return Hotspot(
        hotspot_id=hid, max_temp=max_temp, mean_temp=max_temp - 2,
        min_temp=max_temp - 5, centroid_x=cx, centroid_y=cy,
        bbox_x=cx - 5, bbox_y=cy - 5, bbox_w=10, bbox_h=10, area_px=100,
        contour=np.empty((0, 1, 2), dtype=np.int32),
    )


def _placemark_count(kml_path):
    dom = minidom.parse(str(kml_path))            # raises if not well-formed XML
    return len(dom.getElementsByTagName("Placemark"))


# ─── tests ───────────────────────────────────────────────────────────────────
def test_kml_is_well_formed_xml(tmp_path):
    out = tmp_path / "out.kml"
    write_kml([_stats()], {"DJI_0001_T.JPG": [_hotspot()]}, str(out))
    # minidom.parse raises on malformed XML — reaching the assert means OK.
    dom = minidom.parse(str(out))
    assert dom.getElementsByTagName("kml"), "missing <kml> root"


def test_pin_counts_image_plus_backprojected_hotspots(tmp_path):
    out = tmp_path / "out.kml"
    stats = _stats(filename="A_T.JPG")
    hotspots = {"A_T.JPG": [_hotspot(1, 320, 256), _hotspot(2, 100, 100)]}
    write_kml([stats], hotspots, str(out))
    # 1 image pin + 2 hotspot pins (nadir shot backprojects both).
    assert _placemark_count(out) == 3


def test_no_gps_means_no_image_pin_and_no_hotspot_pins(tmp_path):
    out = tmp_path / "out.kml"
    stats = _stats(filename="B_T.JPG", gps=None)
    write_kml([stats], {"B_T.JPG": [_hotspot()]}, str(out))
    # No GPS → no image pin, and hotspots can't be backprojected.
    assert _placemark_count(out) == 0


def test_missing_altitude_keeps_image_pin_but_drops_hotspot_pins(tmp_path):
    out = tmp_path / "out.kml"
    stats = _stats(filename="C_T.JPG", relative_altitude_m=None)
    write_kml([stats], {"C_T.JPG": [_hotspot()]}, str(out))
    # GPS present → image pin; no altitude → hotspot backprojection fails.
    assert _placemark_count(out) == 1


def test_styleurl_reflects_severity(tmp_path):
    out = tmp_path / "out.kml"
    write_kml([_stats(classification="D")],
              {"DJI_0001_T.JPG": [_hotspot()]}, str(out))
    text = out.read_text(encoding="utf-8")
    assert "#cls_D" in text          # image pin uses the scene classification
    assert "<styleUrl>" in text


def test_empty_input_still_writes_valid_kml(tmp_path):
    out = tmp_path / "empty.kml"
    write_kml([], {}, str(out))
    assert _placemark_count(out) == 0
