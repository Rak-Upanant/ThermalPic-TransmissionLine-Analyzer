"""
visualizer.py — Annotated Thermal Image Generation
Creates colorized thermal images with hotspot overlays,
temperature scales, and metadata annotations.
"""

import logging
import os
import numpy as np
import cv2
import matplotlib
matplotlib.use("Agg")  # headless backend
import matplotlib.pyplot as plt

from .loader import ThermalImage
from .processor import Hotspot
from .analyzer import ImageStats, classify_delta_t

logger = logging.getLogger(__name__)

# Colormaps available for thermal display
COLORMAPS = {
    "inferno": "inferno",
    "iron": "hot",
    "rainbow": "jet",
    "grayscale": "gray",
    "viridis": "viridis",
}
DEFAULT_COLORMAP = "inferno"


def _normalize_temp(
    temp: np.ndarray,
    valid: np.ndarray,
    vmin: float = None,
    vmax: float = None,
) -> np.ndarray:
    """Normalize temperature array to 0–255 uint8 for display."""
    valid_temps = temp[valid]
    # Fall back to any finite pixels if the valid mask is empty, then to a
    # plain zero image if there is genuinely nothing to show (all-NaN).
    if valid_temps.size == 0:
        valid_temps = temp[np.isfinite(temp)]
    if valid_temps.size == 0:
        return np.zeros(temp.shape, dtype=np.uint8)

    if vmin is None:
        vmin = float(np.percentile(valid_temps, 1))
    if vmax is None:
        vmax = float(np.percentile(valid_temps, 99))

    norm = np.clip((temp - vmin) / max(vmax - vmin, 0.1), 0.0, 1.0)
    norm[~valid] = 0.0
    # Any remaining NaN (e.g. invalid pixels not covered by the mask) → 0.
    norm = np.nan_to_num(norm, nan=0.0)
    return (norm * 255).astype(np.uint8)


def generate_thermal_colormap(
    temp: np.ndarray,
    valid: np.ndarray,
    colormap: str = DEFAULT_COLORMAP,
    vmin: float = None,
    vmax: float = None,
) -> np.ndarray:
    """
    Convert temperature matrix to an RGB colormap image.

    Returns:
        uint8 HxWx3 BGR image (for cv2 compatibility)
    """
    norm_u8 = _normalize_temp(temp, valid, vmin, vmax)
    cmap_name = COLORMAPS.get(colormap, "inferno")
    cmap = plt.get_cmap(cmap_name)
    colored = (cmap(norm_u8 / 255.0)[:, :, :3] * 255).astype(np.uint8)
    return cv2.cvtColor(colored, cv2.COLOR_RGB2BGR)


def annotate_image(
    thermal_bgr: np.ndarray,
    hotspots: list[Hotspot],
    stats: ImageStats,
    show_contours: bool = True,
    show_bboxes: bool = True,
    show_labels: bool = True,
) -> np.ndarray:
    """
    Draw hotspot annotations onto a thermal BGR image.

    Returns:
        Annotated BGR image (copy of input)
    """
    out = thermal_bgr.copy()
    h, w = out.shape[:2]
    font = cv2.FONT_HERSHEY_SIMPLEX

    # Severity color map: A=green, B=yellow, C=orange, D=red
    severity_colors = {
        "A": (0, 200, 0),
        "B": (0, 200, 255),
        "C": (0, 128, 255),
        "D": (0, 0, 255),
    }

    for hs in hotspots:
        # Classify this individual hotspot vs. the scene mean.
        delta = hs.max_temp - stats.mean_temp_c
        cls = classify_delta_t(delta)

        color = severity_colors.get(cls, (0, 255, 255))

        # Draw contour
        if show_contours:
            cv2.drawContours(out, [hs.contour], -1, color, 2)

        # Draw bounding box
        if show_bboxes:
            cv2.rectangle(
                out,
                (hs.bbox_x, hs.bbox_y),
                (hs.bbox_x + hs.bbox_w, hs.bbox_y + hs.bbox_h),
                color, 1,
            )

        # Draw label: ID + peak temp
        if show_labels:
            label = f"#{hs.hotspot_id} {hs.max_temp:.1f}C [{cls}]"
            label_x = max(0, min(hs.centroid_x - 10, w - 120))
            label_y = max(18, hs.centroid_y - 8)

            # Shadow
            cv2.putText(out, label, (label_x + 1, label_y + 1),
                       font, 0.38, (0, 0, 0), 2, cv2.LINE_AA)
            cv2.putText(out, label, (label_x, label_y),
                       font, 0.38, color, 1, cv2.LINE_AA)

    # Stats overlay (top-left)
    overlay_lines = [
        f"Min: {stats.min_temp_c:.1f}C",
        f"Max: {stats.max_temp_c:.1f}C",
        f"Avg: {stats.mean_temp_c:.1f}C",
        f"Hotspots: {stats.hotspot_count}",
    ]
    for i, line in enumerate(overlay_lines):
        y = 16 + i * 16
        cv2.putText(out, line, (6, y + 1), font, 0.38, (0, 0, 0), 2, cv2.LINE_AA)
        cv2.putText(out, line, (5, y), font, 0.38, (255, 255, 255), 1, cv2.LINE_AA)

    return out


