"""Unit tests for thermal_hotspot.analyzer."""

import pytest

from thermal_hotspot.analyzer import _classify_delta_t


class TestClassifyDeltaT:
    def test_none_returns_na(self):
        assert _classify_delta_t(None) == "N/A"

    @pytest.mark.parametrize("delta_t", [0.0, 1.0, 5.0, 9.99])
    def test_class_a_below_10(self, delta_t):
        assert _classify_delta_t(delta_t) == "A"

    @pytest.mark.parametrize("delta_t", [10.0, 15.0, 19.99])
    def test_class_b_10_to_20(self, delta_t):
        assert _classify_delta_t(delta_t) == "B"

    @pytest.mark.parametrize("delta_t", [20.0, 30.0, 39.99])
    def test_class_c_20_to_40(self, delta_t):
        assert _classify_delta_t(delta_t) == "C"

    @pytest.mark.parametrize("delta_t", [40.0, 50.0, 100.0])
    def test_class_d_at_or_above_40(self, delta_t):
        assert _classify_delta_t(delta_t) == "D"

    def test_negative_delta_still_class_a(self):
        # Cold region (negative ΔT) — currently classified as A (below 10°C).
        # Test pins behaviour so future changes are deliberate.
        assert _classify_delta_t(-5.0) == "A"
