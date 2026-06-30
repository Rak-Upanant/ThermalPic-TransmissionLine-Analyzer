"""
main.py — DJI Thermal Hotspot Analyzer — Orchestration Engine
Batch processes DJI RJPEG thermal images with hotspot detection,
statistics, annotated image export, and PDF report generation.

Usage:
    python -m thermal_hotspot.main --input /path/to/images/ [options]
    python -m thermal_hotspot.main --input image.jpg --single

Options:
    --input PATH          Folder of _T.JPG images (or single file with --single)
    --output DIR          Output directory [default: ./output]
    --threshold FLOAT     Hotspot temperature threshold in °C [default: 60.0]
    --delta-t FLOAT       ΔT above mean for delta-mode detection [default: disabled]
    --mode STR            Detection mode: fixed | delta | both [default: fixed]
    --colormap STR        Thermal colormap: inferno | iron | rainbow | viridis [default: inferno]
    --min-area INT        Minimum hotspot area in pixels [default: 20]
    --recursive           Recurse into subdirectories
    --no-pdf              Skip PDF report generation
    --no-images           Skip annotated image generation
    --workers INT         Parallel worker processes [default: 1]
    --report-title STR    PDF report title
    --site STR            Site name for report
    --inspector STR       Inspector name for report
    --company STR         Company name for report
    --single              Process a single file instead of a folder
    --verbose             Enable debug logging
"""

import argparse
import logging
import os
import shutil
import sys
import traceback
from concurrent.futures import ProcessPoolExecutor, as_completed
from typing import Optional

from .loader import (
    load_thermal_image, discover_images,
    check_exiftool, ExifToolNotFoundError,
)
from .processor import detect_hotspots, DetectionConfig
from .analyzer import compute_stats, write_summary_csv, write_hotspot_csv
from .visualizer import save_annotated_image, generate_temperature_histogram
from .report import generate_report, render_thermal_page, make_report_filename
from .kml_export import write_kml


def _setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s  %(levelname)-8s  %(name)s — %(message)s",
        datefmt="%H:%M:%S",
    )
    # Suppress noisy matplotlib/PIL logs
    logging.getLogger("matplotlib").setLevel(logging.WARNING)
    logging.getLogger("PIL").setLevel(logging.WARNING)


logger = logging.getLogger(__name__)


class AnalysisResult:
    """Holds all outputs for a single processed image (no large arrays kept)."""
    def __init__(self):
        self.filepath = ""
        self.stats = None
        self.hotspots = []
        self.annotated_path = None
        self.histogram_path = None
        self.thermal_render_path = None   # path to clean thermal PNG for the report
        self.error = None

    @property
    def ok(self):
        return self.error is None


def _process_single_image(
    filepath: str,
    output_dir: str,
    cfg: DetectionConfig,
    colormap: str,
    save_images: bool,
) -> AnalysisResult:
    """Process one thermal image. Designed to run in a subprocess."""
    result = AnalysisResult()
    result.filepath = filepath
    basename = os.path.splitext(os.path.basename(filepath))[0]

    try:
        # 1. Load thermal data
        thermal = load_thermal_image(filepath)

        # 2. Detect hotspots
        hotspots = detect_hotspots(thermal.temperature, thermal.valid_mask, cfg)

        # 3. Compute statistics
        stats = compute_stats(thermal, hotspots, cfg)
        result.stats = stats
        result.hotspots = hotspots

        # 4. Generate visual outputs
        if save_images:
            img_dir = os.path.join(output_dir, "images")
            os.makedirs(img_dir, exist_ok=True)

            annotated_path = os.path.join(img_dir, f"{basename}_annotated.jpg")
            save_annotated_image(thermal, hotspots, stats, annotated_path, colormap)
            result.annotated_path = annotated_path

            hist_path = os.path.join(img_dir, f"{basename}_histogram.png")
            generate_temperature_histogram(
                thermal.temperature, thermal.valid_mask, stats,
                hist_path, threshold_c=cfg.fixed_threshold_c
            )
            result.histogram_path = hist_path

        # 5. Render the report's clean thermal PNG NOW so we can drop the
        #    ThermalImage. Saves ~3 MB/image of RAM and a worker→main pickle
        #    when running with multiprocessing.
        render_dir = os.path.join(output_dir, "_render_tmp")
        os.makedirs(render_dir, exist_ok=True)
        render_path = os.path.join(render_dir, f"{basename}_thermal.png")
        render_thermal_page(
            thermal.temperature, thermal.valid_mask, stats, render_path,
        )
        result.thermal_render_path = render_path

        logger.info(
            f"  ✓  {os.path.basename(filepath):40s} "
            f"T: {stats.min_temp_c:.1f}–{stats.max_temp_c:.1f}°C  "
            f"Hotspots: {stats.hotspot_count}  Class: {stats.classification}"
        )

    except Exception as exc:
        result.error = str(exc)
        logger.error(f"  ✗  {os.path.basename(filepath)}: {exc}")
        if logger.isEnabledFor(logging.DEBUG):
            traceback.print_exc()

    return result


