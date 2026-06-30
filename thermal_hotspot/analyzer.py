"""
analyzer.py — Statistics Calculation & CSV Export
Computes per-image statistics and writes structured CSV outputs.
"""

import csv
import logging
import os
from dataclasses import dataclass
from typing import Optional
import numpy as np

from .loader import ThermalImage
from .processor import Hotspot, DetectionConfig

logger = logging.getLogger(__name__)


@dataclass
class ImageStats:
    """Per-image statistics summary."""
    filename: str
    datetime: str
    drone_model: str
    gps_lat: Optional[float]
    gps_lon: Optional[float]
    gps_altitude_m: Optional[float]
    relative_altitude_m: Optional[float]
    gimbal_pitch_deg: Optional[float]
    gimbal_yaw_deg: Optional[float]
    image_width: int
    image_height: int
    min_temp_c: float
    max_temp_c: float
    mean_temp_c: float
    std_temp_c: float
    valid_pixels: int
    total_pixels: int
    emissivity: float
    reflected_temp_c: float
    ambient_temp_c: float
    humidity_pct: float
    object_distance_m: float
    hotspot_count: int
    hotspot_max_temp_c: Optional[float]    # hottest hotspot peak temp
    threshold_c: float
    classification: str                     # A/B/C/D per report standard

    @property
    def coverage_pct(self) -> float:
        return 100.0 * self.valid_pixels / max(self.total_pixels, 1)


def classify_delta_t(delta_t: Optional[float]) -> str:
    """
    Map a ΔT (°C, hotspot peak minus scene mean) to the Infraspection
    Institute severity class.

    This is the single source of truth for the A/B/C/D bands — every other
    module (visualizer, report, kml_export) imports this rather than
    re-implementing the thresholds.
    """
    if delta_t is None:
        return "N/A"
    if delta_t < 10:
        return "A"
    if delta_t < 20:
        return "B"
    if delta_t < 40:
        return "C"
    return "D"


# Backward-compatible alias (kept so existing imports / tests keep working).
_classify_delta_t = classify_delta_t


def compute_stats(
    thermal: ThermalImage,
    hotspots: list[Hotspot],
    cfg: DetectionConfig,
) -> ImageStats:
    """
    Compute statistics for a processed thermal image.

    Args:
        thermal: loaded ThermalImage
        hotspots: list of detected Hotspot objects
        cfg: DetectionConfig used during detection

    Returns:
        ImageStats object
    """
    temp = thermal.temperature
    valid = thermal.valid_mask
    meta = thermal.metadata

    valid_temps = temp[valid].astype(np.float64)

    min_t = float(valid_temps.min()) if len(valid_temps) else float("nan")
    max_t = float(valid_temps.max()) if len(valid_temps) else float("nan")
    mean_t = float(valid_temps.mean()) if len(valid_temps) else float("nan")
    std_t = float(valid_temps.std()) if len(valid_temps) else float("nan")

    hotspot_max = max((h.max_temp for h in hotspots), default=None)
    delta_t = (hotspot_max - mean_t) if hotspot_max is not None else None
    classification = _classify_delta_t(delta_t)

    return ImageStats(
        filename=meta.filename,
        datetime=meta.datetime,
        drone_model=meta.drone_model,
        gps_lat=meta.gps_lat,
        gps_lon=meta.gps_lon,
        gps_altitude_m=meta.gps_altitude_m,
        relative_altitude_m=meta.relative_altitude_m,
        gimbal_pitch_deg=meta.gimbal_pitch_deg,
        gimbal_yaw_deg=meta.gimbal_yaw_deg,
        image_width=meta.image_width,
        image_height=meta.image_height,
        min_temp_c=round(min_t, 2),
        max_temp_c=round(max_t, 2),
        mean_temp_c=round(mean_t, 2),
        std_temp_c=round(std_t, 2),
        valid_pixels=int(valid.sum()),
        total_pixels=int(valid.size),
        emissivity=meta.emissivity,
        reflected_temp_c=meta.reflected_temp_c,
        ambient_temp_c=meta.ambient_temp_c,
        humidity_pct=meta.humidity_pct,
        object_distance_m=meta.object_distance_m,
        hotspot_count=len(hotspots),
        hotspot_max_temp_c=round(hotspot_max, 2) if hotspot_max is not None else None,
        threshold_c=cfg.fixed_threshold_c,
        classification=classification,
    )


# ─── CSV Writers ────────────────────────────────────────────────────────────

SUMMARY_FIELDS = [
    "filename", "datetime", "drone_model",
    "gps_lat", "gps_lon", "gps_altitude_m", "relative_altitude_m",
    "gimbal_pitch_deg", "gimbal_yaw_deg",
    "image_width", "image_height",
    "min_temp_c", "max_temp_c", "mean_temp_c", "std_temp_c",
    "hotspot_count", "hotspot_max_temp_c",
    "threshold_c", "classification",
    "emissivity", "reflected_temp_c", "ambient_temp_c",
    "humidity_pct", "object_distance_m",
    "valid_pixels", "total_pixels",
]

HOTSPOT_FIELDS = [
    "filename", "hotspot_id",
    "max_temp_c", "mean_temp_c", "min_temp_c",
    "centroid_x", "centroid_y",
    "bbox_x", "bbox_y", "bbox_w", "bbox_h",
    "area_px",
]


def write_summary_csv(stats_list: list[ImageStats], output_path: str) -> None:
    """Write per-image summary statistics to CSV."""
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=SUMMARY_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for s in stats_list:
            row = {k: getattr(s, k, None) for k in SUMMARY_FIELDS}
            writer.writerow(row)
    logger.info(f"Summary CSV written: {output_path}")


def write_hotspot_csv(
    stats_list: list[ImageStats],
    hotspots_by_file: dict[str, list[Hotspot]],
    output_path: str,
) -> None:
    """Write detailed hotspot records to CSV."""
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=HOTSPOT_FIELDS)
        writer.writeheader()
        for stats in stats_list:
            hs_list = hotspots_by_file.get(stats.filename, [])
            for hs in hs_list:
                row = {
                    "filename": stats.filename,
                    "hotspot_id": hs.hotspot_id,
                    "max_temp_c": round(hs.max_temp, 2),
                    "mean_temp_c": round(hs.mean_temp, 2),
                    "min_temp_c": round(hs.min_temp, 2),
                    "centroid_x": hs.centroid_x,
                    "centroid_y": hs.centroid_y,
                    "bbox_x": hs.bbox_x,
                    "bbox_y": hs.bbox_y,
                    "bbox_w": hs.bbox_w,
                    "bbox_h": hs.bbox_h,
                    "area_px": hs.area_px,
                }
                writer.writerow(row)
    logger.info(f"Hotspot CSV written: {output_path}")
