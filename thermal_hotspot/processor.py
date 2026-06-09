"""
processor.py — Hotspot Detection & Region Analysis
Applies threshold and contour-based detection to find thermal hotspots
in a decoded temperature matrix. Supports fixed-threshold and delta-T methods.
"""

import logging
import numpy as np
import cv2
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass
class Hotspot:
    """Represents a single detected hotspot region."""
    hotspot_id: int
    max_temp: float          # °C
    mean_temp: float         # °C
    min_temp: float          # °C
    centroid_x: int          # pixel column
    centroid_y: int          # pixel row
    bbox_x: int              # bounding box top-left column
    bbox_y: int              # bounding box top-left row
    bbox_w: int              # bounding box width (pixels)
    bbox_h: int              # bounding box height (pixels)
    area_px: int             # number of pixels in region
    contour: np.ndarray      # contour points (for drawing)


@dataclass
class DetectionConfig:
    """Configuration for hotspot detection."""
    # Fixed threshold: detect pixels above this temperature (°C)
    fixed_threshold_c: float = 60.0

    # Delta-T threshold: detect pixels N°C above image mean
    # Set to None to disable delta-T detection
    delta_t_threshold_c: Optional[float] = None

    # Morphological processing: min region area to count as a hotspot (px²)
    min_area_px: int = 20

    # Dilation kernel size for joining nearby pixels into regions
    dilation_kernel_size: int = 5

    # Merge mode: "fixed" | "delta" | "both" (OR combination)
    mode: str = "fixed"


DEFAULT_CONFIG = DetectionConfig()


def _build_hotspot_mask(
    temp: np.ndarray,
    valid: np.ndarray,
    cfg: DetectionConfig,
) -> np.ndarray:
    """
    Build a binary mask (uint8, 255=hotspot) from the temperature matrix.
    """
    mask = np.zeros(temp.shape, dtype=np.uint8)

    if cfg.mode in ("fixed", "both"):
        mask_fixed = (temp > cfg.fixed_threshold_c) & valid
        mask[mask_fixed] = 255

    if cfg.mode in ("delta", "both") and cfg.delta_t_threshold_c is not None:
        valid_temps = temp[valid]
        if len(valid_temps) > 0:
            reference = np.mean(valid_temps)
            mask_delta = (temp > reference + cfg.delta_t_threshold_c) & valid
            mask[mask_delta] = 255

    # Dilate to join nearby pixels into regions
    if cfg.dilation_kernel_size > 0:
        kernel = cv2.getStructuringElement(
            cv2.MORPH_ELLIPSE,
            (cfg.dilation_kernel_size, cfg.dilation_kernel_size),
        )
        mask = cv2.dilate(mask, kernel, iterations=1)

    return mask


def detect_hotspots(
    temp: np.ndarray,
    valid: np.ndarray,
    cfg: DetectionConfig = DEFAULT_CONFIG,
) -> list[Hotspot]:
    """
    Detect hotspot regions in a temperature matrix.

    Args:
        temp:   float32 HxW temperature array (may contain NaN)
        valid:  bool HxW mask of pixels with valid temperature data
        cfg:    DetectionConfig

    Returns:
        List of Hotspot objects sorted by max_temp descending
    """
    if temp.size == 0 or not valid.any():
        return []

    mask = _build_hotspot_mask(temp, valid, cfg)

    # One-pass connected components — gives bbox + pixel-count area for free,
    # no need to allocate H×W masks per region or call drawContours per blob.
    n_labels, labels, comp_stats, _ = cv2.connectedComponentsWithStats(
        mask, connectivity=8,
    )

    hotspots: list[Hotspot] = []
    for i in range(1, n_labels):  # 0 is background
        bx, by, bw, bh, area = (int(v) for v in comp_stats[i])
        if area < cfg.min_area_px:
            continue

        # Operate on the bbox crop — typically tiny vs. the full image.
        label_crop = labels[by:by + bh, bx:bx + bw] == i
        region_mask = label_crop & valid[by:by + bh, bx:bx + bw]
        region_pixels = temp[by:by + bh, bx:bx + bw][region_mask]
        if region_pixels.size == 0:
            continue

        # Centroid: mean of label-pixel coordinates within the bbox.
        ys_local, xs_local = np.where(label_crop)
        cx = int(xs_local.mean()) + bx
        cy = int(ys_local.mean()) + by

        # Contour for drawing — extract from the bbox crop, then translate
        # back to global coords. Avoids a full-image findContours pass.
        local_mask_u8 = (label_crop.astype(np.uint8)) * 255
        local_contours, _ = cv2.findContours(
            local_mask_u8, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE,
        )
        if local_contours:
            contour = local_contours[0] + np.array([[bx, by]], dtype=np.int32)
        else:
            contour = np.empty((0, 1, 2), dtype=np.int32)

        hotspots.append(Hotspot(
            hotspot_id=0,    # filled in after sort
            max_temp=float(region_pixels.max()),
            mean_temp=float(region_pixels.mean()),
            min_temp=float(region_pixels.min()),
            centroid_x=cx,
            centroid_y=cy,
            bbox_x=bx, bbox_y=by, bbox_w=bw, bbox_h=bh,
            area_px=int(region_pixels.size),
            contour=contour,
        ))

    # Sort hottest-first; assign severity-rank ids.
    hotspots.sort(key=lambda h: h.max_temp, reverse=True)
    for rank, hs in enumerate(hotspots):
        hs.hotspot_id = rank + 1

    logger.debug(
        f"Detected {len(hotspots)} hotspot(s) "
        f"(threshold={cfg.fixed_threshold_c}°C, mode={cfg.mode})"
    )
    return hotspots