def run_batch(
    input_path: str,
    output_dir: str,
    cfg: DetectionConfig,
    colormap: str = "inferno",
    recursive: bool = False,
    generate_pdf: bool = True,
    save_images: bool = True,
    save_csv: bool = True,
    save_kml: bool = False,
    keep_temp_files: bool = False,
    workers: int = 1,
    single_file: bool = False,
    report_title: str = "Thermal Drone Inspection Report",
    site_name: str = "",
    inspector: str = "",
    company: str = "NPS Industrial Service",
    zoom_folder: str = "",
    wide_folder: str = "",
    cover_image_path: str = "",
) -> dict:
    """
    Main batch processing pipeline.

    Returns:
        dict with keys: stats_list, hotspots_by_file, results, pdf_path, csv_paths
    """
    os.makedirs(output_dir, exist_ok=True)

    # Discover files
    if single_file:
        filepaths = [os.path.abspath(input_path)]
    else:
        filepaths = discover_images(input_path, recursive=recursive)

    if not filepaths:
        logger.warning(f"No DJI thermal images (_T.JPG) found in: {input_path}")
        return {}

    logger.info(f"{'='*60}")
    logger.info(f"  DJI Thermal Hotspot Analyzer")
    logger.info(f"  Images    : {len(filepaths)}")
    logger.info(f"  Threshold : {cfg.fixed_threshold_c}°C  Mode: {cfg.mode}")
    logger.info(f"  Output    : {output_dir}")
    logger.info(f"{'='*60}")

    # Process images
    all_results: list[AnalysisResult] = []

    if workers > 1:
        # Multiprocessing
        with ProcessPoolExecutor(max_workers=workers) as executor:
            futures = {
                executor.submit(
                    _process_single_image, fp, output_dir, cfg, colormap, save_images
                ): fp
                for fp in filepaths
            }
            for future in as_completed(futures):
                all_results.append(future.result())
        # Sort to maintain order
        all_results.sort(key=lambda r: r.filepath)
    else:
        for fp in filepaths:
            r = _process_single_image(fp, output_dir, cfg, colormap, save_images)
            all_results.append(r)

    # Collect successful results
    good_results = [r for r in all_results if r.ok]
    stats_list = [r.stats for r in good_results]
    hotspots_by_file = {r.stats.filename: r.hotspots for r in good_results}
    annotated_paths = {
        r.stats.filename: r.annotated_path
        for r in good_results if r.annotated_path
    }
    histogram_paths = {
        r.stats.filename: r.histogram_path
        for r in good_results if r.histogram_path
    }

    # CSV export — disable with save_csv=False (CLI: --no-csv).
    csv_paths: dict[str, str] = {}
    if save_csv and stats_list:
        summary_path = os.path.join(output_dir, "summary.csv")
        hotspot_path = os.path.join(output_dir, "hotspots.csv")
        write_summary_csv(stats_list, summary_path)
        write_hotspot_csv(stats_list, hotspots_by_file, hotspot_path)
        csv_paths = {"summary": summary_path, "hotspots": hotspot_path}

    # KML export — opt-in via save_kml=True (CLI: --kml). Hotspots whose
    # backprojection fails (missing GPS / altitude / pitch) still appear in
    # the per-image pin description.
    kml_path: Optional[str] = None
    if save_kml and stats_list:
        kml_path = os.path.join(output_dir, "hotspots.kml")
        write_kml(
            stats_list, hotspots_by_file, kml_path,
            document_name=site_name or report_title or "Thermal Inspection",
        )

    # Collect lightweight references for the report. No ThermalImage objects
    # are kept beyond _process_single_image, so peak RAM stays flat with batch
    # size and worker→main IPC carries only paths + stats.
    thermal_render_paths = {
        r.stats.filename: r.thermal_render_path
        for r in good_results if r.thermal_render_path
    }
    thermal_filepaths = {r.stats.filename: r.filepath for r in good_results}

    # Generate PDF — temp render dir is wiped on the way out unless the
    # caller asks to keep it (useful for diagnosing render glitches).
    pdf_path = None
    work_dir = os.path.join(output_dir, "_render_tmp")
    try:
        if generate_pdf and stats_list:
            pdf_path = os.path.join(output_dir, make_report_filename(report_title))
            generate_report(
                stats_list=stats_list,
                hotspots_by_file=hotspots_by_file,
                annotated_image_paths=annotated_paths,
                histogram_paths=histogram_paths,
                output_path=pdf_path,
                report_title=report_title,
                site_name=site_name,
                inspector=inspector,
                company=company,
                threshold_c=cfg.fixed_threshold_c,
                zoom_folder=zoom_folder,
                wide_folder=wide_folder,
                thermal_render_paths=thermal_render_paths,
                thermal_filepaths=thermal_filepaths,
                work_dir=work_dir,
                cover_image_path=cover_image_path,
            )
    finally:
        if not keep_temp_files and os.path.isdir(work_dir):
            try:
                shutil.rmtree(work_dir)
            except OSError as exc:
                logger.warning(f"Could not remove temp dir {work_dir}: {exc}")

    # Print summary
    total_hotspots = sum(len(v) for v in hotspots_by_file.values())
    failed = len(all_results) - len(good_results)

    logger.info(f"\n{'='*60}")
    logger.info(f"  COMPLETED")
    logger.info(f"  Processed : {len(good_results)} / {len(filepaths)} images")
    if failed:
        logger.warning(f"  Failed    : {failed} images (check logs above)")
    logger.info(f"  Hotspots  : {total_hotspots} total")

    if pdf_path:
        logger.info(f"  Report    : {pdf_path}")
    if csv_paths:
        logger.info(f"  Summary   : {csv_paths['summary']}")
        logger.info(f"  Hotspots  : {csv_paths['hotspots']}")
    if kml_path:
        logger.info(f"  KML       : {kml_path}")
    logger.info(f"{'='*60}\n")

    return {
        "stats_list": stats_list,
        "hotspots_by_file": hotspots_by_file,
        "results": all_results,
        "pdf_path": pdf_path,
        "csv_paths": csv_paths,
        "kml_path": kml_path,
    }


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="thermal_hotspot",
        description="DJI Thermal Hotspot Analyzer — Batch processing tool",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--input", "-i", required=True,
                        help="Input folder (or single file with --single)")
    parser.add_argument("--output", "-o", default="./output",
                        help="Output directory [default: ./output]")
    parser.add_argument("--threshold", "-t", type=float, default=60.0,
                        help="Fixed temperature threshold in °C [default: 60.0]")
    parser.add_argument("--delta-t", type=float, default=None,
                        help="ΔT above mean threshold (enables delta mode)")
    parser.add_argument("--mode", choices=["fixed", "delta", "both"], default="fixed",
                        help="Detection mode [default: fixed]")
    parser.add_argument("--colormap", default="inferno",
                        choices=["inferno", "iron", "rainbow", "viridis", "grayscale"],
                        help="Thermal colormap [default: inferno]")
    parser.add_argument("--min-area", type=int, default=20,
                        help="Minimum hotspot area in pixels [default: 20]")
    parser.add_argument("--recursive", action="store_true",
                        help="Recurse into subdirectories")
    parser.add_argument("--no-pdf", action="store_true",
                        help="Skip PDF report generation")
    parser.add_argument("--no-images", action="store_true",
                        help="Skip annotated image generation")
    parser.add_argument("--no-csv", action="store_true",
                        help="Skip summary.csv / hotspots.csv export")
    parser.add_argument("--kml", action="store_true",
                        help="Export hotspots.kml with image pins + projected "
                             "ground positions for each hotspot")
    parser.add_argument("--keep-temp", action="store_true",
                        help="Keep the _render_tmp work directory after the run "
                             "(useful for debugging report renders)")
    parser.add_argument("--workers", type=int, default=1,
                        help="Parallel worker processes [default: 1]")
    parser.add_argument("--report-title", default="Thermal Drone Inspection Report")
    parser.add_argument("--site", default="", help="Site name for report")
    parser.add_argument("--inspector", default="", help="Inspector name")
    parser.add_argument("--company", default="NPS Industrial Service")
    parser.add_argument("--zoom-folder", default="",
                        help="Folder containing _Z.JPG zoom images [default: look for Zoom/ sibling]")
    parser.add_argument("--wide-folder", default="",
                        help="Folder containing _W.JPG wide images (fallback when no zoom)")
    parser.add_argument("--cover-image", default="",
                        help="Optional image file to embed on the report cover page")
    parser.add_argument("--thermal-folder", default="",
                        help="Alias: explicitly set thermal folder (overrides --input for folder mode)")
    parser.add_argument("--single", action="store_true",
                        help="Process a single image file")
    parser.add_argument("--verbose", "-v", action="store_true")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    _setup_logging(args.verbose)

    # Fail fast with a friendly message if ExifTool isn't installed.
    try:
        ver = check_exiftool()
        logger.debug(f"ExifTool version: {ver}")
    except ExifToolNotFoundError as exc:
        logger.error(str(exc))
        return 1

    cfg = DetectionConfig(
        fixed_threshold_c=args.threshold,
        delta_t_threshold_c=args.delta_t,
        min_area_px=args.min_area,
        dilation_kernel_size=5,
        mode=args.mode,
    )

    # Auto-detect Zoom/ sibling folder if not specified
    zoom_folder = args.zoom_folder
    if not zoom_folder:
        # Check for Zoom/ sibling next to input folder
        base_dir = args.input if os.path.isdir(args.input) else os.path.dirname(args.input)
        candidate = os.path.join(os.path.dirname(os.path.abspath(base_dir)), "Zoom")
        if os.path.isdir(candidate):
            zoom_folder = candidate
            logger.info(f"Auto-detected Zoom folder: {zoom_folder}")

    # Auto-detect Wide/ sibling folder if not specified
    wide_folder = args.wide_folder
    if not wide_folder:
        base_dir = args.input if os.path.isdir(args.input) else os.path.dirname(args.input)
        candidate = os.path.join(os.path.dirname(os.path.abspath(base_dir)), "Wide")
        if os.path.isdir(candidate):
            wide_folder = candidate
            logger.info(f"Auto-detected Wide folder: {wide_folder}")

    run_batch(
        input_path=args.input,
        output_dir=args.output,
        cfg=cfg,
        colormap=args.colormap,
        recursive=args.recursive,
        generate_pdf=not args.no_pdf,
        save_images=not args.no_images,
        save_csv=not args.no_csv,
        save_kml=args.kml,
        keep_temp_files=args.keep_temp,
        workers=args.workers,
        single_file=args.single,
        report_title=args.report_title,
        site_name=args.site,
        inspector=args.inspector,
        company=args.company,
        zoom_folder=zoom_folder,
        wide_folder=wide_folder,
        cover_image_path=getattr(args, "cover_image", ""),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