def save_annotated_image(
    thermal: ThermalImage,
    hotspots: list[Hotspot],
    stats: ImageStats,
    output_path: str,
    colormap: str = DEFAULT_COLORMAP,
) -> str:
    """
    Generate and save a side-by-side annotated thermal + RGB image.

    Returns:
        Path to saved file
    """
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)

    # Generate colorized thermal
    thermal_bgr = generate_thermal_colormap(
        thermal.temperature, thermal.valid_mask, colormap
    )
    annotated = annotate_image(thermal_bgr, hotspots, stats)

    # Resize visible image to match thermal dimensions (already BGR from loader)
    h, w = thermal.temperature.shape
    rgb_resized = cv2.resize(thermal.bgr, (w, h))

    # Side-by-side composite
    gap = np.zeros((h, 4, 3), dtype=np.uint8)
    composite = np.concatenate([annotated, gap, rgb_resized], axis=1)

    # Title bar
    title_bar = np.zeros((28, composite.shape[1], 3), dtype=np.uint8)
    title = (
        f"{thermal.metadata.filename}  |  "
        f"Threshold: {stats.threshold_c:.0f}C  |  "
        f"Hotspots: {stats.hotspot_count}  |  Class: {stats.classification}"
    )
    cv2.putText(title_bar, title, (8, 19), cv2.FONT_HERSHEY_SIMPLEX,
                0.42, (200, 200, 200), 1, cv2.LINE_AA)

    final = np.vstack([title_bar, composite])
    cv2.imwrite(output_path, final)
    logger.debug(f"Annotated image saved: {output_path}")
    return output_path


def generate_temperature_histogram(
    temp: np.ndarray,
    valid: np.ndarray,
    stats: ImageStats,
    output_path: str,
    threshold_c: float = 60.0,
) -> str:
    """Generate and save a temperature distribution histogram."""
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    valid_temps = temp[valid]

    fig, ax = plt.subplots(figsize=(6, 3), facecolor="#1a1a2e")
    ax.set_facecolor("#16213e")

    # Histogram
    counts, bins, patches = ax.hist(
        valid_temps, bins=60, color="#e94560", alpha=0.8, edgecolor="none"
    )

    # Color bars above threshold
    for patch, left in zip(patches, bins[:-1]):
        if left >= threshold_c:
            patch.set_facecolor("#ff6b6b")
            patch.set_alpha(1.0)

    # Threshold line
    ax.axvline(threshold_c, color="#ffd700", linewidth=1.5,
               linestyle="--", label=f"Threshold {threshold_c:.0f}°C")
    ax.axvline(stats.mean_temp_c, color="#00d4ff", linewidth=1.2,
               linestyle=":", label=f"Mean {stats.mean_temp_c:.1f}°C")

    ax.set_xlabel("Temperature (°C)", color="#e0e0e0", fontsize=9)
    ax.set_ylabel("Pixel Count", color="#e0e0e0", fontsize=9)
    ax.set_title(f"Temperature Distribution — {stats.filename}", color="#ffffff", fontsize=9)
    ax.tick_params(colors="#aaaaaa", labelsize=8)
    ax.spines[:].set_color("#444444")
    ax.legend(fontsize=7, facecolor="#1a1a2e", edgecolor="#444444",
              labelcolor="#e0e0e0")

    plt.tight_layout()
    plt.savefig(output_path, dpi=100, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close()
    logger.debug(f"Histogram saved: {output_path}")
    return output_path
