"""
thermal_hotspot — DJI Thermal Drone Hotspot Analyzer
=====================================================
Modular Python library for processing DJI RJPEG thermal images.

Modules:
    loader      — DJI RJPEG thermal data extraction & metadata parsing
    processor   — Hotspot detection with threshold & contour analysis
    analyzer    — Statistics calculation & CSV export
    visualizer  — Annotated image generation
    report      — PDF report generation
    main        — CLI orchestration & batch processing
"""

from .loader import (
    load_thermal_image,
    discover_images,
    ThermalImage,
    FlightMetadata,
    decode_dji_temperature,
    CAMERA_PROFILES,
)
from .processor import detect_hotspots, Hotspot, DetectionConfig
from .analyzer import compute_stats, ImageStats, write_summary_csv, write_hotspot_csv
from .visualizer import save_annotated_image, generate_temperature_histogram
from .report import generate_report
from .main import run_batch

__version__ = "1.0.0"
__author__ = "NPS Industrial Service"
