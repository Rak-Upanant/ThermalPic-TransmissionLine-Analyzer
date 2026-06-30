"""Smoke tests for the CLI argument parser and batch entry points."""

import pytest

from thermal_hotspot.main import parse_args, run_batch
from thermal_hotspot.processor import DetectionConfig


class TestParseArgs:
    def test_defaults(self):
        args = parse_args(["--input", "imgs/"])
        assert args.input == "imgs/"
        assert args.output == "./output"
        assert args.threshold == 60.0
        assert args.mode == "fixed"
        assert args.min_area == 20
        assert args.workers == 1
        assert args.kml is False
        assert args.no_csv is False
        assert args.single is False

    def test_flags_parse(self):
        args = parse_args([
            "--input", "imgs/", "--threshold", "55.5", "--mode", "both",
            "--delta-t", "15", "--kml", "--no-csv", "--no-pdf", "--workers", "4",
        ])
        assert args.threshold == 55.5
        assert args.mode == "both"
        assert args.delta_t == 15.0
        assert args.kml is True
        assert args.no_csv is True
        assert args.no_pdf is True
        assert args.workers == 4

    def test_input_is_required(self):
        with pytest.raises(SystemExit):
            parse_args([])

    def test_invalid_mode_rejected(self):
        with pytest.raises(SystemExit):
            parse_args(["--input", "imgs/", "--mode", "sideways"])


class TestRunBatchNoImages:
    def test_empty_folder_returns_empty_dict(self, tmp_path):
        # No _T.JPG files present → run_batch should bail out cleanly,
        # never touching ExifTool.
        cfg = DetectionConfig()
        result = run_batch(str(tmp_path), str(tmp_path / "out"), cfg)
        assert result == {}
