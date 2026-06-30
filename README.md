# DJI Thermal Hotspot Analyzer

[![Tests](https://github.com/Rak-Upanant/ThermalPic-TransmissionLine-Analyzer/actions/workflows/tests.yml/badge.svg)](https://github.com/Rak-Upanant/ThermalPic-TransmissionLine-Analyzer/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Batch-processing tool for **DJI RJPEG thermal images** from the Zenmuse H20T / ZH20T, XT2, and Mavic 3T series. Decodes radiometric temperature matrices, detects hotspots, classifies them with the Infraspection A/B/C/D scheme, and produces structured CSV data, annotated images, a professional PDF inspection report, and (optionally) a KML overlay of GPS-tagged hotspots.

CLI **and** GUI front-ends. No DJI SDK required — only ExifTool.

---

## Features

| Feature | Details |
|---|---|
| **Thermal extraction** | Reads the `ThermalData` DN array + `ThermalCalibration` LUT directly from EXIF via a persistent ExifTool session — no DJI SDK |
| **Per-camera calibration** | Sensor-specific DN/LUT ratios (ZH20T / H20T / XT2). Unknown cameras hit a documented default with a loud warning |
| **Robust decode** | Argmin-based LUT anchor (handles non-monotonic LUTs) + sentinel filtering. Strict-by-default: missing calibration LUT raises rather than silently producing garbage |
| **Hotspot detection** | Fixed-threshold (°C) and/or ΔT-above-mean. Single-pass `connectedComponentsWithStats` — fast and bbox-local |
| **Statistics** | Min / Max / Mean / Std per image; A/B/C/D classification per Infraspection Institute |
| **Batch processing** | Folder-based, optional recursive, optional multiprocessing. Memory stays flat across the batch (no `ThermalImage` retention) |
| **CSV export** | `summary.csv` (per-image) + `hotspots.csv` (per-region) |
| **Annotated images** | Side-by-side thermal + visible with bounding boxes, class labels, and an overlay strip |
| **PDF report** | A4 landscape inspection points + portrait cover + summary table; per-image GPS hyperlinked to Google Maps. In the "Inspection Summary — All Images" table, rows whose peak temperature exceeds the threshold are highlighted, and each **Thermal File** name is a clickable link that jumps to that image's inspection page |
| **KML / GIS export** | `--kml` writes one image pin per inspection point and one hotspot pin per backprojected ground location (severity-coloured) |
| **GUI** | Single-column scrollable Tk app. Threshold + min-area sliders, route reordering via Excel, cover-image embed, live log of package warnings |
| **Tests** | 91 unit tests (`pytest`) covering LUT decode, hotspot detection, classification, GPS parsing, pixel-to-world projection, KML export, image pairing, report links, and the CLI — run automatically on every push (GitHub Actions, Python 3.10–3.13 × Windows/Ubuntu) |

---

## Project layout

```
ThermalPic-TransmissionLine-Analyzer/
├── thermal_hotspot/           # Python package
│   ├── __init__.py
│   ├── loader.py              # DJI RJPEG load + persistent ExifTool session
│   ├── processor.py           # Hotspot detection (connected components)
│   ├── analyzer.py            # Per-image stats + CSV writers
│   ├── visualizer.py          # Annotated images + histogram
│   ├── geo.py                 # Pixel-to-world backprojection
│   ├── kml_export.py          # KML / Google Earth output
│   ├── report.py              # PDF report (ReportLab)
│   ├── main.py                # CLI orchestration + batch runner
│   ├── gui.py                 # Tk GUI (App class + thread plumbing)
│   └── _gui_widgets.py        # Shared Tk widgets / styles
├── tests/                     # Pytest suite (91 tests)
│   ├── test_loader.py
│   ├── test_processor.py
│   ├── test_analyzer.py
│   ├── test_geo.py
│   ├── test_kml_export.py
│   ├── test_report.py
│   └── test_cli.py
├── .github/workflows/tests.yml  # CI: pytest on Py 3.10–3.13, Windows + Ubuntu
├── pyproject.toml             # PEP 621 packaging
├── requirements.txt
├── .gitignore
├── LICENSE                    # MIT
├── run.bat                    # Convenience: launch the GUI on Windows
└── README.md
```

---

## Installation

### 1. System dependency — ExifTool

```bash
# Ubuntu / Debian
sudo apt-get install libimage-exiftool-perl

# macOS
brew install exiftool

# Windows — download installer from https://exiftool.org/
```

### 2. Python install

```bash
# Runtime only:
pip install -r requirements.txt

# Or install the package + console scripts:
pip install -e .

# With test dependencies:
pip install -e ".[test]"
```

This installs two console scripts:

```bash
thermal-hotspot      --input ./images/ --output ./out/   # CLI
thermal-hotspot-gui                                       # GUI
```

---

## Usage

### Command-line

```bash
# Process a folder of DJI _T.JPG images
python -m thermal_hotspot.main \
    --input /path/to/thermal_images/ \
    --output ./output \
    --threshold 60.0

# Single image
python -m thermal_hotspot.main \
    --input DJI_20260318102457_0017_T.JPG \
    --output ./output --single

# Full pipeline with KML, parallel workers, and report metadata
python -m thermal_hotspot.main \
    --input ./images/ \
    --output ./results/ \
    --threshold 55.0 \
    --mode both \
    --delta-t 15.0 \
    --workers 4 \
    --colormap iron \
    --kml \
    --site "PTT Station — Sub7.1/7.3" \
    --inspector "Rak Upanant" \
    --company "NPS Industrial Service"
```

### Full CLI options

```
--input PATH          Folder of _T.JPG images (or single file with --single)
--output DIR          Output directory                          [default: ./output]
--threshold FLOAT     Fixed hotspot threshold in °C             [default: 60.0]
--delta-t FLOAT       ΔT above mean for delta-mode detection
--mode STR            fixed | delta | both                       [default: fixed]
--colormap STR        inferno | iron | rainbow | viridis | grayscale
--min-area INT        Minimum hotspot area in pixels             [default: 20]
--recursive           Recurse into subdirectories
--no-pdf              Skip PDF report generation
--no-images           Skip annotated image generation
--no-csv              Skip summary.csv / hotspots.csv export
--kml                 Export hotspots.kml (GPS-tagged markers)
--keep-temp           Keep _render_tmp working directory after the run
--workers INT         Parallel worker processes                  [default: 1]
--report-title STR    PDF report title
--site STR            Site name on report cover
--inspector STR       Inspector name
--company STR         Company name
--zoom-folder DIR     Folder of paired _Z.JPG images
--wide-folder DIR     Folder of paired _W.JPG images
--cover-image FILE    Image embedded on the report cover
--single              Process a single image file
--verbose / -v        Enable debug logging
```

### GUI

```bash
thermal-hotspot-gui          # if installed
python -m thermal_hotspot.gui # otherwise
# or on Windows:
run.bat
```

The GUI is one scrollable column:

1. **Folders** — select Thermal folder; Wide / Zoom folders auto-detected if siblings.
2. **Route Order** — image list shown in flight order. Export to Excel, reorder rows, re-import.
3. **Cover Image** — optional photo embedded on the report cover.
4. **Report Information** — title, site, inspector, company, inspection date.
5. **Object Parameters** — emissivity, humidity, distance, reflected/ambient temp (overrides EXIF for every image — applied *before* the LUT decode so calibration uses the final values).
6. **Detection Settings** — hotspot threshold (°C), min area (px²), and "Export hotspots.kml" checkbox.
7. **Run** — runs analysis off-thread; package warnings (e.g. unknown camera, missing LUT) appear in the log.

### Python API

```python
from thermal_hotspot import (
    run_batch, DetectionConfig,
    load_thermal_image, detect_hotspots, compute_stats,
    decode_dji_temperature, CAMERA_PROFILES,
)

cfg = DetectionConfig(
    fixed_threshold_c=60.0,
    delta_t_threshold_c=None,    # or e.g. 15.0 for delta mode
    min_area_px=20,
    mode="fixed",                # "fixed" | "delta" | "both"
)

results = run_batch(
    input_path="/path/to/images/",
    output_dir="./output",
    cfg=cfg,
    colormap="inferno",
    save_kml=True,
    site_name="My Site",
    inspector="Rak Upanant",
)
# results: {"stats_list", "hotspots_by_file", "results", "pdf_path",
#           "csv_paths", "kml_path"}
```

```python
# Lower-level: load a single image, override calibration, detect hotspots
thermal = load_thermal_image(
    "DJI_20260318102457_0017_T.JPG",
    emissivity_override=0.92,
    reflected_temp_override=23.0,
)
print(thermal.temperature.shape)              # (512, 640)
print(thermal.temperature[thermal.valid_mask].max())   # peak °C
print(thermal.metadata.gps_lat)               # GPS lat
print(thermal.metadata.emissivity)            # 0.92 (from override)

hotspots = detect_hotspots(thermal.temperature, thermal.valid_mask, cfg)
for hs in hotspots:
    print(f"#{hs.hotspot_id}: {hs.max_temp:.1f}°C at ({hs.centroid_x},{hs.centroid_y})")

stats = compute_stats(thermal, hotspots, cfg)
print(stats.classification)                   # A/B/C/D
```

```python
# Backproject a hotspot pixel to a ground (lat, lon)
from thermal_hotspot.geo import hotspot_world_coords_from_stats

for hs in hotspots:
    world = hotspot_world_coords_from_stats(hs, stats)
    if world is not None:
        lat, lon = world
        print(f"#{hs.hotspot_id} ground position: {lat:.6f}, {lon:.6f}")
```

```python
# Pure decode if you already have raw arrays (no I/O)
import numpy as np
from thermal_hotspot import decode_dji_temperature
temp_celsius, valid_mask = decode_dji_temperature(
    raw_dn=raw_dn_uint16_array,
    cal_lut=cal_lut_int16_array,
    reflected_temp_c=23.0,
    emissivity=0.95,
    dn_per_lut_idx=2.42,    # ZH20T family
)
```

---

## Output files

```
output/
├── summary.csv                # one row per image — stats + GPS + classification
├── hotspots.csv               # one row per detected hotspot
├── 20260423_<title>.pdf       # PDF inspection report (YYYYMMDD_<report title>)
├── hotspots.kml               # (with --kml) image pins + per-hotspot ground pins
└── images/
    ├── <name>_annotated.jpg   # side-by-side thermal + visible overlay
    └── <name>_histogram.png   # temperature distribution
```

`_render_tmp/` is created during the run and removed automatically (use `--keep-temp` to keep it for debugging).

### `summary.csv` columns

`filename, datetime, drone_model, gps_lat, gps_lon, gps_altitude_m, relative_altitude_m, gimbal_pitch_deg, gimbal_yaw_deg, image_width, image_height, min_temp_c, max_temp_c, mean_temp_c, std_temp_c, hotspot_count, hotspot_max_temp_c, threshold_c, classification, emissivity, reflected_temp_c, ambient_temp_c, humidity_pct, object_distance_m, valid_pixels, total_pixels`

### `hotspots.csv` columns

`filename, hotspot_id, max_temp_c, mean_temp_c, min_temp_c, centroid_x, centroid_y, bbox_x, bbox_y, bbox_w, bbox_h, area_px`

---

## Classification standard

Based on the **Infraspection Institute Guideline for Infrared Inspection of Electrical and Mechanical Systems (1993, Part 2)**:

| Class | ΔT (hotspot vs scene mean) | Action |
|---|---|---|
| **A** | 0–10 °C | Continue monitoring |
| **B** | 10–20 °C | Repair at next planned outage (≤ 6 months) |
| **C** | 20–40 °C | Repair urgently (≤ 1 month) |
| **D** | > 40 °C | **Repair immediately** |

ΔT = peak hotspot temperature minus scene mean temperature.

---

## How DJI RJPEG thermal decoding works

DJI RJPEG files are standard JPEGs with two proprietary EXIF blobs:

1. **`ThermalData`** — raw 16-bit DN array (one per pixel, width × height × 2 bytes). Not directly in Kelvin or Celsius.
2. **`ThermalCalibration`** — a 16,384-entry LUT mapping LUT index → temperature in 0.1 °C units (signed int16). Sentinel value 65089 (uint16) marks unused entries.

The decoder maps raw DN to LUT index using a per-sensor scale factor:

```
idx_cold       = LUT index whose value is closest to reflected_temp_c
                  (argmin over abs(LUT[i] - reflected_tenths) — robust to
                   non-monotonic LUTs and ignores sentinels)
lut_idx        = round((dn - dn_min) / DN_PER_LUT_IDX) + idx_cold
T_radiance     = LUT[lut_idx] / 10            # °C, sentinel-skipped
T_object       = (T_radiance - (1 - ε) · T_reflected) / ε
```

`DN_PER_LUT_IDX` is sensor-specific (`thermal_hotspot.loader.CAMERA_PROFILES`). Add an entry once you have ground-truth measurements for a new camera — the decoder warns loudly when an unknown model falls back to the ZH20T constant.

This produces temperatures within ±0.1 °C of the official DJI Thermal Analysis Tool (verified by comparison; see `tests/test_loader.py` for the synthetic round-trip).

---

## How pixel-to-world projection works

`geo.hotspot_world_coords` does pinhole projection through gimbal pitch/yaw onto a flat ground plane:

```
1. Pixel offset (px) → camera-frame ray via per-camera HFOV / VFOV
2. Apply gimbal pitch (DJI: 0° = horizontal, -90° = down) → drone body frame
3. Apply gimbal yaw (DJI: 0° = north, +90° = east)        → world ENU frame
4. Intersect ray with ground plane z = 0 below drone
5. Convert local ENU offset → Δlat / Δlon at WGS84
```

Expected accuracy: ~1–5 m at 30–50 m altitude on flat-ish terrain. Sources of error: no DEM, lens distortion ignored, gimbal roll ignored, `RelativeAltitude` is "above launch point" not true AGL.

Per-camera FOV is in `thermal_hotspot.geo.THERMAL_FOV`.

---

## Supported cameras

| Model | Drone | DN/LUT ratio | Thermal FOV (H × V) | Status |
|---|---|---|---|---|
| Zenmuse H20T / ZH20T | Matrice 300/350 RTK | 2.42 | 32.2° × 26.0° | Tested |
| Zenmuse XT2 | Matrice 200/210 | 2.42 | 35.7° × 28.7° | Compatible |
| Zenmuse H30T | Matrice 4 series | — | — | LUT may differ — warn |
| Mavic 3 Thermal (M3T) | Mavic 3 Enterprise | — | — | LUT may differ — warn |

Unknown cameras default to the ZH20T constants and produce a warning at decode time. Add a row to `CAMERA_PROFILES` and `THERMAL_FOV` once you have reference measurements.

---

## Testing

```bash
pip install -e ".[test]"
pytest                # auto-discovers tests/, runs with -q via pyproject.toml
```

The suite is fully synthetic — it does not require any DJI images on disk. It covers:

- LUT decode round-trips (linear, non-monotonic, sentinel-laden, all-sentinel, ε floor)
- Camera-profile / FOV lookup
- GPS DMS parsing, `_safe_float` edge cases
- Hotspot detection (threshold gate, min-area, ΔT mode, ranking, invalid-pixel masking)
- A/B/C/D classification bands
- Pixel-to-world projection (nadir, off-axis, yaw rotation, oblique, missing inputs)

---

## Roadmap

### Near term — correctness & hygiene

- [x] Fix falsy-value bugs: `hotspot_max_temp_c` (dropped a legitimate 0.0 °C
      peak), GPS coordinates of exactly 0.0° treated as "missing" in `report.py`,
      and `or`-defaults in `loader.py` that replaced a real 0 humidity / 0
      distance with the fallback value
- [x] One source of truth for the A/B/C/D classification — `analyzer.classify_delta_t`
      is now imported by `visualizer.py` and `kml_export.py` (no more copies)
- [x] Delete dead code in `report.py` (five unused table builders + `_find_zoom`)
      and unused imports across the package
- [x] Friendly "ExifTool is not installed" message in CLI and GUI
      (`loader.check_exiftool` / `ExifToolNotFoundError`) instead of a raw traceback
- [x] Guard fully-invalid (all-NaN) images in `render_thermal_page` and
      `visualizer._normalize_temp`

### Mid term — robustness & developer experience

- [x] GitHub Actions CI: pytest on Python 3.10–3.13, Windows + Ubuntu; badge added
- [x] Tests for the previously untested modules: `kml_export` (XML well-formedness,
      pin counts), `report._find_paired` (zoom/wide pairing), CLI argument smoke test
- [x] Compute hotspot statistics on the pre-dilation mask — the dilation halo no
      longer pulls each region's mean/min temperature (or area) down
- [x] Unify per-camera FOV: `geo.THERMAL_FOV` is now derived from
      `loader.CAMERA_PROFILES` (single source of truth, shared model matching)
- [x] Consistent PDF naming between CLI and GUI via `report.make_report_filename`
      (`YYYYMMDD_<title>.pdf`)

### Long term — features

- [ ] Mavic 3T / H30T calibration profiles (needs ground-truth measurements)
- [ ] Time-series comparison between flights (track hotspot drift across visits)
- [ ] DEM-aware projection (replace flat-earth assumption with terrain model)
- [ ] FLIR RJPEG support (different EXIF schema)
- [ ] Streamlit / web GUI
- [ ] One-file Windows executable (PyInstaller) for field laptops
- [ ] ML-based anomaly detection (isolation forest / autoencoder)

---

## License

Released under the [MIT License](LICENSE) — free to use, modify, and distribute
with attribution. See the `LICENSE` file for the full text.
