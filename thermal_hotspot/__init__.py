"""
thermal_hotspot — DJI Thermal Drone Hotspot Analyzer
=====================================================
Modular Python library for processing DJI RJPEG thermal images.

Modules:
    loader      — DJI RJPEG thermal data extraction & metadata parsing
    processor   — Hotspot detection with threshold & connected-components analysis
    analyzer    — Statistics calculation, A/B/C/D classification & CSV export
    visualizer  — Annotated image generation
    geo         — Pixel-to-world (lat/lon) backprojection of hotspots
    kml_export  — KML / Google Earth output
    report      — PDF report generation
    main        — CLI orchestration & batch processing
    gui         — Tkinter desktop front-end
"""

from .loader import (
    load_thermal_image,
    discover_images,
    ThermalImage,
    FlightMetadata,
    decode_dji_temperature,
    CAMERA_PROFILES,
    check_exiftool,
    ExifToolNotFoundError,
)
from .processor import detect_hotspots, Hotspot, DetectionConfig
from .analyzer import (
    compute_stats, ImageStats, classify_delta_t,
    write_summary_csv, write_hotspot_csv,
)
from .visualizer import save_annotated_image, generate_temperature_histogram
from .report import generate_report
from .main import run_batch

__version__ = "1.0.0"
__author__ = "NPS Industrial Service"

__all__ = [
    # loader
    "load_thermal_image", "discover_images", "ThermalImage", "FlightMetadata",
    "decode_dji_temperature", "CAMERA_PROFILES",
    "check_exiftool", "ExifToolNotFoundError",
    # processor
    "detect_hotspots", "Hotspot", "DetectionConfig",
    # analyzer
    "compute_stats", "ImageStats", "classify_delta_t",
    "write_summary_csv", "write_hotspot_csv",
    # visualizer
    "save_annotated_image", "generate_temperature_histogram",
    # report
    "generate_report",
    # main
    "run_batch",
]
