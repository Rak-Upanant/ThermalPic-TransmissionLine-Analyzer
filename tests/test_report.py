"""Unit tests for thermal_hotspot.report helpers (no PDF rendering needed)."""

import io
import sys
from datetime import datetime

from thermal_hotspot.analyzer import ImageStats
from thermal_hotspot.report import (
    _find_paired, make_report_filename, generate_report, _over_threshold_indices,
)


def _stats(filename, max_temp):
    return ImageStats(
        filename=filename, datetime="2026:04:23 09:45:22", drone_model="ZH20T",
        gps_lat=13.75, gps_lon=100.5, gps_altitude_m=120.0,
        relative_altitude_m=50.0, gimbal_pitch_deg=-90.0, gimbal_yaw_deg=0.0,
        image_width=640, image_height=512,
        min_temp_c=20.0, max_temp_c=max_temp, mean_temp_c=30.0, std_temp_c=5.0,
        valid_pixels=327680, total_pixels=327680,
        emissivity=0.95, reflected_temp_c=23.0, ambient_temp_c=30.0,
        humidity_pct=70.0, object_distance_m=25.0,
        hotspot_count=(1 if max_temp > 60 else 0), hotspot_max_temp_c=max_temp,
        threshold_c=60.0, classification=("D" if max_temp > 60 else "A"),
    )


def _touch(path):
    path.write_bytes(b"")          # empty file is fine — _find_paired only reads names


# ─── _find_paired (thermal ↔ wide/zoom matching) ─────────────────────────────
class TestFindPaired:
    def test_exact_dji_match(self, tmp_path):
        thermal = tmp_path / "DJI_20260423094522_0077_T.JPG"
        zoom_dir = tmp_path / "Zoom"
        zoom_dir.mkdir()
        zoom = zoom_dir / "DJI_20260423094522_0077_Z.JPG"
        _touch(thermal); _touch(zoom)
        assert _find_paired(str(thermal), str(zoom_dir), "Z") == str(zoom)

    def test_close_timestamp_same_sequence_matches(self, tmp_path):
        # Same sequence (0077), timestamp 3 s apart → within the 30 s window.
        thermal = tmp_path / "DJI_20260423094522_0077_T.JPG"
        wide_dir = tmp_path / "Wide"
        wide_dir.mkdir()
        wide = wide_dir / "DJI_20260423094525_0077_W.JPG"
        _touch(thermal); _touch(wide)
        assert _find_paired(str(thermal), str(wide_dir), "W") == str(wide)

    def test_no_matching_sequence_returns_none(self, tmp_path):
        thermal = tmp_path / "DJI_20260423094522_0077_T.JPG"
        zoom_dir = tmp_path / "Zoom"
        zoom_dir.mkdir()
        _touch(zoom_dir / "DJI_20260423094522_0099_Z.JPG")   # different seq
        _touch(thermal)
        assert _find_paired(str(thermal), str(zoom_dir), "Z") is None

    def test_missing_folder_returns_none(self, tmp_path):
        thermal = tmp_path / "DJI_20260423094522_0077_T.JPG"
        _touch(thermal)
        assert _find_paired(str(thermal), str(tmp_path / "nope"), "Z") is None

    def test_non_dji_filename_sequence_fallback(self, tmp_path):
        thermal = tmp_path / "IMG_0077_T.JPG"
        zoom_dir = tmp_path / "Zoom"
        zoom_dir.mkdir()
        zoom = zoom_dir / "IMG_0077_Z.JPG"
        _touch(thermal); _touch(zoom)
        assert _find_paired(str(thermal), str(zoom_dir), "Z") == str(zoom)


# ─── make_report_filename ────────────────────────────────────────────────────
class TestMakeReportFilename:
    def test_uses_today_when_date_blank(self):
        name = make_report_filename("My Report")
        assert name.endswith("_My Report.pdf")
        assert name[:8] == datetime.now().strftime("%Y%m%d")

    def test_parses_gui_date_format(self):
        assert make_report_filename("Site 7", "5 April 2026") == "20260405_Site 7.pdf"

    def test_unparseable_date_falls_back_to_today(self):
        name = make_report_filename("X", "not a date")
        assert name[:8] == datetime.now().strftime("%Y%m%d")

    def test_sanitizes_illegal_characters(self):
        name = make_report_filename('a/b:c*d?"e<f>g|h', "5 April 2026")
        # None of the Windows-illegal characters survive.
        for ch in '/\\:*?"<>|':
            assert ch not in name

    def test_empty_title_defaults_to_report(self):
        assert make_report_filename("", "5 April 2026") == "20260405_Report.pdf"


# ─── Summary-table internal links + threshold highlighting ───────────────────
class TestSummaryLinks:
    def _build(self, tmp_path):
        # Disable PDF compression so destination links are inspectable as bytes.
        from reportlab import rl_config
        prev = rl_config.pageCompression
        rl_config.pageCompression = 0
        out = tmp_path / "report.pdf"
        stats = [_stats("DJI_0001_T.JPG", 85.0),    # over threshold
                 _stats("DJI_0002_T.JPG", 45.0),    # under
                 _stats("DJI_0003_T.JPG", 72.0)]    # over
        err = io.StringIO(); old = sys.stderr; sys.stderr = err
        try:
            generate_report(stats, {}, {}, {}, str(out),
                            threshold_c=60.0, report_title="Link Test")
        finally:
            sys.stderr = old
            rl_config.pageCompression = prev
        return out, err.getvalue()

    def test_one_internal_link_per_image_and_no_broken_anchors(self, tmp_path):
        out, warnings = self._build(tmp_path)
        data = out.read_bytes()
        # One named-destination (/Dest) link per image's "Thermal File" cell.
        assert data.count(b"/Dest") == 3
        # ReportLab warns on stderr if a link target is missing — there must be none.
        assert "destination" not in warnings.lower()

    def test_pdf_is_created(self, tmp_path):
        out, _ = self._build(tmp_path)
        assert out.exists() and out.stat().st_size > 0


class TestOverThresholdIndices:
    # Peaks: 85, 45, 72  → only indices 0 and 2 are above 60.
    STATS = [_stats("a_T.JPG", 85.0), _stats("b_T.JPG", 45.0), _stats("c_T.JPG", 72.0)]

    def test_threshold_60_flags_hot_rows(self):
        assert _over_threshold_indices(self.STATS, 60.0) == {0, 2}

    def test_threshold_90_flags_nothing(self):
        # Regression for the GUI bug: a 90°C threshold must highlight no rows
        # (none of the peaks exceed 90°C).
        assert _over_threshold_indices(self.STATS, 90.0) == set()

    def test_no_threshold_flags_nothing(self):
        assert _over_threshold_indices(self.STATS, None) == set()
