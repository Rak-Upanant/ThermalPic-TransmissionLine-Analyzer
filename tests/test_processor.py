"""Unit tests for thermal_hotspot.processor."""

import numpy as np
import pytest

from thermal_hotspot.processor import detect_hotspots, DetectionConfig


def _flat_scene(value: float = 25.0, shape=(60, 60)) -> tuple[np.ndarray, np.ndarray]:
    temp = np.full(shape, value, dtype=np.float32)
    valid = np.ones(shape, dtype=bool)
    return temp, valid


class TestDetectHotspots:
    def test_no_hotspots_below_threshold(self):
        temp, valid = _flat_scene(25.0)
        cfg = DetectionConfig(fixed_threshold_c=60.0, dilation_kernel_size=0)
        assert detect_hotspots(temp, valid, cfg) == []

    def test_single_hotspot_fixed_threshold(self):
        temp, valid = _flat_scene(25.0, shape=(60, 60))
        # 10x10 hot region.
        temp[20:30, 20:30] = 80.0
        cfg = DetectionConfig(
            fixed_threshold_c=60.0, min_area_px=10, dilation_kernel_size=0,
        )
        hotspots = detect_hotspots(temp, valid, cfg)
        assert len(hotspots) == 1
        hs = hotspots[0]
        assert hs.max_temp == pytest.approx(80.0)
        assert hs.area_px >= 100  # at least the 10x10 block
        assert hs.bbox_w >= 10 and hs.bbox_h >= 10

    def test_min_area_filter_drops_small_regions(self):
        temp, valid = _flat_scene(25.0)
        temp[20:22, 20:22] = 80.0  # 4 pixels
        cfg = DetectionConfig(
            fixed_threshold_c=60.0, min_area_px=50, dilation_kernel_size=0,
        )
        assert detect_hotspots(temp, valid, cfg) == []

    def test_multiple_hotspots_sorted_by_max_temp_descending(self):
        temp, valid = _flat_scene(25.0, shape=(80, 80))
        temp[10:18, 10:18] = 70.0   # cooler hotspot
        temp[40:48, 40:48] = 95.0   # hotter hotspot
        cfg = DetectionConfig(
            fixed_threshold_c=60.0, min_area_px=10, dilation_kernel_size=0,
        )
        hotspots = detect_hotspots(temp, valid, cfg)
        assert len(hotspots) == 2
        # Sorted hottest-first; ids reassigned by rank.
        assert hotspots[0].max_temp == pytest.approx(95.0)
        assert hotspots[1].max_temp == pytest.approx(70.0)
        assert hotspots[0].hotspot_id == 1
        assert hotspots[1].hotspot_id == 2

    def test_delta_t_mode(self):
        # Background 25°C; small hot patch at 50°C.
        # Mean is dominated by background (~25°C); ΔT for the patch ~25°C.
        # delta_t threshold of 15°C should catch it.
        temp, valid = _flat_scene(25.0, shape=(60, 60))
        temp[20:30, 20:30] = 50.0
        cfg = DetectionConfig(
            fixed_threshold_c=999.0,    # disable fixed-mode hits
            delta_t_threshold_c=15.0,
            mode="delta",
            min_area_px=10,
            dilation_kernel_size=0,
        )
        hotspots = detect_hotspots(temp, valid, cfg)
        assert len(hotspots) == 1
        assert hotspots[0].max_temp == pytest.approx(50.0)

    def test_invalid_pixels_excluded(self):
        # Even if hot pixels are present, valid_mask=False excludes them.
        temp, valid = _flat_scene(25.0)
        temp[20:30, 20:30] = 80.0
        valid[20:30, 20:30] = False
        cfg = DetectionConfig(
            fixed_threshold_c=60.0, min_area_px=10, dilation_kernel_size=0,
        )
        assert detect_hotspots(temp, valid, cfg) == []

    def test_no_valid_pixels_returns_empty(self):
        temp = np.full((40, 40), np.nan, dtype=np.float32)
        valid = np.zeros_like(temp, dtype=bool)
        cfg = DetectionConfig(fixed_threshold_c=60.0)
        assert detect_hotspots(temp, valid, cfg) == []

    def test_empty_temperature_returns_empty(self):
        temp = np.array([[]], dtype=np.float32)
        valid = np.array([[]], dtype=bool)
        cfg = DetectionConfig()
        assert detect_hotspots(temp, valid, cfg) == []

    def test_dilation_does_not_bias_region_stats(self):
        # A small hot block on a cool background, WITH dilation enabled.
        # Dilation grows the region to group nearby pixels, but the reported
        # mean/min/area must come from the true hot pixels only — not the
        # cooler halo the dilation adds.
        temp, valid = _flat_scene(25.0, shape=(60, 60))
        temp[20:26, 20:26] = 80.0   # 6x6 = 36 hot pixels
        cfg = DetectionConfig(
            fixed_threshold_c=60.0, min_area_px=1, dilation_kernel_size=5,
        )
        hotspots = detect_hotspots(temp, valid, cfg)
        assert len(hotspots) == 1
        hs = hotspots[0]
        # All hot pixels are exactly 80°C, so min/mean/max are all 80 — the
        # 25°C halo must not leak in.
        assert hs.max_temp == pytest.approx(80.0)
        assert hs.mean_temp == pytest.approx(80.0)
        assert hs.min_temp == pytest.approx(80.0)
        # area_px counts the true hot pixels, not the dilated blob.
        assert hs.area_px == 36

    def test_centroid_is_inside_bbox(self):
        temp, valid = _flat_scene(25.0, shape=(60, 60))
        temp[20:30, 20:30] = 80.0
        cfg = DetectionConfig(
            fixed_threshold_c=60.0, min_area_px=10, dilation_kernel_size=0,
        )
        hotspots = detect_hotspots(temp, valid, cfg)
        assert len(hotspots) == 1
        hs = hotspots[0]
        assert hs.bbox_x <= hs.centroid_x <= hs.bbox_x + hs.bbox_w
        assert hs.bbox_y <= hs.centroid_y <= hs.bbox_y + hs.bbox_h
