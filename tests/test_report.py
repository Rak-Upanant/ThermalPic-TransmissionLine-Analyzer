"""Unit tests for thermal_hotspot.report helpers (no PDF rendering needed)."""

from datetime import datetime

from thermal_hotspot.report import _find_paired, make_report_filename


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
